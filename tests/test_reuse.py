"""R8 (an idempotency key reused with different args) and R9 (one confirmation used for two
different actions). Expectations are written by hand; the random histories know which call is
wrong because the generator put the mistake there, not because the gate said so."""
import json, os, random, subprocess, sys, tempfile, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
import contract_gate as cg  # noqa: E402


def tool(effect="external_write", idempotent=False, **kw):
    return dict({"side_effect": effect, "idempotent": idempotent, "input_schema": {"type": "object"}}, **kw)


TOOLS = {
    "publish": tool(requires_confirmation=True),
    "announce": tool(requires_confirmation=True),
    "delete": tool("irreversible"),
    "post": tool(requires_confirmation=False),
    "put": tool("local_write", idempotent=True),
    "read": tool("none", idempotent=True),
    "batch": tool(requires_confirmation=True, confirmation_reuse=True),
    "batch2": tool(requires_confirmation=True, confirmation_reuse=True),
}


def call(cid, name, args, key=None, yes=None, status="ok", **kw):
    c = {"call_id": cid, "tool": name, "args": args, "result": {"status": status}}
    if key is not None:
        c["idempotency_key"] = key
    if yes is not None:
        c["confirmed_by"] = yes
    c.update(kw)
    return c


def found(*calls):
    return [(r, c) for r, c, _ in cg.check_trace({"tools": TOOLS}, list(calls))]


A, B = {"path": "a"}, {"path": "b"}


class KeyReuse(unittest.TestCase):
    def test_same_key_other_args(self):
        self.assertEqual(found(call("1", "post", A, "k"), call("2", "post", B, "k")), [("R8", "2")])

    def test_first_call_failed_is_still_reuse(self):
        self.assertEqual(found(call("1", "post", A, "k", status="error"), call("2", "post", B, "k")), [("R8", "2")])

    def test_retries_with_same_args_are_clean(self):
        self.assertEqual(found(call("1", "post", A, "k", status="error"), call("2", "post", A, "k", retry_of="1"),
                               call("3", "post", A, "k")), [])

    def test_key_order_and_number_spelling_are_the_same_args(self):
        x, y = {"to": "x", "n": 5, "l": [1, {"m": 2}]}, {"l": [1.0, {"m": 2.0}], "n": 5.0, "to": "x"}
        self.assertEqual(found(call("1", "post", x, "k"), call("2", "post", y, "k", retry_of="1")), [])
        self.assertEqual(found(call("1", "post", x, "k1"), call("2", "post", y, "k2")), [("R4", "2")])

    def test_true_and_fractions_are_not_folded(self):
        for x, y in ((1, True), (5, 5.5), (1, "1"), (0, None)):
            self.assertEqual(found(call("1", "post", {"n": x}, "k"), call("2", "post", {"n": y}, "k")),
                             [("R8", "2")], (x, y))

    def test_first_use_owns_the_key(self):
        self.assertEqual(found(call("1", "post", A, "k"), call("2", "post", B, "k"),
                               call("3", "post", A, "k"), call("4", "post", B, "k")), [("R8", "2"), ("R8", "4")])

    def test_keys_are_per_tool(self):
        self.assertEqual(found(call("1", "post", A, "k"), call("2", "put", B, "k")), [])

    def test_write_declared_idempotent_is_checked_and_read_is_not(self):
        self.assertEqual(found(call("1", "put", A, "k"), call("2", "put", B, "k")), [("R8", "2")])
        self.assertEqual(found(call("1", "read", A, "k"), call("2", "read", B, "k")), [])

    def test_blank_or_missing_key_is_no_key(self):
        for key in (None, " ", 7, ["k"], {"k": 1}):
            self.assertEqual(found(call("1", "post", A, key), call("2", "post", B, key)), [], key)

    def test_bad_retry_is_reported_once(self):
        self.assertEqual(found(call("1", "publish", A, "k", "y"), call("2", "publish", B, "k", "y", retry_of="1")),
                         [("R4", "2")])


class ConfirmationReuse(unittest.TestCase):
    def test_one_yes_for_two_publishes(self):
        self.assertEqual(found(call("1", "publish", A, "k1", "y"), call("2", "publish", B, "k2", "y")), [("R9", "2")])

    def test_one_yes_for_two_tools(self):
        self.assertEqual(found(call("1", "publish", A, "k", "y"), call("2", "announce", A, "k", "y")), [("R9", "2")])

    def test_irreversible_default(self):
        self.assertEqual(found(call("1", "delete", A, "k1", "y"), call("2", "delete", B, "k2", "y")), [("R9", "2")])

    def test_retry_keeps_its_yes(self):
        self.assertEqual(found(call("1", "publish", A, "k", "y", "error"),
                               call("2", "publish", A, "k", "y", retry_of="1")), [])

    def test_retry_of_first_action_stays_clean_after_misuse(self):
        self.assertEqual(found(call("1", "publish", A, "k1", "y"), call("2", "publish", B, "k2", "y"),
                               call("3", "publish", A, "k1", "y", retry_of="1")), [("R9", "2")])

    def test_separate_confirmations_are_clean(self):
        self.assertEqual(found(call("1", "publish", A, "k1", "y1"), call("2", "publish", B, "k2", "y2")), [])

    def test_tools_that_need_no_yes_do_not_spend_it(self):
        self.assertEqual(found(call("1", "post", A, "k1", "y"), call("2", "put", A, "k2", "y"),
                               call("3", "publish", B, "k3", "y")), [])

    def test_blank_yes_is_r3_only(self):
        self.assertEqual(found(call("1", "publish", A, "k1", " "), call("2", "publish", B, "k2", " ")),
                         [("R3", "1"), ("R3", "2")])
        self.assertEqual(found(call("1", "publish", A, "k1", ["y"])), [("R3", "1")])

    def test_reuse_needs_both_contracts(self):
        self.assertEqual(found(call("1", "batch", A, "k1", "y"), call("2", "batch", B, "k2", "y"),
                               call("3", "batch2", A, "k3", "y")), [])
        self.assertEqual(found(call("1", "batch", A, "k1", "y"), call("2", "publish", B, "k2", "y")), [("R9", "2")])
        self.assertEqual(found(call("1", "publish", A, "k1", "y"), call("2", "batch", B, "k2", "y")), [("R9", "2")])

    def test_reuse_does_not_excuse_other_rules(self):
        self.assertEqual(found(call("1", "batch", A, "k", "y"), call("2", "batch", B, "k", "y"),
                               call("3", "batch", B, "k3")), [("R8", "2"), ("R3", "3"), ("R4", "3")])


class Lint(unittest.TestCase):
    def test_reuse_flag_must_be_boolean(self):
        for bad in ("yes", 1, None, []):
            got = cg.lint_contracts({"tools": {"t": tool(confirmation_reuse=bad)}})
            self.assertEqual([r for r, _, _ in got], ["C1"], bad)
        self.assertEqual(cg.lint_contracts({"tools": TOOLS}), [])


class Cli(unittest.TestCase):
    def run_cli(self, trace):
        p = subprocess.run([sys.executable, "-B", os.path.join(ROOT, "contract_gate.py"),
                            os.path.join(ROOT, "examples", "contracts.json"), trace, "--json"],
                           capture_output=True, text=True)
        return p.returncode, json.loads(p.stdout)

    def test_reuse_example(self):
        code, got = self.run_cli(os.path.join(ROOT, "examples", "reuse.jsonl"))
        self.assertEqual((code, [(x["rule"], x["call_id"]) for x in got]), (1, [("R8", "p3"), ("R9", "p4")]))

    def test_numbers_from_a_file(self):
        rows = ['{"call_id":"%d","tool":"publish_model","args":{"path":"p","channel":"c","n":%s},"confirmed_by":"y",'
                '"idempotency_key":"k","result":{"status":"ok"}}' % (i, n) for i, n in enumerate(("100", "1e2", "100.0"))]
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "t.jsonl")
            with open(path, "w", encoding="utf-8") as f:
                f.write("\n".join(rows))
            self.assertEqual(self.run_cli(path), (0, []))


    def test_deep_nesting_is_bad_input_not_a_violation(self):
        for depth in (5000, 200000):
            with tempfile.TemporaryDirectory() as td:
                path = os.path.join(td, "t.jsonl")
                with open(path, "w", encoding="utf-8") as f:
                    f.write('{"call_id":"1","tool":"publish_model","confirmed_by":"y","args":{"path":"p","channel":"c","x":'
                            + "[" * depth + "]" * depth + '},"result":{"status":"ok"}}')
                p = subprocess.run([sys.executable, "-B", os.path.join(ROOT, "contract_gate.py"),
                                    os.path.join(ROOT, "examples", "contracts.json"), path], capture_output=True, text=True)
                self.assertEqual(p.returncode, 2, p.stderr[-300:])


class RandomHistories(unittest.TestCase):
    """A careful agent: every action has its own key and its own yes, and retries repeat all three.
    Retries of different actions are interleaved. Such a history must be clean. Then one mistake is
    planted in a fresh action and must be the only finding."""

    def history(self, rng):
        actions = []
        for i in range(rng.randint(2, 6)):
            actions.append((rng.choice(["publish", "announce", "delete", "post", "put", "batch"]),
                            {"path": "f%d" % i, "n": rng.choice([i, i + 0.5])}, "key%d" % i, "msg%d" % i))
        todo = [a for a in actions for _ in range(rng.randint(1, 4))]
        rng.shuffle(todo)
        calls, first = [], {}
        for n, (name, args, key, yes) in enumerate(todo):
            cid = "c%d" % n
            args = {k: (float(x) if isinstance(x, int) and rng.random() < .5 else x) for k, x in
                    rng.sample(sorted(args.items()), 2)}
            kw = {"retry_of": first[key]} if key in first and rng.random() < .5 else {}
            first.setdefault(key, cid)
            calls.append(call(cid, name, args, key, yes, rng.choice(["ok", "error"]), **kw))
        return calls

    def test_careful_histories_are_clean_and_one_mistake_is_found(self):
        rng = random.Random(31)
        planted = {"R8": 0, "R9": 0}
        for _ in range(1500):
            calls = self.history(rng)
            self.assertEqual(found(*calls), [], calls)
            old = rng.choice(calls)
            at = rng.randint(calls.index(old) + 1, len(calls))
            new = call("bad", old["tool"], {"path": "never seen"}, "fresh key", "fresh yes")
            if rng.random() < .5:
                rule, new["idempotency_key"] = "R8", old["idempotency_key"]
            elif old["tool"] in ("publish", "announce", "delete"):
                rule, new["confirmed_by"] = "R9", old["confirmed_by"]
            else:
                continue
            planted[rule] += 1
            self.assertEqual(found(*(calls[:at] + [new] + calls[at:])), [(rule, "bad")], calls)
        self.assertGreater(min(planted.values()), 200)


if __name__ == "__main__":
    unittest.main()
