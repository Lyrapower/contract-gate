#!/usr/bin/env python3
"""Tests for judge-gate. Only exit codes and --json fields are checked."""
import json, os, subprocess, sys, tempfile, unittest
from fractions import Fraction

HERE = os.path.dirname(os.path.abspath(__file__))
GATE = os.environ.get("JUDGE_GATE", os.path.join(HERE, "judge_gate.py"))


def run(*args):
    p = subprocess.run([sys.executable, "-B", GATE, "--json"] + list(args),
                       capture_output=True, text=True, timeout=120)
    out = json.loads(p.stdout) if p.stdout.strip() else None
    return p.returncode, out


def pick_for(order, v):
    if v == "tie":
        return "tie"
    return "first" if v == ("1" if order == "12" else "2") else "second"


class Files:
    def __init__(self):
        self.d = tempfile.mkdtemp()
        self.k = 0

    def write(self, rows, raw=None):
        self.k += 1
        path = os.path.join(self.d, "f%d.jsonl" % self.k)
        with open(path, "w", encoding="utf-8") as fh:
            if raw is not None:
                fh.write(raw)
            else:
                for r in rows:
                    fh.write(json.dumps(r) + "\n")
        return path


def judgments(verdicts, reps=1):
    """verdicts: {item: underlying verdict} or {item: (v12, v21)}; same every rep."""
    rows = []
    for item, v in verdicts.items():
        v12, v21 = (v, v) if isinstance(v, str) else v
        for rep in range(reps):
            rows.append({"item": item, "order": "12", "rep": rep, "pick": pick_for("12", v12)})
            rows.append({"item": item, "order": "21", "rep": rep, "pick": pick_for("21", v21)})
    return rows


def gold_rows(g):
    return [{"item": k, "gold": v} for k, v in g.items()]


def kappa_by_hand(conf):
    """conf[j][g] counts; Cohen's kappa with Fractions."""
    n = sum(map(sum, conf))
    po = Fraction(sum(conf[i][i] for i in range(len(conf))), n)
    pe = sum(Fraction(sum(conf[i]), n) * Fraction(sum(r[i] for r in conf), n) for i in range(len(conf)))
    return (po - pe) / (1 - pe)


def from_confusion(conf, labels=("1", "2", "tie")):
    verdicts, gold, k = {}, {}, 0
    for j, jl in enumerate(labels):
        for g, gl in enumerate(labels):
            for _ in range(conf[j][g]):
                name = "i%04d" % k
                k += 1
                verdicts[name] = jl
                gold[name] = gl
    return verdicts, gold


class T(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.f = Files()
        cls.ex = os.path.join(cls.f.d, "examples")
        subprocess.run([sys.executable, "-B", os.path.join(HERE, "make_examples.py"), cls.ex], check=True)

    def test_kappa_2x2_literal(self):
        conf = [[4, 1, 0], [1, 4, 0], [0, 0, 0]]
        self.assertEqual(kappa_by_hand([[4, 1], [1, 4]]), Fraction(3, 5))
        v, g = from_confusion(conf)
        code, out = run("--judgments", self.f.write(judgments(v)), "--gold", self.f.write(gold_rows(g)), "--min-items", "1", "--min-kappa", "-1")
        self.assertEqual(code, 0)
        self.assertAlmostEqual(out["kappa"], 0.6, places=12)
        self.assertAlmostEqual(out["exact_match"], 0.8, places=12)

    def test_kappa_3x3_literal(self):
        conf = [[20, 5, 0], [5, 15, 5], [0, 0, 10]]
        self.assertEqual(kappa_by_hand(conf), Fraction(1425, 2325))
        v, g = from_confusion(conf)
        code, out = run("--judgments", self.f.write(judgments(v, reps=2)), "--gold", self.f.write(gold_rows(g)), "--min-kappa", "0.5")
        self.assertAlmostEqual(out["kappa"], 1425 / 2325, places=12)
        self.assertEqual(out["items"], 60)
        self.assertEqual(out["judgments"], 240)
        self.assertEqual(out["retest"], 1.0)

    def test_example_good_passes(self):
        code, out = run("--judgments", os.path.join(self.ex, "good.jsonl"), "--gold", os.path.join(self.ex, "gold.jsonl"))
        self.assertEqual((code, out["status"], out["problems"]), (0, "PASS", []))
        self.assertLessEqual(out["kappa_lower"], out["kappa"])
        self.assertGreaterEqual(out["kappa_lower"], 0.6)

    def test_example_first_biased(self):
        code, out = run("--judgments", os.path.join(self.ex, "first_biased.jsonl"), "--gold", os.path.join(self.ex, "gold.jsonl"))
        self.assertEqual(code, 1)
        self.assertEqual(out["problems"], ["POSITION_BIAS", "ORDER_FLIP", "LOW_KAPPA"])
        self.assertEqual((out["retest"], out["position_bias"], out["flip_rate"], out["p_first"]), (1.0, 0.5, 1.0, 1.0))

    def test_example_majority_exact_match_is_not_kappa(self):
        code, out = run("--judgments", os.path.join(self.ex, "majority.jsonl"), "--gold", os.path.join(self.ex, "majority_gold.jsonl"))
        self.assertEqual(code, 1)
        self.assertEqual(out["problems"], ["LOW_KAPPA"])
        self.assertAlmostEqual(out["exact_match"], 0.9, places=12)
        self.assertAlmostEqual(out["kappa"], 0.0, places=12)
        self.assertEqual((out["retest"], out["position_bias"], out["flip_rate"]), (1.0, 0.0, 0.0))

    def test_no_gold_is_unverifiable_not_pass(self):
        code, out = run("--judgments", os.path.join(self.ex, "good.jsonl"))
        self.assertEqual((code, out["status"], out["problems"]), (3, "UNVERIFIABLE", ["NO_GOLD"]))
        code, out = run("--judgments", os.path.join(self.ex, "first_biased.jsonl"))
        self.assertEqual(code, 1)
        self.assertEqual(out["problems"], ["POSITION_BIAS", "ORDER_FLIP", "NO_GOLD"])

    def test_position_bias_and_flip_literal(self):
        # 32 items judged correctly, 8 items where the judge picks "first" in both orders.
        v, g = {}, {}
        for i in range(40):
            name = "p%02d" % i
            g[name] = "1" if i % 2 else "2"
            v[name] = g[name] if i < 32 else ("1", "2")  # first in 12 -> 1, first in 21 -> 2
        code, out = run("--judgments", self.f.write(judgments(v)), "--gold", self.f.write(gold_rows(g)), "--min-kappa", "-1", "--max-flip", "1")
        self.assertAlmostEqual(out["p_first"], 48 / 80, places=12)
        self.assertAlmostEqual(out["position_bias"], 0.1, places=12)
        self.assertAlmostEqual(out["flip_rate"], 8 / 40, places=12)
        self.assertEqual(code, 1)
        self.assertEqual(out["problems"], ["POSITION_BIAS"])
        code, out = run("--judgments", self.f.write(judgments(v)), "--gold", self.f.write(gold_rows(g)), "--min-kappa", "-1", "--max-flip", "0.2", "--max-position-bias", "0.1")
        self.assertEqual(code, 0)  # thresholds are inclusive
        code, out = run("--judgments", self.f.write(judgments(v)), "--gold", self.f.write(gold_rows(g)), "--min-kappa", "-1", "--max-flip", "0.19", "--max-position-bias", "0.1")
        self.assertEqual(out["problems"], ["ORDER_FLIP"])

    def test_retest_literal(self):
        rows = []
        for rep, pick in enumerate(["first", "first", "second"]):
            rows.append({"item": "a", "order": "12", "rep": rep, "pick": pick})
            rows.append({"item": "a", "order": "21", "rep": rep, "pick": "second"})
        code, out = run("--judgments", self.f.write(rows), "--max-flip", "1", "--max-position-bias", "0.5")
        # order 12: pairs (f,f) (f,s) (f,s) -> 1 of 3; order 21: 3 of 3 -> 4/6
        self.assertAlmostEqual(out["retest"], 4 / 6, places=12)
        # underlying: 12 gives 1,1,2 ; 21 'second' -> 1,1,1 -> 1 flip of 3
        self.assertAlmostEqual(out["flip_rate"], 1 / 3, places=12)
        self.assertAlmostEqual(out["flip_excess"], 0.0, places=12)
        self.assertEqual(code, 3)

    def test_noise_is_not_order_effect(self):
        # order 12 says 1 then 2, order 21 says 2 then 1: every rep flips, but so does every rep pair
        g = {"n%02d" % i: "1" if i % 2 else "2" for i in range(30)}
        rows = []
        for n in g:
            for o, seq in (("12", "12"), ("21", "21")):
                for rep, v in enumerate(seq):
                    rows.append({"item": n, "order": o, "rep": rep, "pick": pick_for(o, v)})
        code, out = run("--judgments", self.f.write(rows), "--gold", self.f.write(gold_rows(g)))
        self.assertEqual((out["flip_rate"], out["retest"], out["flip_excess"], out["position_bias"]), (1.0, 0.0, 0.0, 0.0))
        self.assertEqual((code, out["problems"]), (1, ["LOW_KAPPA"]))
        self.assertAlmostEqual(out["exact_match"], 0.5, places=12)

    def test_first_biased_has_full_excess(self):
        out = run("--judgments", os.path.join(self.ex, "first_biased.jsonl"))[1]
        self.assertEqual(out["flip_excess"], 1.0)

    def test_single_rep_retest_none(self):
        v = {"x%d" % i: "1" for i in range(3)}
        code, out = run("--judgments", self.f.write(judgments(v)))
        self.assertIsNone(out["retest"])
        self.assertIsNone(out["flip_excess"])

    def test_perfect_judge_bootstrap_and_determinism(self):
        g = {"q%02d" % i: ("1", "2", "tie")[i % 3] for i in range(45)}
        jp, gp = self.f.write(judgments(g, 2)), self.f.write(gold_rows(g))
        code, out = run("--judgments", jp, "--gold", gp, "--min-kappa", "1")
        self.assertEqual((code, out["kappa"], out["kappa_lower"]), (0, 1.0, 1.0))
        a = run("--judgments", os.path.join(self.ex, "good.jsonl"), "--gold", os.path.join(self.ex, "gold.jsonl"), "--seed", "3")[1]
        b = run("--judgments", os.path.join(self.ex, "good.jsonl"), "--gold", os.path.join(self.ex, "gold.jsonl"), "--seed", "3")[1]
        self.assertEqual(a, b)
        exact = run("--judgments", os.path.join(self.ex, "good.jsonl"), "--gold", os.path.join(self.ex, "gold.jsonl"), "--min-kappa", str(a["kappa_lower"]), "--seed", "3")
        self.assertEqual(exact[0], 0)
        above = run("--judgments", os.path.join(self.ex, "good.jsonl"), "--gold", os.path.join(self.ex, "gold.jsonl"), "--min-kappa", str(a["kappa_lower"] + 1e-9), "--seed", "3")
        self.assertEqual((above[0], above[1]["problems"]), (1, ["LOW_KAPPA"]))

    def test_lower_bound_below_point_for_noisy_judge(self):
        conf = [[20, 5, 0], [5, 15, 5], [0, 0, 10]]
        v, g = from_confusion(conf)
        code, out = run("--judgments", self.f.write(judgments(v)), "--gold", self.f.write(gold_rows(g)), "--min-kappa", "0.6")
        self.assertLess(out["kappa_lower"], out["kappa"] - 0.05)
        self.assertEqual((code, out["problems"]), (1, ["LOW_KAPPA"]))

    def test_too_few_items(self):
        g = {"q%d" % i: "1" if i % 2 else "2" for i in range(10)}
        code, out = run("--judgments", self.f.write(judgments(g)), "--gold", self.f.write(gold_rows(g)))
        self.assertEqual((code, out["problems"]), (3, ["TOO_FEW_ITEMS"]))
        code, out = run("--judgments", self.f.write(judgments(g)), "--gold", self.f.write(gold_rows(g)), "--min-items", "10")
        self.assertEqual(code, 0)

    def test_kappa_undefined(self):
        g = {"q%d" % i: "1" for i in range(40)}
        code, out = run("--judgments", self.f.write(judgments(g)), "--gold", self.f.write(gold_rows(g)))
        self.assertEqual((code, out["problems"], out["kappa"]), (3, ["KAPPA_UNDEFINED"], None))
        self.assertEqual(out["exact_match"], 1.0)

    def test_bad_inputs_exit_2(self):
        ok = {"item": "a", "order": "12", "rep": 0, "pick": "first"}
        ok2 = {"item": "a", "order": "21", "rep": 0, "pick": "first"}
        g_ok = self.f.write(gold_rows({"a": "1"}))
        bad_j = {
            "not json": "{nope\n",
            "nan": '{"item":"a","order":"12","rep":NaN,"pick":"first"}\n',
            "array": "[1,2]\n",
            "empty": "",
            "missing pick": json.dumps({"item": "a", "order": "12", "rep": 0}) + "\n" + json.dumps(ok2) + "\n",
            "bad order": "\n".join(json.dumps(dict(ok, order=o)) for o in ["AB"]) + "\n" + json.dumps(ok2) + "\n",
            "bad pick": json.dumps(dict(ok, pick="A")) + "\n" + json.dumps(ok2) + "\n",
            "rep bool": json.dumps(dict(ok, rep=True)) + "\n" + json.dumps(ok2) + "\n",
            "rep float": json.dumps(dict(ok, rep=0.0)) + "\n" + json.dumps(ok2) + "\n",
            "rep negative": json.dumps(dict(ok, rep=-1)) + "\n" + json.dumps(ok2) + "\n",
            "item empty": json.dumps(dict(ok, item="")) + "\n",
            "item int": json.dumps(dict(ok, item=3)) + "\n",
            "duplicate": json.dumps(ok) + "\n" + json.dumps(ok) + "\n" + json.dumps(ok2) + "\n",
            "missing order 21": json.dumps(ok) + "\n",
            "rep gap": json.dumps(ok) + "\n" + json.dumps(dict(ok, rep=2)) + "\n" + json.dumps(ok2) + "\n" + json.dumps(dict(ok2, rep=1)) + "\n",
            "unequal reps": json.dumps(ok) + "\n" + json.dumps(dict(ok, rep=1)) + "\n" + json.dumps(ok2) + "\n",
        }
        for name, raw in bad_j.items():
            with self.subTest(name=name):
                code, out = run("--judgments", self.f.write(None, raw=raw), "--gold", g_ok)
                self.assertEqual(code, 2)
                self.assertEqual(out["status"], "BAD_INPUT")
        good_j = self.f.write([ok, ok2])
        bad_g = {
            "gold value": '{"item":"a","gold":"A"}\n',
            "gold duplicate": '{"item":"a","gold":"1"}\n{"item":"a","gold":"2"}\n',
            "gold extra key": '{"item":"a","gold":"1","note":"x"}\n',
            "gold missing": '{"item":"a"}\n',
            "gold empty": "",
            "gold extra item": '{"item":"a","gold":"1"}\n{"item":"b","gold":"1"}\n',
            "gold missing item": '{"item":"b","gold":"1"}\n',
            "gold not json": "x\n",
        }
        for name, raw in bad_g.items():
            with self.subTest(name=name):
                code, out = run("--judgments", good_j, "--gold", self.f.write(None, raw=raw))
                self.assertEqual(code, 2)
        for args in (["--expect-reps", "2"], ["--min-kappa", "1.5"], ["--max-position-bias", "0.6"],
                     ["--max-flip", "-0.1"], ["--bootstrap", "10"], ["--min-items", "0"]):
            with self.subTest(args=args):
                self.assertEqual(run("--judgments", good_j, *args)[0], 2)
        self.assertEqual(run("--judgments", os.path.join(self.f.d, "nope.jsonl"))[0], 2)
        p = subprocess.run([sys.executable, "-B", GATE, "--judgments", good_j, "--bogus"], capture_output=True)
        self.assertEqual(p.returncode, 2)

    def test_second_biased_sign_and_inclusive_bias(self):
        g = {"s%02d" % i: "1" if i % 2 else "2" for i in range(30)}
        rows = [{"item": n, "order": o, "rep": 0, "pick": "second"} for n in g for o in ("12", "21")]
        code, out = run("--judgments", self.f.write(rows), "--gold", self.f.write(gold_rows(g)),
                        "--min-kappa", "-1", "--max-flip", "1", "--max-position-bias", "0.5")
        self.assertEqual((out["p_first"], out["position_bias"]), (0.0, 0.5))
        self.assertEqual(code, 0)

    def test_undefined_resample_counts_as_worst(self):
        # 3 items, gold 1,1,2, perfect judge: about 30% of resamples hold only gold "1" -> kappa undefined
        g = {"u0": "1", "u1": "1", "u2": "2"}
        code, out = run("--judgments", self.f.write(judgments(g)), "--gold", self.f.write(gold_rows(g)),
                        "--min-items", "1", "--min-kappa", "-1")
        self.assertEqual((out["kappa"], out["kappa_lower"]), (1.0, -1.0))

    def test_every_rep_counts_against_gold(self):
        g = {"r%02d" % i: "1" if i % 2 else "2" for i in range(30)}
        rows = []
        for n, v in g.items():
            wrong = "2" if v == "1" else "1"
            for o in ("12", "21"):
                rows.append({"item": n, "order": o, "rep": 0, "pick": pick_for(o, v)})
                rows.append({"item": n, "order": o, "rep": 1, "pick": pick_for(o, wrong)})
        code, out = run("--judgments", self.f.write(rows), "--gold", self.f.write(gold_rows(g)), "--min-kappa", "-1")
        self.assertAlmostEqual(out["exact_match"], 0.5, places=12)
        self.assertEqual(out["retest"], 0.0)

    def test_bool_rep_is_not_int(self):
        rows = [{"item": "a", "order": "12", "rep": 0, "pick": "first"},
                {"item": "a", "order": "12", "rep": True, "pick": "first"},
                {"item": "a", "order": "21", "rep": 0, "pick": "second"},
                {"item": "a", "order": "21", "rep": 1, "pick": "second"}]
        self.assertEqual(run("--judgments", self.f.write(rows))[0], 2)

    def test_nan_anywhere_rejected(self):
        raw = ('{"item":"a","order":"12","rep":0,"pick":"first","score":NaN}\n'
               '{"item":"a","order":"21","rep":0,"pick":"second"}\n')
        self.assertEqual(run("--judgments", self.f.write(None, raw=raw))[0], 2)
        raw2 = raw.replace("NaN", "1")
        self.assertEqual(run("--judgments", self.f.write(None, raw=raw2), "--max-position-bias", "0.5")[0], 3)

    def test_expect_reps_matches(self):
        g = {"q%d" % i: "1" if i % 2 else "2" for i in range(30)}
        code, out = run("--judgments", self.f.write(judgments(g, reps=3)), "--gold", self.f.write(gold_rows(g)), "--expect-reps", "3")
        self.assertEqual(code, 0)


if __name__ == "__main__":
    unittest.main(verbosity=1)
