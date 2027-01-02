# check_log

**Did Claude Code send the same write twice? Check the session logs you already have.**

Run this from the repository root. Nothing to install, no hook to set up, nothing leaves your machine.

```sh
python3 -B claude-code/check_log.py ~/.claude/projects/YOUR-PROJECT
```

It reads the logs, skips calls that never ran, and hands the rest to [`contract_gate`](../TRACE.md). On the log in `examples/`:

```
5 calls in 1 session(s), 1 file(s): 1 judged, 1 never ran, 0 copied line(s) skipped
not judged  mcp__desk__create_ticket: 3 call(s), sent again with the same args: 1
    toolu_s1_0 toolu_s2_0  (error, ok)  0.0 s apart
no violations found, but not everything was judged
```

The first call answered "upstream timed out", so the agent sent it again. The ticket server had already done the first one.

## Get a verdict for your own tools

Claude Code's own tools are declared already. For MCP tools, only you know which ones write and which may be repeated.

1. Print the tools that still need an answer:

   ```sh
   python3 -B claude-code/check_log.py ~/.claude/projects/YOUR-PROJECT --draft > contracts.json
   ```

2. Fill in each `side_effect` (`none`, `local_write`, `external_write`, `irreversible`) and `idempotent` (`true` if sending it twice does nothing extra). Blanks are refused, never guessed.
3. Check again with `--contracts contracts.json`.

```
R4  mcp__desk__create_ticket  toolu_s2_0
    repeats non-idempotent write toolu_s1_0 with same args and no shared idempotency_key, 0.0 s after the first
    examples/session.jsonl:3
```

Exit codes: `0` every call judged and clean, `1` violations, `2` bad input, `3` nothing wrong found but some calls could not be judged. `3` is not a pass. `--json` prints the full report. `--trace` prints the converted calls.

**Shell commands.** Write a contract named like a Claude Code permission rule: `Bash(gh issue create:*)`. `gh issue create`, `gh issue comment` and `gh pr comment` are built in. A rule for a repeatable write is found inside longer commands. A rule for a harmless command counts only when the command is nothing else, so `git status && curl ...` is not covered by `Bash(git status:*)`.

**Tools that take an idempotency key.** Name the argument: `"idempotency_key_field": "request_id"`. A retry with the same key is clean. A retry with a new key each time is reported.

The other contract fields work as in [TRACE.md](../TRACE.md).

## What the log needs before it can be checked

- A resume or a compaction writes old calls into the log again. Lines with the same id and time count once, and the resumed session is joined to the old one.
- Model servers can reuse ids. The same id at another time is another call.
- Subagents have their own files. They are compared with the rest of their session.
- A call you declined, or an edit Claude Code turned away ("File has not been read yet"), never ran. Sending it again is not a repeat.
- An edit that replaces its own search text can only run again after the text came back. Edit, undo, redo is not a repeat. An edit that keeps the text, such as adding a line after it, is still reported.

## What it cannot see

- **A call that Claude Code logs once but sends twice.** Its changelog lists several such bugs, for example in [2.1.307](https://github.com/anthropics/claude-code/blob/main/CHANGELOG.md). Only the server's own records show those.
- Who approved a call. The log does not say, so rules R3 and R9 are off. The report names the tools this affects.
- Whether a repeat was intended. Two identical comments on purpose look the same as a retry.
- The same action in other words, such as a second ticket with a slightly different title.
- Whether a refusal is real. It goes by the message in the log, so a server that copies Claude Code's wording can hide a call.
- Commands inside quotes (`bash -c "..."`), scripts and aliases.

Messages can quote argument values. Read a report before you share it.

I found no published description of the log format, and it can change. A log in which no tool call is found exits `3`, never `0`.

## Checked

```sh
python3 -B claude-code/test_check_log.py     # 79 tests
python3 -B claude-code/mutate.py             # 377 broken copies, all caught, about 2 minutes
python3 -B claude-code/live_check.py         # needs the claude program; no account or key
```

- `live_check.py` runs the real Claude Code against a scripted model on 127.0.0.1 and a ticket server that writes down each call it receives. With 2.1.358 the server received two calls twice, one of them after a resume. `check_log` named those two and nothing else.
- On the 101 real log files that [claude-code-log](https://github.com/daaain/claude-code-log) publishes as test data (1,186 calls, Claude Code 1.0.24 to 2.1.114), it reports no violations and leaves 327 calls unjudged, almost all shell commands. Without the "never ran" rule it would have raised 7 false alarms there.
- 250 random sessions against a fake service that keeps its own book.

Linux, Python 3.13. NOT RUN: macOS, Windows, logs from a real MCP workload.
