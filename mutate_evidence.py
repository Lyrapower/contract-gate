#!/usr/bin/env python3
"""Run targeted source mutations against the independent evidence security suite.

Only private copies are modified. A mutant counts as killed only after it compiles
and runs tests producing assertion failures without unittest/import errors. This
measures detection of these selected guard changes, not universal attack coverage.
"""
import argparse
import ast
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import time

GUARDS = (
    "AUTHENTICATION", "ROLE_SEPARATION", "TRUST_ROOTS", "UNPROVEN_COVERAGE",
    "EXPIRED_RUN", "RUN_BINDING", "EVENT_COUNT", "SEAL_BINDING", "EVENT_CHAIN",
    "EVENT_RUN", "SEAL_HEAD", "LIFECYCLE", "START_BINDING", "COLLECTION_MODE",
    "GRANT_TIME", "GRANT_SCOPE", "AUTHORIZATION_EXPIRED", "DISPATCH_TIME",
    "EXECUTION_FAILED", "WRITE_EVIDENCE", "READ_ONLY_EFFECT", "VERIFIER_ROLE",
    "VERIFICATION_FAILED", "FALSE_COMPLETION", "PREMATURE_COMPLETION", "INVENTORY",
    "INCOMPLETE_COLLECTION", "UNCLOSED_RUN", "UNUSED_GRANTS", "UNLOGGED_EFFECT",
    "POST_VERIFY_TAMPER", "CURRENT_TREE_CHANGED", "EXTERNAL_EFFECT_UNVERIFIED",
    "HANDOFF_CHANGED", "STATE_PERMISSIONS", "TRUST_LOCATION", "ISOLATED_PYTHON_REQUIRED",
)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def mutations(source):
    tree = ast.parse(source)
    lines = source.splitlines(keepends=True)
    offsets, count = [], 0
    for line in lines:
        offsets.append(count)
        count += len(line)
    for code in GUARDS:
        spans = []
        for node in ast.walk(tree):
            if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "require"
                    and len(node.args) >= 2 and isinstance(node.args[1], ast.Constant) and node.args[1].value == code):
                arg = node.args[0]
                first = offsets[arg.lineno - 1] + arg.col_offset
                last = offsets[arg.end_lineno - 1] + arg.end_col_offset
                spans.append((first, last, source[first:last]))
        if not spans:
            raise RuntimeError("mutation target is absent: " + code)
        altered = source
        for first, last, _ in sorted(spans, reverse=True):
            altered = altered[:first] + "True" + altered[last:]
        yield {"id": "disable_" + code.lower(), "guard": code,
               "changes": [{"before": old, "after": "True"} for _, _, old in spans],
               "mutation_type": "disable_all_require_predicates_with_this_rule"}, altered
    needle = 'raise EvidenceError("REPLAY", "run/challenge was already consumed") from e'
    if source.count(needle) != 1:
        raise RuntimeError("single replay rejection mutation target is absent or ambiguous")
    yield {"id": "allow_replayed_consumption", "guard": "REPLAY",
           "changes": [{"before": needle, "after": "return"}],
           "mutation_type": "allow_existing_consumption_marker"}, source.replace(needle, "return")


def run_suite(repo, source_path, logs, label):
    command = [sys.executable, "-I", "-B", "-m", "unittest", "discover", "-s",
               str(repo / "trusted-evidence/tests"), "-p", "test_evidence_security.py", "-v"]
    env = dict(os.environ, CG_EVIDENCE_SOURCE=str(source_path))
    start = time.monotonic()
    timed_out = False
    try:
        proc = subprocess.run(command, cwd=repo, env=env, capture_output=True, text=True, timeout=20)
        stdout, stderr, rc = proc.stdout, proc.stderr, proc.returncode
    except subprocess.TimeoutExpired as exc:
        stdout = exc.stdout.decode(errors="replace") if isinstance(exc.stdout, bytes) else (exc.stdout or "")
        stderr = exc.stderr.decode(errors="replace") if isinstance(exc.stderr, bytes) else (exc.stderr or "")
        stderr += "\nMUTATION_RUN_TIMEOUT\n"
        rc, timed_out = None, True
    (logs / (label + ".stdout.txt")).write_text(stdout)
    (logs / (label + ".stderr.txt")).write_text(stderr)
    ran = re.search(r"Ran (\d+) tests? in", stderr)
    assertion_failures = re.findall(r"^FAIL: ([^\n]+)", stderr, re.MULTILINE)
    runtime_errors = re.findall(r"^ERROR: ([^\n]+)", stderr, re.MULTILINE)
    return {"command": command, "source_path": str(source_path), "returncode": rc,
            "elapsed_seconds": time.monotonic() - start, "timed_out": timed_out,
            "tests_run": int(ran.group(1)) if ran else 0,
            "assertion_failures": assertion_failures, "runtime_errors": runtime_errors,
            "accepted_false_assertion_exposed": "True is not False" in stderr,
            "stdout": label + ".stdout.txt", "stderr": label + ".stderr.txt"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    repo = Path(__file__).resolve().parent
    output = args.output.resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    logs = output.with_suffix(".logs")
    logs.mkdir(exist_ok=True)
    source_path = repo / "evidence_gate.py"
    original = source_path.read_bytes()
    source = original.decode("utf-8")
    test_paths = [repo / "trusted-evidence/tests" / n for n in ("test_evidence_security.py", "evidence_fixture.py")]
    tests = {p.name: sha(p.read_bytes()) for p in test_paths}
    result = {"schema": "contract-gate.source-mutation-evidence/v1", "python": sys.version,
              "platform": platform.platform(), "source_sha256": sha(original),
              "tests_sha256": tests, "log_directory": logs.name,
              "scope": "Targeted Python source guard mutations; no cryptographic primitive analysis.",
              "counting_rule": "compiled mutant, same full suite count, assertion failures, zero test/import errors",
              "mutants": [], "total": 0, "killed": 0, "survived": 0, "invalid": 0,
              "all_killed": False}
    baseline = run_suite(repo, source_path, logs, "baseline")
    result["baseline"] = baseline
    if baseline["returncode"] != 0 or baseline["tests_run"] < 1:
        result["blocked_reason"] = "baseline test suite did not succeed"
        output.write_text(json.dumps(result, indent=2) + "\n")
        print(json.dumps({"status": "BLOCKED", "reason": result["blocked_reason"], "output": str(output)}))
        return 2
    with tempfile.TemporaryDirectory(prefix="evidence-mutants-") as temp:
        sandbox = Path(temp)
        for name in ("contract_gate.py", "evidence_fs.py"):
            shutil.copyfile(repo / name, sandbox / name)
        candidate = sandbox / "evidence_gate.py"
        for meta, changed in mutations(source):
            result["total"] += 1
            meta["source_sha256"] = sha(changed.encode("utf-8"))
            try:
                compile(changed, str(candidate), "exec")
            except SyntaxError as exc:
                meta.update(outcome="invalid", compile_error=str(exc))
                result["invalid"] += 1
                result["mutants"].append(meta)
                continue
            candidate.write_text(changed)
            run = run_suite(repo, candidate, logs, meta["id"])
            meta["run"] = run
            if run["returncode"] == 0:
                outcome = "survived"
            elif (run["returncode"] == 1 and run["assertion_failures"] and not run["runtime_errors"]
                    and run["tests_run"] == baseline["tests_run"] and not run["timed_out"]):
                outcome = "killed"
            else:
                outcome = "invalid"
            meta["outcome"] = outcome
            result[outcome] += 1
            result["mutants"].append(meta)
    result["source_unchanged"] = source_path.read_bytes() == original
    result["tests_unchanged"] = all(sha(p.read_bytes()) == tests[p.name] for p in test_paths)
    result["all_killed"] = (result["total"] > 0 and result["killed"] == result["total"]
                            and result["source_unchanged"] and result["tests_unchanged"])
    result["acceptance_assertion_exposures"] = sum(m.get("run", {}).get("accepted_false_assertion_exposed", False)
                                                  for m in result["mutants"])
    output.write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps({k: result[k] for k in ("total", "killed", "survived", "invalid", "all_killed",
                                           "acceptance_assertion_exposures", "source_unchanged", "tests_unchanged")}))
    return 0 if result["all_killed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
