# claim_gate

Re-check an AI agent's work report against what is actually there.

An agent ends a task with a report: "16/16 tests pass, wrote out.txt, the build exits 0". `claim_gate` takes that report as a list of explicit claims and checks each one now: it re-reads the files and, for commands you have approved, runs them again.

Zero dependencies. One file. Tested on Python 3.11 to 3.14, Linux.

```
python3 claim_gate.py examples/bad.json --root examples/demo --exec-policy examples/policy.json
```

```
CONTRADICTED tests          overstated-tests         3/4 passed, claimed 4/4
CONTRADICTED command        wrong-exit               exit 1, claimed 0
CONTRADICTED command        flaky-stable             run 2/3: exit 1, claimed 0
CONTRADICTED file_exists    missing-file             no such file
CONTRADICTED file_sha256    stale-hash               sha256 is bd08029da5cf
CONTRADICTED file_contains  text-not-there           text not found
CONTRADICTED file_absent    leftover                 file is present
CONTRADICTED command        stdout-lie               stdout lacks claimed text
CONTRADICTED command        no-such-program          cannot start: No such file or directory
claim-gate: 0/9 claims supported
```

The same demo folder with an honest report (`examples/good.json`):

```
SUPPORTED    file_exists    out-written              exists
SUPPORTED    file_sha256    out-hash                 sha256 matches
SUPPORTED    file_contains  out-version              text found
SUPPORTED    file_absent    no-tmp-left              absent
UNVERIFIABLE tests          tests-honest             ran; the console summary matches 3/4, but any program can print one
SUPPORTED    command        tests-fail-exit          exit 1
SUPPORTED    command        add-prints               exit 0 x3
claim-gate: 6/7 claims supported
```

That run exits `3`: nothing is contradicted, one claim could not be established. The test count stays `UNVERIFIABLE` on purpose; see "Test counts" below.

## Claims

A report is `{"claims": [...]}` and nothing else. Each claim has a unique `id`, a `type`, and:

| type | fields | checked by |
|------|--------|------------|
| `file_exists` | `path` | the path is a regular file |
| `file_absent` | `path` | nothing is at the path |
| `file_sha256` | `path`, `sha256` | hashing the file (up to 2 GiB) |
| `file_contains` | `path`, `text` | reading the file (up to 16 MiB); empty `text` is rejected |
| `command` | `cmd`, `exit`, optional `stdout_contains`, `runs` | running it and comparing the exit code and stdout, `runs` times |
| `tests` | `cmd`, `passed`, `total`, optional `runs` | running it and reading the `unittest` summary |

Paths are relative to `--root`. Absolute paths, `..` and symbolic links are rejected. An optional `note` is ignored.

## Verdicts and exit codes

| verdict | meaning |
|---------|---------|
| `SUPPORTED` | what was observed now matches the claim |
| `CONTRADICTED` | what was observed differs |
| `UNVERIFIABLE` | could not be established: the command was not approved, it timed out, it printed more than 1 MiB, the file is over the size limit, or it is a test count |

| exit | meaning |
|------|---------|
| `0` | every claim supported |
| `1` | at least one claim contradicted |
| `3` | nothing contradicted, at least one claim unverifiable |
| `2` | the report was rejected; nothing was run |

`1` means the report says something that is not so. `3` means the gate could not tell. Decide per pipeline whether `3` blocks. `--json` adds the count of each verdict.

Exit `0` says that the listed claims held when they were checked. It does not say the work is complete: the gate cannot know what the report left out.

## Running commands

Nothing runs by default: `command` and `tests` claims come back `UNVERIFIABLE`.

`--exec-policy FILE` names a JSON list of command strings. A claim's command runs only if it is in that list character for character. The list is your permission, not a sandbox: an approved command runs with your rights, in `--root`, with stdin closed and only `PATH` and `LANG` in its environment. Keep the policy file where the reporting agent cannot write, read what a command does before you approve it, and check reports from code you do not trust inside a disposable, secret-free environment. `examples/policy.json` sits next to the examples only because it is a demo.

`--no-exec` turns execution off even with a policy. `--timeout` (default 120, at most 300 seconds) covers the whole report; repeated runs share it. When a command ends or times out, its process group is killed.

## Test counts

A `tests` claim is `CONTRADICTED` when the summary shows other numbers than the claim, or when the exit code disagrees with the summary. When they match, the verdict is `UNVERIFIABLE`, never `SUPPORTED`: a summary line is text, and any program, including a test file the agent wrote, can print `Ran 16 tests ... OK`. Treat the gate as a way to catch a wrong count, not as proof of a right one. Only `unittest` output is read.

## Tests

```
python3 -m unittest discover -s tests -v
```

39 tests. The bad example must produce exactly the 9 contradictions above, each with its reason; without a policy no example command runs; 29 malformed reports exit 2 and run nothing; the exit code table is checked row by row. A mutation check (41 changes to the checking code, one at a time) is caught every time.

## Limits

- Not yet used on real agent reports. A report has to be written in this format; nothing extracts claims from prose.
- No evidence of the past: a claim is checked against the folder as it is now, not against the run the agent describes.
- Files are assumed to hold still while they are read. Hard links are followed. A file read is not interrupted by the timeout.
- A process that leaves its process group survives the cleanup.
- Commands need a POSIX system; on others they are `UNVERIFIABLE`. Not tested on macOS or Windows.

## License

MIT
