#!/usr/bin/env python3
"""Reproduce all local evidence checks offline, retaining inspectable run evidence.

  python3 -I -B trusted-evidence/reproduce.py
  python3 -I -B trusted-evidence/reproduce.py --output /new/empty/evidence-directory

No network requests, package installation, credential collection, or source
edits are performed. A disposable source-only copy prevents old bytecode and
unrelated working-tree files from entering the test runs. Each subprocess stage
is bounded by at most 180 seconds, including its descendant process group.
"""

import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import signal
import stat
import subprocess
import sys
import tempfile
import time
import uuid


PINNED_COMMIT = "169980fe9b39798ed17345657a5943676fb15bd5"
UPSTREAM_FILES = 76
MAX_LOG_BYTES = 16 * 1024 * 1024
UNIT_MARKER = "CONTRACT_GATE_UNIT_RESULT "
REQUIRED_ROOT_SOURCES = (
    "evidence_gate.py", "evidence_collector.py", "evidence_fs.py",
    "contract_gate_adapters.py", "mutate_evidence.py", "mutate_evidence_fs.py",
)
REQUIRED_EXTENSION_TESTS = (
    "test_evidence_security.py", "test_evidence_fs.py", "test_adapters.py", "test_collector.py",
)
LIMITATIONS = [
    "LOCAL_CHECKS_VERIFIED describes these executed local checks only; deployment_status remains NOT YET ACCEPTED.",
    "Live Claude Code/MCP collection and enforcement, hostile same-UID isolation and separate authority services were not exercised.",
    "Ambient or transient effects never observed by the collector cannot be inferred from a complete recorded stream.",
    "The original upstream mutation runners count a nonzero exit as caught; their counts are compatibility evidence, not assertion-only mutation evidence.",
    "Fresh runtime reproduction creates fresh run challenges, ephemeral keys and filesystem identities; archived smoke bundles are not reusable authority.",
    "The upstream blob manifest is an offline integrity reference captured from the pinned GitHub revision, not an independent signature certification.",
]


class CheckFailure(Exception):
    pass


def require(condition, detail):
    if not condition:
        raise CheckFailure(detail)


def utc_now():
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def sha256(raw):
    return hashlib.sha256(raw).hexdigest()


def dump(path, value):
    path.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def read_regular(path, maximum=MAX_LOG_BYTES):
    st = path.lstat()
    require(stat.S_ISREG(st.st_mode), "not a regular file: " + str(path))
    require(st.st_size <= maximum, "file exceeds the evidence read limit: " + str(path))
    raw = path.read_bytes()
    require(len(raw) <= maximum, "file grew past the evidence read limit: " + str(path))
    return raw


def read_json(path):
    return json.loads(read_regular(path).decode("utf-8"))


def provenance(root):
    manifest_path = root / "trusted-evidence" / "provenance" / "upstream.json"
    raw = read_regular(manifest_path)
    manifest = json.loads(raw)
    require(manifest.get("commit") == PINNED_COMMIT, "upstream commit differs from the pinned baseline")
    files = manifest.get("files")
    require(type(files) is list and len(files) == UPSTREAM_FILES, "expected exactly 76 upstream file records")
    seen, checked, mismatches = set(), [], []
    for item in files:
        relative = item.get("path")
        require(type(relative) is str and not relative.startswith("/") and "\\" not in relative
                and all(p not in ("", ".", "..") for p in relative.split("/")), "unsafe upstream path")
        require(relative not in seen, "duplicate upstream path")
        seen.add(relative)
        data = read_regular(root / relative)
        git_blob = hashlib.sha1(b"blob " + str(len(data)).encode("ascii") + b"\0" + data).hexdigest()
        good = len(data) == item.get("size") and git_blob == item.get("git_blob_sha")
        checked.append({"path": relative, "size": len(data), "sha256": sha256(data),
                        "git_blob_sha": git_blob, "matches": good})
        if not good:
            mismatches.append(relative)
    return {"schema": "contract-gate/upstream-integrity/v1", "checked_at_utc": utc_now(),
            "commit": PINNED_COMMIT, "manifest_sha256": sha256(raw), "files_checked": len(checked),
            "all_match": not mismatches, "mismatches": mismatches, "files": checked}


def source_paths(root, manifest):
    paths = {item["path"] for item in manifest["files"]}
    paths.update(REQUIRED_ROOT_SOURCES)
    for name in ("reproduce.py", "demo.py", "baseline_repro.py"):
        paths.add("trusted-evidence/" + name)
    paths.update(("trusted-evidence/provenance/upstream.json", "trusted-evidence/provenance/watchlist.json"))
    for directory, suffixes in (("trusted-evidence/tests", {".py"}),
                                ("trusted-evidence/adapter-fixtures", {".json", ".jsonl"})):
        base = root / directory
        require(base.is_dir() and not base.is_symlink(), "missing or linked source directory: " + directory)
        for path in base.rglob("*"):
            if path.is_dir():
                require(not path.is_symlink(), "linked directory in source tree: " + str(path))
                continue
            if path.suffix in suffixes:
                paths.add(path.relative_to(root).as_posix())
    for name in REQUIRED_EXTENSION_TESTS:
        require("trusted-evidence/tests/" + name in paths, "missing required extension test module: " + name)
    return sorted(paths)


def capture_sources(root, manifest, destination=None):
    inventory = []
    for relative in source_paths(root, manifest):
        raw = read_regular(root / relative)
        inventory.append({"path": relative, "bytes": len(raw), "sha256": sha256(raw),
                          "is_test": "/tests/" in "/" + relative or Path(relative).name.startswith("test_")})
        if destination is not None:
            target = destination / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(raw)
    return inventory


def child_environment():
    # Do not record environment values: a user's parent environment may contain
    # unrelated secrets. Remove Python startup injection and upstream test hooks.
    return {k: v for k, v in os.environ.items()
            if not k.startswith("PYTHON") and k not in {"TAMPER_GATE", "CG_EVIDENCE_SOURCE", "COVERAGE_PROCESS_START"}}


def run_stage(output, index, name, command, cwd, portable_command, timeout):
    prefix = "%02d_%s" % (index, name)
    stdout_path, stderr_path = output / (prefix + ".stdout.txt"), output / (prefix + ".stderr.txt")
    result = {"stage": name, "command": command, "cwd": str(cwd),
              "portable_command": portable_command, "started_at_utc": utc_now(),
              "timeout_seconds": timeout, "timed_out": False,
              "stdout_file": stdout_path.name, "stderr_file": stderr_path.name}
    started = time.monotonic()
    print("START " + name, flush=True)
    try:
        with stdout_path.open("xb") as stdout, stderr_path.open("xb") as stderr:
            process = subprocess.Popen(command, cwd=str(cwd), env=child_environment(),
                                       stdout=stdout, stderr=stderr, start_new_session=(os.name == "posix"))
            try:
                process.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                result["timed_out"] = True
                if os.name == "posix":
                    os.killpg(process.pid, signal.SIGKILL)
                else:
                    process.kill()
                process.wait(timeout=10)
            result["returncode"] = process.returncode
    except (OSError, subprocess.SubprocessError) as exc:
        result.update(returncode=None, launch_error=str(exc))
    result["finished_at_utc"] = utc_now()
    result["duration_seconds"] = round(time.monotonic() - started, 6)
    for stream, path in (("stdout", stdout_path), ("stderr", stderr_path)):
        try:
            data = read_regular(path)
            result[stream + "_sha256"] = sha256(data)
            result[stream + "_bytes"] = len(data)
            result[stream] = data.decode("utf-8", errors="replace")
        except (OSError, CheckFailure) as exc:
            result[stream + "_capture_error"] = str(exc)
            result[stream] = ""
    return result


def check_runtime(result):
    require(not result.get("timed_out"), "stage exceeded its timeout")
    require(not result.get("launch_error"), "stage failed to start")
    require(not result.get("stdout_capture_error") and not result.get("stderr_capture_error"),
            "stage output was unavailable or exceeded its capture limit")
    require(result.get("returncode") == 0, "stage exited %r" % result.get("returncode"))


def unit_command(root, directory, pattern="test*.py"):
    # -I imports unittest/JSON from the interpreter before adding the explicitly
    # staged trusted source paths. The staging tree has no cached bytecode.
    script = """import json, pathlib, sys, unittest
root = pathlib.Path(sys.argv[1])
directory = root / sys.argv[2]
sys.path.insert(0, str(root))
sys.path.insert(0, str(directory))
suite = unittest.defaultTestLoader.discover(str(directory), pattern=sys.argv[3], top_level_dir=str(directory))
result = unittest.TextTestRunner(verbosity=2).run(suite)
summary = {'tests': result.testsRun, 'failures': len(result.failures), 'errors': len(result.errors),
           'skipped': len(result.skipped), 'expected_failures': len(result.expectedFailures),
           'unexpected_successes': len(result.unexpectedSuccesses)}
print('CONTRACT_GATE_UNIT_RESULT ' + json.dumps(summary))
ok = (result.wasSuccessful() and summary['tests'] > 0 and summary['skipped'] == 0
      and summary['expected_failures'] == 0 and summary['unexpected_successes'] == 0)
sys.exit(0 if ok else 1)
"""
    return [sys.executable, "-I", "-B", "-c", script, str(root), directory, pattern]


def validate_unit(result, expected=None):
    check_runtime(result)
    marked = [line[len(UNIT_MARKER):] for line in result["stdout"].splitlines() if line.startswith(UNIT_MARKER)]
    require(len(marked) == 1, "unit-test result marker missing or duplicated")
    parsed = json.loads(marked[0])
    require(type(parsed.get("tests")) is int and parsed["tests"] > 0, "zero or invalid test count")
    for field in ("failures", "errors", "skipped", "expected_failures", "unexpected_successes"):
        require(type(parsed.get(field)) is int and parsed[field] == 0, "unit suite has nonzero " + field)
    if expected is not None:
        require(parsed["tests"] == expected, "unit-test count differs from pinned baseline")
    return parsed


def validate_original_mutants(result, expected, tamper=False):
    check_runtime(result)
    counts = re.findall(r"^(\d+)/(\d+) caught$", result["stdout"], flags=re.MULTILINE)
    require(counts == [(str(expected), str(expected))], "upstream mutation total missing or incorrect")
    pattern = r"^mutant \d+ caught:" if tamper else r"^caught\s+"
    require(len(re.findall(pattern, result["stdout"], flags=re.MULTILINE)) == expected,
            "upstream mutation detail count differs")
    require("SURVIVED" not in result["stdout"] and "BAD MUTANT" not in result["stdout"],
            "upstream mutation run reports a survivor/invalid target")
    return {"caught": expected, "total": expected,
            "counting": "Unmodified upstream runner: nonzero test exit counts as caught."}


def validate_mutation_json(result, path, kind):
    check_runtime(result)
    report = read_json(path)
    require(type(report.get("total")) is int and report["total"] > 0, "mutation report has no positive total")
    require(type(report.get("mutants")) is list and len(report["mutants"]) == report["total"],
            "mutation report inventory differs from total")
    require(report.get("killed") == report["total"], "not every targeted mutant was killed")
    if kind == "filesystem":
        require(report.get("status") == "ALL_TARGETED_MUTANTS_KILLED", "filesystem mutation status not accepted")
        require(report.get("baseline", {}).get("status") == "SUCCESS", "filesystem mutation baseline failed")
        for mutant in report["mutants"]:
            run = mutant.get("run", {})
            require(mutant.get("status") == "KILLED" and run.get("status") == "ASSERTION_FAILURE"
                    and run.get("returncode", run.get("exit_code")) == 1 and run.get("errors") == 0
                    and type(run.get("failures")) is int and run["failures"] > 0,
                    "filesystem mutant was not killed by assertions")
    else:
        require(report.get("all_killed") is True and report.get("survived") == 0 and report.get("invalid") == 0,
                "core mutation report has survivors/invalid cases")
        baseline = report.get("baseline", {})
        require(baseline.get("returncode") == 0 and type(baseline.get("tests_run")) is int
                and baseline["tests_run"] > 0 and not baseline.get("runtime_errors")
                and not baseline.get("assertion_failures") and baseline.get("timed_out") is False,
                "core mutation baseline failed")
        require(report.get("source_unchanged") is True and report.get("tests_unchanged") is True,
                "core mutation source/test inputs changed during execution")
        for mutant in report["mutants"]:
            run = mutant.get("run", {})
            require(mutant.get("outcome") == "killed" and run.get("returncode") == 1
                    and type(run.get("assertion_failures")) is list and bool(run["assertion_failures"])
                    and run.get("runtime_errors") == [] and run.get("timed_out") is False
                    and run.get("tests_run") == baseline["tests_run"],
                    "core mutant was not killed by assertions from the full suite")
        log_directory = report.get("log_directory")
        require(type(log_directory) is str and Path(log_directory).name == log_directory,
                "invalid mutation log directory")
        for run in [baseline] + [mutant["run"] for mutant in report["mutants"]]:
            for stream in ("stdout", "stderr"):
                name = run.get(stream)
                require(type(name) is str and Path(name).name == name, "invalid mutation log path")
                read_regular(path.parent / log_directory / name)
    return {"killed": report["killed"], "total": report["total"], "report_file": path.name,
            "report_sha256": sha256(path.read_bytes()), "counting": "Extended assertion-only mutation harness."}


def validate_smoke(result, path):
    check_runtime(result)
    report = read_json(path)
    required = {"real_writer_and_independent_verifier", "cli_verified", "cli_consumed_once",
                "cli_replay_rejected", "cli_post_verify_tamper_rejected"}
    checks = report.get("checks", {})
    require(report.get("smoke_assertions_met") is True and required <= set(checks)
            and all(value is True for value in checks.values()), "real subprocess smoke checks failed or missing")
    valid = report.get("valid_run", {})
    require(valid.get("key_material_included") is False, "smoke export did not exclude key material")
    require(valid.get("report", {}).get("status") == "VERIFIED_SCOPED"
            and valid["report"].get("accepted") is True
            and valid["report"].get("global_execution_complete") is False,
            "smoke report makes an invalid acceptance or coverage claim")
    return {"checks": checks, "report_file": path.name, "report_sha256": sha256(path.read_bytes()),
            "key_material_included": False, "scope": "declared-artifacts"}


def validate_baseline(result, path, source_hash):
    check_runtime(result)
    report = read_json(path)
    names = {"empty_trace", "omitted_shadow_effect", "forged_authority_label",
             "false_completion_missing_artifact", "file_identity_replacement",
             "pre_tamper_validation", "post_verification_tamper"}
    cases = report.get("cases", [])
    require(report.get("total") == 7 and len(cases) == 7 and {item.get("case") for item in cases} == names,
            "baseline gap inventory missing or duplicated")
    require(all(item.get("returncode") == 0 and item.get("expected_legacy_acceptance") is True for item in cases),
            "baseline gap behavior differs from pinned source")
    require(report.get("source_sha256") == source_hash, "baseline gap probe used different source bytes")
    return {"observed_cases": 7, "report_file": path.name, "report_sha256": sha256(path.read_bytes()),
            "interpretation": "Reproduced legacy evidence limitations; these are not trusted-evidence acceptances."}


def run_all(root, output, timeout):
    summary = {"schema": "contract-gate/reproduction/v1", "started_at_utc": utc_now(),
               "python": sys.version, "python_executable": sys.executable, "platform": platform.platform(),
               "upstream_commit": PINNED_COMMIT, "offline": True, "status": "RUNNING",
               "deployment_status": "NOT YET ACCEPTED", "global_execution_complete": False,
               "stages": [], "limitations": LIMITATIONS, "source_isolation":
               "Fresh source-only staging copy; isolated Python startup; no cached bytecode or inherited Python startup variables."}
    summary_path = output / "summary.json"
    dump(summary_path, summary)
    started = time.monotonic()

    def stage(name, command, cwd, portable, validator):
        result = run_stage(output, len(summary["stages"]), name, command, cwd, portable, timeout)
        try:
            result["validation"] = validator(result)
            result["validated"] = True
        except (CheckFailure, OSError, ValueError, KeyError, TypeError) as exc:
            result.update(validated=False, validation_error=str(exc))
        summary["stages"].append(result)
        dump(output / ("%02d_%s.runtime.json" % (len(summary["stages"])-1, name)), result)
        dump(summary_path, summary)
        print(("VERIFIED " if result["validated"] else "FAILED ") + name, flush=True)
        return result["validated"]

    try:
        integrity_path = output / "upstream_integrity.json"
        command = [sys.executable, "-I", "-B", str(Path(__file__).absolute()),
                   "--_upstream-report", str(integrity_path)]
        def integrity_validator(result):
            check_runtime(result)
            report = read_json(integrity_path)
            require(report.get("all_match") is True and report.get("files_checked") == UPSTREAM_FILES,
                    "upstream files are not byte-identical to the pinned manifest")
            return {"files_checked": UPSTREAM_FILES, "report_file": integrity_path.name,
                    "report_sha256": sha256(integrity_path.read_bytes())}
        require(stage("upstream_integrity", command, root,
                      "Verify all 76 upstream Git blobs against trusted-evidence/provenance/upstream.json", integrity_validator),
                "upstream integrity check failed; no tests executed")
        manifest = read_json(root / "trusted-evidence" / "provenance" / "upstream.json")
        with tempfile.TemporaryDirectory(prefix="contract-gate-reproduce-") as temporary:
            staged = Path(temporary) / "repo"
            staged.mkdir()
            inventory = capture_sources(root, manifest, staged)
            require(provenance(staged)["all_match"], "source changed between provenance check and staging")
            dump(output / "source_inventory.json", {"captured_at_utc": utc_now(), "files": inventory})
            summary["source_inventory_sha256"] = sha256((output / "source_inventory.json").read_bytes())
            contract_hash = next(item["sha256"] for item in inventory if item["path"] == "contract_gate.py")
            py = [sys.executable, "-I", "-B"]
            stage("legacy_unittest", unit_command(staged, "tests"), staged,
                  "python3 -B -m unittest discover -s tests -v", lambda r: validate_unit(r, 37))
            stage("extension_unittest", unit_command(staged, "trusted-evidence/tests"), staged,
                  "python3 -B -m unittest discover -s trusted-evidence/tests -v", validate_unit)
            stage("legacy_mutations", py + [str(staged / "mutate.py")], staged,
                  "python3 -I -B mutate.py", lambda r: validate_original_mutants(r, 38))
            fs_output = output / "fs_mutations.json"
            stage("filesystem_mutations", py + [str(staged / "mutate_evidence_fs.py"), "--output", str(fs_output)], staged,
                  "python3 -I -B mutate_evidence_fs.py --output OUTPUT/fs_mutations.json",
                  lambda r: validate_mutation_json(r, fs_output, "filesystem"))
            core_output = output / "core_mutations.json"
            stage("core_mutations", py + [str(staged / "mutate_evidence.py"), "--output", str(core_output)], staged,
                  "python3 -I -B mutate_evidence.py --output OUTPUT/core_mutations.json",
                  lambda r: validate_mutation_json(r, core_output, "core"))
            smoke_output = output / "smoke.json"
            stage("real_subprocess_smoke", py + [str(staged / "trusted-evidence" / "demo.py"), "--evidence", str(smoke_output)], staged,
                  "python3 -I -B trusted-evidence/demo.py --evidence OUTPUT/smoke.json",
                  lambda r: validate_smoke(r, smoke_output))
            baseline_output = output / "baseline_gaps.json"
            stage("baseline_gaps", py + [str(staged / "trusted-evidence" / "baseline_repro.py"),
                                         str(staged / "contract_gate.py"), str(baseline_output)], staged,
                  "python3 -I -B trusted-evidence/baseline_repro.py contract_gate.py OUTPUT/baseline_gaps.json",
                  lambda r: validate_baseline(r, baseline_output, contract_hash))
            stage("tamper_unittest", unit_command(staged, "tamper-gate", "test_tamper_gate.py"), staged / "tamper-gate",
                  "python3 -B -m unittest discover -s tamper-gate -p test_tamper_gate.py -v",
                  lambda r: validate_unit(r, 20))
            stage("tamper_mutations", py + [str(staged / "tamper-gate" / "mutate.py")], staged / "tamper-gate",
                  "python3 -I -B tamper-gate/mutate.py", lambda r: validate_original_mutants(r, 36, tamper=True))
            current = capture_sources(root, manifest)
            summary["sources_unchanged_during_run"] = current == inventory
            require(current == inventory, "source/test inputs changed while reproduction was executing")
        require(len(summary["stages"]) == 10 and all(item["validated"] for item in summary["stages"]),
                "one or more reproduction stages did not validate")
        summary["status"] = "LOCAL_CHECKS_VERIFIED"
    except (CheckFailure, OSError, ValueError, KeyError, TypeError) as exc:
        summary.update(status="NOT YET ACCEPTED", failure=str(exc))
    finally:
        summary["finished_at_utc"] = utc_now()
        summary["duration_seconds"] = round(time.monotonic() - started, 6)
        summary["validated_stages"] = sum(item["validated"] for item in summary["stages"])
        summary["stage_count"] = len(summary["stages"])
        try:
            summary["evidence_files"] = [
                {"path": path.relative_to(output).as_posix(), "bytes": path.stat().st_size,
                 "sha256": sha256(read_regular(path))}
                for path in sorted(output.rglob("*")) if path.is_file() and path != summary_path
            ]
        except (OSError, CheckFailure) as exc:
            summary.update(status="NOT YET ACCEPTED", failure="evidence inventory failed: " + str(exc))
        dump(summary_path, summary)
    return summary


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, help="new or empty output directory; existing evidence is never overwritten")
    parser.add_argument("--stage-timeout", type=int, default=180, help="per-stage limit, 1 through 180 seconds")
    parser.add_argument("--_upstream-report", type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    root = Path(__file__).absolute().parents[1]
    try:
        require(sys.flags.isolated == 1, "invoke this orchestrator with python3 -I -B")
        require(1 <= args.stage_timeout <= 180, "stage timeout must be between 1 and 180 seconds")
        if args._upstream_report is not None:
            report = provenance(root)
            dump(args._upstream_report, report)
            print(json.dumps({"files_checked": report["files_checked"], "all_match": report["all_match"]}))
            return 0 if report["all_match"] else 1
        default_name = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ") + "-" + uuid.uuid4().hex[:8]
        output = args.output or (root / "trusted-evidence" / "evidence" / "runs" / default_name)
        output = output.absolute()
        require(not output.is_symlink(), "output directory must not be a symlink")
        if output.exists():
            require(output.is_dir() and not any(output.iterdir()), "output directory must be empty; archived evidence will not be overwritten")
        else:
            output.mkdir(parents=True, mode=0o700)
        summary = run_all(root, output, args.stage_timeout)
        print(json.dumps({"status": summary["status"], "deployment_status": summary["deployment_status"],
                          "validated_stages": summary["validated_stages"], "stage_count": summary["stage_count"],
                          "summary": str(output / "summary.json")}, indent=2))
        return 0 if summary["status"] == "LOCAL_CHECKS_VERIFIED" else 1
    except (CheckFailure, OSError, ValueError) as exc:
        print(json.dumps({"status": "BLOCKED", "deployment_status": "NOT YET ACCEPTED", "detail": str(exc)}), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
