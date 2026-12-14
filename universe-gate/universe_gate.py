#!/usr/bin/env python3
"""universe-gate v1.0 - zero-dependency pre-backtest gate for survivorship bias
and unadjusted splits.

Inputs (CSV, header required):
  --prices      date,symbol,close            (the series the backtest uses for returns;
                                              should be split-adjusted)
  --universe    date,symbol                  (names the backtest treats as tradable on date)
  --membership  symbol,start,end             (optional, point-in-time index membership;
                                              end empty = still a member; inclusive dates)
  --splits      date,symbol,ratio            (optional, known splits; ratio 2 = 2-for-1,
                                              0.1 = 1-for-10 reverse)

Exit: 0 PASS, 1 FAIL, 2 REJECTED (bad input), 3 UNVERIFIABLE (no failure found but
survivorship could not be checked because --membership was not given).
"""
import argparse, csv, datetime as dt, json, math, sys

VERSION = "1.0"
SPLIT_RATIOS = [1.5, 2.0, 2.5, 3.0, 4.0, 5.0, 8.0, 10.0, 15.0, 20.0, 25.0, 50.0]


class Reject(Exception):
    pass


def _date(s, where):
    try:
        return dt.date.fromisoformat(s.strip())
    except Exception:
        raise Reject(f"{where}: bad date {s!r} (want YYYY-MM-DD)")


def _sym(s, where):
    s = (s or "").strip()
    if not s:
        raise Reject(f"{where}: empty symbol")
    return s


def _float(s, where):
    try:
        v = float(s)
    except Exception:
        raise Reject(f"{where}: not a number {s!r}")
    if not math.isfinite(v):
        raise Reject(f"{where}: non-finite number {s!r}")
    return v


def _rows(path, need):
    try:
        f = open(path, newline="", encoding="utf-8")
    except OSError as e:
        raise Reject(f"{path}: cannot open ({e.strerror})")
    with f:
        r = csv.DictReader(f)
        if r.fieldnames is None:
            raise Reject(f"{path}: empty file")
        miss = [c for c in need if c not in r.fieldnames]
        if miss:
            raise Reject(f"{path}: missing columns {miss}")
        out = []
        for i, row in enumerate(r, start=2):
            if None in row or any(row.get(c) is None for c in need):
                raise Reject(f"{path}:{i}: wrong number of fields")
            out.append((i, row))
        return out


def load_prices(path):
    px = {}
    for i, row in _rows(path, ["date", "symbol", "close"]):
        w = f"{path}:{i}"
        d, s, c = _date(row["date"], w), _sym(row["symbol"], w), _float(row["close"], w)
        if c <= 0:
            raise Reject(f"{w}: close must be > 0")
        if (s, d) in px:
            raise Reject(f"{w}: duplicate (symbol, date) {s} {d}")
        px[(s, d)] = c
    if not px:
        raise Reject(f"{path}: no rows")
    series = {}
    for (s, d), c in px.items():
        series.setdefault(s, []).append((d, c))
    for s in series:
        series[s].sort()
    return series


def load_universe(path):
    uni = {}
    seen = set()
    for i, row in _rows(path, ["date", "symbol"]):
        w = f"{path}:{i}"
        d, s = _date(row["date"], w), _sym(row["symbol"], w)
        if (d, s) in seen:
            raise Reject(f"{w}: duplicate (date, symbol) {d} {s}")
        seen.add((d, s))
        uni.setdefault(d, set()).add(s)
    if not uni:
        raise Reject(f"{path}: no rows")
    return uni


def load_membership(path):
    mem = {}
    for i, row in _rows(path, ["symbol", "start", "end"]):
        w = f"{path}:{i}"
        s = _sym(row["symbol"], w)
        a = _date(row["start"], w)
        e = row["end"].strip()
        b = _date(e, w) if e else None
        if b is not None and b < a:
            raise Reject(f"{w}: end before start")
        for (a2, b2) in mem.get(s, []):
            if not ((b is not None and b < a2) or (b2 is not None and b2 < a)):
                raise Reject(f"{w}: overlapping membership spells for {s}")
        mem.setdefault(s, []).append((a, b))
    return mem


def load_splits(path):
    sp = {}
    for i, row in _rows(path, ["date", "symbol", "ratio"]):
        w = f"{path}:{i}"
        d, s, r = _date(row["date"], w), _sym(row["symbol"], w), _float(row["ratio"], w)
        if r <= 0 or r == 1:
            raise Reject(f"{w}: ratio must be > 0 and != 1")
        if (s, d) in sp:
            raise Reject(f"{w}: duplicate split {s} {d}")
        sp[(s, d)] = r
    return sp


def is_member(spells, d):
    return any(a <= d and (b is None or d <= b) for a, b in spells)


def split_match(ratio, tol):
    """ratio = close_t / close_{t-1}. Return k (split factor) if the move looks like a
    k-for-1 split (ratio ~ 1/k) or 1-for-k reverse split (ratio ~ k), else None."""
    for k in SPLIT_RATIOS:
        if abs(ratio * k - 1.0) <= tol:
            return k
        if abs(ratio / k - 1.0) <= tol:
            return 1.0 / k
    return None


def run(args):
    series = load_prices(args.prices)
    uni = load_universe(args.universe)
    mem = load_membership(args.membership) if args.membership else None
    splits = load_splits(args.splits) if args.splits else {}
    if args.tol <= 0 or args.tol >= 0.2:
        raise Reject("--tol must be in (0, 0.2)")

    findings = []
    last_px = {s: ser[-1][0] for s, ser in series.items()}
    first_px = {s: ser[0][0] for s, ser in series.items()}
    have = {(s, d) for s, ser in series.items() for d, _ in ser}

    # 1. universe names with no price on that date (dead or not yet listed)
    for d in sorted(uni):
        for s in sorted(uni[d]):
            if (s, d) not in have:
                if s in last_px and d > last_px[s]:
                    why = f"universe holds {s} after its last price {last_px[s]}"
                elif s in first_px and d < first_px[s]:
                    why = f"universe holds {s} before its first price {first_px[s]}"
                else:
                    why = f"no price for {s} on {d}"
                findings.append({"code": "NO_PRICE", "symbol": s, "date": str(d), "detail": why})

    # 2. survivorship against point-in-time membership
    if mem is not None:
        for d in sorted(uni):
            for s in sorted(uni[d]):
                if not is_member(mem.get(s, []), d):
                    findings.append({"code": "NOT_A_MEMBER", "symbol": s, "date": str(d),
                                     "detail": f"{s} in universe on {d} but not a member then"})
            for s in sorted(mem):
                if is_member(mem[s], d) and s not in uni[d]:
                    findings.append({"code": "MISSING_MEMBER", "symbol": s, "date": str(d),
                                     "detail": f"{s} was a member on {d} but universe drops it"})

    # 3. split-like jumps in the return series
    for s in sorted(series):
        ser = series[s]
        for (d0, c0), (d1, c1) in zip(ser, ser[1:]):
            r = c1 / c0
            k = split_match(r, args.tol)
            known = splits.get((s, d1))
            if known is not None and abs(r * known - 1.0) <= args.tol:
                findings.append({"code": "UNADJUSTED_SPLIT", "symbol": s, "date": str(d1),
                                 "detail": f"close {c0:g} -> {c1:g} matches listed split {known:g}; series not adjusted"})
            elif k is not None:
                findings.append({"code": "SPLIT_LIKE_JUMP", "symbol": s, "date": str(d1),
                                 "detail": f"close {c0:g} -> {c1:g} (x{r:.4f}) looks like a {k:g} split; not in --splits"})

    # 4. listed splits whose date has no price row (cannot be checked) -> note only
    unchecked = sorted(f"{s} {d}" for (s, d) in splits if (s, d) not in have)

    codes = sorted({f["code"] for f in findings})
    if findings:
        verdict, code = "FAIL", 1
    elif mem is None:
        verdict, code = "UNVERIFIABLE", 3
    else:
        verdict, code = "PASS", 0
    out = {
        "tool": "universe-gate", "version": VERSION, "verdict": verdict,
        "codes": codes, "findings": findings,
        "checked": {"symbols": len(series), "universe_dates": len(uni),
                    "membership": mem is not None, "listed_splits": len(splits),
                    "listed_splits_without_price_row": unchecked},
    }
    return code, out


def main(argv=None):
    p = argparse.ArgumentParser(prog="universe_gate.py", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--prices", required=True)
    p.add_argument("--universe", required=True)
    p.add_argument("--membership")
    p.add_argument("--splits")
    p.add_argument("--tol", type=float, default=0.02,
                   help="relative tolerance for matching a split ratio (default 0.02)")
    p.add_argument("--json", action="store_true", help="print JSON only")
    try:
        a = p.parse_args(argv)
    except SystemExit as e:
        return 2 if e.code else 0
    try:
        code, out = run(a)
    except Reject as e:
        out = {"tool": "universe-gate", "version": VERSION, "verdict": "REJECTED", "error": str(e)}
        code = 2
    if a.json:
        print(json.dumps(out, ensure_ascii=False, indent=1))
    else:
        print(f"universe-gate {VERSION}: {out['verdict']}")
        if "error" in out:
            print("  " + out["error"])
        for f in out.get("findings", [])[:50]:
            print(f"  {f['code']:17s} {f['symbol']:8s} {f['date']}  {f['detail']}")
        if code == 3:
            print("  survivorship not checked: pass --membership (point-in-time members)")
    return code


if __name__ == "__main__":
    sys.exit(main())
