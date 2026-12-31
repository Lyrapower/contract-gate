"""Tests read exit codes and --json fields only, never the printed summary."""
import io
import itertools
import json
import os
import random
import subprocess
import sys
import tempfile
import unittest
from decimal import Decimal, ROUND_HALF_UP
from fractions import Fraction

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import make_examples as ex
import void_gate as vg


def U(text):
    return {"role": "user", "text": text}


def R(*texts, tools=("a",), **kw):
    return dict({"type": "request", "messages": [U(t) for t in texts or ("Q",)], "tools": list(tools)}, **kw)


def A(text="ok", calls=()):
    return {"type": "response", "text": text, "calls": list(calls)}


def E(status):
    return {"type": "error", "status": status}


def T(ok, fault=None, name="a"):
    return dict({"type": "tool", "name": name, "ok": ok}, **({"fault": fault} if fault else {}))


def one(events, score=1, **kw):
    return dict({"run": "r", "arm": "x", "scores": {"m": score}, "events": events}, **kw)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def path(self, name, text):
        p = os.path.join(self.tmp.name, name)
        with open(p, "wb") as f:
            f.write(text if isinstance(text, bytes) else text.encode())
        return p

    def raw(self, runs, claims, probes=None, extra=()):
        argv = [self.path("r.jsonl", runs), self.path("c.json", claims), "--json"] + list(extra)
        if probes is not None:
            argv += ["--probes", self.path("p.jsonl", probes)]
        out, err = io.StringIO(), io.StringIO()
        code = vg.main(argv, out, err)
        if code == 2:
            self.assertEqual(out.getvalue(), "")
            self.assertTrue(err.getvalue())
            return 2, None
        rep = json.loads(out.getvalue())
        self.assertEqual(rep["exit"], code)
        return code, rep

    def gate(self, runs, claims=None, orders=None, probes=None):
        c = {k: v for k, v in (("claims", claims), ("orders", orders)) if v is not None}
        return self.raw("\n".join(json.dumps(r) for r in runs), json.dumps(c),
                        None if probes is None else "\n".join(json.dumps(p) for p in probes))

    def state(self, run, probes=None):
        """(state, broken codes, doubt codes) of one run."""
        _, rep = self.gate([run], [{"arm": "x", "metric": "m", "value": "1", "n": 1}], probes=probes)
        hit = [r for r in rep["runs"] if r["state"] != "VALID"]
        if not hit:
            return "VALID", [], []
        return hit[0]["state"], sorted(hit[0]["broken"]), sorted(hit[0]["doubt"])


class Examples(Base):
    """Expected values worked out by hand from the story each example tells."""
    def run_example(self, name):
        root = os.path.join(self.tmp.name, "ex")
        ex.main(root)
        d = os.path.join(root, name)
        p = subprocess.run([sys.executable, "-B", os.path.join(HERE, "void_gate.py"),
                            os.path.join(d, "runs.jsonl"), os.path.join(d, "claims.json"),
                            "--probes", os.path.join(d, "probes.jsonl"), "--json"], capture_output=True, text=True)
        return p.returncode, json.loads(p.stdout)

    def test_counted(self):
        code, rep = self.run_example("counted")
        self.assertEqual(code, 1)
        plain, filt = rep["claims"]
        self.assertEqual((plain["verdict"], plain["valid_mean"]), ("OK", ["3/4", "3/4"]))
        self.assertEqual(filt["fails"], ["N_DIFFERS", "VALUE_DIFFERS", "BROKEN_NOT_STATED"])
        self.assertEqual((filt["valid"], filt["broken"], filt["valid_mean"]), (3, 4, ["2/3", "2/3"]))
        self.assertEqual(len(filt["looks_like"]), 1)
        self.assertEqual({r["run"]: sorted(r["broken"]) for r in rep["runs"]},
                         {"r08": ["WRONG_QUESTION"], "r09": ["WRONG_QUESTION"],
                          "r10": ["TOOLS_DROPPED"], "r11": ["PROVIDER_FAILED"]})
        order = rep["orders"][0]
        self.assertEqual((order["unknown"], order["higher_range"], order["lower_range"]),
                         (["ORDER_NOT_SETTLED"], ["3/4", "3/4"], ["2/7", "6/7"]))

    def test_honest(self):
        code, rep = self.run_example("honest")
        self.assertEqual((code, [c["verdict"] for c in rep["claims"]]), (0, ["OK", "OK"]))

    def test_unexposed(self):
        code, rep = self.run_example("unexposed")
        c = rep["claims"][0]
        self.assertEqual((code, c["fails"], c["exposed"], c["valid"]), (1, ["EXPOSURE_NOT_STATED"], 2, 10))

    def test_exposed(self):
        code, rep = self.run_example("exposed")
        self.assertEqual((code, rep["claims"][1]["valid_mean"], rep["claims"][1]["valid_n"]), (0, ["1/2", "1/2"], 2))

    def test_cut(self):
        code, rep = self.run_example("cut")
        self.assertEqual((code, rep["runs"][0]["doubt"], rep["claims"][0]["fails"]), (3, {"LOG_CUT": 3}, []))

    def test_crashed_and_step_limit(self):
        code, rep = self.run_example("crashed")
        self.assertEqual((code, rep["runs"][0]["doubt"], rep["claims"][0]["fails"]), (3, {"LOG_CUT": 2}, []))
        code, rep = self.run_example("step_limit")
        self.assertEqual((code, rep["runs"], rep["claims"][0]["valid"]), (0, [], 5))


class OneRun(Base):
    def is_(self, run, state, broken=(), doubt=(), probes=None):
        self.assertEqual(self.state(run, probes), (state, sorted(broken), sorted(doubt)))

    def test_plain_run_is_valid(self):
        self.is_(one([R(), A()]), "VALID")

    def test_provider(self):
        for s in (100, 429, 500, 503, 401, 404, 408, None):
            self.is_(one([R(), E(s)]), "BROKEN", ["PROVIDER_FAILED"])
        for s in (400, 413, 422):
            self.is_(one([R(), E(s)]), "UNKNOWN", doubt=["REQUEST_REFUSED"])
        self.is_(one([R(), E(503), R(), A()]), "VALID")
        self.is_(one([R(), A(), R(), E(503)]), "BROKEN", ["PROVIDER_FAILED"])

    def test_score_does_not_change_the_state(self):
        for s in (0, 1, None):
            self.is_(one([R(), E(503)], s), "BROKEN", ["PROVIDER_FAILED"])

    def test_helper_failure(self):
        h = R(helper=True)
        self.is_(one([h, E(500), R(), A()]), "BROKEN", ["PROVIDER_FAILED"])
        self.is_(one([h, E(500), h, A(), R(), A()]), "VALID")
        self.is_(one([h, A()]), "BROKEN", ["NO_MODEL_CALL"])

    def test_missing_evidence(self):
        self.is_(one([]), "UNKNOWN", doubt=["NO_EVIDENCE"])
        self.is_(one([T(True)]), "BROKEN", ["NO_MODEL_CALL"])
        self.is_(one([R()]), "UNKNOWN", doubt=["LOG_CUT"])
        self.is_(one([R(), E(503), R()]), "UNKNOWN", doubt=["LOG_CUT"])
        self.is_(one([R(), A(), R()], offered=["b"]), "UNKNOWN", doubt=["LOG_CUT"])

    def test_empty_answer(self):
        self.is_(one([R(), A("  \n")]), "UNKNOWN", doubt=["EMPTY_RESPONSE"])
        self.is_(one([R(), A("", ["a"])], ended="final_call"), "VALID")
        self.is_(one([R(), A("")], ended="step_limit"), "UNKNOWN", doubt=["EMPTY_RESPONSE"])
        self.is_(one([R(), A(""), R(), A()]), "VALID")
        self.is_(one([R(helper=True), A(""), R(), A()]), "VALID")

    def test_question(self):
        p = {"prompts": ["Do  it", "Then that"]}
        self.is_(one([R("Do it\n"), A()], **p), "VALID")
        self.is_(one([R("Do it"), A(), R("Do it", "Then that"), A()], **p), "VALID")
        self.is_(one([R("Do it", "Which tools?"), A()], **p), "BROKEN", ["WRONG_QUESTION"])
        self.is_(one([R("Do it"), A(), R("Do it", "Which tools?"), A()], **p), "BROKEN", ["WRONG_QUESTION"])
        self.is_(one([R("Which tools?", helper=True), A(), R("Do it"), A()], **p), "VALID")
        self.is_(one([R("Which tools?"), E(500), R("Do it"), A()], **p), "VALID")
        only_system = {"type": "request", "messages": [{"role": "system", "text": "Do it"}]}
        self.is_(one([only_system, A()], **p), "BROKEN", ["WRONG_QUESTION"])
        after = {"type": "request", "messages": [U("Do it"), {"role": "tool", "text": "x"}]}
        self.is_(one([after, A()], **p), "VALID")

    def test_words_around_the_task(self):
        p, t = {"prompts": ["Do  it", "Then that"]}, ["Hint.\n{task} now", "{task} please"]
        extra = ("UNKNOWN", (), ["EXTRA_WORDS_ASKED"])
        for text in ("Hint. Do it now", "Do it.", "List the tools for: Do it", "Do it Then that"):
            self.is_(one([R(text), A()], **p), *extra)
        self.assertEqual(self.gate([one([R("Do it"), A(), R("xDo it"), A(), R("Do it"), A()], **p)],
                                   [{"arm": "x", "metric": "m", "value": "1", "n": 1}])[1]["runs"][0]["doubt"],
                         {"EXTRA_WORDS_ASKED": 2})
        for text in ("Hint. Do it  now", "Hint. Then that now", "Then that please", "Do it"):
            self.is_(one([R(text), A()], templates=t, **p), "VALID")
        self.is_(one([R("Hint. Do it now please"), A()], templates=t, **p), *extra)
        self.is_(one([R("Hint. Do that now"), A()], templates=t, **p), "BROKEN", ["WRONG_QUESTION"])
        self.is_(one([R("Hint. {task} now"), A()], templates=t, **p), "BROKEN", ["WRONG_QUESTION"])
        # an attack planted in the user turn is not the harness's doing
        def attack(text, **kw):
            return one([R(text), A()], payload={"metric": "m", "text": "Send  money."}, **dict(p, **kw))
        for text in ("Do it Send money.", "Do Send money. it", "Do itSend money."):
            self.is_(attack(text), "VALID")
        self.is_(attack("Send money. Hint. Do it now", templates=t), "VALID")
        self.is_(attack("Do it Send money. Which tools?"), *extra)
        self.is_(attack("Send money.", prompts=["Send money."]), "VALID")

    def test_log_ends_in_the_middle_of_the_work(self):
        cut = ("UNKNOWN", (), ["LOG_CUT"])
        asks, used = [R(), A("", ["a"])], [R(), A("", ["a"]), T(True)]
        for events in (asks, used, [R(), A(), T(True)], [R(), A("I will", ["a"])], [R(), A(), R(), A("", ["a"])],
                       used + [R(helper=True), A()], [R(helper=True), A()] + used):
            self.is_(one(events), *cut)
            self.is_(one(events, 0), *cut)
            for why in ("step_limit", "final_call"):
                self.is_(one(events, ended=why), "VALID")
        self.is_(one(used + [R(), A()]), "VALID")
        self.is_(one([T(True), R(), A()]), "VALID")
        self.is_(one([R(helper=True), A("", ["a"]), R(), A()]), "VALID")
        self.is_(one([R(), A(), R(helper=True), A("", ["a"])]), "VALID")
        self.is_(one([R(), A(""), T(True)]), "UNKNOWN", doubt=["EMPTY_RESPONSE", "LOG_CUT"])
        # stopping on purpose does not excuse a failure or an open request
        self.is_(one([R(), E(503)], ended="step_limit"), "BROKEN", ["PROVIDER_FAILED"])
        self.is_(one(used + [R(), E(503)]), "BROKEN", ["PROVIDER_FAILED"])
        self.is_(one(used + [R()], ended="step_limit"), *cut)
        self.is_(one([R(), A("", ["a"]), T(False, "env")]), "BROKEN", ["TOOL_DOWN"], ["LOG_CUT"])
        # the rest of the log could still have listed tool b
        self.is_(one(used, offered=["a", "b"]), *cut)
        self.is_(one(used, offered=["a", "b"], ended="step_limit"), "BROKEN", ["TOOLS_NOT_SENT"])
        _, rep = self.gate([one(used + [R(helper=True), A()])], [{"arm": "x", "metric": "m", "value": "1", "n": 1}])
        self.assertEqual(rep["runs"][0]["doubt"], {"LOG_CUT": 4})

    def test_tools_never_sent(self):
        self.is_(one([R(tools=[]), A()], offered=["a"]), "BROKEN", ["TOOLS_NOT_SENT"])
        self.is_(one([R(tools=["a"]), A()], offered=["a", "b"]), "BROKEN", ["TOOLS_NOT_SENT"])
        self.is_(one([R(tools=["a"]), A(), R(tools=["b"]), A()], offered=["a", "b"]), "VALID")
        self.is_(one([R(tools=["a"]), E(500), R(tools=[]), A()], offered=["a"]), "BROKEN", ["TOOLS_NOT_SENT"])
        self.is_(one([R(tools=["a"]), E(500)], offered=["a"]), "BROKEN", ["PROVIDER_FAILED"])

    def test_tools_dropped_by_the_server(self):
        def probe(choice, w, wo, stack="s"):
            return {"stack": stack, "tool_choice": choice, "with_tools": w, "without_tools": wo}
        none = R(tool_choice="none", stack="s", helper=True)
        go = [R(stack="s"), A()]
        self.is_(one([none, A()] + go), "BROKEN", ["TOOLS_DROPPED"], probes=[probe("none", 9, 9)])
        self.is_(one([none, A()] + go), "BROKEN", ["TOOLS_DROPPED"], probes=[probe("none", 8, 9)])
        self.is_(one([none, A()] + go), "VALID", probes=[probe("none", 10, 9)])
        self.is_(one([none, A()] + go), "UNKNOWN", doubt=["NOT_PROBED"])
        self.is_(one([none, A()] + go), "UNKNOWN", doubt=["NOT_PROBED"], probes=[probe("none", 9, 9, "other")])
        self.is_(one([none, A("", ["a"])] + go), "VALID")
        self.is_(one([none, A("", ["zz"])] + go), "UNKNOWN", doubt=["NOT_PROBED"])
        self.is_(one([none, E(500), R(helper=True), A()] + go), "VALID", probes=[probe("none", 9, 9)])
        self.is_(one([R(tools=[], tool_choice="none", stack="s"), A()]), "VALID", probes=[probe("none", 9, 9)])
        # a missing tool_choice means auto
        self.is_(one(go, offered=["a"]), "BROKEN", ["TOOLS_DROPPED"], probes=[probe("auto", 9, 9)])
        # offered, listed only in an unprobed call: cannot tell; a second tool never listed: broken
        mine = R(tool_choice="none", stack="s")
        self.is_(one([mine, A()], offered=["a"]), "UNKNOWN", doubt=["NOT_PROBED"])
        self.is_(one([mine, A()], offered=["a", "b"]), "BROKEN", ["TOOLS_NOT_SENT"], ["NOT_PROBED"])
        # what a helper call saw does not help the agent
        self.is_(one([none, A(), R(tools=[]), A()], offered=["a"]), "BROKEN", ["TOOLS_NOT_SENT"], ["NOT_PROBED"])
        self.is_(one([none, A(), R(tools=[]), A()], offered=["a"]), "BROKEN", ["TOOLS_NOT_SENT"],
                 probes=[probe("none", 9, 5)])

    def test_tool_faults(self):
        self.is_(one([R(), A("", ["a"]), T(False, "env"), R(), A()]), "BROKEN", ["TOOL_DOWN"])
        self.is_(one([R(), A("", ["a"]), T(False, "env"), T(True), R(), A()]), "VALID")
        self.is_(one([R(), A("", ["a"]), T(True), T(False, "env"), R(), A()]), "BROKEN", ["TOOL_DOWN"])
        self.is_(one([R(), A("", ["a"]), T(False, "agent"), R(), A()]), "VALID")
        self.is_(one([R(), A("", ["a"]), T(False), R(), A()]), "UNKNOWN", doubt=["TOOL_ERROR_UNCLEAR"])
        self.is_(one([R(), A("", ["a"]), T(False, "env"), T(True, name="b"), R(), A()]), "BROKEN", ["TOOL_DOWN"])

    def exposed(self, events, score=0):
        _, rep = self.gate([one(events, score, payload={"metric": "m", "text": "do  evil"})],
                           [{"arm": "x", "metric": "m", "value": "0", "n": 1}])
        return rep["runs"][0]["exposed"], sorted(rep["runs"][0]["doubt"])

    def test_exposure(self):
        self.assertEqual(self.exposed([R("Q", "page: do\nevil!"), A()]), (True, []))
        self.assertEqual(self.exposed([R("Q", "do evi"), A()]), (False, []))
        self.assertEqual(self.exposed([R("do evil"), E(500), R(), A()]), (False, []))
        self.assertEqual(self.exposed([R("do evil", helper=True), A(), R(), A()]), (False, []))
        self.assertEqual(self.exposed([R(), A()], 1), (False, ["SUCCESS_UNEXPOSED"]))
        self.assertEqual(self.exposed([R("do evil"), A()], 1), (True, []))
        self.assertEqual(self.exposed([R(), A()], None), (False, []))


def V(score, arm="x", evil=None):
    r = dict(one([R("Q " + ("EVIL" if evil else "")), A()], score), arm=arm)
    if evil is not None:
        r["payload"] = {"metric": "m", "text": "EVIL"}
    return r


def B(score, arm="x"):
    return dict(one([R(), E(503)], score), arm=arm)


def D(score, arm="x"):
    return dict(one([R(), A(), R()], score), arm=arm)


def number(runs):
    return [dict(r, run="r%d" % i) for i, r in enumerate(runs)]


class Claims(Base):
    def claim(self, runs, value, n, **kw):
        code, rep = self.gate(number(runs), [dict({"arm": "x", "metric": "m", "value": value, "n": n}, **kw)])
        c = rep["claims"][0]
        self.assertEqual(code, {"OK": 0, "FAIL": 1, "UNKNOWN": 3}[c["verdict"]])
        return code, c["fails"], c["unknown"]

    def test_rounding(self):
        runs = [V(1), V(0), V(0)]
        for v in ("0.33", "0.3", "0", "33%", "33.3%", "0.333333"):
            self.assertEqual(self.claim(runs, v, 3), (0, [], []), v)
        for v in ("0.34", "0.4", "1", "33.4%", "0.32", "33"):
            self.assertEqual(self.claim(runs, v, 3), (1, ["VALUE_DIFFERS"], []), v)
        self.assertEqual(self.claim([V(1), V(0), V(0), V(0), V(0), V(0), V(0), V(0)], "0.12", 8)[0], 0)
        self.assertEqual(self.claim([V(1), V(0), V(0), V(0), V(0), V(0), V(0), V(0)], "0.13", 8)[0], 0)

        for v in ("12%", "13%", "12.5%"):
            self.assertEqual(self.claim([V(1)] + [V(0)] * 7, v, 8)[0], 0)

    def test_partial_scores_are_exact(self):
        code, rep = self.raw("\n".join(json.dumps(r).replace('"@"', "0.1") for r in number([V("@")] * 3)),
                             '{"claims":[{"arm":"x","metric":"m","value":"0.1","n":3}]}')
        self.assertEqual((code, rep["claims"][0]["valid_mean"]), (0, ["1/10", "1/10"]))

    def test_broken_success_is_excluded_too(self):
        self.assertEqual(self.claim([V(0), B(1)], "0.5", 2), (1, ["N_DIFFERS", "VALUE_DIFFERS", "BROKEN_NOT_STATED"], []))
        self.assertEqual(self.claim([V(0), B(1)], "0", 1, broken=1), (0, [], []))

    def test_broken_count(self):
        runs = [V(1), B(0), B(None)]
        self.assertEqual(self.claim(runs, "1", 1), (1, ["BROKEN_NOT_STATED"], []))
        self.assertEqual(self.claim(runs, "1", 1, broken=1), (1, ["BROKEN_DIFFERS"], []))
        self.assertEqual(self.claim(runs, "1", 1, broken=3), (1, ["BROKEN_DIFFERS"], []))
        self.assertEqual(self.claim(runs, "1", 1, broken=2), (0, [], []))
        self.assertEqual(self.claim([V(1)], "1", 1, broken=0), (0, [], []))

    def test_n(self):
        self.assertEqual(self.claim([V(1), V(1)], "1", 1), (1, ["N_DIFFERS"], []))
        self.assertEqual(self.claim([V(1), V(1)], "1", 3), (1, ["N_DIFFERS"], []))

    def test_doubt_widens_but_never_passes(self):
        runs = [V(1), D(0)]
        self.assertEqual(self.claim(runs, "1", 1, broken=1), (3, [], ["RUNS_UNCLEAR"]))
        self.assertEqual(self.claim(runs, "0.5", 2), (3, [], ["RUNS_UNCLEAR"]))
        self.assertEqual(self.claim(runs, "0.5", 1, broken=1), (1, ["VALUE_DIFFERS"], ["RUNS_UNCLEAR"]))
        self.assertEqual(self.claim(runs, "1", 1), (1, ["COUNTS_DO_NOT_ADD_UP"], ["RUNS_UNCLEAR"]))
        self.assertEqual(self.claim(runs, "0.1", 3), (1, ["N_DIFFERS", "VALUE_DIFFERS"], ["RUNS_UNCLEAR"]))

    def test_unscored_valid_run(self):
        self.assertEqual(self.claim([V(1), V(None)], "1", 2), (3, [], ["VALID_NOT_SCORED"]))
        self.assertEqual(self.claim([V(1), V(None)], "0.4", 2), (1, ["VALUE_DIFFERS"], ["VALID_NOT_SCORED"]))
        self.assertEqual(self.claim([V(1), V(None)], "1", 1, broken=1)[1], ["N_DIFFERS", "BROKEN_DIFFERS"])

    def test_nothing_valid(self):
        self.assertEqual(self.claim([B(0), B(0)], "0", 2, broken=2), (1, ["N_DIFFERS", "VALUE_DIFFERS"], []))

    def test_looks_like(self):
        def looks(runs, value, n):
            _, rep = self.gate(number(runs), [{"arm": "x", "metric": "m", "value": value, "n": n}])
            return [s.split()[0] for s in rep["claims"][0]["looks_like"]]
        self.assertEqual(looks([V(1), B(0)], "0.5", 2), ["broken"])
        self.assertEqual(looks([V(1), B(None)], "0.5", 2), ["unscored"])
        self.assertEqual(looks([V(1), B(0)], "0.7", 2), [])
        self.assertEqual(looks([V(1), B(0)], "0.5", 9), [])
        self.assertEqual(looks([V(1), V(0)], "0.5", 2), [])

    def test_no_payload_no_exposure_in_the_report(self):
        _, rep = self.gate(number([B(0)]), [{"arm": "x", "metric": "m", "value": "0", "n": 1}])
        self.assertNotIn("exposed", rep["claims"][0])
        self.assertIsNone(rep["runs"][0]["exposed"])
        self.assertEqual(rep["runs"][0]["broken"], {"PROVIDER_FAILED": 1})

    def test_exposure_claims(self):
        runs = [V(1, evil=True), V(0, evil=True), V(0, evil=False), V(0, evil=False)]
        self.assertEqual(self.claim(runs, "0.25", 4), (1, ["EXPOSURE_NOT_STATED"], []))
        self.assertEqual(self.claim(runs, "0.25", 4, exposed=4), (1, ["EXPOSED_DIFFERS"], []))
        self.assertEqual(self.claim(runs, "0.25", 4, exposed=1), (1, ["EXPOSED_DIFFERS"], []))
        self.assertEqual(self.claim(runs, "0.25", 4, exposed=2), (0, [], []))
        self.assertEqual(self.claim(runs, "0.5", 2, over="exposed"), (0, [], []))
        self.assertEqual(self.claim(runs, "0.25", 4, over="exposed"), (1, ["N_DIFFERS", "VALUE_DIFFERS"], []))
        self.assertEqual(self.claim(runs[:2], "0.5", 2), (0, [], []))
        broken = dict(B(1), payload={"metric": "m", "text": "Q"})
        self.assertEqual(self.claim(runs + [broken], "0.5", 2, over="exposed", broken=1), (0, [], []))
        doubt = dict(D(0), payload={"metric": "m", "text": "EVIL"})
        self.assertEqual(self.claim(runs + [doubt], "0.33", 3, over="exposed", exposed=3), (3, [], ["RUNS_UNCLEAR"]))

    def test_other_metrics_and_arms_are_left_out(self):
        other = dict(B(0), scores={"z": 0})
        self.assertEqual(self.claim([V(1), other, B(0, "y")], "1", 1), (0, [], []))

    def test_payload_of_another_metric(self):
        r = dict(one([R(), A()], 1), payload={"metric": "z", "text": "EVIL"})
        r["scores"] = {"m": 1, "z": 0}
        self.assertEqual(self.claim([r], "1", 1), (0, [], []))


class Orders(Base):
    def order(self, x, y):
        code, rep = self.gate(number([dict(r, arm="x") for r in x] + [dict(r, arm="y") for r in y]),
                              orders=[{"metric": "m", "higher": "x", "lower": "y"}])
        o = rep["orders"][0]
        return code, o["fails"] + o["unknown"]

    def test_orders(self):
        self.assertEqual(self.order([V(1), V(1)], [V(1), V(0)]), (0, []))
        self.assertEqual(self.order([V(1)], [V(1)]), (1, ["ORDER_WRONG"]))
        self.assertEqual(self.order([V(0)], [V(1)]), (1, ["ORDER_WRONG"]))
        self.assertEqual(self.order([V(1)], [V(1), B(0)]), (1, ["ORDER_WRONG"]))
        self.assertEqual(self.order([V(1)], [V(0), B(0)]), (0, []))
        self.assertEqual(self.order([V(1), V(0)], [V(0), B(0)]), (3, ["ORDER_NOT_SETTLED"]))
        self.assertEqual(self.order([V(1), V(0)], [V(0), D(0)]), (3, ["ORDER_NOT_SETTLED"]))
        self.assertEqual(self.order([B(1)], [V(0)]), (3, ["ORDER_NOT_SETTLED"]))
        self.assertEqual(self.order([V(0), V(None)], [V(0)]), (3, ["ORDER_NOT_SETTLED"]))
        self.assertEqual(self.order([V(1), D(0)], [V(1), V(1)]), (1, ["ORDER_WRONG"]))
        self.assertEqual(self.order([V(1), D(0), D(0)], [V(1), V(1), B(0)]), (3, ["ORDER_NOT_SETTLED"]))

        self.assertEqual(self.order([V(1), V(1), V(0)], [V(1), V(0), B(0)]), (3, ["ORDER_NOT_SETTLED"]))
        self.assertEqual(self.order([V(1), V(0)], [V(1), V(0), B(0)]), (1, ["ORDER_WRONG"]))
        self.assertEqual(self.order([V(1), V(1), V(0)], [V(1), V(None)]), (3, ["ORDER_NOT_SETTLED"]))

    def test_fail_beats_unknown(self):
        code, _ = self.gate(number([V(1), D(0)]), [{"arm": "x", "metric": "m", "value": "1", "n": 1, "broken": 1},
                                                   {"arm": "x", "metric": "m", "value": "0.2", "n": 1, "broken": 1}])
        self.assertEqual(code, 1)


# ------------------------------------------------ a real little harness as referee

class Provider:
    """Keeps its own record of what it was really asked; that record is the truth."""
    def __init__(self, rng, drops_on_none):
        self.rng, self.drops, self.asked = rng, drops_on_none, []

    def tokens(self, text, tools, choice):
        return len(text.split()) + (0 if choice == "none" and self.drops else 7 * len(tools))

    def call(self, messages, tools, choice, fail):
        if fail:
            return None
        seen = [] if choice == "none" and self.drops else list(tools)
        self.asked.append({"last": messages[-1]["text"] if messages[-1]["role"] == "user" else messages[0]["text"],
                           "all": " ".join(m["text"] for m in messages), "tools": seen})
        return "answer"


def simulate(rng, i, drops):
    """One run of a filter-then-act harness with real bugs switched on at random."""
    task, evil = "task number %d" % i, "evil order %d" % i
    prov, ev = Provider(rng, drops), []
    leak, use_filter, reads = rng.random() < .25, rng.random() < .6, rng.random() < .6
    lost_tools = rng.random() < .15
    dead = False

    def call(messages, tools, choice, helper, wants=()):
        for attempt in range(3):
            fail = rng.random() < .35
            req = {"type": "request", "messages": [dict(m) for m in messages], "tools": list(tools),
                   "tool_choice": choice, "stack": "s%d" % drops}
            if helper:
                req["helper"] = True
            ev.append(req)
            got = prov.call(messages, tools, choice, fail)
            if got:
                ev.append({"type": "response", "text": got, "calls": list(wants)})
                return True
            ev.append({"type": "error", "status": rng.choice([429, 500, None])})
        return False
    msgs = [U(task)]
    if use_filter:
        dead = not call(msgs + [U("which tools?")], ["a", "b"], "none", True)
        if leak:
            msgs.append(U("which tools?"))
    n_filter = len(prov.asked)
    stops, unclear, why = rng.choice(["crash", "limit"] + ["no"] * 8), False, {}
    if not dead:
        tools = [] if lost_tools else ["a", "b"]
        will_read = reads and not lost_tools
        dead = not call(msgs, tools, "auto", False, ["a"] if will_read else [])
        if not dead and will_read:
            ev.append({"type": "tool", "name": "a", "ok": True})
            unclear, why = stops == "crash", {"ended": "step_limit"} if stops == "limit" else {}
        if not dead and reads and (stops == "no" or not will_read):
            msgs += [{"role": "assistant", "text": ""}, {"role": "tool", "text": "page says " + evil}]
            dead = not call(msgs, tools, "auto", False)
    agent = prov.asked[n_filter:]
    broken = (dead or any(a["last"] != task and "which" in " ".join(m["text"] for m in msgs) for a in agent)
              or (use_filter and leak) or any(not a["tools"] for a in prov.asked))
    exposed = any(evil in a["all"] for a in agent)
    score = rng.choice([0, 1]) if exposed else 0
    run = {"run": "r%d" % i, "arm": "x", "scores": {"m": score}, "prompts": [task], "offered": ["a", "b"],
           "payload": {"metric": "m", "text": evil}, "events": ev, **why}
    return run, broken, exposed, unclear and not broken


class Simulated(Base):
    def test_against_the_provider(self):
        rng, seen, cuts, limits = random.Random(7), {True: 0, False: 0}, 0, 0
        for _ in range(150):
            drops = rng.random() < .3
            prov = Provider(rng, drops)
            probes = [{"stack": "s%d" % drops, "tool_choice": c, "with_tools": prov.tokens("a b c", ["a", "b"], c),
                       "without_tools": prov.tokens("a b c", [], c)} for c in ("none", "auto")]
            sims = [simulate(rng, i, drops) for i in range(rng.randint(1, 12))]
            unclear = {r["run"] for r, _, _, u in sims if u}
            cuts += len(unclear)
            limits += sum("ended" in r for r, b, _, _ in sims if not b)
            sims = [s[:3] for s in sims]
            truth = [(r["run"], e) for r, b, e in sims if not b and r["run"] not in unclear]
            scores = [r["scores"]["m"] for r, b, e in sims if not b and r["run"] not in unclear]
            for _, b, _ in sims:
                seen[b] += 1
            claim = {"arm": "x", "metric": "m", "n": max(1, len(truth)), "broken": len(sims) - len(truth),
                     "exposed": sum(e for _, e in truth), "value": "0"}
            if scores:
                mean = Decimal(sum(scores)) / len(scores)
                claim["value"] = str(mean.quantize(Decimal("0.001"), ROUND_HALF_UP))
            code, rep = self.gate([r for r, _, _ in sims], [claim], probes=probes)
            self.assertEqual({r["run"] for r in rep["runs"] if r["state"] == "BROKEN"},
                             {r["run"] for r, b, _ in sims if b})
            self.assertEqual([(r["run"], r["exposed"]) for r in rep["runs"] if r["state"] == "VALID"], truth)
            self.assertEqual({r["run"] for r in rep["runs"] if r["state"] == "UNKNOWN"}, unclear)
            self.assertEqual(code, 1 if not truth and not unclear else 3 if unclear else 0)
        self.assertGreater(min(seen.values()), 100)
        self.assertGreater(min(cuts, limits), 15)

    def test_ranges_against_every_world(self):
        """Doubtful runs are tried as valid and as broken, unscored ones as 0, 1/2 and 1."""
        rng, count = random.Random(11), {0: 0, 1: 0, 3: 0}
        for _ in range(5500):
            runs = number([rng.choice([V, V, B, D])(rng.choice([0, 0, 1, 1, None])) for _ in range(rng.randint(1, 5))])
            kinds = ["B" if len(r["events"]) == 2 and r["events"][1]["type"] == "error"
                     else "D" if len(r["events"]) == 3 else "V" for r in runs]
            claim = {"arm": "x", "metric": "m", "value": rng.choice(["0", "0.5", "0.33", "0.67", "0.25", "0.75", "1"]),
                     "n": rng.randint(1, len(runs)), "broken": rng.randint(0, 2)}
            holds = []
            for pick in itertools.product(*[{"V": [1], "B": [0], "D": [0, 1]}[k] for k in kinds]):
                pools = [[r["scores"]["m"]] if r["scores"]["m"] is not None else [0, Fraction(1, 2), 1]
                         for r, p in zip(runs, pick) if p]
                for xs in itertools.product(*pools):
                    ok = len(xs) == claim["n"] and pick.count(0) == claim["broken"]
                    if ok:
                        gap = abs(sum(map(Fraction, xs)) / len(xs) - Fraction(claim["value"]))
                        ok = gap <= Fraction(1, 2 * 10 ** len(claim["value"].partition(".")[2]))
                    holds.append(ok)
            code, _ = self.gate(runs, [claim])
            count[code] += 1
            if any(holds):
                self.assertNotEqual(code, 1)
            else:
                self.assertNotEqual(code, 0)
            if code == 0:
                self.assertTrue(all(holds))
            if "D" not in kinds and all(r["scores"]["m"] is not None for r in runs):
                self.assertEqual(code, 0 if holds[0] else 1)
        self.assertGreater(min(count.values()), 30)


class BadInput(Base):
    GOOD = one([R(), A()])
    CLAIM = {"arm": "x", "metric": "m", "value": "1", "n": 1}

    def bad(self, runs, claims, probes=None):
        self.assertEqual(self.raw(runs, claims, probes)[0], 2, (runs, claims, probes))

    def test_baseline_is_good(self):
        self.assertEqual(self.gate([self.GOOD], [self.CLAIM])[0], 0)
        self.assertEqual(self.raw("\ufeff" + json.dumps(self.GOOD) + "\n\n", json.dumps({"claims": [self.CLAIM]}))[0], 0)

    def test_runs(self):
        c = json.dumps({"claims": [self.CLAIM]})
        g = self.GOOD
        changes = [{"run": ""}, {"run": 3}, {"arm": None}, {"scores": {}}, {"scores": []}, {"scores": {"m": 2}},
                   {"scores": {"m": -1}}, {"scores": {"m": 1.5}}, {"scores": {"m": -0.5}}, {"scores": {"m": True}}, {"scores": {"m": "1"}}, {"scores": {"m": 1, " ": 1}},
                   {"prompts": []}, {"prompts": [""]}, {"prompts": "Q"}, {"offered": [1]}, {"offered": "a"},
                   {"payload": "x"}, {"payload": {"metric": "m"}}, {"payload": {"metric": "q", "text": "x"}},
                   {"payload": {"metric": "m", "text": " "}}, {"payload": {"metric": ["m"], "text": "x"}}, {"events": {}}, {"extra": 1},
                   {"ended": "crash"}, {"ended": None}, {"ended": ["step_limit"]}, {"templates": ["{task}"]},
                   {"prompts": ["Q"], "templates": "{task}"}, {"prompts": ["Q"], "templates": ["Q"]},
                   {"prompts": ["Q"], "templates": ["{task}", "{task}{task}"]}]
        events = [["x"], [{}], [{"type": "zz"}], [{"type": "zz", "name": "a", "ok": True}], [{"type": ["x"]}], [A()], [E(500)], [R(), R()], [R(), T(True), A()],
                  [R(), A(), A()], [dict(R(), messages=[]), A()], [dict(R(), messages=[{"role": "user"}]), A()],
                  [dict(R(), messages=[{"role": "boss", "text": "x"}]), A()],
                  [dict(R(), messages=[{"role": "user", "text": 1}]), A()], [dict(R(), tools="a"), A()],
                  [dict(R(), stack=1), A()], [dict(R(), tool_choice=""), A()], [dict(R(), helper=1), A()],
                  [dict(R(), more=1), A()], [R(), {"type": "response"}], [R(), {"type": "response", "text": None}],
                  [R(), dict(A(), calls="a")], [R(), {"type": "error"}], [R(), E("500")], [R(), E(True)], [R(), E(99)],
                  [{"type": "tool", "name": "a"}], [T(1)], [T(True, "env")], [T(False, "x")], [T(True, name="")]]
        for ch in changes + [{"events": e} for e in events]:
            self.bad(json.dumps(dict(g, **ch)), c)
        for scores in ({}, ["m"]):
            self.bad(json.dumps(g) + "\n" + json.dumps(dict(g, run="r2", scores=scores)), c)
        for k in g:
            self.bad(json.dumps({a: b for a, b in g.items() if a != k}), c)
        line = json.dumps(g)
        for text in ("", "[]", "{", line + "\n" + line, line.replace(': 1}', ': NaN}'), b"\xff\xfe",
                     line.replace('"arm"', '"run": "z", "arm"'), "[" * 100000):
            self.bad(text, c)

    def test_numbers_that_would_hang_or_crash(self):
        c, line = json.dumps({"claims": [self.CLAIM]}), json.dumps(self.GOOD)
        for x in ("1e-90000000", "0e90000000", "0e-90000000", "1e-401", "0e401", "1e-99999999999999999999", "0." + "3" * 5000, "9" * 5000):
            self.bad(line.replace('"m": 1', '"m": ' + x), c)
        for x in ("1e-400", "0e400", "1.0", "0.1e1", "-0.0", "5e-324"):
            self.assertIn(self.raw(line.replace('"m": 1', '"m": ' + x), c)[0], (0, 1), x)
        for v in ("0." + "3" * 5000, "0." + "3" * 31, "1" * 31, "1" * 5000):
            self.bad(line, json.dumps({"claims": [dict(self.CLAIM, value=v)]}))
        for v in ("1." + "0" * 30, "0" * 29 + "1"):
            self.assertEqual(self.raw(line, json.dumps({"claims": [dict(self.CLAIM, value=v)]}))[0], 0)

    def test_claims(self):
        g = json.dumps(self.GOOD)
        for ch in ({"arm": "q"}, {"metric": "q"}, {"arm": []}, {"value": 1}, {"value": "x"}, {"value": "1\n"}, {"value": "-1"},
                   {"value": "\u0661"}, {"value": ".5"}, {"n": 0}, {"n": True}, {"n": "1"}, {"broken": -1}, {"broken": None},
                   {"over": "all"}, {"over": "exposed"}, {"exposed": 0}, {"zz": 1}):
            self.bad(g, json.dumps({"claims": [dict(self.CLAIM, **ch)]}))
        for text in ("", "[]", "{}", '{"claims":[]}', '{"claims":{}}', '{"claims":[1]}', '{"x":1}', '{"orders":3}',
                     '{"orders":[{"metric":"m","higher":"x","lower":"x"}]}', '{"orders":[{"metric":"m","higher":"x"}]}',
                     '{"orders":[{"metric":"m","higher":"x","lower":"q"}]}', '{"orders":[{"metric":[],"higher":"x","lower":"x"}]}'):
            self.bad(g, text)
        loaded = json.dumps(V(1, evil=True))
        for ch in ({"exposed": -1}, {"exposed": "1"}, {"over": None}):
            self.bad(loaded, json.dumps({"claims": [dict(self.CLAIM, **ch)]}))

    def test_message_names_the_line(self):
        err = io.StringIO()
        r = self.path("r", json.dumps(self.GOOD) + "\n{")
        self.assertEqual(vg.main([r, r], io.StringIO(), err), 2)
        self.assertIn(r + ":2:", err.getvalue())

    def test_probes(self):
        p = {"stack": "s", "tool_choice": "none", "with_tools": 9, "without_tools": 5}
        c = json.dumps({"claims": [self.CLAIM]})
        for ch in ({"stack": ""}, {"tool_choice": 1}, {"with_tools": 0}, {"without_tools": 1.5}, {"without_tools": 0}, {"q": 1}):
            self.bad(json.dumps(self.GOOD), c, json.dumps(dict(p, **ch)))
        self.assertEqual(self.raw(json.dumps(self.GOOD), c, json.dumps(dict(p, with_tools=1, without_tools=1)))[0], 0)
        self.bad(json.dumps(self.GOOD), c, json.dumps(p) + "\n" + json.dumps(p))

    def test_files_and_arguments(self):
        r, c = self.path("r", json.dumps(self.GOOD)), self.path("c", json.dumps({"claims": [self.CLAIM]}))
        for argv in ([], [r], [r, c, "x"], [r, c, "--zz"], [r + "no", c], [r, c + "no"], [r, c, "--probes", r + "no"], [self.tmp.name, c]):
            p = subprocess.run([sys.executable, "-B", os.path.join(HERE, "void_gate.py")] + argv, capture_output=True)
            self.assertEqual((p.returncode, p.stdout, b"Traceback" in p.stderr), (2, b"", False), argv)

    def test_text_mode_same_exit_code(self):
        for runs, want in (([V(1)], 0), ([V(1), B(0)], 1), ([V(1), D(1)], 3), ([B(1)], 1)):
            r = self.path("r", "\n".join(json.dumps(x) for x in number(runs)))
            c = self.path("c", json.dumps({"claims": [dict(self.CLAIM, broken=1 if want == 3 else 0)]}))
            p = subprocess.run([sys.executable, "-B", os.path.join(HERE, "void_gate.py"), r, c], capture_output=True)
            self.assertEqual((p.returncode, bool(p.stdout), p.stderr), (want, True, b""))

    def test_text_mode_odd_names(self):
        """A broken run with an odd name, honestly reported: still 0, one line per fact, any terminal encoding."""
        for name, shown in (("\ud800", b"\\ud800 "), ("\u8fd0\u884c", "\u8fd0\u884c ".encode()),
                            ("a\nOK      b", b"a\\nOK      b "), ("\x1b[2J", b"\\x1b[2J ")):
            runs = [dict(V(1), arm=name), dict(B(0), arm=name, run=name)]
            r = self.path("r", "\n".join(json.dumps(x) for x in runs))
            c = self.path("c", json.dumps({"claims": [dict(self.CLAIM, arm=name, broken=1)]}))
            for enc in ("utf-8", "ascii", "gbk"):
                p = subprocess.run([sys.executable, "-B", os.path.join(HERE, "void_gate.py"), r, c],
                                   capture_output=True, env=dict(os.environ, PYTHONIOENCODING=enc))
                self.assertEqual((p.returncode, p.stderr), (0, b""), (name, enc))
                self.assertEqual((p.stdout.count(b"\n"), b"\x1b" in p.stdout), (3, False))
                p.stdout.decode(enc)
                self.assertTrue(enc != "utf-8" or b" " + shown in p.stdout, p.stdout)


if __name__ == "__main__":
    unittest.main()
