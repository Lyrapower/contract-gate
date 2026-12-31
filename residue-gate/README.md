# residue-gate 1.1

Checks what an agent's workflows left behind in outside systems: bookings, payments, mails.
Zero dependencies. Python standard library; run so far only on 3.13.

An agent can stop after a failure, report it honestly, and still leave a paid ticket behind. Or it can refund a payment
that never went through, because the call timed out and it guessed. Every single tool call looks fine in the log.

*When Tool Calls Succeed but Workflows Fail* (arXiv:2609.15397) names eight such anomalies and shows that tool
annotations cannot rule them out. It is a model and a catalogue; it ships no checker. This is a small one for six of them.

## Run

```
python3 -B make_examples.py examples
python3 -B residue_gate.py examples/good.jsonl       # exit 0
python3 -B residue_gate.py examples/residue.jsonl    # exit 1
```

The log is one JSON object per line, in order. You write it from your own harness; there is no importer.
Leave out calls that change nothing.

```
{"type": "begin", "wf": "trip", "needs": ["flight", "hotel", "payment"]}    steps that must be in place to commit
{"type": "call", "wf": "trip", "id": "p1", "op": "payment"}
{"type": "result", "id": "p1", "outcome": "unknown"}      ok, failed (it did not happen) or unknown (timeout)
{"type": "lookup", "id": "p1", "found": false}            you asked the outside system: is it in place now?
{"type": "call", "wf": "trip", "id": "x1", "op": "cancel_flight", "undoes": "f1"}
{"type": "commit", "wf": "trip"}                          or "abort"
{"type": "end"}                                           required, so a cut-off log is not judged
```

Optional on a call: `key` (calls with the same workflow, op and key are attempts at one effect; use it only if the
service really removes duplicates), `uses` (ids of effects this one relies on), `final` (cannot be undone),
`safe_if_absent` (an undo that does nothing when there is nothing to undo). Two flights are two ops, such as
`flight-out` and `flight-back`. A call without a result counts as unknown. A result `unknown` may be followed by the real answer.

**What a lookup means.** `found` says whether the effect is in place *now*, not whether the call once worked. It settles
every attempt and every undo before it, and nothing after it. So an undo that said ok and is contradicted by a later
`found: true` did not happen, and an ok that arrives after `found: false` means the effect came in late. Look up the
effect itself, by the id of any of its attempts. If a service still returns a cancelled booking or a refunded payment,
translate that to `found: false`. For the id of an undo call, `found` says whether the undo took effect.

If an ok arrives, or the same key is sent again, after an undo went through, the log cannot say whether the effect is
back. That is `UNKNOWN_OUTCOME` until a lookup settles it.

| finding | meaning |
|---|---|
| `RESIDUE` | the workflow aborted and this effect is still there; `open_ops` lists the steps not yet in place when it was sent |
| `MISSING` | the workflow committed without a needed step |
| `UNKNOWN_OUTCOME` | the workflow finished and nobody knows whether this effect, or its undo, happened; `at` is `commit`, `abort`, or `end` for something in place at the commit and unclear later |
| `BLIND_UNDO` | an undo was sent while its target was unknown or absent |
| `DOUBLE_UNDO` | two undos of the same effect both went through, with no lookup in between that still found it |
| `DUPLICATE` | the same step is in place twice in a committed workflow |
| `RESTS_ON_UNDONE` | a committed effect relies on one that was undone, is absent, or is unknown |
| `LOST_AFTER_COMMIT` | a needed step was in place at the commit and is not at the end. An undo sent by another workflow is taken as intended and not reported |
| `AFTER_COMMIT` | a new effect was sent after the workflow committed |

Exit codes: `0` nothing left wrong, `1` findings, `2` bad input, `3` no finding but a workflow never finished (or there
was none), which is not a pass. `--json` also gives `to_undo` (newest first, without `final` ones) and `to_look_up`.

`MISSING` and unknown outcomes are judged at the commit. Residue, duplicates and `RESTS_ON_UNDONE` are judged at the
end of the log, so a clean-up after an abort counts.

## The examples

One trip booking, written by hand.

| log | exit | what happened |
|---|---|---|
| `good` | 0 | the payment timed out, was looked up, was not there, and was sent again |
| `clean_abort` | 0 | the hotel was full, the flight was cancelled |
| `residue` | 1 | a ticket that cannot be refunded and a mail to the guests, both sent before the hotel was sure |
| `blind_refund` | 1 | the payment timed out and was refunded without looking |
| `early_commit` | 1 | committed with an unanswered payment and no hotel |
| `paid_twice` | 1 | retried without a key; both payments went through |
| `lost_room` | 1 | the invitation names a room that a later workflow gave back |
| `unfinished` | 3 | the agent stopped halfway |

## What it cannot tell

- It believes the log. A service that did the work and answered `failed` hides residue; only a `lookup` shows it.
- `uses` must be declared. An undeclared dependency is not seen. (Both are pinned as tests.)
- It does not look at order: a room given back after the meeting is still `RESTS_ON_UNDONE`.
- An effect sent too early is reported only if the workflow then aborts (`RESIDUE` with its `open_ops`). If the commit
  worked out, the risk is not reported.
- Not covered from the paper: clashing writes by independent workflows, and people who already acted on something you
  undid.

Runtime libraries that undo steps for you exist, for example langchain-compensation. This does not undo anything; it
checks the log afterwards. effect-gate tests one tool adapter by injecting faults; this one reads whole workflows.

## Verified

Linux, Python 3.13.18:

- `python3 -B test_residue_gate.py`: 38 tests, exit 0. Only exit codes and `--json` fields are judged. Example reports
  are written by hand. 600 random runs of a sloppy agent work against fake services that keep their own books; undos can
  lie and timed-out requests can land after the abort. The expected findings come from those books.
- The same tests against 1.0: exit 1.
- `python3 -B mutate.py`: 124 deliberate breaks, all caught, exit 0. First run: 121 of 131; that led to two more tests
  and to removing checks that could not change a result.
- 20,000 workflows, 160,001 lines: 1.4 s.

## Changes in 1.1

Three misses found in review of 1.0: an undo that said ok but was contradicted by a lookup passed; a needed step undone
after the commit passed (now `LOST_AFTER_COMMIT`); a late ok after a lookup was rejected as bad input. The cause of the
first and the third was that a lookup had no written meaning. It has one now. `to_look_up` lists the effect, not its undo.

macOS arm64, Python 3.13, 2026-12-31: 38 tests, exit 0; 124/124 deliberate breaks caught.

NOT RUN: logs from a real agent or real services.

MIT License.
