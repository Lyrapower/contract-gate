# Trust boundary and acceptance model

## Trusted inputs and actors

The verifier trusts its interpreter and source, the OS/filesystem primitives,
operator-supplied policy and contracts, the three role keys, its current clock,
and persistent replay state. The caller must protect these from the agent. The
kernel/root administrator, a compromised verifier, or a holder of a role key can
invalidate that role's assertions; this package does not claim to protect
against those trust-root compromises.

Agent prose, imported Claude/MCP logs, result payloads, path strings, claimed
identities, and a completion report are untrusted until the specific applicable
checks succeed. A cryptographic tag authenticates the protected role's statement;
it does not make an inaccurate observation true. The reference collector must
be deployed at the execution boundary, never used as an agent-controlled signing
oracle. HMAC uses Python's established standard-library implementation; no new
cryptographic algorithm is introduced. HMAC is shared-secret authentication,
not publicly verifiable attribution or nonrepudiation.

## Six requested threats

| Threat | Implemented evidence/check | Honest residual boundary |
| --- | --- | --- |
| Missing events | Externally pinned call plan; sequence/previous digest; authenticated count/head seal; exact dispatch/result inventory; no pending/dropped events; persistent regular-file inventory delta | No hash chain reveals an event the collector never observed; transient/reverted, directory-only and outside-tree effects need additional mediation |
| Empty trace | Nonempty required plan/artifact predicates; start/end/claim lifecycle; every expected result and verification required | A genuinely read-only/no-op task is outside strict v1; it is not accepted by weakening the nonempty requirement |
| Forged authorization | Separate authority role; exact run/challenge/tool/argument digest/call ID; validity interval at dispatch; prior event; unique consumed grant | Human identity/authentication and authority-service deployment must be provided externally; the demo grants an explicit operator-pinned local operation |
| File identity replacement | Device/inode/size/mtime/ctime/mode/link count plus SHA-256; no-follow component traversal and descriptor/path checks; root identity | Requires working POSIX/kernel semantics; same-UID/root compromise and malicious filesystem implementation are outside scope |
| Tamper after verification | Current regular-file inventory comparison; repeat identity+content read at consumption; immutable bytes; atomic replay marker | Verification does not freeze the file. Consumers reopening a pathname abandon this guarantee. Multi-file scans are not an atomic filesystem snapshot; directory-only metadata is not persisted |
| False completion | Actual successful subprocess observations; independently measured artifacts; operator-pinned expected digest+size; declared read-only verifier; completed expected plan; original contract rules | Arbitrary semantic correctness, actual remote effects, and global process completion remain NOT YET ACCEPTED |

## Other bypasses exercised

Tests cover role confusion, wrong/short/reused keys, run/policy/contract swapping,
authentic but semantically incomplete receipts, reordering/truncation/splicing,
duplicate IDs, late or expired authorization, mismatched arguments, false or
premature claims, negative verifier results, missing artifacts, persistent
shadow files, changed protected inputs, symlink/hardlink/FIFO behavior, directory
rebinding, resource limits, malformed/duplicate-key JSON, replay races, and
malicious Python import context. Mutations disable implementation checks and
rerun actual tests; syntax errors, import failures, timeouts and ordinary test
errors are not counted as valid kills in the new mutation runners.

## What a successful report says

`VERIFIED_SCOPED` means the exact operator-pinned plan and artifact predicates
are consistent with authenticated observations and the filesystem measurements
made in this run, under the stated trust assumptions. `global_execution_complete`
is always false. A downstream system must not translate this into an unconditional
“all work complete” statement.

The reference process harness executes actual code and records actual results.
Separate processes, scrubbed environment variables, and closed inherited file
descriptors reduce accidental contamination; they do not isolate hostile
same-UID processes. All demo roles are within one trusted test harness.
Multi-service key separation is a deployment obligation, not a demonstrated
property of the demo.

## Consumption and crash behavior

`verify_bundle()` is read-only and repeatable. `consume_bundle()` reruns
verification, rereads each exact identity, returns immutable bytes, and uses an
atomic exclusive-create marker keyed by run ID/challenge. Only one concurrent
consumer can succeed against one protected persistent state directory. A crash
after marker creation can burn the challenge; it must fail conservatively.
Changing or clearing the replay directory resets the protection and is an
operator action, never an agent option.

The CLI consumes and reports byte digests; it does not deliver those bytes to a
remote service. Use the Python API to obtain bytes for an application-specific
consumer. No claim is made about what that consumer subsequently does.

## Evidence publication

Archived runtime reports contain actual commands, return codes, test counts,
source digests and logs. They are reproducible test artifacts, not third-party
certification. Ephemeral HMAC keys are excluded. Archived HMAC envelopes cannot
be publicly authenticated without the relevant protected key; reproducing the
test creates fresh keys and validates a fresh run. Source/file checksums detect
package corruption relative to the manifest, but an untrusted party who can
replace both files and manifest can replace that assertion as well.

## Explicit NOT YET ACCEPTED capabilities

- Real Claude Code hook deployment and hook failure enforcement.
- Real MCP transport interception, remote server provenance or complete delivery.
- Hostile same-UID agent isolation; complete broker/OS mediation.
- Detection of every transient, reverted, read-only or outside-tree action.
- Empty-directory creation/deletion and directory permission changes as task
  effects. Directory bindings are checked during reads, but only regular-file
  entries are retained in the before/after inventories. A real reproduction of
  this scope limit is included in the runtime evidence.
- Actual remote writes, irreversible effects or arbitrary semantic task completion.
- Multi-service independently administered signing authorities.
- Cross-platform claims beyond the actual runtime recorded in release evidence.
- Large-trace performance claims; unsupported filesystems; live production load.

These limits are machine-visible or explicitly documented; no simulated adapter
fixture is described as a live agent integration.
