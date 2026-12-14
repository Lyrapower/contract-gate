#!/usr/bin/env python3
"""Tests for universe-gate. Judges only exit codes and --json fields.
Expected counts are written by hand from the example design in make_examples.py
(24 monthly rebalance dates 2024-01..2025-12; NEW joins 2025-03-03; DEAD last day
2025-06-30; SPLT 2-for-1 on 2025-01-15), not computed by the gate."""
import json, os, subprocess, sys, tempfile, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
GATE = os.environ.get("UG_GATE", os.path.join(HERE, "universe_gate.py"))


def run(*args):
    p = subprocess.run([sys.executable, "-B", GATE, "--json", *args], capture_output=True, text=True)
    try:
        out = json.loads(p.stdout)
    except Exception:
        out = None
    return p.returncode, out


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.ex = os.path.join(cls.tmp.name, "ex")
        subprocess.run([sys.executable, "-B", os.path.join(HERE, "make_examples.py"), cls.ex], check=True)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def f(self, name):
        return os.path.join(self.ex, name)

    def write(self, name, text):
        p = os.path.join(self.tmp.name, name)
        with open(p, "w") as fh:
            fh.write(text)
        return p

    def count(self, out, code, symbol=None):
        return sum(1 for x in out["findings"] if x["code"] == code and (symbol is None or x["symbol"] == symbol))


class Examples(Base):
    def full(self, prices, universe):
        return run("--prices", self.f(prices), "--universe", self.f(universe),
                   "--membership", self.f("membership.csv"), "--splits", self.f("splits.csv"))

    def test_good_passes(self):
        code, out = self.full("prices_adj.csv", "universe_pit.csv")
        self.assertEqual(code, 0); self.assertEqual(out["verdict"], "PASS"); self.assertEqual(out["findings"], [])

    def test_unadjusted_split(self):
        code, out = self.full("prices_raw.csv", "universe_pit.csv")
        self.assertEqual(code, 1)
        self.assertEqual([(x["code"], x["symbol"], x["date"]) for x in out["findings"]],
                         [("UNADJUSTED_SPLIT", "SPLT", "2025-01-15")])

    def test_survivor_only_universe(self):
        code, out = self.full("prices_adj.csv", "universe_survivor.csv")
        self.assertEqual(code, 1)
        self.assertEqual(self.count(out, "NOT_A_MEMBER", "NEW"), 14)     # 2024-01..2025-02
        self.assertEqual(self.count(out, "MISSING_MEMBER", "DEAD"), 18)  # 2024-01..2025-06
        self.assertEqual(len(out["findings"]), 32)
        first_new = min(x["date"] for x in out["findings"] if x["symbol"] == "NEW")
        last_new = max(x["date"] for x in out["findings"] if x["symbol"] == "NEW")
        self.assertEqual((first_new, last_new), ("2024-01-01", "2025-02-03"))

    def test_zombie_universe(self):
        code, out = self.full("prices_adj.csv", "universe_zombie.csv")
        self.assertEqual(code, 1)
        self.assertEqual(self.count(out, "NO_PRICE", "DEAD"), 6)       # 2025-07..2025-12
        self.assertEqual(self.count(out, "NOT_A_MEMBER", "DEAD"), 6)
        self.assertEqual(len(out["findings"]), 12)

    def test_no_membership_is_unverifiable_not_pass(self):
        code, out = run("--prices", self.f("prices_adj.csv"), "--universe", self.f("universe_survivor.csv"))
        self.assertEqual(code, 3); self.assertEqual(out["verdict"], "UNVERIFIABLE")
        self.assertFalse(out["checked"]["membership"])

    def test_unlisted_split_still_caught(self):
        code, out = run("--prices", self.f("prices_raw.csv"), "--universe", self.f("universe_pit.csv"),
                        "--membership", self.f("membership.csv"))
        self.assertEqual(code, 1)
        self.assertEqual([(x["code"], x["symbol"], x["date"]) for x in out["findings"]],
                         [("SPLIT_LIKE_JUMP", "SPLT", "2025-01-15")])

    def test_no_membership_but_failure_is_fail(self):
        code, out = run("--prices", self.f("prices_raw.csv"), "--universe", self.f("universe_pit.csv"))
        self.assertEqual(code, 1); self.assertEqual(out["verdict"], "FAIL")


class Jumps(Base):
    def gate(self, closes, splits=None, tol=None):
        lines = ["date,symbol,close"] + [f"2025-01-{i+1:02d},X,{c}" for i, c in enumerate(closes)]
        p = self.write("px.csv", "\n".join(lines) + "\n")
        u = self.write("u.csv", "date,symbol\n2025-01-01,X\n")
        m = self.write("m.csv", "symbol,start,end\nX,2025-01-01,\n")
        a = ["--prices", p, "--universe", u, "--membership", m]
        if splits:
            a += ["--splits", self.write("s.csv", "date,symbol,ratio\n" + splits)]
        if tol is not None:
            a += ["--tol", str(tol)]
        return run(*a)

    def test_reverse_split(self):
        code, out = self.gate([1.0, 1.01, 10.1])
        self.assertEqual(code, 1); self.assertEqual(out["findings"][0]["code"], "SPLIT_LIKE_JUMP")
        self.assertEqual(out["findings"][0]["date"], "2025-01-03")

    def test_listed_reverse_split(self):
        code, out = self.gate([1.0, 1.01, 10.1], splits="2025-01-03,X,0.1\n")
        self.assertEqual(code, 1); self.assertEqual(out["findings"][0]["code"], "UNADJUSTED_SPLIT")

    def test_three_for_two(self):
        code, out = self.gate([30.0, 20.0])
        self.assertEqual(code, 1); self.assertEqual(out["findings"][0]["code"], "SPLIT_LIKE_JUMP")

    def test_ordinary_crash_not_flagged(self):
        code, out = self.gate([100.0, 60.0, 61.0, 75.0])   # -40%, +1.7%, +23%
        self.assertEqual(code, 0, out)

    def test_tol_boundary(self):
        self.assertEqual(self.gate([100.0, 51.5])[0], 0)          # |0.515*2-1| = 0.03 > default 0.02
        self.assertEqual(self.gate([100.0, 51.5], tol=0.02)[0], 0)
        self.assertEqual(self.gate([100.0, 51.5], tol=0.031)[0], 1)
        self.assertEqual(self.gate([100.0, 50.9], tol=0.02)[0], 1)

    def test_membership_end_day_inclusive(self):
        p = self.write("px1.csv", "date,symbol,close\n2025-01-01,X,1\n")
        u = self.write("u1.csv", "date,symbol\n2025-01-01,X\n")
        m = self.write("m1.csv", "symbol,start,end\nX,2024-06-01,2025-01-01\n")
        self.assertEqual(run("--prices", p, "--universe", u, "--membership", m)[0], 0)

    def test_row_order_does_not_matter(self):
        rows = [f"2025-01-{i+1:02d},X,{c}" for i, c in enumerate([10.0, 10.1, 5.05, 5.1])]
        p = self.write("px2.csv", "date,symbol,close\n" + "\n".join(reversed(rows)) + "\n")
        u = self.write("u2.csv", "date,symbol\n2025-01-01,X\n")
        m = self.write("m2.csv", "symbol,start,end\nX,2025-01-01,\n")
        code, out = run("--prices", p, "--universe", u, "--membership", m)
        self.assertEqual(code, 1)
        self.assertEqual([(x["code"], x["date"]) for x in out["findings"]], [("SPLIT_LIKE_JUMP", "2025-01-03")])

    def test_known_limit_real_halving_is_flagged(self):
        # a genuine -50% day looks exactly like a 2-for-1 split; the gate flags it.
        code, out = self.gate([100.0, 50.0])
        self.assertEqual(code, 1); self.assertEqual(out["findings"][0]["code"], "SPLIT_LIKE_JUMP")


class BadInput(Base):
    def rej(self, *args):
        code, out = run(*args)
        self.assertEqual(code, 2, out)
        self.assertEqual(out["verdict"], "REJECTED")
        return out

    def base(self, prices=None, universe=None, membership=None, splits=None, extra=()):
        p = self.write("bp.csv", prices) if prices is not None else self.f("prices_adj.csv")
        u = self.write("bu.csv", universe) if universe is not None else self.f("universe_pit.csv")
        a = ["--prices", p, "--universe", u]
        a += ["--membership", self.write("bm.csv", membership) if membership is not None else self.f("membership.csv")]
        if splits is not None:
            a += ["--splits", self.write("bs.csv", splits)]
        return a + list(extra)

    def test_bad_inputs(self):
        cases = {
            "missing column": dict(prices="date,symbol\n2025-01-01,X\n"),
            "bad date": dict(prices="date,symbol,close\n2025/01/01,X,1\n"),
            "dup row": dict(prices="date,symbol,close\n2025-01-01,X,1\n2025-01-01,X,2\n"),
            "zero close": dict(prices="date,symbol,close\n2025-01-01,X,0\n"),
            "nan close": dict(prices="date,symbol,close\n2025-01-01,X,nan\n"),
            "text close": dict(prices="date,symbol,close\n2025-01-01,X,abc\n"),
            "empty symbol": dict(prices="date,symbol,close\n2025-01-01,,1\n"),
            "ragged row": dict(prices="date,symbol,close\n2025-01-01,X,1,9\n"),
            "short row": dict(prices="date,symbol,close\n2025-01-01,X\n"),
            "empty file": dict(prices=""),
            "header only": dict(prices="date,symbol,close\n"),
            "dup universe": dict(universe="date,symbol\n2025-01-01,X\n2025-01-01,X\n"),
            "end before start": dict(membership="symbol,start,end\nX,2025-02-01,2025-01-01\n"),
            "overlap spells": dict(membership="symbol,start,end\nX,2025-01-01,2025-06-01\nX,2025-05-01,\n"),
            "open spell overlap": dict(membership="symbol,start,end\nX,2025-01-01,\nX,2026-01-01,2026-02-01\n"),
            "split ratio 1": dict(splits="date,symbol,ratio\n2025-01-15,SPLT,1\n"),
            "split ratio neg": dict(splits="date,symbol,ratio\n2025-01-15,SPLT,-2\n"),
            "dup split": dict(splits="date,symbol,ratio\n2025-01-15,SPLT,2\n2025-01-15,SPLT,2\n"),
            "tol zero": dict(extra=("--tol", "0")),
            "tol big": dict(extra=("--tol", "0.5")),
        }
        for name, kw in cases.items():
            with self.subTest(name):
                self.rej(*self.base(**kw))

    def test_missing_file(self):
        self.rej("--prices", os.path.join(self.tmp.name, "nope.csv"), "--universe", self.f("universe_pit.csv"))

    def test_missing_arg(self):
        p = subprocess.run([sys.executable, "-B", GATE, "--prices", self.f("prices_adj.csv")], capture_output=True)
        self.assertEqual(p.returncode, 2)

    def test_non_overlapping_spells_ok(self):
        code, _ = run(*self.base(membership="symbol,start,end\nAAA,2024-01-01,\nBBB,2024-01-01,\nCCC,2024-01-01,\n"
                                 "SPLT,2024-01-01,\nDEAD,2024-01-01,2024-06-30\nDEAD,2024-07-01,2025-06-30\n"
                                 "NEW,2025-03-03,\n"))
        self.assertEqual(code, 0)


if __name__ == "__main__":
    unittest.main(verbosity=1)
