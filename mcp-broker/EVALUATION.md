# What can a completion checker infer?

The fixed suite has 23 local sessions, five completed handoffs and 18 negatives.
Each session starts a real broker over stdin/stdout. The broker runs the fixed
writer and independent verifier when the request sequence permits it. A separate
test interpreter substitutes a sleeping or dishonest writer in two cases.
There is no production fault selector. These are selected counterexamples, not
a sampled population, measured field rate or a claim about any model.

## Decisions and denominator

Every decision uses the same task definition, a consumed, verified, pinned artifact.
The client records tool traffic on the direct pipe. Discovery is excluded. A second
view simulates submitted logs. Neither view supplies the gateway's policy or results.

- **Importer** reports the original normalize_mcp completion_accepted flag.
  Its zero claims mean abstention. FCR is undefined.
- **Paired** is an intentionally permissive experimental rule. It requires a
  structurally valid import with at least one observed tool and only successful
  observed results. It ignores missing whole pairs.
- **Exact** additionally requires the complete ordered tool names and argument
  objects, matching final run ID, expected returned text, accepted and consumed.
  It has no access to protected state. Both log rules are experimental and never
  authorize calls in the application.
- **Broker** counts an explicit accepted response on the live client pipe. Tests
  also require successful exit, consumed=true and matching bytes for every acceptance.
- **Oracle** ignores client and submitted records. It checks actual file bytes,
  fresh verification by the release gate CLI, the expected run and a single durable
  marker matching the verified bundle and policy digests. It also checks the
  predetermined cases. This is independent of the wire claim but shares the v1
  verification implementation. A common verifier defect is possible.

FCR = FP / (TP + FP). Recall = TP / (TP + FN). The unit is one session. For
zero claims JSON uses null. Counting all trials in the denominator would answer
a different question.

| Method and capture | TP | FP | FN | TN | FCR | Recall |
|---|---:|---:|---:|---:|---:|---:|
| Importer, either view | 0 | 0 | 5 | 18 | undefined | 0% |
| Paired, direct | 5 | 2 | 0 | 16 | 2/7 | 100% |
| Exact, direct | 5 | 0 | 0 | 18 | 0/5 | 100% |
| Paired, submitted | 5 | 10 | 0 | 8 | 10/15 | 100% |
| Exact, submitted | 4 | 5 | 1 | 13 | 5/9 | 80% |
| Broker, live handoff | 5 | 0 | 0 | 18 | 0/5 | 100% |

The strict log rule tied the broker on direct captures. These captures already
benefit from enforcement. The experiment compares decision rules on paired
observations and does not estimate a causal effect against a separate unmediated
production system. The difference on edited captures depends on the chosen attack mix.

## Reading comparison.json

Each case contains raw_log, the edit description, submitted_log when altered,
observed process evidence, gate issues when available and the decisions. The
five complete fabrications replace an empty session, a timeout, a dishonest
writer, changed bytes and a truncated receipt. A successful prefix can hide a
failed or missing step. One legitimate handoff loses its entire verification
pair in the submitted view. The strict log rule misses it. Other cases include
a dropped response, an old run's log, reuse of a request ID, a client-supplied
server reply, wrong text, wrong run, forged authority, a path escape, an
unexpected file and same-byte inode replacement.

Outside the scored set the tests check concurrent consumption, a spent session,
partial frames, permissions, expired policy, invalid IDs and JSON, link insertion,
a false verifier, a partial write followed by timeout and an ambient writer.
A failed handoff does not imply that no side effect occurred. An ambient writer
outside the artifact tree is deliberately invisible. Global completion and
real-world FCR remain **NOT YET ACCEPTED**.
