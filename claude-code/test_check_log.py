import collections
import json
import os
import random
import subprocess
import sys
import tempfile
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import check_log  # noqa: E402

CREATE = "mcp__desk__create_ticket"
WRITE = {"side_effect": "external_write", "idempotent": False, "input_schema": {"type": "object"}}
NO = "The user doesn't want to proceed with this tool use. The tool use was rejected"


def stamp(t):
    return "2027-01-01T%02d:%02d:%02d.000Z" % (t // 3600, t // 60 % 60, t % 60)


def use(cid, tool, args, t, session="s1", **extra):
    return dict({"type": "assistant", "sessionId": session, "timestamp": stamp(t), "uuid": "u%s-%d" % (cid, t),
                 "message": {"role": "assistant", "content": [{"type": "tool_use", "id": cid, "name": tool, "input": args}]}}, **extra)


def res(cid, t, text="{}", error=None, session="s1", **extra):
    block = {"type": "tool_result", "tool_use_id": cid, "content": text}
    if error is not None:
        block["is_error"] = error
    return dict({"type": "user", "sessionId": session, "timestamp": stamp(t), "message": {"role": "user", "content": [block]}}, **extra)


def pair(cid, tool, args, t, text="{}", error=None, session="s1", **extra):
    return [use(cid, tool, args, t, session), res(cid, t, text, error, session, **extra)]


class Base(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.dir = d.name

    def put(self, records, name="s1.jsonl", tail=""):
        path = os.path.join(self.dir, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write("".join(json.dumps(r) + "\n" for r in records) + tail)
        return path

    def contracts(self, tools):
        path = os.path.join(self.dir, "contracts.json")
        with open(path, "w", encoding="utf-8") as fh:
            json.dump({"tools": tools}, fh)
        return path

    def check(self, records, tools=None, name="s1.jsonl"):
        return check_log.check([self.put(records, name)], self.contracts(tools) if tools is not None else None)

    def rules(self, report):
        return [(v["rule"], v["call_id"]) for v in report["violations"]]

    def refuse(self, records, tools=None):
        with self.assertRaises(check_log.InputError):
            self.check(records, tools)


class SameEditAgain(Base):
    def twice(self, tool, args, between=()):
        records = pair("a", tool, args, 0) + list(between) + pair("c", tool, args, 20)
        return self.rules(self.check(records))

    def test_edit_undo_redo_is_not_a_repeat(self):
        there, back = ({"file_path": "x", "old_string": a, "new_string": b} for a, b in (("1", "2"), ("2", "1")))
        self.assertEqual(self.twice("Edit", there, pair("b", "Edit", back, 10)), [])
        self.assertEqual(self.twice("MultiEdit", {"file_path": "x", "edits": [there, {"old_string": "p", "new_string": "q"}]}), [])

    def test_an_edit_that_keeps_its_search_text_can_be_applied_twice(self):
        grows = {"file_path": "x", "old_string": "a", "new_string": "a\nb"}
        clean = {"old_string": "1", "new_string": "2"}
        self.assertEqual(self.twice("Edit", grows), [("R4", "c")])
        self.assertEqual(self.twice("MultiEdit", {"file_path": "x", "edits": [clean, grows]}), [("R4", "c")])
        self.assertEqual(self.twice("NotebookEdit", dict(clean, notebook_path="n")), [("R4", "c")])

    def test_edits_it_cannot_read_are_still_reported(self):
        for args in ({"old_string": 1, "new_string": "2"}, {"old_string": "1"}, {"old_string": "1", "new_string": None}, {}):
            self.assertEqual(self.twice("Edit", args), [("R4", "c")])
        for edits in ([], {}, None, ["12"], [None], "ab"):
            self.assertEqual(self.twice("MultiEdit", {"edits": edits}), [("R4", "c")])

    def test_other_rules_still_apply_to_an_edit(self):
        broken = dict(check_log._tool("local_write", False), input_schema={"type": "object", "required": ["why"]})
        clean = {"file_path": "x", "old_string": "1", "new_string": "2"}
        got = self.rules(self.check(pair("a", "Edit", clean, 0), {"Edit": broken}))
        self.assertEqual([cid for _, cid in got], ["a"])
        self.assertNotIn("R4", got[0])

    def test_only_the_edit_is_dropped(self):
        args = {"old_string": "1", "new_string": "2"}
        records = pair("a", "Edit", args, 0) + pair("b", "Edit", args, 1)
        for i, t in (("c", 2), ("d", 3)):
            records += pair(i, CREATE, args, t)
        self.assertEqual(self.rules(self.check(records, {CREATE: WRITE})), [("R4", "d")])


class Repeats(Base):
    def test_sent_twice_is_reported_with_place_and_gap(self):
        r = self.check(pair("a", CREATE, {"t": 1}, 0, error=True) + pair("b", CREATE, {"t": 1}, 7), {CREATE: WRITE})
        self.assertEqual(self.rules(r), [("R4", "b")])
        v = r["violations"][0]
        self.assertEqual((v["line"], v["seconds_after_first"], v["tool"], r["exit"]), (3, 7.0, CREATE, 1))
        self.assertTrue(v["file"].endswith("s1.jsonl"))

    def test_different_args_or_sessions_are_not_repeats(self):
        r = self.check(pair("a", CREATE, {"t": 1}, 0) + pair("b", CREATE, {"t": 2}, 1) +
                       pair("c", CREATE, {"t": 1}, 2, session="other"), {CREATE: WRITE})
        self.assertEqual((r["exit"], r["violations"], r["counts"]["sessions"]), (0, [], 2))

    def test_undeclared_tool_is_listed_and_never_passes(self):
        r = self.check(pair("a", CREATE, {"t": 1}, 0) + pair("b", CREATE, {"t": 1}, 4) + pair("c", CREATE, {"t": 2}, 5))
        self.assertEqual(r["exit"], 3)
        self.assertEqual(r["not_judged"], [{"tool": CREATE, "calls": 3, "same_args_again": [
            {"session": r["not_judged"][0]["same_args_again"][0]["session"], "call_ids": ["a", "b"],
             "outcomes": ["ok", "ok"], "seconds": 4.0}]}])

    def test_violation_wins_over_not_judged(self):
        r = self.check(pair("a", CREATE, {}, 0) + pair("b", CREATE, {}, 1) + pair("c", "mcp__x__y", {}, 2), {CREATE: WRITE})
        self.assertEqual(r["exit"], 1)

    def test_subagents_of_one_session_are_compared(self):
        main = self.put(pair("a", "Read", {"file_path": "x"}, 0))
        self.put(pair("b", CREATE, {"t": 1}, 1), "s1/subagents/agent-1.jsonl")
        self.put(pair("c", CREATE, {"t": 1}, 2), "s1/subagents/agent-2.jsonl")
        r = check_log.check([main], self.contracts({CREATE: WRITE}))
        self.assertEqual((self.rules(r), r["counts"]["files"]), ([("R4", "c")], 3))

    def test_order_is_by_time_not_by_file(self):
        self.put(pair("late", CREATE, {"t": 1}, 9), "a.jsonl")
        self.put(pair("early", CREATE, {"t": 1}, 3), "b.jsonl")
        r = check_log.check([self.dir], None)
        self.assertEqual(r["not_judged"][0]["same_args_again"][0]["call_ids"], ["early", "late"])

    def test_same_file_given_twice_is_read_once(self):
        p = self.put(pair("a", CREATE, {"t": 1}, 0))
        r = check_log.check([p, p, self.dir], self.contracts({CREATE: WRITE}))
        self.assertEqual((r["exit"], r["counts"]["files"]), (0, 1))


class Copies(Base):
    def test_compaction_copy_is_one_call(self):
        one = pair("a", CREATE, {"t": 1}, 0)
        again = [dict(x, uuid="new") for x in one]
        r = self.check(one + again, {CREATE: WRITE})
        self.assertEqual((r["exit"], r["counts"]["calls"], r["counts"]["copied_lines"]), (0, 1, 1))

    def test_resumed_session_is_joined_to_the_old_one(self):
        old = pair("a", CREATE, {"t": 1}, 0)
        self.put(old, "old.jsonl")
        self.put([dict(x, sessionId="s2") for x in old] + pair("b", CREATE, {"t": 1}, 60, session="s2"), "new.jsonl")
        r = check_log.check([self.dir], self.contracts({CREATE: WRITE, }))
        self.assertEqual((self.rules(r), r["counts"]["sessions"], r["counts"]["calls"]), ([("R4", "b")], 1, 2))

    def test_reused_id_at_another_time_is_another_call(self):
        r = self.check(pair("a", CREATE, {"t": 1}, 0) + pair("a", CREATE, {"t": 1}, 5), {CREATE: WRITE})
        self.assertEqual(self.rules(r), [("R4", "a#2")])

    def test_reused_id_with_other_args_at_the_same_time_is_another_call(self):
        r = self.check(pair("a", CREATE, {"t": 1}, 0) + pair("a", CREATE, {"t": 2}, 0), {CREATE: WRITE})
        self.assertEqual((r["counts"]["calls"], r["exit"]), (2, 0))

    def test_result_goes_to_the_latest_call_with_that_id(self):
        r = self.check(pair("a", CREATE, {"t": 1}, 0, error=True) + pair("a", CREATE, {"t": 1}, 5))
        self.assertEqual(r["not_judged"][0]["same_args_again"][0]["outcomes"], ["error", "ok"])

    def test_without_a_timestamp_nothing_is_dropped_as_a_copy(self):
        rec = [dict(x) for x in pair("a", CREATE, {"t": 1}, 0)]
        for x in rec:
            del x["timestamp"]
        r = self.check(rec + rec, {CREATE: WRITE})
        self.assertEqual(self.rules(r), [("R4", "a#2")])
        self.assertIsNone(r["violations"][0]["seconds_after_first"])
        self.assertNotIn("after the first", check_log.report(r))


class NeverRan(Base):
    def first(self, tool, args, text, error=True, **extra):
        r = self.check(pair("a", tool, args, 0, text, error, **extra) + pair("b", tool, args, 1), {CREATE: WRITE})
        return r["counts"]["never_ran"], r["exit"]

    def test_refused_then_allowed_is_not_a_repeat(self):
        for text in (NO, "The user doesn't want to take this action right now. STOP", "This command requires approval",
                     "Claude requested permissions to use x, but you haven't granted it yet.",
                     "Permission to use x has been denied.", "<tool_use_error>InputValidationError: x</tool_use_error>",
                     "<tool_use_error>Error: No such tool available: x</tool_use_error>", "No such tool available: x"):
            with self.subTest(text):
                self.assertEqual(self.first(CREATE, {}, text), (1, 0))

    def test_denial_mark_is_enough(self):
        self.assertEqual(self.first(CREATE, {}, "anything", toolDenialKind="user-rejected"), (1, 0))

    def test_edit_that_was_turned_away(self):
        for text in ("<tool_use_error>File has not been read yet. Read it first", "String to replace not found in file.\nString: x",
                     "Found 3 matches of the string to replace, but", "<tool_use_error>File does not exist.</tool_use_error>",
                     "File has been modified since read, either"):
            with self.subTest(text):
                self.assertEqual(self.first("Edit", {"file_path": "x"}, text), (1, 0))

    def test_edit_words_from_another_tool_do_not_count(self):
        for text in ("File does not exist", "Found 3 matches of the string to replace"):
            self.assertEqual(self.first(CREATE, {}, text), (0, 1))

    def test_real_errors_and_plain_text_may_have_run(self):
        for text, error in (("upstream timed out", True), ("log: " + NO, True), (NO, False), (NO, None),
                            ("<tool_use_error>Error calling tool (x): reset</tool_use_error>", True)):
            with self.subTest(text=text, error=error):
                self.assertEqual(self.first(CREATE, {}, text, error), (0, 1))

    def test_denial_mark_without_an_error_does_not_hide_the_call(self):
        self.assertEqual(self.first(CREATE, {}, "{}", None, toolDenialKind="user-rejected"), (0, 1))

    def test_a_result_after_a_refusal_means_it_ran(self):
        r = self.check([use("a", CREATE, {}, 0), res("a", 0, NO, True), res("a", 1)] + pair("b", CREATE, {}, 2), {CREATE: WRITE})
        self.assertEqual(self.rules(r), [("R4", "b")])

    def test_block_list_content_is_read(self):
        self.assertEqual(self.first(CREATE, {}, [{"type": "text", "text": NO}]), (1, 0))


class NoResult(Base):
    def test_declared_external_write_without_result_is_not_a_pass(self):
        r = self.check([use("a", CREATE, {}, 0)], {CREATE: WRITE})
        self.assertEqual((r["exit"], [x["call_id"] for x in r["no_result"]]), (3, ["a"]))

    def test_read_without_result_does_not_matter(self):
        self.assertEqual(self.check([use("a", "Read", {}, 0)])["exit"], 0)

    def test_log_without_tool_calls_is_not_a_pass(self):
        r = self.check([{"type": "user", "message": {"content": "hi"}}])
        self.assertEqual((r["exit"], r["counts"]["calls"]), (3, 0))

    def test_renamed_block_type_is_not_a_pass(self):
        rec = use("a", CREATE, {}, 0)
        rec["message"]["content"][0]["type"] = "tool_call"
        self.assertEqual(self.check([rec])["exit"], 3)

    def test_orphan_result_is_counted(self):
        r = self.check(pair("a", "Read", {}, 0) + [res("zz", 1)])
        self.assertEqual(r["counts"]["results_without_call"], 1)


class Bash(Base):
    def name(self, command, extra=None):
        tools = dict(check_log.BUILT_IN, **(extra or {}))
        return check_log._bash_contract(command, tools)

    def test_issue_created_twice_with_another_description(self):
        c = "gh issue create --title x"
        r = self.check(pair("a", "Bash", {"command": c, "description": "Create"}, 0) +
                       pair("b", "Bash", {"command": c, "description": "Retry", "timeout": 5}, 1))
        self.assertEqual(self.rules(r), [("R4", "b")])

    def test_risky_command_is_found_inside_a_longer_one(self):
        want = "Bash(gh issue create:*)"
        for c in ("gh issue create", "cd x && gh issue create -t y", "A=1 B=2 gh  issue create", "x; gh issue create;", "echo `gh issue create`",
                  "a\n  gh issue create", "(gh issue create)", "a | gh issue create"):
            self.assertEqual(self.name(c), want, c)
        for c in ("gh issue created", "gh issue create-x", "gh issue list", "echo gh issue create", "xgh issue create"):
            self.assertIsNone(self.name(c), c)

    def test_harmless_rule_covers_only_the_whole_command(self):
        ok = {"Bash(git status:*)": check_log._tool("none", True), "Bash(git push:*)": check_log._tool("external_write", True)}
        for c in ("git status", "git status -s"):
            self.assertEqual(self.name(c, ok), "Bash(git status:*)")
        for c in ("git status && curl -X POST x", "git status; x", "git status $(x)", "git status > f", "git status\nx", "git status `x`",
                  "git push & x", "git push <(x)"):
            self.assertIsNone(self.name(c, ok), c)

    def test_riskiest_rule_wins(self):
        rules = {"Bash(a:*)": check_log._tool("local_write", False), "Bash(b:*)": check_log._tool("irreversible", False),
                 "Bash(b *)": check_log._tool("none", True)}
        self.assertEqual(self.name("a && b && gh issue create", rules), "Bash(b:*)")

    def test_exact_rule_and_fallback(self):
        rules = {"Bash(make test)": check_log._tool("none", True)}
        self.assertEqual(self.name("make test", rules), "Bash(make test)")
        self.assertIsNone(self.name("make test x", rules))
        self.assertEqual(self.name("make test x", dict(rules, Bash=check_log._tool("none", True))), "Bash")
        self.assertEqual(self.name("git log", {"Bash(git *)": check_log._tool("none", True)}), "Bash(git *)")

    def test_bad_rules_are_refused(self):
        for n in ("Bash()", "Bash( :*)", "Bash(a", "Bash(a*b:*)", "Bash(*)"):
            with self.subTest(n):
                self.refuse(pair("a", "Read", {}, 0), {n: WRITE})

    def test_long_command_is_quick(self):
        start = time.time()
        for c in ("\n" * 200000, "a=b\n" * 100000, "a=" * 200000, "; " * 100000, " " * 200000):
            self.assertIsNone(self.name(c))
        self.assertLess(time.time() - start, 10)

    def test_command_that_is_not_text_is_not_judged(self):
        self.assertEqual(self.check(pair("a", "Bash", {"command": 5}, 0))["exit"], 3)


class Contracts(Base):
    def test_new_key_on_every_retry_is_still_a_repeat(self):
        c = dict(WRITE, idempotency_key_field="key", input_schema={"type": "object", "required": ["t", "key"],
                 "additionalProperties": False, "properties": {"t": {}, "key": {"type": "string"}}})
        two = lambda k1, k2, t=1: pair("a", CREATE, {"t": 1, "key": k1}, 0) + pair("b", CREATE, {"t": t, "key": k2}, 1)  # noqa: E731
        self.assertEqual(self.rules(self.check(two("k1", "k2"), {CREATE: c})), [("R4", "b")])
        self.assertEqual(self.check(two("k1", "k1"), {CREATE: c})["exit"], 0)
        self.assertEqual(self.rules(self.check(two("k1", "k1", 2), {CREATE: c})), [("R8", "b")])

    def test_schema_and_output_rules_still_apply(self):
        c = dict(WRITE, input_schema={"type": "object", "required": ["t"]},
                 output_schema={"type": "object", "required": ["id"]})
        r = self.check(pair("a", CREATE, {}, 0, '{"id": 1}') + pair("b", CREATE, {"t": 1}, 1, "plain"), {CREATE: c})
        self.assertEqual(self.rules(r), [("R2", "a"), ("R5", "b")])

    def test_plain_text_output(self):
        c = dict(WRITE, output_schema={"type": "object", "required": ["text"], "properties": {"text": {"enum": ["a\nb"]}}})
        text = [{"type": "text", "text": "a"}, {"type": "image"}, {"type": "text", "text": "b"}]
        self.assertEqual(self.check(pair("a", CREATE, {}, 0, text), {CREATE: c})["exit"], 0)

    def test_approval_is_said_to_be_unchecked(self):
        c = dict(WRITE, side_effect="irreversible")
        r = self.check(pair("a", CREATE, {}, 0), {CREATE: c, "mcp__x__unused": c})
        self.assertEqual((r["exit"], r["approval_not_checked"]), (0, [CREATE]))
        r = self.check(pair("a", CREATE, {}, 0), {CREATE: dict(WRITE, requires_confirmation=True)})
        self.assertEqual(r["approval_not_checked"], [CREATE])
        self.assertEqual(self.check(pair("a", CREATE, {}, 0), {CREATE: WRITE})["approval_not_checked"], [])

    def test_yours_replace_the_built_in_ones(self):
        two = pair("a", "Edit", {"file_path": "x"}, 0) + pair("b", "Edit", {"file_path": "x"}, 1)
        self.assertEqual(self.rules(self.check(two)), [("R4", "b")])
        self.assertEqual(self.check(two, {"Edit": check_log._tool("local_write", True)})["exit"], 0)
        self.assertEqual(self.rules(self.check(two)), [("R4", "b")])

    def test_file_tools_report_the_path_they_wrote(self):
        r = self.check(pair("a", "Write", {"file_path": "x"}, 0) + pair("b", "NotebookEdit", {"notebook_path": "n"}, 1) +
                       pair("c", "Write", {"file_path": "y"}, 2, error=True) + pair("d", "Write", {"file_path": 3}, 3))
        got = [x["result"].get("touched_paths") for x in r["_trace"]]
        self.assertEqual(got, [["x"], ["n"], None, None])

    def test_unfinished_contracts_are_refused(self):
        for bad in ({"side_effect": None, "idempotent": None, "input_schema": {}}, dict(WRITE, idempotent="no"), {}, 5,
                    dict(WRITE, idempotency_key_field=""), dict(WRITE, idempotency_key_field=3), dict(WRITE, input_schema=[]),
                    dict(WRITE, input_schema={"required": "t"})):
            with self.subTest(bad):
                self.refuse(pair("a", "Read", {}, 0), {CREATE: bad})
        for text in ("[]", "{", '{"tools": []}', '{"tools": NaN}'):
            p = os.path.join(self.dir, "c.json")
            with open(p, "w") as fh:
                fh.write(text)
            with self.assertRaises(check_log.InputError):
                check_log.check([self.put([])], p)


class BadInput(Base):
    def test_broken_line_in_the_middle_is_refused(self):
        p = self.put([], tail='{"type": "assis\n' + json.dumps(use("a", "Read", {}, 0)) + "\n")
        with self.assertRaises(check_log.InputError):
            check_log.check([p])

    def test_half_written_last_line_is_allowed(self):
        p = self.put(pair("a", "Read", {}, 0), tail='{"type": "assis')
        r = check_log.check([p])
        self.assertEqual((r["exit"], r["counts"]["cut_last_lines"]), (0, 1))

    def test_broken_last_line_with_a_line_end_is_refused(self):
        with self.assertRaises(check_log.InputError):
            check_log.check([self.put([], tail='{"type": \n')])

    def test_tool_use_without_id_name_or_args_is_refused(self):
        for field in ("id", "name", "input"):
            for value in (None, "", 5, []):
                rec = use("a", CREATE, {}, 0)
                rec["message"]["content"][0][field] = value
                with self.subTest(field=field, value=value):
                    self.refuse([rec])
        self.refuse([use("a", CREATE, {}, 0) | {"timestamp": [1]}])

    def test_strange_but_harmless_records(self):
        r = self.check([5, None, [], {"message": "x"}, {"message": {"content": [3, None, {"type": "text"}]}},
                        {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": ["a"]}]}},
                        use("z", CREATE, {}, 0) | {"type": "summary"}] + pair("a", "Read", {}, 0, None))
        self.assertEqual((r["exit"], r["counts"]["calls"]), (0, 1))

    def test_missing_paths(self):
        for p in (os.path.join(self.dir, "none.jsonl"), self.dir):
            with self.assertRaises(check_log.InputError):
                check_log.check([p])


class CommandLine(Base):
    def run_it(self, *args):
        p = subprocess.run([sys.executable, "-I", "-B", os.path.join(HERE, "check_log.py"), *args], capture_output=True, text=True,
                           env={"PATH": "", "PYTHONIOENCODING": "ascii"}, cwd=self.dir)
        self.assertNotIn("Traceback", p.stderr)
        return p.returncode, p.stdout

    def test_examples(self):
        log, con = os.path.join(HERE, "examples", "session.jsonl"), os.path.join(HERE, "examples", "contracts.json")
        self.assertEqual(self.run_it(log)[0], 3)
        code, out = self.run_it(log, "--contracts", con, "--json")
        data = json.loads(out)
        self.assertEqual((code, data["exit"], [(v["rule"], v["call_id"], v["line"]) for v in data["violations"]]),
                         (1, 1, [("R4", "toolu_s2_0", 3)]))
        self.assertEqual((data["counts"]["judged"], data["counts"]["never_ran"]), (4, 1))

    def test_draft_lists_undeclared_tools_and_is_refused_until_filled_in(self):
        p = self.put(pair("a", CREATE, {}, 0) + pair("b", "Bash", {"command": "ls"}, 1) + pair("c", "Read", {}, 2))
        code, out = self.run_it(p, "--draft")
        self.assertEqual((code, list(json.loads(out)["tools"])), (0, [CREATE]))
        c = os.path.join(self.dir, "draft.json")
        with open(c, "w") as fh:
            fh.write(out)
        self.assertEqual(self.run_it(p, "--contracts", c)[0], 2)

    def test_trace_output_is_what_contract_gate_reads(self):
        p = self.put(pair("a", CREATE, {"t": "\ud800"}, 0) + pair("b", CREATE, {"t": "\ud800"}, 1))
        code, out = self.run_it(p, "--trace", "--contracts", self.contracts({CREATE: WRITE}))
        t = os.path.join(self.dir, "t.out")
        with open(t, "w") as fh:
            fh.write(out)
        gate = os.path.join(os.path.dirname(HERE), "contract_gate.py")
        q = subprocess.run([sys.executable, "-B", gate, os.path.join(self.dir, "contracts.json"), t, "--json"], capture_output=True, text=True)
        self.assertEqual((code, q.returncode, [v["rule"] for v in json.loads(q.stdout)]), (1, 1, ["R4"]))

    def test_exit_codes(self):
        good = self.put(pair("a", "Read", {}, 0))
        self.assertEqual(self.run_it(good)[0], 0)
        for args in ((), (good, "--nope"), ("none.jsonl",), (good, "--contracts"), (good, "--json", "--trace"),
                     (good, "--contracts", "none.json"), (good, "--contracts", "a", "--contracts", "b")):
            self.assertEqual(self.run_it(*args)[0], 2, args)
        odd = self.put(pair("\u00e9\ud800", "mcp__\u4e2d__x", {}, 0) + pair("y", "mcp__\u4e2d__x", {}, 1), "odd.jsonl")
        self.assertEqual(self.run_it(odd)[0], 3)
        deep = self.put([], "deep.jsonl", tail='{"a":' * 200000 + "\n")
        self.assertEqual(self.run_it(deep)[0], 2)

    def test_report_text_names_each_problem(self):
        p = self.put(pair("a", CREATE, {}, 0) + pair("b", CREATE, {}, 2) + [use("c", CREATE, {"t": 1}, 3)] + pair("d", "mcp__x__y", {}, 4)
                     + pair("e", "mcp__x__y", {}, 5))
        r = check_log.check([p], self.contracts({CREATE: dict(WRITE, requires_confirmation=True)}))
        text = check_log.report(r)
        for part in ("R4", "2.0 s after", ":3", "NO RESULT", "mcp__x__y: 2 call(s)", "d e", "approval not checked", "1 violation(s)"):
            self.assertIn(part, text)


class Details(Base):
    """One case for each broken copy of check_log.py that the cases above let through."""

    def test_a_line_without_time_takes_the_time_before_it(self):
        rec = pair("a", "mcp__x__y", {}, 5) + [{k: v for k, v in use("b", "mcp__x__y", {}, 0).items() if k != "timestamp"}] + \
            pair("c", "mcp__x__y", {}, 8)
        x = self.check(rec)["not_judged"][0]["same_args_again"][0]
        self.assertEqual((x["call_ids"], x["seconds"]), (["a", "b", "c"], 3.0))

    def test_calls_without_any_time_sort_first(self):
        old = [{k: v for k, v in x.items() if k != "timestamp"} for x in pair("old", "mcp__x__y", {}, 0)]
        self.put(pair("new", "mcp__x__y", {}, 1), "a.jsonl")
        self.put(old, "b.jsonl")
        x = check_log.check([self.dir])["not_judged"][0]["same_args_again"][0]
        self.assertEqual((x["call_ids"], x["seconds"]), (["old", "new"], None))

    def test_times_without_a_zone_or_out_of_range_are_not_used(self):
        for t in ("2027-01-01T00:00:00", "soon", ""):
            rec = use("a", CREATE, {}, 0) | {"timestamp": t}
            self.assertIsNone(check_log.load([self.put([rec])])[0][0].time)

    def test_write_twice_and_harmless_repeats_are_clean(self):
        for tool in ("Write", "Read"):
            self.assertEqual(self.check(pair("a", tool, {"file_path": "x"}, 0) + pair("b", tool, {"file_path": "x"}, 1))["exit"], 0)

    def test_text_blocks_and_odd_content_are_skipped(self):
        say = {"type": "assistant", "message": {"content": [{"type": "text", "text": "hi"}]}}
        r = self.check([say, dict(say, type="user")] + pair("a", "Read", {}, 0, ["x", {"type": "text", "text": "y"}]))
        self.assertEqual((r["exit"], r["counts"]["results_without_call"], r["counts"]["cut_last_lines"]), (0, 0, 0))

    def test_blank_lines_are_skipped(self):
        lines = [json.dumps(x) for x in pair("a", CREATE, {}, 0) + pair("b", CREATE, {}, 1)]
        r = check_log.check([self.put([], tail="\n\n".join(lines) + "\n\n")])
        self.assertEqual((r["counts"]["calls"], r["counts"]["cut_last_lines"]), (2, 0))

    def test_empty_denial_mark_is_no_denial(self):
        r = self.check(pair("a", CREATE, {}, 0, "reset", True, toolDenialKind=""))
        self.assertEqual(r["counts"]["never_ran"], 0)

    def test_files_without_session_id_are_kept_apart(self):
        for n in "ab":
            self.put([{k: v for k, v in x.items() if k != "sessionId"} for x in pair(n, CREATE, {}, 0)], n + ".jsonl")
        self.assertEqual(check_log.check([self.dir], self.contracts({CREATE: WRITE}))["exit"], 0)

    def test_only_user_lines_carry_results(self):
        r = self.check([use("a", CREATE, {}, 0), dict(res("a", 0, NO, True), type="assistant")])
        self.assertEqual((r["counts"]["never_ran"], r["counts"]["results_without_call"]), (0, 0))

    def test_orphan_and_real_result_in_one_line(self):
        line = res("zz", 1)
        line["message"]["content"] += res("a", 1)["message"]["content"]
        r = self.check([use("a", CREATE, {}, 0), line], {CREATE: WRITE})
        self.assertEqual((r["exit"], r["counts"]["results_without_call"]), (0, 1))

    def test_your_contracts_can_name_built_in_tools_and_bash_rules(self):
        c = {CREATE: dict(WRITE, verify_with=["Read"]), "Bash(ls:*)": check_log._tool("none", True)}
        r = self.check(pair("a", CREATE, {}, 0) + pair("b", "Bash", {"command": "ls"}, 1), c)
        self.assertEqual((self.rules(r), r["not_judged"]), ([("R7", "a")], []))

    def test_local_tools_need_no_approval_note(self):
        c = {CREATE: dict(WRITE, side_effect="local_write", requires_confirmation=True)}
        self.assertEqual(self.check(pair("a", CREATE, {}, 0), c)["approval_not_checked"], [])

    def test_bash_rule_choice(self):
        pick = lambda command, *rules: check_log._bash_contract(command, dict(rules))  # noqa: E731
        kinds = [("Bash(%s:*)" % k[0], check_log._tool(k, False)) for k in ("local_write", "external_write", "irreversible")]
        for rules in (kinds, kinds[::-1]):
            self.assertEqual(pick("l; e; i", *rules), "Bash(i:*)")
            self.assertEqual(pick("l; e", *rules), "Bash(e:*)")
        for a, b in ((0, 1), (1, 0)):
            rules = [("Bash(a:*)", check_log._tool("external_write", False)), ("Bash(a b c:*)", check_log._tool("external_write", False))]
            self.assertEqual(pick("a b c", rules[a], rules[b]), "Bash(a b c:*)")
        reads = ("Bash(a:*)", check_log._tool("none", False))
        self.assertIsNone(pick("a; b", reads))
        self.assertIsNone(pick("PAGER=x a", reads))

    def test_json_output_that_is_no_object_is_text(self):
        c = dict(WRITE, output_schema={"type": "object", "required": ["text"]})
        self.assertEqual(self.check(pair("a", CREATE, {}, 0, "[1]"), {CREATE: c})["exit"], 0)

    def test_a_path_in_another_tools_answer_is_not_a_touched_file(self):
        c = dict(WRITE, mutates_input=False, input_path_fields=["path"])
        self.assertEqual(self.check(pair("a", CREATE, {"path": "x"}, 0, '{"path": "x"}'), {CREATE: c})["exit"], 0)

    def test_only_repeats_carry_a_gap(self):
        c = dict(WRITE, input_schema={"type": "object", "required": ["t"]})
        r = self.check(pair("a", CREATE, {}, 0) + pair("b", CREATE, {}, 1), {CREATE: c})
        self.assertEqual([(v["rule"], v.get("seconds_after_first")) for v in r["violations"]], [("R2", None), ("R2", None), ("R4", 1.0)])

    def test_command_line_details(self):
        import contextlib
        import io

        def call(*args):
            out, err = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                return check_log.main(list(args)), out.getvalue(), err.getvalue()
        good, con = self.put(pair("a", "Read", {}, 0)), self.contracts({CREATE: WRITE})
        self.assertEqual(call(good, "--contracts", con, "--contracts", con)[0], 2)
        self.assertIn("Usage", call()[2])
        self.assertIn("Usage", call("--json")[2])
        self.assertIn("Usage", call("--nope", good)[2])
        self.assertTrue(call(good)[1].startswith("1 calls"))
        self.assertEqual(json.loads(call(good, "--json")[1])["exit"], 0)
        nested = {}
        for _ in range(3000):
            nested = {"a": nested}
        limit = sys.getrecursionlimit()
        sys.setrecursionlimit(20000)
        deep = self.put([use("a", CREATE, nested, 0)])
        sys.setrecursionlimit(limit)
        self.assertEqual(call(deep)[0], 2)


    def test_a_command_field_of_another_tool_is_left_alone(self):
        r = self.check(pair("a", "mcp__sh__run", {"command": "gh issue create", "n": 1}, 0) +
                       pair("b", "mcp__sh__run", {"command": "gh issue create", "n": 2}, 1))
        self.assertEqual(r["not_judged"], [{"tool": "mcp__sh__run", "calls": 2, "same_args_again": []}])

    def test_unreadable_command_is_not_covered_by_a_bash_contract(self):
        r = self.check(pair("a", "Bash", {"command": 5}, 0), {"Bash": check_log._tool("none", True)})
        self.assertEqual(r["exit"], 3)

    def test_gap_is_rounded_to_tenths(self):
        rec = pair("a", "mcp__x__y", {}, 0) + [use("b", "mcp__x__y", {}, 0) | {"timestamp": "2027-01-01T00:00:01.234Z"}]
        self.assertEqual(self.check(rec)["not_judged"][0]["same_args_again"][0]["seconds"], 1.2)

    def test_built_in_reads_are_declared_idempotent(self):
        self.assertTrue(all(c["idempotent"] for c in check_log.BUILT_IN.values() if c["side_effect"] == "none"))


class Simulated(Base):
    """A fake ticket service keeps its own book. The log is written from what happened, then cut into
    subagent files and resumed copies. The gate must name exactly the sends the book saw again."""

    def test_random_sessions(self):
        rng, seen_repeats, seen_clean = random.Random(20270101), 0, 0
        for round_no in range(250):
            book, want, want_refused = collections.Counter(), set(), 0
            files = {"s/main.jsonl": [], "s/a1.jsonl": [], "s/a2.jsonl": []}
            for t in range(rng.randint(1, 9)):
                cid, args = "c%d" % t, {"n": rng.randint(0, 5)}
                f = files[rng.choice(sorted(files))]
                how = rng.choice(["ok", "ok", "error", "refused"])
                if how == "refused":
                    want_refused += 1
                    f.extend(pair(cid, CREATE, args, t * 2, NO, True))
                    continue
                book[args["n"]] += 1
                if book[args["n"]] > 1:
                    want.add(cid)
                f.extend(pair(cid, CREATE, args, t * 2, "reset" if how == "error" else "{}", how == "error" or None))
            if rng.random() < .5:  # resume: everything so far is copied under a new session id, then work goes on
                files["s/next.jsonl"] = [dict(x, sessionId="s2", uuid="n%d" % i) for i, x in enumerate(files["s/main.jsonl"])]
                if files["s/main.jsonl"]:
                    n = rng.randint(0, 5)
                    book[n] += 1
                    if book[n] > 1:
                        want.add("z")
                    files["s/next.jsonl"] += pair("z", CREATE, {"n": n}, 99, session="s2")
            if rng.random() < .5:  # compaction: a file repeats its own start
                files["s/a1.jsonl"] += files["s/a1.jsonl"][:4]
            with tempfile.TemporaryDirectory() as d:
                self.dir = d
                for name, records in files.items():
                    self.put(records, name)
                r = check_log.check([os.path.join(d, "s")], self.contracts({CREATE: WRITE}))
            self.assertEqual({v["call_id"] for v in r["violations"]}, want, round_no)
            self.assertEqual((r["counts"]["never_ran"], r["counts"]["judged"]), (want_refused, sum(book.values())), round_no)
            seen_repeats += bool(want)
            seen_clean += not want
        self.assertGreater(min(seen_repeats, seen_clean), 50)


def load_tests(loader, tests, pattern):
    """Slow groups last, so that mutate.py stops early on most broken copies."""
    slow = (CommandLine, Simulated)
    quick = [c for c in Base.__subclasses__() if c not in slow]
    return unittest.TestSuite(loader.loadTestsFromTestCase(c) for c in quick + list(slow))


if __name__ == "__main__":
    unittest.main()
