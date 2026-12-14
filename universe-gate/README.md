# universe-gate v1.0

A zero-dependency Python check to run before a backtest. It catches two data problems that make a backtest look better than it really was:

1. **Survivorship bias.** The universe only holds names that survived, and drops names that were delisted or removed from the index. Given point-in-time membership (`symbol,start,end`), it checks every rebalance date in both directions: names in the universe that were not members on that date (`NOT_A_MEMBER`), and names that were members but are missing from the universe (`MISSING_MEMBER`).
2. **Unadjusted splits.** The price series used for returns still has a split in it, so a 2-for-1 split shows up as a -50% day. A daily close ratio near 1/k or k (k ∈ 1.5, 2, 2.5, 3, 4, 5, 8, 10, 15, 20, 25, 50, tolerance `--tol`, default 2%) is flagged. If `--splits` lists that split, it is reported as `UNADJUSTED_SPLIT`; otherwise as `SPLIT_LIKE_JUMP`.

It also catches the universe holding a name on a date with no price for it (`NO_PRICE`, for example a delisted name it keeps holding).

Exit codes: `0` PASS, `1` FAIL, `2` REJECTED (bad input), `3` UNVERIFIABLE (no problem found, but survivorship could not be checked because no `--membership` was given; this does not count as a pass).

It works alongside a look-ahead check (looking into the future) and [overfit-gate](../overfit-gate/) (a winning strategy that only came from running many trials). This one checks the data universe and the price adjustments themselves.

## Why it's worth doing

A paper measured backtests on India's NIFTY Smallcap 250 using only today's members: annual return 26.17% versus 21.23% for the full historical universe, 4.94 percentage points higher, with the Sharpe ratio going from 1.063 to 1.160 (Ranse, "Survivorship Bias in Emerging Market Small-Cap Indices: Evidence from India's NIFTY Smallcap 250", arXiv:2603.19380). Both problems are easy to miss: neither one throws an error, the backtest just comes out looking better.

## How to run

```
python3 -B make_examples.py                    # writes examples/
python3 -B universe_gate.py --prices examples/prices_adj.csv --universe examples/universe_pit.csv \
  --membership examples/membership.csv --splits examples/splits.csv          # exit 0
python3 -B universe_gate.py --prices examples/prices_adj.csv --universe examples/universe_survivor.csv \
  --membership examples/membership.csv --json                                # exit 1
python3 -B test_universe_gate.py               # tests
python3 -B mutate.py                           # mutation check
```

Input format: all CSV files have a header and dates are YYYY-MM-DD. Membership dates are inclusive on both ends, and an empty end means the name is still a member.

## Verified (cloud sandbox, Linux, Python 3.13.18, 2026-12-13)

- `test_universe_gate.py`: 19 tests, exit 0. The tests only check exit codes and `--json` fields; they never read the printed summary.
- Example data (24 monthly rebalance dates; NEW joins 2025-03-03; DEAD's last day 2025-06-30; SPLT 2-for-1 on 2025-01-15). Expected counts are written into the tests by hand from this design: point-in-time universe + adjusted prices PASS; unadjusted prices give exactly 1 `UNADJUSTED_SPLIT` (SPLT 2025-01-15); survivor-only universe gives 14 `NOT_A_MEMBER` (NEW) + 18 `MISSING_MEMBER` (DEAD); still holding DEAD after delisting gives 6 `NO_PRICE` + 6 `NOT_A_MEMBER`; no `--membership` gives exit 3.
- Reverse split, 3:2, a listed reverse split, the tolerance boundary, and an ordinary -40% crash not flagged are all covered by tests. Row order does not affect the result.
- 20 kinds of bad input (missing columns, bad dates, duplicate rows, close ≤ 0, NaN, ragged or short rows, empty file, overlapping or reversed membership spells, split ratio 1 or negative, duplicate splits, tol out of range) plus a missing file and a missing argument: all exit 2.
- `mutate.py`: 22/22 mutants caught, exit 0 (the first run had 2 survivors: inclusive membership end, and row order; tests were added for both).
- 200 symbols × 2,606 days = 521,200 rows: 2.6 s, PASS, no false split matches on the ±3% random walk.
- 2026-12-13 also run on macOS arm64 (Python 3.13.12): tests 19/19, mutants 22/22, both exit 0.

## Not verified (NOT RUN)

- Real market data and real index membership history (no real data was used).
- Dividend adjustment: it only checks splits, not dividends or spin-offs.
- A genuine -50% day looks exactly like a 2-for-1 split and gets flagged too (this is pinned as a test, `test_known_limit_real_halving_is_flagged`). Any other real move whose ratio happens to fall near a split ratio will also be flagged; that has not been measured on real data.
- Missing trading days, holiday calendars, and exchange differences.
