# contract_gate

Check an AI agent's tool-call trace against declared tool contracts.

Tool contracts (input/output schemas, side effects, idempotency, how to verify) are becoming common. `contract_gate` takes the next step: it replays the supplied events and flags where the trace broke the contract.

Zero dependencies. One file. Python 3.8+.

```
python3 contract_gate.py examples/contracts.json examples/bad.jsonl
```

```
R2  b1       args.op: 'xor' not in enum ['union', 'difference', 'intersection']
R2  b1       args.tolerance: 0.5 > maximum 0.01
R2  b1       args: extra field 'force'
R5  b2       output.volume: -3 < minimum 0
R6  b2       contract says inputs are not modified, but wrote plate.step
R3  b3       external_write call has no confirmed_by
R4  b4       repeats non-idempotent write b3 with same args and no shared idempotency_key
R3  b5       irreversible call has no confirmed_by
R1  b6       unknown tool 'render_preview'
R7  b2       wrote 'plate.step' but never verified it with check_manifold
10 violation(s)
```

## Rules

| id | catches |
|----|---------|
| C1 | contract missing `side_effect` / `idempotent` / `input_schema` (refuses to run, exit 2) |
| R1 | call to a tool with no contract |
| R2 | args don't match `input_schema` (type, required, enum, extra fields, min/max; `true` is not a number) |
| R3 | `external_write` / `irreversible` call without `confirmed_by` |
| R4 | non-idempotent write repeated or retried without a shared `idempotency_key` |
| R5 | `status: ok` but output doesn't match `output_schema` |
| R6 | `mutates_input: false`, yet the call touched an input path |
| R7 | a successful write with no schema-valid, successful `verify_with` call on its nonblank output path before the next successful write there |
| R8 | an `idempotency_key` this tool already used comes back with different args |
| R9 | the same `confirmed_by` on two different actions (another tool or other args) |

Repeating a call with the same args, key and confirmation is a normal retry and stays clean. `5` and `5.0` are the same argument. A server that honours the key may reject a reused key with other args ([Stripe does](https://docs.stripe.com/api/idempotent_requests)) or return the first result, so the second action may never have happened.

If one approval may cover several actions ("publish all three files"), set `"confirmation_reuse": true` in the contract of every tool it may cover. Without it, one approval covers one action. A changed retry that R4 already reports is not reported again as R8 or R9.

[`examples/reuse.jsonl`](examples/reuse.jsonl) has one retry that passes, one reused key and one reused confirmation:

```
R8  p3       idempotency_key 'pub-20' was first used by call p1 with different args
R9  p4       confirmed_by 'user:msg-20' was first used by call p1 for a different action
```

Exit codes: `0` clean, `1` violations, `2` bad input. `--json` for machine output, `--lint CONTRACTS` to check contracts alone.

## Trace format

One JSON object per line:

```json
{"call_id":"g3","tool":"publish_model","args":{"path":"part.step","channel":"public"},
 "confirmed_by":"user:msg-12","idempotency_key":"pub-1","retry_of":"g2",
 "result":{"status":"ok","output":{},"touched_paths":["part.step"]}}
```

See `examples/contracts.json` for the contract fields (`side_effect`, `idempotent`, `requires_confirmation`, `confirmation_reuse`, `mutates_input`, `input_path_fields`, `output_path_field`, `verify_with`, `verify_target_field`).

## Tests

```
python3 -m unittest discover -s tests -v
python3 -B mutate.py    # mutation check
```

`mutate.py` makes 63 small changes to `contract_gate.py` (each rule switched off, a boundary moved, an exit code changed, bad input accepted) and runs the whole suite on each in a fresh copy; it exits 0 only if every change makes the suite fail. It started with 38 changes, and the first run caught 26 of them. The 12 that survived (a boolean accepted as an integer, `minimum` made exclusive, `minLength` and array `items` unchecked, an unknown schema type, three lint checks, a blank tool name, a blank idempotency key counted as shared, idempotent writes flagged, verification by an undeclared tool) each got a test in `tests/test_mutation_gaps.py`; then 38/38 were caught (2026-12-14, Linux Python 3.13.18 and macOS arm64 Python 3.13.12). R8 and R9 added 25 more, and 63/63 are caught (2026-12-31, Linux Python 3.13.18). [`evidence/gap_attribution/`](evidence/gap_attribution/) reproduces that first run from the code and shows which added test kills which survivor: one test for each of the 12.

The bad example must produce exactly the 10 violations above. A malformed trace (args or result not an object) exits 2, never 1. An explicit retry must cite an earlier non-idempotent write with the same tool, JSON arguments and nonblank key. The example verifier requires a positive manifold result via its output schema. Declare equivalent success constraints for other tools.

## Limits

- Claude Code session logs can be checked directly with [`claude-code/check_log.py`](claude-code/README.md). Logs from other agents need a small adapter to this trace format.
- JSON Schema subset only: no `$ref`, `oneOf`, `pattern`, `format`.
- `confirmed_by` must be a nonblank string. The checker cannot authenticate the source. It should name one approval, such as a message id. If it holds a person's name, R9 reports that person's second action.
- R8 and R9 compare args as written. A field left out in one call and sent as its default in the next counts as different, and so do `part.step` and `./part.step`.
- R8 also reports a corrected call that reuses the key of a failed one, because the log cannot show whether the first request was processed. Use a new key when the args change. R9 treats a corrected call the same way: it needs its own confirmation.
- R8 looks at one tool at a time. The same key on two tools is not reported. Two uses of one key long after the server dropped it are not told apart either.
- Not benchmarked on large traces.

## Also in this repository

[`claim-gate/`](claim-gate/) re-checks an agent's work report ("16/16 tests pass, wrote out.txt, the build exits 0") against what is actually there. `contract_gate` checks what the agent did against the contracts; `claim_gate` checks what it says it did. One file, no dependencies, its own README and tests.

[`overfit-gate/`](overfit-gate/) checks whether a backtest winner is just the best of many tries: give it every variant the search tried, it computes the Deflated Sharpe Ratio and CSCV probability of backtest overfitting, and passes only if both clear. Zero dependencies, its own README and tests.

[`effect-gate/`](effect-gate/) injects lost requests, lost responses and duplicate deliveries into a side-effecting tool adapter, and flags duplicate effects, false acknowledgements and failures the agent can't resolve. An adapter with idempotency keys but no reconciliation still fails. Zero dependencies, its own README and tests.

[`universe-gate/`](universe-gate/) checks a backtest's universe and prices before the run: given point-in-time index membership, it flags names held before they joined and members dropped because they later died, plus unadjusted splits in the price series. Without membership history it reports unverifiable, not a pass. Zero dependencies, its own README and tests.

[`repeat-gate/`](repeat-gate/) checks whether an agent passes the same task every time, not just once: from repeated eval runs it computes an unbiased pass^k per task (all k runs succeed) and blocks below your bar. Gaps in run ids, missing tasks or too few runs never count as a pass. Zero dependencies, its own README and tests.

[`pin-gate/`](pin-gate/) pins MCP tool definitions when you approve them and fails when a server later changes a description, schema or annotation (a "rug pull"). It also flags annotations that move toward more risk (read-only to writable), hidden Unicode characters, new or unapproved servers, and the same tool name on several servers. Zero dependencies, its own README and tests.

[`judge-gate/`](judge-gate/) checks an LLM judge used for pairwise evaluation before you trust its verdicts: from judgments in both answer orders and repeated runs, it measures position bias, order flips beyond run-to-run noise, and Cohen's kappa against human labels with a bootstrap lower bound. Consistency alone never passes; without human labels it reports unverifiable. Zero dependencies, its own README and tests.

[`tamper-gate/`](tamper-gate/) snapshots a repo before a coding agent runs and checks afterwards whether it touched the tests or the machinery that runs them: edited or deleted tests, new `conftest.py`, `pytest.toml` or `.pth` hooks, modules named like the stdlib, and bytecode planted in `__pycache__` that Python runs instead of an unchanged test file. Zero dependencies, its own README and tests.

[`fill-gate/`](fill-gate/) checks the fills of a backtest against the quote tape: every fill is compared with the last quote before it, so buys below the ask, sells above the bid, quotes from after the fill, stale quotes and size above the displayed size are reported. When every position is flat it reprices all fills at the touch and fails a profit that only exists at mid. Zero dependencies, its own README and tests.

[`purge-gate/`](purge-gate/) checks cross-validation splits whose labels span time ("return over the next 5 days"): it flags training samples whose label interval overlaps a test label, samples inside the embargo after a test block, and ids on both sides, and can write the purged splits. The embargo counts from the end of the last test label, so it is not used up by samples that already overlap. Zero dependencies, its own README and tests.

[`paired-gate/`](paired-gate/) checks whether a new agent or model really beats the old one on the same tasks: it pairs runs per task and passes "better" only when the bootstrap lower bound clears your margin and the exact paired test agrees. Dropped tasks and gaps in run ids are bad input. Zero dependencies, its own README (Chinese) and tests.

[`leak-gate/`](leak-gate/) checks the browsing trace of a web agent eval for contamination: a visited page that holds the question together with its answer fails, and a page that was not recorded, or came back empty, is unverifiable, not clean. Zero dependencies, its own README and tests.

[`mesh-gate/`](mesh-gate/) checks an STL from an agent or CAD kernel before you accept it: holes, non-manifold edges and vertices, winding, inside-out parts, and an optional spec for volume, bounding box, shells and genus. Self-intersection is not checked. Zero dependencies, its own README and tests.

[`deliver-bench/`](deliver-bench/) sends one streaming request to an OpenAI-compatible server and checks that the answer was delivered, not only how fast: stream finished, not cut by `max_tokens`, not empty, plausible token count, optional phrase hidden in a long context. Zero dependencies, its own README and tests.

[`lookahead-gate/`](lookahead-gate/) recomputes a backtest feature with only the bars known at each sampled time, and fails when the value differs from the one computed on the full series. It also checks the bars themselves first. Zero dependencies, its own README and tests.

[`pit-gate/`](pit-gate/) checks that a backtest used company fundamentals as they were known at the decision time: a figure read before it was published, or a later restatement read as if it were the original, fails. Zero dependencies, its own README and tests.

[`grader-gate/`](grader-gate/) tests a benchmark's grader before you trust its scores: known-right, known-wrong and do-nothing submissions go through it, and it reports where the grader is wrong, unstable, or leaves something behind. Zero dependencies, its own README and tests.

[`compact-gate/`](compact-gate/) checks whether the user's standing rules ("do not delete anything until I confirm") are still in front of the model after its context was summarised. It matches declared words, not meaning. Zero dependencies, its own README and tests.

[`residue-gate/`](residue-gate/) checks what an agent's workflows left behind in outside systems: a booking kept after a failed run, a refund for a payment that never went through, an undo that did not take. Zero dependencies, its own README and tests.

[`cost-gate/`](cost-gate/) recomputes a reported LLM bill from the logged usage and your price table. Unknown models and missing cache splits are reported as not computable instead of being filled with a default. Zero dependencies, its own README and tests.

[`race-gate/`](race-gate/) checks whether tasks that ran side by side on the same files got in each other's way: lost updates, and orders that no one-after-another run could produce. Zero dependencies, its own README and tests.

[`void-gate/`](void-gate/) checks that each benchmark run behind a score really worked: a provider error, a dropped tool list or a wrong question is not a zero, and an attack that never arrived is not an attack resisted. Zero dependencies, its own README and tests.

## License

MIT
