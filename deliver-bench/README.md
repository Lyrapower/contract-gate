# deliver-bench v1.2

[Apple Silicon replication and independent verification](MAC_STUDY.md)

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

For a real llama.cpp run see the samples below. One request at a time. The token-count range (0.2 to 12 characters per token) is a rule of thumb. `--needle-ctx` counts characters, not tokens.

MIT licence.

### Local delivery series (standard library)

On Mac or Linux, use an already running OpenAI-compatible streaming server.
Select the exact loaded model ID. Example for a server listening on port 1234:

```sh
python3 -B local_series.py --port 1234 --model NAME --repeats 20 --context 512 --timeout 60 > receipt.json
```

The client uses IPv4 loopback with no environment proxy or redirects. It does
not load or unload models. Check server-side routing separately. A loopback
endpoint can forward requests elsewhere and its reported model and usage
are self-reports. No authentication or model attestation is implied.
Use synthetic inputs only. Receipts include response excerpts and OS version.

* One warmup, one forced one-token cutoff, then alternating random string
  copies and fixed needle probes. The per-request deadline includes startup.
  Exit 0 requires a successful warmup, the expected length rejection with one
  token and otherwise clean checks, and every scored request accepted. Exit 1
  retains failed trials. Unsupported streaming usage or missing model identity
  fails closed. Exit 2 signals invalid CLI arguments.
* Read trial `accepted` for scoring. Nested `report.ok` covers stream checks
  including the needle when present. Copy additionally requires exact output
  apart from surrounding whitespace. A fixed needle alone can be replayed.
  A random copy tests freshness but cannot prove model execution.
* Each task has its own accepted-only median and nearest-rank p95. TTFT is
  time to the first visible content chunk. Rate estimates use reported tokens
  divided over visible chunk intervals per the single-request estimator.
  A single chunk may have no measurable rate. For five samples p95 is the max.
  Never rank models by accepted-only speed without the attempt denominators.
* Record machine, memory, backend/version, weight digest, context limit,
  sampling, concurrency and cache settings beside each receipt. Keep these
  constant for comparisons. Report cold load separately.

### CPU reference run

[Code wording](samples/code.json) and [plain wording](samples/plain.json)
were collected in that order in one server process. Linux x86-64 guest,
AMD EPYC 9V74, 9 visible CPUs, CPU-only llama.cpp b6500 (a7a98e0f),
default cache behavior, shared host. Other tests could run concurrently.
These are delivery examples, not hardware rankings.

* [Server archive](https://github.com/ggml-org/llama.cpp/releases/download/b6500/llama-b6500-bin-ubuntu-x64.zip)
  SHA-256 `716803084e565fe779bc2d01ea576c418be141f8fabac97509bc6d7c3cd786b2`
* [Qwen2.5-0.5B-Instruct Q4_K_M](https://huggingface.co/Qwen/Qwen2.5-0.5B-Instruct-GGUF/blob/9217f5db79a29953eb74d5343926648285ec7e67/qwen2.5-0.5b-instruct-q4_k_m.gguf)
  SHA-256 `74a4da8c9fdbcd15bd1f6d01d621410d31c6fc00986f5eb687824e7b93d7a9db`

```sh
llama-server -m qwen2.5-0.5b-instruct-q4_k_m.gguf -a Qwen-local -c 4096 -t 4 -np 1 --port 18080 --temp 0 --seed 42
# In another shell, run each separately. Random strings change on every run.
python3 -B local_series.py --port 18080 --model Qwen-local --style code > code.json
python3 -B local_series.py --port 18080 --model Qwen-local --style plain > plain.json
```

In the recorded runs both styles found 5/5 needles and rejected both
one-token cutoffs across the pair. All five code-style copies had a clean
stream but added Markdown fences (0/5 accepted). Plain explicitly forbade
backticks and Markdown (5/5 accepted). Different random inputs, small samples
and fixed run order preclude attributing a general effect to wording.

NOT YET ACCEPTED — Apple Silicon performance, LM Studio and Ollama
compatibility, long-context capacity and semantic task quality.

### Paired wording experiment

```sh
python3 -B paired.py --model Qwen-local --port 18080 --seed 1225 --pairs 20 > paired.json
```

Use the CPU reference setup above with a fresh server. For another backend
supply its exact served ID and port. Keep seed, pair count and Python version
fixed. Compare design_sha256 and the ordered inputs first. Record model digest,
chat template, server build, sampling and cache configuration separately.
Use identical weights and settings where supported. Otherwise label the
comparison as different systems. The port must accept the same local protocol
as local_series. Missing model or usage, a broken cutoff control, or any
stream failure invalidates the comparison. Exit zero means a valid experiment,
even when exact-copy accuracy is zero.

After two warmups and a one-token cutoff, each 12-digit hex string is
submitted twice. Half the pairs start with each wording. Order is seeded,
with no retries. Only surrounding whitespace is stripped. The summary
counts concordant pairs and wins by wording, stratified by first wording.
The two-sided exact McNemar test conditions on discordant pairs, assuming
independent pairs and equally likely directions under the null. Times are
HTTP seconds for accepted copies only. Codes are reproducible, so this
experiment cannot detect a server that knows the fixtures.

[Recorded Linux run](samples/paired.json), same Qwen and llama.cpp binaries
and flags as above, 43 requests. All 40 scored streams stopped cleanly.
Plain won 10/10 when first and 10/10 when second. Code scored 0/20.
Exact two-sided p = 0.00000190735. The prompts differ in multiple ways.
This follow-up on the same model does not isolate which words mattered.
The server shared cache state. Cross-backend and Mac replication remain
**NOT YET ACCEPTED**.

### One-clause fence experiment

[Read the research note](FENCE_STUDY.md) for controls, raw SSE captures,
the invalid default-template run and local LM Studio / Ollama commands.
Run `python3 -B verify_study.py` offline. Format and content diagnostics
never override the original acceptance rule.
