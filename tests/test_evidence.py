import json
import unittest
from test_contract_gate import BOOL, OUT, EX, call, rules, run_cli
import os
import tempfile


class TestEvidence(unittest.TestCase):
    def test_whitespace_or_boolean_is_not_a_confirmation(self):
        for token in ("  ", True, ["x"]):
            self.assertIn(("R3", "a"), rules([call("a", "delete_part", {"path": "p"}, confirmed_by=token)]))

    def test_explicit_retry_is_bound_to_one_prior_operation(self):
        args = {"path": "a", "channel": "test"}
        first = call("first", "publish_model", args, confirmed_by="u", idempotency_key="one")
        for target, key, payload in (("absent", "one", args), ("first", "one", dict(args,path="b")),
                                    ("first", "two", dict(args,path="b")), ("first", " ", args)):
            second = call("again", "publish_model", payload, confirmed_by="u", retry_of=target,
                          idempotency_key=key)
            self.assertEqual(rules([first,second]), [("R4", "again")])

    def test_negative_verdict_is_not_verification(self):
        calls = [call("build", "cad_boolean", BOOL, output=OUT),
                 call("inspect", "check_manifold", {"path":"o.step"}, output={"manifold":False})]
        self.assertEqual(rules(calls), [("R5", "inspect"), ("R7", "build")])

    def test_malformed_fields_are_input_errors(self):
        for fields in ({"call_id":[]},{"tool":[]},{"result":[]},{"result":{"touched_paths":[{}]}},
                       {"args":{"value":float("nan")}},{"call_id":"  "}):
            with tempfile.NamedTemporaryFile(mode="w") as f:
                json.dump({"call_id":"x","tool":"unknown", **fields},f)
                f.flush()
                code, _, err = run_cli(os.path.join(EX,"contracts.json"),f.name)
                self.assertEqual(code, 2, fields)
                self.assertNotIn("Traceback",err)
