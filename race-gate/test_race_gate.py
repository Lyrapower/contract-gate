#!/usr/bin/env python3
"""Judges only exit codes and --json fields, never the printed text. Most
cases call the gate's main() in this process, which is what the command line
runs; the command line itself has its own tests.
GATE=<path> tests another copy of the gate."""
import contextlib
import hashlib
import importlib.util
import io
import itertools
import json
import os
import random
import subprocess
import sys
import tempfile
import threading
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
GATE = os.environ.get("GATE", os.path.join(HERE, "race_gate.py"))
sys.path.insert(0, HERE)
from make_examples import END, LOGS, edit, init, names, read, write  # noqa: E402


spec = importlib.util.spec_from_file_location("gate_under_test", GATE)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


def gate(raw, *args):
    """-> exit code, report (None on bad input)"""
    if isinstance(raw, list):
        raw = "".join(json.dumps(e) + "\n" for e in raw)
    if isinstance(raw, str):
        raw = raw.encode("utf-8", "surrogatepass")
    fd, path = tempfile.mkstemp()
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(raw)
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            code = module.main([path, "--json", *args])
    finally:
        os.unlink(path)
    return code, None if code == 2 else json.loads(out.getvalue())


def simulate(events, order, start):
    """Run whole tasks one after another on a dict. -> final content, or None
    when some task would have seen something else than the log says."""
    state = dict(start)
    for t in order:
        for e in events:
            if e.get("task") != t:
                continue
            if e["ev"] == "read" and state.get(e["key"]) != e["hash"]:
                return None
            if e["ev"] == "edit" and state.get(e["key"]) != e["before"]:
                return None
            if e["ev"] == "has" and (state.get(e["key"]) is not None) != e["there"]:
                return None
            if e["ev"] in ("write", "edit"):
                state[e["key"]] = e["hash"]
    return state


def looks_that_count(events, keys):
    """Splits a listing into one yes/no per key. Then drops every look that the
    same task repeats, with another answer, before it wrote anything."""
    flat = []
    for e in events:
        if e["ev"] == "list":
            flat += [{"ev": "has", "task": e["task"], "key": k, "there": k in e["keys"]} for k in keys if k.startswith(e["prefix"])]
        else:
            flat.append(e)

    def differ(x, y):
        if x["ev"] == y["ev"] == "read":
            return x["hash"] != y["hash"]
        there = [z["there"] if z["ev"] == "has" else z["hash"] is not None for z in (x, y)]
        return there[0] != there[1]

    out = []
    for i, e in enumerate(flat):
        if e["ev"] in ("read", "has"):
            mine = [x for x in flat[i + 1:] if x["task"] == e["task"]]
            later = list(itertools.takewhile(lambda x: x["ev"] in ("read", "has"), mine))
            if any(x["key"] == e["key"] and differ(e, x) for x in later):
                continue
        out.append(e)
    return out


def orders(events, start, end):
    ev = looks_that_count(events, start)
    tasks = sorted({e["task"] for e in ev if "task" in e})
    return [p for p in itertools.permutations(tasks) if simulate(ev, p, start) == end]


def random_log(rng, lists):
    """A log that really happened: every look is taken from the live content."""
    keys = ["d/a", "d/b", "e"][:rng.choice([1, 2, 3])]
    tasks = ["t%d" % i for i in range(rng.choice([2, 2, 3, 4]))]
    start = {k: rng.choice([None, "0", "1"]) for k in keys}
    state, events = dict(start), []
    for _ in range(rng.randint(3, 9)):
        t, k = rng.choice(tasks), rng.choice(keys)
        what = rng.random()
        if what < .4:
            events.append(read(t, k, state[k]))
        elif lists and what < .55:
            events.append(names(t, "d/", *[x for x in keys if x.startswith("d/") and state[x] is not None]))
        else:
            new = rng.choice([None, "0", "1", "2", "3", "4"])
            if what < .75 and state[k] is not None and new is not None:
                events.append(edit(t, k, state[k], new))
            else:
                events.append(write(t, k, new))
            state[k] = new
    return start, events, state


def kinds(r):
    return sorted(f["kind"] for f in r["findings"])


class Examples(unittest.TestCase):
    def test_exit_codes_and_findings(self):
        want = {"good": (0, []), "lost": (1, ["LOST_UPDATE"]), "looked_again": (0, []), "rename": (1, ["ORDER_CYCLE"]),
                "patch": (1, ["EDIT_OVER_UNSEEN"]), "unseen": (0, []), "unlogged": (3, []), "cut": (3, [])}
        self.assertEqual(set(want), set(LOGS))
        for name, (code, found) in want.items():
            got, r = gate(LOGS[name])
            self.assertEqual((name, got, kinds(r)), (name, code, found))
            self.assertEqual(r["verdict"], {0: "PASS", 1: "FAIL", 3: "UNKNOWN"}[code])
            self.assertEqual(r["order"] is None, code != 0)

    def test_written_files_match(self):
        with tempfile.TemporaryDirectory() as d:
            subprocess.run([sys.executable, "-B", os.path.join(HERE, "make_examples.py"), d], check=True)
            for name in LOGS:
                with open(os.path.join(d, name + ".jsonl"), "rb") as f:
                    self.assertEqual(gate(f.read()), gate(LOGS[name]))

    def test_details(self):
        r = gate(LOGS["lost"])[1]
        self.assertEqual(r["findings"], [{"kind": "LOST_UPDATE", "tasks": ["ana", "bo"], "key": "CHANGES.md", "lines": [3, 4, 5]}])
        self.assertEqual((r["notes"], r["tasks"], r["keys"], r["shared_keys"]), ([], 2, 1, 1))
        r = gate(LOGS["rename"])[1]
        f = r["findings"][0]
        self.assertEqual({(s["before"], s["after"], s["key"], tuple(s["lines"])) for s in f["steps"]},
                         {("ana", "bo", "app/report.py", (3, 7)), ("bo", "ana", "app/util.py", (5, 6))})
        for i, s in enumerate(f["steps"]):
            self.assertEqual((s["before"], s["after"]), (f["tasks"][i], f["tasks"][(i + 1) % 2]))
        self.assertEqual(f["lines"], [3, 5, 6, 7])
        self.assertEqual((r["keys"], r["shared_keys"]), (3, 2))
        self.assertEqual(gate(LOGS["patch"])[1]["findings"][0]["lines"], [2, 3, 4])
        self.assertEqual(gate(LOGS["patch"])[1]["findings"][0]["tasks"], ["bo", "ana"])
        self.assertEqual(gate(LOGS["unlogged"])[1]["unknown"], [{"kind": "UNLOGGED_CHANGE", "key": "app/a.py", "line": 3}])
        self.assertEqual(gate(LOGS["cut"])[1]["unknown"], [{"kind": "NO_END"}])
        self.assertEqual(gate(LOGS["good"])[1]["order"], ["bo", "ana"])


class ByHand(unittest.TestCase):
    def one(self, events, code, found, *args):
        got, r = gate(events + [END], *args)
        self.assertEqual((got, kinds(r)), (code, found), r)
        return r

    def test_saw_half_done(self):
        r = self.one([init("k", "0"), write("a", "k", "1"), read("b", "k", "1"), write("a", "k", "2"), write("b", "z", "9")],
                     1, ["HALF_DONE"])
        self.assertEqual((r["findings"][0]["tasks"], r["findings"][0]["lines"]), (["b", "a"], [3]))

    def test_listing_shows_a_file_that_was_taken_back(self):
        self.one([init("d/t", None), write("a", "d/t", "1"), names("b", "d/", "d/t"), write("a", "d/t", None)], 1, ["HALF_DONE"])

    def test_mixed_view(self):
        log = [init("k", "0"), read("b", "k", "0"), write("b", "z", "1"), write("a", "k", "1"), read("b", "k", "1"), write("b", "z", "2"), read("b", "k", "1")]
        r = self.one(log, 1, ["MIXED_VIEW"])
        self.assertEqual((r["findings"][0]["tasks"], r["findings"][0]["lines"]), (["b", "a"], [2, 4, 5]))

    def test_own_write_changed_by_another(self):
        log = [init("k", "0"), write("a", "k", "1"), write("b", "k", "2"), read("a", "k", "2")]
        r = self.one(log, 1, ["MIXED_VIEW"])
        self.assertEqual(r["findings"][0]["lines"], [2, 3, 4])
        self.one([init("k", "0"), write("a", "k", "1"), edit("b", "k", "1", "2"), edit("a", "k", "2", "3")], 1,
                 ["EDIT_OVER_UNSEEN", "HALF_DONE"])

    def test_mixed_view_through_listings(self):
        self.one([init("d/k", None), names("b", "d/"), write("b", "z", "1"), write("a", "d/k", "1"), names("b", "d/", "d/k")], 1, ["MIXED_VIEW"])
        self.one([init("d/k", None), names("b", "d/"), write("b", "z", "1"), write("a", "d/k", "1"), read("b", "d/k", "1")], 1, ["MIXED_VIEW"])
        self.one([init("d/k", "1"), read("b", "d/k", "1"), write("b", "z", "1"), write("a", "d/k", None), names("b", "d/")], 1, ["MIXED_VIEW"])
        self.one([init("d/k", None), write("b", "d/k", "1"), write("a", "d/k", None), names("b", "d/")], 1, ["MIXED_VIEW"])
        # Agreeing looks, and looks repeated before acting, are fine.
        self.one([init("d/k", "1"), read("b", "d/k", "1"), write("b", "z", "1"), names("b", "d/", "d/k"), write("a", "d/k", None)], 0, [])
        self.one([init("d/k", "1"), names("b", "d/", "d/k"), read("b", "d/k", "1"), write("b", "z", "1"), write("a", "d/k", None)], 0, [])
        self.one([init("d/k", None), names("b", "d/"), write("a", "d/k", "1"), read("b", "d/k", "1"), write("b", "z", "1")], 0, [])
        self.one([init("d/k", "1"), read("b", "d/k", "1"), write("a", "d/k", None), names("b", "d/"), write("b", "z", "1")], 0, [])
        self.one([init("d/k", None), names("b", "d/"), write("a", "d/k", "1"), names("b", "d/", "d/k"), write("b", "z", "1")], 0, [])

    def test_write_skew(self):
        log = [init("x", "0"), init("y", "0")] + [read(t, k, "0") for t in "ab" for k in "xy"] + [write("a", "x", "1"), write("b", "y", "1")]
        self.one(log, 1, ["ORDER_CYCLE"])

    def test_three_task_cycle(self):
        log = [init(k, "0") for k in "xyz"] + [read("a", "x", "0"), read("b", "y", "0"), read("c", "z", "0"),
                                              write("a", "y", "1"), write("b", "z", "1"), write("c", "x", "1")]
        r = self.one(log, 1, ["ORDER_CYCLE"])
        f = r["findings"][0]
        self.assertEqual(len(f["steps"]), 3)
        for i, s in enumerate(f["steps"]):
            self.assertEqual((s["before"], s["after"]), (f["tasks"][i], f["tasks"][(i + 1) % 3]))

    def test_shortest_cycle_is_shown(self):
        log = [init(k, "0") for k in "xyzpq"]
        log += [read("a", "x", "0"), read("b", "y", "0"), read("c", "z", "0"), read("c", "p", "0"), read("d", "q", "0")]
        log += [write("a", "y", "1"), write("b", "z", "1"), write("c", "x", "1"), write("c", "q", "1"), write("d", "p", "1")]
        self.assertEqual(sorted(self.one(log, 1, ["ORDER_CYCLE"])["findings"][0]["tasks"]), ["c", "d"])

    def test_lost_update_with_a_third_writer(self):
        # c made the file, both looked at it, a changed it, b put back its own version.
        r = self.one([init("k", None), write("c", "k", "1"), read("b", "k", "1"), edit("a", "k", "1", "2"), write("b", "k", "3")],
                     1, ["LOST_UPDATE"])
        self.assertEqual((r["findings"][0]["tasks"], r["findings"][0]["lines"]), (["a", "b"], [3, 4, 5]))
        # If a never saw c's version, a may as well have come first: no harm shown.
        r = self.one([init("k", None), write("c", "k", "1"), read("b", "k", "1"), write("a", "k", "2"), write("b", "k", "3")], 0, [])
        self.assertEqual(r["order"], ["a", "c", "b"])

    def test_pinned_from_behind(self):
        # b saw s's file, and c's work on z; c also wrote k, so c came before s. But c needs s's y.
        log = [init(k, "0") for k in "kyz"] + [write("s", "y", "1"), read("c", "y", "1"), write("c", "k", "5"), write("c", "z", "1"),
                                              write("s", "k", "1"), read("b", "k", "1"), read("b", "z", "1"), write("b", "w", "1"), write("e", "k", "9")]
        self.one(log, 1, ["ORDER_CYCLE"])

    def test_lost_label_needs_the_change_after_the_look(self):
        # t0's change came before t1 looked, so t1 did not write over it from an old copy.
        # t2's came after it.
        r = self.one([init("k", None), write("t0", "k", "0"), write("t2", "k", None), read("t1", "k", None), write("t1", "k", None),
                      write("t1", "k", "0"), write("t2", "k", "0"), write("t1", "k", "2")], 1, ["LOST_UPDATE"])
        self.assertEqual(r["findings"][0]["tasks"], ["t2", "t1"])

    def test_lost_update_that_others_built_on(self):
        chain = [init("k", "0"), read("a", "k", "0"), read("b", "k", "0"), write("a", "k", "1"), write("b", "k", "2"),
                 read("c", "k", "2"), write("c", "k", "3")]
        r = self.one(chain, 1, ["LOST_UPDATE"])
        self.assertEqual((r["findings"][0]["tasks"], r["findings"][0]["lines"]), (["a", "b"], [3, 4, 5]))

    def test_deduction_on_deduction(self):
        # a's k was gone before d looked, so before c looked, so before b wrote; but a came after s, whose k b saw.
        r = self.one([init("k", "0"), init("y", "0"), write("s", "y", "1"), write("s", "k", "1"), read("a", "y", "1"), read("b", "k", "1"),
                      write("a", "k", "5"), write("b", "k", "2"), read("c", "k", "2"), write("c", "k", "3"), read("d", "k", "3"),
                      write("d", "k", "4")], 1, ["LOST_UPDATE"])
        self.assertEqual(r["findings"][0]["tasks"], ["a", "b"])

    def test_not_lost_when_the_old_look_was_at_another_key(self):
        self.one([init("x", "0"), init("y", "0"), read("b", "y", "0"), write("a", "y", "1"), write("a", "x", "1"), write("b", "x", "2")], 1, ["ORDER_CYCLE"])

    def test_shorter_of_two_rings(self):
        ring = ["ab", "bc", "cd", "da", "de", "ec"]     # each first letter looks at what the second changes
        log = [init(p, "0") for p in ring] + [read(p[0], p, "0") for p in ("ab", "cd", "da", "de", "ec", "bc")] + [write(p[1], p, "1") for p in ring]
        self.assertEqual(sorted(self.one(log, 1, ["ORDER_CYCLE"])["findings"][0]["tasks"]), ["c", "d", "e"])

    def test_two_possible_writers_prove_nothing(self):
        # t0 and t3 saw "1", which t1, t2 and t3 all left. Nobody may be named as the one they saw.
        self.one([init("x", "0"), read("t2", "x", "0"), write("t1", "x", "1"), read("t3", "x", "1"), read("t0", "x", "1"), read("t1", "x", "1"),
                  write("t3", "x", "1"), write("t0", "x", "2"), write("t2", "x", "1")], 0, [])

    def test_hard_searches_end(self):
        # No order fits t0, t1, t2; many bystanders must not blow up the search.
        core = [init("k", "0"), init("m", "0"), read("t0", "k", "0"), edit("t2", "k", "0", "2"), write("t0", "k", "0"), edit("t1", "k", "0", "2")]
        self.one(core, 1, ["NO_ORDER"])
        self.one(core[:2] + [read("r%d" % i, "k", "0") for i in range(16)] + core[2:], 1, ["NO_ORDER"])
        self.one(core[:2] + [e for i in range(9) for e in (read("w%d" % i, "k", "0"), write("w%d" % i, "m", "1"))] + core[2:], 1, ["NO_ORDER"])

    def test_no_order_without_a_simple_cycle(self):
        # Two writers leave the same content, so neither look pins one of them.
        log = [init("k", "0"), init("m", "0"), read("c", "k", "0"), read("d", "k", "0"), read("a", "m", "0"), read("b", "m", "0"),
               write("a", "k", "1"), write("b", "k", "1"), read("e", "k", "1"), read("e", "m", "0"),
               write("c", "m", "1"), write("d", "m", "1"), read("f", "m", "1"), read("f", "k", "1")]
        self.assertEqual(orders(log, {"k": "0", "m": "0"}, {"k": "1", "m": "1"}) == [], gate(log + [END])[0] == 1)

    def test_put_back_as_it_was(self):
        log = [init("k", "0"), read("b", "k", "0"), write("a", "k", "1"), write("a", "k", "0"), write("b", "k", "2")]
        self.one(log, 0, [])

    def test_unseen_overwrite(self):
        r = self.one(LOGS["unseen"][:-1], 0, [])
        self.assertEqual(r["notes"], [{"kind": "OVERWROTE_UNSEEN", "tasks": ["bo", "ana"], "key": "out.txt", "lines": [2, 3]}])
        # b had seen an older version; c blindly came last, so an order exists, but b's step is still told.
        r = self.one([init("k", "0"), read("b", "k", "0"), write("a", "k", "1"), write("b", "k", "2"), write("c", "k", "3")], 0, [])
        self.assertEqual([f["tasks"] for f in r["notes"]], [["b", "a"], ["c", "b"]])
        r = self.one(LOGS["unseen"][:-1], 1, ["OVERWROTE_UNSEEN"], "--fail-on-unseen")
        self.assertEqual(r["notes"], [])
        self.one(LOGS["lost"][:-1], 1, ["LOST_UPDATE"], "--fail-on-unseen")
        for log in ([init("k", "0"), write("a", "k", "1"), read("b", "k", "1"), write("b", "k", "2")],   # seen
                    [init("k", "0"), write("a", "k", "1"), write("b", "k", "1")],                          # same content
                    [init("k", "0"), write("a", "k", None), write("b", "k", "1")],                         # nothing there
                    [init("k", "0"), write("a", "k", "1"), write("a", "k", "2"), read("b", "z", "0")],     # own
                    [init("k", "0"), write("b", "k", "2"), read("a", "z", "0")]):                          # from before the run
            self.one(log, 0, [], "--fail-on-unseen")

    def test_unknown_start(self):
        # Fits only if k already held "1" before the run.
        log = [read("b", "y", "0"), write("a", "k", "1"), read("b", "k", "1"), write("a", "y", "1")]
        r = self.one(log, 3, [])
        self.assertEqual([(u["kind"], u["keys"]) for u in r["unknown"]], [("UNKNOWN_START", ["k"])])
        self.assertEqual([f["kind"] for f in r["unknown"][0]["would_be"]], ["ORDER_CYCLE"])
        self.one([init("k", "1")] + log, 0, [])
        self.one([init("k", "2")] + log, 1, ["ORDER_CYCLE"])
        self.one([init("k", None)] + log, 1, ["ORDER_CYCLE"])
        # A listing says it was there, not what was in it.
        r = self.one([names("c", "", "k", "y"), *log], 3, [])
        self.one([names("c", "", "y"), *log], 1, ["ORDER_CYCLE"])
        # It was there, so nobody saw it missing before a removed it.
        self.one([names("c", "", "k", "y"), read("b", "y", "0"), write("a", "k", None), read("b", "k", None), write("a", "y", "1")], 1, ["ORDER_CYCLE"])
        # A finding that holds whatever the start was stays a finding.
        self.one([write("a", "u", "1"), *LOGS["lost"][1:-1]], 1, ["LOST_UPDATE"])
        # An unknown start nobody depends on is no obstacle.
        self.one([write("a", "u", "1"), read("b", "u", "1")], 0, [])

    def test_unlogged_changes(self):
        for log, line in (([read("a", "k", "0"), read("b", "k", "1"), write("a", "k", "2")], 2),
                          ([write("a", "k", "0"), edit("b", "k", "1", "2")], 2),
                          ([init("k", "0"), names("a", ""), write("b", "k", "2")], 2),
                          ([init("k", None), read("b", "z", "0"), names("a", "", "k", "z")], 3),
                          ([names("a", "", "k"), read("b", "k", None)], 2),
                          ([names("a", "", "k"), names("b", "")], 2),
                          ([read("a", "k", "0"), read("b", "k", "1"), read("b", "k", "2")], 2),
                          ([write("a", "k", None), names("b", "", "k")], 2)):
            r = self.one(log, 3, [])
            self.assertEqual(r["unknown"], [{"kind": "UNLOGGED_CHANGE", "key": "k", "line": line}])
        # Other keys are still judged; the unlogged one is not blamed on anyone.
        r = self.one([read("ana", "f", "0"), read("bo", "f", "1"), write("bo", "f", "2"), *LOGS["lost"][1:-1]], 1, ["LOST_UPDATE"])
        self.assertEqual([u["kind"] for u in r["unknown"]], ["UNLOGGED_CHANGE"])

    def test_writing_an_unlogged_key_is_still_acting(self):
        r = self.one([init("k", "0"), read("b", "f", "0"), read("a", "f", "1"), read("b", "k", "0"), write("b", "f", "2"),
                      write("a", "k", "1"), read("b", "k", "1")], 1, ["MIXED_VIEW"])
        self.assertEqual([u["key"] for u in r["unknown"]], ["f"])

    def test_what_was_last_seen_before_a_patch(self):
        gone_and_back = [write("a", "k", None), read("b", "k", None), write("a", "k", "5"), names("b", "", "k", "z")]
        # b only knows that the file is back, so its patch starts from what is there.
        self.one([init("k", None), init("z", "0"), read("b", "k", None), write("a", "k", "5"), names("b", "", "k", "z"), edit("b", "k", "5", "6")], 0, [])
        # b had already written, or acted on, another version.
        self.one([init("k", "0"), init("z", "0"), write("b", "k", "1"), *gone_and_back, edit("b", "k", "5", "6")], 1, ["EDIT_OVER_UNSEEN"])
        self.one([init("k", "0"), init("z", "0"), read("b", "k", "0"), write("b", "z", "1"), *gone_and_back, edit("b", "k", "5", "6")], 1, ["EDIT_OVER_UNSEEN"])
        # b looked again before patching: mixed, but the patch itself was not blind.
        self.one([init("k", "0"), write("b", "k", "1"), write("a", "k", "2"), read("b", "k", "2"), edit("b", "k", "2", "3")], 1, ["MIXED_VIEW"])

    def test_first_look_is_the_one_named(self):
        for between in ([], [write("b", "z", "1")]):
            log = [init("k", "0"), read("b", "k", "0"), *between, read("b", "k", "0"), write("a", "k", "1"), write("b", "k", "2")]
            n = len(log)
            self.assertEqual(self.one(log, 1, ["LOST_UPDATE"])["findings"][0]["lines"], [2, n - 1, n])

    def test_listing_learns_content_later(self):
        self.one([names("a", "", "k"), read("b", "k", "0"), write("a", "k", "1")], 0, [])

    def test_same_place(self):
        for a, b, hit in (("A.py", "a.py", True), ("caf\u00e9", "cafe\u0301", True), ("/r/x/a.py", "x/a.py", True), ("/r/a.py", "a.py", True),
                          ("x/a.py", "a.py", False), ("/r/ba.py", "a.py", False), ("/a", "/r/a", False)):
            r = self.one([read("p", a, "0"), read("q", b, "0")], 3 if hit else 0, [])
            self.assertEqual([sorted(u["keys"]) for u in r["unknown"]], [sorted([a, b])] if hit else [])

    def test_one_task(self):
        for log in ([], [read("a", "k", "0"), write("a", "k", "1")]):
            self.assertEqual([u["kind"] for u in self.one(log, 3, [])["unknown"]], ["ONE_TASK"])
        self.assertEqual(self.one([read("a", "k", "0"), read("b", "z", "0")], 0, [])["shared_keys"], 0)
        # Reading a file nobody writes still counts as a task.
        self.assertEqual(self.one([read("a", "k", "0"), read("b", "k", "0")], 0, [])["tasks"], 2)

    def test_budget(self):
        # Every writer leaves "1" or "2"; the readers do not say which writer they saw.
        log = [init("k", "0"), init("m", "0")]
        for i in range(6):
            log += [write("w%d" % i, "k", str(1 + i % 2)), read("r%d" % i, "k", str(1 + i % 2)), write("r%d" % i, "m", str(i % 3))]
        log += [END]
        code, r = gate(log, "--budget", "3")
        self.assertEqual((code, r["unknown"]), (3, [{"kind": "TOO_MANY_ORDERS", "budget": 3}]))
        self.assertEqual(gate(log)[0], 0)
        self.assertEqual(gate(LOGS["good"], "--budget", "4")[0], 0)
        self.assertEqual(gate(LOGS["good"], "--budget", "3")[0], 3)
        # The budget is for the whole log, not for each group of tasks.
        self.assertEqual(gate([read("a", "k", "0"), read("b", "z", "0"), END], "--budget", "1")[0], 3)

    def test_many_tasks(self):
        log = [init("log", "0")]
        for i in range(1500):
            log += [read("t%d" % i, "log", str(i)), write("t%d" % i, "log", str(i + 1))]
        code, r = gate(log + [END])
        self.assertEqual((code, r["order"]), (0, ["t%d" % i for i in range(1500)]))


class RealFiles(unittest.TestCase):
    def test_threads_adding_lines_to_one_file(self):
        """Threads really add a line each to a real file, by reading it whole
        and writing it back. The file itself tells whether a line was lost."""
        rng = random.Random(3)
        seen = {0: 0, 1: 0}
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "CHANGES.md")
            for _ in range(60):
                with open(path, "w") as f:
                    f.write("# Changes\n")
                log, lock = [], threading.Lock()

                def digest(data):
                    return hashlib.sha256(data.encode()).hexdigest()

                def work(name, before, between):
                    time.sleep(before)
                    with lock:
                        with open(path) as f:
                            data = f.read()
                        log.append(read(name, "CHANGES.md", digest(data)))
                    time.sleep(between)
                    data += name + "\n"
                    with lock:
                        with open(path, "w") as f:
                            f.write(data)
                        log.append(write(name, "CHANGES.md", digest(data)))

                threads = [threading.Thread(target=work, args=(n, rng.random() * .012, rng.random() * .004)) for n in ("ana", "bo", "cy")]
                for t in threads:
                    t.start()
                for t in threads:
                    t.join()
                with open(path) as f:
                    lost = {"ana", "bo", "cy"} - set(f.read().split("\n"))
                code, r = gate(log + [END])
                self.assertEqual(code, 1 if lost else 0, log)
                self.assertEqual(bool(lost), "LOST_UPDATE" in kinds(r))
                seen[code] += 1
        self.assertGreater(min(seen.values()), 0)


class AgainstBruteForce(unittest.TestCase):
    def test_known_start(self):
        rng = random.Random(28)
        cases = [random_log(rng, i % 2) for i in range(1200)]
        jobs = [([init(k, v) for k, v in s.items()] + ev + [END],) for s, ev, _ in cases]
        seen = {0: 0, 1: 0}
        for (start, ev, end), (code, r) in zip(cases, (gate(*j) for j in jobs)):
            if len({e["task"] for e in ev}) < 2:
                self.assertEqual(code, 3)
                continue
            fits = orders(ev, start, end)
            self.assertEqual(code, 0 if fits else 1, (start, ev, r))
            if fits:
                self.assertIn(tuple(r["order"]), fits)
            seen[code] += 1
        self.assertGreater(min(seen.values()), 280)

    def test_unknown_start(self):
        rng = random.Random(7)
        cases = [random_log(rng, i % 2) for i in range(800)]
        seen = {0: 0, 1: 0, 3: 0}
        for (start, ev, end), (code, r) in zip(cases, (gate(ev + [END]) for _, ev, _ in cases)):
            if len({e["task"] for e in ev}) < 2:
                continue
            # Every start content that could have led to this very log.
            answers = set()
            keys = sorted(start)
            for values in itertools.product([None, "0", "1", "2", "3", "4", "new"], repeat=len(keys)):
                s = dict(zip(keys, values))
                live = dict(s)
                ok = True
                for e in ev:
                    if e["ev"] == "read":
                        ok &= live[e["key"]] == e["hash"]
                    elif e["ev"] == "list":
                        ok &= {k for k in keys if k.startswith("d/") and live[k] is not None} == set(e["keys"])
                    else:
                        ok &= e["ev"] != "edit" or live[e["key"]] == e["before"]
                        live[e["key"]] = e["hash"]
                if ok:
                    answers.add(bool(orders(ev, s, live)))
            if code == 0:
                self.assertEqual(answers, {True}, (ev, r))
            elif code == 1:
                self.assertEqual(answers, {False}, (ev, r))
            else:
                self.assertEqual([u["kind"] for u in r["unknown"]], ["UNKNOWN_START"])
            seen[code] += 1
        self.assertGreater(min(seen[0], seen[1]), 80)
        self.assertGreater(seen[3], 3)


    def test_more_tasks(self):
        """Eight tasks and few different contents, so that who saw whose work is
        often open. Checked by walking every reachable (tasks done, content)."""
        rng = random.Random(5)
        seen = {0: 0, 1: 0}
        for _ in range(250):
            keys = ["x", "y", "z"]
            live = dict.fromkeys(keys, "0")
            start, steps = dict(live), []
            for i in range(8):
                a, b = rng.choice(keys), rng.choice(keys)
                steps += [(rng.random(), i, 0, a), (rng.random() + .15, i, 1, b)]
            ev = []
            for _, i, writes, k in sorted(steps):
                if writes:
                    live[k] = rng.choice("01")
                ev.append((write if writes else read)("t%d" % i, k, live[k]))
            code, r = gate([init(k, "0") for k in keys] + ev + [END])
            count = looks_that_count(ev, keys)
            reach, tasks = {(frozenset(), tuple(sorted(start.items())))}, ["t%d" % i for i in range(8)]
            for _ in tasks:
                reach = {(done | {t}, tuple(sorted(after.items()))) for done, now in reach for t in tasks if t not in done
                         for after in [simulate(count, [t], dict(now))] if after}
            self.assertEqual(code, 0 if tuple(sorted(live.items())) in {now for _, now in reach} else 1, ev)
            if code == 0:
                self.assertEqual(simulate(count, r["order"], start), live)
            seen[code] += 1
        self.assertGreater(min(seen.values()), 40)


class BadInput(unittest.TestCase):
    def test_bad_events(self):
        deep = "[" * 100000
        bad = [
            "", "\n", "x", "[]", "1", "null", "{}", '{"ev":"END"}', '{"ev":["end"]}', '{"ev":"end","x":1}', deep,
            '{"ev":"end"}\n{"ev":"end"}', '{"ev":"end"}\n\n', "\n" + '{"ev":"end"}', '\ufeff{"ev":"end"}',
            '{"ev":"end","ev":"end"}', '{"ev":"init","key":"k","hash":NaN}', '{"ev":"init","key":"\\ud800","hash":"0"}',
            [read("a", "k", 1)], [read("a", "k", "")], [read("", "k", "0")], [read(1, "k", "0")], [read("a", "", "0")],
            [read("a", None, "0")], [{"ev": "read", "task": "a", "key": "k"}], [{**read("a", "k", "0"), "time": 1}],
            [read("a", "./k", "0")], [read("a", "d/../k", "0")], [read("a", "d//k", "0")], [read("a", "d/", "0")], [read("a", ".", "0")],
            [edit("a", "k", None, "1")], [edit("a", "k", "0", None)], [edit("a", "k", "", "1")], [write("a", "k", False)],
            [init("k", "0"), init("k", "0")], [read("a", "z", "0"), init("k", "0")], [init("k", 0)],
            [names("a", "d", "d/k")], [names("a", "dd", "dd/k")], [names("a", None)], [names("a", "/", "k")], [names("a", "d//")], [names("a", "./")], [names("a", "d/", "e/k")],
            [names("a", "", "k", "k")], [names("a", "", 1)], [names("a", "", "")], [{**names("a", ""), "keys": "k"}], [{**names("a", ""), "keys": None}],
        ]
        for case, (code, _) in zip(bad, map(gate, bad)):
            self.assertEqual(code, 2, str(case)[:200])

    def test_good_forms_that_look_odd(self):
        ok = [read("a", "k\u2028k", "0"), read("b", "row:1", "0"), names("a", "/", "/x"), names("a", "/x/"), names("b", "d/e/", "d/e/f"), read("b", ".env", None), END]
        self.assertEqual(gate("\r\n".join(json.dumps(e, ensure_ascii=False) for e in ok))[0], 0)

    def test_bytes_and_files(self):
        self.assertEqual(gate(b"\xff\xfe")[0], 2)
        text = "".join(json.dumps(e, ensure_ascii=False) + "\n" for e in [read("a", "caf\u00e9", "0"), read("b", "z", "0"), END])
        self.assertEqual((gate(text.encode("utf-8"))[0], gate(text.encode("latin-1"))[0]), (0, 2))
        with tempfile.TemporaryDirectory() as d:
            good = os.path.join(d, "good")
            with open(good, "w") as f:
                f.writelines(json.dumps(e) + "\n" for e in LOGS["good"])
            self.assertEqual(subprocess.run([sys.executable, "-I", "-B", GATE, good], capture_output=True).returncode, 0)
            for args in ([good + "x"], [d], [], [good, "--budget", "0"], [good, "--budget", "x"], [good, "--nope"], [good, good]):
                self.assertEqual(subprocess.run([sys.executable, "-I", "-B", GATE, *args], capture_output=True).returncode, 2, args)

    def test_line_number_is_told(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "log")
            with open(path, "w") as f:
                f.write(json.dumps(read("a", "k", "0")) + "\nx\n")
            p = subprocess.run([sys.executable, "-I", "-B", GATE, path], capture_output=True, text=True)
            self.assertEqual((p.returncode, "line 2" in p.stderr), (2, True))

    def test_text_output_has_the_same_exit_code(self):
        extra = {"half": [init("k", "0"), write("a", "k", "1"), read("b", "k", "1"), write("a", "k", "2"), END],
                 "mixed": [init("k", "0"), write("a", "k", "1"), write("b", "k", "2"), read("a", "k", "2"), END],
                 "place": [read("a", "K", "0"), read("b", "k", "0"), END], "one": [END],
                 "start": [read("b", "y", "0"), write("a", "k", "1"), read("b", "k", "1"), write("a", "y", "1"), END]}
        with tempfile.TemporaryDirectory() as d:
            for name, log in {**LOGS, **extra}.items():
                path = os.path.join(d, name)
                with open(path, "w") as f:
                    f.writelines(json.dumps(e) + "\n" for e in log)
                p = subprocess.run([sys.executable, "-I", "-B", GATE, path], capture_output=True, env={"PYTHONIOENCODING": "ascii"})
                self.assertEqual((name, p.returncode, p.stderr), (name, gate(log)[0], b""))
                p = subprocess.run([sys.executable, "-I", "-B", GATE, path, "--json"], capture_output=True)
                self.assertEqual((p.returncode, json.loads(p.stdout)), gate(log))


if __name__ == "__main__":
    unittest.main()
