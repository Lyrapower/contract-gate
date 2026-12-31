#!/usr/bin/env python3
"""Judges only exit codes and --json fields. GATE=/path tests another copy (used by mutate.py)."""
import contextlib
import importlib.util
import io
import json
import os
import random
import subprocess
import sys
import tempfile
import traceback
import unittest
from decimal import Decimal as D

HERE = os.path.dirname(os.path.abspath(__file__))
GATE = os.environ.get("GATE", os.path.join(HERE, "cost_gate.py"))


def load(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


ex = load(os.path.join(HERE, "make_examples.py"), "make_examples")
gate = load(GATE, "gate_under_test")
call, beside, chat = ex.call, ex.beside, ex.chat
RESULT = {0: "PASS", 1: "FAIL", 3: "INCOMPLETE"}


class Base(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.dir = t.name

    def path(self, name, data):
        p = os.path.join(self.dir, name)
        with open(p, "wb") as fh:
            fh.write(data if isinstance(data, bytes) else data.encode("utf-8", "surrogatepass"))
        return p

    def raw(self, log, prices, claims=None, *flags):
        argv = [self.path("log", log), "--prices", self.path("prices", prices), *flags]
        if claims is not None:
            argv += ["--claims", self.path("claims", claims)]
        # In-process for speed; an uncaught exception becomes exit 1 with a traceback, as in a shell.
        out, err = (io.TextIOWrapper(io.BytesIO(), encoding="utf-8") for _ in range(2))
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = gate.main(argv)
            except SystemExit as e:
                code = e.code
            except Exception:
                traceback.print_exc()
                code = 1
        out.flush(), err.flush()
        return code, out.buffer.getvalue().decode(), err.buffer.getvalue().decode()

    def go(self, calls, want, claims=None, prices=ex.PRICES, *flags):
        code, out, err = self.raw("\n".join(map(json.dumps, calls)), json.dumps(prices),
                                  None if claims is None else json.dumps(claims), "--json", *flags)
        self.assertEqual(code, want, out + err)
        rep = json.loads(out)
        self.assertEqual((rep["exit"], rep["result"]), (want, RESULT[want]))
        return rep

    def one(self, usage, want=0, model="m", api="openai-chat", **price):
        """Prices per single token, so the expected cost is easy to work out by hand."""
        table = {"per_tokens": 1, "models": {"m": {"input": "10", "output": "1000", **price}}}
        rep = self.go([call("c", usage, model, api)], want, None, table)
        t = rep["total"]
        return t["low"], t["high"], [g["code"] for g in rep["gaps"]]


class Examples(Base):
    """Costs worked out by hand; see the comments in make_examples.py."""

    def test_examples(self):
        rep = {}
        for name, want in (("good", 0), ("no_discount", 1), ("twice", 1), ("silent_gaps", 3)):
            rep[name] = self.go(ex.LOGS[name][0], want, ex.LOGS[name][1])
        g = rep["good"]
        self.assertEqual(g["runs"], {"a": {"calls": 3, "low": "0.456", "high": "0.456", "cold": "0.762"},
                                     "b": {"calls": 2, "low": "0.084", "high": "0.084", "cold": "0.165"}})
        self.assertEqual(g["total"], {"calls": 5, "low": "0.54", "high": "0.54", "cold": "0.927"})
        self.assertEqual((g["repeated_records"], g["findings"], g["gaps"]), (1, [], []))
        self.assertEqual([c["verdict"] for c in g["claims"]], ["AGREES", "AGREES"])
        full = "all input charged at the full price"
        self.assertEqual([(f["code"], f["claim"], f["looks_like"]) for f in rep["no_discount"]["findings"]],
                         [("CLAIM_TOO_HIGH", "dashboard a", [full]),
                          ("CLAIM_TOO_HIGH", "dashboard b", ["cached tokens charged at the full input price", full])])
        self.assertEqual(rep["twice"]["findings"], [{"code": "CLAIM_TOO_HIGH", "claim": "dashboard", "reported": "0.602",
                         "low": "0.456", "high": "0.456", "looks_like": ["repeated records added up"]}])
        s = rep["silent_gaps"]
        self.assertEqual(s["gaps"], [
            {"code": "NO_CACHE_SPLIT", "line": 1, "id": "g1", "run": "a", "tokens": 1000000},
            {"code": "UNKNOWN_MODEL", "line": 2, "id": "g2", "run": "a", "model": "luna.6", "did_you_mean": ["luna-6"]}])
        self.assertEqual((s["total"]["low"], s["total"]["high"], s["claims"][0]["verdict"]), ("0.3", None, "CANNOT_TELL"))

    def test_shipped_files_from_a_shell(self):
        out = os.path.join(self.dir, "ex")
        subprocess.run([sys.executable, "-B", os.path.join(HERE, "make_examples.py"), out], check=True)
        for name, want in (("good", 0), ("no_discount", 1), ("twice", 1), ("silent_gaps", 3)):
            p = subprocess.run([sys.executable, "-B", GATE, os.path.join(out, name + ".jsonl"), "--prices",
                                os.path.join(out, "prices.json"), "--claims", os.path.join(out, name + ".claims.json")],
                               capture_output=True)
            self.assertEqual((p.returncode, p.stderr), (want, b""), name)


class Blocks(Base):
    """input 10, output 1000, read 1, write 13, long write 20 per token."""
    P = {"cache_read": "1", "cache_write": "13", "cache_write_long": "20"}

    def test_anthropic(self):
        go = lambda u, want=0, **p: self.one(u, want, api="anthropic", **(p or self.P))
        self.assertEqual(go(beside(2, 3, 5, 7, 1)), ("1228",) * 2 + ([],))       # 20+3+65+140+1000
        flat = {"input_tokens": 2, "cache_read_input_tokens": 3, "cache_creation_input_tokens": 5, "output_tokens": 1}
        self.assertEqual(go(flat, 3), ("1088", "1123", ["NO_WRITE_LIFETIME"]))   # 5 writes at 13 or 20
        self.assertEqual(go(flat, 0, cache_read="1", cache_write="13"), ("1088", "1088", []))
        self.assertEqual(go(flat, 3, cache_read="1"), ("1023", None, ["NO_PRICE"]))
        bare = {"input_tokens": 2, "output_tokens": 1}
        self.assertEqual(go(bare, 3), ("1020", None, ["NO_CACHE_SPLIT"]))
        self.assertEqual(go(dict(bare, cache_read_input_tokens=None, cache_creation_input_tokens=0), 3)[2], ["NO_CACHE_SPLIT"])
        self.assertEqual(go(dict(bare, cache_read_input_tokens=0), 3)[2], ["NO_CACHE_SPLIT"])
        self.assertEqual(go(dict(bare, cache_read_input_tokens=0, cache_creation={"ephemeral_1h_input_tokens": 2})),
                         ("1060", "1060", []))
        self.assertEqual(go(bare, 0, no_cache=True), ("1020", "1020", []))
        self.assertEqual(go(dict(flat, cache_creation_input_tokens=0)), ("1023", "1023", []))

    def test_openai(self):
        for names, api in (("prompt_tokens completion_tokens prompt_tokens_details completion_tokens_details", "openai-chat"),
                           ("input_tokens output_tokens input_tokens_details output_tokens_details", "openai-responses")):
            i, o, di, do = names.split()
            go = lambda u, want=0, **p: self.one(u, want, api=api, **(p or self.P))
            split = {"ttl_30m_tokens": 5, "ttl_12h_tokens": 7}
            u = {i: 17, o: 2, "total_tokens": 19, do: {"reasoning_tokens": 2},
                 di: {"cached_tokens": 3, "cache_write_tokens": 12, "cache_write_tokens_details": split}}
            self.assertEqual(go(u), ("2228", "2228", []))                        # 20+3+65+140+2000
            u[di] = {"cached_tokens": 3, "cache_write_tokens": 12}
            self.assertEqual(go(u, 3), ("2179", "2263", ["NO_WRITE_LIFETIME"]))  # 20+3+156..240+2000
            u[di] = {"cached_tokens": 3, "cache_write_tokens_details": split}
            self.assertEqual(go(u), ("2228", "2228", []))
            u[di] = {"cached_tokens": 3, "cache_write_tokens": 0}
            self.assertEqual(go(u), ("2143", "2143", []))
            u[di] = {"cached_tokens": 3}
            self.assertEqual(go(u, 0, cache_read="1"), ("2143", "2143", []))     # 140+3+2000
            self.assertEqual(go(u, 3, cache_read="1", cache_write="13"), ("2143", "2185", ["NO_CACHE_SPLIT"]))
            self.assertEqual(go(u, 3, cache_read="1", cache_write_long="4"), ("2059", "2143", ["NO_CACHE_SPLIT"]))
            self.assertEqual(go(u, 3), ("2143", "2283", ["NO_CACHE_SPLIT"]))
            self.assertEqual(go(u, 3, no_cache=True), ("2140", None, ["NO_PRICE"]))
            for d in (None, {}, {"cached_tokens": None}):
                u[di] = d
                self.assertEqual(go(u, 3), ("2017", "2340", ["NO_CACHE_SPLIT"]), d)  # 17 at 1..20
                self.assertEqual(go(u, 3, cache_read="1"), ("2017", "2170", ["NO_CACHE_SPLIT"]))
                self.assertEqual(go(u, 3, cache_write="13"), ("2000", None, ["NO_CACHE_SPLIT"]))
                self.assertEqual(go(u, 0, no_cache=True), ("2170", "2170", []))

    def test_deepseek(self):
        go = lambda u, want=0, **p: self.one(dict(u, completion_tokens=1), want, api="deepseek", **(p or {"cache_read": "1"}))
        for more in ({"prompt_cache_hit_tokens": 4, "prompt_cache_miss_tokens": 6}, {"prompt_cache_hit_tokens": 4},
                     {"prompt_cache_miss_tokens": 6}, {"prompt_tokens_details": {"cached_tokens": 4}},
                     {"prompt_cache_hit_tokens": 4, "prompt_tokens_details": {"cached_tokens": 4}}):
            self.assertEqual(go(dict(more, prompt_tokens=10)), ("1064", "1064", []), more)
        self.assertEqual(go({"prompt_tokens": 10}, 3), ("1010", "1100", ["NO_CACHE_SPLIT"]))
        # a write price in the table changes nothing: this API has no write charge
        self.assertEqual(go({"prompt_tokens": 10, "prompt_cache_hit_tokens": 4}, 0, cache_read="1", cache_write="13")[0], "1064")
        for bad in ({"prompt_cache_hit_tokens": 4, "prompt_cache_miss_tokens": 5}, {"prompt_cache_hit_tokens": 11},
                    {"prompt_cache_miss_tokens": 11}, {"prompt_tokens_details": {"cached_tokens": 1, "cache_write_tokens": 1}},
                    {"prompt_cache_hit_tokens": 4, "prompt_tokens_details": {"cached_tokens": 5}}):
            self.broken(dict(bad, prompt_tokens=10, completion_tokens=1), "deepseek")

    def broken(self, usage, api):
        rep = self.go([call("c", usage, "sonata-5", api)], 1)
        self.assertEqual([f["code"] for f in rep["findings"]], ["BROKEN_USAGE"], usage)
        self.assertEqual((rep["total"]["low"], rep["total"]["high"]), ("0", None))

    def test_blocks_that_contradict_themselves(self):
        good = chat(10, 4, 5, 2)
        for ch in ({"total_tokens": 16}, {"prompt_tokens_details": {"cached_tokens": 11}},
                   {"prompt_tokens_details": {"cached_tokens": 4, "cache_write_tokens": 7}},
                   {"completion_tokens_details": {"reasoning_tokens": 6}}, {"prompt_tokens": None}, {"completion_tokens": -1},
                   {"prompt_tokens": 10.0}, {"prompt_tokens": "10"}, {"completion_tokens": True}, {"prompt_tokens": 10 ** 15 + 1},
                   {"prompt_tokens_details": 4}, {"prompt_tokens_details": [4]},
                   {"prompt_tokens_details": {"cached_tokens": 1, "cache_write_tokens": 3,
                                              "cache_write_tokens_details": {"ttl_30m_tokens": 1, "ttl_12h_tokens": 1}}}):
            self.broken(dict(good, **ch), "openai-chat")
        self.go([call("c", dict(good, prompt_tokens_details={"cached_tokens": 4, "cache_write_tokens": 6}), "sonata-5", "openai-chat")], 3)
        good = beside(1, 2, 3, 4, 5)
        for ch in ({"cache_creation_input_tokens": 8}, {"input_tokens": None}, {"output_tokens": None}):
            self.broken(dict(good, **ch), "anthropic")
        for v in (-1, 10 ** 15 + 1, True, 1.5):
            self.broken(dict(good, output_tokens=v), "anthropic")
        self.assertEqual(self.go([call("c", dict(good, output_tokens=10 ** 15))], 0)["findings"], [])
        self.broken({k: v for k, v in good.items() if k != "output_tokens"}, "anthropic")
        self.broken({}, "anthropic")
        self.broken(good, "openai-chat")            # the wrong api name does not pass quietly

    def test_nothing_unread_is_ignored(self):
        u = beside(1, 0, 0, 0, 1)
        for more, field in (({"server_tool_use": {"web_search_requests": 2}}, "server_tool_use.web_search_requests"),
                            ({"service_tier": "batch"}, "service_tier"), ({"new": [1]}, "new"), ({"new": 0.5}, "new"),
                            ({"cache_creation": {"ephemeral_9h_input_tokens": 3}}, "cache_creation.ephemeral_9h_input_tokens")):
            rep = self.go([call("c", {**u, **more})], 3)
            self.assertEqual([(g["code"], g["field"]) for g in rep["gaps"]], [("UNPRICED_FIELD", field)])
            # batch halves the price, so even the lower bound is gone
            self.assertEqual((rep["total"]["low"], rep["total"]["high"], rep["total"]["cold"]), ("0", None, None))
            self.go([call("c", {**u, **more})], 0, None, ex.PRICES, "--ignore-field", field)
        self.go([call("c", {**u, "server_tool_use": {"web_search_requests": 0}, "service_tier": "standard", "x": None, "y": ""})], 0)
        rep = self.go([call("c", {**u, "speed": "standard"})], 3)
        self.assertEqual(rep["gaps"][0]["field"], "speed")
        deep = 1
        for _ in range(300):
            deep = {"k": deep}
        self.go([call("c", {**u, "deep": deep})], 3)
        self.go([call("c", dict(chat(3, 0, 3), completion_tokens_details={"accepted_prediction_tokens": 1,
                 "rejected_prediction_tokens": 1}), "luna-6", "openai-chat")], 0)
        self.go([call("c", dict(chat(3, 0, 3), prompt_tokens_details={"cached_tokens": 0, "audio_tokens": 1}), "luna-6", "openai-chat")], 3)


class Log(Base):
    U = beside(1000, 0, 0, 0, 0)                    # 0.002

    def test_unpriced_calls_leave_no_upper_limit(self):
        rep = self.go([call("1", self.U), call("2", None)], 3)
        self.assertEqual(([g["code"] for g in rep["gaps"]], rep["total"]["low"], rep["total"]["high"]), (["NO_USAGE"], "0.002", None))
        rep = self.go([call("1", self.U), call("2", self.U, "gone")], 3)
        self.assertEqual((rep["gaps"][0]["code"], rep["gaps"][0]["did_you_mean"], rep["total"]["high"]), ("UNKNOWN_MODEL", [], None))
        for near in ("Sonata.5", "vendor/sonata-5", "SONATA_5"):
            self.assertEqual(self.go([call("1", self.U, near)], 3)["gaps"][0]["did_you_mean"], ["sonata-5"])
        self.assertEqual([g["code"] for g in self.go([call("1", chat(5, 2, 0), "sonata-5", "openai-chat")], 3,
                          None, {"per_tokens": 1, "models": {"sonata-5": {"input": "1", "output": "1"}}})["gaps"]], ["NO_PRICE"])

    def test_no_calls_is_not_a_pass(self):
        self.assertEqual(self.go([], 3)["total"], {"calls": 0, "low": "0", "high": "0", "cold": "0"})

    def test_repeats(self):
        rep = self.go([call("1", self.U)] * 3 + [call("2", self.U)], 0, [{"name": "x", "usd": "0.004", "calls": 2}])
        self.assertEqual(rep["repeated_records"], 2)
        big = beside(3000, 0, 0, 0, 0)
        rep = self.go([call("1", self.U), call("1", big), call("1", self.U)], 3)
        self.assertEqual((rep["gaps"], rep["total"]), (
            [{"code": "CONFLICTING_USAGE", "line": 1, "id": "1", "run": "a", "records": 2}],
            {"calls": 1, "low": "0.002", "high": "0.006", "cold": None}))
        self.go([call("1", big), call("1", self.U)], 3, [{"name": "x", "usd": "0.004"}])
        rep = self.go([call("1", big), call("1", self.U)], 1, [{"name": "x", "usd": "0.007"}])
        self.assertEqual(rep["findings"][0]["looks_like"], [])
        self.go([call("1", self.U), call("1", dict(self.U, input_tokens=True))], 1)      # 1 == True in Python
        self.assertEqual(self.go([call("1", self.U), call("1", dict(reversed(self.U.items())))], 0)["repeated_records"], 1)
        # two records that disagree but cost the same: no mistake is named, since nobody knows which one counts
        rep = self.go([call("1", self.U), call("1", beside(0, 10000, 0, 0, 0))], 1, [{"name": "x", "usd": "0.020"}])
        self.assertEqual((rep["total"]["high"], rep["findings"][0]["looks_like"]), ("0.002", []))
        rep = self.go([call("1", None), call("1", self.U)], 3)
        self.assertEqual((rep["total"]["low"], rep["total"]["high"]), ("0", None))
        # the same gap in both records is told once
        rep = self.go([call("1", big, "gone"), call("1", self.U, "gone")], 3)
        self.assertEqual([g["code"] for g in rep["gaps"]], ["UNKNOWN_MODEL", "CONFLICTING_USAGE"])
        two = [dict(self.U, service_tier="batch", output_tokens=n) for n in (1, 2)]
        self.assertEqual([g["code"] for g in self.go([call("1", u) for u in two], 3)["gaps"]], ["CONFLICTING_USAGE", "UNPRICED_FIELD"])

    def test_cold(self):
        self.assertEqual(self.go([call("1", chat(1000000, None, 0), "luna-6", "openai-chat")], 3)["total"],
                         {"calls": 1, "low": "0.01", "high": "0.1", "cold": "0.1"})
        self.assertIsNone(self.go([call("1", {"input_tokens": 1, "output_tokens": 1})], 3)["total"]["cold"])

    def test_free_model(self):
        self.assertEqual(self.go([call("1", {"prompt_tokens": 9, "completion_tokens": 9}, "home-model", "openai-chat")], 0,
                                 [{"name": "x", "usd": "0"}])["total"]["high"], "0")


class Claims(Base):
    U = beside(1235, 0, 0, 0, 0)                    # 0.00247

    def verdict(self, usd, want, calls=None, **more):
        rep = self.go(calls or [call("1", self.U)], want, [{"name": "x", "usd": usd, **more}])
        return rep["claims"][0]["verdict"]

    def test_rounding_is_half_of_the_last_digit(self):
        for usd, want in (("0.00247", 0), ("0.002470", 0), ("0.0025", 0), ("0.002", 0), ("0.00", 0), ("0", 0),
                          ("0.0024", 1), ("0.00246", 1), ("0.00248", 1), ("0.003", 1), ("0.01", 1), ("1", 1)):
            self.assertEqual(self.verdict(usd, want), "AGREES" if want == 0 else
                             "TOO_LOW" if float(usd) < .00247 else "TOO_HIGH", usd)
        half = [call("1", beside(2500, 0, 0, 0, 0))]        # 0.005 exactly: both roundings are fair
        self.assertEqual(self.verdict("0.00", 0, half) + self.verdict("0.01", 0, half), "AGREESAGREES")

    def test_ranges(self):
        c = [call("1", chat(1000000, None, 0), "luna-6", "openai-chat")]     # 0.01 to 0.1
        for usd, want, v in (("0.05", 3, "CANNOT_TELL"), ("0.01", 3, "CANNOT_TELL"), ("0.004", 1, "TOO_LOW"),
                             ("0.106", 1, "TOO_HIGH"), ("0", 3, "AGREES"), ("0.0", 3, "CANNOT_TELL"), ("0.1", 3, "CANNOT_TELL")):
            self.assertEqual(self.verdict(usd, want, c), v, usd)
        self.assertEqual(self.verdict("9", 3, [call("1", None)]), "CANNOT_TELL")

    def test_scope_and_call_count(self):
        c = [call("1", self.U), call("2", self.U, run="b"), call("3", self.U, run="b")]
        for runs, n, usd in ((["a"], 1, "0.00247"), (["b"], 2, "0.00494"), (["b", "a"], 3, "0.00741")):
            self.go(c, 0, [{"name": "x", "usd": usd, "runs": runs, "calls": n}])
            rep = self.go(c, 1, [{"name": "x", "usd": usd, "runs": runs, "calls": n + 1}])
            self.assertEqual(rep["findings"], [{"code": "CALLS_DIFFER", "claim": "x", "reported": n + 1, "logged": n}])
        self.go(c, 1, [{"name": "x", "usd": "0.00741", "calls": 0}])

    def test_a_finding_outranks_a_gap(self):
        self.go([call("1", self.U), call("2", None)], 1, [{"name": "x", "usd": "0.001"}])

    def test_mistakes_are_named(self):
        """Each amount is worked out by hand with the prices 10/1000/1/13/20."""
        table = {"per_tokens": 1, "models": {"m": {"input": "10", "output": "1000", "cache_read": "1",
                                                   "cache_write": "13", "cache_write_long": "20"}}}
        a = [call("1", beside(2, 3, 5, 7, 1), "m")]                                    # 20+3+65+140+1000 = 1228
        o = [call("1", {"prompt_tokens": 17, "completion_tokens": 2, "completion_tokens_details": {"reasoning_tokens": 1},
                        "prompt_tokens_details": {"cached_tokens": 3, "cache_write_tokens": 12, "cache_write_tokens_details":
                                                  {"ttl_30m_tokens": 5, "ttl_12h_tokens": 7}}}, "m", "openai-chat")]   # 2228
        for calls, usd, why in (
                (a, "1255", "cached tokens charged at the full input price"),              # +27
                (a, "1225", "cached tokens not charged"),
                (a, "1143", "cache writes charged at the plain input price"),              # 20+3+120+1000
                (a, "1179", "long-lived cache writes charged at the short-lived price"),   # -49
                (a, "1170", "all input charged at the full price"),                        # 170+1000
                (a, "228", "output not charged"),
                (a, "1020", "only input_tokens and output_tokens charged"),
                (a, "1078", "cached tokens subtracted from input that never had them"),    # -150
                (o, "2378", "cached tokens charged twice (full price and cached price)"),  # +150
                (o, "3228", "reasoning tokens added to output that already has them"),
                (a + a, "2456", "repeated records added up"),
                (a + a, "2510", "cached tokens charged at the full input price; repeated records added up"),
                (a, "1500", None)):
            rep = self.go(calls, 1, [{"name": "x", "usd": usd}], table)
            self.assertEqual(rep["findings"][0]["looks_like"], [why] if why else [], usd)
        # writes whose lifetime is not said, one write price: 20+3+60+1000 charged as 20+3+120... at 10 each
        flat = [call("1", {"input_tokens": 2, "cache_read_input_tokens": 3, "cache_creation_input_tokens": 12, "output_tokens": 1}, "m")]
        one = {"per_tokens": 1, "models": {"m": {"input": "10", "output": "1000", "cache_read": "1", "cache_write": "13"}}}
        rep = self.go(flat, 1, [{"name": "x", "usd": "1143"}], one)                    # right: 20+3+156+1000 = 1179
        self.assertEqual(rep["findings"][0]["looks_like"], ["cache writes charged at the plain input price"])
        # nothing is named when part of the log could not be priced
        rep = self.go(a + [call("2", None, "m")], 1, [{"name": "x", "usd": "1225"}], table)
        self.assertEqual(rep["findings"][0]["looks_like"], [])
        # two apis in one claim
        mixed = a + [dict(o[0], id="2")]                                               # 1228 + 2228
        rep = self.go(mixed, 1, [{"name": "x", "usd": "3606"}], table)
        self.assertEqual(rep["findings"][0]["looks_like"], ["cached tokens charged twice (full price and cached price)"])


class World(Base):
    def test_against_a_simulated_provider(self):
        """A fake provider bills in whole nano-dollars from the true token split, then writes the usage block in
        its own style. The expected answers come from its bill; the wrong ones from meters written out here."""
        seen = set()
        for seed in range(400):
            rnd = random.Random(seed)
            nano = {k: rnd.randint(1, 20000) for k in ("i", "o", "r", "s", "l")}       # nano-dollars per token
            nano["r"], nano["s"], nano["l"] = nano["i"] // 10 + 1, nano["i"] * 5 // 4 + 1, nano["i"] * 2 + 3
            usd = lambda n: format(D(n) * 1000 / 10 ** 9, "f")                          # per 1000 tokens
            full = {"input": usd(nano["i"]), "output": usd(nano["o"]), "cache_read": usd(nano["r"])}
            table = {"per_tokens": 1000, "models": {"w": dict(full, cache_write=usd(nano["s"]), cache_write_long=usd(nano["l"])),
                                                    "p": full}}
            log, bill, no_cache_bill, naive, twice, n = [], {"a": 0, "b": 0}, 0, 0, 0, rnd.randint(1, 8)
            for k in range(n):
                api = rnd.choice(["anthropic", "openai-chat", "openai-responses", "deepseek"])
                i, o, r = (rnd.randint(0, 10 ** rnd.randint(1, 6)) for _ in range(3))
                s, l = (0, 0) if api == "deepseek" else (rnd.randint(0, 5000), rnd.randint(0, 5000))
                think, run = rnd.randint(0, o), rnd.choice("ab")
                cost = i * nano["i"] + o * nano["o"] + r * nano["r"] + s * nano["s"] + l * nano["l"]
                bill[run] += cost
                no_cache_bill += (i + r + s + l) * nano["i"] + o * nano["o"]
                naive += cost + r * (nano["i"] - nano["r"])                             # no discount for cached tokens
                if api == "anthropic":
                    u = beside(i, r, s, l, o)
                elif api == "deepseek":
                    u = {"prompt_tokens": i + r, "completion_tokens": o, "prompt_cache_hit_tokens": r, "prompt_cache_miss_tokens": i}
                else:
                    x, y = ("prompt", "completion") if api == "openai-chat" else ("input", "output")
                    u = {f"{x}_tokens": i + r + s + l, f"{y}_tokens": o, "total_tokens": i + r + s + l + o,
                         f"{x}_tokens_details": {"cached_tokens": r, "cache_write_tokens": s + l, "cache_write_tokens_details":
                                                 {"ttl_30m_tokens": s, "ttl_12h_tokens": l}},
                         f"{y}_tokens_details": {"reasoning_tokens": think}}
                times = rnd.choice([1, 1, 1, 2, 3])
                twice += cost * times
                log += [call(f"c{k}", u, "p" if api == "deepseek" else "w", api, run)] * times
            rnd.shuffle(log)
            exact = lambda v: format(D(v) / 10 ** 9, ".9f")
            right = sum(bill.values())
            claims = [{"name": "ledger", "usd": exact(right), "calls": n}] + [
                {"name": r, "usd": format(D(b) / 10 ** 9, ".2f"), "runs": [r]} for r, b in bill.items() if any(c["run"] == r for c in log)]
            rep = self.go(log, 0, claims, table)
            self.assertEqual((D(rep["total"]["low"]), D(rep["total"]["cold"])), (D(right) / 10 ** 9, D(no_cache_bill) / 10 ** 9))
            for wrong, why in ((naive, "cached tokens charged at the full input price"), (twice, "repeated records added up")):
                if wrong != right:
                    f = self.go(log, 1, [{"name": "meter", "usd": exact(wrong)}], table)["findings"][0]
                    self.assertEqual(f["code"], "CLAIM_TOO_HIGH")
                    self.assertIn(why, f["looks_like"], seed)
                    seen.add(why)
            # Take the split away: the true bill must still lie inside the range.
            for c in log:
                for k in ("prompt_tokens_details", "input_tokens_details", "prompt_cache_hit_tokens", "prompt_cache_miss_tokens",
                          "cache_creation", "cache_read_input_tokens"):
                    c["usage"].pop(k, None)
            t = self.go(log, 3, None, table)["total"]
            self.assertLessEqual(D(t["low"]), D(right) / 10 ** 9)
            if t["high"] is None:
                self.assertIn("anthropic", {c["api"] for c in log})
            else:
                self.assertGreaterEqual(D(t["high"]), D(right) / 10 ** 9)
                seen.add("range")
        self.assertEqual(len(seen), 3)


class BadInput(Base):
    LOG = json.dumps(call("1", beside(1, 0, 0, 0, 1)))
    PRICES = json.dumps(ex.PRICES)
    CLAIMS = json.dumps([{"name": "x", "usd": "1"}])

    def bad(self, log=None, prices=None, claims=None):
        code, out, err = self.raw(log or self.LOG, prices or self.PRICES, claims or self.CLAIMS, "--json")
        self.assertEqual((code, out), (2, ""), err[-300:])
        self.assertNotIn("Traceback", err)

    def test_calls(self):
        c = call("1", beside(1, 0, 0, 0, 1))
        no = lambda k: {x: v for x, v in c.items() if x != k}
        for o in ([no(k) for k in c] + [dict(c, x=1), dict(c, id=""), dict(c, id=1), dict(c, run=" "), dict(c, run=None),
                  dict(c, model=["m"]), dict(c, api="x"), dict(c, api=["anthropic"]), dict(c, usage=[]), dict(c, usage="1"),
                  dict(c, usage=0), 1, None, [], "x"]):
            with self.subTest(o):
                self.bad(json.dumps(o))
        for other in (dict(c, run="z"), dict(c, model="luna-6"), dict(c, api="deepseek")):
            self.bad(self.LOG + "\n" + json.dumps(other))
        for data in (self.LOG + "\nx", "{", "[" * 200000, '{"id": "1", "id": "1"}', self.LOG.encode("utf-16"),
                     self.LOG.encode() + b"\xff", self.LOG.replace('"input_tokens": 1', '"input_tokens": NaN'),
                     self.LOG.replace('"input_tokens": 1', '"input_tokens": 1, "input_tokens": 2'),
                     self.LOG.replace('"input_tokens": 1', '"input_tokens": ' + "9" * 5000),
                     self.LOG.replace('"1"', '"\xff"').encode("latin-1")):
            with self.subTest(data[:40]):
                self.bad(data)
        code, _, _ = self.raw("\ufeff" + self.LOG + "\r\n\r\n", self.PRICES)
        self.assertEqual(code, 0)

    def test_prices(self):
        def table(**m):
            return json.dumps({"per_tokens": 1, "models": {"sonata-5": {"input": "1", "output": "1", "cache_read": "1", **m}}})
        for v in (1, 0.1, None, "", "1.", ".1", "-1", "+1", "1e3", "01", " 1", "1 ", "1_0", "\uff11", "NaN", "0.0000000000001",
                  "1234567890123", ["1"], "1\n"):
            with self.subTest(v):
                self.bad(prices=table(input=v))
                self.bad(prices=table(cache_write=v))
        ok = {"input": "1", "output": "1"}
        for o in ([], 1, {}, {"models": {"m": ok}}, {"per_tokens": 1}, {"per_tokens": 2, "models": {"m": ok}},
                  {"per_tokens": True, "models": {"m": ok}}, {"per_tokens": "1", "models": {"m": ok}},
                  {"per_tokens": 1, "models": {}}, {"per_tokens": 1, "models": [ok]}, {"per_tokens": 1, "models": {"m": 1}},
                  {"per_tokens": 1, "models": {"m": {"input": "1"}}}, {"per_tokens": 1, "models": {"m": {"output": "1"}}},
                  {"per_tokens": 1, "models": {"m": dict(ok, cached="1")}}, {"per_tokens": 1, "models": {"m": dict(ok, no_cache=False)}},
                  {"per_tokens": 1, "models": {"m": dict(ok, no_cache=1)}}, {"per_tokens": 1, "x": 1, "models": {"m": ok}},
                  {"per_tokens": 1, "models": {"m": dict(ok, no_cache=True, cache_read="1")}}):
            with self.subTest(o):
                self.bad(prices=json.dumps(o))
        self.bad(prices='{"per_tokens": 1, "models": {"m": {"input": "1", "output": "1"}, "m": {"input": "2", "output": "1"}}}')

    def test_claims(self):
        c = {"name": "x", "usd": "1"}
        for o in ([], {}, 1, [1], [{"name": "x"}], [{"usd": "1"}], [dict(c, usd=1)], [dict(c, usd="1e2")], [dict(c, usd="$1")],
                  [dict(c, name="")], [dict(c, name=1)], [c, c], [dict(c, x=1)], [dict(c, runs=[])], [dict(c, runs="a")],
                  [dict(c, runs=None)], [dict(c, runs=["a", "a"])], [dict(c, runs=["zz"])], [dict(c, runs=[1])],
                  [dict(c, runs=[["a"]])], [dict(c, calls=-1)], [dict(c, calls=1.0)], [dict(c, calls=True)], [dict(c, calls=None)]):
            with self.subTest(o):
                self.bad(claims=json.dumps(o))

    def test_arguments_and_paths(self):
        p = self.path("p", self.PRICES)
        log = self.path("l", self.LOG)
        gone = os.path.join(self.dir, "gone")
        for argv in ([], [log], [log, "--prices", gone], [gone, "--prices", p], [self.dir, "--prices", p],
                     [log, "--prices", p, "--claims", gone], [log, "--prices", p, "--wat"]):
            r = subprocess.run([sys.executable, "-B", GATE, *argv], capture_output=True)
            self.assertEqual(r.returncode, 2, argv)
            self.assertNotIn(b"Traceback", r.stderr)

    def test_odd_names_on_an_ascii_terminal(self):
        log = self.path("l", json.dumps(call("\u8c03\u7528\ud800", None, "\u6a21\u578b", run="\u4e00")))
        env = dict(os.environ, PYTHONIOENCODING="ascii", PYTHONUTF8="0", LC_ALL="C")
        r = subprocess.run([sys.executable, "-B", GATE, log, "--prices", self.path("p", self.PRICES)], capture_output=True, env=env)
        self.assertEqual((r.returncode, r.stderr), (3, b""))


class KnownLimits(Base):
    """Pinned so a change is noticed."""
    def test_a_wrong_price_table_is_believed(self):
        cheap = json.loads(json.dumps(ex.PRICES).replace('"2.00"', '"0.20"'))
        self.go([call("1", beside(1000000, 0, 0, 0, 0))], 0, [{"name": "x", "usd": "0.20"}], cheap)

    def test_a_call_nobody_logged_is_not_seen_without_a_count(self):
        calls, claims = ex.LOGS["good"]
        self.go(calls[1:2], 0, [{"name": "x", "usd": "0.146"}])


if __name__ == "__main__":
    unittest.main()
