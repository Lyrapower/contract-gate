#!/usr/bin/env python3
"""Source-only unittest runner and evidence helpers for fill-gate.

  python3 -I -B test_runner.py --output /outside/source/tests.json

The report distinguishes assertion failures, runtime/import errors, skipped
tests and timeouts. A nonzero exit alone is not a mutation kill. This module
does not supply evidence of real fills or completeness of any trading trace.
"""

import argparse
from datetime import datetime, timezone
import hashlib
import importlib.abc
import importlib.util
import io
import json
import os
from pathlib import Path
import signal
import stat
import subprocess
import sys
import time
import traceback
import types
import unittest


MAX_EVIDENCE_BYTES = 32 * 1024 * 1024
TEST_MARKER = "FILL_GATE_TEST_RESULT "


class EvidenceError(Exception):
    pass


class RunnerCapabilityError(EvidenceError):
    """The runner cannot safely resolve local helper modules on this runtime."""


def require(condition, detail):
    if not condition:
        raise EvidenceError(detail)


def utc_now():
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def sha256(raw):
    return hashlib.sha256(raw).hexdigest()


def write_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2, sort_keys=True, ensure_ascii=True) + "\n", encoding="utf-8")


def read_regular(path, maximum=MAX_EVIDENCE_BYTES):
    path = Path(path)
    observed = path.lstat()
    require(stat.S_ISREG(observed.st_mode), "input is not a regular file: " + str(path))
    require(observed.st_size <= maximum, "input exceeds evidence size bound: " + str(path))
    raw = path.read_bytes()
    current = path.lstat()
    require((observed.st_dev, observed.st_ino, observed.st_size, observed.st_mtime_ns, observed.st_ctime_ns)
            == (current.st_dev, current.st_ino, current.st_size, current.st_mtime_ns, current.st_ctime_ns)
            and len(raw) == observed.st_size, "input changed while observed: " + str(path))
    return raw


def read_json(path):
    return json.loads(read_regular(path).decode("utf-8"))


def outside_source(root, output):
    root, output = Path(root).resolve(), Path(output).resolve()
    require(os.path.commonpath((str(root), str(output))) != str(root),
            "evidence output must be outside the source tree")


def input_paths(root):
    """Runnable source and fixture inputs; caches and generated evidence are not inputs."""
    root = Path(root)
    paths = []
    for path in sorted(root.glob("*.py")):
        require(not path.is_symlink(), "linked source file refused: " + str(path))
        paths.append(path)
    for name in ("tests", "examples", "fixtures"):
        directory = root / name
        if not directory.exists():
            continue
        require(directory.is_dir() and not directory.is_symlink(), "linked/non-directory input root: " + str(directory))
        for current, directories, filenames in os.walk(directory, followlinks=False):
            kept = []
            for child in sorted(directories):
                child_path = Path(current) / child
                require(not child_path.is_symlink(), "linked input directory refused: " + str(child_path))
                if child != "__pycache__":
                    kept.append(child)
            directories[:] = kept
            for child in sorted(filenames):
                if child.endswith((".pyc", ".pyo")):
                    continue
                child_path = Path(current) / child
                require(not child_path.is_symlink(), "linked fixture refused: " + str(child_path))
                paths.append(child_path)
    relative = [path.relative_to(root).as_posix() for path in paths]
    require(len(relative) == len(set(relative)), "duplicate source inventory path")
    require("fill_gate.py" in relative, "fill_gate.py is missing")
    require(any(path.startswith("tests/test") and path.endswith(".py") for path in relative),
            "independent tests are missing")
    return sorted(paths, key=lambda path: path.relative_to(root).as_posix())


def snapshot_inputs(root, destination=None):
    root = Path(root)
    inventory = []
    for path in input_paths(root):
        relative = path.relative_to(root).as_posix()
        raw = read_regular(path)
        inventory.append({"path": relative, "bytes": len(raw), "sha256": sha256(raw)})
        if destination is not None:
            target = Path(destination) / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(raw)
    return inventory


def clean_environment():
    # Do not record environment values: they can contain unrelated credentials.
    return {key: value for key, value in os.environ.items()
            if not key.startswith("PYTHON") and key not in {
                "FILL_GATE_SOURCE", "COVERAGE_PROCESS_START", "COVERAGE_FILE",
                "LD_PRELOAD", "DYLD_INSERT_LIBRARIES"}}


def run_command(command, cwd, log_directory, label, timeout=60):
    require(type(timeout) in (int, float) and 0 < timeout <= 180, "invalid subprocess timeout")
    log_directory = Path(log_directory)
    log_directory.mkdir(parents=True, exist_ok=True)
    stdout_path = log_directory / (label + ".stdout.txt")
    stderr_path = log_directory / (label + ".stderr.txt")
    result = {"command": [str(item) for item in command], "cwd": str(cwd),
              "started_at_utc": utc_now(), "timeout_seconds": timeout, "timed_out": False,
              "stdout_file": stdout_path.name, "stderr_file": stderr_path.name}
    started = time.monotonic()
    try:
        with stdout_path.open("xb") as stdout, stderr_path.open("xb") as stderr:
            process = subprocess.Popen(result["command"], cwd=str(cwd), env=clean_environment(),
                                       stdout=stdout, stderr=stderr, stdin=subprocess.DEVNULL,
                                       start_new_session=(os.name == "posix"))
            try:
                process.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                result["timed_out"] = True
                try:
                    if os.name == "posix":
                        os.killpg(process.pid, signal.SIGKILL)
                    else:
                        process.kill()
                except ProcessLookupError:
                    pass
                process.wait(timeout=10)
            result["returncode"] = process.returncode
    except (OSError, subprocess.SubprocessError) as exc:
        result.update(returncode=None, launch_error=str(exc))
    result["finished_at_utc"] = utc_now()
    result["duration_seconds"] = round(time.monotonic() - started, 6)
    for name, path in (("stdout", stdout_path), ("stderr", stderr_path)):
        try:
            raw = read_regular(path)
            result[name] = raw.decode("utf-8", errors="replace")
            result[name + "_sha256"] = sha256(raw)
            result[name + "_bytes"] = len(raw)
        except (OSError, EvidenceError) as exc:
            result[name] = ""
            result[name + "_capture_error"] = str(exc)
    return result


def runtime_ok(run):
    return (run.get("returncode") == 0 and run.get("timed_out") is False
            and not any(run.get(key) for key in ("launch_error", "stdout_capture_error", "stderr_capture_error")))


def _load_source(name, path, observations, module=None):
    raw = read_regular(path)
    if module is None:
        module = types.ModuleType(name)
        module.__file__ = str(path)
        module.__package__ = name.rpartition(".")[0]
        sys.modules[name] = module
    observations.append({"module": name, "path": str(path), "bytes": len(raw), "sha256": sha256(raw)})
    exec(compile(raw, str(path), "exec", dont_inherit=True, optimize=0), module.__dict__)
    return module


class SourceCompileLoader(importlib.abc.Loader):
    def __init__(self, path, observations):
        self.path, self.observations = Path(path), observations

    def create_module(self, spec):
        return None

    def exec_module(self, module):
        _load_source(module.__name__, self.path, self.observations, module)


class SourceOnlyFinder(importlib.abc.MetaPathFinder):
    def __init__(self, root, observations):
        registry = getattr(sys, "stdlib_module_names", None)
        if not isinstance(registry, (set, frozenset)) or not registry or not all(type(name) is str for name in registry):
            raise RunnerCapabilityError("STDLIB_REGISTRY_UNAVAILABLE: test harness requires Python 3.10+ with sys.stdlib_module_names")
        self.root, self.observations = Path(root), observations
        self.standard_names = frozenset(registry).union(sys.builtin_module_names)

    def find_spec(self, fullname, path=None, target=None):
        first = fullname.partition(".")[0]
        if first in self.standard_names:
            return None
        search = list(path) if path is not None else [str(self.root / "tests"), str(self.root)]
        leaf = fullname.rpartition(".")[2]
        for directory in search:
            base = Path(directory).absolute()
            try:
                base.relative_to(self.root)
            except ValueError:
                continue
            for candidate, package in ((base / (leaf + ".py"), False), (base / leaf / "__init__.py", True)):
                if candidate.is_file():
                    loader = SourceCompileLoader(candidate, self.observations)
                    return importlib.util.spec_from_file_location(
                        fullname, candidate, loader=loader,
                        submodule_search_locations=[str(candidate.parent)] if package else None)
        return None


def _test_ids(suite):
    result = []
    for item in suite:
        if isinstance(item, unittest.TestSuite):
            result.extend(_test_ids(item))
        else:
            result.append(item.id())
    return result


def run_tests(root, pattern="test*.py"):
    root = Path(root).absolute()
    started = time.monotonic()
    report = {"schema": "fill-gate/test-evidence/v1", "started_at_utc": utc_now(),
              "python": sys.version, "python_executable": sys.executable, "root": str(root),
              "status": "RUNNING", "tests_run": 0, "assertion_failures": [], "runtime_errors": [],
              "skipped": [], "expected_failures": [], "unexpected_successes": [],
              "execution_verified": False, "trace_complete": False, "compiled_sources": []}
    before = None
    finder = None
    original_path = list(sys.path)
    try:
        require(sys.flags.isolated == 1 and sys.flags.optimize == 0,
                "run test_runner with isolated, unoptimized Python: python3 -I -B")
        sys.dont_write_bytecode = True
        report["ignored_environment_names"] = [name for name in ("FILL_GATE_SOURCE",) if name in os.environ]
        os.environ.pop("FILL_GATE_SOURCE", None)
        before = snapshot_inputs(root)
        report["input_inventory_before"] = before
        # No candidate code or finder is installed before capability checking.
        # An empty registry fallback would allow a local stdlib shadow module.
        finder = SourceOnlyFinder(root, report["compiled_sources"])
        report["runner_capability"] = {"stdlib_registry_available": True,
                                       "stdlib_names_count": len(finder.standard_names)}
        sys.meta_path.insert(0, finder)
        # Never put the source or test directory on sys.path. Returning None
        # for a stdlib name in the finder is not protection if PathFinder can
        # subsequently load a same-named file from the working tree.
        sys.path[:] = [entry for entry in original_path if entry and
                       os.path.commonpath((str(root), str(Path(entry).absolute()))) != str(root)]
        report["source_import_mode"] = "explicit source compilation; source/test directories are absent from sys.path"
        _load_source("fill_gate", root / "fill_gate.py", report["compiled_sources"])
        loader = unittest.TestLoader()
        suite = unittest.TestSuite()
        # unittest.discover itself inserts top_level_dir into sys.path; explicit
        # deterministic discovery keeps normal unittest loading without that
        # stdlib-shadowing side effect.
        test_files = [path for path in sorted((root / "tests").rglob(pattern))
                      if path.is_file() and path.suffix == ".py" and "__pycache__" not in path.parts]
        names = set()
        for path in test_files:
            parts = path.relative_to(root / "tests").with_suffix("").parts
            require(all(part.isidentifier() for part in parts), "test module path is not a Python identifier")
            name = ".".join(parts)
            require(name not in names, "duplicate discovered test module")
            names.add(name)
            module = _load_source(name, path, report["compiled_sources"])
            suite.addTests(loader.loadTestsFromModule(module))
        ids = _test_ids(suite)
        report["test_ids"] = ids
        report["suite_sha256"] = sha256(json.dumps(ids, separators=(",", ":")).encode("utf-8"))
        stream = io.StringIO()
        result = unittest.TextTestRunner(stream=stream, verbosity=2).run(suite)
        report["unittest_output"] = stream.getvalue()
        report["tests_run"] = result.testsRun
        report["assertion_failures"] = [{"test": item.id(), "traceback": text} for item, text in result.failures]
        report["runtime_errors"] = [{"test": item.id(), "traceback": text} for item, text in result.errors]
        report["skipped"] = [{"test": item.id(), "reason": reason} for item, reason in result.skipped]
        report["expected_failures"] = [{"test": item.id(), "traceback": text} for item, text in result.expectedFailures]
        report["unexpected_successes"] = [item.id() for item in result.unexpectedSuccesses]
        if result.testsRun < 1:
            report["status"] = "NO_TESTS"
        elif report["runtime_errors"]:
            report["status"] = "TEST_ERROR"
        elif report["skipped"] or report["expected_failures"] or report["unexpected_successes"]:
            report["status"] = "INCOMPLETE_TEST_RUN"
        elif report["assertion_failures"]:
            report["status"] = "ASSERTION_FAILURE"
        elif result.wasSuccessful():
            report["status"] = "TESTS_VERIFIED"
        else:
            report["status"] = "UNCLASSIFIED_FAILURE"
    except RunnerCapabilityError as exc:
        report.update(status="CAPABILITY_BLOCKED", capability_code="STDLIB_REGISTRY_UNAVAILABLE",
                      capability_error=str(exc), runner_capability={"stdlib_registry_available": False})
    except (Exception, SystemExit) as exc:
        report.update(status="IMPORT_OR_HARNESS_ERROR", harness_error=repr(exc), harness_traceback=traceback.format_exc())
    finally:
        if finder in sys.meta_path:
            sys.meta_path.remove(finder)
        sys.path[:] = original_path
        try:
            after = snapshot_inputs(root)
            report["input_inventory_after"] = after
            report["inputs_unchanged"] = before is not None and before == after
            if not report["inputs_unchanged"]:
                report["status"] = "INPUTS_CHANGED"
        except (OSError, EvidenceError) as exc:
            report.update(status="INPUTS_UNAVAILABLE", inputs_unchanged=False, input_check_error=str(exc))
        report["finished_at_utc"] = utc_now()
        report["duration_seconds"] = round(time.monotonic() - started, 6)
    if report.get("unittest_output"):
        print(report["unittest_output"], file=sys.stderr, end="")
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--pattern", default="test*.py")
    args = parser.parse_args(argv)
    root = Path(__file__).absolute().parent
    try:
        outside_source(root, args.output)
        require(not args.output.exists(), "test evidence output already exists")
        report = run_tests(root, args.pattern)
        write_json(args.output, report)
        print(TEST_MARKER + json.dumps({"status": report["status"], "tests_run": report["tests_run"],
              "assertion_failures": len(report["assertion_failures"]), "runtime_errors": len(report["runtime_errors"]),
              "skipped": len(report["skipped"]), "inputs_unchanged": report["inputs_unchanged"]}, sort_keys=True))
        return 0 if report["status"] == "TESTS_VERIFIED" else (1 if report["status"] == "ASSERTION_FAILURE" else 2)
    except (EvidenceError, OSError, ValueError) as exc:
        print(json.dumps({"status": "BLOCKED", "detail": str(exc)}), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
