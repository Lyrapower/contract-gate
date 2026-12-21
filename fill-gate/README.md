# fill-gate: standalone numeric and parser repair

This is a **new, zero-dependency implementation** for checking supplied fills
against a stated no-price-improvement policy. The original fill-gate ZIP/source
was unavailable. Compatibility with an unseen original release is **NOT YET
ACCEPTED**; the protocol here is explicitly `fill-gate-standalone-1`.

The three reported defects are addressed directly:

| Reported defect | Implemented behavior |
| --- | --- |
| `2.3999999999999995` compared with ask `2.40` becomes an unquestioned improvement violation | Preserve the exact difference and classify bounded float-tail cases as `NUMERIC_AMBIGUITY` by default. A caller can explicitly select strict decimal comparison or a bounded binary64 allowance. |
| UTF-8 BOM at the start of CSV breaks header matching | Consume the leading BOM, normalize header whitespace/case, and accept the three required columns in any order. Normalized header collisions still fail. |
| Duplicate JSON keys silently use the last value | Reject repeated decoded keys at every nesting level, including escaped spellings such as `price` and `\u0070rice`. Reject the entire input when a later record is invalid. |

**这里是新的独立实现；未拿到原始源码，因此不声称已修补或兼容原版。**
默认把浮点尾差保留为“数值未决”，明确选择 `float64` 才允许受限尾差；
真实成交、报价真实性和日志完整性均未验证。

## Run it

The standalone checker requires `math.ulp` support (Python 3.9 or later).
The test, mutation and reproduction harnesses require Python 3.10 or later
with the standard-library module registry available; without that capability
they stop before loading the target source. The release evidence records the
exact interpreter and operating system actually exercised; other runtimes
remain **NOT YET ACCEPTED** until the same checks are run there.
No installation or network request is required.

From this directory:

```bash
python3 -I -B fill_gate.py examples/quotes.csv examples/fills_exact.jsonl --json
python3 -I -B fill_gate.py examples/quotes_bom.csv examples/fills_exact.jsonl --json
```

Both commands should return exit **0**, with `status: "CHECKED_SCOPED"`.
The scope is supplied-record arithmetic. Every report explicitly includes:

```json
{
  "execution_verified": false,
  "trace_complete": false,
  "quote_authenticity_verified": false,
  "execution_acceptance": "NOT YET ACCEPTED"
}
```

Keep `-I` in CLI invocations to isolate Python startup from the current directory,
script-directory module shadowing, and `PYTHONPATH`. `-B` also avoids creating
bytecode caches. Neither flag creates an OS sandbox against hostile same-user
processes or protects a modified interpreter/source file.

## The numeric policy is explicit

This checker models **taker fills with no price improvement**. With zero economic
tolerance, a buy must have `price >= ask`, and a sell must have `price <= bid`.
Actual trading can legitimately improve a price; this tool does not decide
whether real market fills are correct or executable.

Exact signed improvement is:

- Buy: `ask - price`.
- Sell: `price - bid`.

All input decimal lexemes are converted to exact rational values. Decision
arithmetic does not depend on a rounded subtraction or the ambient decimal
precision. The exact improvement remains in every row's diagnostics.

For the reported buy example, `2.40 - 2.3999999999999995` is exactly
`0.0000000000000005`. That value can be a serialization tail, but its spelling
alone cannot prove the caller intended exactly `2.40`.

| `--numeric-policy` | Behavior above explicit `--tolerance` | Report for the example | Exit |
| --- | --- | --- | --- |
| `classify` — default | A positive excess inside the permitted float64 band remains unresolved | `NUMERIC_AMBIGUITY` | 3 |
| `strict` | Exact comparison; no roundoff allowance | `PRICE_IMPROVEMENT` | 1 |
| `float64` | Explicitly permit the bounded float64 heuristic while preserving the exact difference | `ROUNDOFF_ALLOWED` | 0 |

Run all three paths:

```bash
python3 -I -B fill_gate.py examples/quotes.csv examples/fills_float_tail_buy.jsonl --json
python3 -I -B fill_gate.py examples/quotes.csv examples/fills_float_tail_buy.jsonl --json --numeric-policy strict
python3 -I -B fill_gate.py examples/quotes.csv examples/fills_float_tail_buy.jsonl --json --numeric-policy float64
```

The band is `4 * max(ulp(float(price)), ulp(float(reference)))`. Its **entire
value** must be at most `--max-roundoff`, whose default is `1e-12`. The allowance
is disabled when the entire band exceeds that cap or conversion yields overflow,
nonfinite, zero, or subnormal values. The cap is not a blanket fixed epsilon
applied to all prices.

`--tolerance` is a separate, explicitly chosen economic tolerance, default **0**.
A positive improvement within that tolerance is `TOLERANCE_ALLOWED`. Above the
tolerance, only the remaining excess is considered for the roundoff band. For
example, `--tolerance 0.01` intentionally permits an exact `0.01` improvement under
this configured policy. That is a changed acceptance rule, not evidence that the
original comparison was numerically mistaken.

A genuine `0.01` improvement exceeds the default allowance and exits **1**:

```bash
python3 -I -B fill_gate.py examples/quotes.csv examples/fills_real_improvement.jsonl --json
```

## Input protocol

### Quotes: CSV

Exactly three columns are required: `quote_id`, `bid`, `ask`. Column order is free;
header names are trimmed and lowercased before collision/required-column checks.
A UTF-8 BOM is consumed only at the beginning of the file.

```csv
quote_id,bid,ask
q1,2.39,2.40
q2,10.00,10.05
```

Quote IDs must be unique. Bid must be nonnegative, ask positive, and bid cannot
exceed ask. Wrong row lengths, empty input, header-only input, duplicate normalized
headers, and duplicate quote IDs are input errors.

### Fills: JSONL

Each line is one object with required fields `fill_id`, `quote_id`, `side`, and
`price`. Only the optional `metadata` object is additionally permitted.

```jsonl
{"fill_id":"buy-at-ask","quote_id":"q1","side":"buy","price":2.40}
{"fill_id":"sell-at-bid","quote_id":"q1","side":"sell","price":2.39,"metadata":{"fixture":true}}
```

`side` is exactly `buy` or `sell`; `price` is a positive decimal number or decimal
string. IDs are bounded ASCII identifiers and fill IDs must be unique. Every fill
must reference an available quote ID. The input format contains no timestamp,
liquidity or source authentication fields; metadata does not supply those
assurances.

Empty/blank records, duplicate decoded keys at any depth, unpaired Unicode
surrogates, nonfinite numbers, unknown fields, missing fields, malformed JSON and
unknown quote references are rejected. An invalid later record does not become
partial acceptance of the preceding records. A leading UTF-8 BOM is also accepted
for JSONL; one terminal newline is allowed.

Limits are explicit: 8 MiB per input file, 10,000 records per file, 64 KiB per JSON
record, JSON container depth 32, numeric token length 128, and decimal exponent
magnitude 1,000. The implementation also rejects nonregular input files and
checks ordinary file identity/metadata before and after reading.

### Python API

The API accepts parsed quote/fill values through the same validation path:

```python
from pathlib import Path
from fill_gate import parse_quotes, parse_fills, evaluate

quotes = parse_quotes(Path("examples/quotes.csv").read_text(encoding="utf-8"))
fills = parse_fills(Path("examples/fills_float_tail_buy.jsonl").read_text(encoding="utf-8"))
report = evaluate(quotes, fills, numeric_policy="classify", tolerance="0", max_roundoff="1e-12")
if report["exit_code"] != 0:
    print(report["status"], report["results"])
```

Use decimal strings, integers or `Decimal` for direct API numbers. Python `float`
and boolean inputs are rejected because a preexisting binary float does not
preserve its original decimal lexeme. Once an upstream caller has already parsed
JSON with duplicate-key last-wins behavior, a plain Python dictionary cannot
recover the lost keys; use `parse_fills()` or `loads_strict()` on the original
text to enforce duplicate-key rejection.

## Exit codes and output

| Exit | Top-level status | Meaning |
| --- | --- | --- |
| 0 | `CHECKED_SCOPED` | All supplied rows satisfy the explicitly selected numeric policy |
| 1 | `VIOLATIONS` | At least one supplied row violates that policy |
| 2 | `INPUT_ERROR` | Input/configuration data is invalid, ambiguous to parse, unsupported or oversized |
| 3 | `NOT_YET_ACCEPTED` | No policy violation was found, but at least one numeric ambiguity remains |

Violations take precedence over numeric ambiguity in a mixed file. Argparse
usage errors also exit 2 and use its standard stderr diagnostics.

Each numeric result includes `fill_id`, `status`, `exact_improvement`,
`roundoff_bound` and `tolerance` as strings, with quote/side/reference diagnostics.
CLI reports include SHA-256 hashes of the exact local input bytes read. Hashes
identify those bytes; they do not establish who supplied them or whether their
contents describe real events.

## Reproduce the smoke checks

```bash
python3 -I -B smoke.py --out /tmp/fill-gate-smoke.json
```

The smoke runner invokes the actual CLI in isolated subprocesses against copies
of the example bytes. It covers both sides, all three float-tail policies, a real
improvement, an exact tolerance boundary, BOM and reordered CSV headers,
normalized header collisions, root/nested/escaped duplicate JSON keys, late bad
records, empty inputs and a harmless `json.py` shadow-import marker. Successful
scoped and expected rejection cases are checked separately.

Its evidence includes each command, working directory, explicitly supplied
minimal environment, UTC timestamps, return code, stdout/stderr, source and input
hashes, and individual expectations. `LOCAL_SMOKE_VERIFIED` is emitted only when
all actual observations match their expected outcomes. It is not a market or
execution verdict. Synthetic fixtures are visibly named and contain no live
accounts, keys or fills.

## Reproduce tests, mutation checks and runner isolation

Run the complete local campaign into a **new directory outside this source
directory**. Existing evidence is never silently overwritten:

```bash
python3 -I -B reproduce.py --output /tmp/fill-gate-reproduction
```

The orchestrator checks the full source-based test suite, the actual CLI smoke
cases, the runner's module/bytecode isolation probes, and the targeted mutation
campaign. It records commands, exit codes, output, hashes and the exact Python
runtime. Source and fixture inventories must be unchanged across the campaign.

Individual stages can also be run into new external evidence paths:

```bash
python3 -I -B test_runner.py --output /tmp/fill-gate-tests.json
python3 -I -B runner_probe.py --output /tmp/fill-gate-runner.json
python3 -I -B mutation.py --output /tmp/fill-gate-mutations.json
```

A mutation is counted as killed only when the mutated source compiles, the same
complete test suite runs against it, and at least one assertion fails with **no
import/runtime errors, skips, missing tests or timeouts**. Invalid mutants and
survivors are separate outcomes and prevent campaign acceptance. The source
mutations, individual failure attribution and raw output are retained.

The test runner compiles source explicitly, including tests and local helpers;
it does not add source/test directories to Python's module search path. The
runner probes exercise both directory-based standard-library shadow files and
planted bytecode, plus the expected blocked path when the standard-library
registry is unavailable. The absent-capability check is simulated on the
recorded interpreter; it is not a claim of a separate Python 3.9 run. These
probes are distinct from the production CLI shadow smoke test.

The reported historical `28 tests / 39 mutants` came from a screenshot and is
**NOT YET ACCEPTED**. This implementation's numbers come only from its own
reproducible runtime reports. See `PROVENANCE.json` for the source boundary and
the official Python references used for the parser/numeric behavior. See
[EVIDENCE_GUIDE.md](EVIDENCE_GUIDE.md) for the current release report and the
deliberately retained development failures and accounting controls.

## Trust boundary and outstanding acceptance

The implemented guarantee is an offline check of the supplied records under a
published numeric policy. These capabilities remain **NOT YET ACCEPTED**:

- Compatibility with the unavailable original fill-gate source or its releases.
- Real quote/fill authenticity, source identity, timestamps, liquidity, market
  matching or execution correctness.
- Complete collection of fills, detection of omitted records or shadow
  executors, and live Claude/MCP/broker integration.
- Isolation from a hostile process controlling the same OS account, interpreter,
  source code or report files.
- Parent-directory alias safety, durable input immutability after reading, and
  secure consumption or publication of output by another application.
- Runtimes and platforms not actually exercised in the accompanying evidence.

No orders are placed, external messages sent, accounts accessed or code pushed
by this checker or its smoke runner.
