# deliver-bench v1.2

A zero-dependency script (Python 3 standard library) that sends one streaming request to an OpenAI-compatible server and checks that the answer was actually delivered, not only how fast it was.

```
python3 -B deliver_bench.py --base http://127.0.0.1:8000 --model NAME [--needle-ctx 48000] [--json]
python3 -B test_deliver_bench.py
python3 -B test_deadline.py
python3 -B mutate.py
```

Exit codes: `0` delivered, `1` a check failed, `2` network or protocol error.

It reports time to first token, inter-token latency and per-user decode rate, then checks: the stream ended with `[DONE]`, the first and only terminal choice has the natural `stop` reason, no explicit error/refusal/tool-call delta or choice after the terminal event, the content is not empty, no malformed events, and the reported token count is plausible. `--needle-ctx N` hides a phrase in N characters of filler and requires it in the answer.

v1.1: an answer cut off by `max_tokens` (`finish_reason: length`) now fails; v1.0 passed it. A non-object event counts as malformed instead of crashing.

v1.2: non-text finishes and in-band errors cannot pass even if the stream has visible text and `[DONE]`. A usage-only trailer is allowed; repeated terminal choices and text after a terminal choice are not. Timing of rejected or incomplete text remains visible with `metrics_scope: unaccepted_observed_text`; do not compare it as a completed answer. These are text-only delivery checks, not proof of semantic correctness or successful tool execution.

### Whole-request deadline

`--timeout` accepts a finite positive number of seconds (default 600).
A monotonic timer in the calling process covers worker startup, connection,
headers, stream reads and result transfer. A fresh Python interpreter owns the
socket. Its input travels through a pipe. Expiry kills and reaps the worker,
discards late results and returns exit 2 without a JSON report. This cannot
cancel computation already running on a remote server. Scheduling, process
creation and cleanup can add wall time. TTFT and total_s still measure the
HTTP request inside the worker, excluding interpreter startup.

The 13 delivery tests and 17 original mutations cover stream semantics.
The deadline suite uses a real loopback server. It writes every 40 ms for
two seconds, then sends a valid completion. With a 0.6 s budget the old
client accepted all three responses (partial line, SSE heartbeats and
unfinished HTTP header). The corrected client exited 2 at 0.610, 0.604 and
0.603 seconds in a local run. Each peer observed disconnect before completion.
The suite also rejects zero, negative and non-finite budgets.

NOT RUN: real model servers. One request at a time. The token-count range (0.2 to 12 characters per token) is a rule of thumb. `--needle-ctx` counts characters, not tokens.

MIT licence.
