"""Bounded filesystem observations for contract-gate's trusted evidence layer.

Python standard library only. POSIX descriptor-relative access is required. A
snapshot is an observation, not a lock: use read_verified() at the consumption
boundary and consume the returned immutable bytes, never reopen the pathname.
The kernel, filesystem and collector process are part of the trust boundary.
"""

import errno
import hashlib
import os
import stat


DEFAULT_MAX_BYTES = 16 * 1024 * 1024
DEFAULT_MAX_TOTAL_BYTES = 256 * 1024 * 1024
MAX_DEPTH = 64
_SNAPSHOT_KEYS = frozenset(("path", "sha256", "size", "dev", "ino",
                            "mtime_ns", "ctime_ns", "mode", "nlink"))


class FileEvidenceError(Exception):
    def __init__(self, code, message):
        self.code = code
        super().__init__(message)


def _fail(code, message):
    raise FileEvidenceError(code, message)


def _limit(value, name, positive=False):
    if type(value) is not int or value < (1 if positive else 0):
        _fail("LIMIT_INVALID", "%s must be a %s integer" %
              (name, "positive" if positive else "nonnegative"))


def _platform():
    if (os.name != "posix" or not hasattr(os, "O_NOFOLLOW") or
            not hasattr(os, "O_DIRECTORY") or os.open not in os.supports_dir_fd or
            os.stat not in os.supports_dir_fd or os.scandir not in os.supports_fd):
        _fail("PLATFORM_UNSUPPORTED", "POSIX no-follow descriptor-relative access is required")


def _relative(path):
    if (not isinstance(path, str) or not path or path.startswith("/") or
            "\\" in path or "\x00" in path):
        _fail("PATH_UNSAFE", "artifact path must be a nonempty POSIX relative path")
    parts = path.split("/")
    if any(p in ("", ".", "..") for p in parts) or len(parts) > MAX_DEPTH:
        _fail("PATH_UNSAFE", "artifact path contains an empty/dot segment or exceeds depth limit")
    return parts


def _os_failure(exc):
    if exc.errno in (errno.ELOOP, errno.ENOTDIR):
        return FileEvidenceError("PATH_UNSAFE", "symlink or non-directory path component refused")
    return FileEvidenceError("PATH_UNREADABLE", "filesystem access failed: %s" % exc)


def _dir_flags():
    return os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0)


def _identity(st):
    return {"dev": st.st_dev, "ino": st.st_ino}


def _file_state(st):
    return (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns,
            st.st_mode, st.st_nlink)


def _dir_state(st):
    return (st.st_dev, st.st_ino, st.st_mtime_ns, st.st_ctime_ns, st.st_mode)


def _check_binding(parent, name, child):
    actual = os.stat(name, dir_fd=parent, follow_symlinks=False)
    held = os.fstat(child)
    if (not stat.S_ISDIR(actual.st_mode) or not stat.S_ISDIR(held.st_mode) or
            actual.st_dev != held.st_dev or actual.st_ino != held.st_ino or
            actual.st_mode != held.st_mode):
        _fail("PATH_REBOUND", "directory pathname no longer identifies the opened directory")


class _Root:
    def __init__(self, root):
        _platform()
        self.fds = []
        self.edges = []
        try:
            path = os.fspath(root)
            if (not isinstance(path, str) or not path or "\x00" in path or
                    "\\" in path or ".." in path.split("/")):
                _fail("PATH_UNSAFE", "root must be a pathname without parent traversal")
            path = os.path.abspath(path)
            parts = [p for p in path.split("/") if p]
            if len(parts) > MAX_DEPTH:
                _fail("PATH_UNSAFE", "root exceeds directory depth limit")
            parent = os.open("/", _dir_flags())
            self.fds.append(parent)
            for name in parts:
                child = os.open(name, _dir_flags(), dir_fd=parent)
                self.fds.append(child)
                self.edges.append((parent, name, child))
                _check_binding(parent, name, child)
                parent = child
            self.fd = parent
            self.validate()
        except OSError as exc:
            self.close()
            raise _os_failure(exc) from exc
        except (TypeError, ValueError) as exc:
            self.close()
            raise FileEvidenceError("PATH_UNSAFE", "invalid root pathname") from exc
        except BaseException:
            self.close()
            raise

    def validate(self):
        for parent, name, child in self.edges:
            _check_binding(parent, name, child)

    def close(self):
        for fd in reversed(self.fds):
            os.close(fd)
        self.fds = []

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()


def _open_dirs(root, parts):
    fds, edges = [], []
    parent = root.fd
    try:
        for name in parts:
            child = os.open(name, _dir_flags(), dir_fd=parent)
            fds.append(child)
            edges.append((parent, name, child))
            _check_binding(parent, name, child)
            parent = child
        return parent, fds, edges
    except BaseException:
        for fd in reversed(fds):
            os.close(fd)
        raise


def _read_chunks(fd, max_bytes):
    """Read one bounded descriptor. Separated for deterministic race regression tests."""
    chunks, count = [], 0
    while True:
        chunk = os.read(fd, min(65536, max_bytes - count + 1))
        if not chunk:
            break
        count += len(chunk)
        if count > max_bytes:
            _fail("FILE_TOO_LARGE", "artifact exceeds the per-file byte limit")
        chunks.append(chunk)
    return b"".join(chunks)


def _read(root, relative, max_bytes):
    parts = _relative(relative)
    parent, dirs, edges = _open_dirs(root, parts[:-1])
    fd = None
    try:
        flags = (os.O_RDONLY | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0) |
                 getattr(os, "O_NONBLOCK", 0))
        fd = os.open(parts[-1], flags, dir_fd=parent)
        before = os.fstat(fd)
        if not stat.S_ISREG(before.st_mode):
            _fail("FILE_TYPE", "only regular files are eligible artifact evidence")
        if before.st_nlink != 1:
            _fail("HARDLINK", "multiply linked files are outside the supported identity boundary")
        if before.st_size > max_bytes:
            _fail("FILE_TOO_LARGE", "artifact exceeds the per-file byte limit")
        data = _read_chunks(fd, max_bytes)
        after = os.fstat(fd)
        if _file_state(before) != _file_state(after) or len(data) != after.st_size:
            _fail("FILE_CHANGED", "artifact changed while its bytes were being read")
        named = os.stat(parts[-1], dir_fd=parent, follow_symlinks=False)
        if not stat.S_ISREG(named.st_mode) or _file_state(named) != _file_state(after):
            _fail("PATH_REBOUND", "artifact pathname no longer identifies the observed file")
        for edge in edges:
            _check_binding(*edge)
        root.validate()
        observed = {"path": relative, "sha256": hashlib.sha256(data).hexdigest(),
                    "size": after.st_size, "dev": after.st_dev, "ino": after.st_ino,
                    "mtime_ns": after.st_mtime_ns, "ctime_ns": after.st_ctime_ns,
                    "mode": stat.S_IMODE(after.st_mode), "nlink": after.st_nlink}
        return observed, data
    finally:
        if fd is not None:
            os.close(fd)
        for item in reversed(dirs):
            os.close(item)


def root_identity(root):
    """Return the no-follow observed root's POSIX device and inode identity."""
    try:
        with _Root(root) as held:
            result = _identity(os.fstat(held.fd))
            held.validate()
            return result
    except OSError as exc:
        raise _os_failure(exc) from exc


def snapshot_file(root, relative, max_bytes=DEFAULT_MAX_BYTES):
    """Read a regular, singly linked artifact and return its identity and content digest."""
    _limit(max_bytes, "max_bytes")
    try:
        with _Root(root) as held:
            observed, _ = _read(held, relative, max_bytes)
            return observed
    except OSError as exc:
        raise _os_failure(exc) from exc


def _validate_expected(expected):
    if not isinstance(expected, dict) or set(expected) != _SNAPSHOT_KEYS:
        _fail("EVIDENCE_INVALID", "expected artifact snapshot has unexpected or missing fields")
    _relative(expected["path"])
    digest = expected["sha256"]
    if (not isinstance(digest, str) or len(digest) != 64 or
            any(c not in "0123456789abcdef" for c in digest)):
        _fail("EVIDENCE_INVALID", "expected artifact digest must be lowercase SHA-256 hex")
    for field in _SNAPSHOT_KEYS - {"path", "sha256"}:
        if type(expected[field]) is not int or expected[field] < 0:
            _fail("EVIDENCE_INVALID", "expected artifact metadata must be nonnegative integers")
    if expected["nlink"] != 1 or expected["mode"] > 0o7777:
        _fail("EVIDENCE_INVALID", "expected artifact mode or link count is invalid")


def read_verified(root, expected, max_bytes=DEFAULT_MAX_BYTES):
    """Revalidate the whole snapshot and return exactly the bytes checked.

    A consumer using these bytes is unaffected by subsequent pathname replacement.
    This function does not authorize reopening the path or executing its contents.
    """
    _limit(max_bytes, "max_bytes")
    _validate_expected(expected)
    try:
        with _Root(root) as held:
            actual, data = _read(held, expected["path"], max_bytes)
            if actual != expected:
                _fail("POST_VERIFY_CHANGED", "artifact identity, content or metadata differs from the verified snapshot")
            return data
    except OSError as exc:
        raise _os_failure(exc) from exc


def _names(fd, remaining):
    names = []
    with os.scandir(fd) as entries:
        for entry in entries:
            if len(names) >= remaining:
                _fail("TOO_MANY_FILES", "directory exceeds the bounded tree entry inventory")
            names.append(entry.name)
    return tuple(sorted(names))


def _directory_observation(fd, remaining):
    before = os.fstat(fd)
    names = _names(fd, remaining)
    after = os.fstat(fd)
    if _dir_state(before) != _dir_state(after):
        _fail("TREE_CHANGED", "directory changed while its entries were enumerated")
    return (_dir_state(after), names)


def snapshot_tree(root, max_files=10000, max_bytes=DEFAULT_MAX_BYTES,
                  max_total_bytes=DEFAULT_MAX_TOTAL_BYTES):
    """Observe every regular file, including dotfiles; reject any unsupported entry.

    Per-file, total-byte, entry-count and depth budgets are enforced. Membership
    and file metadata are rechecked before return. This is a bounded observation,
    not an atomic filesystem snapshot: quiescence/exclusive mediation is external.
    """
    _limit(max_files, "max_files", positive=True)
    _limit(max_bytes, "max_bytes")
    _limit(max_total_bytes, "max_total_bytes")
    result, directories = {}, {}
    budget = {"entries": 0, "bytes": 0}
    # Also bound empty-directory trees, which do not consume the file count.
    entry_limit = 2 * max_files
    try:
        with _Root(root) as held:
            def walk(fd, prefix, depth):
                if depth > MAX_DEPTH:
                    _fail("PATH_UNSAFE", "tree exceeds directory depth limit")
                observation = _directory_observation(fd, entry_limit - budget["entries"])
                directories[prefix] = observation
                for name in observation[1]:
                    budget["entries"] += 1
                    if budget["entries"] > entry_limit:
                        _fail("TOO_MANY_FILES", "tree exceeds the bounded entry inventory")
                    relative = name if not prefix else prefix + "/" + name
                    _relative(relative)
                    before = os.stat(name, dir_fd=fd, follow_symlinks=False)
                    if stat.S_ISDIR(before.st_mode):
                        child = os.open(name, _dir_flags(), dir_fd=fd)
                        try:
                            _check_binding(fd, name, child)
                            if _dir_state(before) != _dir_state(os.fstat(child)):
                                _fail("TREE_CHANGED", "directory changed before traversal")
                            walk(child, relative, depth + 1)
                            _check_binding(fd, name, child)
                        finally:
                            os.close(child)
                    elif stat.S_ISREG(before.st_mode):
                        if len(result) >= max_files:
                            _fail("TOO_MANY_FILES", "tree exceeds max_files")
                        if before.st_size > max_total_bytes - budget["bytes"]:
                            _fail("TREE_TOO_LARGE", "tree exceeds max_total_bytes")
                        observed, _ = _read(held, relative, max_bytes)
                        # A name changed between enumeration and the actual open.
                        if (before.st_dev, before.st_ino, before.st_size,
                                before.st_mtime_ns, before.st_ctime_ns,
                                stat.S_IMODE(before.st_mode), before.st_nlink) != (
                                observed["dev"], observed["ino"], observed["size"],
                                observed["mtime_ns"], observed["ctime_ns"],
                                observed["mode"], observed["nlink"]):
                            _fail("TREE_CHANGED", "file changed before it was observed")
                        budget["bytes"] += observed["size"]
                        if budget["bytes"] > max_total_bytes:
                            _fail("TREE_TOO_LARGE", "tree exceeds max_total_bytes")
                        result[relative] = observed
                    elif stat.S_ISLNK(before.st_mode):
                        _fail("PATH_UNSAFE", "tree contains a symlink")
                    else:
                        _fail("FILE_TYPE", "tree contains a nonregular, nondirectory entry")
                if observation != _directory_observation(fd, entry_limit):
                    _fail("TREE_CHANGED", "directory membership changed during traversal")

            walk(held.fd, "", 0)
            # Recheck every file after the complete traversal, so an earlier
            # artifact changed while a later file was read is not silently kept.
            for relative, expected in result.items():
                parts = _relative(relative)
                parent, dirs, edges = _open_dirs(held, parts[:-1])
                try:
                    st = os.stat(parts[-1], dir_fd=parent, follow_symlinks=False)
                    if (not stat.S_ISREG(st.st_mode) or
                            (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns,
                             st.st_ctime_ns, stat.S_IMODE(st.st_mode), st.st_nlink) !=
                            (expected["dev"], expected["ino"], expected["size"],
                             expected["mtime_ns"], expected["ctime_ns"],
                             expected["mode"], expected["nlink"])):
                        _fail("TREE_CHANGED", "previously observed file changed during the tree scan")
                    for edge in edges:
                        _check_binding(*edge)
                finally:
                    for child in reversed(dirs):
                        os.close(child)
            for relative, expected in directories.items():
                parts = [] if not relative else _relative(relative)
                fd, dirs, edges = _open_dirs(held, parts)
                try:
                    if expected != _directory_observation(fd, entry_limit):
                        _fail("TREE_CHANGED", "previously observed directory changed during the tree scan")
                    for edge in edges:
                        _check_binding(*edge)
                finally:
                    for child in reversed(dirs):
                        os.close(child)
            held.validate()
            return dict(sorted(result.items()))
    except OSError as exc:
        raise _os_failure(exc) from exc
