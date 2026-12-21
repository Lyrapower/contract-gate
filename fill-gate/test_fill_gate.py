#!/usr/bin/env python3
"""Tests for fill_gate.py. Only exit codes and --json fields count; printed text is ignored.
Expected values are written out by hand below, not computed by fill_gate."""
import json
import os
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
GATE = os.path.join(HERE, "fill_gate.py")

Q_HEAD = "ts,symbol,bid,ask,bid_size,ask_size\n"
# Option quotes. 10:30 bid 2.30 / ask 2.40; 11:10 bid 2.40 / ask 2.50.
Q_BASE = Q_HEAD + (
    "2026-12-01T10:30:00-05:00,OPT,2.30,2.40,10,10\n"
    "2026-12-01T11:10:00-05:00,OPT,2.40,2.50,10,10\n"
)


def fill(**kw):
    d = {"id": "f1", "ts": "2026-12-01T10:30:05-05:00", "symbol": "OPT", "side": "buy", "qty": 1,
         "price": 2.40, "fee": 0.04}
    d.update(kw)
    return d


def touch_pair():
    return [fill(), fill(id="f2", ts="2026-12-01T11:10:05-05:00", side="sell", price=2.40)]


class Gate(unittest.TestCase):
    def run_gate(self, quotes, fills, *args, raw_fills=None):
        with tempfile.TemporaryDirectory() as d:
            qp = os.path.join(d, "q.csv")
            fp = os.path.join(d, "f.jsonl")
            with open(qp, "w") as f:
                f.write(quotes)
            with open(fp, "w") as f:
                if raw_fills is not None:
                    f.write(raw_fills)
                else:
                    for x in fills:
                        f.write(json.dumps(x) + "\n")
            p = subprocess.run([sys.executable, "-B", GATE, "--quotes", qp, "--fills", fp, "--json", *args],
                               capture_output=True, text=True, timeout=60)
        out = json.loads(p.stdout) if p.stdout.strip() else None
        return p.returncode, out

    def codes(self, out):
        return sorted(v["code"] for v in out["violations"])

    # ---- passes ----
    def test_touch_fills_pass(self):
        rc, out = self.run_gate(Q_BASE, touch_pair(), "--multiplier", "100")
        self.assertEqual(rc, 0)
        self.assertTrue(out["ok"])
        self.assertEqual(out["violations"], [])
        # (2.40 - 2.40) * 100 - 0.04 - 0.04 = -0.08
        self.assertAlmostEqual(out["pnl"]["reported"], -0.08, places=9)
        self.assertAlmostEqual(out["pnl"]["at_touch"], -0.08, places=9)
        self.assertAlmostEqual(out["pnl"]["execution_share"], 0.0, places=9)

    def test_worse_than_touch_passes(self):
        fl = [fill(price=2.45), fill(id="f2", ts="2026-12-01T11:10:05-05:00", side="sell", price=2.35)]
        rc, out = self.run_gate(Q_BASE, fl)
        self.assertEqual(rc, 0)

    # ---- the main case: mid fills ----
    def test_mid_fills_flagged_and_edge_from_fills(self):
        fl = [fill(price=2.35), fill(id="f2", ts="2026-12-01T11:10:05-05:00", side="sell", price=2.45)]
        rc, out = self.run_gate(Q_BASE, fl, "--multiplier", "100")
        self.assertEqual(rc, 1)
        self.assertEqual(self.codes(out), ["BETTER_THAN_TOUCH", "BETTER_THAN_TOUCH", "EDGE_FROM_FILLS"])
        # reported: (2.45 - 2.35) * 100 - 0.08 = 9.92 ; touch: -0.08 ; difference 10.00
        self.assertAlmostEqual(out["pnl"]["reported"], 9.92, places=9)
        self.assertAlmostEqual(out["pnl"]["at_touch"], -0.08, places=9)
        self.assertAlmostEqual(out["pnl"]["execution_share"], 10.0, places=9)
        self.assertEqual(out["counts"], {"BETTER_THAN_TOUCH": 2, "EDGE_FROM_FILLS": 1})

    def test_mid_model_accepts_mid_but_not_better(self):
        fl = [fill(price=2.35), fill(id="f2", ts="2026-12-01T11:10:05-05:00", side="sell", price=2.45)]
        rc, out = self.run_gate(Q_BASE, fl, "--fill-model", "mid", "--multiplier", "100")
        # prices are allowed at mid, but repriced at touch the profit is gone
        self.assertEqual(rc, 1)
        self.assertEqual(self.codes(out), ["EDGE_FROM_FILLS"])
        fl[0]["price"] = 2.34
        rc, out = self.run_gate(Q_BASE, fl, "--fill-model", "mid")
        self.assertEqual(rc, 1)
        self.assertIn("BETTER_THAN_MID", self.codes(out))

    def test_tolerance_boundary(self):
        fl = [fill(price=2.39), fill(id="f2", ts="2026-12-01T11:10:05-05:00", side="sell", price=2.40)]
        rc, out = self.run_gate(Q_BASE, fl, "--tol", "0.0100001")
        self.assertEqual(rc, 0)
        rc, out = self.run_gate(Q_BASE, fl, "--tol", "0.0099")
        self.assertEqual(rc, 1)
        self.assertEqual(self.codes(out), ["BETTER_THAN_TOUCH"])

    def test_float_noise_is_not_a_violation(self):  # added in v1.1
        fl = [fill(price=2.3999999999999995), fill(id="f2", ts="2026-12-01T11:10:05-05:00", side="sell",
                                                 price=2.4000000000000004)]
        rc, out = self.run_gate(Q_BASE, fl)
        self.assertEqual((rc, out["violations"]), (0, []))
        fl[0]["price"] = 2.399999  # a real millionth below the ask is still reported
        rc, out = self.run_gate(Q_BASE, fl)
        self.assertEqual(self.codes(out), ["BETTER_THAN_TOUCH"])

    def test_bom_in_quotes_csv(self):  # added in v1.1
        rc, out = self.run_gate("\ufeff" + Q_BASE, [fill()])
        self.assertEqual(rc, 0)

    def test_sell_above_bid_flagged(self):
        fl = touch_pair()
        fl[1]["price"] = 2.41
        rc, out = self.run_gate(Q_BASE, fl)
        self.assertEqual(rc, 1)
        self.assertEqual([(v["fill"], v["code"]) for v in out["violations"]], [("f2", "BETTER_THAN_TOUCH")])

    def test_profit_survives_touch_not_edge(self):
        q = Q_HEAD + ("2026-12-01T10:30:00-05:00,OPT,2.30,2.40,10,10\n"
                      "2026-12-01T11:10:00-05:00,OPT,2.60,2.70,10,10\n")
        fl = [fill(price=2.35), fill(id="f2", ts="2026-12-01T11:10:05-05:00", side="sell", price=2.65)]
        rc, out = self.run_gate(q, fl, "--multiplier", "100")
        self.assertEqual(self.codes(out), ["BETTER_THAN_TOUCH", "BETTER_THAN_TOUCH"])
        # touch: (2.60 - 2.40) * 100 - 0.08 = 19.92 > 0, so no EDGE_FROM_FILLS
        self.assertAlmostEqual(out["pnl"]["at_touch"], 19.92, places=9)

    # ---- time ----
    def test_uses_last_quote_not_next(self):
        # fill at 11:09:59 must use the 10:30 quote (ask 2.40), not 11:10
        q = Q_BASE
        fl = [fill(ts="2026-12-01T11:09:59-05:00", price=2.40)]
        rc, out = self.run_gate(q, fl, "--max-quote-age", "100000")
        self.assertEqual(rc, 0)
        fl = [fill(ts="2026-12-01T11:10:00-05:00", price=2.40)]  # exactly at 11:10 -> ask 2.50
        rc, out = self.run_gate(q, fl)
        self.assertEqual(self.codes(out), ["BETTER_THAN_TOUCH"])

    def test_time_zones_compared_as_instants(self):
        fl = [fill(ts="2026-12-01T15:30:05Z")]  # = 10:30:05 -05:00
        rc, out = self.run_gate(Q_BASE, fl)
        self.assertEqual(rc, 0)

    def test_stale_quote(self):
        fl = [fill(ts="2026-12-01T10:31:01-05:00")]  # 61 s after 10:30
        rc, out = self.run_gate(Q_BASE, fl)
        self.assertEqual(self.codes(out), ["STALE_QUOTE"])
        rc, out = self.run_gate(Q_BASE, fl, "--max-quote-age", "61")
        self.assertEqual(rc, 0)

    def test_no_quote_before_fill(self):
        fl = [fill(ts="2026-12-01T10:29:59-05:00")]
        rc, out = self.run_gate(Q_BASE, fl)
        self.assertEqual(rc, 1)
        self.assertEqual(self.codes(out), ["NO_QUOTE"])
        self.assertIsNone(out["pnl"]["reported"])

    def test_unknown_symbol(self):
        rc, out = self.run_gate(Q_BASE, [fill(symbol="XYZ")])
        self.assertEqual(self.codes(out), ["NO_QUOTE"])

    def test_lookahead_quote(self):
        fl = [fill(quote_ts="2026-12-01T10:30:35-05:00")]
        rc, out = self.run_gate(Q_BASE, fl)
        self.assertEqual(self.codes(out), ["LOOKAHEAD_QUOTE"])
        fl = [fill(quote_ts="2026-12-01T10:30:05-05:00")]  # equal is fine
        rc, out = self.run_gate(Q_BASE, fl)
        self.assertEqual(rc, 0)

    def test_fill_before_decision_and_latency(self):
        rc, out = self.run_gate(Q_BASE, [fill(decision_ts="2026-12-01T10:30:06-05:00")])
        self.assertEqual(self.codes(out), ["FILL_BEFORE_DECISION"])
        rc, out = self.run_gate(Q_BASE, [fill(decision_ts="2026-12-01T10:30:04-05:00")], "--min-latency", "2")
        self.assertEqual(self.codes(out), ["TOO_FAST"])
        rc, out = self.run_gate(Q_BASE, [fill(decision_ts="2026-12-01T10:30:03-05:00")], "--min-latency", "2")
        self.assertEqual(rc, 0)

    # ---- quote shape, size, fees ----
    def test_crossed_quote(self):
        q = Q_HEAD + "2026-12-01T10:30:00-05:00,OPT,2.50,2.40,10,10\n"
        rc, out = self.run_gate(q, [fill()])
        self.assertEqual(self.codes(out), ["CROSSED_QUOTE"])

    def test_over_displayed_size(self):
        rc, out = self.run_gate(Q_BASE, [fill(qty=11)])
        self.assertEqual(self.codes(out), ["OVER_DISPLAYED_SIZE"])
        rc, out = self.run_gate(Q_BASE, [fill(qty=6)], "--max-participation", "0.5")
        self.assertEqual(self.codes(out), ["OVER_DISPLAYED_SIZE"])
        rc, out = self.run_gate(Q_BASE, [fill(qty=5)], "--max-participation", "0.5")
        self.assertEqual(rc, 0)
        # sell side uses bid size
        q = Q_HEAD + "2026-12-01T10:30:00-05:00,OPT,2.30,2.40,2,10\n"
        rc, out = self.run_gate(q, [fill(side="sell", price=2.30, qty=3)])
        self.assertEqual(self.codes(out), ["OVER_DISPLAYED_SIZE"])

    def test_buy_uses_ask_size_not_bid_size(self):
        q = Q_HEAD + "2026-12-01T10:30:00-05:00,OPT,2.30,2.40,10,2\n"
        rc, out = self.run_gate(q, [fill(qty=3)])
        self.assertEqual(self.codes(out), ["OVER_DISPLAYED_SIZE"])

    def test_flat_but_unquoted_fill_not_repriced(self):
        fl = [fill(ts="2026-12-01T10:29:00-05:00"), fill(id="f2", ts="2026-12-01T11:10:05-05:00", side="sell", price=2.40)]
        rc, out = self.run_gate(Q_BASE, fl)
        self.assertEqual(self.codes(out), ["NO_QUOTE"])
        self.assertTrue(out["pnl"]["flat"])
        self.assertIsNone(out["pnl"]["reported"])
        self.assertIsNone(out["pnl"]["at_touch"])

    def test_violations_listed_in_fill_time_order(self):
        fl = [fill(id="late", ts="2026-12-01T11:10:05-05:00", side="sell", price=2.45),
              fill(id="early", price=2.35)]
        rc, out = self.run_gate(Q_BASE, fl)
        self.assertEqual([v["fill"] for v in out["violations"]][:2], ["early", "late"])

    def test_size_columns_optional(self):
        q = "ts,symbol,bid,ask\n2026-12-01T10:30:00-05:00,OPT,2.30,2.40\n"
        rc, out = self.run_gate(q, [fill(qty=1000)])
        self.assertEqual(rc, 0)

    def test_fee_understated_and_repriced_with_required_fee(self):
        fl = touch_pair()
        fl[0]["fee"] = 0.0
        del fl[1]["fee"]
        rc, out = self.run_gate(Q_BASE, fl, "--fee-per-unit", "0.65", "--multiplier", "100")
        self.assertEqual(self.codes(out), ["FEE_UNDERSTATED", "FEE_UNDERSTATED"])
        self.assertAlmostEqual(out["pnl"]["reported"], 0.0, places=9)
        self.assertAlmostEqual(out["pnl"]["at_touch"], -1.30, places=9)

    def test_open_positions(self):
        rc, out = self.run_gate(Q_BASE, [fill(qty=2)])
        self.assertEqual(rc, 0)
        self.assertFalse(out["pnl"]["flat"])
        self.assertEqual(out["pnl"]["open"], {"OPT": 2.0})
        self.assertIsNone(out["pnl"]["at_touch"])
        rc, out = self.run_gate(Q_BASE, [fill(qty=2)], "--require-flat")
        self.assertEqual(rc, 1)
        self.assertEqual(self.codes(out), ["OPEN_AT_END"])

    def test_fill_order_by_time_not_file(self):
        fl = list(reversed(touch_pair()))
        rc, out = self.run_gate(Q_BASE, fl, "--require-flat")
        self.assertEqual(rc, 0)

    # ---- bad input: exit 2 ----
    def test_bad_inputs_exit_2(self):
        bad_fills = [
            "not json\n",
            "[1]\n",
            json.dumps(fill(id="")) + "\n",
            json.dumps(fill()) + "\n" + json.dumps(fill()) + "\n",
            json.dumps(fill(side="BUY")) + "\n",
            json.dumps(fill(qty=0)) + "\n",
            json.dumps(fill(qty=-1)) + "\n",
            json.dumps(fill(qty=True)) + "\n",
            json.dumps(fill(price=-0.01)) + "\n",
            json.dumps(fill(price="abc")) + "\n",
            json.dumps(fill(fee=-1)) + "\n",
            json.dumps(fill(ts="2026-12-01T10:30:05")) + "\n",
            json.dumps(fill(ts="yesterday")) + "\n",
            json.dumps(fill(ts=5)) + "\n",
            json.dumps(fill(decision_ts="2026-12-01T10:30:00")) + "\n",
            json.dumps(fill(quote_ts="x")) + "\n",
            json.dumps(fill(symbol="")) + "\n",
            json.dumps(fill(extra=1)) + "\n",
            '{"id":"f1","ts":"2026-12-01T10:30:05-05:00","symbol":"OPT","side":"buy","qty":1,"price":2.30,"price":2.40}\n',
            '{"id":"f1","ts":"2026-12-01T10:30:05-05:00","symbol":"OPT","side":"buy","qty":1,"price":NaN}\n',
            '{"id":"f1","ts":"2026-12-01T10:30:05-05:00","symbol":"OPT","side":"buy","qty":Infinity,"price":1}\n',
            "\n\n",
        ]
        for raw in bad_fills:
            with self.subTest(raw=raw[:60]):
                rc, out = self.run_gate(Q_BASE, None, raw_fills=raw)
                self.assertEqual(rc, 2)
                self.assertIn("error", out)
        bad_quotes = [
            "ts,symbol,bid\n2026-12-01T10:30:00-05:00,OPT,2.30\n",
            Q_HEAD,
            Q_HEAD + "2026-12-01T10:30:00,OPT,2.30,2.40,1,1\n",
            Q_HEAD + "2026-12-01T10:30:00-05:00,,2.30,2.40,1,1\n",
            Q_HEAD + "2026-12-01T10:30:00-05:00,OPT,-1,2.40,1,1\n",
            Q_HEAD + "2026-12-01T10:30:00-05:00,OPT,2.30,0,1,1\n",
            Q_HEAD + "2026-12-01T10:30:00-05:00,OPT,nan,2.40,1,1\n",
            Q_HEAD + "2026-12-01T10:30:00-05:00,OPT,2.30,2.40,-1,1\n",
            Q_HEAD + "2026-12-01T10:30:00-05:00,OPT,2.30,2.40,1,1\n2026-12-01T10:30:00-05:00,OPT,2.31,2.40,1,1\n",
        ]
        for q in bad_quotes:
            with self.subTest(q=q[-60:]):
                rc, out = self.run_gate(q, [fill()])
                self.assertEqual(rc, 2)
        # identical duplicate quote rows are allowed
        rc, out = self.run_gate(Q_BASE + "2026-12-01T10:30:00-05:00,OPT,2.30,2.40,10,10\n", [fill()])
        self.assertEqual(rc, 0)

    def test_bad_args_exit_2(self):
        for args in (["--max-quote-age", "-1"], ["--tol", "nan"], ["--multiplier", "0"],
                     ["--max-participation", "0"], ["--fee-per-unit", "-1"], ["--min-latency", "inf"],
                     ["--fill-model", "close"], ["--max-quote-age", "abc"]):
            with self.subTest(args=args):
                rc, out = self.run_gate(Q_BASE, [fill()], *args)
                self.assertEqual(rc, 2)

    def test_missing_files_exit_2(self):
        p = subprocess.run([sys.executable, "-B", GATE, "--quotes", "/nonexistent/q.csv", "--fills", "/nonexistent/f",
                            "--json"], capture_output=True, text=True)
        self.assertEqual(p.returncode, 2)


if __name__ == "__main__":
    unittest.main()
