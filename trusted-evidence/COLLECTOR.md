# Trusted collector reference and real local smoke

`evidence_collector.py` supplies an operator-trusted Python integration API and a
small executable demonstration. It uses only the Python standard library and
never executes a command obtained from an imported trace.

## What the real demo executes

```bash
python3 -I -B trusted-evidence/demo.py --evidence /tmp/contract-gate-smoke.json
python3 -m unittest discover -s trusted-evidence/tests -p test_collector.py -v
```

The demo creates fresh temporary artifact and trust directories, generates three
distinct random role keys, and pins contracts, an exact two-call plan, root
identity, expected output size, and expected content digest **before execution**.
The protected-directory layout is a reference configuration, not hostile same-UID
isolation.

A fixed writer runs in a real subprocess with isolated Python startup, a minimal
environment, closed inherited descriptors, and an actual timeout. Its local write
requires an exact, run-bound authority grant. The demonstration authority permits
only the operation already selected in the operator's policy; **no interactive
human confirmation is asserted**.

A second fixed subprocess independently opens the resulting file, observes its
identity and bytes, and evaluates the externally pinned byte predicate. It does
not accept the writer's success message as a predicate result. This child performs
read-only operations in its source code; the demo does not enforce an OS read-only
capability boundary against hostile replacement code.

The trusted harness records start, authority grant, writer dispatch/result,
verifier dispatch/result, verifier-role evidence, claim, and end. It closes the
collector seal and invokes the real `evidence_gate.py` CLI. The command also checks
actual consumption, same-state replay rejection, and rejection after file bytes
change following a successful verification. The JSON export contains command
arguments, stdout/stderr, elapsed times, actual return codes, signed events,
policies, and verifier reports. No secret role keys are exported.

`smoke_assertions_met` describes only those executed local checks. The verifier's
accepted status is `VERIFIED_SCOPED`, with `global_execution_complete: false`.

## API

```python
from evidence_collector import Recorder, run_demo, public_evidence

# The work directory must be absent or empty. This runs actual child processes.
demo = run_demo("/tmp/my-fresh-contract-gate-run")
if not demo["report"]["accepted"]:
    raise RuntimeError(demo["report"])

# Key-free evidence is exportable; demo["keys"] and paths["keys"] are private.
exportable = public_evidence(demo)
```

`run_demo()` returns a valid, unconsumed run so an integration test can exercise
its own handoff. Its dictionary includes `root`, `trust_dir`, `state_dir`,
`keys`, `contracts`, `policy`, `bundle`, `report`, `paths`, and `runtime`.
`run_gate_cli(demo, "verify")` and `run_gate_cli(demo, "consume")` invoke the real
CLI and return captured runtime results.

The top-level demo script uses temporary directories and deletes its keys on exit.
A direct `run_demo()` caller owns cleanup of the directory it selected. Do not add
its `trust/keys.json` or replay state to ZIPs, repositories, or evidence reports.
Historical key-free evidence records an observed run. Reproduction generates a
fresh run, challenge, inode identities, keys, and corresponding evidence rather
than claiming old host-local inodes are still present.

## Recorder boundary

`Recorder(policy, keys)` constructs a chained event stream. `append(kind, payload)`
fixes the signing role from the event kind; a payload's claimed `source` cannot
change that role. Exactly one initial start is required, end closes appends, and
`finish()` refuses unclosed or already-finished streams. Payloads, returned events,
and the external policy are detached to prevent mutable aliases changing already
recorded evidence. The full verifier still checks payload semantics, roles,
plan coverage, authority scope, and actual artifacts.

The API intentionally has **no agent-facing or imported-log signing CLI**.
It is for code inside the trusted collector boundary. Calling `append()` with
self-reported agent data would only authenticate that data's bytes. It would not
prove the claimed execution occurred or establish collection completeness.

The reference harness owns all three role keys. Distinct keys and domain-bound
roles prevent accepting one role's tag as another; they do not provide independent
administrative control when one process owns all keys. An actual deployment needs
separate protected authority/verifier services or an equivalently justified trust
boundary. The low-level API must not be exposed as an unrestricted signing RPC.

## Explicitly NOT YET ACCEPTED

- Isolation from a hostile process running under the same OS user.
- Separate administrative control of collector, authority, and verifier keys.
- Live Claude Code hook enforcement or MCP transport interception.
- Complete observation of shell children, remote side effects, other executors,
  transient writes restored between observations, or activity outside the declared
  artifact root.
- Detection of directory-only effects such as empty-directory creation/removal or
  directory permission changes; authenticated inventories cover regular files.
  An accepted declared-artifact report must not be read as full filesystem-change
  coverage.
- Arbitrary program sandboxing, universal process-tree supervision, or durable
  cross-host authority/replay-state management.

The executed demo validates the isolated Python invocation path, fixed local
writer, independent measurement subprocess, actual verifier CLI, replay state,
and checked-byte handoff semantics within their stated scope.
