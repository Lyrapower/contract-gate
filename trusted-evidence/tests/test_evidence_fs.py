"""Real filesystem adversarial regressions for the independent evidence layer."""

import hashlib
import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock

import evidence_fs as fs


@unittest.skipUnless(os.name == "posix", "secure file evidence requires POSIX")
class FilesystemEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.base = Path(self.temporary.name)
        self.root = self.base / "root"
        self.root.mkdir()
        self.path = self.root / "out.txt"
        self.path.write_bytes(b"checked output\n")

    def rejected(self, callback, codes=None):
        with self.assertRaises(fs.FileEvidenceError) as caught:
            callback()
        if codes is not None:
            self.assertIn(caught.exception.code, codes)
        return caught.exception.code

    def accepted(self, callback):
        # An explicit positive contract: a supported, valid observation must
        # not raise the module's ordinary rejection result. Unexpected Python
        # exceptions remain test errors and are not mutation kills.
        try:
            return callback()
        except fs.FileEvidenceError as exc:
            self.fail("valid filesystem input rejected: %s: %s" % (exc.code, exc))

    def test_snapshot_and_consumption_real_bytes(self):
        snap = fs.snapshot_file(self.root, "out.txt")
        self.assertEqual(set(snap), {"path", "sha256", "size", "dev", "ino",
                                     "mtime_ns", "ctime_ns", "mode", "nlink"})
        self.assertEqual(snap["sha256"], hashlib.sha256(b"checked output\n").hexdigest())
        self.assertEqual(snap["ino"], self.path.stat().st_ino)
        self.assertEqual(fs.read_verified(self.root, snap), b"checked output\n")
        self.assertEqual(fs.root_identity(self.root),
                         {"dev": self.root.stat().st_dev, "ino": self.root.stat().st_ino})

    def test_empty_regular_file_is_readable(self):
        self.path.write_bytes(b"")
        snap = self.accepted(lambda: fs.snapshot_file(self.root, "out.txt", max_bytes=0))
        self.assertEqual(self.accepted(lambda: fs.read_verified(self.root, snap, max_bytes=0)), b"")

    def test_nested_artifact(self):
        (self.root / "nested").mkdir()
        (self.root / "nested" / "data.bin").write_bytes(b"\x00\xff")
        snap = fs.snapshot_file(self.root, "nested/data.bin")
        self.assertEqual(fs.read_verified(self.root, snap), b"\x00\xff")

    def test_path_aliases_and_traversal_rejected(self):
        for path in ("", ".", "..", "./out.txt", "../out.txt", "/out.txt",
                     "a/../out.txt", "a//b", "out.txt/", "a\\b", "a\x00b", 7, None):
            with self.subTest(path=path):
                self.rejected(lambda: fs.snapshot_file(self.root, path), {"PATH_UNSAFE"})

    def test_root_parent_traversal_rejected(self):
        self.rejected(lambda: fs.root_identity(str(self.root) + "/../root"), {"PATH_UNSAFE"})

    def test_existing_outside_artifact_cannot_escape_root(self):
        (self.base / "outside").write_bytes(b"private")
        self.rejected(lambda: fs.snapshot_file(self.root, "../outside"), {"PATH_UNSAFE"})

    def test_leaf_symlink_rejected(self):
        (self.root / "link").symlink_to(self.path)
        self.rejected(lambda: fs.snapshot_file(self.root, "link"), {"PATH_UNSAFE"})

    def test_parent_symlink_rejected(self):
        (self.root / "linked").symlink_to(self.root, target_is_directory=True)
        self.rejected(lambda: fs.snapshot_file(self.root, "linked/out.txt"), {"PATH_UNSAFE"})

    def test_root_symlink_rejected(self):
        link = self.base / "root-link"
        link.symlink_to(self.root, target_is_directory=True)
        self.rejected(lambda: fs.snapshot_file(link, "out.txt"), {"PATH_UNSAFE"})

    def test_root_ancestor_symlink_rejected(self):
        ancestor = self.base / "ancestor"
        ancestor.symlink_to(self.base, target_is_directory=True)
        self.rejected(lambda: fs.root_identity(ancestor / "root"), {"PATH_UNSAFE"})

    def test_hardlink_alias_rejected(self):
        os.link(self.path, self.base / "alias")
        self.rejected(lambda: fs.snapshot_file(self.root, "out.txt"), {"HARDLINK"})

    def test_fifo_rejected_without_waiting_for_writer(self):
        os.mkfifo(self.root / "fifo")
        self.rejected(lambda: fs.snapshot_file(self.root, "fifo"), {"FILE_TYPE"})

    def test_directory_as_file_rejected(self):
        (self.root / "folder").mkdir()
        self.rejected(lambda: fs.snapshot_file(self.root, "folder"), {"FILE_TYPE"})

    def test_missing_file_and_root_fail_closed(self):
        self.rejected(lambda: fs.snapshot_file(self.root, "missing"), {"PATH_UNREADABLE"})
        self.rejected(lambda: fs.root_identity(self.base / "absent"), {"PATH_UNREADABLE"})

    def test_file_size_limit_inclusive_boundary(self):
        size = self.path.stat().st_size
        self.assertEqual(self.accepted(lambda: fs.snapshot_file(self.root, "out.txt", max_bytes=size))["size"], size)
        self.rejected(lambda: fs.snapshot_file(self.root, "out.txt", max_bytes=size-1),
                      {"FILE_TOO_LARGE"})

    def test_invalid_limits(self):
        for value in (True, False, -1, 0.5, "1", None):
            with self.subTest(value=value):
                self.rejected(lambda: fs.snapshot_file(self.root, "out.txt", value),
                              {"LIMIT_INVALID"})
        self.rejected(lambda: fs.snapshot_tree(self.root, max_files=0), {"LIMIT_INVALID"})

    def test_identical_byte_atomic_replacement_rejected(self):
        snap = fs.snapshot_file(self.root, "out.txt")
        replacement = self.root / "replacement"
        replacement.write_bytes(self.path.read_bytes())
        os.replace(replacement, self.path)
        self.assertNotEqual(snap["ino"], self.path.stat().st_ino)
        self.rejected(lambda: fs.read_verified(self.root, snap), {"POST_VERIFY_CHANGED"})

    def test_same_inode_post_verify_rewrite_rejected(self):
        snap = fs.snapshot_file(self.root, "out.txt")
        self.path.write_bytes(b"tampered output")
        self.assertEqual(snap["ino"], self.path.stat().st_ino)
        self.rejected(lambda: fs.read_verified(self.root, snap), {"POST_VERIFY_CHANGED"})

    def test_permission_change_after_verification_rejected(self):
        snap = fs.snapshot_file(self.root, "out.txt")
        os.chmod(self.path, 0o600 if snap["mode"] != 0o600 else 0o644)
        self.rejected(lambda: fs.read_verified(self.root, snap), {"POST_VERIFY_CHANGED"})

    def test_returned_bytes_survive_later_path_change(self):
        snap = fs.snapshot_file(self.root, "out.txt")
        consumed = fs.read_verified(self.root, snap)
        self.path.write_bytes(b"later change")
        self.assertEqual(consumed, b"checked output\n")
        self.rejected(lambda: fs.read_verified(self.root, snap), {"POST_VERIFY_CHANGED"})

    def test_same_inode_write_during_read_rejected(self):
        original_read = fs._read_chunks
        def raced(fd, limit):
            data = original_read(fd, limit)
            self.path.write_bytes(b"mutated while read\n")
            return data
        with mock.patch.object(fs, "_read_chunks", side_effect=raced):
            self.rejected(lambda: fs.snapshot_file(self.root, "out.txt"), {"FILE_CHANGED"})

    def test_same_bytes_replacement_during_read_rejected(self):
        original_read = fs._read_chunks
        def raced(fd, limit):
            data = original_read(fd, limit)
            replacement = self.root / "replacement"
            replacement.write_bytes(data)
            os.replace(replacement, self.path)
            return data
        with mock.patch.object(fs, "_read_chunks", side_effect=raced):
            self.rejected(lambda: fs.snapshot_file(self.root, "out.txt"),
                          {"PATH_REBOUND", "FILE_CHANGED"})

    def test_parent_directory_replacement_during_read_rejected(self):
        folder = self.root / "nested"
        folder.mkdir()
        (folder / "value").write_bytes(b"ok")
        original_read = fs._read_chunks
        def raced(fd, limit):
            data = original_read(fd, limit)
            folder.rename(self.root / "old-nested")
            folder.mkdir()
            (folder / "value").write_bytes(data)
            return data
        with mock.patch.object(fs, "_read_chunks", side_effect=raced):
            self.rejected(lambda: fs.snapshot_file(self.root, "nested/value"), {"PATH_REBOUND"})

    def test_leaf_replacement_after_descriptor_read_is_rejected(self):
        original_stat = os.stat
        changed = False
        def raced(path, *args, **kwargs):
            nonlocal changed
            if path == "out.txt" and "dir_fd" in kwargs and not changed:
                changed = True
                replacement = self.root / "replacement"
                replacement.write_bytes(b"checked output\n")
                os.replace(replacement, self.path)
            return original_stat(path, *args, **kwargs)
        with mock.patch.object(fs.os, "stat", side_effect=raced):
            # Mocking a platform function changes identity membership in the
            # support set. Preserve the capability check for this injection.
            with mock.patch.object(fs.os, "supports_dir_fd", os.supports_dir_fd | {fs.os.stat}):
                self.rejected(lambda: fs.snapshot_file(self.root, "out.txt"), {"PATH_REBOUND"})

    def test_root_replacement_during_read_rejected(self):
        original_read = fs._read_chunks
        def raced(fd, limit):
            data = original_read(fd, limit)
            self.root.rename(self.base / "old-root")
            self.root.mkdir()
            (self.root / "out.txt").write_bytes(data)
            return data
        with mock.patch.object(fs, "_read_chunks", side_effect=raced):
            self.rejected(lambda: fs.snapshot_file(self.root, "out.txt"), {"PATH_REBOUND"})

    def test_schema_confusion_rejected(self):
        snap = fs.snapshot_file(self.root, "out.txt")
        bad = []
        bad.append(dict(snap, extra="ignore me"))
        bad.append({k: v for k, v in snap.items() if k != "ino"})
        bad.append(dict(snap, size=True))
        bad.append(dict(snap, sha256="g" * 64))
        bad.append(dict(snap, nlink=2))
        bad.append(dict(snap, mode=0o100000))
        for item in bad:
            with self.subTest(item=item):
                self.rejected(lambda: fs.read_verified(self.root, item), {"EVIDENCE_INVALID"})

    def test_tree_covers_nested_and_hidden_files(self):
        (self.root / "nested").mkdir()
        (self.root / "nested" / "b").write_bytes(b"b")
        (self.root / ".hidden").write_bytes(b"hidden")
        result = fs.snapshot_tree(self.root)
        self.assertEqual(set(result), {"out.txt", "nested/b", ".hidden"})
        self.assertEqual(result["out.txt"], fs.snapshot_file(self.root, "out.txt"))

    def test_empty_tree_returns_empty_observation(self):
        self.path.unlink()
        self.assertEqual(fs.snapshot_tree(self.root), {})

    def test_tree_symlink_rejected(self):
        (self.root / "linked").symlink_to(self.base, target_is_directory=True)
        self.rejected(lambda: fs.snapshot_tree(self.root), {"PATH_UNSAFE"})

    def test_tree_special_file_rejected(self):
        os.mkfifo(self.root / "fifo")
        self.rejected(lambda: fs.snapshot_tree(self.root), {"FILE_TYPE"})

    def test_tree_file_count_limit(self):
        (self.root / "second").write_bytes(b"second")
        self.rejected(lambda: fs.snapshot_tree(self.root, max_files=1), {"TOO_MANY_FILES"})

    def test_tree_total_byte_limit(self):
        size = self.path.stat().st_size
        self.assertEqual(len(fs.snapshot_tree(self.root, max_total_bytes=size)), 1)
        self.rejected(lambda: fs.snapshot_tree(self.root, max_total_bytes=size-1),
                      {"TREE_TOO_LARGE"})

    def test_tree_empty_directory_count_bounded(self):
        self.path.unlink()
        for name in ("a", "b", "c"):
            (self.root / name).mkdir()
        self.rejected(lambda: fs.snapshot_tree(self.root, max_files=1), {"TOO_MANY_FILES"})

    def test_tree_unobserved_shadow_creation_detected(self):
        original_read = fs._read_chunks
        def raced(fd, limit):
            data = original_read(fd, limit)
            (self.root / "shadow-write").write_bytes(b"not in the event log")
            return data
        with mock.patch.object(fs, "_read_chunks", side_effect=raced):
            self.rejected(lambda: fs.snapshot_tree(self.root), {"TREE_CHANGED"})

    def test_tree_earlier_file_rewritten_during_later_read_detected(self):
        (self.root / "z-last").write_bytes(b"last")
        original_read = fs._read_chunks
        count = 0
        def raced(fd, limit):
            nonlocal count
            data = original_read(fd, limit)
            count += 1
            if count == 2:
                self.path.write_bytes(b"changed after earlier snapshot")
            return data
        with mock.patch.object(fs, "_read_chunks", side_effect=raced):
            self.rejected(lambda: fs.snapshot_tree(self.root), {"TREE_CHANGED"})


if __name__ == "__main__":
    unittest.main()
