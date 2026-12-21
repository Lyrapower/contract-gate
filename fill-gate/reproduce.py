#!/usr/bin/env python3
"""Reproduce the new fill-gate implementation's local evidence, entirely offline.

  python3 -I -B reproduce.py --output /new/empty/directory/outside/source

Tests, isolated CLI smoke, runner isolation probes, explicit synthetic-pattern
contrasts, and assertion-only source mutations run in a fresh source-only copy.
No historical implementation, live quote provenance, fill execution, or complete
trade trace is certified. No network calls or package installation are performed.
"""

import argparse
from datetime import datetime, timezone
from pathlib import Path
import platform
import sys
import tempfile
import time
import types
import uuid


def infrastructure():
    path = Path(__file__).absolute().parent / "test_runner.py"
    module = types.ModuleType("_fill_reproduction_infrastructure")
    module.__file__ = str(path)
    sys.modules[module.__name__] = module
    exec(compile(path.read_bytes(), str(path), "exec", dont_inherit=True, optimize=0), module.__dict__)
    return module


E = infrastructure()
LIMITATIONS = [
    "New standalone implementation. No candidate ZIP or historical v1.x source was supplied; backward compatibility with such an implementation is NOT YET ACCEPTED.",
    "Local price-policy consistency does not authenticate quotes, establish real execution, or prove trace completeness.",
    "A bounded float64 allowance is a declared numerical policy, not proof that a decimal difference originated in floating-point rounding.",
    "Source-only runner isolation and input snapshots were checked locally. This is not a general OS sandbox or a guarantee about future pathname contents.",
    "The evidence harness requires Python 3.10+ with sys.stdlib_module_names; capability absence blocks before candidate code. A local capability simulation is not execution on an untested Python version.",
    "Mutation evidence covers the enumerated changes only; syntax/import errors, runtime errors and timeouts are never counted as killed mutants.",
]


def positive_count(value):
    return type(value) is int and value > 0


def validate_tests(report, expected_core):
    E.require(report.get("status") == "TESTS_VERIFIED" and positive_count(report.get("tests_run")),
              "test baseline failed or ran no tests")
    E.require(report.get("inputs_unchanged") is True, "test source/fixtures changed")
    for field in ("assertion_failures", "runtime_errors", "skipped", "expected_failures", "unexpected_successes"):
        E.require(report.get(field) == [], "test run contains " + field)
    E.require(any(item.get("module") == "fill_gate" and item.get("sha256") == expected_core
                  for item in report.get("compiled_sources", [])), "test runner did not compile the expected core source")
    return {"tests_run": report["tests_run"], "suite_sha256": report.get("suite_sha256"),
            "assertion_failures": 0, "runtime_errors": 0, "skipped": 0}


def validate_cases(report, kind, hashes, output=None):
    cases = report.get("cases")
    E.require(type(cases) is list and positive_count(report.get("cases_total"))
              and len(cases) == report["cases_total"] and report.get("cases_verified") == len(cases),
              "case inventory is empty or differs from verified count")
    if kind == "smoke":
        E.require(report.get("status") == "LOCAL_SMOKE_VERIFIED" and report.get("all_expectations_met") is True
                  and report.get("source_unchanged") is True and report.get("failures") == [], "CLI smoke did not verify")
        E.require(report.get("source_sha256", {}).get("fill_gate.py") == hashes["fill_gate.py"], "smoke used a different core")
        for path, digest in report.get("fixture_sha256", {}).items():
            E.require(hashes.get(path) == digest, "smoke fixture differs: " + path)
        for case in cases:
            E.require(case.get("expectations_met") is True and case.get("timed_out") is False
                      and case.get("output_truncated") is False and not case.get("launch_error"), "CLI smoke case did not complete")
            E.require(case.get("returncode") == case.get("expected", {}).get("exit"), "CLI exit differs from expected")
            E.require(type(case.get("checks")) is list and bool(case["checks"])
                      and all(item.get("met") is True for item in case["checks"]), "CLI smoke checks missing or failed")
            E.require(case.get("report", {}).get("execution_verified") is False
                      and case["report"].get("trace_complete") is False, "CLI falsely claimed execution/completeness")
    elif kind == "runner":
        E.require(report.get("status") == "RUNNER_ISOLATION_VERIFIED" and report.get("all_checks_met") is True
                  and report.get("inputs_unchanged") is True, "runner isolation probes did not verify")
        E.require(report.get("core_sha256") == hashes["fill_gate.py"]
                  and report.get("runner_sha256") == hashes["test_runner.py"], "runner probe used different source")
        expected_labels = {"root_stdlib_shadow", "test_directory_stdlib_shadow", "core_cached_bytecode",
                           "helper_cached_bytecode", "missing_stdlib_registry"}
        E.require({case.get("case") for case in cases} == expected_labels and len(cases) == len(expected_labels),
                  "runner probe inventory differs from required successful and blocked cases")
        log_name = report.get("log_directory")
        E.require(output is not None and type(log_name) is str and Path(log_name).name == log_name,
                  "runner probe log directory is unavailable")
        for case in cases:
            expected = {"returncode": 0, "status": "TESTS_VERIFIED", "tests_run": 1, "capability_code": None}
            blocked = case["case"] == "missing_stdlib_registry"
            if blocked:
                expected = {"returncode": 2, "status": "CAPABILITY_BLOCKED", "tests_run": 0,
                            "capability_code": "STDLIB_REGISTRY_UNAVAILABLE"}
            runtime = case.get("runtime", {})
            E.require(case.get("expected") == expected and runtime.get("returncode") == expected["returncode"]
                      and runtime.get("timed_out") is False
                      and not any(runtime.get(key) for key in ("launch_error", "stdout_capture_error", "stderr_capture_error")),
                      "runner probe exit differs from the case contract")
            E.require(case.get("expectations_met") is True and type(case.get("checks")) is dict and bool(case["checks"])
                      and all(value is True for value in case["checks"].values()), "runner probe failed")
            filename = case.get("test_report_file")
            E.require(type(filename) is str and Path(filename).name == filename, "invalid runner test report path")
            raw = E.read_regular(output / log_name / filename)
            E.require(E.sha256(raw) == case.get("test_report_sha256"), "runner test report bytes changed")
            tests = E.json.loads(raw)
            E.require(all(tests.get(key) == expected[key] for key in ("status", "tests_run", "capability_code"))
                      and tests.get("inputs_unchanged") is True, "runner probe status/count/capability differs")
            E.require(all(tests.get(key) == [] for key in ("assertion_failures", "runtime_errors", "skipped",
                                                         "expected_failures", "unexpected_successes")),
                      "runner probe encountered an assertion, runtime error or skipped test")
            if blocked:
                E.require(tests.get("compiled_sources") == []
                          and tests.get("runner_capability", {}).get("stdlib_registry_available") is False,
                          "capability absence did not block before source execution")
            else:
                E.require(any(item.get("module") == "fill_gate" and item.get("sha256") == hashes["fill_gate.py"]
                              for item in tests.get("compiled_sources", [])), "runner probe did not compile the expected core")
    else:
        E.require(report.get("status") == "SYNTHETIC_PATTERNS_OBSERVED" and report.get("all_expectations_met") is True
                  and report.get("inputs_unchanged") is True, "synthetic pattern observations did not match")
        E.require(report.get("source_sha256", {}).get("fill_gate.py") == hashes["fill_gate.py"], "patterns used a different core")
        E.require(all(item.get("expectations_met") is True for item in cases), "synthetic pattern contrast failed")
    return {"cases_verified": len(cases), "cases_total": len(cases), "scope": kind}


def validate_mutations(report, output, expected_core):
    E.require(report.get("status") == "TARGETED_MUTATIONS_VERIFIED" and report.get("all_mutants_killed") is True,
              "mutation campaign did not kill every targeted mutant")
    E.require(positive_count(report.get("total")) and report.get("total") == report.get("killed") == report.get("attempted"),
              "mutation totals differ or no mutants ran")
    E.require(report.get("survived") == report.get("invalid") == report.get("timeouts") == 0
              and report.get("inputs_unchanged") is True and report.get("source_sha256") == expected_core,
              "mutation report contains survivors/invalid runs/source changes")
    baseline = report.get("baseline", {})
    E.require(E.runtime_ok(baseline.get("runtime", {})), "mutation baseline subprocess failed")
    baseline_tests = baseline.get("test_report", {})
    validate_tests(baseline_tests, expected_core)
    mutants = report.get("mutants")
    E.require(type(mutants) is list and len(mutants) == report["total"], "mutant inventory incomplete")
    log_name = report.get("log_directory")
    E.require(type(log_name) is str and Path(log_name).name == log_name, "invalid mutation log path")
    for mutant in mutants:
        runtime, tests = mutant.get("runtime", {}), mutant.get("test_summary", {})
        E.require(mutant.get("outcome") == "KILLED" and runtime.get("returncode") == 1
                  and runtime.get("timed_out") is False and tests.get("status") == "ASSERTION_FAILURE",
                  "mutant was not killed by an actual assertion-failure run")
        E.require(bool(mutant.get("assertion_failures")) and mutant.get("runtime_errors") == []
                  and tests.get("inputs_unchanged") is True and tests.get("tests_run") == baseline_tests["tests_run"]
                  and tests.get("suite_sha256") == baseline_tests["suite_sha256"], "mutation ran a different/incomplete/erroring suite")
        filename = runtime.get("test_report_file")
        E.require(type(filename) is str and Path(filename).name == filename, "invalid mutant test report path")
        raw = E.read_regular(output / log_name / filename)
        E.require(E.sha256(raw) == runtime.get("test_report_sha256"), "mutant test report bytes changed")
    return {"total": report["total"], "killed": report["killed"], "survived": 0, "invalid": 0, "timeouts": 0,
            "counting": "Compiled source candidates; same full suite; assertion failures only."}


def run(root, output, timeout):
    started = time.monotonic()
    summary = {"schema": "fill-gate/reproduction-evidence/v1", "started_at_utc": E.utc_now(),
               "python": sys.version, "python_executable": sys.executable, "platform": platform.platform(),
               "status": "RUNNING", "execution_acceptance": "NOT YET ACCEPTED", "execution_verified": False,
               "trace_complete": False, "offline": True, "stages": [], "limitations": LIMITATIONS}
    summary_path = output / "summary.json"
    E.write_json(summary_path, summary)
    before = None
    try:
        before = E.snapshot_inputs(root)
        summary["input_inventory_before"] = before
        hashes = {item["path"]: item["sha256"] for item in before}
        for filename in ("test_runner.py", "mutation.py", "smoke.py", "runner_probe.py", "baseline_probe.py", "reproduce.py"):
            E.require(filename in hashes, "required reproduction source is missing: " + filename)
        with tempfile.TemporaryDirectory(prefix="fill-gate-reproduce-") as temporary:
            source = Path(temporary) / "source"
            copied = E.snapshot_inputs(root, source)
            E.require(copied == before, "source changed while preparing clean execution copy")
            stages = [
                ("tests", "test_runner.py", "--output", "tests.json", lambda r: validate_tests(r, hashes["fill_gate.py"])),
                ("runner_isolation", "runner_probe.py", "--output", "runner_isolation.json", lambda r: validate_cases(r, "runner", hashes, output)),
                ("cli_smoke", "smoke.py", "--out", "smoke.json", lambda r: validate_cases(r, "smoke", hashes)),
                ("synthetic_patterns", "baseline_probe.py", "--output", "synthetic_patterns.json", lambda r: validate_cases(r, "patterns", hashes)),
                ("mutations", "mutation.py", "--output", "mutations.json", lambda r: validate_mutations(r, output, hashes["fill_gate.py"])),
            ]
            for name, script, flag, filename, validate in stages:
                print("START " + name, flush=True)
                target = output / filename
                command = [sys.executable, "-I", "-B", str(source / script), flag, str(target)]
                runtime = E.run_command(command, source, output, name, timeout)
                item = {"stage": name, "runtime": runtime,
                        "portable_command": "python3 -I -B " + script + " " + flag + " OUTPUT/" + filename}
                try:
                    E.require(E.runtime_ok(runtime), "subprocess failed, timed out or output capture failed")
                    raw = E.read_regular(target)
                    report = E.json.loads(raw)
                    item["report_file"], item["report_sha256"] = filename, E.sha256(raw)
                    item["validated_result"] = validate(report)
                    item["validated"] = True
                except (E.EvidenceError, OSError, ValueError, TypeError, KeyError) as exc:
                    item.update(validated=False, validation_error=str(exc))
                summary["stages"].append(item)
                E.write_json(output / (name + ".runtime.json"), item)
                E.write_json(summary_path, summary)
                print(("VERIFIED " if item["validated"] else "FAILED ") + name, flush=True)
            E.require(E.snapshot_inputs(source) == before, "executed source/fixtures changed during reproduction")
            summary["staged_inputs_unchanged"] = True
        E.require(len(summary["stages"]) == 5 and all(stage["validated"] for stage in summary["stages"]),
                  "one or more required reproduction stages did not validate")
        summary["status"] = "LOCAL_CHECKS_VERIFIED"
    except (E.EvidenceError, OSError, ValueError, TypeError, KeyError) as exc:
        summary.update(status="NOT YET ACCEPTED", failure=str(exc))
    finally:
        try:
            after = E.snapshot_inputs(root)
            summary["input_inventory_after"] = after
            summary["inputs_unchanged"] = before is not None and before == after
            E.require(summary["inputs_unchanged"], "original source/fixture inventory changed during reproduction")
        except (E.EvidenceError, OSError) as exc:
            summary.update(status="NOT YET ACCEPTED", inputs_unchanged=False, input_check_error=str(exc))
        summary["finished_at_utc"] = E.utc_now()
        summary["duration_seconds"] = round(time.monotonic() - started, 6)
        summary["validated_stages"] = sum(stage["validated"] for stage in summary["stages"])
        summary["stage_count"] = len(summary["stages"])
        try:
            summary["evidence_inventory"] = [{"path": path.relative_to(output).as_posix(),
                "bytes": path.stat().st_size, "sha256": E.sha256(E.read_regular(path))}
                for path in sorted(output.rglob("*")) if path.is_file() and path != summary_path]
        except (E.EvidenceError, OSError) as exc:
            summary.update(status="NOT YET ACCEPTED", evidence_inventory_error=str(exc))
        E.write_json(summary_path, summary)
    return summary


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--stage-timeout", type=int, default=180)
    args = parser.parse_args(argv)
    root = Path(__file__).absolute().parent
    try:
        E.require(sys.flags.isolated == 1 and sys.flags.optimize == 0, "invoke python3 -I -B reproduce.py")
        E.require(1 <= args.stage_timeout <= 180, "stage timeout must be between 1 and 180 seconds")
        label = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ") + "-" + uuid.uuid4().hex[:8]
        output = (args.output or (root.parent / (root.name + "-evidence-" + label))).absolute()
        E.outside_source(root, output)
        E.require(not output.is_symlink(), "output must not be a symlink")
        E.require(not output.exists() or (output.is_dir() and not any(output.iterdir())),
                  "output must be new or empty; archived evidence will not be overwritten")
        output.mkdir(parents=True, exist_ok=True, mode=0o700)
        summary = run(root, output, args.stage_timeout)
        print(E.json.dumps({key: summary[key] for key in ("status", "validated_stages", "stage_count", "inputs_unchanged", "execution_acceptance")}))
        print(str(output / "summary.json"))
        return 0 if summary["status"] == "LOCAL_CHECKS_VERIFIED" else 1
    except (E.EvidenceError, OSError, ValueError) as exc:
        print(E.json.dumps({"status": "BLOCKED", "detail": str(exc)}), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
