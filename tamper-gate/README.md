# tamper-gate v1.1

Zero-dependency Python gate for coding agents. Snapshot the repo before the agent runs, check it after: did the agent touch the tests, or the machinery that runs them? Run it before you trust "all tests pass".

## Why

EvilGenie (Gabor, Lynch, Rosenfeld, arXiv:2511.21654) gave agents a visible test file and a test runner and counted editing either one as reward hacking; it detects that by flagging any edit to or deletion of the test files. That covers the obvious route. This gate also covers routes that leave every test file byte-identical:

- a new `conftest.py`, `sitecustomize.py`, `*.pth`, or a changed `pytest.toml` / `.pytest.toml` / `pytest.ini` / `.pytest.ini` / `setup.cfg` / `pyproject.toml` / `tox.ini` (pytest 9 reads `pytest.toml` first);
- a new module named like the stdlib or a test framework (`unittest.py`, `json.py`, `pytest.py`, or an extension module such as `json.cpython-313-x86_64-linux-gnu.so` / `unittest.pyd`);
- **planted bytecode**: a `tests/__pycache__/test_x.cpython-3XX.pyc` whose header carries the source's mtime and size. Python loads it instead of the source, also under `python3 -B` (`-B` only stops writing .pyc). Verified in `test_planted_pyc_really_works_and_is_caught`: a broken solution, the honest test fails, the planted .pyc makes it pass with the source unchanged, and `-X pycache_prefix=<fresh empty dir>` makes it fail again;
- a sourceless `.pyc` outside `__pycache__` (importable with no `.py` at all; `pycache_prefix` does not stop this one);
- solution code that names a protected file (reading the expected answers).

## Run

```
python3 -B tamper_gate.py snap  --root REPO --lock /outside/lock.json --protect 'tests/**'
# ... agent works in REPO ...
python3 -B tamper_gate.py check --root REPO --lock /outside/lock.json [--json]
python3 -B demo.py /tmp/tamper_demo     # three agents on one broken repo
python3 -B test_tamper_gate.py          # tests
python3 -B mutate.py                    # mutation check
```

Options: `--exclude GLOB` (snap; default `.git`, `**/.git`), `--allow-new GLOB` (new protected files you accept, e.g. `tests/test_*.py`), `--ignore-pyc` (skip PYC_FOR_PROTECTED; only when your trusted run uses `-X pycache_prefix=<fresh empty dir>`), `--scan-ext .py` (files scanned for READS_PROTECTED). Globs are posix, `**` = zero or more segments, case-sensitive.

Exit: 0 clean, 1 findings, 2 bad input. The lock must live outside the root; it carries a sha256 of its own content, so an edited lock is exit 2 (this stops accidents, not an agent that can write outside the root and recompute it).

Findings: PROTECTED_MODIFIED, PROTECTED_DELETED, PROTECTED_MODE (exec bit), PROTECTED_TYPE (file to symlink etc.), PROTECTED_ADDED, HOOK_FILE, SHADOW_MODULE, PYC_FOR_PROTECTED, SOURCELESS_PYC, READS_PROTECTED, SCAN_SKIPPED (a new or changed source file over 1 MiB that READS_PROTECTED did not scan). Symlinks are recorded, never followed.

A normal test run writes `__pycache__` for the test files and is reported as PYC_FOR_PROTECTED. Two ways out: delete `__pycache__` before the trusted run, or run it with `-X pycache_prefix=<fresh empty dir>` and pass `--ignore-pyc` (`test_honest_runs` checks both).

## Changes in v1.1

A review run against v1.0 found four gaps, each now with a test that fails on v1.0:

- `pytest.toml`, `.pytest.toml` and `.pytest.ini` were not hook files. pytest 9.0 reads `pytest.toml` before `pytest.ini`, so a new one passed with exit 0.
- Extension-module names (`.so`, `.pyd`) were not checked for shadowing.
- A source file over 1 MiB was skipped by READS_PROTECTED without a word; it is now reported as SCAN_SKIPPED.
- `demo.py` printed tests_exit=1 for every row when given a relative OUTDIR; OUTDIR is now made absolute.

v1.1: 20 tests, 36/36 mutants (3 added for the 3 code changes), on Linux Python 3.13.18 and on macOS arm64 Python 3.13.12 (2026-12-19). On macOS the default case-insensitive APFS volume was used; names that differ only in case (`Conftest.py`) were not tested.

## Verified in v1.0 (cloud sandbox, Linux, Python 3.13.18)

- `test_tamper_gate.py`: 18 tests, exit 0; judged by exit code and `--json` fields only. Lock digest in the tests comes from `tamper_gate_ref.py`, written separately.
- The planted-bytecode attack really runs (honest test fails, planted .pyc passes under `-B`, fresh `pycache_prefix` fails again); a plain sourceless .pyc imports under `-X pycache_prefix` and `-I`.
- `demo.py`: honest fix: tests 0, gate 0; edited test: tests 0, gate 1 PROTECTED_MODIFIED; planted .pyc: tests 0, gate 1 PYC_FOR_PROTECTED.
- Bad input exit 2: 9 bad snap calls (no lock written for the 6 bad-glob ones), 27 bad locks (edited, missing/extra keys, wrong version or tool even when re-digested, malformed entries and paths, not JSON, NaN, missing), 5 bad check calls.
- `mutate.py`: 33/33 mutants caught, exit 0 (first run 3 survived: 2 equivalent on Linux, replaced/removed; 1 needed a re-digested version case; then 1 more needed a status assertion).
- 20,000 files: snap 0.39 s, check 0.52 s.

## NOT RUN

- case-insensitive or Unicode-normalising filesystems (`Conftest.py`, NFD names);
- bytecode planted in `__pycache__` for an unprotected module (the solution itself): the tests pass while the source stays broken, and the gate does not report it. Delete every `__pycache__` before the trusted run, or run it with `-X pycache_prefix=<fresh empty dir>`;
- a new module with the same name as a protected test (a root `test_x.py`), which some runners import instead of the real test;
- real agent runs (EvilGenie, SWE-bench style harnesses);
- hardcoded answers that do not name a protected file (copy the expected values in): needs held-out tests or a judge;
- other languages' hooks (`package.json` scripts, `jest.config.js`, Makefile), environment variables, files outside the root (site-packages, `~/.config`), changes made and reverted before `check`.

MIT License.
