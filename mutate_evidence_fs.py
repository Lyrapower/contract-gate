#!/usr/bin/env python3
"""Run targeted filesystem-evidence mutants in fresh disposable source trees.

No third-party dependency. Syntax/import errors, test errors, timeouts and missing
mutation targets are NOT counted as killed mutants. The original tree is never
modified. Use --output PATH to retain full JSON evidence.
"""
import argparse
import hashlib
import json
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import tempfile


MUTANTS = [
    ("FS01", "accept multiple hardlinks", [("if before.st_nlink != 1:", "if False:")]),
    ("FS02", "skip consumption revalidation", [("if actual != expected:", "if False:")]),
    ("FS03", "compare consumption content only, ignoring file identity",
     [("if actual != expected:", 'if actual["sha256"] != expected["sha256"]:')]),
    ("FS04", "allow a real parent-directory escape",
     [('any(p in ("", ".", "..") for p in parts)', 'any(p in ("", ".") for p in parts)')]),
    ("FS05", "skip same-inode read stability check",
     [("if _file_state(before) != _file_state(after) or len(data) != after.st_size:", "if False:")]),
    ("FS06", "skip final artifact pathname binding",
     [("if not stat.S_ISREG(named.st_mode) or _file_state(named) != _file_state(after):", "if False:")]),
    ("FS07", "skip directory binding validation",
     [("def _check_binding(parent, name, child):\n", "def _check_binding(parent, name, child):\n    return\n")]),
    ("FS08", "reject a valid artifact exactly at the size limit",
     [("if before.st_size > max_bytes:", "if before.st_size >= max_bytes:")]),
    ("FS09", "hash empty bytes instead of actual contents",
     [('"sha256": hashlib.sha256(data).hexdigest()', '"sha256": hashlib.sha256(b"" ).hexdigest()')]),
    ("FS10", "skip aggregate byte limits",
     [('if before.st_size > max_total_bytes - budget["bytes"]:', 'if False:'),
      ('if budget["bytes"] > max_total_bytes:', 'if False:')]),
    ("FS11", "skip regular-file count limit",
     [('if len(result) >= max_files:', 'if False:')]),
    ("FS12", "remove the empty-directory inventory bound",
     [('entry_limit = 2 * max_files', 'entry_limit = 1000000000')]),
    ("FS13", "omit final revalidation of previously scanned files",
     [('for relative, expected in result.items():', 'for relative, expected in []:')]),
    ("FS14", "ignore symlinks in a full-tree inventory",
     [('_fail("PATH_UNSAFE", "tree contains a symlink")', 'continue')]),
    ("FS15", "ignore FIFOs and other special entries in a full-tree inventory",
     [('_fail("FILE_TYPE", "tree contains a nonregular, nondirectory entry")', 'continue')]),
    ("FS16", "omit directory membership reconciliation",
     [('if observation != _directory_observation(fd, entry_limit):', 'if False:'),
      ('if expected != _directory_observation(fd, entry_limit):', 'if False:')]),
]


def run_suite(root):
    script = (
        "import json,sys,unittest; "
        "sys.path.insert(0,sys.argv[1]); "
        "s=unittest.defaultTestLoader.discover(sys.argv[1]+'/tests',pattern='test_evidence_fs.py'); "
        "r=unittest.TextTestRunner(verbosity=2).run(s); "
        "print('MUTATION_RESULT '+json.dumps({'tests':r.testsRun,'failures':len(r.failures),"
        "'errors':len(r.errors),'skipped':len(r.skipped)})); "
        "sys.exit(0 if r.wasSuccessful() else 1)"
    )
    try:
        proc = subprocess.run([sys.executable, "-I", "-B", "-c", script, str(root)],
                              cwd=root, capture_output=True, text=True, timeout=20)
    except subprocess.TimeoutExpired as exc:
        return {"exit_code": None, "status": "TIMEOUT", "detail": str(exc)}
    item = {"exit_code": proc.returncode, "stdout": proc.stdout, "stderr": proc.stderr}
    lines = [line for line in proc.stdout.splitlines() if line.startswith("MUTATION_RESULT ")]
    if len(lines) != 1:
        item["status"] = "HARNESS_ERROR"
        return item
    try:
        item.update(json.loads(lines[0][len("MUTATION_RESULT "):]))
    except ValueError:
        item["status"] = "HARNESS_ERROR"
        return item
    if item["errors"] or not item["tests"] or item["skipped"]:
        item["status"] = "TEST_ERROR_OR_SKIP"
    elif proc.returncode == 0 and item["failures"] == 0:
        item["status"] = "SUCCESS"
    elif proc.returncode == 1 and item["failures"] > 0:
        item["status"] = "ASSERTION_FAILURE"
    else:
        item["status"] = "HARNESS_ERROR"
    return item


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output")
    args = parser.parse_args(argv)
    source_root = Path(__file__).absolute().parent
    source = (source_root / "evidence_fs.py").read_text(encoding="utf-8")
    test_path = source_root / "trusted-evidence" / "tests" / "test_evidence_fs.py"
    results = {"schema": "contract-gate/fs-mutations/v1", "python": sys.version,
               "platform": platform.platform(), "source_sha256": hashlib.sha256(source.encode()).hexdigest(),
               "tests_sha256": hashlib.sha256(test_path.read_bytes()).hexdigest(), "mutants": []}
    with tempfile.TemporaryDirectory(prefix="evidence-fs-mutations-") as directory:
        root = Path(directory)
        (root / "tests").mkdir()
        shutil.copyfile(test_path, root / "tests" / test_path.name)
        (root / "evidence_fs.py").write_text(source, encoding="utf-8")
        baseline = run_suite(root)
        results["baseline"] = baseline
        if baseline["status"] != "SUCCESS":
            results["status"] = "BLOCKED_BASELINE"
        else:
            for name, description, replacements in MUTANTS:
                changed = source
                valid = True
                for old, new in replacements:
                    if changed.count(old) != 1:
                        valid = False
                        break
                    changed = changed.replace(old, new, 1)
                item = {"id": name, "description": description}
                if not valid:
                    item["status"] = "MISSING_OR_AMBIGUOUS_TARGET"
                else:
                    try:
                        compile(changed, "evidence_fs.py", "exec")
                    except SyntaxError as exc:
                        item.update(status="SYNTAX_ERROR", detail=str(exc))
                    else:
                        (root / "evidence_fs.py").write_text(changed, encoding="utf-8")
                        run = run_suite(root)
                        item["run"] = run
                        if run["status"] == "ASSERTION_FAILURE" and run["tests"] == baseline["tests"]:
                            item["status"] = "KILLED"
                        elif run["status"] == "SUCCESS":
                            item["status"] = "SURVIVED"
                        else:
                            item["status"] = "INVALID_TEST_RUN"
                results["mutants"].append(item)
                print(name + " " + item["status"] + " " + description)
            killed = sum(m["status"] == "KILLED" for m in results["mutants"])
            results.update(killed=killed, total=len(MUTANTS),
                           status="ALL_TARGETED_MUTANTS_KILLED" if killed == len(MUTANTS) else "NOT YET ACCEPTED")
    if args.output:
        output = Path(args.output)
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({k: results[k] for k in ("status", "killed", "total") if k in results}))
    return 0 if results["status"] == "ALL_TARGETED_MUTANTS_KILLED" else 1


if __name__ == "__main__":
    sys.exit(main())
