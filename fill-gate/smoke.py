#!/usr/bin/env python3
"""Run isolated, real CLI checks for the standalone fill-gate implementation.

  python3 -I -B smoke.py --out /new/location/smoke.json

Synthetic fixtures exercise numeric classification and input parsing. This is
not evidence that any quote or fill occurred or that a live adapter was tested.
Only the explicit minimal child environment is recorded; no inherited secrets
are copied into the report.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
from fractions import Fraction
import hashlib
import json
import os
from pathlib import Path
import platform
import signal
import stat
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parent
TIMEOUT_SECONDS = 10
MAX_CAPTURE_BYTES = 1024 * 1024
SHADOW_MARKER = "FILL_GATE_SHADOW_JSON_IMPORTED"
SHADOW_SOURCE = 'raise RuntimeError("' + SHADOW_MARKER + '")\n'
CHILD_ENV = {"PATH": os.defpath, "LANG": "C", "LC_ALL": "C"}

# Expected arithmetic comes from the fixture's decimal lexemes, independently
# of fill_gate.py. Fractions also permit exact decimal/scientific/rational
# strings in diagnostic output without a binary-float comparison in this test.
CASES = (
    {"name": "exact_and_worse_fills_both_sides", "quotes": "quotes.csv", "fills": "fills_exact.jsonl", "exit": 0,
     "ids": ("buy-at-ask", "sell-at-bid", "buy-worse", "sell-worse")},
    {"name": "buy_float_tail_classify", "quotes": "quotes.csv", "fills": "fills_float_tail_buy.jsonl", "exit": 3,
     "ids": ("tail-buy",), "row_status": "NUMERIC_AMBIGUITY", "improvement": "0.0000000000000005", "bounded_roundoff": True},
    {"name": "buy_float_tail_explicit_float64", "quotes": "quotes.csv", "fills": "fills_float_tail_buy.jsonl", "exit": 0,
     "args": ("--numeric-policy", "float64"), "ids": ("tail-buy",), "row_status": "ROUNDOFF_ALLOWED",
     "improvement": "0.0000000000000005", "bounded_roundoff": True},
    {"name": "buy_float_tail_strict", "quotes": "quotes.csv", "fills": "fills_float_tail_buy.jsonl", "exit": 1,
     "args": ("--numeric-policy", "strict"), "ids": ("tail-buy",), "improvement": "0.0000000000000005"},
    {"name": "sell_float_tail_classify", "quotes": "quotes.csv", "fills": "fills_float_tail_sell.jsonl", "exit": 3,
     "ids": ("tail-sell",), "row_status": "NUMERIC_AMBIGUITY", "improvement": "0.0000000000000006", "bounded_roundoff": True},
    {"name": "sell_float_tail_explicit_float64", "quotes": "quotes.csv", "fills": "fills_float_tail_sell.jsonl", "exit": 0,
     "args": ("--numeric-policy", "float64"), "ids": ("tail-sell",), "row_status": "ROUNDOFF_ALLOWED",
     "improvement": "0.0000000000000006", "bounded_roundoff": True},
    {"name": "sell_float_tail_strict", "quotes": "quotes.csv", "fills": "fills_float_tail_sell.jsonl", "exit": 1,
     "args": ("--numeric-policy", "strict"), "ids": ("tail-sell",), "improvement": "0.0000000000000006"},
    {"name": "real_improvement_both_sides_rejected", "quotes": "quotes.csv", "fills": "fills_real_improvement.jsonl", "exit": 1,
     "ids": ("real-buy-improvement", "real-sell-improvement"), "improvement": "0.01"},
    {"name": "explicit_exact_tolerance_boundary", "quotes": "quotes.csv", "fills": "fills_real_improvement.jsonl", "exit": 0,
     "args": ("--tolerance", "0.01"), "ids": ("real-buy-improvement", "real-sell-improvement"),
     "improvement": "0.01", "tolerance": "0.01"},
    {"name": "utf8_bom_csv_accepted", "quotes": "quotes_bom.csv", "fills": "fills_exact.jsonl", "exit": 0,
     "ids": ("buy-at-ask", "sell-at-bid", "buy-worse", "sell-worse")},
    {"name": "normalized_reordered_csv_header", "quotes": "quotes_reordered.csv", "fills": "fills_exact.jsonl", "exit": 0,
     "ids": ("buy-at-ask", "sell-at-bid", "buy-worse", "sell-worse")},
    {"name": "normalized_header_collision_rejected", "quotes": "quotes_duplicate_header.csv", "fills": "fills_exact.jsonl", "exit": 2},
    {"name": "duplicate_root_json_key_rejected", "quotes": "quotes.csv", "fills": "fills_duplicate_root.jsonl", "exit": 2},
    {"name": "duplicate_nested_json_key_rejected", "quotes": "quotes.csv", "fills": "fills_duplicate_nested.jsonl", "exit": 2},
    {"name": "duplicate_escaped_json_key_rejected", "quotes": "quotes.csv", "fills": "fills_duplicate_escaped.jsonl", "exit": 2},
    {"name": "duplicate_nested_escaped_json_key_rejected", "quotes": "quotes.csv", "fills": "fills_duplicate_nested_escaped.jsonl", "exit": 2},
    {"name": "late_invalid_record_rejects_whole_input", "quotes": "quotes.csv", "fills": "fills_late_invalid.jsonl", "exit": 2},
    {"name": "empty_fills_do_not_pass", "quotes": "quotes.csv", "fills": "fills_empty.jsonl", "exit": 2},
    {"name": "blank_fills_do_not_pass", "quotes": "quotes.csv", "fills": "fills_blank.jsonl", "exit": 2},
    {"name": "empty_quotes_do_not_pass", "quotes": "quotes_empty.csv", "fills": "fills_exact.jsonl", "exit": 2},
    {"name": "header_only_quotes_do_not_pass", "quotes": "quotes_header_only.csv", "fills": "fills_exact.jsonl", "exit": 2},
    {"name": "isolated_startup_ignores_shadow_json", "quotes": "quotes.csv", "fills": "fills_exact.jsonl", "exit": 0,
     "ids": ("buy-at-ask", "sell-at-bid", "buy-worse", "sell-worse"), "shadow": True},
)


def utc_now():
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def sha256(raw):
    return hashlib.sha256(raw).hexdigest()


def regular_bytes(path):
    attributes = path.lstat()
    if not stat.S_ISREG(attributes.st_mode) or attributes.st_size > MAX_CAPTURE_BYTES:
        raise ValueError("fixture/source must be a bounded regular file: " + str(path))
    data = path.read_bytes()
    if len(data) > MAX_CAPTURE_BYTES:
        raise ValueError("fixture/source grew past the read limit: " + str(path))
    return data


def unique_pairs(items):
    output = {}
    for key, value in items:
        if key in output:
            raise ValueError("duplicate report key: " + key)
        output[key] = value
    return output


def reject_constant(value):
    raise ValueError("nonfinite number in CLI report: " + value)


def check(case, label, condition, detail=None):
    record = {"check": label, "met": condition is True}
    if detail is not None:
        record["detail"] = detail
    case["checks"].append(record)


def inspect_output(observed, expected):
    check(observed, "child_started", "launch_error" not in observed)
    check(observed, "within_timeout", observed["timed_out"] is False)
    check(observed, "complete_output_captured", not observed["output_truncated"])
    check(observed, "expected_process_exit", observed.get("returncode") == expected["exit"],
          {"expected": expected["exit"], "actual": observed.get("returncode")})
    try:
        report = json.loads(observed["stdout"], object_pairs_hook=unique_pairs, parse_constant=reject_constant)
        if type(report) is not dict:
            raise ValueError("CLI output must be an object")
    except (ValueError, RecursionError) as exc:
        check(observed, "structured_json_report", False, str(exc))
        return
    check(observed, "structured_json_report", True)
    observed["report"] = report
    check(observed, "reported_exit_matches_actual_exit", type(report.get("exit_code")) is int
          and report["exit_code"] == observed.get("returncode"))
    check(observed, "status_is_explicit", type(report.get("status")) is str and bool(report["status"]))
    check(observed, "acceptance_matches_expected_scope", report.get("accepted") is (expected["exit"] == 0))
    check(observed, "does_not_claim_real_execution", report.get("execution_verified") is False)
    check(observed, "does_not_claim_complete_trace", report.get("trace_complete") is False)
    rows = report.get("results")
    check(observed, "results_are_explicit_list", type(rows) is list)
    if type(rows) is not list:
        return
    if "ids" in expected:
        actual_ids = [row.get("fill_id") if type(row) is dict else None for row in rows]
        check(observed, "all_expected_fills_reported_once", actual_ids == list(expected["ids"]),
              {"expected": list(expected["ids"]), "actual": actual_ids})
    for index, row in enumerate(rows):
        if type(row) is not dict:
            check(observed, "row_is_object_" + str(index), False)
            continue
        for field in ("fill_id", "status", "exact_improvement", "roundoff_bound", "tolerance"):
            check(observed, "row_" + str(index) + "_" + field + "_string", type(row.get(field)) is str)
        if "row_status" in expected:
            check(observed, "row_classification_" + str(index), row.get("status") == expected["row_status"],
                  {"expected": expected["row_status"], "actual": row.get("status")})
        try:
            delta = Fraction(row["exact_improvement"])
            bound = Fraction(row["roundoff_bound"])
            tolerance = Fraction(row["tolerance"])
        except (KeyError, TypeError, ValueError, ZeroDivisionError) as exc:
            check(observed, "exact_numeric_diagnostics_" + str(index), False, str(exc))
            continue
        check(observed, "exact_numeric_diagnostics_" + str(index), True)
        if "improvement" in expected:
            check(observed, "exact_improvement_preserved_" + str(index), delta == Fraction(expected["improvement"]))
        check(observed, "explicit_tolerance_preserved_" + str(index), tolerance == Fraction(expected.get("tolerance", "0")))
        if expected.get("bounded_roundoff"):
            check(observed, "roundoff_candidate_stays_under_absolute_cap_" + str(index),
                  0 < delta <= bound <= Fraction("1e-12"))
    if expected.get("shadow"):
        check(observed, "shadow_import_marker_absent", SHADOW_MARKER not in observed["stdout"]
              and SHADOW_MARKER not in observed["stderr"])


def run_case(base, source, fixture_bytes, expected):
    directory = base / expected["name"]
    directory.mkdir()
    target = directory / "fill_gate.py"
    target.write_bytes(source)
    quote = directory / "quotes.csv"
    fills = directory / "fills.jsonl"
    quote.write_bytes(fixture_bytes[expected["quotes"]])
    fills.write_bytes(fixture_bytes[expected["fills"]])
    cwd = directory / "cwd"
    cwd.mkdir()
    auxiliary = {}
    if expected.get("shadow"):
        for shadow in (directory / "json.py", cwd / "json.py"):
            shadow.write_text(SHADOW_SOURCE, encoding="utf-8")
            auxiliary[str(shadow.relative_to(directory))] = sha256(shadow.read_bytes())
    command = [sys.executable, "-I", "-B", str(target), str(quote), str(fills), "--json"]
    command += list(expected.get("args", ()))
    before = {"fill_gate.py": sha256(source), "quotes.csv": sha256(quote.read_bytes()), "fills.jsonl": sha256(fills.read_bytes())}
    observed = {"name": expected["name"], "expected": dict(expected), "command": command,
                "cwd": str(cwd), "environment": dict(CHILD_ENV), "started_at_utc": utc_now(),
                "timeout_seconds": TIMEOUT_SECONDS, "timed_out": False, "checks": [],
                "input_sha256_before": before, "auxiliary_fixture_sha256": auxiliary,
                "stdout": "", "stderr": "", "output_truncated": False, "returncode": None}
    started = time.monotonic()
    stdout = stderr = b""
    try:
        process = subprocess.Popen(command, cwd=str(cwd), env=CHILD_ENV, stdin=subprocess.DEVNULL,
                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE, close_fds=True,
                                   start_new_session=(os.name == "posix"))
        try:
            stdout, stderr = process.communicate(timeout=TIMEOUT_SECONDS)
        except subprocess.TimeoutExpired:
            observed["timed_out"] = True
            if os.name == "posix":
                os.killpg(process.pid, signal.SIGKILL)
            else:
                process.kill()
            stdout, stderr = process.communicate(timeout=5)
        observed["returncode"] = process.returncode
    except (OSError, subprocess.SubprocessError) as exc:
        observed["launch_error"] = str(exc)
    observed["finished_at_utc"] = utc_now()
    observed["duration_seconds"] = round(time.monotonic() - started, 6)
    for name, raw in (("stdout", stdout), ("stderr", stderr)):
        observed[name + "_bytes"] = len(raw)
        observed[name + "_sha256"] = sha256(raw)
        if len(raw) > MAX_CAPTURE_BYTES:
            observed["output_truncated"] = True
        observed[name] = raw[:MAX_CAPTURE_BYTES].decode("utf-8", errors="replace")
    try:
        after = {"fill_gate.py": sha256(regular_bytes(target)), "quotes.csv": sha256(regular_bytes(quote)),
                 "fills.jsonl": sha256(regular_bytes(fills))}
    except (ValueError, OSError) as exc:
        after = {"read_error": str(exc)}
    observed["input_sha256_after"] = after
    check(observed, "source_and_input_files_unchanged", after == before)
    inspect_output(observed, expected)
    observed["expectations_met"] = bool(observed["checks"]) and all(item["met"] for item in observed["checks"])
    return observed


def run_smoke():
    started = utc_now()
    source = regular_bytes(ROOT / "fill_gate.py")
    own_source = regular_bytes(Path(__file__).resolve())
    names = sorted({case["quotes"] for case in CASES} | {case["fills"] for case in CASES})
    fixtures = {name: regular_bytes(ROOT / "examples" / name) for name in names}
    report = {"schema": "fill-gate/smoke-evidence/v1", "started_at_utc": started,
              "source_sha256": {"fill_gate.py": sha256(source), "smoke.py": sha256(own_source)},
              "fixture_sha256": {"examples/" + name: sha256(raw) for name, raw in fixtures.items()},
              "runtime": {"python": sys.version, "executable": sys.executable, "platform": platform.platform()},
              "execution_verified": False, "trace_complete": False,
              "scope": "Synthetic offline arithmetic, bounded roundoff classification, and input-parser CLI behavior.",
              "provenance": "New standalone implementation; no original fill-gate ZIP or source was available for comparison.",
              "limitations": [
                  "Live quote/fill identity, authentication, freshness, liquidity and execution are NOT YET ACCEPTED.",
                  "Compatibility with any unseen original fill-gate release is NOT YET ACCEPTED.",
                  "The policy models taker fills without price improvement; actual markets can have legitimate improvement.",
                  "Cross-platform/runtime behavior beyond this recorded environment is NOT YET ACCEPTED.",
              ]}
    with tempfile.TemporaryDirectory(prefix="fill-gate-smoke-") as directory:
        report["cases"] = [run_case(Path(directory), source, fixtures, expected) for expected in CASES]
    report["source_unchanged"] = sha256(regular_bytes(ROOT / "fill_gate.py")) == report["source_sha256"]["fill_gate.py"]
    report["cases_total"] = len(report["cases"])
    report["cases_verified"] = sum(case["expectations_met"] for case in report["cases"])
    report["failures"] = [{"case": case["name"], "failed_checks": [item for item in case["checks"] if not item["met"]]}
                          for case in report["cases"] if not case["expectations_met"]]
    report["all_expectations_met"] = report["source_unchanged"] and report["cases_verified"] == len(CASES) and bool(CASES)
    report["status"] = "LOCAL_SMOKE_VERIFIED" if report["all_expectations_met"] else "NOT YET ACCEPTED"
    report["finished_at_utc"] = utc_now()
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, help="write full evidence JSON to this file")
    args = parser.parse_args(argv)
    try:
        report = run_smoke()
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        report = {"schema": "fill-gate/smoke-evidence/v1", "status": "NOT YET ACCEPTED",
                  "all_expectations_met": False, "cases_total": len(CASES), "cases_verified": 0,
                  "failures": [{"stage": "smoke_setup", "error": str(exc)}],
                  "execution_verified": False, "trace_complete": False}
    encoded = json.dumps(report, indent=2, sort_keys=True, allow_nan=False) + "\n"
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(encoded, encoding="utf-8")
        print(json.dumps({"status": report["status"], "all_expectations_met": report["all_expectations_met"],
                          "cases_total": report["cases_total"], "cases_verified": report["cases_verified"],
                          "evidence_file": str(args.out.absolute()), "evidence_sha256": sha256(encoded.encode("utf-8")),
                          "execution_verified": False, "trace_complete": False}, indent=2, sort_keys=True))
    else:
        print(encoded, end="")
    return 0 if report["all_expectations_met"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
