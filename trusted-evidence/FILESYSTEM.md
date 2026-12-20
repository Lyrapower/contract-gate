# Filesystem evidence and consumption boundary

`evidence_fs.py` is additive and uses Python's standard library. It reads the
actual filesystem; no `result.status`, caller-supplied pathname string, or
successful tool-call claim can substitute for the resulting observation.

## API

| Function | Result |
| --- | --- |
| `root_identity(root)` | Device and inode of the opened root directory. Every root ancestor is opened without following symlinks. |
| `snapshot_file(root, relative, max_bytes=16777216)` | Content digest and full supported file identity from one bounded, stable descriptor read. |
| `snapshot_tree(root, max_files=10000, max_bytes=16777216, max_total_bytes=268435456)` | Every supported regular file, including dotfiles, with directory membership and file metadata rechecked before return. |
| `read_verified(root, expected, max_bytes=16777216)` | Immutable `bytes` after rechecking every field of the expected snapshot. |

Snapshot fields are exactly `path`, `sha256`, `size`, `dev`, `ino`, `mtime_ns`,
`ctime_ns`, `mode`, and `nlink`. `mode` contains permission/special bits from
`stat.S_IMODE`, not the file-type bits. Valid artifacts have exactly one hardlink.
The gate separately pins `root_identity` in operator-controlled policy.

An empty regular artifact is readable and hashable. An empty trace or empty
completion claim remains a separate decision for the evidence verifier.

## Path and read rules

The implementation opens the absolute root from `/`, opening every directory
component with `O_DIRECTORY | O_NOFOLLOW`. Artifact paths are canonical relative
POSIX strings: absolute paths, parent traversal, dot/empty segments, NUL,
backslashes, and excessive depth are rejected. Root paths containing parent
traversal are also rejected. The root, its ancestors, and each artifact's parent
bindings are checked again against the opened descriptors.

An artifact is opened using `O_NOFOLLOW | O_NONBLOCK` before its type is checked.
Only regular, singly linked files are accepted. FIFOs and devices cannot turn an
evidence read into a blocking stream. Before/after descriptor metadata, the
named file's identity, and the amount of data read must agree. Oversized files
and observed concurrent writes are refused.

The tree scan bounds regular-file count, total bytes, per-file bytes, entry count
(including empty directories), and nesting depth. It does not silently exclude
dotfiles, symlinks, special files, or unreadable entries. Any unsupported entry
rejects the observation. Previously read files and directory membership are
rechecked after traversal.

Python's documentation describes the availability-dependent `dir_fd`,
`follow_symlinks`, descriptor flags, and file metadata used here:
[os interfaces](https://docs.python.org/3/library/os.html). Python `bytes` is an
immutable sequence: [built-in bytes](https://docs.python.org/3/library/functions.html#bytes).

## Consumption is a byte boundary

```python
snapshot = snapshot_file(operator_root, "out.txt")
checked_bytes = read_verified(operator_root, snapshot)
consumer(checked_bytes)
```

The consumer uses `checked_bytes` directly. Reopening `out.txt` later abandons
that guarantee. Returning an open file descriptor instead would also be
insufficient: another writer can alter the same inode. The returned immutable
bytes remain the same even if the path is subsequently replaced or rewritten.

This API does not execute artifact contents. A caller that needs execution,
publication, transfer, or deployment must define and enforce that downstream
operation's own consumption boundary. The evidence gate's `consume_bundle`
combines these byte reads with its run/challenge replay ledger.

## Scope that must remain explicit

These checks do not create an OS sandbox or an atomic filesystem snapshot.
They assume a trustworthy kernel/filesystem and protected collector/verifier
code. Nonhostile, quiescent capture or externally enforced mediation is needed
for a statement about the entire tree at one moment. A change after the final
check is always possible; the API's strong output is the checked bytes, not a
promise about future pathname contents.

Before/after tree observations can expose persistent unlogged file changes.
They cannot reveal a transient write followed by deletion/restoration between
observations, a read-only shadow process, an external service effect, or a
malicious collector that never reports an action. Complete ambient execution
coverage and hostile same-UID process isolation are **NOT YET ACCEPTED**.

Device/inode identity is local to the observed filesystem and run. It is not a
portable identity for copied ZIP contents or another host. Reproduction creates
fresh runtime evidence rather than expecting old device/inode values to match.

This implementation was run on Linux x86_64 with Python 3.12.16. Live macOS,
Windows, network filesystems, mobile runtimes, and malicious-kernel resistance
are **NOT YET ACCEPTED**. Unsupported descriptor capabilities are refused.

## Executed evidence

`trusted-evidence/tests/test_evidence_fs.py` currently runs 35 tests against temporary real files,
directories, symlinks, hardlinks, and FIFOs. Deterministic race injections perform
real filesystem mutations at the descriptor read/binding boundary; they do not
pretend to prove coverage of every possible scheduler interleaving.

The executed cases include identical-byte `os.replace`, same-inode modification,
permission changes, leaf/parent/root/ancestor symlinks, a real `../` escape
target, hardlink aliases, FIFO reads, root/parent replacement during observation,
replacement after descriptor reading, changes to an earlier file during a later
read, and a new unlogged file appearing during tree traversal.

```sh
python3 -B -m unittest discover -s trusted-evidence/tests -p test_evidence_fs.py -v
python3 -I -B mutate_evidence_fs.py --output trusted-evidence/evidence/fs_mutations.json
```

The final mutation run killed **16/16 targeted mutants through test assertion
failures**, with the unchanged 35-test baseline successful. The runner refuses
to count syntax errors, import errors, unexpected test errors, missing mutation
targets, skipped tests, or timeouts as kills. Every mutant runs in a disposable
source tree. The original implementation is not modified.

The initial run retained in `evidence/fs_mutations_initial.json` classified the
off-by-one mutant as `INVALID_TEST_RUN`, because positive cases then expressed a
rejection as an uncaught operational exception. Those positive tests now
explicitly assert that valid inputs must be accepted, converting only the
module's documented rejection exception into a test assertion. Unexpected
Python errors still invalidate a mutation run. The final result and full output
are retained in `evidence/fs_mutations.json`; both runs identify source and test
hashes. This targeted mutation set is not an exhaustive proof of correctness.
