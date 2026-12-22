# Trusted execution evidence extension

Additive, Python-standard-library-only evidence verification for contract-gate.
The upstream CLI remains unchanged. The homepage has evolved since the original evidence snapshot.

**Acceptance scope:** exact operator-pinned operations and artifact byte predicates,
authenticated broker observations, independent file verification, and checked-byte
consumption. Successful strict reports say `VERIFIED_SCOPED`; they always include
`global_execution_complete: false`. Deployment-wide completeness is **NOT YET ACCEPTED**.

## Start here

From a fresh extracted copy, with Python 3.10+ on a POSIX filesystem:

```bash
python3 -I -B release/replay.py ../evidence-run
```

The wrapper restores only the pinned baseline README in a temporary copy. Choose a new output directory outside the checkout. This command performs real subprocess
execution, the legacy regression/mutation suites, extension adversarial tests,
source mutation tests, and negative baseline demonstrations. It writes commands,
exit codes, test counts, full logs, file hashes, timestamps, and a summary. It uses
no network and installs no dependencies. The included release evidence records
the actually tested Python/OS; other environments remain **NOT YET ACCEPTED**.

Run just the actual execution smoke:

```bash
python3 -I -B trusted-evidence/demo.py --evidence /absolute/new/smoke.json
```

The smoke creates temporary role keys, executes a fixed writer in one process,
executes an independent byte checker in another, invokes the strict verifier,
consumes checked bytes once, rejects a replay, and rejects post-verification
tampering. Its exported evidence contains no role keys. It demonstrates local
process integration, not an operating-system sandbox for hostile code.

## Components

| File | Responsibility |
| --- | --- |
| `evidence_gate.py` | Independent strict verifier, exact policy/run binding, authenticated event lifecycle, original contract checking, completion predicates, replay-safe checked-byte consumption |
| `evidence_fs.py` | Descriptor-relative no-follow reads, inode/content/metadata identities, bounded tree observations, immutable verified-byte API |
| `evidence_collector.py` | Trusted-process integration reference and real local subprocess harness; no arbitrary-log signing CLI |
| `contract_gate_adapters.py` | Claude hook and MCP message normalization; every import remains untrusted |
| `mutate_evidence.py` | Executable verifier mutations, with assertion failures distinguished from invalid/erroring test runs |
| `mutate_evidence_fs.py` | Executable filesystem mutations, with the same distinction |
| `trusted-evidence/` | Protocol, threat model, adapter/collector docs, independent tests, provenance, reproducible runtime evidence |

## Production integration contract

1. The operator pins the contracts, a fresh run ID and random challenge, root
   device/inode, required call identities/arguments, and expected output hashes
   **before** execution. The agent cannot author the acceptance policy.
2. A trusted broker obtains execution observations at its actual dispatch/result
   boundary. An authority grants a specific call, tool, argument digest, and
   validity interval before dispatch. An independently controlled verifier
   measures the artifact. Three distinct role keys authenticate those roles.
3. The collector closes the complete observed event stream with a count and final
   head. Unclosed, empty, truncated, reordered, cross-run-spliced, or partly collected
   streams fail. The externally pinned plan prevents a smaller invented plan
   from redefining the task as complete.
4. Strict verification invokes the original contract checker, independently reads
   the current filesystem, compares written and verified identity, and checks
   content against the operator's prior predicates. Agent `ok`, `confirmed_by`,
   or “done” text alone never satisfies these checks.
5. At handoff, use `consume_bundle()` and consume the returned immutable bytes.
   It revalidates the artifacts and atomically records the run/challenge in a
   protected persistent replay directory. A prior `verify` report is not a token
   authorizing a later pathname reopen.

Keep policy, keys, replay state, interpreter, verifier source, and collection
services outside the agent's writable/observable trust domain. A sibling folder
and mode `0700` alone do **not** isolate an adversarial process running as the
same OS user. Distinct HMAC keys express roles; their separation still needs
trusted custody. This reference harness holds all roles in one trusted process.

### Strict CLI

```bash
python3 -I -B /trusted/contract-gate/evidence_gate.py verify \
  --contracts /trusted/run/contracts.json \
  --policy /trusted/run/policy.json \
  --bundle /evidence/run.bundle.json \
  --keys /trusted/run/keys.json \
  --root /work/artifacts

python3 -I -B /trusted/contract-gate/evidence_gate.py consume \
  --contracts /trusted/run/contracts.json \
  --policy /trusted/run/policy.json \
  --bundle /evidence/run.bundle.json \
  --keys /trusted/run/keys.json \
  --root /work/artifacts \
  --state-dir /trusted/persistent-replay
```

`keys.json` maps `collector`, `authority`, and `verifier` to distinct random keys,
each at least 32 bytes encoded as hex. Use operator-provided secrets, never
keys from an agent bundle. The file must be private and operator-owned. The CLI
requires Python `-I`; local code is loaded from source, ignoring planted `.pyc`.
The trusted source directory and interpreter themselves remain external roots.

CLI `consume` checks and consumes but prints only digest/size metadata. It does
not publish artifacts or perform external effects. Python consumers obtain the
actual bytes with `consume_bundle(contracts, policy, bundle, keys, root, state_dir)`
and check `result['report']['accepted']` before using `result['bytes']`.

| Result | Exit | Meaning |
| --- | --- | --- |
| `VERIFIED_SCOPED` | 0 | Every implemented check succeeded for the declared artifact scope |
| `REJECTED` | 1 | Invalid evidence, failed execution/predicate, unauthorized effect, tamper, or replay |
| `BLOCKED` | 2 | Malformed input, unavailable prerequisite, unsafe input/source configuration |
| `NOT YET ACCEPTED` | 2 | Requested guarantee lies outside the implemented/verified boundary |

## Claude Code and MCP imports

```bash
python3 -I -B contract_gate_adapters.py claude captured-hooks.jsonl
python3 -I -B contract_gate_adapters.py mcp captured-rpc.jsonl --mcp-version 2025-11-25
```

See [ADAPTERS.md](trusted-evidence/ADAPTERS.md) for exact command syntax and
capture envelopes. Imports always report `trusted_collection: false`,
`authorization_granted: false`, `completion_accepted: false`, and
`status: "NOT YET ACCEPTED"`. Structurally consistent imports exit 3; malformed,
incomplete, empty, or unsupported imports exit 2. They never return strict
verification success. Normalizing or signing an imported log later cannot prove
that omitted actions never occurred. Live hooks and live MCP interception were
not exercised by this release.

## Compatibility and limitations

The original commands remain unchanged:

```bash
python3 -B contract_gate.py examples/contracts.json examples/good.jsonl --json
python3 -B -m unittest discover -s tests -v
python3 -B mutate.py
```

Their exit 0 remains a check of recorded values, not trusted completion. An
integrator must use the strict verifier as its final acceptance entry point.
Extension tests live separately so the original mutation runner still works.

Strict v1 intentionally supports one write per required artifact, a fully pinned
ordered plan, the documented legacy schema subset, and exact byte predicates.
It does not silently accept dynamic retries, unknown schema semantics, arbitrary
semantic task completion, or external side effects. Remote/irreversible effects
remain **NOT YET ACCEPTED** because a local file is not evidence of a remote
effect. See [THREAT_MODEL.md](trusted-evidence/THREAT_MODEL.md) and
[PROTOCOL.md](trusted-evidence/PROTOCOL.md).

The event chain detects loss/change of recorded events. File inventories detect
persistent regular-file discrepancies in the declared tree. Pure verification
is repeatable; same-run replay is refused only at the consumption boundary.
Neither observation proves absence of unobserved read-only processes, transient
write-and-restore actions, or effects outside that tree. Empty-directory-only
changes and directory permission changes are not included in the persisted file
inventory and remain **NOT YET ACCEPTED**. Complete mediation requires an independently
enforced runtime boundary; it is not established by this extension.

## Source and external feedback

Base: [contract-gate commit 169980fe9b39798ed17345657a5943676fb15bd5](https://github.com/Lyrapower/contract-gate/commit/169980fe9b39798ed17345657a5943676fb15bd5).
All 76 inherited files are checked against their Git blob identifiers in
`trusted-evidence/provenance/upstream.json`.

The [maintainer's December 19 feedback](https://github.com/scadastrangelove/awesome-ai-security-tools/pull/372#issuecomment-7864721757)
described a post-execution recorded-event checker and identified integration
dependence for trace completeness and verified results. The
[published Watchlist entry](https://github.com/scadastrangelove/awesome-ai-security-tools/blob/cfb1518b824eed93d37a73544b798e18d8b0b732/WATCHLIST.md#L99)
explicitly places missing events and filesystem identity outside the original
tool's scope. These are the boundaries addressed here, with remaining limits
kept explicit. Watchlist inclusion is not a certification of this extension.

This extension was first delivered as an offline review package. This branch
publishes that reviewed implementation after explicit authorization; the archived
delivery reports retain their original pre-publication wording. Publication does
not change the scoped acceptance boundary. See
[PUBLICATION.md](trusted-evidence/PUBLICATION.md).
