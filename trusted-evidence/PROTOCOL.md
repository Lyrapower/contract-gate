# Evidence protocol v1

This is an application evidence protocol with an external trust root. It does
not infer authority or execution coverage from a log's own declarations.

## Operator policy

The policy has exactly these fields: `schema` (`contract-gate/policy/v1`),
`run_id`, 64-hex `challenge`, `contracts_sha256`, `root` (`dev`, `ino`),
`claim_scope` (`declared-artifacts`), ordered `required_calls`, `artifacts`,
`allowed_write_paths`, and `valid_until_ns`.

Each planned call is exactly `call_id`, `tool`, `args`. IDs are unique. Every
artifact path maps to exactly `sha256` and `size`, fixed by the operator before
execution. `allowed_write_paths` exactly equals that artifact path set. No
post-hoc expected hash can redefine success. Strict v1 supports one successful
write per artifact; dynamic replanning/retries require a new externally approved
policy and fresh challenge rather than a weakened interpretation.

Paths are canonical relative POSIX paths without empty, dot, parent, backslash,
NUL or absolute components. File identities contain exactly path, SHA-256, size,
device, inode, nanosecond modification/change times, permission mode and link
count. Only regular singly linked files qualify.

## Events and collector seal

The bundle has exactly `schema`, `run_id`, `challenge`, `policy_sha256`, `events`,
and `seal`. Each envelope has `body` and `mac`. Event bodies have exactly `seq`,
`previous`, `run_id`, `challenge`, `kind`, `source`, and `payload`.

| Kind | Authenticated role | Purpose |
| --- | --- | --- |
| `start` | collector | Policy/contracts/root binding, baseline tree, broker-observed coverage |
| `grant` | authority | Exact planned operation and validity interval |
| `dispatch` | collector | Actual call identity, consumed grant, dispatch time |
| `result` | collector | Successful result, effect paths and measured written identities |
| `verify` | verifier | Declared read-only verifier call, completed write call, independent exact-byte predicate result |
| `claim` | collector | Recorded completion claim; never sufficient without all other checks |
| `end` | collector | Complete call/result inventory, zero pending/dropped events, final tree |

Sequence starts at zero; the first previous digest is 64 zero characters.
Every later previous digest is SHA-256 of the preceding complete envelope.
Exactly one start and one end bracket the stream. The separate collector seal
contains exactly kind `seal`, run/challenge/policy digest, event count, final
head, and boolean `closed: true`.

Canonical JSON is sorted-key, compact, ASCII-escaped JSON with finite numbers
only. Duplicate JSON keys, non-string object keys, unsupported object types,
excessive depth/size, and out-of-range integers are rejected. Authentication is
standard HMAC-SHA-256 over the fixed protocol domain, role label and canonical
body. The key mapping is supplied separately by the operator; the bundle cannot
supply or select a trust root. The verifier uses constant-time tag comparison.

## Verification and legacy integration

The strict verifier authenticates the lifecycle, binds it to the external plan,
checks all grants, pairs dispatches/results, requires success of every planned
operation, and ensures every write has independent verification on the same
inode/bytes after the write. It invokes the unchanged legacy checker on the
validated call projection and rejects any legacy violation.

Before returning a scoped result it compares the baseline/final regular-file delta to
observed write paths, compares written and verified identities to the sealed
final inventory, and independently rereads the current regular-file inventory.
Missing artifacts and unexpected persistent regular-file effects fail.
Directory bindings are checked while reading; stable empty-directory-only and
directory-permission changes are outside the retained inventory and remain
NOT YET ACCEPTED. External/irreversible side effects cannot
be accepted by local byte predicates.

Raw Claude/MCP reports have a different schema and carry
`trusted_collection: false`. They are explicitly rejected as an untrusted import,
never wrapped into an authenticated bundle by a user-facing signing command.

## Version and error behavior

Unknown versions and coverage guarantees return `NOT YET ACCEPTED`. Malformed
or unavailable prerequisites return `BLOCKED`. Contradictory or unauthenticated
evidence returns `REJECTED`. Only completed implemented checks return
`VERIFIED_SCOPED`. Consumers should inspect `accepted` and the exact scope rather
than string-match a tool's ordinary output text.

The format exposes precise refusal reasons for audit and tests. The original
contract-gate CLI retains its original exit codes and does not parse this format.
