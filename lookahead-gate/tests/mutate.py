#!/usr/bin/env python3
"""Mutation check: break lookahead_gate.py one way at a time and confirm the
test suite fails (exit != 0) for each broken copy. Run: python3 -B tests/mutate.py"""
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
SRC = os.path.join(ROOT, "lookahead_gate.py")
TESTS = os.path.join(HERE, "test_gate.py")

MUTANTS = [
    ("header check off", "if header != COLUMNS:", "if False:"),
    ("column count off", "if len(rec) != len(COLUMNS):", "if False:"),
    ("empty table allowed", "    if not bars:\n        raise", "    if False:\n        raise"),
    ("Z read as naive", 's = s[:-1] + "+00:00"', "s = s[:-1]"),
    ("naive check off", "if ts.tzinfo is None or ts.utcoffset() is None:", "if False:"),
    ("duplicate check off", "            if ts in seen:", "            if False:"),
    ("order check reversed", "ts < prev[1]", "ts > prev[1]"),
    ("non-finite check off", "if not all(math.isfinite(v) for v in vals):", "if False:"),
    ("price <= 0 becomes < 0", "if any(b[c] <= 0 for c in PRICE_COLS):", "if any(b[c] < 0 for c in PRICE_COLS):"),
    ("volume < 0 becomes <= 0", 'if b["volume"] < 0:', 'if b["volume"] <= 0:'),
    ("high ignores close", 'max(b["open"], b["close"], b["low"])', 'max(b["open"], b["low"])'),
    ("low ignores close", 'min(b["open"], b["close"], b["high"])', 'min(b["open"], b["high"])'),
    ("feature runs on bad data", "    if data:\n", "    if False:\n"),
    ("feature loaded before bars", "    if samples < 1:\n", "    load_feature(feature_spec)\n    if samples < 1:\n"),
    ("samples 0 allowed", "if samples < 1:", "if samples < 0:"),
    ("last two bars not fixed", "fixed = {0, n - 2, n - 1} if n >= 2 else {0}", "fixed = {0}"),
    ("one sample short", "k = min(samples, len(rest))", "k = min(samples - 1, len(rest))"),
    ("None equals anything", "return a is None and b is None", "return True"),
    ("NaN equals anything", "return math.isnan(a) and math.isnan(b)", "return True"),
    ("tolerance too loose", "REL_TOL = 1e-9", "REL_TOL = 1e-2"),
    ("tolerance zero", "REL_TOL = 1e-9", "REL_TOL = 0.0"),
    ("length check one-sided", "if len(out) != expect_len:", "if len(out) > expect_len:"),
    ("return type unchecked", "if not isinstance(out, (list, tuple)):", "if False:"),
    ("value type unchecked", "if v is not None and not isinstance(v, (int, float)):", "if False:"),
    ("mutation detection off", "mutated = arg != bars", "mutated = False"),
    ("truncated mutation ignored", "mutated = mutated or m", "mutated = mutated"),
    ("determinism check off", "diff = [i for i in range(n) if not same(full[i], full2[i], scale)]", "diff = []"),
    ("compares wrong index", "if not same(part[t], full[t], scale):", "if not same(part[0], full[0], scale):"),
    # added in v1.2
    ("module loaded once", "    def call(b):\n        return call_feature(load_feature(feature_spec), b, len(b))",
     "    fn = load_feature(feature_spec)\n    def call(b):\n        return call_feature(fn, b, len(b))"),
    ("absolute floor of 1", "REL_TOL * max(scale, abs(a), abs(b))", "REL_TOL * max(1.0, abs(a), abs(b))"),
    ("scale ignored", "REL_TOL * max(scale, abs(a), abs(b))", "REL_TOL * max(abs(a), abs(b))"),
    ("nothing checked passes", "    if not checked:", "    if False:"),
    ("exit at import passes", "except (Exception, SystemExit) as e:  # sys.exit", "except Exception as e:  # sys.exit"),
    ("exit in feature passes", 'except (Exception, SystemExit) as e:\n        raise InputError("feature raised on', 'except Exception as e:\n        raise InputError("feature raised on'),
    ("huge int crashes", "        except OverflowError:", "        except KeyError:"),
    ("bad encoding crashes", "except (OSError, UnicodeDecodeError) as e:", "except OSError as e:"),
    ("BOM rejected", 'encoding="utf-8-sig"', 'encoding="utf-8"'),
    ("findings exit 0", 'return 0 if rep["status"] == "ok" else 1', "return 0"),
    ("input error exit 1", "        return 2\n    if args.json:", "        return 1\n    if args.json:"),
]


def main():
    src = open(SRC).read()
    work = tempfile.mkdtemp(prefix="lag_mut_")
    survived = []
    try:
        for name, old, new in MUTANTS:
            if src.count(old) != 1:
                print("BAD MUTANT (pattern not unique): %s" % name)
                return 2
            path = os.path.join(work, "lookahead_gate.py")
            with open(path, "w") as f:
                f.write(src.replace(old, new))
            env = dict(os.environ, LOOKAHEAD_GATE=path)
            r = subprocess.run([sys.executable, "-B", TESTS], env=env, capture_output=True, text=True, timeout=600)
            killed = r.returncode != 0
            print("%-8s %s" % ("killed" if killed else "SURVIVED", name))
            if not killed:
                survived.append(name)
    finally:
        shutil.rmtree(work, ignore_errors=True)
    print("%d/%d killed" % (len(MUTANTS) - len(survived), len(MUTANTS)))
    return 0 if not survived else 1


if __name__ == "__main__":
    sys.exit(main())
