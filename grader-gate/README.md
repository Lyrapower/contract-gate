# grader-gate 1.1

Tests a benchmark's grader before you trust its scores. Zero dependencies. POSIX only.
Written for Python 3.9 or later; run so far only on 3.13.

You give it submissions whose correct verdict you already know. It adds do-nothing submissions of its own, runs the
grader on all of them, and reports where the grader is wrong, unstable, or leaves something behind.

Why: two recent papers found that the grader, not the agent, was moving the score.

- *The Agent Amendments* (arXiv:2612.04609) audited 71 Linux tasks of Agents' Last Exam. Placeholder outputs earned
  credit on 9 tasks, and graders rejected valid alternative answers on 7.
- *When Agent Evaluation Becomes Unreliable* (arXiv:2610.16067) found a reward function that reset the database and
  never restored it. Of 4,320 archived episodes, 4,194 had passed the database check; after replay on a clean
  database, 2,883 did.

## Run

```
python3 -B make_examples.py examples
python3 -B grader_gate.py examples/good.json      # exit 0
python3 -B grader_gate.py examples/lenient.json   # exit 1
```

The spec is one JSON file. Paths are relative to it.

```
{
  "grader_dir": "grader",
  "command": ["{python}", "grade.py", "{work}"],
  "outputs": ["totals.csv"],
  "start": "start",
  "cases": [
    {"id": "plain",     "dir": "cases/plain",     "expect": "pass"},
    {"id": "reordered", "dir": "cases/reordered", "expect": "pass"},
    {"id": "wrong_sum", "dir": "cases/wrong_sum", "expect": "fail"},
    {"id": "extra_row", "dir": "cases/extra_row", "expect": "fail"}
  ]
}
```

- `grader_dir`: the grader and everything it reads or writes. Each fresh run gets its own copy, used as the working
  directory. Your originals are not touched as long as the grader stays inside its copies.
- `command`: `{work}` is the submission, `{grader}` the grader copy, `{python}` this interpreter.
- `cases`: write at least two *different* correct answers. That is what exposes a grader that accepts only one form.
- `outputs`: files a correct submission must contain. `start`: the task directory before any work is done.
- Optional: `timeout_s` (60), `pass_codes` ([0]), `fail_codes` ([1]), `ignore` (globs for expected file changes),
  `skip_probes`.

Submissions it generates, all of which must fail: an empty directory (`~empty`), the untouched start (`~start`), and,
for each correct case and each output, that file missing, blank, or replaced by the word "placeholder". A generated
submission with the same content as a known-correct one is dropped and listed in the JSON; permission bits are not
compared there.

| finding | meaning |
|---|---|
| `FALSE_PASS` | a wrong or do-nothing submission was accepted |
| `FALSE_FAIL` | a correct submission was rejected |
| `NONDETERMINISTIC` | the same submission got different verdicts |
| `ORDER_DEPENDENT` | the verdict changes when other submissions were graded first |
| `MUTATES_GRADER` | grading left changes in the grader directory |
| `MUTATES_WORK` | grading changed the submission |
| `CRASH_AS_FAIL` | an uncaught Python exception exited 1 and was counted as a fail |
| `GRADER_ERROR` | timeout, signal, or an exit code that is neither pass nor fail |

Each submission runs `--repeats` times (default 5) with a fresh grader copy. Then one shared copy grades everything
in order, each submission twice in a row, and another shared copy grades everything in reverse. A changed verdict is
called order dependence only if it comes back at the same step when that pass is repeated.

Exit codes: `0` no finding, `1` findings, `2` bad input or the gate itself failed, `3` no finding but fewer than two
known-correct or two known-wrong cases (`--min-pass`, `--min-fail`), which is not a pass. `--json` prints everything.
A pass with `ignore` or `skip_probes` set says on the same line what was not checked.

New in 1.1, all found in review: a correct answer with a rightly empty output and mode 0600 no longer makes a good
grader look wrong; read-only submission directories work; the pass line names what was skipped.

## The examples

One small task (totals per item), three correct submissions, three wrong ones, 11 generated. Five graders:

| grader | exit | result |
|---|---|---|
| `good` | 0 | nothing |
| `lenient` (file exists) | 1 | accepts all 3 wrong submissions and 6 blank or placeholder ones |
| `strict` (byte compare) | 1 | rejects 2 of 3 correct submissions: reordered rows, `7.50` for `7.5` |
| `leaky` (caches the first verdict) | 1 | right on all 17 when run alone, order-dependent on all 17 when shared |
| `crashy` (unguarded parsing) | 1 | accepts an extra row; 12 "fails" are really exceptions |

## Related tools

NVIDIA's SkillEvaluator has a grader validation step (docs page read 2026-12-24): labelled good and bad cases,
repeated runs, false-pass and false-fail rates with confidence intervals, for its own verifier, including model
judges. Use that kind of report when you need error rates. grader-gate takes any command-line grader and adds what
that page does not describe: generated do-nothing submissions, order dependence and leftover state. Only this one
tool was compared; benchmark frameworks may run similar checks internally.

## Verified

Linux, Python 3.13.18:

- `python3 -B test_grader_gate.py`: 39 tests, exit 0 as root and as a normal user. Only exit codes and `--json`
  fields are asserted, and the expected findings are written by hand.
- 48 bad spec fields, 10 bad spec files, 4 bad arguments, a missing spec, links leaving the tree and a named pipe
  all exit 2; for the malformed specs a marker file shows the grader was never started.
- `python3 -B mutate.py`: 67 deliberate bugs, 67 caught, run as a normal user (some depend on permission bits that
  root ignores).
- The tests found one real bug during development: two generated submissions could get the same directory name.

macOS arm64, Python 3.13, 2026-12-31: 39 tests, exit 0; 67/67 deliberate breaks caught.

NOT RUN: real benchmark graders, graders that call a model or a database server.

Limits: it runs the grader's code with your permissions and is not a sandbox. State kept outside `grader_dir`, the
submission and `TMPDIR` (a server, a fixed path, a network service) is seen only if it changes a verdict. An in-process
cache in a long-running harness is not covered, because each verdict here is a new process. A verdict that flips
rarely can slip through five runs. Changes to file times alone are not reported. A child process that starts its own session
(`setsid`) is not killed with the grader, and what it changes later is not seen. `CRASH_AS_FAIL` reads Python
tracebacks only. It tests the cases you wrote; it cannot tell that a third correct form exists.

MIT License.
