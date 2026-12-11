"""Run the public entry point outside the repository working directory."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "trace-delta" / "tracedelta.py"


class TraceDeltaCLI(unittest.TestCase):
    def invoke(self, policy, a, b, code):
        run = subprocess.run([sys.executable, str(CLI), str(policy), str(a), str(b)],
                             capture_output=True, text=True, cwd=a.parent, timeout=10)
        self.assertEqual(run.returncode, code, run.stderr)
        self.assertNotIn("secret.test", run.stdout + run.stderr)
        if code == 2:
            self.assertFalse(run.stdout)
            return None
        return json.loads(run.stdout)["review"]

    def test_repo_examples(self):
        ex = ROOT / "examples"
        args = ex / "contracts.json", ex / "good.jsonl"
        self.assertEqual(self.invoke(*args, args[1], 0), {})
        flags = self.invoke(*args, ex / "bad.jsonl", 1)
        self.assertEqual(flags["missing_confirmation"], 2)
        self.assertEqual(flags["new_or_repeated_writes"], 5)

    def test_cli(self):
        event = dict(call_id="a", tool="erase", args={"x": 1, "y": 2},
                     confirmed_by="review", result={"status": "ok"})

        def change(**kw):
            return json.dumps(dict(event, **kw))

        cases = [
            (change(call_id="b", args={"y": 2, "x": 1}), 0, None),
            (change(args={"x": True, "y": 2}), 1, "new_or_repeated_writes"),
            (change(args={"x": "secret.test"}), 1, "new_or_repeated_writes"),
            (change() + "\n" + change(call_id="b"), 1, "new_or_repeated_writes"),
            (change(confirmed_by=" "), 1, "missing_confirmation"),
            (change(confirmed_by={"by": "user"}), 1, "missing_confirmation"),
            (change(tool="secret.test"), 1, "unknown_tools"),
            (change(result={"status": "error"}), 1, "additional_errors"),
            (change() + "\n" + change(call_id="b", retry_of="a"), 1, "additional_retries"),
            ("", 2, None), (change() + "\n" + change(), 2, None),
            ('{"secret.test":', 2, None), (change(retry_of="lost"), 2, None),
            (change(result={}), 2, None), (change(args={"v": float("nan")}), 2, None),
            ('{"tool":"other",' + change()[1:], 2, None),
            (" " * 4194304 + change(), 2, None),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            policy, a, b = (Path(tmp) / x for x in ("policy", "a", "secret.test"))
            policy.write_text('{"tools":{"erase":{"side_effect":"irreversible"}}}')
            a.write_text(change())
            for index, (raw, code, flag) in enumerate(cases):
                with self.subTest(index=index):
                    b.write_text(raw)
                    flags = self.invoke(policy, a, b, code)
                    if flag:
                        self.assertIn(flag, flags)
