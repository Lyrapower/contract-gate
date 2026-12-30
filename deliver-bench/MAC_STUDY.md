# Apple Silicon replication of the one-clause copy study

**Apple Silicon inference · NOT YET ACCEPTED.** The Linux records in [the original study](FENCE_STUDY.md) supply regression data. The loopback test plays recorded responses through the HTTP client. Neither counts as a Mac model run.

## Run locally

Use a native arm64 Python 3.12 and a fresh output directory. No Python dependencies, credentials, remote model calls or automatic installations are needed. Configure both services following [the existing setup](FENCE_STUDY.md#reproduce-on-a-mac-or-linux-host) and keep the loaded models fixed. Use LM Studio on 127.0.0.1 port 1234 and Ollama on port 11434. Select the same Qwen2.5 0.5B Instruct Q4_K_M file for both. The pinned SHA256 is 74a4da8c9fdbcd15bd1f6d01d621410d31c6fc00986f5eb687824e7b93d7a9db. The explicit ChatML template is in replication/Modelfile. Use 4096 context and one concurrent request. Record actual settings and versions. If needed override the default IDs with --lm-model and --ollama-model using exact /v1/models IDs.

From deliver-bench run the following after placing the GGUF at replication/q.gguf and loading it into LM Studio as fence-qwen. The create command assumes a new Ollama name. Skip it for an existing matching model.

~~~sh
ollama create fence-chat -f replication/Modelfile
ollama show fence-chat --modelfile
python3 -B mac_study.py --gguf replication/q.gguf --out ../mac-run-01 \
  --notes "LM Studio $(lms --version), Ollama $(ollama --version), LM default template, Ollama ChatML, context 4096, concurrency 1, GPU auto, cache default"
~~~

Retain the printed manifest digest separately when collecting evidence. Copy the run directory to an independent machine with a trusted copy of mac_verify.py. Substitute the original digest below. Do not recompute the trusted value from the submitted folder.

~~~sh
python3 -I -B mac_verify.py ../mac-run-01 ORIGINAL_MANIFEST_SHA256
~~~

A nonzero exit, missing manifest or incomplete output blocks acceptance. Keep invalid captures for diagnosis and use a fresh directory to repeat. The manifest includes model inventories and operator notes. Inspect them before sharing.

## Design and interpretation

LM Studio then Ollama use seed 1225. Ollama then LM Studio use seed 1228. These seeds select targets and prompt order. Temperature is zero. Each block has two warmups, one required one-token length cut and 20 balanced pairs. The 172 calls include 160 scored attempts. The only within-pair change is the sentence prohibiting Markdown fences. Compare within a backend and seed. Template, cache, quantization and scheduling may confound backend comparisons.

Independent verification pins both original trial schedules, checks request bodies and recorded HTTP fields, parses SSE events through the final blank line, and reconstructs text and token usage. Natural stop and a valid stream are required for both warmups and all scored records. The cut must end by length with one token. A fenced answer always fails strict acceptance. Only outer whitespace may be stripped and the original response may contain at most 200 characters. Format, exact payload and unclassified payload counts are diagnostic. A valid run can have zero strict successes.

The standalone verdict covers per-trial decisions and arm counts. The runner also checks the original analysis including paired statistics. Timing is outside the independent verdict. Host metadata, local weight digest and served IDs are consistency checks. They cannot prove backend weight residency, exclude a local impersonator or authenticate a bundle fabricated before the digest was witnessed. Independent host and model attestation remain **NOT YET ACCEPTED**.

## Offline evidence

~~~sh
python3 -B verify_study.py
python3 -B test_mac_study.py
~~~

The independent reader revisits 215 historical requests. Strict code and ban counts were 0 and 6, 1 and 7, 16 and 19, and 1 and 5 out of 20 for linux, linux-1228, lmstudio and chatml respectively. The raw Ollama profile has 26 unexpected length stops and no efficacy estimate. The HTTP fixture runs 172 local POSTs using two saved schedules. Synthetic host fields exist only in the temporary test directory to exercise manifest verification. Negative tests cover request changes, omitted or duplicated trials, event corruption, altered scores, inventory mismatches and digest substitution.
