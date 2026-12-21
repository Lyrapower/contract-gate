# fill-gate v1.1

A zero-dependency check for backtest fills. It takes the quote tape and the fill log of a backtest and checks every fill against the last quote for that symbol at or before the fill time.

- A buy must pay at least the ask, a sell must get at most the bid (`--fill-model touch`, default). With `--fill-model mid`, fills at mid are allowed but nothing better.
- If all positions are flat at the end, it reprices every fill at the touch (buy at ask, sell at bid, fees at least `--fee-per-unit`) and reports how much of the reported P&L came from the fill assumption. A reported profit that is ≤ 0 at the touch is `EDGE_FROM_FILLS`.

Exit codes: `0` pass, `1` violations, `2` bad input. Python 3 standard library only.

## Why

Backtests often fill at mid or at the bar close. For short-horizon options trading the spread is a large part of the edge. arXiv:2610.05077 (*How Execution Assumptions Change Short-Horizon Sharpe Rankings*) finds that changing only execution assumptions reorders Sharpe rankings (Kendall τb 0.21 between near-ideal and default execution in its high-volatility synthetic regime), and that a post-hoc cost correction from each policy's own fill rate explains less than 2% of the rank shift. Its headline result is on a small synthetic benchmark; on real ETF and bitcoin prices the effect is milder (τb 0.71 to 0.90). This tool does not reproduce that paper. It checks each fill of one backtest against its own quotes.

Same family as lookahead-gate and universe-gate (checks before you trust a backtest).

## Run

```
python3 -B make_examples.py
python3 -B fill_gate.py --quotes examples/quotes.csv --fills examples/fills_mid.jsonl --multiplier 100 --require-flat
python3 -B test_fill_gate.py
python3 -B mutate.py
```

Inputs:

- quotes CSV: `ts,symbol,bid,ask[,bid_size,ask_size]`. `ts` must have a time zone. Two different quotes for one symbol at the same instant are bad input (which one applies is ambiguous).
- fills JSONL: `{"id","ts","symbol","side":"buy"|"sell","qty","price"[,"fee","decision_ts","quote_ts"]}`. Unknown fields, duplicate ids, NaN/Infinity, missing time zones are bad input.

Findings:

| code | meaning |
|---|---|
| BETTER_THAN_TOUCH / BETTER_THAN_MID | buy below ask (mid), or sell above bid (mid), beyond `--tol` (plus 1e-9 for float noise) |
| NO_QUOTE | no quote for the symbol at or before the fill; P&L is then not repriced |
| STALE_QUOTE | last quote older than `--max-quote-age` seconds (default 60) |
| CROSSED_QUOTE | the quote used has bid > ask |
| LOOKAHEAD_QUOTE | the fill's own `quote_ts` is after the fill time |
| FILL_BEFORE_DECISION / TOO_FAST | fill before its `decision_ts`, or sooner than `--min-latency` |
| OVER_DISPLAYED_SIZE | qty above `--max-participation` × ask size (buy) or bid size (sell) |
| FEE_UNDERSTATED | fee below `--fee-per-unit` × qty |
| OPEN_AT_END | with `--require-flat`, positions left open |
| EDGE_FROM_FILLS | reported P&L > 0 but ≤ 0 repriced at the touch |

## Example (hand-checked)

Five option round trips, multiplier 100, fee 0.04 per fill. Same trades, three fill logs:

| log | exit | reported P&L | at touch | findings |
|---|---|---|---|---|
| touch | 0 | −27.40 | −27.40 | none |
| mid | 1 | +43.10 | −27.40 | BETTER_THAN_TOUCH ×10, EDGE_FROM_FILLS |
| peek | 1 | +63.60 | −27.40 | LOOKAHEAD_QUOTE ×5, BETTER_THAN_TOUCH ×5, EDGE_FROM_FILLS |

The −27.40 was worked out by hand: spreads paid 10 + 5 + 5 + 5 + 2 = 27.00, plus 10 × 0.04 fees.

## Changes in v1.1

A review run against v1.0 found three input problems; each now has a test that fails on v1.0:

- A buy at `2.3999999999999995` against an ask of `2.40` (float noise from computing prices in a backtest) was reported as BETTER_THAN_TOUCH at the default `--tol 0`. Every price comparison now allows 1e-9 on top of `--tol`; a real millionth below the ask is still reported.
- A quotes CSV starting with a UTF-8 byte-order mark (common in spreadsheet and vendor exports) exited 2 with "header must include ...". It is now read as UTF-8 with the mark ignored.
- A fill line with the same field twice (`"price": 2.30, "price": 2.40`) was accepted and the last value silently won. It now exits 2.

v1.1: 28 tests, 39/39 mutants (4 added for these changes), on Linux Python 3.13.18 and on macOS arm64 Python 3.13.12 (2026-12-20).

## Verified in v1.0 (cloud Linux, Python 3.13.18)

- `test_fill_gate.py`: 26 tests, exit 0. Expected values are written by hand in the tests, not taken from the tool. Tests read only exit codes and `--json` fields.
- Bad input: 21 bad fill logs, 9 bad quote files, 8 bad arguments and missing files all exit 2.
- `mutate.py`: 35/35 mutants killed, exit 0 (first run 32/35; three survivors led to three new tests: buy side uses ask size, a flat book with an unquoted fill is not repriced, violations are listed in fill-time order).
- 500,000 quote rows and 50,000 fills: 2.5 s.
- Rerun from the unpacked zip: same results.

## NOT RUN

- Real backtest output or real quote data (ThetaData, OPRA, etc.).
- A fill's own `quote_ts` older than `--max-quote-age` is not reported when the tape has a fresher quote at the fill time; only the tape's last quote is checked for age.
- Fills that legitimately trade inside the spread (price improvement, resting limit orders filled by the other side). Use `--fill-model mid` or `--tol`, or treat the finding as a question to answer, not proof of a bug.
- Queue position, partial fills, market impact, latency between the quote and the exchange.
- Positions open at the end are not marked to market; P&L is only repriced when flat.

MIT license.
