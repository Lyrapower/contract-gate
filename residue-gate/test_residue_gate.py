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

HERE = os.path.dirname(os.path.abspath(__file__))
GATE = os.environ.get("GATE", os.path.join(HERE, "residue_gate.py"))


def load(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


ex = load(os.path.join(HERE, "make_examples.py"), "make_examples")
gate = load(GATE, "gate_under_test")
begin, call, result, lookup, commit, abort, END = (
    ex.begin, ex.call, ex.result, ex.lookup, ex.commit, ex.abort, ex.END)


class Base(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.dir = t.name

    def raw(self, data, *flags):
        path = os.path.join(self.dir, "log.jsonl")
        with open(path, "wb") as fh:
            fh.write(data if isinstance(data, bytes) else data.encode())
        # In-process for speed; an uncaught exception becomes exit 1 with a traceback, as in a shell.
        out, err = (io.TextIOWrapper(io.BytesIO(), encoding="utf-8") for _ in range(2))
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = gate.main([path, *flags])
            except SystemExit as e:
                code = e.code
            except Exception:
                traceback.print_exc()
                code = 1
        out.flush(), err.flush()
        return code, out.buffer.getvalue().decode(), err.buffer.getvalue().decode()

    def go(self, events, want):
        code, out, err = self.raw("\n".join(map(json.dumps, events)), "--json")
        self.assertEqual(code, want, out + err)
        rep = json.loads(out)
        self.assertEqual((rep["exit"], rep["result"]), (want, {0: "PASS", 1: "FAIL", 3: "INCOMPLETE"}[want]))
        return rep

    def codes(self, events, want=1):
        return [(f["code"], f["line"]) for f in self.go(events, want)["findings"]]


class Examples(Base):
    """Expected reports written by hand from the logs."""
    WANT = {
        "good": (0, [], [], []),
        "clean_abort": (0, [], [], []),
        "residue": (1, [
            {"code": "RESIDUE", "line": 2, "wf": "trip", "id": "f1", "op": "flight", "final": True,
             "open_ops": ["flight", "hotel", "payment"]},
            {"code": "RESIDUE", "line": 4, "wf": "trip", "id": "m1", "op": "mail_guests", "final": False,
             "open_ops": ["hotel", "payment"]}], ["m1"], []),
        "blind_refund": (1, [{"code": "BLIND_UNDO", "line": 6, "wf": "trip", "id": "r1", "undoes": "p1",
                              "state": "unknown"}], [], []),
        "early_commit": (1, [
            {"code": "UNKNOWN_OUTCOME", "line": 5, "wf": "trip", "id": "p1", "op": "payment", "at": "commit"},
            {"code": "MISSING", "line": 5, "wf": "trip", "op": "hotel"}], [], ["p1"]),
        "paid_twice": (1, [{"code": "DUPLICATE", "line": 8, "wf": "trip", "op": "payment", "ids": ["p1", "p2"]}],
                       [], []),
        "lost_room": (1, [{"code": "RESTS_ON_UNDONE", "line": 6, "wf": "invite", "id": "m1", "op": "mail",
                           "uses": "b1", "state": "undone"}], [], []),
        "unfinished": (3, [], [], []),
    }

    def test_examples(self):
        self.assertEqual(set(self.WANT), set(ex.LOGS))
        for name, (code, finds, undo, look) in self.WANT.items():
            with self.subTest(name):
                rep = self.go(ex.LOGS[name], code)
                self.assertEqual((rep["findings"], rep["to_undo"], rep["to_look_up"]), (finds, undo, look))
                self.assertEqual(rep["unfinished"], ["trip"] if name == "unfinished" else [])
        self.assertEqual((rep["workflows"], rep["effects"]), (1, 1))

    def test_shipped_files_from_a_shell(self):
        out = os.path.join(self.dir, "ex")
        subprocess.run([sys.executable, "-B", os.path.join(HERE, "make_examples.py"), out], check=True)
        for name, want in self.WANT.items():
            p = subprocess.run([sys.executable, "-B", GATE, os.path.join(out, name + ".jsonl")], capture_output=True)
            self.assertEqual((p.returncode, p.stderr), (want[0], b""), name)

    def test_doing_what_it_lists_clears_the_abort(self):
        ev = [begin(), call("a", "flight"), result("a"), call("b", "hotel"), result("b"),
              call("c", "payment"), abort(), END]
        rep = self.go(ev, 1)
        self.assertEqual((rep["to_undo"], rep["to_look_up"]), (["b", "a"], ["c"]))
        fix = [lookup("c", False)] + [e for i in rep["to_undo"] for e in
                                      (call("x" + i, "undo", undoes=i), result("x" + i))]
        self.go(ev[:-1] + fix + [END], 0)


class Rules(Base):
    ONE = [begin(needs=["a"]), call("a1", "a"), result("a1")]

    def test_undo_outcomes(self):
        for how, want in (("ok", None), ("failed", "RESIDUE"), ("unknown", "UNKNOWN_OUTCOME"), (None, "UNKNOWN_OUTCOME")):
            ev = self.ONE + [call("u", "undo", undoes="a1")] + ([result("u", how)] if how else []) + [abort(), END]
            rep = self.go(ev, 1 if want else 0)
            self.assertEqual([(f["code"], f["line"]) for f in rep["findings"]], [(want, 2)] if want else [], how)
            self.assertEqual(rep["to_look_up"], ["a1"] if want == "UNKNOWN_OUTCOME" else [])

    def test_failed_undo_then_a_good_one(self):
        u = [call("u", "undo", undoes="a1"), result("u", "failed"), call("v", "undo", undoes="a1"), result("v")]
        self.go(self.ONE + u + [abort(), END], 0)
        self.go(self.ONE + [abort()] + u + [END], 0)      # cleaning up after the abort counts too
        self.assertEqual(self.codes(self.ONE + u + [call("w", "undo", undoes="a1"), result("w"), abort(), END]),
                         [("DOUBLE_UNDO", 8)])

    def test_same_undo_key_is_one_undo(self):
        u = [call("u", "undo", undoes="a1", key="k"), result("u", "unknown"),
             call("v", "undo", undoes="a1", key="k"), result("v")]
        self.go(self.ONE + u + [abort(), END], 0)

    def test_blind_undo(self):
        def ev(how, *rest, **flags):
            return [begin(needs=["a"]), call("a1", "a")] + ([result("a1", how)] if how else []) + [
                call("u", "undo", undoes="a1", **flags), result("u"), *rest, abort(), END]
        for how in ("unknown", "failed"):
            f = [x for x in self.go(ev(how, lookup("a1", False)), 1)["findings"]]
            self.assertEqual([(x["code"], x["line"], x["state"]) for x in f],
                             [("BLIND_UNDO", 4, {"unknown": "unknown", "failed": "absent"}[how])])
        self.assertEqual(self.codes(ev("unknown", lookup("a1", True))), [("RESIDUE", 2), ("BLIND_UNDO", 4)])
        self.assertEqual(self.codes(ev(None, lookup("a1", False))), [("BLIND_UNDO", 3)])
        self.go(ev("unknown", lookup("a1", False), safe_if_absent=True), 0)
        self.assertEqual(self.codes(ev("unknown", lookup("a1", False), safe_if_absent=False)), [("BLIND_UNDO", 4)])
        # an undo that is known to have done nothing did no harm
        e = ev("unknown", lookup("a1", False))
        e[4] = result("u", "failed")
        self.go(e, 0)

    def test_blind_first_attempt_is_not_hidden_by_a_retry(self):
        ev = [begin(needs=["a"]), call("a1", "a"), result("a1", "unknown"),
              call("u", "undo", undoes="a1", key="k"), result("u", "unknown"), lookup("a1", True),
              call("v", "undo", undoes="a1", key="k"), result("v"), abort(), END]
        self.assertEqual(self.codes(ev), [("BLIND_UNDO", 4)])
        ev[3], ev[6] = dict(ev[3], safe_if_absent=True), dict(ev[6], safe_if_absent=True)
        self.go(ev, 0)

    def test_blind_undo_keeps_the_first_line(self):
        ev = [begin(needs=["a"]), call("a1", "a"), result("a1", "unknown"),
              call("u", "undo", undoes="a1", key="k"), call("v", "undo", undoes="a1", key="k"), result("v"),
              abort(), END]
        self.assertEqual(self.codes(ev), [("UNKNOWN_OUTCOME", 2), ("BLIND_UNDO", 4)])

    def test_commit_needs_every_step(self):
        self.assertEqual(self.codes([begin(needs=["a", "b"])] + self.ONE[1:] + [commit(), END]), [("MISSING", 4)])
        self.assertEqual(self.codes([begin(needs=["a"]), call("a1", "a"), result("a1", "failed"), commit(), END]),
                         [("MISSING", 4)])
        undone = self.ONE + [call("u", "undo", undoes="a1"), result("u"), commit(), END]
        self.assertEqual(self.codes(undone), [("MISSING", 6)])
        # judged when it commits; done later is too late
        late = [begin(needs=["a"]), commit(), call("a1", "a"), result("a1"), END]
        self.assertEqual(self.codes(late), [("MISSING", 2), ("AFTER_COMMIT", 3)])

    def test_undo_after_commit_from_another_workflow(self):
        ev = self.ONE + [commit(), begin("t2", ["log"]), call("u", "undo", "t2", undoes="a1"), result("u"),
                         call("l", "log", "t2"), result("l"), commit("t2"), END]
        self.go(ev, 0)

    def test_unknown_at_commit_stays_a_finding_when_answered_later(self):
        ev = [begin(needs=["a"]), call("a1", "a"), commit(), result("a1"), END]
        rep = self.go(ev, 1)
        self.assertEqual([(f["code"], f["line"]) for f in rep["findings"]], [("UNKNOWN_OUTCOME", 3)])
        self.assertEqual(rep["to_look_up"], [])
        # a side effect that is not a needed step counts as well
        self.assertEqual(self.codes(self.ONE + [call("n", "note"), commit(), END]), [("UNKNOWN_OUTCOME", 5)])

    def test_retry_after_unknown(self):
        def ev(**kw):
            return [begin(needs=["a"]), call("a1", "a", **kw), result("a1", "unknown"),
                    call("a2", "a", **kw), result("a2"), commit(), END]
        self.go(ev(key="k"), 0)
        rep = self.go(ev(), 1)
        self.assertEqual([(f["code"], f["id"]) for f in rep["findings"]], [("UNKNOWN_OUTCOME", "a1")])

    def test_key_scope(self):
        ev = [begin(needs=["a", "b"]), call("1", "a", key="k"), result("1"), call("2", "b", key="k"), result("2"),
              begin("t2", ["a"]), call("3", "a", "t2", key="k"), result("3"), commit(), abort("t2"), END]
        rep = self.go(ev, 1)
        self.assertEqual([(f["code"], f["id"]) for f in rep["findings"]], [("RESIDUE", "3")])
        self.assertEqual(rep["effects"], 3)

    def test_different_keys_are_different_effects(self):
        ev = [begin(needs=["a"]), call("1", "a", key="k"), result("1"), call("2", "a", key="j"), result("2"), commit(), END]
        self.assertEqual(self.codes(ev), [("DUPLICATE", 4)])

    def test_effect_after_abort_is_residue_only(self):
        self.assertEqual(self.codes([begin(needs=["a"]), abort(), call("1", "a"), result("1"), END]), [("RESIDUE", 3)])

    def test_findings_come_in_log_order(self):
        ev = [begin("t1", ["a"]), begin("t2", ["a"]), call("2", "a", "t2"), result("2"), call("1", "a", "t1"),
              result("1"), abort("t1"), abort("t2"), END]
        self.assertEqual(self.codes(ev), [("RESIDUE", 3), ("RESIDUE", 5)])

    def test_late_refusal_of_a_keyed_retry_does_not_erase_the_first(self):
        ev = [begin(needs=["a"]), call("1", "a", key="k"), result("1"), call("2", "a", key="k"),
              result("2", "failed"), commit(), END]
        self.go(ev, 0)

    def test_lookup_covers_every_attempt_so_far(self):
        head = [begin(needs=["a"]), call("1", "a", key="k"), call("2", "a", key="k"), lookup("2", False)]
        self.go(head + [abort(), END], 0)
        self.assertEqual(self.codes(head + [call("3", "a", key="k"), abort(), END]), [("UNKNOWN_OUTCOME", 2)])

    def test_lookup_beats_an_ok(self):
        self.assertEqual(self.codes(self.ONE + [lookup("a1", False), commit(), END]), [("MISSING", 5)])
        ev = [begin(needs=["a"]), call("a1", "a"), result("a1", "failed"), lookup("a1", True), abort(), END]
        self.assertEqual(self.codes(ev), [("RESIDUE", 2)])

    def test_duplicate(self):
        two = self.ONE + [call("a2", "a"), result("a2")]
        self.assertEqual(self.codes(two + [commit(), END]), [("DUPLICATE", 4)])
        self.go(two + [commit(), call("u", "undo", undoes="a2"), result("u"), END], 0)
        self.assertEqual(self.codes(two + [abort(), END]), [("RESIDUE", 2), ("RESIDUE", 4)])
        self.go([begin(needs=["a1", "a2"]), call("1", "a1"), result("1"), call("2", "a2"), result("2"), commit(), END], 0)

    def test_rests_on(self):
        def ev(*mid, how="ok", second=commit):
            return [begin("r", ["b"]), call("b1", "b", "r"), result("b1"), commit("r"),
                    begin("i", ["m"]), call("m1", "m", "i", uses=["b1"]), result("m1", how), second("i"),
                    *mid, END]
        self.go(ev(), 0)
        self.assertEqual(self.codes(ev(lookup("b1", False))), [("LOST_AFTER_COMMIT", 2), ("RESTS_ON_UNDONE", 6)])
        fix = [begin("f", ["n"]), call("n1", "n", "f"), result("n1"), commit("f"), call("u", "un", "f", undoes="m1"), result("u")]
        self.assertEqual(self.codes(ev(lookup("b1", False), *fix)), [("LOST_AFTER_COMMIT", 2)])
        self.assertEqual(self.codes(ev(lookup("b1", False), second=abort)), [("LOST_AFTER_COMMIT", 2), ("RESIDUE", 6)])
        rep = self.go(ev(*fix[:4], call("u", "un", "f", undoes="b1")), 1)
        self.assertEqual([(f["code"], f.get("state")) for f in rep["findings"]], [("UNKNOWN_OUTCOME", None), ("RESTS_ON_UNDONE", "unknown")])

    def test_uses_are_joined_over_attempts(self):
        ev = [begin(needs=["a", "b", "c"]), call("1", "a"), result("1"), call("2", "b"), result("2"),
              call("3", "c", key="k", uses=["1"]), call("4", "c", key="k", uses=["2"], final=True), result("4"),
              commit(), lookup("1", False), lookup("2", False), lookup("3", True), END]
        rep = self.go(ev, 1)
        self.assertEqual([(f["code"], f["uses"]) for f in rep["findings"] if f["code"] != "LOST_AFTER_COMMIT"],
                         [("RESTS_ON_UNDONE", "1"), ("RESTS_ON_UNDONE", "2")])
        rep = self.go(ev[:8] + [lookup("3", True), abort(), END], 1)
        self.assertEqual([f["final"] for f in rep["findings"]], [False, False, True])
        self.assertEqual(rep["to_undo"], ["2", "1"])
        ev[5], ev[6] = dict(ev[5], final=True), {k: v for k, v in ev[6].items() if k != "final"}
        self.assertEqual(self.go(ev[:8] + [lookup("3", True), abort(), END], 1)["findings"][2]["final"], True)

    def test_same_use_on_two_attempts_is_one_finding(self):
        ev = self.ONE + [call("3", "c", key="k", uses=["a1"]), call("4", "c", key="k", uses=["a1"]), result("4"),
                         commit(), lookup("a1", False), END]
        self.assertEqual(self.codes(ev), [("LOST_AFTER_COMMIT", 2), ("RESTS_ON_UNDONE", 4)])

    def test_a_lookup_says_what_is_there_now(self):
        x = [call("x", "undo", undoes="a1"), result("x")]
        # The undo said ok and the effect is still there. The outside system has the last word.
        rep = self.go(self.ONE + [abort()] + x + [lookup("a1", True), END], 1)
        self.assertEqual([(f["code"], f["id"]) for f in rep["findings"]], [("RESIDUE", "a1")])
        self.assertEqual(rep["to_undo"], ["a1"])
        self.go(self.ONE + [abort()] + x + [lookup("a1", False), END], 0)
        # Undoing it again is then a retry, not a second undo.
        again = [lookup("a1", True), call("y", "undo", undoes="a1"), result("y")]
        self.go(self.ONE + [abort()] + x + again + [END], 0)
        # An undo without an answer is settled by asking about its target, either way.
        for found, want in ((True, [("RESIDUE", 2)]), (False, [])):
            rep = self.go(self.ONE + x[:1] + [lookup("a1", found), abort(), END], 1 if want else 0)
            self.assertEqual(([(f["code"], f["line"]) for f in rep["findings"]], rep["to_look_up"]), (want, []))
        # ... until its answer comes in: it was carried out after the lookup.
        self.go(self.ONE + x[:1] + [lookup("a1", True), x[1], abort(), END], 0)
        rep = self.go(self.ONE + x[:1] + [lookup("a1", True), result("x", "unknown"), abort(), END], 1)
        self.assertEqual([f["code"] for f in rep["findings"]], ["UNKNOWN_OUTCOME"])
        self.go(self.ONE + x[:1] + [lookup("a1", False), x[1], abort(), END], 0)
        # Gone without any undo.
        self.go(self.ONE + [lookup("a1", False), abort(), END], 0)
        self.go(self.ONE + [lookup("a1", False), lookup("a1", True), commit(), END], 0)

    def test_an_answer_that_comes_late(self):
        b, c, ok = begin(needs=["a"]), call("a1", "a"), result("a1")
        late = [("RESIDUE", 2)]
        self.assertEqual(self.codes([b, c, result("a1", "unknown"), lookup("a1", False), abort(), ok, END]), late)
        self.assertEqual(self.codes([b, c, lookup("a1", False), abort(), ok, END]), late)
        self.assertEqual(self.codes([b, c, result("a1", "unknown"), abort(), ok, END]), late)
        self.go([b, c, result("a1", "unknown"), abort(), result("a1", "failed"), END], 0)
        self.go([b, c, lookup("a1", False), ok, commit(), END], 0)
        self.assertEqual(self.codes([b, c, lookup("a1", True), result("a1", "failed"), abort(), END]), late)
        self.assertEqual(self.codes([b, c, lookup("a1", False), result("a1", "unknown"), abort(), END]),
                         [("UNKNOWN_OUTCOME", 2)])

    def test_late_ok_after_an_undo_is_not_guessed(self):
        """A slow answer (undone since) and a slow effect (still there) look the same in the log."""
        b, c, ok = begin(needs=["a"]), call("a1", "a"), result("a1")
        x = [call("x", "undo", undoes="a1", safe_if_absent=True), result("x")]
        for mid in ([], [lookup("a1", False)]):
            rep = self.go([b, c] + x + mid + [abort(), ok, END], 1)
            self.assertEqual([f["code"] for f in rep["findings"]], ["UNKNOWN_OUTCOME"])
            self.assertEqual(rep["to_look_up"], ["a1"])
            for found, want in ((True, [("RESIDUE", 2)]), (False, [])):
                self.assertEqual(self.codes([b, c] + x + mid + [abort(), ok, lookup("a1", found), END],
                                            1 if want else 0), want)
            y = [call("y", "undo", undoes="a1"), result("y")]
            rep = self.go([b, c] + x + mid + [abort(), ok] + y + [END], 1)
            self.assertEqual([f["code"] for f in rep["findings"]], ["DOUBLE_UNDO"])
        # An undo without an answer, then gone, then the late ok.
        self.assertEqual(self.codes([b, c, x[0], lookup("a1", False), abort(), ok, END]), [("UNKNOWN_OUTCOME", 2)])
        # An undo that is known to have failed took nothing away.
        self.assertEqual(self.codes([b, c, x[0], result("x", "failed"), lookup("a1", False), abort(), ok, END]),
                         [("RESIDUE", 2)])

    def test_resend_with_the_same_key_after_an_undo(self):
        def ev(*tail):
            return [begin(needs=["a"]), call("1", "a", key="k"), result("1"), call("x", "undo", undoes="1"), result("x"),
                    call("2", "a", key="k"), *tail, abort(), END]
        unknown = [("UNKNOWN_OUTCOME", 2)]
        self.assertEqual(self.codes(ev()), unknown)
        self.assertEqual(self.codes(ev(result("2"))), unknown)
        self.go(ev(result("2", "failed")), 0)
        self.assertEqual(self.codes(ev(lookup("1", True))), [("RESIDUE", 2)])
        # gone, sent once more, no answer
        e = ev()
        e.insert(5, lookup("1", False))
        self.assertEqual(self.codes(e), unknown)
        # late ok, then a second undo without an answer
        self.assertEqual(self.codes(ev(result("2"), call("y", "undo", undoes="1"))), unknown)
        # the second undo went through after the resend: both undos were real
        self.assertEqual(self.codes(ev(result("2"), call("y", "undo", undoes="1"), result("y"))), [("DOUBLE_UNDO", 8)])

    def test_unanswered_blind_undo_is_to_be_looked_up(self):
        ev = [begin(needs=["a"]), call("a1", "a"), call("u", "refund", undoes="a1"), lookup("a1", False), abort(), END]
        rep = self.go(ev, 1)
        self.assertEqual(([f["code"] for f in rep["findings"]], rep["to_look_up"]), (["BLIND_UNDO"], ["u"]))

    def test_lost_after_commit(self):
        x = [call("x", "undo", undoes="a1"), result("x")]
        rep = self.go(self.ONE + [commit()] + x + [END], 1)
        self.assertEqual(rep["findings"], [{"code": "LOST_AFTER_COMMIT", "line": 2, "wf": "trip", "id": "a1",
                                            "op": "a", "state": "undone"}])
        rep = self.go(self.ONE + [commit()] + x + [lookup("a1", False), END], 1)
        self.assertEqual(rep["findings"][0]["state"], "undone")
        rep = self.go(self.ONE + [commit(), lookup("a1", False), END], 1)
        self.assertEqual(rep["findings"][0]["state"], "absent")
        self.go(self.ONE + [commit()] + x + [lookup("a1", True), END], 0)
        self.assertEqual(self.codes(self.ONE + [commit(), x[0], END]), [("UNKNOWN_OUTCOME", 2)])
        # An extra that nobody needed may be taken back.
        n = [call("n", "note"), result("n")]
        self.go(self.ONE + n + [commit(), call("y", "undo", undoes="n"), result("y"), END], 0)
        self.assertEqual(self.codes(self.ONE + n + [commit(), call("y", "undo", undoes="n"), END]), [("UNKNOWN_OUTCOME", 4)])
        # Taken back and done again: only the late sending is reported.
        self.assertEqual(self.codes(self.ONE + [commit()] + x + [call("a2", "a"), result("a2"), END]), [("AFTER_COMMIT", 7)])
        self.assertEqual(self.codes(self.ONE + [commit()] + x + [call("a2", "a"), END]), [("AFTER_COMMIT", 7)])
        self.assertEqual(self.codes(self.ONE + [commit()] + x + [call("a2", "a"), result("a2", "failed"), END]),
                         [("LOST_AFTER_COMMIT", 2), ("AFTER_COMMIT", 7)])

    def test_unfinished_is_not_a_pass(self):
        self.assertEqual(self.go([END], 3)["workflows"], 0)
        rep = self.go(self.ONE + [begin("t2", ["a"]), commit(), END], 3)
        self.assertEqual(rep["unfinished"], ["t2"])
        rep = self.go(self.ONE + [begin("t2", ["a"]), abort(), END], 1)     # a finding outranks it
        self.assertEqual(rep["unfinished"], ["t2"])


class World(Base):
    def test_against_a_simulated_outside_world(self):
        """A sloppy agent works against fake services that keep their own books.
        The log only says what the agent saw. The answers come from the books, not from the gate's rules."""
        seen = set()
        for seed in range(600):
            rnd = random.Random(seed)
            books, log, n = {}, [], 0       # books: call id -> [workflow, op, still there]
            flows = {}
            for w in range(rnd.randint(1, 3)):
                wf, ops = f"w{w}", [f"s{i}" for i in range(rnd.randint(1, 3))]
                log.append(begin(wf, ops))
                mine = []
                for op in ops:
                    for _ in range(3):
                        n += 1
                        cid = f"c{n}"
                        works, reply_lost = rnd.random() < .7, rnd.random() < .3
                        log.append(call(cid, op, wf))
                        if works:
                            books[cid] = [wf, op, True]
                            mine.append(cid)
                        log.append(result(cid, "unknown" if reply_lost else "ok" if works else "failed"))
                        if works and not reply_lost or rnd.random() < .3:
                            break
                flows[wf] = rnd.choice(["commit", "abort"])
                if flows[wf] == "abort":
                    for cid in reversed(mine):
                        if rnd.random() < .6:
                            n += 1
                            log += [call(f"u{n}", "undo", wf, undoes=cid, safe_if_absent=True), result(f"u{n}")]
                            books[cid][2] = rnd.random() < .2       # said ok, did nothing
                # Ask the services what is there now, so nothing stays unknown.
                log += [lookup(e["id"], e["id"] in books and books[e["id"]][2]) for e in log if e["type"] == "call"
                        and e["wf"] == wf and "undoes" not in e]
                log.append({"type": flows[wf], "wf": wf})
                if flows[wf] == "abort":        # a request that timed out may still be carried out now
                    for e in [e for e in log if e["type"] == "result" and e["outcome"] == "unknown"]:
                        c = next(x for x in log if x["type"] == "call" and x["id"] == e["id"])
                        if c["wf"] == wf and c["id"] not in books and rnd.random() < .3:
                            books[c["id"]] = [wf, c["op"], True]
                            log.append(result(c["id"]))
            log.append(END)
            want = set()
            for wf, how in flows.items():
                there = [(c, op) for c, (w, op, ok) in books.items() if w == wf and ok]
                if how == "abort":
                    want |= {("RESIDUE", wf, c) for c, _ in there}
                    continue
                for op in next(e["needs"] for e in log if e["type"] == "begin" and e["wf"] == wf):
                    k = sum(o == op for _, o in there)
                    if k != 1:
                        want.add(("DUPLICATE" if k else "MISSING", wf, op))
            rep = self.go(log, 1 if want else 0)
            got = {(f["code"], f["wf"], f["id"] if f["code"] == "RESIDUE" else f["op"]) for f in rep["findings"]}
            self.assertEqual((got, len(rep["findings"])), (want, len(want)), seed)
            seen |= {c for c, _, _ in want} | {rep["exit"]}
        self.assertEqual(seen, {"RESIDUE", "DUPLICATE", "MISSING", 0, 1})


class BadInput(Base):
    def bad(self, data):
        code, out, err = self.raw(data, "--json")
        self.assertEqual((code, out), (2, ""), err[-300:])
        self.assertNotIn("Traceback", err)

    def test_events(self):
        b, c = begin(needs=["a"]), call("a1", "a")
        u = call("u", "undo", undoes="a1")
        no = lambda e, k: {x: v for x, v in e.items() if x != k}
        for ev in (
                [b, b], [begin(needs=[])], [begin(needs=["a", "a"])], [begin(needs=[1])], [dict(b, needs="a")],
                [dict(b, needs=None)], [no(b, "needs")], [dict(b, wf="")], [dict(b, wf=1)], [dict(b, x=1)],
                [c], [b, c, c], [b, no(c, "op")], [b, dict(c, op=" ")], [b, dict(c, key=1)], [b, dict(c, final=1)],
                [b, dict(c, final=None)], [b, dict(c, uses="a1")], [b, dict(c, uses=["a1"])], [b, dict(c, undoes="zz")],
                [b, dict(c, undoes=["a1"])], [b, dict(c, safe_if_absent=True)], [b, c, dict(u, safe_if_absent="yes")],
                [b, c, u, call("v", "undo", undoes="u")], [b, c, u, call("d", "d", uses=["u"])],
                [b, c, call("d", "d", uses=["a1", "a1"])], [b, c, dict(u, uses=["a1"])], [b, c, dict(u, final=True)],
                [b, call("1", "x", key="k"), call("2", "x", key="k", undoes="1")],
                [b, c, call("a2", "a"), call("1", "x", key="k", undoes="a1"), call("2", "x", key="k", undoes="a2")],
                [result("a1")], [b, c, result("a1"), result("a1")], [b, c, result("a1", "failed"), result("a1", "unknown")],
                [b, c, result("a1", "maybe")], [b, c, result("a1", ["ok"])], [b, c, result("a1", None)],
                [b, c, lookup("a1", 1)], [b, c, lookup("a1", None)], [lookup("a1", True)],
                [commit()], [abort()], [b, commit(), abort()], [b, commit(), commit()], [b, dict(commit(), at=1)],
                [{"type": "x"}], [{"type": ["end"]}], [{}], [1], [[]], [None], [END], [dict(END, x=1)]):
            with self.subTest(ev):
                self.bad("\n".join(map(json.dumps, ev + [END])))

    def test_files(self):
        good = "\n".join(map(json.dumps, ex.LOGS["good"]))
        end = json.dumps(END)
        for data in ("", "\n", json.dumps(begin()), good + "\nx", "x\n" + end, "[" * 200000 + "\n" + end,
                     '{"type": "end", "type": "end"}', '{"type": "begin", "wf": "a", "wf": "b", "needs": ["a"]}\n' + end,
                     good.encode("utf-16"), good.encode() + b"\xff",
                     b'{"type": "begin", "wf": "\xff", "needs": ["a"]}\n' + end.encode(), "9" * 5000 + "\n" + end):
            with self.subTest(data[:60]):
                self.bad(data)
        self.assertEqual(self.raw("\ufeff" + good.replace("\n", "\r\n\r\n") + "\r\n")[0], 0)

    def test_arguments_and_paths(self):
        for argv in ([], [os.path.join(self.dir, "nope")], [self.dir], ["a", "b"], ["a", "--wat"]):
            p = subprocess.run([sys.executable, "-B", GATE, *argv], capture_output=True)
            self.assertEqual(p.returncode, 2, argv)
            self.assertNotIn(b"Traceback", p.stderr)

    def test_odd_names_on_an_ascii_terminal(self):
        path = os.path.join(self.dir, "l")
        with open(path, "w") as fh:
            fh.write("\n".join(map(json.dumps, [begin("\u65c5\u884c\ud800", ["\u673a\u7968"]), commit("\u65c5\u884c\ud800"), END])))
        env = dict(os.environ, PYTHONIOENCODING="ascii", PYTHONUTF8="0", LC_ALL="C")
        p = subprocess.run([sys.executable, "-B", GATE, path], capture_output=True, env=env)
        self.assertEqual((p.returncode, p.stderr), (1, b""))


class KnownLimits(Base):
    """Pinned so a change is noticed."""
    def test_a_false_failed_hides_residue(self):
        # The service did the work and answered "failed". Only a lookup can tell.
        self.go([begin(needs=["a"]), call("a1", "a"), result("a1", "failed"), abort(), END], 0)

    def test_undeclared_use_is_not_seen(self):
        ev = [e if e.get("id") != "m1" else {k: v for k, v in e.items() if k != "uses"} for e in ex.LOGS["lost_room"]]
        self.go(ev, 0)


if __name__ == "__main__":
    unittest.main()
