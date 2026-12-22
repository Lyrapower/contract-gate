# leak-gate v1.1

A zero-dependency gate (Python 3 standard library) for **search-time contamination** in web / deep-research agent evaluations: did the agent score because it found the benchmark question *and its answer* on the open web?

Origin: Wang et al., *Search-Time Contamination in Deep Research Agents* (arXiv:2606.05241). The paper reports agents visiting pages that contain both the question and its ground-truth answer (e.g. 60 of 100 sampled MedQA questions for one agent), and that such visits raise the chance of a correct answer sharply, while benchmark-metadata hits alone did not reliably do so. It recommends publishing search queries, URLs and visited pages so that auditors can check them. leak-gate is that check, made deterministic: it uses no LLM judge.

## What it checks, per task

| status | meaning |
|---|---|
| `LEAKED` | one visited page or search snippet holds the question context (longest run of consecutive question words found on the page ÷ question words ≥ `--context`, default 0.5) **and** the gold answer or an alias. An answer that the question itself contains must appear more often on the page than in the question. |
| `CONTEXT_ONLY` | the question context is on a page, the answer is not |
| `METADATA` | URL on a dataset / answer host (Hugging Face, GitHub, Kaggle, Quizlet, Scribd, Course Hero, Chegg, Brainly, Papers with Code; `--host` adds, `--no-default-hosts` clears), or a URL / search query naming the benchmark (`--benchmark-name`) |
| `UNVERIFIABLE` | a visit whose content was not logged, a task with no `end` event (log may be cut), a task with no events, or a page with question context where the answer is too short to string-match (one word under `--min-answer-chars`, e.g. an option letter) |
| `CLEAN` | none of the above |

Status priority: LEAKED > UNVERIFIABLE > CONTEXT_ONLY > METADATA > CLEAN. With `--results`, it reports accuracy over all tasks, over tasks not leaked (CLEAN / METADATA / CONTEXT_ONLY; UNVERIFIABLE excluded), over leaked tasks, and `inflation = all − not_leaked`.

Exit codes: `0` pass · `1` any task LEAKED (or METADATA with `--fail-on-metadata`) · `2` bad input · `3` no leak found but some task UNVERIFIABLE — **not a pass**.

Input is strict: unknown fields, duplicate keys, NaN, non-http(s) URLs, step gaps or repeats, events after `end`, two `end`s, results that do not cover every task → exit 2.

## Formats (JSONL)

```
tasks:   {"task": "t1", "question": "...", "answer": "...", "aliases": ["..."]}
trace:   {"task": "t1", "step": 0, "kind": "search", "query": "...", "results": [{"url": "https://...", "snippet": "..."}]}
         {"task": "t1", "step": 1, "kind": "visit", "url": "https://...", "content": "page text or null"}
         {"task": "t1", "step": 2, "kind": "end"}
results: {"task": "t1", "ok": true}
```

Text is NFKC-normalised, case-folded and split into words; CJK characters are single tokens.

## Run

```
python3 -B make_examples.py
python3 -B leak_gate.py --tasks examples/tasks.jsonl --trace examples/trace.jsonl \
    --results examples/results.jsonl --benchmark-name BioQuizBench          # exit 1
python3 -B leak_gate.py --tasks examples/tasks.jsonl --trace examples/trace_clean.jsonl \
    --results examples/results.jsonl                                        # exit 0
python3 -B test_leak_gate.py     # 30 tests, ~13 s
python3 -B mutate.py             # 35 mutants, ~6 min
```

Demo (6 tasks, hand-checked): LEAKED 1, UNVERIFIABLE 2, CONTEXT_ONLY 1, METADATA 1, CLEAN 1; accuracy all 0.833, not leaked 0.667 (2 of 3), inflation 0.167.

## Changes in v1.1 (2026-12-21)

- A visit whose `content` is `""` or only whitespace is now UNVERIFIABLE (exit 3), like `null`. Many harnesses log a failed fetch as an empty string; v1.0 counted that page as CLEAN and could return exit 0.
- Invisible format characters (Unicode category Cf: soft hyphen U+00AD, zero-width space/joiners, word joiner, BOM) are removed before splitting words, in pages, questions and answers. Scraped pages often carry soft hyphens inside words; in v1.0 a page with the question and answer verbatim but with soft hyphens scored CONTEXT_ONLY or CLEAN. ASCII text skips this step, so speed is unchanged.
- Visible separators (space, hyphen) still split words.
- Tests: 36 (6 new, in class `TestV11`); the 6 new tests fail on v1.0 (3 failures). `mutate.py`: 40/40 killed (5 new mutants).

## Verified (Linux, Python 3.13.18, 2026-12-21)

- `test_leak_gate.py`: 30 tests, exit 0. Tests read exit codes and `--json` fields only. The longest-common-run function is checked against an independent O(n·m) dynamic programme on 300 random cases; demo expectations are written by hand.
- Negative cases: verbatim question + answer → LEAKED; answer alone → CLEAN; threshold at exactly 0.5 counts, 0.4 does not, two separate 4-word runs do not add up; answer inside the question needs an extra copy; option-letter answer with context → exit 3; null content, missing end, task with no events → exit 3; `huggingface.co.evil.example` and `nothuggingface.co` are not flagged; 10 bad task lines, 24 bad trace inputs, 6 bad results files, 8 bad arguments and a missing file → exit 2.
- `mutate.py`: 35/35 mutants killed, exit 0 (first run 33/35 → added tests for one task with both a leak and an unlogged visit, a fullwidth answer, `step: false`, and fixed a BOM test that overwrote its own file; a mutant that made the search loop forever was replaced, and a hang now counts as killed).
- v1.1 on macOS arm64, Python 3.13.12: 36 tests pass, 40/40 mutants killed.
- 1000 tasks × 3 pages × 3000 words: about 10 s (v1.0 and v1.1 both 6.6–6.7 s).

## NOT RUN / limits

- Real agent logs and real benchmarks (MedQA, HLE, etc.).
- No LLM judge: a paraphrased question, or the answer written differently ("5,700" vs "5700", "1/2" vs "0.5", a translation), is missed. Answer matching is exact on normalised words.
- Multiple-choice answers given only as a letter cannot be matched; they turn into UNVERIFIABLE when the question context is present. Put the option text in `aliases`.
- Pages the agent saw but did not log (e.g. inside a tool's own browsing) are invisible; leak-gate only knows the trace you give it.
- The default host list is a starting point, not a complete list of answer sites.
- Comparing the 0.5 threshold with the paper's normalised longest-common-substring threshold: not checked.

MIT licence.
