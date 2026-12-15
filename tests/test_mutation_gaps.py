"""Cases added after the first mutation run (mutate.py): each one fails a mutant that the
original suite let through. Contracts are written inline so the expectations do not depend on
examples/contracts.json."""
import json, os, subprocess, sys, tempfile, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
import contract_gate as cg  # noqa: E402


def schema_errors(value, schema):
    return cg.check_schema(value, schema, "args")


def tool(**kw):
    base = {"side_effect": "none", "idempotent": True, "input_schema": {"type": "object"}}
    base.update(kw)
    return base


def rules(contracts, calls):
    return sorted(r for r, _, _ in cg.check_trace(contracts, calls))


def ok_call(cid, name, args, output=None, **kw):
    res = {"status": "ok"}
    if output is not None:
        res["output"] = output
    d = {"call_id": cid, "tool": name, "args": args, "result": res}
    d.update(kw)
    return d


class Schema(unittest.TestCase):
    def test_bool_is_not_integer(self):
        self.assertTrue(schema_errors(True, {"type": "integer"}))
        self.assertEqual(schema_errors(3, {"type": "integer"}), [])

    def test_minimum_is_inclusive(self):
        self.assertEqual(schema_errors(0, {"type": "number", "minimum": 0}), [])
        self.assertTrue(schema_errors(-0.5, {"type": "number", "minimum": 0}))

    def test_min_length(self):
        self.assertTrue(schema_errors("", {"type": "string", "minLength": 1}))
        self.assertEqual(schema_errors("a", {"type": "string", "minLength": 1}), [])

    def test_array_items_are_checked(self):
        s = {"type": "array", "items": {"type": "string"}}
        self.assertEqual(schema_errors(["a", "b"], s), [])
        self.assertTrue(schema_errors(["a", 2], s))

    def test_unknown_schema_type_is_bad_input(self):
        with self.assertRaises(cg.InputError):
            cg.check_schema(1, {"type": "decimal"})


class Lint(unittest.TestCase):
    def lint(self, contract, extra=None):
        tools = {"t": contract}
        tools.update(extra or {})
        return [r for r, _, _ in cg.lint_contracts({"tools": tools})]

    def test_unknown_side_effect(self):
        self.assertEqual(self.lint(tool(side_effect="network")), ["C1"])

    def test_idempotent_must_be_boolean(self):
        self.assertEqual(self.lint(tool(idempotent="yes")), ["C1"])

    def test_verify_with_unknown_tool(self):
        self.assertEqual(self.lint(tool(verify_with=["nope"])), ["C1"])
        self.assertEqual(self.lint(tool(verify_with=["v"]), {"v": tool()}), [])


class Trace(unittest.TestCase):
    def test_blank_tool_name_is_bad_input(self):
        with tempfile.NamedTemporaryFile("w", suffix=".jsonl", delete=False) as f:
            f.write(json.dumps({"call_id": "a", "tool": "  ", "args": {}, "result": {}}) + "\n")
        try:
            with self.assertRaises(cg.InputError):
                cg.load_trace(f.name)
        finally:
            os.unlink(f.name)

    def test_blank_idempotency_key_is_not_shared(self):
        c = {"tools": {"pay": tool(side_effect="external_write", idempotent=False, requires_confirmation=False)}}
        calls = [ok_call("a", "pay", {"n": 1}, idempotency_key="  "),
                 ok_call("b", "pay", {"n": 1}, idempotency_key="  ")]
        self.assertEqual(rules(c, calls), ["R4"])

    def test_idempotent_write_may_repeat(self):
        c = {"tools": {"save": tool(side_effect="local_write", idempotent=True)}}
        calls = [ok_call("a", "save", {"n": 1}), ok_call("b", "save", {"n": 1})]
        self.assertEqual(rules(c, calls), [])

    def test_only_declared_verifier_discharges_write(self):
        c = {"tools": {
            "write": tool(side_effect="local_write", verify_with=["good"]),
            "good": tool(verify_target_field="path"),
            "other": tool(verify_target_field="path")}}
        out = {"path": "o.step"}
        wrong = [ok_call("w", "write", {}, out), ok_call("x", "other", {"path": "o.step"})]
        right = [ok_call("w", "write", {}, out), ok_call("g", "good", {"path": "o.step"})]
        self.assertEqual(rules(c, wrong), ["R7"])
        self.assertEqual(rules(c, right), [])


if __name__ == "__main__":
    unittest.main()
