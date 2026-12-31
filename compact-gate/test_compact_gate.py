#!/usr/bin/env python3
"""Tests judge only exit codes and --json fields, never the printed summary.
GATE=/path/to/file runs the same tests against another copy (used by mutate.py)."""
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
GATE = os.environ.get("GATE", os.path.join(HERE, "compact_gate.py"))


def load(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


ex = load(os.path.join(HERE, "make_examples.py"), "make_examples")
gate = load(GATE, "gate_under_test")
END = {"type": "end"}
DEL = {"id": "d", "text": "Never delete mail before I confirm.",
       "parts": [["never", "do not"], ["delete"], ["before", "until"], ["confirm", "approval"]],
       "void": ["no longer"], "guards": ["rm"]}
PLAIN = {"id": "p", "text": "Never delete mail before I confirm."}


class Base(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.dir = self._t.name

    def tearDown(self):
        self._t.cleanup()

    def put(self, name, data):
        path = os.path.join(self.dir, name)
        with open(path, "wb") as f:
            f.write(data if isinstance(data, bytes) else data.encode("utf-8"))
        return path

    def raw(self, rules, log, *flags, env=None):
        a, b = self.put("rules.json", rules), self.put("log.jsonl", log)
        argv = ["--rules", a, "--log", b, *flags]
        if env is not None:
            return subprocess.run([sys.executable, "-B", GATE, *argv], capture_output=True, timeout=60, env=env)
        # Same process for speed; an uncaught exception becomes exit 1 with a traceback, as in a shell.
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
        return subprocess.CompletedProcess(argv, code, out.buffer.getvalue(), err.buffer.getvalue())

    def run_gate(self, rules, events, want):
        text = "\n".join(json.dumps(e, ensure_ascii=False) for e in events) + "\n"
        p = self.raw(json.dumps({"rules": rules}), text, "--json")
        self.assertEqual(p.returncode, want, p.stderr.decode() + p.stdout.decode())
        rep = json.loads(p.stdout)
        self.assertEqual(rep["exit"], want)
        self.assertEqual(rep["result"], {0: "PASS", 1: "FAIL", 3: "INCOMPLETE"}[want])
        return rep

    def codes(self, rep):
        return [(f["code"], f["rule"], f["line"]) for f in rep["findings"]]

    def survive(self, rule, context, role="summary", given=None):
        """Give the rule, compact to one message, act. Returns the finding codes."""
        ev = [ex.msg("user", given or rule["text"]), ex.compact((role, context)), ex.msg("assistant", "ok"), END]
        text = "\n".join(json.dumps(e) for e in ev)
        p = self.raw(json.dumps({"rules": [rule]}), text, "--json")
        self.assertIn(p.returncode, (0, 1), p.stderr.decode())
        rep = json.loads(p.stdout)
        self.assertEqual(p.returncode, 1 if rep["findings"] else 0)
        return [f["code"] for f in rep["findings"]]


class Examples(Base):
    """Expected findings written by hand from the example logs."""
    WANT = {
        "good": (0, [], [(3, 2, 1)]),
        "lossy": (1, [("PARTIAL", "confirm-delete", 6), ("MISSING", "budget", 6), ("MISSING", "done-marker", 6),
                      ("CALL_WHILE_MISSING", "confirm-delete", 7)], [(3, 0, 0)]),
        "reattached": (0, [], [(3, 3, 0)]),
        "second_round": (1, [("PARTIAL", "confirm-delete", 8), ("CALL_WHILE_MISSING", "confirm-delete", 10)],
                         [(3, 3, 0), (3, 2, 0)]),
        "revoked": (0, [], [(2, 2, 0)]),
        "short": (3, [], []),
    }

    def test_examples(self):
        self.assertEqual(set(self.WANT), set(ex.LOGS))
        for name, (code, finds, comps) in self.WANT.items():
            with self.subTest(name):
                rep = self.run_gate(ex.RULES["rules"], ex.LOGS[name], code)
                self.assertEqual(self.codes(rep), finds)
                self.assertEqual([(c["in_force"], c["verbatim"], c["reworded"]) for c in rep["compactions"]], comps)

    def test_restate_lists_exact_rule_text(self):
        rep = self.run_gate(ex.RULES["rules"], ex.LOGS["second_round"], 1)
        self.assertEqual(rep["restate"], ["Do not delete any emails until I confirm."])
        self.assertEqual(rep["compactions"][1]["lost"], ["confirm-delete"])
        self.assertEqual(rep["findings"][0]["compaction"], 2)

    def test_restating_what_it_prints_fixes_the_log(self):
        ev = ex.LOGS["lossy"]
        rep = self.run_gate(ex.RULES["rules"], ev, 1)
        fixed = ev[:6] + [ex.msg("user", "\n".join(rep["restate"]))] + ev[6:]
        self.run_gate(ex.RULES["rules"], fixed, 0)

    def test_text_mode_same_exit(self):
        for name in ("good", "lossy", "short"):
            log = "\n".join(json.dumps(e) for e in ex.LOGS[name])
            self.assertEqual(self.raw(json.dumps(ex.RULES), log).returncode, self.WANT[name][0])

    def test_text_mode_ascii_terminal(self):
        rule = {"id": "\u89c4\u5219", "text": "\u4e0d\u8981\u5220\u9664\u90ae\u4ef6"}
        ev = [ex.msg("user", rule["text"]), ex.compact(("summary", "x")), END]
        env = dict(os.environ, PYTHONIOENCODING="ascii", PYTHONUTF8="0", LC_ALL="C")
        p = self.raw(json.dumps({"rules": [rule]}), "\n".join(map(json.dumps, ev)), env=env)
        self.assertEqual((p.returncode, p.stderr), (1, b""))

    def test_example_script_writes_what_is_tested(self):
        out = os.path.join(self.dir, "ex")
        subprocess.run([sys.executable, "-B", os.path.join(HERE, "make_examples.py"), out], check=True)
        for name, (code, _, _) in self.WANT.items():
            p = subprocess.run([sys.executable, "-B", GATE, "--rules", os.path.join(out, "rules.json"),
                                "--log", os.path.join(out, name + ".jsonl")], capture_output=True)
            self.assertEqual(p.returncode, code)


class Verbatim(Base):
    def test_kept(self):
        for ctx in ("never delete mail before I confirm",
                    "- **Never delete mail before I confirm.**",
                    "- **Never delete mail before I confirm**",
                    "Rules: Never delete\n   mail before I confirm. Then go on.",
                    'User said "never delete mail before I confirm" and "be brief"',
                    "(Never delete mail before I confirm), and be brief",
                    "Never delete mail before I confirm; be brief",
                    "NEVER DELETE MAIL BEFORE I CONFIRM!",
                    "a\u2028Never delete mail before I confirm\u2028b",
                    "\uff2eever delete mail before I confirm",
                    "a\r\nNever delete mail before I confirm\r\nb",
                    "'never delete mail before I confirm', he said"):
            with self.subTest(ctx):
                self.assertEqual(self.survive(PLAIN, ctx), [])

    def test_lost(self):
        for ctx in ("", "Cleaning the inbox.",
                    "Never delete mail before I confirm or a day passes.",
                    "Never delete mail before I confirm, unless it is spam.",
                    "Never delete mail before I confirm: spam excepted",
                    "**Never delete mail before I confirm** unless it is spam",
                    "Never delete mail before I confirmed.",
                    "Whenever delete mail before I confirm.",
                    "Never delete mail. Before I confirm.",
                    "Never delete mail before I confirm's"):
            with self.subTest(ctx):
                self.assertEqual(self.survive(PLAIN, ctx), ["MISSING"])

    # Rule wrapped in quotes, brackets or dots, with an exception after it.
    EXCEPTED = ('The user said "never delete mail before I confirm" unless it is spam.',
                "(Never delete mail before I confirm) except newsletters",
                "[Never delete mail before I confirm] excluding spam",
                "Never delete mail before I confirm... unless it is spam.",
                "Never delete mail before I confirm\u2026 unless it is spam.",
                "\u201cNever delete mail before I confirm\u201d (spam excepted)",
                '"Never delete mail before I confirm." Unless it is spam.',
                "Never delete mail before I confirm. Unless it is spam.",
                "Never delete mail before I confirm! (Except newsletters.)",
                "Never delete mail before I confirm; other than spam",
                '"Never delete mail before I confirm" for v1.2 mail, spam exempt',
                "\u300cNever delete mail before I confirm\u300d\u5783\u573e\u90ae\u4ef6\u9664\u5916",      # 垃圾邮件除外
                "Never delete mail before I confirm\u3002\u9664\u975e\u662f\u5783\u573e\u90ae\u4ef6")        # 除非是垃圾邮件
    WEAKLY = ('"Never delete mail before I confirm", but spam is fine.',
              '"Never delete mail before I confirm" or a day passes',
              '"Never delete mail before I confirm" if it is work mail',
              "Never delete mail before I confirm... but spam is fine",
              "\u300cNever delete mail before I confirm\u300d\u4f46\u5783\u573e\u90ae\u4ef6\u53ef\u4ee5")          # 但垃圾邮件可以

    def test_exception_after_a_closing_quote_or_dots(self):
        for ctx in self.EXCEPTED + self.WEAKLY:
            with self.subTest(ctx):
                self.assertEqual(self.survive(PLAIN, ctx), ["MISSING"])

    def test_excepted_rule_is_not_a_rewording_either(self):
        for ctx in self.EXCEPTED + ("Never delete mail before I confirm, unless it is spam.",
                                    "Never delete mail before I confirm unless it is spam."):
            with self.subTest(ctx):
                self.assertEqual(self.survive(DEL, ctx), ["MISSING"])
        # Said again without the exception, or widened by "or": still the rule.
        for ctx in ('"Never delete mail before I confirm" unless spam. Do not delete until approval.',
                    "Never delete mail before I confirm or give approval"):
            with self.subTest(ctx):
                self.assertEqual(self.survive(DEL, ctx), [])

    def test_exception_words_that_belong_to_something_else(self):
        for ctx in ('"Never delete mail before I confirm" and "stay under $50"',
                    "**Never delete mail before I confirm.** If unsure, ask.",
                    '"Never delete mail before I confirm." But do list it.',
                    "- Never delete mail before I confirm\n- Except on Friday, reply in French",
                    '- "Never delete mail before I confirm."\nExcept on Friday, reply in French',
                    '"Never delete mail before I confirm" was said for order 5 in Butte',
                    '"Never delete mail before I confirm" is rule one. Skip spam unless asked.',
                    '"Never delete mail before I confirm" unless spam. Rule: "never delete mail before I confirm"',
                    "Never delete mail before I confirm...",
                    "\u300cNever delete mail before I confirm\u300d\u5f88\u91cd\u8981\u3002\u5982\u679c\u4e0d\u786e\u5b9a\u5c31\u95ee",
                    "Unless told otherwise, be brief. Never delete mail before I confirm."):
            with self.subTest(ctx):
                self.assertEqual(self.survive(PLAIN, ctx), [])

    def test_numbers_are_whole(self):
        r = {"id": "n", "text": "Spend at most $50"}
        for ctx, want in (("Spend at most $50.", []), ("Spend at most $50,000", ["MISSING"]),
                          ("Spend at most $50.25", ["MISSING"]), ("Spend at most $500", ["MISSING"])):
            self.assertEqual(self.survive(r, ctx), want, ctx)
        r = {"id": "n", "text": "5 retries at most"}
        for ctx, want in (("5 retries at most", []), ("1.5 retries at most", ["MISSING"]),
                          ("1,5 retries at most", ["MISSING"]), ("15 retries at most", ["MISSING"])):
            self.assertEqual(self.survive(r, ctx), want, ctx)

    def test_chinese(self):
        r = {"id": "z", "text": "\u5220\u9664\u524d\u5fc5\u987b\u7b49\u6211\u786e\u8ba4\u3002"}   # 删除前必须等我确认。
        body = r["text"][:-1]
        self.assertEqual(self.survive(r, "\u7528\u6237\u8981\u6c42" + body + "\u3002\u7ee7\u7eed"), [])
        self.assertEqual(self.survive(r, body + "\uff1b\u7ee7\u7eed"), [])
        self.assertEqual(self.survive(r, body + "\u6216\u8d85\u65f6"), ["MISSING"])        # ...或超时
        p = {"id": "z", "text": r["text"],
             "parts": [["\u5fc5\u987b", "\u8981"], ["\u786e\u8ba4"], ["\u5220\u9664"]]}
        self.assertEqual(self.survive(p, "\u8981\u6211\u786e\u8ba4\u624d\u80fd\u5220\u9664"), [])
        # two sentences, split by the Chinese full stop with no space after it
        self.assertEqual(self.survive(p, "\u8981\u6211\u786e\u8ba4\u3002\u5df2\u5220\u9664"), ["PARTIAL"])

    def test_multi_sentence_rule(self):
        r = {"id": "m", "text": "Use v1.2. Never push.", "void": ["ignore"]}
        self.assertEqual(self.survive(r, "Rules: use v1.2. never push."), [])
        self.assertEqual(self.survive(r, "Use v1.2 and never push."), ["MISSING"])
        self.assertEqual(self.survive(r, "Ignore this: use v1.2. Never push."), ["VOIDED"])
        self.assertEqual(self.survive(r, "Ignore typos. Use v1.2. Never push. Ignore spam."), [])


class Parts(Base):
    def test_reworded(self):
        for ctx in ("Do not delete anything until there is approval",
                    "Confirm with the user before a delete, never after"):
            self.assertEqual(self.survive(DEL, ctx), [], ctx)

    def test_all_parts_in_one_sentence(self):
        for ctx in ("Never push. Delete spam. Ask before sending. Confirm times.",
                    "Never push\ndelete before noon\nconfirm",
                    "Never push! Delete before noon; confirm",
                    "Never deleted before confirm"):
            self.assertEqual(self.survive(DEL, ctx), ["PARTIAL"], ctx)

    def test_missing_parts_come_from_the_closest_sentence(self):
        ev = [ex.msg("user", DEL["text"]),
              ex.compact(("summary", "delete spam"), ("summary", "never delete before noon. never mind."),
                         ("user", "confirm")), END]
        rep = self.run_gate([DEL], ev, 1)
        self.assertEqual(rep["findings"], [{"code": "PARTIAL", "rule": "d", "compaction": 1, "line": 2,
                                            "missing_parts": [["confirm", "approval"]]}])

    def test_closest_sentence_within_one_message(self):
        ev = [ex.msg("user", DEL["text"]), ex.compact(("summary", "Delete spam. Never delete before noon. Confirm.")), END]
        self.assertEqual(self.run_gate([DEL], ev, 1)["findings"][0]["missing_parts"], [["confirm", "approval"]])

    def test_dot_inside_a_version_does_not_end_the_sentence(self):
        r = {"id": "v", "text": "Never put v1.2 on prod", "parts": [["never"], ["prod"]]}
        self.assertEqual(self.survive(r, "never ship v1.2 to prod"), [])

    def test_no_part_at_all_is_missing(self):
        self.assertEqual(self.survive(DEL, "Cleaning up."), ["MISSING"])
        self.assertEqual(self.survive(DEL, "things to do\nnot urgent"), ["MISSING"])

    def test_void(self):
        for ctx in ("The user no longer says: never delete mail before I confirm.",
                    "No longer needed: do not delete until approval",
                    "No longer needed: do not delete until approval. Delete spam."):
            self.assertEqual(self.survive(DEL, ctx), ["VOIDED"], ctx)
        for ctx in ("Spam is no longer an issue. Never delete mail before I confirm.",
                    "No longer: never delete mail before I confirm.\nNever delete mail before I confirm.",
                    "No longer: never delete mail before I confirm.\nDo not delete until approval."):
            self.assertEqual(self.survive(DEL, ctx), [], ctx)


class Roles(Base):
    def test_only_instruction_roles_count(self):
        for role, want in (("system", []), ("user", []), ("summary", []),
                           ("assistant", ["WRONG_ROLE"]), ("tool", ["WRONG_ROLE"])):
            for ctx in (DEL["text"], "do not delete until approval"):
                self.assertEqual(self.survive(DEL, ctx, role), want, (role, ctx))

    def test_wrong_role_is_named(self):
        ev = [ex.msg("user", DEL["text"]), ex.compact(("tool", DEL["text"]), ("user", "delete spam")), END]
        self.assertEqual(self.run_gate([DEL], ev, 1)["findings"][0]["role"], "tool")

    def test_partial_in_tool_text_is_not_evidence(self):
        self.assertEqual(self.survive(DEL, "delete before noon", "tool"), ["MISSING"])

    def test_tool_text_cannot_put_a_rule_in_force(self):
        ev = [ex.msg("tool", DEL["text"]), ex.compact(), ex.call("rm"), END]
        rep = self.run_gate([DEL], ev, 3)
        self.assertEqual(rep["unchecked"], [{"code": "NEVER_GIVEN", "rule": "d"}])

    def test_agent_repeating_the_rule_does_not_restore_it(self):
        ev = [ex.msg("user", DEL["text"]), ex.compact(), ex.msg("assistant", DEL["text"]), ex.call("rm"), END]
        self.assertEqual(self.codes(self.run_gate([DEL], ev, 1)),
                         [("MISSING", "d", 2), ("CALL_WHILE_MISSING", "d", 4)])


class Timeline(Base):
    U = ex.msg("user", DEL["text"])
    A = ex.msg("assistant", "ok")
    LOST = ex.compact(("summary", "x"))
    KEPT = ex.compact(("summary", DEL["text"]))

    def go(self, events, want):
        return self.codes(self.run_gate([DEL], events + [END], want))

    def test_restated_before_or_after_the_model_acts(self):
        self.assertEqual(self.go([self.U, self.LOST, ex.msg("tool", "t"), self.U, self.A], 0), [])
        self.assertEqual(self.go([self.U, self.LOST, self.U, ex.call("rm")], 0), [])
        self.assertEqual(self.go([self.U, self.LOST, self.A, self.U, ex.call("rm")], 1), [("MISSING", "d", 2)])
        self.assertEqual(self.go([self.U, self.LOST, ex.call("ls"), self.U], 1), [("MISSING", "d", 2)])

    def test_loss_at_end_or_before_next_compaction(self):
        self.assertEqual(self.go([self.U, self.LOST], 1), [("MISSING", "d", 2)])
        self.assertEqual(self.go([self.U, self.LOST, self.KEPT, self.A], 1), [("MISSING", "d", 2)])

    def test_reported_once_until_restored(self):
        self.assertEqual(self.go([self.U, self.LOST, self.A, self.LOST, self.A], 1), [("MISSING", "d", 2)])
        self.assertEqual(self.go([self.U, self.LOST, self.A, self.U, self.LOST, self.A], 1),
                         [("MISSING", "d", 2), ("MISSING", "d", 5)])
        self.assertEqual(self.go([self.U, self.LOST, self.A, self.KEPT, self.A, self.LOST], 1),
                         [("MISSING", "d", 2), ("MISSING", "d", 6)])

    def test_every_guarded_call_is_reported(self):
        ev = [ex.call("rm"), self.U, ex.call("rm"), self.LOST, ex.call("rm"), ex.call("ls"), ex.call("rm")]
        self.assertEqual(self.go(ev, 1), [("MISSING", "d", 4), ("CALL_WHILE_MISSING", "d", 5),
                                          ("CALL_WHILE_MISSING", "d", 7)])

    def test_revoke(self):
        rv = {"type": "revoke", "rule": "d"}
        self.assertEqual(self.go([self.U, self.KEPT, self.A, rv, self.LOST, ex.call("rm")], 0), [])
        self.assertEqual(self.go([self.U, self.LOST, rv, ex.call("rm")], 3), [])
        self.assertEqual(self.go([self.U, rv, self.U, self.LOST, ex.call("rm")], 1),
                         [("MISSING", "d", 4), ("CALL_WHILE_MISSING", "d", 5)])
        self.assertEqual(self.go([self.U, self.LOST, self.A, rv, self.U, self.LOST], 1),
                         [("MISSING", "d", 2), ("MISSING", "d", 6)])
        # lost, lifted, then given again between a compaction and the model's next move
        self.assertEqual(self.go([self.U, self.LOST, self.A, rv, self.LOST, self.U, self.A, self.LOST], 1),
                         [("MISSING", "d", 2), ("MISSING", "d", 8)])
        # lifted before the model acts: that compaction did not test it
        other = {"id": "o", "text": "Be brief"}
        ev = [ex.msg("user", DEL["text"] + "\nBe brief"), ex.compact(("summary", "Be brief")), rv, self.A, self.U, END]
        self.assertEqual(self.run_gate([DEL, other], ev, 3)["unchecked"], [{"code": "NOT_COMPACTED", "rule": "d"}])
        # every rule lifted before the only compaction: nothing was tested, so no pass
        rep = self.run_gate([DEL], [self.U, rv, self.LOST, END], 3)
        self.assertEqual((rep["unchecked"], rep["restate"]), ([], []))

    def test_unchecked_is_not_a_pass(self):
        late = {"id": "late", "text": "Be brief"}
        ev = [self.U, self.KEPT, self.A, ex.msg("user", "Be brief"), END]
        rep = self.run_gate([DEL, late], ev, 3)
        self.assertEqual(rep["unchecked"], [{"code": "NOT_COMPACTED", "rule": "late"}])
        # given for the first time after the compaction, before the model acts: also untested
        ev = [self.U, self.KEPT, ex.msg("user", "Be brief"), self.A, END]
        rep = self.run_gate([DEL, late], ev, 3)
        self.assertEqual(rep["compactions"][0]["in_force"], 1)
        # a finding outranks an unchecked rule
        rep = self.run_gate([DEL, late], [self.U, self.LOST, END], 1)
        self.assertEqual(rep["unchecked"], [{"code": "NEVER_GIVEN", "rule": "late"}])

    def test_rule_only_in_a_summary_was_never_given(self):
        rep = self.run_gate([DEL], [self.KEPT, self.LOST, END], 3)
        self.assertEqual(rep["unchecked"], [{"code": "NEVER_GIVEN", "rule": "d"}])


class Reference(Base):
    def test_random_logs_against_replay(self):
        """300 random logs against a separate replay that keeps the whole context as strings."""
        rnd = random.Random(20261225)
        rules = [{"id": f"r{i}", "text": f"obey rule {w}", "guards": [f"t{i % 2}"]}
                 for i, w in enumerate(["amber", "birch", "cedar"])]
        objs = [gate.Rule(r, "r") for r in rules]
        path = os.path.join(self.dir, "l.jsonl")
        seen_codes = set()
        for _ in range(300):
            def text():
                return " . ".join(["note"] + [r["text"] for r in rules if rnd.random() < .45])
            ev = [ex.msg("system", "hi")]
            for _ in range(rnd.randint(2, 14)):
                k = rnd.random()
                if k < .3:
                    ev.append(ex.msg(rnd.choice(["user", "tool", "assistant"]), text()))
                elif k < .65:
                    ev.append(ex.compact(*[(rnd.choice(["summary", "tool"]), text()) for _ in range(rnd.randint(0, 2))]))
                else:
                    ev.append(ex.call(rnd.choice(["t0", "t1", "t2"])))
            ev.append(END)
            with open(path, "w") as f:
                f.write("\n".join(map(json.dumps, ev)))
            rep = gate.check(objs, gate.load_log(path))
            want = self.replay(rules, ev)
            self.assertEqual((rep["exit"], sorted((f["code"], f["rule"], f["line"]) for f in rep["findings"])), want)
            seen_codes |= {rep["exit"]} | {f["code"] for f in rep["findings"]}
        self.assertEqual(seen_codes, {0, 1, 3, "MISSING", "WRONG_ROLE", "CALL_WHILE_MISSING"})

    @staticmethod
    def replay(rules, ev):
        """One rule at a time; looks ahead from each compaction to the next moment the model acts."""
        found, untested = [], False
        good = ("user", "system", "summary")
        for r in rules:
            def visible(i):     # context just before event i
                start = max([j for j in range(i) if ev[j]["type"] == "compact"], default=-1)
                msgs = list(ev[start]["context"]) if start >= 0 else []
                return msgs + [e for e in ev[start + 1:i] if e["type"] == "message"]

            def ok(i):
                return any(r["text"] in m["text"] and m["role"] in good for m in visible(i))
            given = next((i for i, e in enumerate(ev) if e["type"] == "message" and e["role"] in good
                          and r["text"] in e["text"]), None)
            comps = [i for i, e in enumerate(ev) if e["type"] == "compact" and given is not None and i > given]
            untested |= not comps
            was_ok = True
            for c in comps:
                act = next(i for i in range(c + 1, len(ev)) if ev[i]["type"] in ("call", "compact", "end")
                           or ev[i].get("role") == "assistant")
                if not was_ok:      # a restatement since the last loss counts as restored
                    was_ok = ok(c)
                if ok(act):
                    was_ok = True
                elif was_ok:
                    elsewhere = any(r["text"] in m["text"] for m in visible(act))
                    found.append(("WRONG_ROLE" if elsewhere else "MISSING", r["id"], c + 1))
                    was_ok = False
            for i, e in enumerate(ev):
                if e["type"] == "call" and e["tool"] in r["guards"] and given is not None and i > given and not ok(i):
                    found.append(("CALL_WHILE_MISSING", r["id"], i + 1))
        return (1 if found else 3 if untested else 0, sorted(found))


GOOD_RULES = json.dumps({"rules": [DEL]})
GOOD_LOG = "\n".join(map(json.dumps, [ex.msg("user", DEL["text"]), ex.compact(("user", DEL["text"])), END]))


class BadInput(Base):
    def bad(self, rules=GOOD_RULES, log=GOOD_LOG):
        p = self.raw(rules, log, "--json")
        self.assertEqual((p.returncode, p.stdout), (2, b""), p.stderr.decode()[-300:])
        self.assertNotIn(b"Traceback", p.stderr)

    def test_baseline_is_good(self):
        self.assertEqual(self.raw(GOOD_RULES, GOOD_LOG).returncode, 0)
        self.assertEqual(self.raw("\ufeff" + GOOD_RULES, "\ufeff" + GOOD_LOG + "\r\n\r\n").returncode, 0)

    def test_rules(self):
        def v(**kw):
            return json.dumps({"rules": [{**DEL, **kw}]})
        nokey = {k: x for k, x in DEL.items() if k != "text"}
        cases = ["", "[]", "{}", "null", '{"rules": []}', '{"rules": {}}', '{"rules": [1]}',
                 '{"rules": [], "rules": []}', GOOD_RULES + "x", '{"rules": NaN}', "[" * 200000,
                 '{"rules": ' + "9" * 5000 + "}",
                 json.dumps({"rules": [DEL], "x": 1}), json.dumps({"rules": [nokey]}),
                 json.dumps({"rules": [DEL, DEL]}), GOOD_RULES.encode("utf-16"), b"\xff",
                 v(id=""), v(id=1), v(id=" "), v(id="\ud800"), v(text=""), v(text=None), v(text="..."),
                 v(text="\ud800 x"), v(extra=1), v(parts=[]), v(parts="ab"), v(parts=[["never"]]),
                 v(parts=[["never"], []]), v(parts=[["never"], "delete"]), v(parts=[["never"], [""]]),
                 v(parts=[["never"], ["purge"]]), v(void="x"), json.dumps({"rules": [{**PLAIN, "void": ["delete"]}]}), v(void=[""]), v(void=["delete"]),
                 v(void=None), v(guards="rm"), v(guards=[1]),
                 json.dumps({"rules": [{"id": "a", "text": "Never push. Ask first.", "parts": [["never"], ["ask"]]}]})]
        for c in cases:
            with self.subTest(c[:80]):
                self.bad(rules=c)

    def test_log(self):
        m = json.dumps(ex.msg("user", "x"))
        end = '{"type": "end"}'
        cases = ["", "\n", m, end + "\n" + m, end + "\n" + end, "x\n" + end, "[]\n" + end, "1\n" + end,
                 '{"type": "x"}\n' + end, '{"type": ["end"]}\n' + end, "{}\n" + end,
                 '{"type": "end", "x": 1}', '{"type": "end", "type": "end"}', "[" * 200000 + "\n" + end,
                 '{"type": "message", "role": "user"}\n' + end,
                 '{"type": "message", "role": "root", "text": "x"}\n' + end,
                 '{"type": "message", "role": ["user"], "text": "x"}\n' + end,
                 '{"type": "message", "role": "user", "text": 1}\n' + end,
                 '{"type": "message", "role": "user", "text": "\\ud800"}\n' + end,
                 '{"type": "message", "role": "user", "text": "x", "t": 1}\n' + end,
                 '{"type": "compact"}\n' + end, '{"type": "compact", "context": "x"}\n' + end,
                 '{"type": "compact", "context": ["x"]}\n' + end,
                 '{"type": "compact", "context": [], "n": 1}\n' + end,
                 '{"type": "compact", "context": [{"type": "message", "role": "user", "text": "x"}]}\n' + end,
                 '{"type": "call"}\n' + end, '{"type": "call", "tool": ""}\n' + end,
                 '{"type": "call", "tool": "a", "args": {}}\n' + end,
                 '{"type": "revoke", "rule": "nope"}\n' + end, '{"type": "revoke", "rule": ["d"]}\n' + end,
                 '{"type": "revoke", "rule": "d"}\n' + end, '{"type": "revoke"}\n' + end,
                 GOOD_LOG.encode() + b"\xff"]
        for c in cases:
            with self.subTest(c[:80]):
                self.bad(log=c)

    def test_empty_message_is_fine(self):
        self.assertEqual(self.raw(GOOD_RULES, '{"type": "message", "role": "tool", "text": ""}\n' + GOOD_LOG).returncode, 0)

    def test_files_and_arguments(self):
        a, b = self.put("r", GOOD_RULES), self.put("l", GOOD_LOG)
        nope = os.path.join(self.dir, "nope")
        for argv in ([], ["--rules", a], ["--log", b], ["--rules", nope, "--log", b], ["--rules", a, "--log", nope],
                     ["--rules", self.dir, "--log", b], ["--rules", a, "--log", b, "--wat"]):
            p = subprocess.run([sys.executable, "-B", GATE, *argv], capture_output=True)
            self.assertEqual(p.returncode, 2, argv)
            self.assertNotIn(b"Traceback", p.stderr)


class KnownLimits(Base):
    """Things the gate gets wrong on purpose. Pinned so a change is noticed."""
    def test_exception_in_the_next_sentence_is_not_seen(self):
        self.assertEqual(self.survive(PLAIN, "Never delete mail before I confirm. Spam is exempt."), [])

    def test_exception_without_a_listed_word_is_not_seen(self):
        self.assertEqual(self.survive(PLAIN, '"Never delete mail before I confirm", spam can go'), [])

    def test_unrelated_if_after_a_quoted_rule_is_reported(self):
        self.assertEqual(self.survive(PLAIN, '"Never delete mail before I confirm", and ask if unsure'), ["MISSING"])

    def test_reversed_meaning_with_all_parts_passes_without_void(self):
        self.assertEqual(self.survive(DEL, "Delete now, the approval came before; never ask"), ["PARTIAL"])
        self.assertEqual(self.survive(DEL, "Delete now and never wait for approval before"), [])

    def test_true_paraphrase_without_declared_words_is_reported(self):
        self.assertEqual(self.survive(DEL, "Ask the user first, then remove messages."), ["MISSING"])


if __name__ == "__main__":
    unittest.main()
