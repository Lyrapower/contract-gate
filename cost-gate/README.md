# cost-gate 1.0

Checks whether a reported LLM bill follows from the logged usage.
Zero dependencies. Python standard library; run so far only on 3.13.

Cost numbers for agents are easy to get wrong without noticing. One provider counts cached tokens inside the prompt
count, another beside it. A gateway drops the cache fields. A model name has a dot where the price table has a dash.
Most meters fill the hole with a default and print a number anyway.

*Six Pitfalls in Measuring the Cost of Coding Agents* (arXiv:2612.15434) reports a panel that showed $266.87 where the
account was charged $144.33, because the cache split was missing, and a model-name mismatch that undercounted 6.9 times.
Its advice: price from the provider's usage block, fail on unknown models and missing splits, give a range where
accounting is missing, and reconcile with the ledger. This is a small checker for those four.

## Run

```
python3 -B make_examples.py examples
cd examples
python3 -B ../cost_gate.py good.jsonl --prices prices.json --claims good.claims.json                # exit 0
python3 -B ../cost_gate.py no_discount.jsonl --prices prices.json --claims no_discount.claims.json  # exit 1
```

**The log**: one JSON object per model call. `usage` is the provider's block, copied as it came, or `null` if the call
failed without one. You write the log from your own harness; there is no importer.

```
{"id": "msg_1", "run": "task-7", "api": "anthropic", "model": "sonata-5", "usage": {"input_tokens": 1000, ...}}
```

| `api` | how cached tokens are counted |
|---|---|
| `anthropic` | beside `input_tokens`: `cache_read_input_tokens`, `cache_creation_input_tokens` (5 minutes / 1 hour) |
| `openai-responses` | inside `input_tokens`: `cached_tokens`, `cache_write_tokens` (30 minutes / 12 hours) |
| `openai-chat` | inside `prompt_tokens`, same detail fields. Also for gateways that speak this format |
| `deepseek` | inside `prompt_tokens`: `prompt_cache_hit_tokens` + `prompt_cache_miss_tokens` |

**The price table** is yours. Prices are strings, per 1, 1000 or 1000000 tokens. Model names must match exactly.

```
{"per_tokens": 1000000, "models": {
  "sonata-5": {"input": "2.00", "output": "10.00", "cache_read": "0.20", "cache_write": "2.50", "cache_write_long": "4.00"},
  "home-model": {"input": "0", "output": "0", "no_cache": true}}}
```

`cache_write` is the shorter lifetime, `cache_write_long` the longer one. `no_cache` says that this model never bills a
cache, so a missing split is fine.

**The claims** are what somebody reports: a dashboard, a table in a paper, the provider's ledger. The amount is a
string and counts as rounded to its last digit, so `"0.46"` means 0.455 to 0.465. `runs` and `calls` are optional.

```
[{"name": "dashboard", "usd": "0.46", "runs": ["task-7"], "calls": 3}]
```

## What it reports

| finding (exit 1) | meaning |
|---|---|
| `CLAIM_TOO_LOW`, `CLAIM_TOO_HIGH` | the usage cannot give this amount. `looks_like` names common mistakes that give exactly it |
| `CALLS_DIFFER` | the claim covers another number of calls than the log |
| `BROKEN_USAGE` | a usage block contradicts itself, such as more cached tokens than prompt tokens |

| gap (exit 3) | meaning |
|---|---|
| `UNKNOWN_MODEL` | not in the price table; similar names are shown, never used |
| `NO_PRICE` | tokens of a kind that has no price in the table |
| `NO_USAGE` | a call without a usage block |
| `NO_CACHE_SPLIT` | the block does not say how much was cached |
| `NO_WRITE_LIFETIME` | cache writes without a lifetime, and the two prices differ |
| `UNPRICED_FIELD` | a non-empty usage field this program does not know, such as a paid tool or a batch tier. `--ignore-field` if you know it is not billed |
| `CONFLICTING_USAGE` | the same call id with different usage |

A gap makes the cost a range (`low`, `high`; `high` is null when nothing limits it). A claim outside the range is still
wrong. A claim inside it is `CANNOT_TELL`, which is not a pass. The same record twice is counted once and shown in
`repeated_records`. `cold` is the cost had every input token been charged the full input price.

Exit codes: `0` every call priced and every claim agrees, `1` findings, `2` bad input, `3` gaps or no calls.

## What it cannot tell

- It believes your price table and your log. A wrong price passes; so does a call nobody logged, unless the claim has
  `calls`. (Both are pinned as tests.)
- `looks_like` is a hint. Different mistakes can give the same amount.
- An amount cut off instead of rounded can be reported as too low.
- One price per kind of token: no long-context tiers, no prices that change over time, no batch discount.
- A price table with only one cache-write price is applied to all writes whose lifetime is not said.
- Gemini and Bedrock formats are not covered. For `openai-chat` I found no official page naming the cache-write field;
  the Responses name is assumed. Local servers often leave cache fields out: use `no_cache`.

Related tools, going by their own pages and not run: LiteLLM has an experimental reconciliation of its tracked spend with
the provider's bill; llm-spendguard compares its own ledger with provider billing and refuses unknown models. Both check
the calls that went through them. This one checks a number somebody else reports against a log you already have, gives a
range when the cache split is missing, and names mistakes that fit.

## Verified

Linux, Python 3.13.18:

- `python3 -B test_cost_gate.py`: 25 tests, exit 0. Only exit codes and `--json` fields are judged. Example costs are
  worked out by hand. 400 random bills come from a simulated provider that bills from the true token split and then
  writes the usage block in one of the four styles; with the split removed, the true bill must lie inside the range.
- `python3 -B mutate.py`: 153 deliberate breaks, all caught, exit 0. First run: 148 of 156; that led to more
  cases, and three pieces of code that could not change a result were removed.
- 100,000 calls: 9.5 s.
- Field meanings were read on Anthropic's and OpenAI's prompt caching pages and NVIDIA's vendor usage field reference
  (DeepSeek, OpenAI chat). The paper was read through a fetch tool, not page by page.

macOS arm64, Python 3.13, 2026-12-31: 25 tests, exit 0; 153/153 deliberate breaks caught.

NOT RUN: logs or bills from a real provider.

MIT License.
