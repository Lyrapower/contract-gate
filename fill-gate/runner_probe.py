#!/usr/bin/env python3
"""Exercise the test runner against benign shadow-module and bytecode sentinels.

  python3 -I -B runner_probe.py --output /outside/source/runner_probe.json

Fixtures live in disposable directories. No real credential, order, network
request, or user project is involved. This checks the executed current runner.
"""

import argparse
import importlib.util
import marshal
from pathlib import Path
import platform
import struct
import sys
import tempfile
import types


def infrastructure():
    path = Path(__file__).absolute().parent / "test_runner.py"
    module = types.ModuleType("_fill_runner_probe_infrastructure")
    module.__file__ = str(path)
    exec(compile(path.read_bytes(), str(path), "exec", dont_inherit=True, optimize=0), module.__dict__)
    return module


E = infrastructure()


def poison_bytecode(source, payload):
    observation = source.stat()
    compiled = compile(payload, str(source), "exec", dont_inherit=True, optimize=0)
    cache = Path(importlib.util.cache_from_source(str(source)))
    cache.parent.mkdir(parents=True, exist_ok=True)
    cache.write_bytes(importlib.util.MAGIC_NUMBER + struct.pack("<III", 0, int(observation.st_mtime) & 0xffffffff,
                                                              observation.st_size & 0xffffffff) + marshal.dumps(compiled))
    return cache


def run(root, output):
    before = E.snapshot_inputs(root)
    logs = output.with_suffix(".logs")
    E.require(not logs.exists(), "probe log directory already exists")
    logs.mkdir(parents=True)
    result = {"schema": "fill-gate/runner-isolation-evidence/v1", "started_at_utc": E.utc_now(),
              "python": sys.version, "platform": platform.platform(),
              "runner_sha256": E.sha256(E.read_regular(root / "test_runner.py")),
              "core_sha256": E.sha256(E.read_regular(root / "fill_gate.py")),
              "scope": "Current source-compiled test runner against explicit benign local fixtures.",
              "execution_verified": False, "trace_complete": False, "cases": [], "log_directory": logs.name}
    with tempfile.TemporaryDirectory(prefix="fill-runner-isolation-") as temporary:
        for label in ("root_stdlib_shadow", "test_directory_stdlib_shadow", "core_cached_bytecode", "helper_cached_bytecode",
                      "missing_stdlib_registry"):
            source = Path(temporary) / label / "source"
            tests = source / "tests"
            tests.mkdir(parents=True)
            for name in ("fill_gate.py", "test_runner.py"):
                (source / name).write_bytes(E.read_regular(root / name))
            marker = source / "sentinel_executed"
            payload = "from pathlib import Path\nPath(%r).write_text('executed')\nraise RuntimeError('FILL_RUNNER_SHADOW_PROBE')\n" % str(marker)
            minimal = ("import unittest\nimport fill_gate\n"
                       "class Minimal(unittest.TestCase):\n"
                       "    def test_source_loaded(self):\n"
                       "        self.assertTrue(callable(fill_gate.evaluate))\n")
            fixture = None
            if label in ("root_stdlib_shadow", "missing_stdlib_registry"):
                fixture = source / "fractions.py"
                fixture.write_text(payload, encoding="utf-8")
            elif label == "test_directory_stdlib_shadow":
                fixture = tests / "fractions.py"
                fixture.write_text(payload, encoding="utf-8")
            elif label == "core_cached_bytecode":
                fixture = poison_bytecode(source / "fill_gate.py", payload)
            else:
                helper = tests / "probe_helper.py"
                helper.write_text("VALUE = 123\n", encoding="utf-8")
                fixture = poison_bytecode(helper, payload)
                minimal = ("import unittest\nimport probe_helper\n"
                           "class Minimal(unittest.TestCase):\n"
                           "    def test_helper_source_loaded(self):\n"
                           "        self.assertEqual(probe_helper.VALUE, 123)\n")
            (tests / "test_minimal.py").write_text(minimal, encoding="utf-8")
            test_output = logs / (label + ".tests.json")
            command = [sys.executable, "-I", "-B", str(source / "test_runner.py"), "--output", str(test_output)]
            if label == "missing_stdlib_registry":
                # This is a capability-absence simulation on the recorded
                # interpreter, not a claim to have executed Python 3.9.
                bootstrap = ("import sys\nfrom pathlib import Path\n"
                             "del sys.stdlib_module_names\n"
                             "sys.modules.pop('fractions', None)\n"
                             "script = Path(sys.argv[1])\n"
                             "sys.argv = sys.argv[1:]\n"
                             "scope = {'__name__': '__main__', '__file__': str(script)}\n"
                             "exec(compile(script.read_bytes(), str(script), 'exec', dont_inherit=True, optimize=0), scope)\n")
                command = [sys.executable, "-I", "-B", "-c", bootstrap, str(source / "test_runner.py"),
                           "--output", str(test_output)]
            runtime = E.run_command(command, source, logs, label, timeout=20)
            try:
                report = E.read_json(test_output)
            except (OSError, ValueError, E.EvidenceError) as exc:
                report = {"status": "MISSING_REPORT", "error": str(exc)}
            expected = {"returncode": 0, "status": "TESTS_VERIFIED", "tests_run": 1, "capability_code": None}
            checks = {"no_shadow_sentinel_executed": not marker.exists(),
                      "source_inputs_unchanged": report.get("inputs_unchanged") is True}
            if label == "missing_stdlib_registry":
                expected = {"returncode": 2, "status": "CAPABILITY_BLOCKED", "tests_run": 0,
                            "capability_code": "STDLIB_REGISTRY_UNAVAILABLE"}
                checks["capability_blocked_before_candidate_execution"] = (
                    report.get("compiled_sources") == [] and report.get("tests_run") == 0
                    and report.get("runner_capability", {}).get("stdlib_registry_available") is False)
            else:
                checks["core_source_was_compiled"] = any(
                    item.get("module") == "fill_gate" and item.get("sha256") == result["core_sha256"]
                    for item in report.get("compiled_sources", []))
            checks["expected_process_result"] = (
                runtime.get("returncode") == expected["returncode"] and runtime.get("timed_out") is False
                and not any(runtime.get(key) for key in ("launch_error", "stdout_capture_error", "stderr_capture_error")))
            checks["expected_test_report"] = all(report.get(key) == expected[key]
                                                 for key in ("status", "tests_run", "capability_code"))
            checks["no_assertion_or_runtime_failures"] = (report.get("assertion_failures") == []
                                                         and report.get("runtime_errors") == []
                                                         and report.get("skipped") == [])
            if label == "helper_cached_bytecode":
                checks["helper_source_was_compiled"] = any(item.get("module") == "probe_helper"
                    and item.get("sha256") == E.sha256((tests / "probe_helper.py").read_bytes())
                    for item in report.get("compiled_sources", []))
            result["cases"].append({"case": label, "runtime": runtime, "checks": checks,
                                    "expectations_met": all(checks.values()),
                                    "expected": expected,
                                    "observed": {key: report.get(key) for key in ("status", "tests_run", "capability_code")},
                                    "fixture_path": fixture.relative_to(source).as_posix(),
                                    "fixture_sha256": E.sha256(E.read_regular(fixture)),
                                    "test_report_file": test_output.name,
                                    "test_report_sha256": E.sha256(E.read_regular(test_output)) if test_output.exists() else None})
    result["cases_total"] = len(result["cases"])
    result["cases_verified"] = sum(item["expectations_met"] for item in result["cases"])
    result["inputs_unchanged"] = before == E.snapshot_inputs(root)
    result["all_checks_met"] = (result["cases_total"] == 5 and result["cases_verified"] == 5 and result["inputs_unchanged"])
    result["status"] = "RUNNER_ISOLATION_VERIFIED" if result["all_checks_met"] else "NOT YET ACCEPTED"
    result["finished_at_utc"] = E.utc_now()
    E.write_json(output, result)
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    root = Path(__file__).absolute().parent
    try:
        E.require(sys.flags.isolated == 1 and sys.flags.optimize == 0, "invoke python3 -I -B runner_probe.py")
        E.outside_source(root, args.output)
        E.require(not args.output.exists(), "probe evidence already exists")
        report = run(root, args.output.absolute())
        print(E.json.dumps({key: report[key] for key in ("status", "cases_total", "cases_verified", "all_checks_met", "inputs_unchanged")}))
        return 0 if report["all_checks_met"] else 1
    except (E.EvidenceError, OSError, ValueError) as exc:
        print(E.json.dumps({"status": "BLOCKED", "detail": str(exc)}), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
