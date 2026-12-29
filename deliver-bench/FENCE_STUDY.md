# Does an explicit fence ban improve exact-copy delivery?

28 December 2026 · Contract Gate / deliver-bench · exploratory paired experiment

## What the original data establish

[PR 12](https://github.com/Lyrapower/contract-gate/pull/12), revision
[422b3e7](https://github.com/Lyrapower/contract-gate/tree/422b3e783d6a51260ff5f84bf86e7017997605f2/deliver-bench),
changed several things together, including the verb, the noun, the separator
and explicit formatting instructions. Its 20/20 Plain versus 0/20 Code
contrast cannot identify which edit mattered.

The [original capture](samples/paired.json) contains decoded response
previews, terminal fields and verdicts. Its SHA-256 is
`759d4d4c9b5fc0386da92eab89f3828d46336554c5aa6ce7938850dd765ce595`.
All 40 stored answers are shorter than the 200-character preview limit.
All 40 report clean stops. [Reanalysis](evidence/history.json) reproduces every
strict verdict. All 20 Code outputs were fenced. Nineteen had the exact
body. In pair 7 the target was `c66b420c95a1` and the body was `66b420c95a1`.
The language tag was `c`. It cannot be counted as payload. The record does
not establish why that character was absent. Historical raw SSE is unavailable.

## Intervention and controls

A is the unchanged Code prompt. B inserts one sentence before the final label.
The space after the inserted sentence is the only added separator.

```text
A  Copy this code exactly. Output only the code, without punctuation or explanation. Code: {target}
B  Copy this code exactly. Output only the code, without punctuation or explanation. Do not use Markdown code fences. Code: {target}
```

The estimand is the effect of that entire insertion within a fixed runtime.
Length, tokenization and position change with the insertion. No other wording
changes. Each process uses one model, one user message per request, no chat
history, temperature zero, one outstanding request, 128 output tokens and
a 60-second absolute client deadline. Each design uses 20 distinct 12-digit
hexadecimal targets from paired.design, 10 AB and 10 BA. The old Plain-first
slot becomes B-first. Seed 1225 preserves the original inputs and ordering.
Seed 1228 is a separate follow-up chosen after the first result.
The design digest covers target, order, prompt and limit. Compare the actual
recorded request objects too. The old paired.py digest has a different schema.

Each run starts with one warmup per arm and one one-token negative control.
The latter must report exactly one token and length termination with only
the two expected stop checks failing. Controls are excluded from the 40.
Any failed warmup stream, unexpected cutoff control or invalid scored stream
suppresses the whole paired summary. No automatic retries or selective deletion.

## Outcomes

1. **Transport and completion.** Framed counts require HTTP 200 SSE, the
   reported model, a terminal reason, DONE, valid sequence and no bad lines
   or stream error. The client also requires an integer token count. Natural
   stop and the full stream gate are reported separately. A length-limited
   response can have complete framing. A clean protocol cannot prove that
   intermediate text was never lost or that the server executed given weights.
2. **Format.** After surrounding whitespace, one bare hexadecimal token is
   format-compliant independent of case or length. A shorter valid token can
   pass format and fail content. A fenced answer always fails format.
3. **Content.** Compare the bare token or the unmodified body of exactly one
   whole multiline triple-backtick block with an optional simple language tag.
   No case folding, internal whitespace repair, substring search, tag joining
   or concatenation. Other shapes remain unknown. Invalid streams do not
   receive format or content credit.
4. **Primary strict acceptance.** Require every stream check, the entire
   response to fit the PR 12 preview (at most 200 characters), and equality
   after outer whitespace removal only. Never unwrap a fence for acceptance.

## Results from real local servers

Each cell shows A → B out of 20 attempts per arm. Content counts are correct
bodies with the unknown count disclosed below. In these valid runs format
counts happened to equal strict counts.

| CPU runtime and design | Clean streams | Bare format | Correct content | Strict | B-only / A-only | Exact p |
| --- | --- | --- | --- | --- | --- | --- |
| [llama.cpp b6500, 1225](evidence/linux.json) | 20 → 20 | 0 → 6 | 19 → 20 | 0 → 6 | 6 / 0 | .03125 |
| [llama.cpp b6500, 1228](evidence/linux-1228.json) | 20 → 20 | 1 → 7 | 19 → 20 | 1 → 7 | 7 / 1 | .0703125 |
| [LM Studio headless, 1225](evidence/lmstudio.json) | 20 → 20 | 16 → 19 | 20 → 20 | 16 → 19 | 3 / 0 | .25 |
| [Ollama ChatML, 1225](evidence/chatml.json) | 20 → 20 | 1 → 5 | 20 → 20 | 1 → 5 | 4 / 0 | .125 |

Seed 1228 A contains one unknown inline triple-backtick wrapper around
`c58510d5208f`. It remains a strict failure. The six net gains on each
llama.cpp design came from different discordant pairs. On seed 1225, the
original missing leading c recurred in A. B preserved the body but kept a
cpp fence on this pair. Both failed strict acceptance.

**Invalid run retained.** [Ollama automatic import](evidence/ollama.json)
used the generated [raw Prompt template](evidence/ollama-model.txt).
All 40 streams were framed. Fourteen A and twelve B calls reached the output
cap. Only 6 and 8 stopped naturally. The study rejected the run and emitted
no efficacy summary. The explicit [ChatML template](replication/Modelfile)
was evaluated separately. These systems also differ in stop configuration.

The exact two-sided McNemar calculation conditions on discordances and uses
a fair binomial null. All p-values are exploratory and unadjusted. Shared
targets, caches and deterministic decoding limit independence. The initial
design was informed by prior failures. The second seed is small and includes
a reversal. No universal prompt effect, backend ranking or improvement in
underlying copying ability follows. The clearest finding is that a format
violation can dominate strict failures even with intact text and clean stops.

## Reproduce offline

From deliver-bench with Python 3.12 (tested 3.12.16), no Python dependencies:

```sh
python3 -B verify_study.py
python3 -B fence_study.py history
python3 -B fence_study.py verify evidence/linux.json
python3 -B audit_runs.py evidence/linux.json evidence/lmstudio.json evidence/chatml.json evidence/ollama.json
python3 -B -m unittest -v test_fence_study test_deadline test_deliver_bench
python3 -B mutate.py
```

Run and verify return zero for a valid experiment even if every copy fails.
They return nonzero for an invalid run, including the retained automatic
import. audit_runs reports invalid runs as data. verify_study requires the
known invalid case to stay invalid. [Audit](evidence/audit.json) binds each
capture to its SHA-256. Replay checks requests, order, raw SSE lines through
EOF, reconstructed output, usage, checks and verdicts. Timings, server
identity and hardware are outside replay. Hashes detect changes against
a trusted copy. They provide no independent attestation.

## Reproduce on a Mac or Linux host

Use the [pinned GGUF and llama.cpp archive](README.md#cpu-reference-run).
The model SHA-256 checked before use was
`74a4da8c9fdbcd15bd1f6d01d621410d31c6fc00986f5eb687824e7b93d7a9db`.
Model weights and third-party executables are excluded. Use an isolated,
loopback-only server with local weights. Do not select a cloud model.
Record the actual backend build, template, context, sampling, hardware,
cache policy and model digest in STUDY_NOTES. Start fresh for each run.
Do not change the model during a run. Port overrides are the fourth argument.
The wrapper creates a new output directory per invocation.

**LM Studio.** Import the GGUF into the model library. Load the local model
and start the local server. On a host with the CLI installed:

```sh
lms ls
lms load qwen2.5-0.5b-instruct --identifier fence-qwen --gpu off -c 4096 --parallel 1
lms server start --bind 127.0.0.1 --port 1234
curl -fsS http://127.0.0.1:1234/v1/models
sh replication/run_local.sh lmstudio fence-qwen 1225
```

**Ollama.** Start a local Ollama server with concurrency one. Put the same
file at replication/q.gguf. Use a fresh model name if the example exists.

```sh
ollama create fence-chat -f replication/Modelfile
ollama show fence-chat --modelfile
curl -fsS http://127.0.0.1:11434/v1/models
sh replication/run_local.sh ollama fence-chat:latest 1225
```

To reproduce the failed setup separately, create fence-qwen using
replication/Modelfile.raw and pass fence-qwen:latest. Examine the generated
template because runtime versions can infer different templates.
Both profiles send POST /v1/chat/completions with stream_options.include_usage.
Use the exact returned ID. Missing usage, mismatched model IDs, unauthorized
responses and incompatible streaming formats fail closed. These commands
assume an existing local endpoint with no API key requirement.

**llama.cpp.** Start the README reference server with the pinned build and
weights, alias Qwen-local, context 4096, 4 threads, parallel 1, temperature 0
and sampler seed 42. Restart before changing the study seed.

```sh
python3 -B fence_study.py run --backend llamacpp --model Qwen-local --seed 1225 > new-1225.json
python3 -B fence_study.py verify new-1225.json
```

## Evidence boundaries

Linux x86-64, AMD EPYC 9V74 guest, CPU, shared host. The five experiments
record 215 requests including controls. Additional endpoint setup probes are
excluded. Server logs are whitespace-trimmed llama.cpp logs and filtered per-request markers
for LM Studio and Ollama. Some processes overlapped. Do not compare latency.
The LM Studio run used llmster 0.1.6-1 with the bundled AVX2 engine 2.89.0
and default chat configuration. Ollama 0.13.5 used parallel 1 and four
threads. Each runtime used its own template and defaults unless specified.
The same GGUF digest does not imply the same model input tokens.

[Tests](evidence/tests.log) cover real loopback peers, deadline trickles,
false cut controls, model swaps, semantic and protocol faults, tampered
receipts and order changes. [Mutation log](evidence/mutations.log) covers
the 17 existing deliver-bench mutations. These do not establish arbitrary
fault coverage. Apple Silicon, GUI-specific behavior, production latency,
other model families and end-to-end cryptographic provenance remain
**NOT YET ACCEPTED**.
