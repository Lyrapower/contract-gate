# race-gate 1.0

Checks whether tasks that ran side by side on the same files got in each other's way.
Zero dependencies, one file, Python standard library.

    python3 -B make_examples.py
    python3 -B race_gate.py examples/rename.jsonl

    FAIL  2 tasks, 3 keys, 2 touched by more than one task
      ORDER_CYCLE  each must come before the next:
          "ana" before "bo": "app/report.py", saw it before the change (line 3, 7)
          "bo" before "ana": "app/util.py", saw it before the change (line 5, 6)

In that log ana renames a function and fixes every caller in the listing. Meanwhile bo, who
read the old name, adds a new caller in a new file. No file was written twice, no merge
conflict appears, and the code is broken.

## The rule

The gate looks for one task-after-task order that explains the log: every task would have
seen exactly what it saw, and the same content would remain. If there is one, running side
by side did no harm, and the order is printed. If there is none, something was lost or was
built on content that no longer held.

| exit | meaning |
|---|---|
| 0 | an order exists |
| 1 | no order exists |
| 2 | bad input |
| 3 | cannot tell. Never read this as a pass |

| finding (exit 1) | |
|---|---|
| `LOST_UPDATE` | b looked, a changed it, b wrote over it from the old copy |
| `EDIT_OVER_UNSEEN` | a patch landed on a version its author had not seen |
| `MIXED_VIEW` | a task acted on one version and then met another |
| `HALF_DONE` | a task saw a version its writer later replaced or took back |
| `ORDER_CYCLE` | a must come before b, and b before a, with the lines that say so |
| `NO_ORDER` | every order was tried and none fits, without a simpler reason |

| cannot tell (exit 3) | |
|---|---|
| `NO_END` | no `end` event: the log may be cut short |
| `UNLOGGED_CHANGE` | content changed without a logged write (a person, a formatter). That key is left out and nobody is blamed for it; findings on other keys still count |
| `UNKNOWN_START` | the answer depends on what was there before the run. Add `init` events |
| `SAME_PLACE` | two spellings may be one file (`A.py` and `a.py`, `/repo/a.py` and `a.py`) |
| `ONE_TASK` | nothing ran side by side |
| `TOO_MANY_ORDERS` | gave up searching; raise `--budget` |

`OVERWROTE_UNSEEN` is a note, not a failure: a task replaced another's work without having
seen that version, yet an order exists. `--fail-on-unseen` turns it into exit 1.

## The log

One JSON object per line, in the order things happened to the shared files. Unknown or
missing fields are bad input.

    {"ev":"init","key":"app/util.py","hash":"9f2c"}                      content before the run (null = not there)
    {"ev":"read","task":"ana","key":"app/util.py","hash":"9f2c"}         what the task was shown (null = not there)
    {"ev":"write","task":"ana","key":"app/util.py","hash":"77ab"}        whole content replaced (null = deleted)
    {"ev":"edit","task":"bo","key":"app/util.py","before":"77ab","hash":"c410"}   a patch on what was there
    {"ev":"list","task":"ana","prefix":"app/","keys":["app/util.py"]}    every key under the prefix, subfolders too
    {"ev":"end"}

`hash` is any string that is equal exactly when the content is equal. Take it after hooks and
formatters have run. `key` can be a path, a table row or anything else with one owner of the truth.
`--json` prints the report as JSON.

A **task** is a piece of work that should come out as if it had run alone. If an agent picks
up another's finished work and goes on, give it a new task id from there; otherwise the gate
reports the hand-over as a conflict. Looking again before acting is fine: an earlier look at
the same key that showed something else is dropped as long as the task has written nothing since.

## What it cannot tell

- It only knows what was logged. A shell command that writes files must be logged as writes.
- Every look counts as used. A task that read a file and did not care about it can still cause
  a finding, and so can a listing; log listings only where the task relied on them.
- Two patches to different parts of one file are reported when the second author had not seen
  the first patch, even if the result is fine.
- A pass means the outcome equals some one-by-one run. It does not mean the work is good, or
  that a one-by-one run would have been good.
- An order may put a task before one that had already finished. It explains contents, not clocks.
- `grep` has no event of its own. Log the files it showed as reads. A match that appeared later
  in a file it did not show is not seen by the gate.
- `SAME_PLACE` does not follow symbolic links.
- Finding an order is a hard problem in general. Few tasks or distinct contents are quick; many
  tasks that leave equal contents may end in `TOO_MANY_ORDERS`.

## Why

- [TMerge](https://arxiv.org/abs/2612.14219): on 40 groups of concurrent agent tasks, merging
  files got 65% of runs right and an LLM merge 86%; its own method, which re-runs tool calls on
  the latest state, 98%. It prevents conflicts while running. This gate checks a log afterwards.
- [Multi-Agent Systems Should Prioritize Concurrency Control](https://arxiv.org/abs/2608.18092)
  suggests treating agent runs as histories and testing them with an outside monitor.

Both were read through a fetch tool, not page by page.

Related projects, known only from their GitHub pages and not run:
[agent-isolation](https://github.com/ygmrs/agent-isolation) isolates agents that use its library
and checks its own runs; [Agent-Deadlock-Detector](https://github.com/rishika1099/Agent-Deadlock-Detector)
(archived) finds deadlocks and lost updates in message traces. This one takes a plain file log
from any tool, and says "cannot tell" when the log does not carry the answer.

## Checked

Linux, Python 3.13.18, 2026-12-28.

- `python3 -B test_race_gate.py`: 42 tests, exit 0, about 4 s. They read exit codes and `--json`
  fields only. 1,200 random logs with a known start and 800 with an unknown start are compared
  with a separate try-every-order check; 250 logs of 8 tasks with a separate state walk. In 60
  runs, three real threads add a line each to a real file, and the file itself says whether a
  line was lost.
- `python3 -B mutate.py`: 144 of 144 broken versions caught, about 90 s on 4 cores. The first
  round caught 120 of 150; tests were added and checks that changed nothing were removed.
- Nearly 80,000 more random logs against the try-every-order check: no disagreement. An earlier version
  failed this check, which is how two bugs were found.
- 50,000 events from 200 tasks: 0.4 s. 1,500 tasks in a row on one file: 0.5 s.

macOS arm64, Python 3.13, 2026-12-31: 42 tests, exit 0; 144/144 deliberate breaks caught.

NOT RUN: logs from a real agent harness. There is no recorder or
importer for any harness yet.

MIT License.
