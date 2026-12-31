# Local MCP broker for Contract Gate v0.1.0

**VERIFIED_SCOPED** for the supplied single-file handoff on Linux with Python 3.12.
The interface uses standard-library Python, local pipes and a protected operator workspace.
It adds a small MCP server to the [2026-12-22 release](https://github.com/Lyrapower/contract-gate/releases/tag/v0.1.0)
at dc96193c0e87b464def584b09ef84d661afd48e9. The existing importer keeps its
[untrusted boundary](../trusted-evidence/ADAPTERS.md). No dependency install, network,
external credentials or edits to the v1 verifier are required.

## Choose the execution boundary

For a supervised Linux x86-64 client use the [confined launcher](CONFINEMENT.md).
It adds syscall restrictions and per-role process custody. The commands and
limits below describe the original general stdio profile. Running an external
client against that server leaves the client outside the filter.

## Run from the repository root

```sh
python3 -I -B mcp-broker/demo.py
python3 -I -B mcp-broker/test_broker.py
python3 -I -B mcp-broker/evaluate.py > comparison.json
# Or collect all of the above plus release checks into a NEW directory
python3 -I -B mcp-broker/reproduce.py ../fresh-results
```

The demo starts separate operator setup and stdio processes. It exercises discovery,
three tool calls and the live writer, verifier and gate CLI. It then independently
revalidates the receipt and checks that a second consume fails with REPLAY. The
temporary directory and keys disappear on exit. Only sample text is used. Logs and
policies can contain plaintext. Keep real runs private. Published sample receipts
contain no live keys and cannot be independently authenticated offline. Reproduce
with a new run to obtain live evidence.

## Operator and client

Install trusted code under a protected parent directory. Only the operator selects
the interpreter, server module, workspace and exact UTF-8 payload (1–4096 bytes).
Use a fresh absent path under a private, operator-controlled directory. Example
for an MCP client that can use a preconfigured run ID and the strict profile below.

```sh
umask 077
base="$(mktemp -d)/job"
run="$(printf '%s' 'hello' | python3 -I -B mcp-broker/broker.py prepare "$base")" || exit 1
printf 'Run ID %s\n' "$run" >&2
python3 -I -B mcp-broker/broker.py serve "$base"
```

The last command expects pipes. The operator launches it and hands the client only
its stdin/stdout channel, the public run ID and intended arguments. Never expose
the operator command line as an agent-selectable launcher. The run ID binds
requests to a run. It is public and does not authenticate a human. Possession of
this channel permits initiating the preauthorized operation and receiving its bytes.
Protect and retain the entire workspace, including started and replay markers,
for the full trust lifetime. Never reuse it, restore older state, or reset markers.
Remove it only after retiring that authority and its keys.

Each frame is one UTF-8 JSON object followed by LF. Use JSON-RPC 2.0 with unique
integer or string IDs. See [the running client](demo.py) and the pinned
[transport](https://modelcontextprotocol.io/specification/2025-11-25/basic/transports),
[lifecycle](https://modelcontextprotocol.io/specification/2025-11-25/basic/lifecycle)
and [tool](https://modelcontextprotocol.io/specification/2025-11-25/server/tools) references.

1. Send initialize with exactly protocolVersion 2025-11-25, capabilities and clientInfo.
   Send notifications/initialized without an ID. Optional tools/list accepts empty or omitted params.
2. Send tools/call with exactly name and arguments. Replace RUN with the operator's ID.
   For the hello example the three params objects are shown below.
3. Read each result.content[0].text as JSON. Only the final accepted and consumed
   result carries the checked bytes as UTF-8 text. Bind the response to the direct
   child channel and expected run. A copied response has no authority.

```json
{"name":"write_artifact","arguments":{"run_id":"RUN","path":"result.txt","text":"hello"}}
{"name":"verify_file","arguments":{"run_id":"RUN","path":"result.txt"}}
{"name":"consume","arguments":{"run_id":"RUN"}}
```

The profile is serial, fail-stop and single-use. The server closes after consumption.
Exit 2 means rejection or interruption. Malformed frames and duplicate IDs may
close the connection without a reply. A workspace that already served a session
answers `initialize` with error `SESSION_USED`, runs nothing and exits 2; prepare a
new workspace. No batch, arbitrary tools, pagination,
optional request metadata, network transport, cancellation, dynamic plans or
general client compatibility are claimed. Limits are 16 inbound frames, 65,536
bytes per frame including LF, a 15-minute policy lifetime, a 45-second I/O budget
and at most 5 seconds per writer/verifier child. The existing gate CLI uses its
own 15-second timeout. These bounds do not provide hard real-time OS supervision.

## What is enforced

- The operator fixes the plan, expected SHA-256 and byte count, file root identity,
  challenge and contracts before launch. Session startup validates the private
  inputs, burns an exclusive start marker and checks for an empty root.
- Only the exact ordered request advances the state. The broker validates run ID
  and parameters before dispatch. Recorder and pinned_grant bind the write to
  the run and pinned call. The client cannot submit a grant, policy, executable,
  evidence bundle or event. A trusted fixed child uses exclusive no-follow creation.
- A separate verifier process measures the file against the operator predicate.
  The broker compares identity and observations, seals the v1 chain and invokes
  evidence_gate.py verify in another process. This closes the execution plan.
  The v1 claim and even an accepted verification are insufficient for delivery.
- The third tool calls consume_bundle on the same sealed bundle. It rechecks the
  current tree and file identity, records single use and returns immutable bytes.
  The consumer uses those bytes directly. A second consume loses even in a race.
  Completion is scoped to this handoff. No receipt of delivery by a remote client
  is implied. A disconnect after the marker may burn a handoff without delivery.
- trust/runtime.json is diagnostic. The role-authenticated execution bundle lives
  at trust/bundle.json. Consumption is recorded separately in trust/replay. Never
  accept the diagnostic file, a filename, a protocol success or process exit alone.

## Limits and observed counterexamples

**NOT YET ACCEPTED** for hostile same-UID isolation, independent role custody,
client authentication, signed public receipts, universal MCP support, macOS and
Windows deployment, production service supervision, crash recovery and remote effects.
The CLI and broker trust installed sources, OS, clock, private state and the operator.
All role keys remain available to the broker. Isolation flags, a minimal environment
and closed inherited descriptors do not sandbox an arbitrary child. The test suite
injects simulated faulty workers only in isolated test interpreters.

**Global execution completeness — NOT YET ACCEPTED.** An actual second process
wrote outside the watched tree and scoped consumption still succeeded. A persistent
extra file inside the tree blocked consumption. A timed-out writer left partial
bytes and the run stayed burned. No rollback, universal shell mediation, detection
of reverted effects, or protection against copied private state is asserted.
Do not grant the client an alternate shell, filesystem access to trust material,
or control of the operator launcher. See [paired measurements](EVALUATION.md).

## Optional official Python SDK regression

In a fresh Python 3.12 virtual environment run these commands from the root.

```sh
python -m pip install mcp==1.29.0
python -I -B mcp-broker/sdk_regression.py
```

The client uses the SDK's default list_tools() request over a real stdio
connection. It checks discovery order, the three acceptance stages and the
returned content, then independently verifies the bundle and rejects replay.
Only this test client needs the package. This covers one SDK version and the
standard broker profile. It does not establish process confinement.
