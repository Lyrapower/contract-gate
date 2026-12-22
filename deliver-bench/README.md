# deliver-bench v1.1

A zero-dependency script (Python 3 standard library) that sends one streaming request to an OpenAI-compatible server and checks that the answer was actually delivered, not only how fast it was.

```
python3 -B deliver_bench.py --base http://127.0.0.1:8000 --model NAME [--needle-ctx 48000] [--json]
python3 -B test_deliver_bench.py
python3 -B mutate.py
```

Exit codes: `0` delivered, `1` a check failed, `2` network or protocol error.

It reports time to first token, inter-token latency and per-user decode rate, then checks: the stream ended with `[DONE]`, there is a finish reason, the answer was not cut by `max_tokens`, the content is not empty, no malformed events, and the reported token count is plausible. `--needle-ctx N` hides a phrase in N characters of filler and requires it in the answer.

v1.1: an answer cut off by `max_tokens` (`finish_reason: length`) now fails; v1.0 passed it. A non-object event counts as malformed instead of crashing.

Tests: 9, against an in-process fake server. Mutants: 13.

NOT RUN: real model servers. One request at a time. The token-count range (0.2 to 12 characters per token) is a rule of thumb. `--needle-ctx` counts characters, not tokens.

MIT licence.
