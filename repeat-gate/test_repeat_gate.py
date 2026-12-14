#!/usr/bin/env python3
"""Tests for repeat-gate. Only exit codes and --json fields are checked, never the printed summary.
Expected pass^k / pass@k are computed by enumerating every k-subset of runs, not by the formula under test."""
import itertools
import json
import os
import random
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
GATE = os.path.join(HERE, "repeat_gate.py")
sys.path.insert(0, HERE)
import make_examples  # noqa: E402


def run(args, stdin=None):
    p = subprocess.run([sys.executable, "-B", GATE] + args, input=stdin,
                       capture_output=True, text=True, timeout=60)
    return p.returncode, p.stdout


def run_json(args, stdin=None):
    code, out = run(args + ["--json"], stdin)
    return code, json.loads(out)


def brute(oks, k):
    subs = list(itertools.combinations(oks, k))
    all_ok = sum(1 for s in subs if all(s)) / len(subs)
    any_ok = sum(1 for s in subs if any(s)) / len(subs)
    return all_ok, any_ok


def jsonl(rows):
    return "".join(json.dumps(r) + "\n" for r in rows)


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="repeat_gate_test_")
        cls.ex = os.path.join(cls.tmp, "examples")
        make_examples.main(cls.ex)

    def f(self, name):
        return os.path.join(self.ex, name + ".jsonl")

    def write(self, name, text):
        p = os.path.join(self.tmp, name)
        with open(p, "w", encoding="utf-8") as fh:
            fh.write(text)
        return p


class TestMath(Base):
    def test_random_against_brute_force(self):
        rng = random.Random(7)
        for trial in range(40):
            ntask = rng.randint(1, 6)
            k = rng.randint(1, 5)
            rows, expect_hat, expect_at, expect_p1 = [], [], [], []
            for t in range(ntask):
                n = rng.randint(k, 9)
                oks = [rng.random() < 0.7 for _ in range(n)]
                rows += [{"task": "x%d" % t, "run": r, "ok": o} for r, o in enumerate(oks)]
                h, a = brute(oks, k)
                expect_hat.append(h)
                expect_at.append(a)
                expect_p1.append(sum(oks) / n)
            code, out = run_json(["-", "--k", str(k), "--min-pass-hat-k", "0"], jsonl(rows))
            self.assertEqual(code, 0, out)
            self.assertAlmostEqual(out["mean_pass_hat_k"], sum(expect_hat) / ntask, places=12)
            self.assertAlmostEqual(out["mean_pass_at_k"], sum(expect_at) / ntask, places=12)
            self.assertAlmostEqual(out["mean_pass_at_1"], sum(expect_p1) / ntask, places=12)
            for e, h in zip(out["per_task"], expect_hat):
                self.assertAlmostEqual(e["pass_hat_k"], h, places=12)

    def test_k1_equals_pass_at_1(self):
        code, out = run_json([self.f("one_slip"), "--k", "1", "--min-pass-hat-k", "0"])
        self.assertEqual(code, 0)
        self.assertAlmostEqual(out["mean_pass_hat_k"], 0.9, places=12)
        self.assertAlmostEqual(out["mean_pass_at_k"], 0.9, places=12)


class TestExamples(Base):
    def test_steady_passes(self):
        code, out = run_json([self.f("steady"), "--k", "5", "--min-pass-hat-k", "0.9", "--min-lower", "0.8"])
        self.assertEqual(code, 0)
        self.assertEqual(out["verdict"], "PASS")
        self.assertEqual(out["mean_pass_hat_k"], 1.0)
        self.assertEqual(out["flaky_tasks"], [])

    def test_one_slip_fails(self):
        # every task 9/10: pass@1 0.9; pass^5 = C(9,5)/C(10,5) = 126/252 = 0.5
        code, out = run_json([self.f("one_slip"), "--k", "5", "--min-pass-hat-k", "0.9"])
        self.assertEqual(code, 1)
        self.assertEqual(out["verdict"], "FAIL")
        self.assertAlmostEqual(out["mean_pass_at_1"], 0.9, places=12)
        self.assertAlmostEqual(out["mean_pass_hat_k"], 0.5, places=12)
        self.assertAlmostEqual(out["naive_pass_at_1_pow_k"], 0.9 ** 5, places=12)
        self.assertEqual(len(out["flaky_tasks"]), 20)
        self.assertAlmostEqual(out["mean_pass_at_k"], 1.0, places=12)

    def test_one_slip_passes_low_bar(self):
        code, out = run_json([self.f("one_slip"), "--k", "5", "--min-pass-hat-k", "0.5"])
        self.assertEqual(code, 0)

    def test_infra_counts_as_failure(self):
        # 19 tasks at 1.0, t00 at 9/10 -> 0.5; mean 19.5/20
        code, out = run_json([self.f("infra"), "--k", "5", "--min-pass-hat-k", "0.98"])
        self.assertEqual(code, 1)
        self.assertAlmostEqual(out["mean_pass_hat_k"], 0.975, places=12)
        self.assertEqual(out["infra_failures"], 1)
        self.assertEqual(out["flaky_tasks"], ["t00"])

    def test_lower_bound_can_fail_alone(self):
        code, out = run_json([self.f("infra"), "--k", "5", "--min-pass-hat-k", "0.9", "--min-lower", "0.99"])
        self.assertEqual(code, 1)
        self.assertGreaterEqual(out["mean_pass_hat_k"], 0.9)
        self.assertLess(out["bootstrap_lower_95"], 0.99)
        self.assertEqual(len(out["reasons"]), 1)

    def test_bootstrap_deterministic_and_bounded(self):
        a = run_json([self.f("infra"), "--k", "5", "--min-pass-hat-k", "0", "--min-lower", "0", "--seed", "3"])[1]
        b = run_json([self.f("infra"), "--k", "5", "--min-pass-hat-k", "0", "--min-lower", "0", "--seed", "3"])[1]
        self.assertEqual(a["bootstrap_lower_95"], b["bootstrap_lower_95"])
        self.assertLessEqual(a["bootstrap_lower_95"], a["mean_pass_hat_k"])
        # a resample mean is 1 - 0.5*j/20 (j = times t00 is drawn), so the bound sits on a 1/40 grid
        x = a["bootstrap_lower_95"] * 40
        self.assertAlmostEqual(x, round(x), places=9)
        self.assertGreaterEqual(a["bootstrap_lower_95"], 0.5)
        self.assertLess(a["bootstrap_lower_95"], 1.0)

    def test_short_is_unverifiable(self):
        code, out = run_json([self.f("short"), "--k", "5", "--min-pass-hat-k", "0"])
        self.assertEqual(code, 3)
        self.assertEqual(out["verdict"], "UNVERIFIABLE")
        self.assertNotIn("mean_pass_hat_k", out)

    def test_always_failing_is_not_flaky(self):
        rows = [{"task": "dead", "run": r, "ok": False} for r in range(6)]
        rows += [{"task": "half", "run": r, "ok": r % 2 == 0} for r in range(6)]
        code, out = run_json(["-", "--k", "3", "--min-pass-hat-k", "0"], jsonl(rows))
        self.assertEqual(code, 0)
        self.assertEqual(out["flaky_tasks"], ["half"])
        # half: C(3,3)/C(6,3) = 1/20; dead: 0
        self.assertAlmostEqual(out["mean_pass_hat_k"], 0.025, places=12)

    def test_run_ids_from_one_ok(self):
        rows = [{"task": "a", "run": r, "ok": True} for r in range(1, 6)]
        code, out = run_json(["-", "--k", "5", "--min-pass-hat-k", "1"], jsonl(rows))
        self.assertEqual(code, 0)


class TestBadInput(Base):
    def bad(self, args, stdin=None):
        code, out = run_json(args, stdin)
        self.assertEqual(code, 2, out)
        self.assertEqual(out["verdict"], "BAD_INPUT")
        return out

    def test_dropped_runs(self):
        out = self.bad([self.f("dropped"), "--k", "5", "--min-pass-hat-k", "0"])
        self.assertIn("contiguous", out["reasons"][0])

    def test_truncated_tail_needs_expect_runs(self):
        rows = [{"task": "a", "run": r, "ok": True} for r in range(10)]
        rows += [{"task": "b", "run": r, "ok": True} for r in range(8)]
        code, _ = run_json(["-", "--k", "5", "--min-pass-hat-k", "0"], jsonl(rows))
        self.assertEqual(code, 0)  # known limit without --expect-runs
        self.bad(["-", "--k", "5", "--min-pass-hat-k", "0", "--expect-runs", "10"], jsonl(rows))

    def test_task_list_missing_and_extra(self):
        rows = [{"task": "a", "run": r, "ok": True} for r in range(5)]
        lst = self.write("list1.txt", "a\nb\n")
        out = self.bad(["-", "--k", "5", "--min-pass-hat-k", "0", "--task-list", lst], jsonl(rows))
        self.assertIn("b", out["reasons"][0])
        lst2 = self.write("list2.txt", "z\n")
        self.bad(["-", "--k", "5", "--min-pass-hat-k", "0", "--task-list", lst2], jsonl(rows))
        rows2 = rows + [{"task": "b", "run": r, "ok": True} for r in range(5)]
        lst5 = self.write("list5.txt", "a\n")
        out = self.bad(["-", "--k", "5", "--min-pass-hat-k", "0", "--task-list", lst5], jsonl(rows2))
        self.assertIn("not in the task list", out["reasons"][0])
        lst3 = self.write("list3.txt", "a\na\n")
        self.bad(["-", "--k", "5", "--min-pass-hat-k", "0", "--task-list", lst3], jsonl(rows))
        lst4 = self.write("list4.txt", "a\n")
        code, _ = run_json(["-", "--k", "5", "--min-pass-hat-k", "0", "--task-list", lst4], jsonl(rows))
        self.assertEqual(code, 0)

    def test_row_shapes(self):
        cases = [
            "not json\n",
            "[1,2]\n",
            '{"run":0,"ok":true}\n',
            '{"task":"a","ok":true}\n',
            '{"task":"a","run":0}\n',
            '{"task":"","run":0,"ok":true}\n',
            '{"task":3,"run":0,"ok":true}\n',
            '{"task":"a","run":-1,"ok":true}\n',
            '{"task":"a","run":1.0,"ok":true}\n',
            '{"task":"a","run":true,"ok":true}\n',
            '{"task":"a","run":0,"ok":1}\n',
            '{"task":"a","run":0,"ok":"true"}\n',
            '{"task":"a","run":0,"ok":true,"infra":"no"}\n',
            '{"task":"a","run":0,"ok":true,"infra":true}\n',
            '{"task":"a","run":0,"ok":true}\n{"task":"a","run":0,"ok":false}\n',
            '{"task":"a","run":2,"ok":true}\n{"task":"a","run":3,"ok":true}\n',
            "",
            "\n\n",
        ]
        for text in cases:
            with self.subTest(text=text):
                self.bad(["-", "--k", "1", "--min-pass-hat-k", "0"], text)

    def test_bad_flags(self):
        ok = jsonl([{"task": "a", "run": 0, "ok": True}])
        for args in (["--k", "0", "--min-pass-hat-k", "0"],
                     ["--k", "1", "--min-pass-hat-k", "1.5"],
                     ["--k", "1", "--min-pass-hat-k", "nan"],
                     ["--k", "1", "--min-pass-hat-k", "0", "--min-lower", "-0.1"],
                     ["--k", "1", "--min-pass-hat-k", "0", "--bootstrap", "5"],
                     ["--k", "1", "--min-pass-hat-k", "0", "--expect-runs", "0"]):
            with self.subTest(args=args):
                self.bad(["-"] + args, ok)
        code, _ = run(["-", "--min-pass-hat-k", "0"], ok)  # missing --k
        self.assertEqual(code, 2)
        code, _ = run([os.path.join(self.tmp, "nope.jsonl"), "--k", "1", "--min-pass-hat-k", "0", "--json"])
        self.assertEqual(code, 2)


if __name__ == "__main__":
    unittest.main(verbosity=1)
