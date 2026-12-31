#!/usr/bin/env python3
"""Tests for lookahead_gate. Every assertion is on the exit code and the
--json report, never on printed prose. Run: python3 -B tests/test_gate.py
Set LOOKAHEAD_GATE=/path/to/lookahead_gate.py to test another copy."""
import csv
import importlib.util
import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
GATE = os.environ.get("LOOKAHEAD_GATE", os.path.join(ROOT, "lookahead_gate.py"))
FEATURES = os.path.join(ROOT, "examples", "features.py")


def _load(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


make_bars = _load(os.path.join(ROOT, "examples", "make_bars.py"), "make_bars_t")

N = 300


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="lag_test_")
        cls.rows = make_bars.make(N, seed=7)
        cls.bars = cls.write("bars.csv", cls.rows)
        cls.closes = [float(r[4]) for r in cls.rows]

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    @classmethod
    def write(cls, name, rows, header=("ts", "open", "high", "low", "close", "volume")):
        p = os.path.join(cls.tmp, name)
        with open(p, "w", newline="") as f:
            w = csv.writer(f)
            if header is not None:
                w.writerow(header)
            w.writerows(rows)
        return p

    @classmethod
    def feature_file(cls, name, body):
        p = os.path.join(cls.tmp, name)
        with open(p, "w") as f:
            f.write(textwrap.dedent(body))
        return p

    def gate(self, bars, feature, *extra):
        r = subprocess.run([sys.executable, "-B", GATE, bars, "--feature", feature, "--json"] + list(extra),
                           capture_output=True, text=True, timeout=120)
        try:
            rep = json.loads(r.stdout)
        except ValueError:
            rep = None
        return r.returncode, rep

    def rules(self, rep):
        return {f["rule"] for f in rep["findings"]}

    def marker_feature(self):
        """A feature that leaves a file behind if it is imported or called."""
        mark = os.path.join(self.tmp, "ran_%s" % self.id().split(".")[-1])
        if os.path.exists(mark):
            os.remove(mark)
        path = self.feature_file("marker_%s.py" % self.id().split(".")[-1], """
            open(%r, "a").write("imported\\n")
            def f(bars):
                open(%r, "a").write("called\\n")
                return [b["close"] for b in bars]
        """ % (mark, mark))
        return path + ":f", mark


# 1 ---------------------------------------------------------------------
class TestClean(Base):
    def test_good_features_pass(self):
        for fn in ("good_sma10", "good_ema20"):
            code, rep = self.gate(self.bars, FEATURES + ":" + fn)
            self.assertEqual(code, 0, fn)
            self.assertEqual(rep["status"], "ok")
            self.assertEqual(rep["findings"], [])
            self.assertEqual(rep["leaks"], [])

    def test_default_sampling(self):
        code, rep = self.gate(self.bars, FEATURES + ":good_sma10")
        s = rep["samples"]
        self.assertEqual(len(s), 43)              # 40 random + bar 0 + last two
        self.assertEqual(len(set(s)), 43)
        for i in (0, N - 2, N - 1):
            self.assertIn(i, s)
        self.assertEqual(s, sorted(s))

    def test_float_noise_is_not_a_leak(self):
        # causal in value; full and truncated runs differ only by rounding
        p = self.feature_file("noise.py", """
            def f(bars):
                c = [b["close"] for b in bars]
                tot = sum(c)
                return [tot - sum(c[i + 1:]) for i in range(len(c))]
        """)
        code, rep = self.gate(self.bars, p + ":f", "--samples", str(N))
        self.assertEqual(code, 0, rep)
        # guard: this feature really does produce rounding differences
        c = self.closes
        full = [sum(c) - sum(c[i + 1:]) for i in range(N)]
        trunc = [sum(c[:i + 1]) - 0 for i in range(N)]
        self.assertTrue(any(a != b for a, b in zip(full, trunc)))

    def test_nan_on_both_sides_is_equal(self):
        p = self.feature_file("nanok.py", """
            def f(bars):
                return [float("nan")] + [b["close"] for b in bars[1:]]
        """)
        code, rep = self.gate(self.bars, p + ":f")
        self.assertEqual(code, 0, rep)


# 2 ---------------------------------------------------------------------
class TestLeaks(Base):
    """Expected leak sets are derived from how each feature is built."""

    def run_leak(self, fn):
        code, rep = self.gate(self.bars, FEATURES + ":" + fn)
        self.assertEqual(code, 1, fn)
        self.assertEqual(self.rules(rep), {"lookahead"}, fn)
        return rep

    def test_centered_ma(self):
        rep = self.run_leak("bad_centered_ma")
        c = self.closes
        # at t<n-1 the full value includes c[t+1]; it differs from the
        # truncated mean of c[t-1..t] unless c[t+1] equals that mean
        exp = []
        for t in rep["samples"]:
            if t < N - 1:
                lo = max(0, t - 1)
                trunc = sum(c[lo:t + 1]) / (t + 1 - lo)
                if abs(c[t + 1] - trunc) > 1e-9:
                    exp.append(t)
        self.assertEqual(rep["leaks"], exp)
        self.assertNotEqual(c[0], c[1])
        self.assertEqual(rep["first_leak"], 0)

    def test_forward_return(self):
        rep = self.run_leak("bad_forward_return")
        # every t except the last has a value in full and None when truncated
        exp = [t for t in rep["samples"] if t < N - 1]
        self.assertEqual(rep["leaks"], exp)
        self.assertEqual(rep["first_leak"], 0)

    def test_forward_return_last_bar_not_flagged(self):
        rep = self.run_leak("bad_forward_return")
        self.assertNotIn(N - 1, rep["leaks"])
        self.assertEqual(len(rep["leaks"]), len(rep["samples"]) - 1)

    def test_global_zscore(self):
        rep = self.run_leak("bad_global_zscore")
        # mean/std change whenever later bars are removed
        self.assertEqual(rep["leaks"], [t for t in rep["samples"] if t < N - 1])
        self.assertEqual(rep["first_leak"], 0)

    def test_backfill(self):
        rep = self.run_leak("bad_backfill")
        # gaps at t % 5 == 0 are filled from t+1 only when t+1 exists
        self.assertEqual(rep["leaks"], [t for t in rep["samples"] if t % 5 == 0 and t < N - 1])
        self.assertEqual(rep["first_leak"], 0)

    def test_value_depends_on_future_existing(self):
        p = self.feature_file("nanleak.py", """
            def f(bars):
                n = len(bars)
                return [float("nan") if i < n - 1 else b["close"] for i, b in enumerate(bars)]
        """)
        code, rep = self.gate(self.bars, p + ":f")
        self.assertEqual(code, 1)
        self.assertEqual(rep["leaks"], [t for t in rep["samples"] if t < N - 1])


# 3 ---------------------------------------------------------------------
class TestOtherFindings(Base):
    def test_nondeterministic_no_verdict(self):
        code, rep = self.gate(self.bars, FEATURES + ":random_feature")
        self.assertEqual(code, 1)
        self.assertEqual(self.rules(rep), {"nondeterministic"})
        self.assertEqual(rep["leaks"], [])
        self.assertEqual(rep["samples"], [])

    def test_mutates_input(self):
        code, rep = self.gate(self.bars, FEATURES + ":mutates_input")
        self.assertEqual(code, 1)
        self.assertEqual(self.rules(rep), {"mutates_input"})

    def test_mutates_only_short_input(self):
        p = self.feature_file("mutshort.py", """
            def f(bars):
                if len(bars) < 50:
                    bars.append(dict(bars[-1]))
                    bars.pop()
                    bars[0]["seen"] = True
                return [b["close"] for b in bars]
        """)
        code, rep = self.gate(self.bars, p + ":f")
        self.assertEqual(code, 1)
        self.assertEqual(self.rules(rep), {"mutates_input"})


# 4 ---------------------------------------------------------------------
class TestBadRows(Base):
    BASE = [
        ["2026-12-01T14:%02d:00Z" % m, "100", "101", "99", "100.5", "1000"] for m in range(30, 40)
    ]

    def case(self, i, row, name):
        rows = [list(r) for r in self.BASE]
        rows[i] = row
        bars = self.write(name + ".csv", rows)
        feat, mark = self.marker_feature()
        code, rep = self.gate(bars, feat)
        self.assertEqual(code, 1, name)
        self.assertFalse(rep["feature_run"], name)
        self.assertFalse(os.path.exists(mark), name)
        return rep

    def expect(self, rep, rule, index):
        self.assertEqual([(f["rule"], f["index"]) for f in rep["findings"]], [(rule, index)])

    def test_naive_ts(self):
        self.expect(self.case(4, ["2026-12-01T14:34:00", "100", "101", "99", "100.5", "1000"], "naive"), "naive_ts", 4)

    def test_duplicate_ts(self):
        self.expect(self.case(4, ["2026-12-01T14:33:00Z", "100", "101", "99", "100.5", "1000"], "dup"), "duplicate_ts", 4)

    def test_duplicate_same_instant_utc_vs_pt(self):
        rep = self.case(4, ["2026-12-01T06:33:00-08:00", "100", "101", "99", "100.5", "1000"], "dup_pt")
        self.expect(rep, "duplicate_ts", 4)

    def test_non_monotonic(self):
        self.expect(self.case(4, ["2026-12-01T14:31:30Z", "100", "101", "99", "100.5", "1000"], "back"), "non_monotonic", 4)

    def test_ohlc_high_below_close(self):
        self.expect(self.case(2, ["2026-12-01T14:32:00Z", "100", "100.5", "99", "101", "1000"], "ohlc_h"), "ohlc", 2)

    def test_ohlc_low_above_close(self):
        self.expect(self.case(2, ["2026-12-01T14:32:00Z", "101", "102", "100.5", "100", "1000"], "ohlc_l"), "ohlc", 2)

    def test_non_positive_price(self):
        self.expect(self.case(3, ["2026-12-01T14:33:00Z", "0", "101", "0", "100.5", "1000"], "zero"), "non_positive_price", 3)

    def test_negative_volume(self):
        self.expect(self.case(3, ["2026-12-01T14:33:00Z", "100", "101", "99", "100.5", "-5"], "negvol"), "negative_volume", 3)

    def test_non_finite(self):
        self.expect(self.case(3, ["2026-12-01T14:33:00Z", "100", "101", "99", "nan", "1000"], "nan"), "non_finite", 3)

    def test_zero_volume_is_fine(self):
        rows = [list(r) for r in self.BASE]
        rows[3][5] = "0"
        code, rep = self.gate(self.write("zerovol.csv", rows), FEATURES + ":good_sma10")
        self.assertEqual(code, 0, rep)

    def test_pt_offsets_in_order_are_fine(self):
        rows = [["2026-12-01T06:%02d:00-08:00" % m, "100", "101", "99", "100.5", "1"] for m in range(30, 40)]
        code, rep = self.gate(self.write("pt.csv", rows), FEATURES + ":good_sma10")
        self.assertEqual(code, 0, rep)


# 5 ---------------------------------------------------------------------
class TestInputErrors(Base):
    def bad(self, bars, feat=None, *extra, check_marker=True):
        mark = None
        if feat is None:
            feat, mark = self.marker_feature()
        code, rep = self.gate(bars, feat, *extra)
        self.assertEqual(code, 2, (bars, feat, extra, rep))
        if rep is not None:
            self.assertEqual(rep["status"], "input_error")
        if mark and check_marker:
            self.assertFalse(os.path.exists(mark), "feature ran on bad input")

    def some_rows(self):
        return [list(r) for r in self.rows[:20]]

    def test_bad_csv_inputs_never_run_feature(self):
        r = self.some_rows(); r[3][2] = "abc"
        self.bad(self.write("nonnum.csv", r))
        r = self.some_rows(); r[3][0] = "not-a-time"
        self.bad(self.write("badts.csv", r))
        r = self.some_rows(); r[3] = r[3][:5]
        self.bad(self.write("cols.csv", r))
        self.bad(self.write("hdr.csv", self.some_rows(), header=("time", "open", "high", "low", "close", "volume")))
        self.bad(self.write("hdr2.csv", [x[:5] for x in self.some_rows()], header=("ts", "open", "high", "low", "close")))
        self.bad(self.write("empty.csv", [], header=None))
        self.bad(self.write("hdronly.csv", []))
        self.bad(os.path.join(self.tmp, "missing.csv"))

    def test_bad_args_never_run_feature(self):
        for extra in (["--samples", "0"], ["--samples", "-3"], ["--samples", "abc"]):
            self.bad(self.bars, None, *extra)
        r = subprocess.run([sys.executable, "-B", GATE, self.bars], capture_output=True, text=True)
        self.assertEqual(r.returncode, 2)

    def test_bad_feature_spec(self):
        self.bad(self.bars, FEATURES)                                  # no colon
        self.bad(self.bars, os.path.join(self.tmp, "nope.py") + ":f")  # no file
        self.bad(self.bars, FEATURES + ":no_such_function")
        self.bad(self.bars, FEATURES + ":")

    def test_feature_side_errors(self):
        short = self.feature_file("short.py", "def f(bars):\n    return [1.0] * (len(bars) - 1)\n")
        self.bad(self.bars, short + ":f")
        boom = self.feature_file("boom.py", "def f(bars):\n    raise ValueError('x')\n")
        self.bad(self.bars, boom + ":f")
        gen = self.feature_file("gen.py", "def f(bars):\n    return (b['close'] for b in bars)\n")
        self.bad(self.bars, gen + ":f")
        txt = self.feature_file("txt.py", "def f(bars):\n    return ['x'] * len(bars)\n")
        self.bad(self.bars, txt + ":f")
        imp = self.feature_file("imp.py", "raise RuntimeError('import')\n")
        self.bad(self.bars, imp + ":f")


# 6 ---------------------------------------------------------------------
class TestSamplingEdges(Base):
    def test_full_mode(self):
        code, rep = self.gate(self.bars, FEATURES + ":bad_backfill", "--samples", str(N))
        self.assertEqual(rep["samples"], list(range(N)))
        self.assertEqual(rep["leaks"], [t for t in range(N - 1) if t % 5 == 0])

    def test_seed_is_reproducible(self):
        a = self.gate(self.bars, FEATURES + ":good_sma10", "--seed", "3")[1]["samples"]
        b = self.gate(self.bars, FEATURES + ":good_sma10", "--seed", "3")[1]["samples"]
        c = self.gate(self.bars, FEATURES + ":good_sma10", "--seed", "4")[1]["samples"]
        self.assertEqual(a, b)
        self.assertNotEqual(a, c)

    def test_tiny_inputs(self):
        one = self.write("one.csv", self.rows[:1])
        code, rep = self.gate(one, FEATURES + ":bad_forward_return")
        self.assertEqual((code, rep["status"]), (2, "input_error"))  # v1.2: [None] checks nothing
        code, rep = self.gate(one, FEATURES + ":good_ema20")
        self.assertEqual((code, rep["samples"], rep["leaks"], rep["checked"]), (0, [0], [], 1))
        two = self.write("two.csv", self.rows[:2])
        code, rep = self.gate(two, FEATURES + ":bad_forward_return")
        self.assertEqual((code, rep["samples"], rep["leaks"]), (1, [0, 1], [0]))


# added in v1.2 ----------------------------------------------------------
class TestV12(Base):
    SRC = """
        import sys
        _mean = None
        def _ret(b):
            c = [x["close"] for x in b]
            return [0.0] + [c[i] / c[i - 1] - 1 for i in range(1, len(c))]
        def cached_mean(b):
            global _mean
            c = [x["close"] for x in b]
            if _mean is None:
                _mean = sum(c) / len(c)
            return [x - _mean for x in c]
        def tiny_leak(b):
            r = _ret(b)
            return [(r[i + 1] if i + 1 < len(r) else 0.0) * 1e-8 for i in range(len(r))]
        def tiny_clean(b):
            return [x * 1e-8 for x in _ret(b)]
        def noise(b):
            return [x["close"] * (1 + len(b) * 1e-14) for x in b]
        def noise_near_zero(b):
            return [100.0 if i % 2 else len(b) * 1e-12 for i in range(len(b))]
        def all_none(b):
            return [None] * len(b)
        def late(b):
            return [None if i < len(b) - 1 or i < 299 else 1.0 for i in range(len(b))]
        def leaves(b):
            sys.exit(0)
        def huge(b):
            return [10 ** 400] * len(b)
    """

    def setUp(self):
        self.f = self.feature_file("v12.py", self.SRC)

    def test_full_sample_value_cached_in_the_module(self):
        code, rep = self.gate(self.bars, self.f + ":cached_mean")
        self.assertEqual((code, self.rules(rep)), (1, {"lookahead"}))
        self.assertEqual(rep["leaks"], rep["samples"][:-1])

    def test_leak_in_a_feature_with_tiny_values(self):
        code, rep = self.gate(self.bars, self.f + ":tiny_leak")
        self.assertEqual((code, rep["leaks"]), (1, rep["samples"][:-1]))
        self.assertEqual(self.gate(self.bars, self.f + ":tiny_clean")[0], 0)

    def test_float_noise_is_not_a_leak(self):
        self.assertEqual(self.gate(self.bars, self.f + ":noise")[0], 0)
        self.assertEqual(self.gate(self.bars, self.f + ":noise_near_zero")[0], 0)

    def test_nothing_checked_is_not_ok(self):
        self.assertEqual(self.gate(self.bars, self.f + ":all_none")[0], 2)
        code, rep = self.gate(self.bars, self.f + ":late")
        self.assertEqual((code, rep["checked"]), (0, 1))

    def test_sys_exit_in_the_feature_is_not_a_pass(self):
        self.assertEqual(self.gate(self.bars, self.f + ":leaves")[0], 2)
        g = self.feature_file("quits.py", "import sys\nsys.exit(0)\ndef f(b): return [1] * len(b)\n")
        self.assertEqual(self.gate(self.bars, g + ":f")[0], 2)

    def test_huge_int_and_bad_encoding_are_input_errors(self):
        self.assertEqual(self.gate(self.bars, self.f + ":huge")[0], 2)
        raw = open(self.bars, "rb").read()
        for name, data, want in (("latin.csv", raw + b"\xff,1,1,1,1,1\n", 2), ("bom.csv", b"\xef\xbb\xbf" + raw, 0)):
            p = os.path.join(self.tmp, name)
            with open(p, "wb") as fh:
                fh.write(data)
            self.assertEqual(self.gate(p, FEATURES + ":good_sma10")[0], want, name)


# 7 ---------------------------------------------------------------------
class TestTextMode(Base):
    def test_exit_codes_without_json(self):
        def code(*a):
            return subprocess.run([sys.executable, "-B", GATE] + list(a), capture_output=True, text=True).returncode
        self.assertEqual(code(self.bars, "--feature", FEATURES + ":good_sma10"), 0)
        self.assertEqual(code(self.bars, "--feature", FEATURES + ":bad_global_zscore"), 1)
        self.assertEqual(code(self.bars, "--feature", FEATURES + ":nope"), 2)


if __name__ == "__main__":
    unittest.main(verbosity=1)
