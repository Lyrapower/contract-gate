# Contract Gate

**Catch a changed file before the next step of your agent pipeline uses it.**

[![Local demo showing a verified handoff, a blocked replay and a rejected file change](mcp-broker/handoff.gif)](#try-it-locally)

[Run the demo](#try-it-locally) · [Try the MCP broker](mcp-broker/README.md) · [Linux confinement](mcp-broker/CONFINEMENT.md) · [Compare log checks](mcp-broker/EVALUATION.md) · [CI](https://github.com/Lyrapower/contract-gate/actions/workflows/replay.yml)

A tool can report success and the file can still change before you read it. Contract Gate checks the file again at handoff and returns the checked bytes once. [Imported logs](trusted-evidence/ADAPTERS.md) never authorize a handoff.

[Trace format](TRACE.md) · [Evidence guide](README_TRUSTED_EVIDENCE.md) · [Threat model](trusted-evidence/THREAT_MODEL.md)

## Try it locally

Use Python 3.10+ on a POSIX filesystem. The demo runs offline with the standard library. No model, credentials or package installation required.

From the repository root or extracted source directory, run

```sh
python3 -I -B quickstart.py
```

```text
First handoff    VERIFIED_SCOPED   result.txt (77 bytes)
Second handoff   REJECTED          REPLAY
Changed file     REJECTED          CURRENT_TREE_CHANGED
global_execution_complete: false
```

The [demo](trusted-evidence/demo.py) runs a writer and an independent checker in separate processes with temporary role keys. The first consumer gets the checked bytes. Reusing that authorization fails. In a fresh run, the demo overwrites the verified file before consumption. The gate rejects the change. The command exits zero only when all three outcomes match expectations.

To inspect the actual reports, use a fresh directory. Compare the recorded digest in `scenarios.single_use_handoff.report.consumed_bytes` with the policy in `valid_run.policy`.

```sh
out=$(mktemp -d)
python3 -I -B trusted-evidence/demo.py --evidence "$out/run.json"
echo "$out/run.json"
```

## Choose your starting point

| What you have | What to run | What you learn |
| --- | --- | --- |
| Claude Code sessions you already ran | [Session log check](claude-code/README.md) | Which writes were sent twice |
| A JSONL tool trace | [Trace checker](TRACE.md) | Which recorded calls break declared contracts |
| An MCP note edit that may have run twice | [Run a retry against Mnemonic](examples/mnemonic-retry.md) | Compare an unguarded append with a conditional edit and count the saved copies |
| An MCP tool list that changes after review | [Check both Botcrew session paths](examples/botcrew-review.md) | Count calls at the simulated transport after a descriptor changes |
| A notification trigger retried after a 502 | [Check Novu sync and async attempts](examples/novu-retry.md) | Compare generated keys with one explicit key per operation |
| Claude Code or MCP events | [Adapter fixtures](trusted-evidence/ADAPTERS.md) | Which events can be normalized and where evidence is missing |
| Control over dispatch and artifact consumption | [Collector](trusted-evidence/COLLECTOR.md) and [verifier](trusted-evidence/PROTOCOL.md) | Whether an authorized sequence produced the specified bytes |

### Add a trace check to CI

```sh
python3 -B contract_gate.py examples/contracts.json examples/good.jsonl
```

Expect `no violations` and exit 0. Substitute [bad.jsonl](examples/bad.jsonl) to see 10 violations and exit 1. For example, the trace records a write to `plate.step` without the required manifold check. Replace both inputs with your own [contracts](examples/contracts.json) and trace. A clean trace cannot establish that every call was logged.

### Gate a file handoff

1. Have the operator pin the allowed operations, expected file path and byte predicate before dispatch. Keep authority and replay state outside the agent’s workspace.
2. Route the calls through the broker. Collect authenticated observations and independent verification results. Treat imported transcripts as observations only.
3. Require a successful consumption report and use the checked bytes directly. Reopening the path introduces another chance for substitution.

**VERIFIED_SCOPED** covers only the declared operations and artifact predicates under the documented trust assumptions. Verification can repeat. Consumption is single-use with intact protected state. **Deployment-wide completeness remains NOT YET ACCEPTED.** A shadow process can read data or restore a transient change without leaving a persistent file difference. Live adapter enforcement, hostile same-user isolation and remote side effects remain outside this demo.

## Reproduce the evidence

```sh
python3 -B -m unittest discover -s tests -q
python3 -B -m unittest discover -s trusted-evidence/tests -q
python3 -I -B release/replay.py ../evidence-run
```

Use a new output path outside the checkout for the last command. See [release scope](RELEASE.md) for the pinned historical README, [archived evidence](trusted-evidence/evidence/README.md) for prior runs and [related gates](TRACE.md#also-in-this-repository) for other checks.

**Running one of these checks in your own work?** [Tell us where](https://github.com/Lyrapower/contract-gate/issues/new?template=using-it.yml), even if you stopped. The reason you stopped helps most.

Found a false acceptance or rejection? [Open an issue](https://github.com/Lyrapower/contract-gate/issues/new) with a minimal synthetic trace, expected verdict, actual issue code and Python/OS version. Remove credentials and private tool output.

[MIT license](LICENSE)
