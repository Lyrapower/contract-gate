#!/usr/bin/env python3
"""Targeted semantic source mutations with assertion-only kill accounting.

  python3 -I -B mutation.py --output /outside/source/mutations.json

Each candidate is a complete fresh source/fixture copy. The same full test suite
must run without import/runtime errors or skips. Syntax errors, wrong targets,
timeouts, missing reports, and changed tests are INVALID, never killed mutants.
The scope is this new standalone implementation, not an unseen historical file.
"""

import argparse
from pathlib import Path
import platform
import sys
import tempfile
import types


def infrastructure():
    path = Path(__file__).absolute().parent / "test_runner.py"
    module = types.ModuleType("_fill_gate_evidence")
    module.__file__ = str(path)
    sys.modules[module.__name__] = module
    exec(compile(path.read_bytes(), str(path), "exec", dont_inherit=True, optimize=0), module.__dict__)
    return module


E = infrastructure()


def change(identifier, category, description, old, new, count=1):
    return {"id": identifier, "category": category, "description": description,
            "changes": [{"before": old, "after": new, "expected_occurrences": count}]}


MUTANTS = [
    change("N01", "numeric", "reverse buy/sell improvement directions",
           'improvement = reference - price if fill["side"] == "buy" else price - reference',
           'improvement = price - reference if fill["side"] == "buy" else reference - price'),
    change("N02", "numeric", "round decimal tokens through the ambient Decimal context",
           '    return token\n\n\ndef _number(', '    return str(+dec)\n\n\ndef _number('),
    change("N03", "numeric", "silently accept default numerical ambiguity",
           'status = "ROUNDOFF_ALLOWED" if numeric_policy == "float64" else "NUMERIC_AMBIGUITY"',
           'status = "ROUNDOFF_ALLOWED"'),
    change("N04", "numeric", "allow roundoff in strict policy",
           '(Fraction(0), "strict_policy") if numeric_policy == "strict" else _roundoff_bound(price, reference, cap)',
           '(Fraction(0), "strict_policy") if False else _roundoff_bound(price, reference, cap)'),
    change("N05", "numeric", "ignore the explicitly selected float64 allowance",
           'status = "ROUNDOFF_ALLOWED" if numeric_policy == "float64" else "NUMERIC_AMBIGUITY"',
           'status = "NUMERIC_AMBIGUITY"'),
    change("N06", "numeric", "double the declared four-ULP allowance", 'ROUNDOFF_ULPS = 4', 'ROUNDOFF_ULPS = 8'),
    change("N07", "numeric", "use the smaller operand ULP at a binary exponent boundary",
           'band = ROUNDOFF_ULPS * max(Fraction(math.ulp(binary_price)),',
           'band = ROUNDOFF_ULPS * min(Fraction(math.ulp(binary_price)),'),
    change("N08", "numeric", "remove the entire-ULP-band cap", 'if band > cap:', 'if False:'),
    change("N09", "numeric", "clamp an excessive ULP band to the cap instead of refusing it",
           'return Fraction(0), "ulp_band_exceeds_cap"', 'return cap, "ulp_band_exceeds_cap"'),
    change("N10", "numeric", "permit zero/subnormal operands to receive a rounding allowance",
           'if binary_price < sys.float_info.min or binary_reference < sys.float_info.min:', 'if False:'),
    change("N11", "numeric", "accept a delta beyond the four-ULP boundary",
           'elif band > 0 and improvement - tol <= band:', 'elif band > 0 and improvement - tol <= band * 2:'),
    change("N12", "numeric", "make the supported four-ULP boundary exclusive",
           'elif band > 0 and improvement - tol <= band:', 'elif band > 0 and improvement - tol < band:'),
    change("N13", "numeric", "make the explicit economic tolerance boundary exclusive",
           'elif improvement <= tol:', 'elif improvement < tol:'),
    change("N14", "numeric", "add an undeclared whole price unit to economic tolerance",
           'elif improvement <= tol:', 'elif improvement <= tol + 1:'),
    change("N15", "numeric", "compare the full delta instead of its residual above explicit tolerance",
           'elif band > 0 and improvement - tol <= band:', 'elif band > 0 and improvement <= band:'),
    change("N16", "numeric", "reject an entire ULP band exactly equal to its permitted cap",
           'if band > cap:', 'if band >= cap:'),
    change("N17", "numeric", "accept implicit binary floats in the exact-decimal API",
           'if type(value) not in (str, int, Decimal):', 'if type(value) not in (str, int, Decimal, float):'),
    change("N18", "numeric", "remove nonnegative/positive input bounds",
           'if result < 0 or (positive and result == 0):', 'if False:'),
    change("N19", "numeric", "allow the first out-of-range decimal exponent",
           'MAX_EXPONENT = 1000', 'MAX_EXPONENT = 1001'),
    change("N20", "numeric", "remove the decimal token-length bound",
           'len(token) > MAX_NUMBER_CHARS', 'False'),
    change("J01", "json", "replace the duplicate-aware JSON hook with last-wins dict",
           'object_pairs_hook=_unique_object', 'object_pairs_hook=dict'),
    change("J02", "json", "disable duplicate decoded-key rejection at every depth",
           'if key in result:', 'if False:'),
    change("J03", "json", "turn nonfinite JSON constants into null without rejecting them",
           'raise InputError("non-finite JSON number: " + token)', 'return None'),
    change("J04", "json", "remove the pre-decoder nesting-depth bound", 'if depth > MAX_DEPTH:', 'if False:'),
    change("J05", "json", "count Unicode characters instead of encoded UTF-8 bytes",
           'size = len(text.encode("utf-8"))', 'size = len(text)'),
    change("J06", "json", "disable bounded input-size checks", 'if size > limit:', 'if False:'),
    change("J07", "json", "omit validation of decoded Unicode surrogates",
           '    _valid_unicode(value)\n    return value', '    return value'),
    change("C01", "csv", "remove support for one initial CSV BOM",
           '_utf8_size(text, MAX_FILE_BYTES, "quote file")\n    if text.startswith("\\ufeff"):',
           '_utf8_size(text, MAX_FILE_BYTES, "quote file")\n    if False:'),
    change("C02", "csv", "silently strip noninitial and repeated CSV BOM characters",
           '_utf8_size(text, MAX_FILE_BYTES, "quote file")\n',
           '_utf8_size(text, MAX_FILE_BYTES, "quote file")\n    text = text.replace("\\ufeff", "")\n'),
    change("C03", "csv", "allow duplicate CSV columns after normalization",
           'if len(header) != len(set(header)):', 'if False:'),
    change("C04", "csv", "allow excess CSV values to be dropped by zip",
           'if len(row) != len(header):', 'if False:'),
    change("C05", "csv", "overwrite earlier quotes with the same identifier",
           'if record["quote_id"] in quotes:', 'if False:'),
    change("C06", "csv", "accept a header-only quote dataset", 'if not quotes:', 'if False:'),
    change("P01", "records", "silently skip blank JSONL records",
           'raise InputError("blank JSONL record at line %d" % line_number)', 'continue'),
    change("P02", "records", "allow duplicate fill identifiers in parser and direct evaluator",
           'if record["fill_id"] in seen:', 'if False:', count=2),
    change("P03", "records", "ignore unknown fill fields",
           'or set(record) - FILL_FIELDS:', 'or False:'),
    change("P04", "records", "allow nonobject metadata",
           'if "metadata" in record and type(record["metadata"]) is not dict:', 'if False:'),
    change("P05", "records", "allow crossed quotes", 'if bid > ask:', 'if False:'),
    change("P06", "records", "allow an unsupported side enum",
           'if record["side"] not in ("buy", "sell"):', 'if False:'),
    change("P07", "records", "accept blank/noncanonical string identifiers",
           'ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:/-]{0,127}\\Z")',
           'ID_RE = re.compile(r".*\\Z")'),
    change("L01", "cli", "return success for real price-improvement violations",
           'exit_code = 1 if violations else (3 if ambiguous else 0)',
           'exit_code = 0 if violations else (3 if ambiguous else 0)'),
    change("L02", "cli", "return success for unresolved numerical ambiguity",
           'exit_code = 1 if violations else (3 if ambiguous else 0)',
           'exit_code = 1 if violations else (0 if ambiguous else 0)'),
    change("L03", "cli", "return success for malformed input",
           '"status": "INPUT_ERROR", "exit_code": 2,', '"status": "INPUT_ERROR", "exit_code": 0,'),
    change("L04", "cli", "discard the report exit status at the CLI boundary",
           'return report["exit_code"]', 'return 0'),
    change("L05", "provenance", "claim unobserved execution was verified",
           '"execution_verified": False', '"execution_verified": True', count=2),
    change("L06", "provenance", "claim completeness of an unobserved trace",
           '"trace_complete": False', '"trace_complete": True', count=2),
    change("F01", "snapshot", "allow FIFO and other nonregular input descriptors",
           'if not stat.S_ISREG(before.st_mode):', 'if False:'),
    change("F02", "snapshot", "ignore observed in-place or pathname changes during input reading",
           'if _identity(before) != _identity(after) or _identity(after) != _identity(current):', 'if False:'),
    change("F03", "snapshot", "hash bytes other than the exact input that was read",
           '"sha256": hashlib.sha256(data).hexdigest()', '"sha256": hashlib.sha256(b"").hexdigest()'),
]


def _source_hash(report):
    return next((item["sha256"] for item in report.get("input_inventory_before", [])
                 if item["path"] == "fill_gate.py"), None)


def _valid_test_report(report, baseline=None, expected_source=None):
    valid = (type(report.get("tests_run")) is int and report["tests_run"] > 0
             and report.get("inputs_unchanged") is True
             and report.get("runtime_errors") == [] and report.get("skipped") == []
             and report.get("expected_failures") == [] and report.get("unexpected_successes") == [])
    if expected_source is not None:
        valid = valid and _source_hash(report) == expected_source
        valid = valid and any(item.get("module") == "fill_gate" and item.get("sha256") == expected_source
                              for item in report.get("compiled_sources", []))
    if baseline is not None:
        valid = valid and report["tests_run"] == baseline["tests_run"]
        valid = valid and report.get("suite_sha256") == baseline.get("suite_sha256")
        without_core = lambda values: [item for item in values if item["path"] != "fill_gate.py"]
        valid = valid and without_core(report.get("input_inventory_before", [])) == without_core(baseline["input_inventory_before"])
    return bool(valid)


def exercise(repo, logs, label, timeout):
    output = logs / (label + ".tests.json")
    command = [sys.executable, "-I", "-B", str(repo / "test_runner.py"), "--output", str(output)]
    runtime = E.run_command(command, repo, logs, label, timeout)
    try:
        report = E.read_json(output)
        runtime["test_report_file"] = output.name
        runtime["test_report_sha256"] = E.sha256(output.read_bytes())
    except (OSError, ValueError, E.EvidenceError) as exc:
        runtime["test_report_error"] = str(exc)
        report = {}
    return runtime, report


def run_campaign(root, output, timeout):
    before = E.snapshot_inputs(root)
    source = E.read_regular(root / "fill_gate.py").decode("utf-8")
    source_hash = E.sha256(source.encode("utf-8"))
    logs = output.with_suffix(".logs")
    E.require(not logs.exists(), "mutation log directory already exists")
    logs.mkdir(parents=True)
    report = {"schema": "fill-gate/mutation-evidence/v1", "started_at_utc": E.utc_now(),
              "python": sys.version, "platform": platform.platform(), "source_sha256": source_hash,
              "scope": "New standalone implementation; no historical candidate source was supplied.",
              "counting_rule": "compiled candidate; identical complete suite; assertion failures; zero runtime/import errors or skips; unchanged inputs",
              "status": "RUNNING", "total": len(MUTANTS), "attempted": 0, "killed": 0,
              "survived": 0, "invalid": 0, "timeouts": 0, "all_mutants_killed": False,
              "execution_verified": False, "trace_complete": False,
              "input_inventory_before": before, "log_directory": logs.name, "mutants": []}
    try:
        with tempfile.TemporaryDirectory(prefix="fill-gate-mutations-") as temporary:
            base = Path(temporary)
            baseline_repo = base / "baseline"
            E.snapshot_inputs(root, baseline_repo)
            runtime, baseline = exercise(baseline_repo, logs, "baseline", timeout)
            report["baseline"] = {"runtime": runtime, "test_report": baseline}
            E.require(E.runtime_ok(runtime) and baseline.get("status") == "TESTS_VERIFIED"
                      and _valid_test_report(baseline, expected_source=source_hash),
                      "unmutated baseline did not pass the complete test suite")
            for spec in MUTANTS:
                item = dict(spec)
                candidate = source
                item["started_at_utc"] = E.utc_now()
                try:
                    for replacement in spec["changes"]:
                        found = candidate.count(replacement["before"])
                        E.require(found == replacement["expected_occurrences"],
                                  "mutation target occurrence mismatch: expected %d, found %d" %
                                  (replacement["expected_occurrences"], found))
                        candidate = candidate.replace(replacement["before"], replacement["after"])
                    compile(candidate, "fill_gate.py", "exec", dont_inherit=True, optimize=0)
                except (E.EvidenceError, SyntaxError) as exc:
                    item.update(outcome="INVALID", reason=str(exc), executed=False)
                    report["invalid"] += 1
                else:
                    mutant_repo = base / spec["id"]
                    E.snapshot_inputs(baseline_repo, mutant_repo)
                    candidate_hash = E.sha256(candidate.encode("utf-8"))
                    (mutant_repo / "fill_gate.py").write_text(candidate, encoding="utf-8")
                    item.update(candidate_sha256=candidate_hash, compiled=True, executed=True)
                    report["attempted"] += 1
                    run, tests = exercise(mutant_repo, logs, spec["id"], timeout)
                    item["runtime"] = run
                    item["test_summary"] = {name: tests.get(name) for name in (
                        "status", "tests_run", "suite_sha256", "inputs_unchanged")}
                    item["assertion_failures"] = [entry["test"] for entry in tests.get("assertion_failures", [])]
                    item["runtime_errors"] = [entry["test"] for entry in tests.get("runtime_errors", [])]
                    clean_run = not any(run.get(field) for field in (
                        "launch_error", "stdout_capture_error", "stderr_capture_error", "test_report_error"))
                    if run["timed_out"]:
                        item["outcome"] = "TIMEOUT"
                        report["timeouts"] += 1
                    elif (clean_run and run["returncode"] == 1 and tests.get("status") == "ASSERTION_FAILURE"
                          and item["assertion_failures"] and _valid_test_report(tests, baseline, candidate_hash)):
                        item["outcome"] = "KILLED"
                        report["killed"] += 1
                    elif (E.runtime_ok(run) and tests.get("status") == "TESTS_VERIFIED"
                          and _valid_test_report(tests, baseline, candidate_hash)):
                        item["outcome"] = "SURVIVED"
                        report["survived"] += 1
                    else:
                        item["outcome"] = "INVALID"
                        report["invalid"] += 1
                item["finished_at_utc"] = E.utc_now()
                report["mutants"].append(item)
                print(spec["id"] + " " + item["outcome"] + " " + spec["description"], flush=True)
                E.write_json(output, report)
    except (E.EvidenceError, OSError, ValueError, KeyError) as exc:
        report.update(status="BLOCKED", blocked_reason=str(exc))
    finally:
        try:
            after = E.snapshot_inputs(root)
            report["input_inventory_after"] = after
            report["inputs_unchanged"] = before == after
        except (E.EvidenceError, OSError) as exc:
            report.update(inputs_unchanged=False, input_check_error=str(exc))
        report["all_mutants_killed"] = (report["killed"] == report["total"] and report["total"] > 0
            and report["invalid"] == report["survived"] == report["timeouts"] == 0 and report["inputs_unchanged"])
        if report["status"] != "BLOCKED":
            report["status"] = "TARGETED_MUTATIONS_VERIFIED" if report["all_mutants_killed"] else "NOT YET ACCEPTED"
        report["finished_at_utc"] = E.utc_now()
        E.write_json(output, report)
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--timeout", type=int, default=30, help="seconds per complete suite, 1 through 180")
    args = parser.parse_args(argv)
    root = Path(__file__).absolute().parent
    try:
        E.require(sys.flags.isolated == 1 and sys.flags.optimize == 0, "invoke python3 -I -B mutation.py")
        E.require(1 <= args.timeout <= 180, "timeout must be from 1 through 180 seconds")
        E.outside_source(root, args.output)
        E.require(not args.output.exists(), "mutation evidence file already exists")
        result = run_campaign(root, args.output.absolute(), args.timeout)
        print(E.json.dumps({key: result[key] for key in (
            "status", "total", "attempted", "killed", "survived", "invalid", "timeouts", "all_mutants_killed", "inputs_unchanged")}, sort_keys=True))
        return 0 if result["all_mutants_killed"] else 1
    except (E.EvidenceError, OSError, ValueError) as exc:
        print(E.json.dumps({"status": "BLOCKED", "detail": str(exc)}), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
