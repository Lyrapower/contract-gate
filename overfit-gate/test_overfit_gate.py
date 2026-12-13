#!/usr/bin/env python3
"""Tests for overfit_gate. Run: python3 -B test_overfit_gate.py"""
import csv
import math
import os
import random
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import overfit_gate as og  # noqa: E402
import make_examples as mk  # noqa: E402

TOOL = os.path.join(HERE, "overfit_gate.py")


def run(path, *args):
    p = subprocess.run([sys.executable, "-B", TOOL, path, *args],
                       capture_output=True, text=True)
    return p.returncode, p.stdout, p.stderr


class Tmp:
    def __init__(self):
        self.d = tempfile.TemporaryDirectory()

    def csv(self, name, header, rows):
        p = os.path.join(self.d.name, name)
        with open(p, "w", newline="") as f:
            w = csv.writer(f)
            if header is not None:
                w.writerow(header)
            w.writerows(rows)
        return p

    def raw(self, name, text):
        p = os.path.join(self.d.name, name)
        with open(p, "w") as f:
            f.write(text)
        return p

    def cols(self, name, cols, names=None):
        names = names or [f"c{i}" for i in range(len(cols))]
        return self.csv(name, names, list(zip(*cols)))


class MathChecks(unittest.TestCase):
    def test_psr_two_point_series(self):
        # alternating a,b: skew 0, raw kurtosis exactly 1 -> denominator 1,
        # so PSR(0) = Phi(SR*sqrt(T-1)) with SR = mean/std = ((a+b)/2)/(|a-b|/2)
        a, b, t = 0.03, -0.01, 40
        xs = [a, b] * (t // 2)
        m, sd, sk, ku = og.moments(xs)
        self.assertAlmostEqual(sk, 0.0, places=12)
        self.assertAlmostEqual(ku, 1.0, places=12)
        sr = ((a + b) / 2) / (abs(a - b) / 2)  # = 0.5
        z = sr * math.sqrt(t - 1)
        expect = 0.5 * (1 + math.erf(z / math.sqrt(2)))
        self.assertAlmostEqual(og.psr(og.sharpe(xs), 0.0, t, sk, ku), expect, places=12)

    def test_psr_skewed_two_value_series(self):
        # k of n points equal a, rest b (a > b). Closed forms with p = k/n:
        # skew = (1-2p)/sqrt(p(1-p)), raw kurt = (1-3p+3p^2)/(p(1-p)),
        # mean = b + p(a-b), sd = (a-b)sqrt(p(1-p)).
        a, b, k, n = 0.05, -0.002, 10, 100
        xs = [a] * k + [b] * (n - k)
        p = k / n
        sk = (1 - 2 * p) / math.sqrt(p * (1 - p))
        ku = (1 - 3 * p + 3 * p * p) / (p * (1 - p))
        sr = (b + p * (a - b)) / ((a - b) * math.sqrt(p * (1 - p)))
        m_, sd_, sk_, ku_ = og.moments(xs)
        self.assertAlmostEqual(sk_, sk, places=10)
        self.assertAlmostEqual(ku_, ku, places=10)
        z = sr * math.sqrt(n - 1) / math.sqrt(1 - sk * sr + (ku - 1) / 4 * sr * sr)
        expect = 0.5 * (1 + math.erf(z / math.sqrt(2)))
        self.assertAlmostEqual(og.psr(og.sharpe(xs), 0.0, n, sk_, ku_), expect, places=10)
        # positive skew must raise PSR versus a zero-skew assumption
        self.assertGreater(og.psr(sr, 0.0, n, sk, ku), og.psr(sr, 0.0, n, 0.0, ku))

    def test_sr0_matches_monte_carlo_max_of_normals(self):
        # SR0 with variance 1 approximates E[max of N iid N(0,1)].
        r = random.Random(7)
        for n in (10, 100):
            sims = 4000
            mc = sum(max(r.gauss(0, 1) for _ in range(n)) for _ in range(sims)) / sims
            self.assertAlmostEqual(og.expected_max_sr(n, 1.0), mc, delta=0.06,
                                   msg=f"N={n}")

    def test_sr0_scales_with_std_and_grows_with_n(self):
        self.assertAlmostEqual(og.expected_max_sr(50, 4.0),
                               2 * og.expected_max_sr(50, 1.0), places=12)
        self.assertLess(og.expected_max_sr(10, 1.0), og.expected_max_sr(1000, 1.0))
        self.assertEqual(og.expected_max_sr(1, 1.0), 0.0)


class PBOChecks(unittest.TestCase):
    def test_equal_totals_means_pbo_exactly_one(self):
        # every trial sums to 0 over the whole sample -> OOS mean = -IS mean,
        # so the IS winner is always the OOS loser: PBO must be 1.0.
        r = random.Random(3)
        cols = []
        for _ in range(8):
            c = [r.gauss(0, 1) for _ in range(64)]
            m = sum(c) / len(c)
            cols.append([v - m for v in c])
        res = og.pbo_cscv(cols, 8, metric="mean")
        self.assertEqual(res["combinations"], 70)  # C(8,4)
        self.assertEqual(res["pbo"], 1.0)
        # rank 1 every time: omega = 1/(N+1), logit = ln(1/N)
        self.assertAlmostEqual(res["logit_median"], math.log(1 / 8), places=12)

    def test_persistent_ranking_means_pbo_zero(self):
        # shared noise + fixed per-trial offset: ranks identical in every half.
        r = random.Random(4)
        common = [r.gauss(0, 0.01) for _ in range(64)]
        cols = [[v + k * 0.001 for v in common] for k in range(6)]
        for metric in ("mean", "sharpe"):
            self.assertEqual(og.pbo_cscv(cols, 8, metric)["pbo"], 0.0, metric)

    def test_noise_pbo_averages_half(self):
        # pure noise: OOS rank of the IS winner is uniform on 1..N, so
        # P(rank <= N/2) = 15/30 = 0.5. One draw is very noisy (combos are
        # correlated), so average over 40 independent datasets.
        ps = []
        for s in range(40):
            r = random.Random(100 + s)
            cols = [[r.gauss(0, 1) for _ in range(160)] for _ in range(30)]
            ps.append(og.pbo_cscv(cols, 10)["pbo"])
        avg = sum(ps) / len(ps)
        self.assertTrue(0.4 <= avg <= 0.6, avg)


class GateCLI(unittest.TestCase):
    def setUp(self):
        self.t = Tmp()

    def tearDown(self):
        self.t.d.cleanup()

    def test_real_edge_passes(self):
        p = self.t.cols("edge.csv", *mk.edge())
        code, out, err = run(p)
        self.assertEqual(code, 0, out + err)
        self.assertIn("best trial      edge", out)

    def test_hidden_trials_fail_same_data(self):
        # same file, but the search really ran 5000 variants -> DSR drops
        p = self.t.cols("edge.csv", *mk.edge())
        code, out, _ = run(p, "--n-trials", "5000")
        self.assertEqual(code, 1, out)
        self.assertIn("DSR", out)

    def test_mined_noise_fails_though_psr0_looks_significant(self):
        p = self.t.cols("mined.csv", *mk.mined())
        code, out, _ = run(p, "--json")
        self.assertEqual(code, 1)
        import json
        r = json.loads(out)
        self.assertGreater(r["psr0"], 0.95)   # naive test says "significant"
        self.assertLess(r["dsr"], 0.95)       # deflation says no
        self.assertFalse(r["pass"])
        self.assertTrue(any(x.startswith("PBO") for x in r["reasons"]), r["reasons"])
        # PBO alone must be able to fail the gate
        code, out, _ = run(p, "--dsr-min", "0")
        self.assertEqual(code, 1, out)
        self.assertIn("FAIL: PBO", out)

    def test_known_limit_leakage_not_caught(self):
        # a leaky strategy has a huge in-sample AND out-of-sample edge;
        # this gate passes it. Documented: pair with lookahead-gate.
        r = random.Random(9)
        cols, names = mk.mined(t=512, n=10, seed=9)
        cols[0] = [abs(r.gauss(0, 0.01)) + 0.001 for _ in range(512)]
        p = self.t.cols("leak.csv", cols, names)
        code, _, _ = run(p)
        self.assertEqual(code, 0)

    def test_skip_first_col_dates(self):
        cols, names = mk.edge(t=512)
        rows = [[f"2020-01-{i}"] + list(v) for i, v in enumerate(zip(*cols))]
        p = self.t.csv("d.csv", ["date"] + names, rows)
        self.assertEqual(run(p)[0], 2)  # dates are not numbers
        self.assertIn(run(p, "--skip-first-col")[0], (0, 1))


class BadInput(unittest.TestCase):
    def setUp(self):
        self.t = Tmp()
        r = random.Random(11)
        self.good = [[r.gauss(0, 0.01) for _ in range(64)] for _ in range(4)]

    def tearDown(self):
        self.t.d.cleanup()

    def expect2(self, path, *args, needle=None):
        code, out, err = run(path, *args)
        self.assertEqual(code, 2, f"{path} {args}: {out}{err}")
        self.assertIn("INPUT ERROR", err)
        if needle:
            self.assertIn(needle, err)

    def test_bad_inputs(self):
        T = self.t
        rows = list(zip(*self.good))
        hdr = ["a", "b", "c", "d"]
        self.expect2(T.raw("empty.csv", ""))
        self.expect2(T.raw("hdronly.csv", "a,b\n"))
        self.expect2(T.csv("one.csv", ["a"], [[0.01]] * 64), needle="2 trial")
        self.expect2(T.csv("ragged.csv", hdr, rows[:10] + [rows[10][:3]] + rows[11:]),
                     needle="fields")
        bad = [list(r) for r in rows]
        bad[5][1] = "abc"
        self.expect2(T.csv("text.csv", hdr, bad), needle="not a number")
        for tok in ("nan", "inf", "-inf"):
            bad = [list(r) for r in rows]
            bad[7][2] = tok
            self.expect2(T.csv(f"nf_{tok}.csv", hdr, bad), needle="non-finite")
        bad = [list(r) for r in rows]
        bad[3][0] = -1.5
        self.expect2(T.csv("ruin.csv", hdr, bad), needle="-100%")
        self.expect2(T.csv("dup.csv", ["a", "a", "c", "d"], rows), needle="duplicate")
        const = [list(r) for r in rows]
        for r_ in const:
            r_[2] = 0.001
        self.expect2(T.csv("const.csv", hdr, const), needle="zero variance")
        p = T.csv("ok.csv", hdr, rows)
        self.expect2(T.csv("short.csv", hdr, rows[:31]), needle="too short")
        self.expect2(p, "--splits", "7", needle="even")
        self.expect2(p, "--splits", "0", needle="even")
        self.expect2(p, "--n-trials", "3", needle="n-trials")
        self.expect2(p, "--dsr-min", "1.5", needle="thresholds")
        self.expect2(p, "--pbo-max", "-0.1", needle="thresholds")
        self.expect2(os.path.join(T.d.name, "missing.csv"), needle="cannot read")
        # control: the same good file is accepted (exit 0 or 1, never 2)
        self.assertIn(run(p)[0], (0, 1))


if __name__ == "__main__":
    unittest.main(verbosity=1)
