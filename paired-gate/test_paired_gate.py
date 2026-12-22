#!/usr/bin/env python3
"""Tests judge only exit codes and --json fields, never the printed summary.
Expected p-values are computed here with the closed-form exact McNemar (math.comb),
independently of the gate's brute-force sign-flip enumeration."""
import json, math, os, random, subprocess, sys, tempfile, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
GATE = os.environ.get("PAIRED_GATE_PATH", os.path.join(HERE, "paired_gate.py"))

def run(args):
    p = subprocess.run([sys.executable, "-B", GATE, "--json"] + args,
                       capture_output=True, text=True, timeout=120)
    try:
        js = json.loads(p.stdout)
    except json.JSONDecodeError:
        js = None
    return p.returncode, js

def mcnemar(b, c):
    n = b + c
    if n == 0:
        return 1.0
    k = min(b, c)
    return min(1.0, 2 * sum(math.comb(n, i) for i in range(k + 1)) / 2 ** n)

class T(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.mkdtemp()

    def write(self, name, rows, raw=None):
        path = os.path.join(self.td, name)
        with open(path, "w") as fh:
            if raw is not None:
                fh.write(raw)
            for r in rows:
                fh.write(json.dumps(r) + "\n")
        return path

    def single(self, pattern, shuffle=False):
        b, c, i = [], [], 0
        for bo, co, k in pattern:
            for _ in range(k):
                t = f"t{i:03d}"; i += 1
                b.append({"task": t, "run": 0, "ok": bo})
                c.append({"task": t, "run": 0, "ok": co})
        if shuffle:
            random.Random(1).shuffle(b); random.Random(2).shuffle(c)
        return self.write("b.jsonl", b), self.write("c.jsonl", c)

    def test_noise_gain_blocked(self):
        b, c = self.single([(True, True, 25), (False, False, 12), (False, True, 8), (True, False, 5)])
        code, js = run(["--base", b, "--cand", c])
        self.assertEqual(code, 1)
        self.assertEqual(js["verdict"], "FAIL")
        self.assertEqual((js["wins"], js["losses"], js["ties"]), (8, 5, 37))
        self.assertAlmostEqual(js["diff"], 3 / 50)
        self.assertAlmostEqual(js["p_value"], mcnemar(8, 5), places=12)
        self.assertEqual(js["p_method"], "exact")
        self.assertLess(js["ci"][0], 0)

    def test_paired_pass_despite_wilson_overlap(self):
        b, c = self.single([(True, True, 60), (False, False, 30), (False, True, 10)])
        code, js = run(["--base", b, "--cand", c])
        self.assertEqual(code, 0)
        self.assertEqual(js["verdict"], "PASS")
        self.assertTrue(js["unpaired_wilson"]["overlap"])
        self.assertAlmostEqual(js["p_value"], mcnemar(10, 0), places=12)
        self.assertGreater(js["ci"][0], 0)

    def test_mcnemar_matches_many_random(self):
        rng = random.Random(11)
        for _ in range(25):
            w, l = rng.randint(0, 9), rng.randint(0, 9)
            both, neither = rng.randint(0, 6), rng.randint(0, 6)
            if w + l + both + neither < 10:
                neither += 10
            b, c = self.single([(False, True, w), (True, False, l), (True, True, both), (False, False, neither)])
            code, js = run(["--base", b, "--cand", c, "--bootstrap", "1000"])
            self.assertIn(code, (0, 1))
            self.assertAlmostEqual(js["p_value"], mcnemar(w, l), places=12, msg=(w, l))

    def test_bootstrap_ci_near_normal_approx(self):
        b, c = self.single([(True, True, 60), (False, False, 30), (False, True, 10)])
        _, js = run(["--base", b, "--cand", c, "--bootstrap", "20000"])
        d = [1] * 10 + [0] * 90
        m = sum(d) / 100
        sd = math.sqrt(sum((x - m) ** 2 for x in d) / 100)
        self.assertAlmostEqual(js["ci"][0], m - 1.96 * sd / 10, delta=0.02)
        self.assertAlmostEqual(js["ci"][1], m + 1.96 * sd / 10, delta=0.02)

    def test_bootstrap_ci_equals_binomial_quantiles(self):
        # d = ten 1s and ninety 0s: a bootstrap mean is exactly Binomial(100, 0.1)/100,
        # so the percentile CI must sit on its quantiles (computed here with math.comb).
        def q(p):
            acc = 0.0
            for k in range(101):
                acc += math.comb(100, k) * 0.1 ** k * 0.9 ** (100 - k)
                if acc >= p:
                    return k / 100
        b, c = self.single([(True, True, 60), (False, False, 30), (False, True, 10)])
        for level in (0.95, 0.90):
            _, js = run(["--base", b, "--cand", c, "--bootstrap", "20000", "--level", str(level)])
            a = (1 - level) / 2
            self.assertAlmostEqual(js["ci"][0], q(a), msg=level)
            self.assertAlmostEqual(js["ci"][1], q(1 - a), msg=level)

    def test_constant_diff_ci_collapses(self):
        b, c = [], []
        for i in range(30):
            for r in range(4):
                b.append({"task": f"x{i}", "run": r, "ok": r < 1})
                c.append({"task": f"x{i}", "run": r, "ok": r < 2})
        bp, cp = self.write("b.jsonl", b), self.write("c.jsonl", c)
        code, js = run(["--base", bp, "--cand", cp])
        self.assertEqual(code, 0)
        self.assertAlmostEqual(js["ci"][0], 0.25); self.assertAlmostEqual(js["ci"][1], 0.25)
        self.assertEqual(js["p_method"], "monte_carlo")
        self.assertAlmostEqual(js["p_value"], 1 / 20001, places=15)  # exact p ~ 2^-29, so 0 hits

    def test_identical_runs_fail_better(self):
        b, c = self.single([(True, True, 20), (False, False, 20)])
        code, js = run(["--base", b, "--cand", c])
        self.assertEqual(code, 1)
        self.assertEqual(js["p_value"], 1.0)
        self.assertEqual(js["ci"], [0.0, 0.0])

    def test_noninferior(self):
        b, c = self.single([(True, True, 81), (False, False, 18), (True, False, 1)])
        code, js = run(["--base", b, "--cand", c, "--claim", "noninferior", "--margin", "0.05"])
        self.assertEqual(code, 0, js)
        b, c = self.single([(True, True, 70), (False, False, 15), (True, False, 15)])
        code, js = run(["--base", b, "--cand", c, "--claim", "noninferior", "--margin", "0.05"])
        self.assertEqual(code, 1, js)
        code, js = run(["--base", b, "--cand", c, "--claim", "noninferior"])
        self.assertEqual(code, 2)

    def test_margin_on_better(self):
        b, c = self.single([(True, True, 60), (False, False, 30), (False, True, 10)])
        code, js = run(["--base", b, "--cand", c, "--margin", "0.08"])
        self.assertEqual(code, 1)

    def test_swap_is_symmetric(self):
        b, c = self.single([(True, True, 25), (False, False, 12), (False, True, 8), (True, False, 5)])
        _, j1 = run(["--base", b, "--cand", c])
        _, j2 = run(["--base", c, "--cand", b])
        self.assertAlmostEqual(j1["diff"], -j2["diff"])
        self.assertAlmostEqual(j1["p_value"], j2["p_value"])
        self.assertEqual((j1["wins"], j1["losses"]), (j2["losses"], j2["wins"]))

    def test_row_order_irrelevant_and_deterministic(self):
        pat = [(True, True, 25), (False, False, 12), (False, True, 8), (True, False, 5)]
        b, c = self.single(pat)
        _, j1 = run(["--base", b, "--cand", c])
        b, c = self.single(pat, shuffle=True)
        _, j2 = run(["--base", b, "--cand", c])
        self.assertEqual(j1, j2)

    def test_too_few_tasks_unverifiable(self):
        b, c = self.single([(False, True, 5)])
        code, js = run(["--base", b, "--cand", c])
        self.assertEqual(code, 3)
        self.assertEqual(js["verdict"], "UNVERIFIABLE")
        code, js = run(["--base", b, "--cand", c, "--min-tasks", "5"])
        self.assertEqual(code, 1)  # v1.1: judged, but 5 wins of 5 is p = 0.0625
        b, c = self.single([(False, True, 9)])
        self.assertEqual(run(["--base", b, "--cand", c])[0], 3)
        b, c = self.single([(False, True, 10)])
        self.assertEqual(run(["--base", b, "--cand", c])[0], 0)

    def test_dropped_tasks_rejected(self):
        b, c = self.single([(True, True, 40), (False, False, 10)])
        with open(c) as fh:
            rows = [json.loads(x) for x in fh][:-3]
        c2 = self.write("c2.jsonl", rows)
        code, js = run(["--base", b, "--cand", c2])
        self.assertEqual(code, 2)
        self.assertEqual(js["verdict"], "BAD_INPUT")

    def test_task_list_catches_drop_in_both(self):
        b, c = self.single([(True, True, 40), (False, True, 10)])
        tl = os.path.join(self.td, "tl.txt")
        with open(tl, "w") as fh:
            fh.write("\n".join([f"t{i:03d}" for i in range(52)]))
        code, _ = run(["--base", b, "--cand", c, "--task-list", tl])
        self.assertEqual(code, 2)
        with open(tl, "w") as fh:
            fh.write("\n".join([f"t{i:03d}" for i in range(49)]))
        code, _ = run(["--base", b, "--cand", c, "--task-list", tl])
        self.assertEqual(code, 2)
        with open(tl, "w") as fh:
            fh.write("\n".join([f"t{i:03d}" for i in range(50)]))
        code, _ = run(["--base", b, "--cand", c, "--task-list", tl])
        self.assertEqual(code, 0)

    def test_expect_runs(self):
        b, c = [], []
        for i in range(20):
            for r in range(5):
                b.append({"task": f"y{i}", "run": r, "ok": r < 2})
            for r in range(3):
                c.append({"task": f"y{i}", "run": r, "ok": True})
        bp, cp = self.write("b.jsonl", b), self.write("c.jsonl", c)
        code, js = run(["--base", bp, "--cand", cp])
        self.assertEqual(code, 0)
        self.assertEqual(js["runs_cand"], [3])
        code, _ = run(["--base", bp, "--cand", cp, "--expect-runs", "5"])
        self.assertEqual(code, 2)

    def test_bad_rows(self):
        good = {"task": "a", "run": 0, "ok": True}
        b = self.write("b.jsonl", [dict(good, task=f"a{i}") for i in range(12)])
        bad_lines = [
            "not json\n", "[1,2]\n", '{"run":0,"ok":true}\n', '{"task":"","run":0,"ok":true}\n',
            '{"task":5,"run":0,"ok":true}\n', '{"task":"a0","run":-1,"ok":true}\n',
            '{"task":"a0","run":1.5,"ok":true}\n', '{"task":"a0","run":true,"ok":true}\n',
            '{"task":"a0","run":0,"ok":1}\n', '{"task":"a0","run":0,"ok":"yes"}\n',
            '{"task":"a0","run":0}\n',
        ]
        bad_lines = [x.replace('"run":0', '"run":1') for x in bad_lines]
        for i, line in enumerate(bad_lines):
            c = self.write(f"c{i}.jsonl", [dict(good, task=f"a{k}") for k in range(12)], raw=line)
            code, js = run(["--base", b, "--cand", c])
            self.assertEqual(code, 2, line)
            self.assertEqual(js["verdict"], "BAD_INPUT", line)
        dup = self.write("dup.jsonl", [dict(good, task=f"a{k}") for k in range(12)] + [dict(good, task="a0")])
        ok_c = self.write("okc.jsonl", [dict(good, task=f"a{k}") for k in range(12)] + [dict(good, task="a0", run=1)])
        self.assertEqual(run(["--base", b, "--cand", ok_c])[0], 1)  # same file shape minus the fault is accepted
        self.assertEqual(run(["--base", b, "--cand", dup])[0], 2)
        gap = self.write("gap.jsonl", [dict(good, task=f"a{k}") for k in range(12)] + [dict(good, task="a0", run=2)])
        self.assertEqual(run(["--base", b, "--cand", gap])[0], 2)
        late = self.write("late.jsonl", [dict(good, task=f"a{k}", run=2) for k in range(12)])
        self.assertEqual(run(["--base", b, "--cand", late])[0], 2)
        empty = self.write("empty.jsonl", [])
        self.assertEqual(run(["--base", b, "--cand", empty])[0], 2)
        self.assertEqual(run(["--base", b, "--cand", os.path.join(self.td, "nope.jsonl")])[0], 2)

    def test_bad_args(self):
        b, c = self.single([(False, True, 12)])
        for extra in (["--level", "1.2"], ["--level", "0.4"], ["--margin", "-0.1"], ["--margin", "nan"],
                      ["--margin", "1"], ["--bootstrap", "10"], ["--mc", "5"], ["--min-tasks", "0"],
                      ["--expect-runs", "0"], ["--claim", "worse"], ["--margin", "abc"]):
            self.assertEqual(run(["--base", b, "--cand", c] + extra)[0], 2, extra)
        tl = self.write("tl.txt", [], raw="\n".join(f"t{i:03d}" for i in range(12)) + "\nt000\n")
        self.assertEqual(run(["--base", b, "--cand", c, "--task-list", self.write("tl2.txt", [], raw="\n".join(f"t{i:03d}" for i in range(12)))])[0], 0)
        self.assertEqual(run(["--base", b, "--cand", c, "--task-list", tl])[0], 2)


    # added in v1.1
    def wl(self, wins, losses, ties, *extra):
        b, c = self.single([(False, True, wins), (True, False, losses), (False, False, ties)])
        return run(["--base", b, "--cand", c, *extra])
    def test_few_wins_is_not_better_even_if_ci_clears_zero(self):
        for n in (10, 50, 100):
            code, js = self.wl(4, 0, n - 4)
            self.assertGreater(js["ci"][0], 0)
            self.assertAlmostEqual(js["p_value"], 0.125)
            self.assertEqual((code, js["verdict"], len(js["reasons"])), (1, "FAIL", 1))
    def test_five_vs_six_wins(self):
        self.assertEqual(self.wl(5, 0, 45)[0], 1)   # p = 2/32 = 0.0625
        self.assertEqual(self.wl(6, 0, 44)[0], 0)   # p = 2/64 = 0.03125
    def test_level_sets_the_p_bar(self):
        self.assertEqual(self.wl(5, 0, 45, "--level", "0.9")[0], 0)   # 0.0625 <= 0.10
        self.assertEqual(self.wl(6, 0, 44, "--level", "0.99")[0], 1)  # 0.03125 > 0.01
    def test_noninferior_does_not_need_p(self):
        self.assertEqual(self.wl(4, 0, 46, "--claim", "noninferior", "--margin", "0.05")[0], 0)
    def test_significant_p_but_ci_below_margin(self):
        code, js = self.wl(10, 0, 90, "--margin", "0.09")
        self.assertLess(js["p_value"], 0.01)
        self.assertEqual(code, 1)
    def test_ci_low_exactly_on_the_margin_fails(self):
        lo = self.wl(10, 0, 90)[1]["ci"][0]
        self.assertGreater(lo, 0)
        self.assertEqual(self.wl(10, 0, 90, "--margin", repr(lo))[0], 1)
        self.assertEqual(self.wl(10, 0, 90, "--margin", repr(lo - 1e-9))[0], 0)
    def test_duplicate_json_key(self):
        raw = "".join('{"task":"t%d","run":0,"ok":false,"ok":true}\n' % i for i in range(20))
        c = self.write("dup.jsonl", [], raw=raw)
        b = self.write("ok.jsonl", [{"task": "t%d" % i, "run": 0, "ok": False} for i in range(20)])
        self.assertEqual(run(["--base", b, "--cand", c])[0], 2)

if __name__ == "__main__":
    unittest.main()
