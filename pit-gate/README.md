# pit-gate 1.1

A zero-dependency check that a backtest used company fundamentals **as they were known at the decision time**,
not as they look in today's database.

Two things go wrong when a backtest reads fundamentals:

1. **Used before publication.** "Available from period end + N days" is a guess. A late filer publishes after
   your lag, so the backtest trades on a number nobody had yet.
2. **Restated values.** Databases usually keep the latest version. A Q1 revenue figure that was later restated
   is shown with its restated value, so the backtest trades on a correction that came months later.
   S&P's 2015 study found 78% of companies restated audited annual total revenues at least once within the
   following 400 days (Breitschwerdt, *Point-In-Time vs. Lagged Fundamentals*, S&P Capital IQ Quantamental
   Research, August 2015).

pit-gate takes every published version ("vintage") of each value and a log of what the backtest read, and checks
each read against the version that existed at that instant. It pairs with a look-ahead check on features:
that one catches features that peek at future bars; this one catches inputs that were not public yet.

## Run

```
python3 -B make_examples.py
python3 -B pit_gate.py --vintages examples/vintages.csv --uses examples/naive.jsonl --compare-lag 30
python3 -B pit_gate.py --vintages examples/vintages.csv --uses examples/pit.jsonl
```

Inputs:

- `--vintages` CSV with exactly `symbol,field,period_end,value,published_at`. One row per published version.
  `published_at` must carry a time zone. Two versions of the same key at the same instant are rejected.
- `--uses` JSONL, one object per read with exactly `id, symbol, field, period_end, decision_ts, value`.

For each read, the as-of version is the latest version with `published_at <= decision_ts`
(published at the same second counts as known).

| finding | meaning |
|---|---|
| `USED_BEFORE_PUBLISH` | no version had been published by `decision_ts` |
| `RESTATED_VALUE` | value differs from the as-of version and equals a version published later |
| `VALUE_MISMATCH` | value differs from the as-of version and from every later one |
| `NEWER_PERIOD_KNOWN` | with `--require-latest`: a later period of the same symbol/field was already published |
| `UNKNOWN_KEY` | no version at all for this key, so it cannot be checked |

Exit codes: `0` pass, `1` findings, `2` bad input or arguments, `3` nothing failed but some reads could not be
checked (not a pass). Values compare with `--rtol` (default 1e-9, relative) and `--atol` (default 0).
A read that equals a later version exactly is reported even when the tolerance would let it through.

`--compare-lag N` adds a summary (never a finding): how many reads a static rule "known from period end + N days,
00:00 UTC" would get wrong in each direction.

`--json` prints a machine-readable result: `status`, `counts`, `findings`, `per_use`, `lag_compare`.

## The example

Six versions for three companies. AAA's Q1 revenue was first published as 100.0 on 2026-05-05 and restated to
98.0 on 2026-08-04; CCC filed Q1 late, on 2026-06-12. `naive.jsonl` reads today's values with a 30-day lag.
Hand-counted result, asserted in the tests:

- 4 `USED_BEFORE_PUBLISH` (AAA Q1 in April, CCC Q1 in April and May, AAA Q2 in July)
- 3 `RESTATED_VALUE` (AAA Q1 read as 98.0 in May, June, July)
- 1 `VALUE_MISMATCH`, 1 `UNKNOWN_KEY`, 3 OK; exit 1
- the 30-day lag says "known" for 4 reads that were not yet published

`pit.jsonl` (the same reads done correctly) passes with exit 0.

## Changed in 1.1

Each of these was reproduced against 1.0 first, then fixed and given a test.

- A loose `--rtol`/`--atol` hid restatements: with `--rtol 0.05`, reading 98.0 when 100.0 was the known version
  passed. An exact match to a later version is now reported whatever the tolerance.
- Out-of-range times, CSV fields over 128 KB and unprintable ids crashed with exit 1, the code for "findings".
  They now exit 2.
- `1_0`, full-width digits and padded numbers were accepted as values. Only plain decimals are now.
- Times finer than a microsecond were cut off, so a version published just after the decision could count as known.
  They are now refused.
- A company reporting on the morning of its period end in Tokyo was refused, because the day was taken in UTC.
  The day is now read in the offset the timestamp was written in.
- `--json` now includes the tolerances used.

## Verified

Linux, Python 3.13.18:

- `python3 -B test_pit_gate.py`: 37 tests, exit 0. They assert exit codes and `--json` fields, plus one check that
  printing to an ASCII terminal does not crash.
- Expected values are hand-written, plus 150 random datasets checked against an independent linear-scan
  reference written in the test file.
- `python3 -B mutate.py`: 60 deliberate bugs, 60 caught. It first checks that the unmodified gate passes.

macOS arm64, Python 3.13, 2026-12-31: 37 tests, exit 0; 60/60 deliberate breaks caught.

NOT RUN: real vendor data (Compustat point-in-time, SEC EDGAR filings), intraday announcement times
versus filing times, values that change units or sign conventions between versions, currency conversion.
It checks what the log says was read; it cannot tell whether the log is complete.

MIT License.
