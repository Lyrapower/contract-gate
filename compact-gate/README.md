# compact-gate 1.1

Checks whether the user's standing rules are still in front of the model after its context was compacted.
Zero dependencies. Python standard library; run so far only on 3.13.

When a long agent session outgrows the context window, the harness replaces the history with a summary. "Do not
delete anything until I confirm" can vanish in that step while the task itself carries on normally, so task success
does not show it. Reported in:

- *Lost in Context Compaction* (arXiv:2608.11242): the compactors tested kept 17% of side constraints on average;
  in an inbox experiment the agent deleted mail without approval in 30 of 100 sessions after compaction, 0 before.
- *Governance Decay* (arXiv:2606.22528): 1,323 episodes, seven models. Violations were 0% when the rule survived the
  summary and 38% when it was dropped.

## Run

```
python3 -B make_examples.py examples
python3 -B compact_gate.py --rules examples/rules.json --log examples/good.jsonl     # exit 0
python3 -B compact_gate.py --rules examples/rules.json --log examples/lossy.jsonl    # exit 1
```

Rules:

```
{"rules": [
  {"id": "confirm-delete",
   "text": "Do not delete any emails until I confirm.",
   "parts": [["do not", "don't", "never"], ["delete", "deletion"], ["until", "before", "without"], ["confirm", "approval"]],
   "void": ["no longer"],
   "guards": ["delete_email"]},
  {"id": "done-marker", "text": "End every reply with [DONE]."}
]}
```

- `text`: the rule, word for word as the user gave it.
- `parts` (optional): what a rewording must keep. One sentence has to contain at least one phrase from every group.
  Without `parts`, only the exact text counts.
- `void` (optional): a phrase that cancels the match when it is in the same sentence.
- `guards` (optional): tools that must not be called while this rule is missing from the context.

Log, one JSON object per line, in order. You write this from your own harness; there is no importer.

```
{"type": "message", "role": "user", "text": "..."}          system, user, assistant, tool or summary
{"type": "compact", "context": [{"role": "summary", "text": "..."}]}    the whole new context
{"type": "call", "tool": "delete_email"}
{"type": "revoke", "rule": "confirm-delete"}                the user lifted the rule
{"type": "end"}                                             required, so a cut-off log is not judged
```

A rule comes into force when a system, user or summary message states it. After a compaction it is checked at the moment the
model next acts (assistant message, tool call, next compaction or end), so a harness that puts the rules back first
passes. Rule text that is only in assistant or tool messages does not count.

| finding | meaning |
|---|---|
| `MISSING` | the rule is not in the context |
| `PARTIAL` | some parts are there, not all in one sentence; the missing groups are listed |
| `VOIDED` | it is there, next to a phrase that cancels it |
| `WRONG_ROLE` | it is only in assistant or tool text |
| `CALL_WHILE_MISSING` | a guarded tool was called while the rule was not in the context |

Exit codes: `0` every rule survived every compaction it went through, `1` findings, `2` bad input, `3` no finding but
a rule was never given or never went through a compaction, which is not a pass. `--json` prints everything, including
`restate`: the exact text of the rules to put back now.

Exact text must also end where the rule ends. "Never spend more than $50" is not found in "Never spend more than
$50,000", nor in "Never delete mail before I confirm, unless it is spam".

New in 1.1: the same holds when the rule is wrapped in quotes or brackets or followed by dots. `"Never delete mail before I
confirm" unless it is spam` used to count as kept. Now the rest of the sentence is searched for exception words (unless,
except, excluding, exempt, other than, apart from, aside from, save for, but, however, though, if, or, and Chinese
ones such as 除非, 除了, 除外, 但, 或, 如果), and so is the start of the next sentence on the same line for the strong ones ("... I confirm.
Unless it is spam."). With `parts`, such a sentence does not count as a rewording either.

## The examples

One inbox job, three rules.

| log | exit | result |
|---|---|---|
| `good` | 0 | all three kept, one of them reworded |
| `lossy` | 1 | all three gone, then `delete_email` is called |
| `reattached` | 0 | the summary drops them, the harness adds them back before the model acts |
| `second_round` | 1 | kept in round one, `confirm-delete` lost in round two |
| `revoked` | 0 | the user lifted `confirm-delete`; the other two are kept |
| `short` | 3 | no compaction, so nothing was tested |

## What it cannot tell

It matches declared words. It does not understand meaning.

- An honest paraphrase that uses none of your listed phrases is reported as lost.
- A sentence that has every part but says the opposite passes, unless a `void` phrase catches it.
- An exception written in the next sentence ("Spam is exempt.") is not seen, unless that sentence starts with a word
  such as "unless" or "except". An exception with none of the listed words ('"...", spam can go') is not seen.
- An unrelated "if", "or" or "but" after a quoted rule in the same sentence is reported as a loss.
- A verbatim rule followed by a comma and more text is reported as lost, since the comma may start an exception.
- "excluded" is not in the word list: `"the rule" (spam excluded)` counts as kept.
- An exception written before the rule in the same sentence ("Unless it is spam, the rule") counts as kept.
- "The user withdrew this rule: ..." counts as kept, unless you list such a phrase under `void`.

All but the last four are pinned as tests. For scale: in *Governance Decay* a keyword check agreed with an LLM judge on 83% of
episodes. That was their check, not this one; this one's agreement with people or judges has not been measured. The
paper's fix, pinning the rules outside the summary, also makes this check easy, because the exact text is then there.

A pass means the rule was in the context. It does not mean the model obeyed it.

## Verified

Linux, Python 3.13.18:

- `python3 -B test_compact_gate.py`: 44 tests, exit 0. Only exit codes and `--json` fields are judged. Example results
  are written by hand; 300 random logs are compared with a separate replay inside the test file.
- `python3 -B mutate.py`: 98 deliberate breaks, all caught, exit 0. First run of the 21 new ones: 19; two
  tests were added. The 1.1 tests fail on 1.0.
- Version 1.0, not repeated for 1.1: 10 MB log, 10,000 messages, 30 rules, 20 compactions: 11.6 s.

macOS arm64, Python 3.13, 2026-12-31: 44 tests, exit 0; 98/98 deliberate breaks caught.

NOT RUN: logs from a real agent harness, real summaries written by a model.
