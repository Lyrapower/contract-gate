#!/usr/bin/env python3
"""Execute explicitly synthetic naive patterns beside the new standalone checker.

These snippets are examples of failure mechanisms, NOT retrieved v1.x source.
  python3 -I -B baseline_probe.py --output /outside/source/patterns.json
"""

import argparse
import csv
import io
import json
from pathlib import Path
import platform
import sys
import types


def load_source(name, path):
    module = types.ModuleType(name)
    module.__file__ = str(path)
    sys.modules[name] = module
    exec(compile(path.read_bytes(), str(path), "exec", dont_inherit=True, optimize=0), module.__dict__)
    return module


ROOT = Path(__file__).absolute().parent
E = load_source("_fill_pattern_evidence", ROOT / "test_runner.py")


def run(output):
    before = E.snapshot_inputs(ROOT)
    gate = load_source("_fill_pattern_gate", ROOT / "fill_gate.py")
    quotes = "quote_id,bid,ask\nq1,2.30,2.40\n"
    fill = '{"fill_id":"f1","quote_id":"q1","side":"buy","price":"2.3999999999999995"}\n'
    q, f = gate.parse_quotes(quotes), gate.parse_fills(fill)
    policies = {name: gate.evaluate(q, f, numeric_policy=name) for name in ("classify", "strict", "float64")}
    cases = [{"case": "float_tail_comparison", "synthetic_pattern": 'float(price) < float(ask)',
              "inputs": {"price": "2.3999999999999995", "ask": "2.40"},
              "naive_observation": {"flags_improvement": float("2.3999999999999995") < float("2.40")},
              "current_observation": {name: {"exit_code": r["exit_code"], "accepted": r["accepted"],
                                            "result": r["results"][0]} for name, r in policies.items()},
              "expectations_met": (policies["classify"]["exit_code"] == 3 and policies["strict"]["exit_code"] == 1
                                   and policies["float64"]["exit_code"] == 0
                                   and all(r["results"][0]["exact_improvement"] == "0.0000000000000005"
                                           for r in policies.values()))}]
    duplicate = r'{"metadata":{"price":2.4,"\u0070rice":2.3}}'
    naive = json.loads(duplicate)
    try:
        gate.loads_strict(duplicate)
        duplicate_result = {"rejected": False}
    except gate.InputError as exc:
        duplicate_result = {"rejected": True, "error": str(exc)}
    cases.append({"case": "nested_decoded_duplicate_json", "synthetic_pattern": "json.loads(text)",
                  "input": duplicate, "naive_observation": naive, "current_observation": duplicate_result,
                  "expectations_met": naive["metadata"]["price"] == 2.3 and duplicate_result["rejected"]})
    bom = "\ufeff" + quotes
    naive_bom = list(csv.DictReader(io.StringIO(bom)))
    current_bom = gate.parse_quotes(bom)
    cases.append({"case": "initial_bom_header", "synthetic_pattern": "csv.DictReader(io.StringIO(text)) without BOM handling",
                  "input": bom, "naive_observation": naive_bom, "current_observation": current_bom,
                  "expectations_met": "quote_id" not in naive_bom[0] and "q1" in current_bom})
    duplicate_header = "quote_id,bid,ask,ask\nq1,2.30,9.00,2.40\n"
    naive_header = list(csv.DictReader(io.StringIO(duplicate_header)))
    try:
        gate.parse_quotes(duplicate_header)
        header_result = {"rejected": False}
    except gate.InputError as exc:
        header_result = {"rejected": True, "error": str(exc)}
    cases.append({"case": "duplicate_csv_header", "synthetic_pattern": "csv.DictReader with duplicate field names",
                  "input": duplicate_header, "naive_observation": naive_header, "current_observation": header_result,
                  "expectations_met": naive_header[0]["ask"] == "2.40" and header_result["rejected"]})
    unchanged = before == E.snapshot_inputs(ROOT)
    verified = sum(item["expectations_met"] for item in cases)
    result = {"schema": "fill-gate/synthetic-pattern-evidence/v1", "generated_at_utc": E.utc_now(),
              "python": sys.version, "platform": platform.platform(),
              "provenance": "Explicit synthetic naive snippets executed here; not historical v1.0/v1.1 source or an unavailable candidate ZIP.",
              "source_sha256": {name: E.sha256(E.read_regular(ROOT / name)) for name in ("fill_gate.py", "baseline_probe.py")},
              "cases": cases, "cases_total": len(cases), "cases_verified": verified,
              "inputs_unchanged": unchanged, "all_expectations_met": unchanged and verified == len(cases),
              "execution_verified": False, "trace_complete": False}
    result["status"] = "SYNTHETIC_PATTERNS_OBSERVED" if result["all_expectations_met"] else "NOT YET ACCEPTED"
    E.write_json(output, result)
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        E.require(sys.flags.isolated == 1 and sys.flags.optimize == 0, "invoke python3 -I -B baseline_probe.py")
        E.outside_source(ROOT, args.output)
        E.require(not args.output.exists(), "synthetic-pattern evidence already exists")
        report = run(args.output.absolute())
        print(json.dumps({key: report[key] for key in ("status", "cases_total", "cases_verified", "all_expectations_met")}))
        return 0 if report["all_expectations_met"] else 1
    except (E.EvidenceError, OSError, ValueError) as exc:
        print(json.dumps({"status": "BLOCKED", "detail": str(exc)}), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
