"""Offline checks for the Mnemonic example. The live run requires a local build."""
import hashlib
from pathlib import Path
import runpy
import tempfile
import unittest

probe = runpy.run_path(str(Path(__file__).resolve().parents[1] / "examples" / "mnemonic_retry.py"))
check_file = probe["check_file"]
conflict = probe["conflict"]


class Readback(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.project = Path(tmp.name)
        self.note = self.project / "probe.md"
        self.data = b"---\ntitle: Probe\n---\nbefore-probe\nretry-probe-47\n"
        self.note.write_bytes(self.data)

    def test_digest_of_actual_bytes(self):
        self.assertEqual(check_file(self.project, self.note, 1),
                         "sha256:" + hashlib.sha256(self.data).hexdigest())

    def test_hidden_writes_and_missing_body(self):
        for data in [b"", self.data + b"retry-probe-47\n", self.data + b"extra\n",
                     self.data.replace(b"before-probe", b"other")]:
            with self.subTest(data=data), self.assertRaises(ValueError):
                self.note.write_bytes(data)
                check_file(self.project, self.note, 1)

    def test_shadow_note_and_link(self):
        other = self.project / "other.md"
        other.write_bytes(self.data)
        with self.assertRaises(ValueError):
            check_file(self.project, self.note, 1)
        target = other.rename(self.project / "payload")
        self.note.unlink()
        self.note.symlink_to(target)
        with self.assertRaises(ValueError):
            check_file(self.project, self.note, 1)

    def test_conflict_requires_specific_tool_error(self):
        parts = [{"type": "text", "text": "content hash mismatch"}]
        self.assertTrue(conflict(dict(isError=True, content=parts)))
        self.assertFalse(conflict(dict(isError=False, content=parts)))
        self.assertFalse(conflict(dict(isError=True, content=[{"text": "timeout"}])))
