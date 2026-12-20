# Claude Code and MCP import interfaces

**Imported logs always return `NOT YET ACCEPTED`.** Their `trusted_collection`,
`authorization_granted`, and `completion_accepted` fields are always false.
`structurally_valid` reports only parsing and observed request/result correlation.
It does not establish authenticity, completeness, authorization, or actual effects.

The adapters are additive, standard-library Python. They do not change
`contract_gate.py`, install hooks, contact services, execute tool inputs, or read a
`transcript_path` supplied by a record. Their schema is
`contract-gate.untrusted-import/v1`, deliberately separate from trusted bundles.
No adapter method exposes a signer or creates a trusted execution receipt.

## Interfaces

```python
from contract_gate_adapters import load_jsonl, normalize_claude, normalize_mcp

hooks = normalize_claude(load_jsonl("claude-hooks.jsonl"))
rpc = normalize_mcp(load_jsonl("mcp-capture.jsonl"),
                    protocol_version="2025-11-25")
# Inspect report["issues"], report["observations"], and report["calls"].
# Never turn report["structurally_valid"] into an acceptance decision.
```

The APIs accept iterables of JSON objects and detach their normalized values from
caller-owned mutable objects. Imported candidate calls retain arguments and
results for syntax inspection; they are not converted into trusted events or
legacy grants. Do not treat their contents as safe commands or file paths.

CLI examples, run from the repository root:

```bash
python3 contract_gate_adapters.py claude trusted-evidence/adapter-fixtures/claude_normal.jsonl
python3 contract_gate_adapters.py mcp trusted-evidence/adapter-fixtures/mcp_2025_normal.jsonl --mcp-version 2025-11-25
python3 contract_gate_adapters.py mcp trusted-evidence/adapter-fixtures/mcp_2026_normal.jsonl --mcp-version 2026-07-28
python3 -m unittest discover -s trusted-evidence/tests -p test_adapters.py -v
```

A structurally consistent import exits **3**, still `NOT YET ACCEPTED`. A malformed,
empty, unsupported, orphaned, or incomplete import exits **2**. There is no
verification-success exit 0. Output goes to stdout; redirects are an operator
choice. Input must be a regular UTF-8 JSONL file. Blank records, duplicate JSON
keys, nonfinite numbers, over 64 nesting levels, over 1 MiB per record, over 32 MiB
in total, and over 10,000 records are rejected. These are ingestion limits, not
service-level resource isolation guarantees.

## Claude Code hook input

Supply each hook's input JSON as one record. Correlation uses session ID, a tagged
main/explicit-agent scope, and tool-use ID. The adapter handles `PreToolUse`,
`PostToolUse`, `PostToolUseFailure`, and `PermissionDenied`; it preserves supported
lifecycle events as observations. Changed pre/post tool names or arguments are
flagged even when a legitimate rewrite could explain them. Missing results,
repeated IDs, orphan results, unknown events, and background work at Stop produce
issues. `permission_mode`, a supplied `allow`, `trusted`, `source`, or `role` label
never creates authorization. `Stop`/`TaskCompleted` remain claims.

The official [hook reference](https://code.claude.com/docs/en/hooks) documents:
pre/post tool IDs; separate failure and denial events; interruption-related gaps;
background work at Stop; and writes through Bash or external processes that do
not trigger an Edit/Write matcher. Hook failures may allow execution unless
configured to block. Async hooks cannot enforce a decision. Stop continuation
limits and structured-output behavior prevent treating Stop as an acceptance
barrier. Verify those behaviors against the installed Claude Code version.

**Live Claude Code hook enforcement: `NOT YET ACCEPTED`.** Tests use explicitly
synthetic input records. There is no claim that a real Claude session was captured.

## MCP transport observation wrapper

Each JSONL record uses this adapter-specific wrapper, not an MCP wire schema:

```json
{
  "connection_id": "capture-session-1",
  "direction": "client_to_server",
  "message": {
    "jsonrpc": "2.0",
    "id": 7,
    "method": "tools/call",
    "params": {"name": "write_file", "arguments": {"path": "/example/out.txt"}}
  }
}
```

For the response, retain the connection ID and use `server_to_client`. Capture
connection identifiers must be scoped by the host's transport/session lifecycle.
The wrapper fields are still untrusted when imported. Correlation separates
connection, direction, and the typed request ID: integer `1` is distinct from
string `"1"`, and booleans/null are rejected. Legacy request-ID reuse is rejected;
2026-07-28 permits reuse only after the previous response, tracked as a new
generation. Both protocol errors and `isError: true` remain failure claims.

Choose the version from collector configuration. The default is explicitly pinned
to 2025-11-25, not auto-detected. Supported envelopes include 2025-03-26,
2025-06-18, 2025-11-25, and 2026-07-28; this is a narrow correlation adapter, not a
full implementation or certification of those specifications. Under 2026-07-28,
required request metadata and `resultType` are checked; `input_required` remains
incomplete. Unknown result types fail conservatively. Earlier revisions permit
an absent `resultType` as complete at the protocol layer only.

Primary sources, retrieved on 2026-12-20:

- [2025-11-25 message IDs and envelopes](https://modelcontextprotocol.io/specification/2025-11-25/basic)
- [2026-07-28 base protocol and result types](https://modelcontextprotocol.io/specification/2026-07-28/basic)
- [2026-07-28 tool call and input-required semantics](https://modelcontextprotocol.io/specification/2026-07-28/server/tools)
- [Legacy diagnostic logging](https://modelcontextprotocol.io/specification/2025-11-25/server/utilities/logging)

`notifications/message` is diagnostic content, not an execution receipt. The
2026-07-28 specification deprecates the legacy logging utility. Neither log
levels nor arbitrary diagnostic JSON prove that a tool was invoked.

**Live MCP interception, remote server identity, and transport-wide coverage:
`NOT YET ACCEPTED`.** Fixtures exercise input normalization and do not claim a real
server connection, network effect, OAuth identity, or permission decision.

## Trusted collection integration boundary

A host integrating these adapters must independently establish these facts before
it can ask the trusted verifier to accept execution:

1. The policy, expected run, trusted collector, executor, and verifier identities
   were chosen outside agent-controlled record fields.
2. Every in-scope action passed through a mandatory broker before execution. A
   logger running after an arbitrary shell call cannot establish that fact.
3. Authorizations came from the designated authority and are scoped to the exact
   run, operation, input and target. Imported permission labels are observations.
4. The broker recorded action/results and the terminal execution checkpoint;
   independent predicates observed the actual required output/effect.
5. A consumer checked the resulting receipt and artifact identity at use time.

The adapter itself establishes none of those deployment facts. Even a fully
paired, untampered import can omit an entire call pair or come from an unmonitored
executor. Signing an import later would only authenticate the bytes received; it
would not retroactively establish complete collection or honest execution.

## Fixture inventory

All files in `adapter-fixtures/` are synthetic and contain no live credentials:
normal Claude and MCP records, missing post-hook, forged permission fields, Stop
with a running worker, input-required MCP result, diagnostic-only MCP log, and an
empty trace. Test output is retained by the package's reproduction runner.
