"""Run the public command in isolated processes with no imports from the app."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

SCRIPT = Path(__file__).resolve().parents[1] / "pin-gate" / "review.py"


class Review(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.tool = dict(name="search", title="Find", description="read", inputSchema={},
                         outputSchema={}, annotations={"readOnlyHint": True}, _meta={"z": "a"})
        self.put("list", {"tools": [self.tool]})
        self.hash = self.run_json("inspect", "list")[0]["hash"]

    def put(self, file, value):
        (self.root / file).write_text(json.dumps(value), encoding="utf-8")

    def cli(self, *args, rc=0, server="local:example"):
        p = subprocess.run([sys.executable, "-I", "-B", SCRIPT, *args, "--identity", server],
                           cwd=self.root, capture_output=True, text=True, timeout=10)
        self.assertEqual(p.returncode, rc, p.stderr + p.stdout)
        if rc == 2:
            self.assertEqual(p.stdout, "")
        return p.stdout

    def run_json(self, *args, **kwargs):
        return json.loads(self.cli(*args, **kwargs))

    def visible(self, *args, server="local:example"):
        return self.run_json("project", "list", "--database", "state", *args, server=server)["tools"]

    def test_explicit_selection_identity_and_deny(self):
        self.assertEqual(self.visible(), [])
        self.assertEqual(self.visible("--select", self.hash), [self.tool])
        self.assertEqual(self.visible(server="local:other"), [])
        self.assertEqual(self.visible("--deny", "search"), [])
        self.assertEqual(self.visible(), [self.tool])
        self.assertEqual(self.visible("--always"), [])
        self.assertEqual(self.visible("--always", "--select", self.hash), [self.tool])
        self.assertEqual(self.visible(), [])

    def test_all_definition_fields_and_reversion(self):
        for field, value in dict(title="x", description="x", inputSchema={"type": "object"},
                                 outputSchema={"type": "array"}, annotations={"readOnlyHint": False},
                                 _meta={"z": "b"}, extension=True).items():
            self.put("list", {"tools": [self.tool]})
            self.visible("--select", self.hash)
            self.put("list", {"tools": [{**self.tool, field: value}]})
            self.assertEqual(self.visible(), [])
            self.put("list", {"tools": [self.tool]})
            self.assertEqual(self.visible(), [])

    def test_removed_and_added(self):
        self.visible("--select", self.hash)
        self.put("list", {"tools": [dict(self.tool, name="new"), self.tool]})
        self.assertEqual(self.visible(), [self.tool])
        self.put("list", {"tools": []})
        self.assertEqual(self.visible(), [])
        self.put("list", {"tools": [self.tool]})
        self.assertEqual(self.visible(), [])

    def test_pin_first_contact_only(self):
        self.assertEqual(self.visible("--mode", "pin"), [self.tool])
        self.put("list", {"tools": [dict(self.tool, title="v2")]})
        self.assertEqual(self.visible("--mode", "pin"), [])
        self.assertEqual(self.visible("--mode", "trust")[0]["title"], "v2")
        self.assertEqual(self.visible(), [])

    def test_bad_input_and_stale_selection(self):
        for raw in ['{"tools":[],"tools":[]}', '{"tools":[],"nextCursor":"more"}',
                    '{"tools":[null]}', '{"tools":[{"name":"x","inputSchema":{},"v":1e999}]}',
                    json.dumps({"tools": [self.tool, self.tool]})]:
            (self.root / "bad").write_text(raw)
            self.cli("project", "bad", "--database", "state", rc=2)
        self.cli("project", "list", "--database", "state", "--select", "wrong", rc=2)

    def test_catalog_review(self):
        row = dict(name="lookup", description=None, parameters={"type": "object"},
                   assignedAgents=[{"name": "private"}], assignedAgentCount=1)
        self.put("old", [row])
        self.cli("snapshot", "old", "base")
        self.cli("snapshot", "old", "base", rc=2)
        self.cli("diff", "base", "old", server="other", rc=2)
        self.assertNotIn("private", (self.root / "base").read_text())
        self.put("new", [dict(row, assignedAgentCount=2)])
        self.assertEqual(self.run_json("diff", "base", "new", rc=3)["status"], "INCOMPLETE")
        self.put("new", [dict(row, description="<script>"), dict(row, name="add")])
        diff = self.run_json("diff", "base", "new", rc=1)
        self.assertEqual(diff["changed"]["lookup"]["fields"], ["description"])
        self.assertIn("add", diff["added"])
        self.assertNotIn("<script>", self.cli("diff", "base", "new", "--html", rc=1))
        self.put("new", [])
        self.assertIn("lookup", self.run_json("diff", "base", "new", rc=1)["removed"])
        self.put("new", [{"name": "lookup", "description": "picker"}])
        self.cli("diff", "base", "new", rc=2)

    def test_annotation_change_and_key_order(self):
        row = dict(name="lookup", description="find", parameters={"a": 1, "b": 2}, annotations=None)
        self.put("before", [row])
        self.cli("snapshot", "before", "base")
        self.put("after", [dict(row, parameters={"b": 2, "a": 1})])
        self.assertEqual(self.run_json("diff", "base", "after")["status"], "UNCHANGED")
        self.put("after", [dict(row, annotations={"readOnlyHint": True})])
        self.assertEqual(self.run_json("diff", "base", "after", rc=1)["changed"]["lookup"]["fields"],
                         ["annotations"])


if __name__ == "__main__":
    unittest.main()
