import json, os, subprocess, sys, tempfile, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
import contract_gate as cg  # noqa: E402

EX = os.path.join(ROOT, "examples")
with open(os.path.join(EX, "contracts.json"), encoding="utf-8") as fh:
    CONTRACTS = json.load(fh)


def run_cli(*args):
    p = subprocess.run([sys.executable, "-B", os.path.join(ROOT, "contract_gate.py")] + list(args),
                       capture_output=True, text=True)
    return p.returncode, p.stdout, p.stderr


def rules(calls):
    return sorted((r, c) for r, c, _ in cg.check_trace(CONTRACTS, calls))


def call(cid, tool, args, status="ok", output=None, **kw):
    res = {"status": status}
    if output is not None:
        res["output"] = output
    if "touched" in kw:
        res["touched_paths"] = kw.pop("touched")
    d = {"call_id": cid, "tool": tool, "args": args, "result": res}
    d.update(kw)
    return d


BOOL = {"op": "union", "a": "a.step", "b": "b.step", "out": "o.step"}
OUT = {"path": "o.step", "volume": 1.0}


class TestVerificationEvidence(unittest.TestCase):
    def test_overwrite_only_verifies_latest(self):
        calls = [call("first", "cad_boolean", BOOL, output=OUT),
                 call("second", "cad_boolean", dict(BOOL, op="difference"), output=OUT),
                 call("check", "check_manifold", {"path": "o.step"}, output={"manifold": True})]
        self.assertEqual(rules(calls), [("R7", "first")])

    def test_invalid_verifier_cannot_discharge_write(self):
        calls = [call("w", "cad_boolean", BOOL, output=OUT),
                 call("v", "check_manifold", {"path": "o.step"}, output={})]
        self.assertEqual(rules(calls), [("R5", "v"), ("R7", "w")])

    def test_no_path_is_not_a_match(self):
        for path in (None, "", "  "):
            calls = [call("w", "cad_boolean", BOOL, output=dict(OUT, path=path)),
                     call("v", "check_manifold", {"path": path}, output={"manifold": True})]
            self.assertIn(("R7", "w"), rules(calls))

    def test_write_without_own_obligation_still_replaces_artifact(self):
        tools = dict(CONTRACTS["tools"])
        tools["replace"] = dict(tools["cad_boolean"], verify_with=[])
        calls = [call("old", "cad_boolean", BOOL, output=OUT),
                 call("new", "replace", BOOL, output=OUT),
                 call("v", "check_manifold", {"path": "o.step"}, output={"manifold": True})]
        errors = cg.check_trace({"tools": tools}, calls)
        self.assertEqual([(r, cid) for r, cid, _ in errors], [("R7", "old")])

    def test_interleaved_paths_are_independent(self):
        calls = [call("a", "cad_boolean", BOOL, output=OUT),
                 call("b", "cad_boolean", dict(BOOL, out="b"), output=dict(OUT, path="b")),
                 call("v", "check_manifold", {"path": "o.step"}, output={"manifold": True})]
        self.assertEqual(rules(calls), [("R7", "b")])


class TestExamples(unittest.TestCase):
    def test_good_trace_clean(self):
        code, out, _ = run_cli(os.path.join(EX, "contracts.json"), os.path.join(EX, "good.jsonl"))
        self.assertEqual(code, 0, out)

    def test_bad_trace_exact_violations(self):
        code, out, _ = run_cli(os.path.join(EX, "contracts.json"), os.path.join(EX, "bad.jsonl"), "--json")
        self.assertEqual(code, 1)
        got = sorted((v["rule"], v["call_id"]) for v in json.loads(out))
        want = sorted([("R2", "b1"), ("R2", "b1"), ("R2", "b1"), ("R5", "b2"), ("R6", "b2"),
                       ("R3", "b3"), ("R4", "b4"), ("R3", "b5"), ("R1", "b6"), ("R7", "b2")])
        self.assertEqual(got, want)


class TestInputErrors(unittest.TestCase):
    def _tmp(self, text):
        f = tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8")
        f.write(text); f.close()
        self.addCleanup(os.unlink, f.name)
        return f.name

    def test_contract_missing_field_exit2(self):
        p = self._tmp(json.dumps({"tools": {"t": {"side_effect": "none", "input_schema": {}}}}))
        self.assertEqual(run_cli("--lint", p)[0], 2)

    def test_bad_json_line_exit2(self):
        t = self._tmp('{"call_id":"x","tool":"check_manifold"\n')
        self.assertEqual(run_cli(os.path.join(EX, "contracts.json"), t)[0], 2)

    def test_duplicate_call_id_exit2(self):
        line = json.dumps(call("x", "check_manifold", {"path": "p"}))
        t = self._tmp(line + "\n" + line + "\n")
        self.assertEqual(run_cli(os.path.join(EX, "contracts.json"), t)[0], 2)

    def test_args_not_object_exit2(self):
        t = self._tmp(json.dumps({"call_id": "x", "tool": "cad_boolean", "args": ["a.step"], "result": {"status": "error"}}) + "\n")
        self.assertEqual(run_cli(os.path.join(EX, "contracts.json"), t)[0], 2)

    def test_result_not_object_exit2(self):
        t = self._tmp(json.dumps({"call_id": "x", "tool": "check_manifold", "args": {"path": "p"}, "result": "ok"}) + "\n")
        self.assertEqual(run_cli(os.path.join(EX, "contracts.json"), t)[0], 2)

    def test_lint_ok(self):
        self.assertEqual(run_cli("--lint", os.path.join(EX, "contracts.json"))[0], 0)


class TestEdges(unittest.TestCase):
    def test_bool_is_not_number(self):
        a = dict(BOOL, tolerance=True)
        self.assertIn(("R2", "c1"), rules([call("c1", "cad_boolean", a, output=OUT),
                                            call("c2", "check_manifold", {"path": "o.step"}, output={"manifold": True})]))

    def test_shared_key_retry_allowed(self):
        a = {"path": "p", "channel": "c"}
        calls = [call("p1", "publish_model", a, "error", confirmed_by="u", idempotency_key="k"),
                 call("p2", "publish_model", a, confirmed_by="u", idempotency_key="k", retry_of="p1")]
        self.assertEqual(rules(calls), [])

    def test_different_keys_count_as_duplicate(self):
        a = {"path": "p", "channel": "c"}
        calls = [call("p1", "publish_model", a, confirmed_by="u", idempotency_key="k1"),
                 call("p2", "publish_model", a, confirmed_by="u", idempotency_key="k2")]
        self.assertEqual(rules(calls), [("R4", "p2")])

    def test_verifying_other_path_does_not_count(self):
        calls = [call("c1", "cad_boolean", BOOL, output=OUT),
                 call("c2", "check_manifold", {"path": "other.step"}, output={"manifold": True})]
        self.assertEqual(rules(calls), [("R7", "c1")])

    def test_failed_verifier_does_not_count(self):
        calls = [call("c1", "cad_boolean", BOOL, output=OUT),
                 call("c2", "check_manifold", {"path": "o.step"}, "error")]
        self.assertEqual(rules(calls), [("R7", "c1")])

    def test_retry_with_changed_args_needs_key(self):
        calls = [call("p1", "publish_model", {"path": "p", "channel": "a"}, "error", confirmed_by="u"),
                 call("p2", "publish_model", {"path": "p", "channel": "b"}, confirmed_by="u", retry_of="p1")]
        self.assertEqual(rules(calls), [("R4", "p2")])

    def test_irreversible_with_confirmation_ok(self):
        self.assertEqual(rules([call("d1", "delete_part", {"path": "p"}, confirmed_by="u")]), [])

    def test_failed_write_needs_no_verify(self):
        self.assertEqual(rules([call("c1", "cad_boolean", BOOL, "error")]), [])


if __name__ == "__main__":
    unittest.main()
