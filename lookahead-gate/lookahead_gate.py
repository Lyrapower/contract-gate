#!/usr/bin/env python3
"""lookahead-gate: prove a backtest feature does not peek at the future.

For sampled bar indices t, the feature is recomputed on bars[0..t] only.
If the value at t differs from the value computed on the full series,
the feature used data after t (look-ahead). The gate also checks the
OHLCV bars themselves before any feature code runs.

Exit codes: 0 clean, 1 findings, 2 input error (feature never judged).
Zero dependencies. Python 3.8+.
"""
import argparse
import csv
import importlib.util
import json
import math
import os
import random
import sys
from datetime import datetime

__version__ = "1.2.0"

COLUMNS = ["ts", "open", "high", "low", "close", "volume"]
PRICE_COLS = ["open", "high", "low", "close"]
DEFAULT_SAMPLES = 40
REL_TOL = 1e-9


class InputError(Exception):
    """Anything that makes the run itself invalid (exit 2)."""


# ---------------------------------------------------------------- bars
def parse_ts(text, row):
    s = text.strip()
    if not s:
        raise InputError("row %d: empty timestamp" % row)
    if s.endswith("Z") or s.endswith("z"):
        s = s[:-1] + "+00:00"
    try:
        return datetime.fromisoformat(s)
    except ValueError:
        raise InputError("row %d: bad timestamp %r" % (row, text))


def parse_num(text, col, row):
    try:
        return float(text)
    except ValueError:
        raise InputError("row %d: %s is not a number: %r" % (row, col, text))


def load_bars(path):
    """Return (bars, instants). bars: list of dicts handed to features.
    instants: parsed datetimes (aware or naive) used for the checks."""
    try:
        with open(path, newline="", encoding="utf-8-sig") as fh:
            f = fh.read().splitlines(keepends=True)
    except (OSError, UnicodeDecodeError) as e:
        raise InputError("cannot read bars file: %s" % e)
    reader = csv.reader(f)
    try:
        header = next(reader)
    except StopIteration:
        raise InputError("bars file is empty")
    header = [h.strip() for h in header]
    if header != COLUMNS:
        raise InputError("header must be %s, got %s" % (",".join(COLUMNS), ",".join(header)))
    bars, instants = [], []
    for i, rec in enumerate(reader):
        row = i + 2  # 1-based file line, header is line 1
        if not rec or all(not c.strip() for c in rec):
            continue
        if len(rec) != len(COLUMNS):
            raise InputError("row %d: expected %d columns, got %d" % (row, len(COLUMNS), len(rec)))
        ts = parse_ts(rec[0], row)
        bar = {"ts": rec[0].strip()}
        for col, cell in zip(COLUMNS[1:], rec[1:]):
            bar[col] = parse_num(cell, col, row)
        bars.append(bar)
        instants.append(ts)
    if not bars:
        raise InputError("bars file has no data rows")
    return bars, instants


def check_bars(bars, instants):
    """Data findings (exit 1). Index is the 0-based bar index."""
    out = []
    prev = None  # (index, aware datetime)
    seen = {}
    for i, (b, ts) in enumerate(zip(bars, instants)):
        if ts.tzinfo is None or ts.utcoffset() is None:
            out.append({"rule": "naive_ts", "index": i, "detail": "timestamp has no timezone: %s" % b["ts"]})
        else:
            if ts in seen:
                out.append({"rule": "duplicate_ts", "index": i,
                            "detail": "same instant as bar %d (%s)" % (seen[ts], bars[seen[ts]]["ts"])})
            else:
                seen[ts] = i
            if prev is not None and ts < prev[1]:
                out.append({"rule": "non_monotonic", "index": i,
                            "detail": "earlier than bar %d" % prev[0]})
            prev = (i, ts)
        vals = [b[c] for c in COLUMNS[1:]]
        if not all(math.isfinite(v) for v in vals):
            out.append({"rule": "non_finite", "index": i, "detail": "NaN or infinity in bar"})
            continue
        if any(b[c] <= 0 for c in PRICE_COLS):
            out.append({"rule": "non_positive_price", "index": i, "detail": "a price is <= 0"})
        if b["volume"] < 0:
            out.append({"rule": "negative_volume", "index": i, "detail": "volume < 0"})
        if b["high"] < max(b["open"], b["close"], b["low"]) or b["low"] > min(b["open"], b["close"], b["high"]):
            out.append({"rule": "ohlc", "index": i, "detail": "high/low do not bound open/close"})
    return out


# ------------------------------------------------------------- feature
def load_feature(spec):
    if spec.count(":") != 1:
        raise InputError("--feature must be path.py:function, got %r" % spec)
    path, name = spec.split(":")
    if not path or not name:
        raise InputError("--feature must be path.py:function, got %r" % spec)
    if not os.path.isfile(path):
        raise InputError("feature file not found: %s" % path)
    mod_spec = importlib.util.spec_from_file_location("_lookahead_feature", path)
    if mod_spec is None or mod_spec.loader is None:
        raise InputError("cannot load feature file: %s" % path)
    mod = importlib.util.module_from_spec(mod_spec)
    try:
        mod_spec.loader.exec_module(mod)
    except (Exception, SystemExit) as e:  # sys.exit(0) here must not become a pass
        raise InputError("feature module raised on import: %s: %s" % (type(e).__name__, e))
    fn = getattr(mod, name, None)
    if fn is None or not callable(fn):
        raise InputError("feature function %r not found in %s" % (name, path))
    return fn


def call_feature(fn, bars, expect_len):
    """Run fn on a private copy. Returns (values, mutated)."""
    arg = [dict(b) for b in bars]
    try:
        out = fn(arg)
    except (Exception, SystemExit) as e:
        raise InputError("feature raised on %d bars: %s: %s" % (expect_len, type(e).__name__, e))
    if not isinstance(out, (list, tuple)):
        raise InputError("feature must return a list, got %s" % type(out).__name__)
    if len(out) != expect_len:
        raise InputError("feature returned %d values for %d bars" % (len(out), expect_len))
    for v in out:
        if v is not None and not isinstance(v, (int, float)):
            raise InputError("feature returned a non-number value: %r" % (v,))
        try:
            v is None or float(v)
        except OverflowError:
            raise InputError("feature returned an integer too large for a float")
    mutated = arg != bars
    return list(out), mutated


def typical_size(values):
    """Median |value| of the finite values: what counts as small for this feature."""
    v = sorted(abs(float(x)) for x in values if x is not None and math.isfinite(float(x)))
    return v[len(v) // 2] if v else 0.0


def same(a, b, scale):
    if a is None or b is None:
        return a is None and b is None
    a, b = float(a), float(b)
    if math.isnan(a) or math.isnan(b):
        return math.isnan(a) and math.isnan(b)
    if math.isinf(a) or math.isinf(b):
        return a == b
    return abs(a - b) <= REL_TOL * max(scale, abs(a), abs(b))


def sample_indices(n, samples, seed):
    fixed = {0, n - 2, n - 1} if n >= 2 else {0}
    rest = [i for i in range(n) if i not in fixed]
    k = min(samples, len(rest))
    picked = random.Random(seed).sample(rest, k)
    return sorted(fixed.union(picked))


def run(bars_path, feature_spec, samples=DEFAULT_SAMPLES, seed=0):
    if samples < 1:
        raise InputError("--samples must be >= 1")
    bars, instants = load_bars(bars_path)           # input errors first,
    data = check_bars(bars, instants)               # feature not run yet
    report = {"version": __version__, "bars": len(bars), "findings": list(data),
              "samples": [], "leaks": [], "first_leak": None}
    if data:
        report["status"] = "fail"
        report["feature_run"] = False
        return report
    # The module is loaded again before every call: a value cached at module level by the
    # full run would otherwise be reused by the truncated runs and hide a look-ahead.
    def call(b):
        return call_feature(load_feature(feature_spec), b, len(b))
    report["feature_run"] = True
    n = len(bars)
    full, mut1 = call(bars)
    full2, mut2 = call(bars)
    scale = typical_size(full)
    if mut1 or mut2:
        report["findings"].append({"rule": "mutates_input", "index": None,
                                   "detail": "feature changed the bars it was given"})
    diff = [i for i in range(n) if not same(full[i], full2[i], scale)]
    if diff:
        report["findings"].append({"rule": "nondeterministic", "index": diff[0],
                                   "detail": "two runs on the same bars differ at %d index(es); no look-ahead verdict" % len(diff)})
        report["status"] = "fail"
        return report
    idx = sample_indices(n, samples, seed)
    report["samples"] = idx
    mutated = False
    checked = 0
    for t in idx:
        part, m = call(bars[:t + 1])
        checked += part[t] is not None or full[t] is not None
        mutated = mutated or m
        if not same(part[t], full[t], scale):
            report["leaks"].append(t)
            report["findings"].append({"rule": "lookahead", "index": t,
                                       "detail": "full=%r truncated=%r" % (full[t], part[t])})
    if mutated and not (mut1 or mut2):
        report["findings"].append({"rule": "mutates_input", "index": None,
                                   "detail": "feature changed the bars it was given"})
    if not checked:
        raise InputError("feature has no value at any of the %d sampled bars; nothing was checked" % len(idx))
    report["checked"] = checked
    report["first_leak"] = report["leaks"][0] if report["leaks"] else None
    report["status"] = "fail" if report["findings"] else "ok"
    return report


def main(argv=None):
    p = argparse.ArgumentParser(prog="lookahead_gate.py", description=__doc__.split("\n")[0])
    p.add_argument("bars", help="CSV with header ts,open,high,low,close,volume")
    p.add_argument("--feature", required=True, help="path/to/file.py:function")
    p.add_argument("--samples", type=int, default=DEFAULT_SAMPLES,
                   help="random indices to check besides bar 0 and the last two (default 40)")
    p.add_argument("--seed", type=int, default=0, help="sampling seed (default 0)")
    p.add_argument("--json", action="store_true", help="machine-readable output")
    try:
        args = p.parse_args(argv)
    except SystemExit as e:
        return 2 if e.code else 0
    try:
        rep = run(args.bars, args.feature, args.samples, args.seed)
    except InputError as e:
        if args.json:
            print(json.dumps({"version": __version__, "status": "input_error", "error": str(e)}))
        else:
            print("input error: %s" % e, file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(rep))
    else:
        for f in rep["findings"]:
            where = "-" if f["index"] is None else f["index"]
            print("%-18s %-6s %s" % (f["rule"], where, f["detail"]))
        if rep["feature_run"]:
            print("%d bars, %d sampled, %d with a value, %d look-ahead"
                  % (rep["bars"], len(rep["samples"]), rep.get("checked", 0), len(rep["leaks"])))
        else:
            print("%d bars; feature not run because the bars failed checks" % rep["bars"])
        print("OK" if rep["status"] == "ok" else "%d finding(s)" % len(rep["findings"]))
    return 0 if rep["status"] == "ok" else 1


if __name__ == "__main__":
    sys.exit(main())
