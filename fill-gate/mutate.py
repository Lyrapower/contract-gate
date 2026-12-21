#!/usr/bin/env python3
"""Mutation check: make one deliberate bug in fill_gate.py at a time and require the tests to fail.
Exit 0 only if every mutant is killed. Works in a temporary copy; the original is not touched."""
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))

MUTANTS = [
    ("buy compares with bid", 'ref = ask if fill_model == "touch" else mid', 'ref = bid if fill_model == "touch" else mid'),
    ("sell compares with ask", 'ref = bid if fill_model == "touch" else mid', 'ref = ask if fill_model == "touch" else mid'),
    ("buy check direction", 'if f["price"] < ref - tol - EPS:', 'if f["price"] > ref + tol + EPS:'),
    ("sell check direction", 'if f["price"] > ref + tol + EPS:', 'if f["price"] < ref - tol - EPS:'),
    ("tolerance ignored on buy", 'if f["price"] < ref - tol - EPS:', 'if f["price"] < ref - EPS:'),
    ("float noise flagged on buy", 'if f["price"] < ref - tol - EPS:', 'if f["price"] < ref - tol:'),
    ("float noise flagged on sell", 'if f["price"] > ref + tol + EPS:', 'if f["price"] > ref + tol:'),
    ("BOM rejected", 'encoding="utf-8-sig"', 'encoding="utf-8"'),
    ("duplicate fields accepted", 'raise BadInput(f"{where}: duplicate field {k!r}")', 'pass'),
    ("next quote instead of last", 'bisect_right(tape[0], f["ts"]) - 1', 'bisect_right(tape[0], f["ts"])'),
    ("quote strictly before fill", 'bisect_right(tape[0], f["ts"]) - 1', '__import__("bisect").bisect_left(tape[0], f["ts"]) - 1'),
    ("stale check off", 'if age > max_quote_age:', 'if False:'),
    ("stale check >=", 'if age > max_quote_age:', 'if age >= max_quote_age:'),
    ("crossed check off", 'if bid > ask:', 'if False:'),
    ("lookahead off", 'if f["quote_ts"] is not None and f["quote_ts"] > f["ts"]:', 'if False:'),
    ("lookahead >=", 'f["quote_ts"] > f["ts"]:', 'f["quote_ts"] >= f["ts"]:'),
    ("decision check off", 'if lag < 0:', 'if False:'),
    ("latency check off", 'elif min_latency is not None and lag < min_latency:', 'elif False:'),
    ("size uses other side on buy", 'size = asz', 'size = bsz'),
    ("participation ignored", 'size * max_participation + 1e-9', 'size + 1e-9'),
    ("fee check off", 'if fee_per_unit is not None and f["fee"] < required_fee - 1e-9:', 'if False:'),
    ("touch repricing ignores required fee", 'fee_used = max(f["fee"], required_fee)', 'fee_used = f["fee"]'),
    ("multiplier ignored in reported", '-sign * f["qty"] * f["price"] * multiplier - f["fee"]', '-sign * f["qty"] * f["price"] - f["fee"]'),
    ("touch uses fill price", 'touch_cash += -sign * f["qty"] * touch_px * multiplier', 'touch_cash += -sign * f["qty"] * f["price"] * multiplier'),
    ("sell touch uses ask", '            touch_px = bid', '            touch_px = ask'),
    ("edge check off", 'if rep_cash > 0 and touch_cash <= 0:', 'if False:'),
    ("edge check strict", 'if rep_cash > 0 and touch_cash <= 0:', 'if rep_cash > 0 and touch_cash < -1:'),
    ("require-flat off", 'if require_flat and not flat:', 'if False:'),
    ("no-quote passes", '            repriceable = False\n            continue', '            continue'),
    ("no-quote not reported", 'bad(f, "NO_QUOTE", "no quote for this symbol at or before the fill")', 'pass'),
    ("naive timestamps accepted", 'if t.tzinfo is None or t.utcoffset() is None:', 'if False:'),
    ("NaN accepted", 'if not math.isfinite(x):', 'if False:'),
    ("duplicate ids accepted", 'if fid in seen:', 'if False:'),
    ("qty zero accepted", 'if qty <= 0:', 'if qty < 0:'),
    ("conflicting quotes accepted", 'if a[0] == b[0] and a[1:5] != b[1:5]:', 'if False:'),
    ("unknown fields accepted", '    if extra:\n', '    if False:\n'),
    ("violations not failing exit", 'return 0 if res["ok"] else 1', 'return 0'),
    ("bad input exit 1", '        return 2\n    res = check', '        return 1\n    res = check'),
    ("fills in file order", 'for f in sorted(fills, key=lambda x: (x["ts"], x["line"])):', 'for f in fills:'),
]


def main():
    src = open(os.path.join(HERE, "fill_gate.py"), encoding="utf-8").read()
    alive = []
    for name, old, new in MUTANTS:
        if src.count(old) != 1:
            print(f"MUTANT SETUP ERROR ({src.count(old)} matches): {name}")
            return 2
        with tempfile.TemporaryDirectory() as d:
            with open(os.path.join(d, "fill_gate.py"), "w", encoding="utf-8") as f:
                f.write(src.replace(old, new))
            shutil.copy(os.path.join(HERE, "test_fill_gate.py"), d)
            p = subprocess.run([sys.executable, "-B", os.path.join(d, "test_fill_gate.py")],
                               capture_output=True, text=True, timeout=300)
        status = "killed" if p.returncode != 0 else "ALIVE"
        if p.returncode == 0:
            alive.append(name)
        print(f"{status:7} {name}")
    print(f"{len(MUTANTS) - len(alive)}/{len(MUTANTS)} killed")
    return 0 if not alive else 1


if __name__ == "__main__":
    sys.exit(main())
