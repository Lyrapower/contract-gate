#!/usr/bin/env python3
"""fill-gate v1.1: check backtest fills against the quote tape.

Each fill is compared with the last quote for its symbol at or before the fill time.
A buy must pay at least the ask (or mid, with --fill-model mid); a sell must get at
most the bid (or mid). The gate also checks stale/crossed/future quotes, fills before
their decision, size above displayed size, and understated fees. If every position is
flat at the end it reprices all fills at the touch and reports whether the reported
profit survives.

Exit codes: 0 pass, 1 violations, 2 bad input. Standard library only.
"""
import argparse
import csv
import json
import math
import sys
from bisect import bisect_right
from datetime import datetime

VERSION = "1.1"
EPS = 1e-9  # float noise allowed on every price comparison, on top of --tol


class BadInput(Exception):
    pass


def parse_ts(s, where):
    if not isinstance(s, str) or not s:
        raise BadInput(f"{where}: timestamp must be a non-empty string")
    try:
        t = datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        raise BadInput(f"{where}: bad timestamp {s!r}")
    if t.tzinfo is None or t.utcoffset() is None:
        raise BadInput(f"{where}: timestamp has no time zone: {s!r}")
    return t.timestamp()


def num(v, where, allow_none=False):
    if v is None or v == "":
        if allow_none:
            return None
        raise BadInput(f"{where}: missing number")
    if isinstance(v, bool):
        raise BadInput(f"{where}: not a number")
    try:
        x = float(v)
    except (TypeError, ValueError):
        raise BadInput(f"{where}: not a number: {v!r}")
    if not math.isfinite(x):
        raise BadInput(f"{where}: not finite: {v!r}")
    return x


def load_quotes(path):
    tape = {}
    try:
        f = open(path, newline="", encoding="utf-8-sig")  # tolerate a UTF-8 BOM
    except OSError as e:
        raise BadInput(f"quotes: {e}")
    with f:
        r = csv.DictReader(f)
        need = {"ts", "symbol", "bid", "ask"}
        if r.fieldnames is None or not need.issubset(r.fieldnames):
            raise BadInput(f"quotes: header must include {sorted(need)}")
        for n, row in enumerate(r, start=2):
            w = f"quotes line {n}"
            sym = (row.get("symbol") or "").strip()
            if not sym:
                raise BadInput(f"{w}: empty symbol")
            ts = parse_ts(row["ts"], w)
            bid = num(row["bid"], w + " bid")
            ask = num(row["ask"], w + " ask")
            if bid < 0 or ask <= 0:
                raise BadInput(f"{w}: bid must be >= 0 and ask > 0")
            bs = num(row.get("bid_size"), w + " bid_size", allow_none=True)
            asz = num(row.get("ask_size"), w + " ask_size", allow_none=True)
            for s in (bs, asz):
                if s is not None and s < 0:
                    raise BadInput(f"{w}: negative size")
            tape.setdefault(sym, []).append((ts, bid, ask, bs, asz, n))
    if not tape:
        raise BadInput("quotes: no rows")
    out = {}
    for sym, rows in tape.items():
        rows.sort(key=lambda q: q[0])
        for a, b in zip(rows, rows[1:]):
            if a[0] == b[0] and a[1:5] != b[1:5]:
                raise BadInput(f"quotes: {sym} has two different quotes at the same time (lines {a[5]} and {b[5]})")
        out[sym] = ([q[0] for q in rows], rows)
    return out


def _no_dup(pairs, where):
    d = {}
    for k, v in pairs:
        if k in d:
            raise BadInput(f"{where}: duplicate field {k!r}")
        d[k] = v
    return d


FILL_KEYS = {"id", "ts", "symbol", "side", "qty", "price", "fee", "decision_ts", "quote_ts"}


def load_fills(path):
    fills = []
    seen = set()
    try:
        f = open(path, encoding="utf-8")
    except OSError as e:
        raise BadInput(f"fills: {e}")
    with f:
        for n, line in enumerate(f, start=1):
            if not line.strip():
                continue
            w = f"fills line {n}"
            try:
                d = json.loads(line, parse_constant=lambda c: (_ for _ in ()).throw(BadInput(f"{w}: {c} not allowed")),
                               object_pairs_hook=lambda kv: _no_dup(kv, w))
            except json.JSONDecodeError as e:
                raise BadInput(f"{w}: bad JSON: {e.msg}")
            if not isinstance(d, dict):
                raise BadInput(f"{w}: not an object")
            extra = set(d) - FILL_KEYS
            if extra:
                raise BadInput(f"{w}: unknown fields {sorted(extra)}")
            fid = d.get("id")
            if not isinstance(fid, str) or not fid:
                raise BadInput(f"{w}: id must be a non-empty string")
            if fid in seen:
                raise BadInput(f"{w}: duplicate id {fid!r}")
            seen.add(fid)
            sym = d.get("symbol")
            if not isinstance(sym, str) or not sym:
                raise BadInput(f"{w}: symbol must be a non-empty string")
            side = d.get("side")
            if side not in ("buy", "sell"):
                raise BadInput(f"{w}: side must be 'buy' or 'sell'")
            qty = num(d.get("qty"), w + " qty")
            if qty <= 0:
                raise BadInput(f"{w}: qty must be > 0")
            price = num(d.get("price"), w + " price")
            if price < 0:
                raise BadInput(f"{w}: price must be >= 0")
            fee = num(d.get("fee"), w + " fee", allow_none=True)
            if fee is not None and fee < 0:
                raise BadInput(f"{w}: fee must be >= 0")
            fills.append({
                "id": fid, "line": n, "symbol": sym, "side": side, "qty": qty, "price": price,
                "fee": 0.0 if fee is None else fee, "fee_given": fee is not None,
                "ts": parse_ts(d.get("ts"), w + " ts"),
                "decision_ts": None if d.get("decision_ts") is None else parse_ts(d["decision_ts"], w + " decision_ts"),
                "quote_ts": None if d.get("quote_ts") is None else parse_ts(d["quote_ts"], w + " quote_ts"),
            })
    if not fills:
        raise BadInput("fills: no rows")
    return fills


def check(quotes, fills, fill_model="touch", max_quote_age=60.0, tol=0.0, max_participation=1.0,
          fee_per_unit=None, min_latency=None, multiplier=1.0, require_flat=False):
    violations = []

    def bad(f, code, detail):
        violations.append({"fill": f["id"], "line": f["line"], "code": code, "detail": detail})

    rep_cash = 0.0
    touch_cash = 0.0
    pos = {}
    repriceable = True
    for f in sorted(fills, key=lambda x: (x["ts"], x["line"])):
        sign = 1.0 if f["side"] == "buy" else -1.0
        pos[f["symbol"]] = pos.get(f["symbol"], 0.0) + sign * f["qty"]
        required_fee = 0.0 if fee_per_unit is None else fee_per_unit * f["qty"]
        if fee_per_unit is not None and f["fee"] < required_fee - 1e-9:
            bad(f, "FEE_UNDERSTATED", f"fee {f['fee']} < {required_fee}")
        fee_used = max(f["fee"], required_fee)
        rep_cash += -sign * f["qty"] * f["price"] * multiplier - f["fee"]
        if f["decision_ts"] is not None:
            lag = f["ts"] - f["decision_ts"]
            if lag < 0:
                bad(f, "FILL_BEFORE_DECISION", f"fill {-lag:g} s before decision")
            elif min_latency is not None and lag < min_latency:
                bad(f, "TOO_FAST", f"fill {lag:g} s after decision < {min_latency:g}")
        if f["quote_ts"] is not None and f["quote_ts"] > f["ts"]:
            bad(f, "LOOKAHEAD_QUOTE", f"quote_ts {f['quote_ts'] - f['ts']:g} s after fill")
        tape = quotes.get(f["symbol"])
        i = -1 if tape is None else bisect_right(tape[0], f["ts"]) - 1
        if i < 0:
            bad(f, "NO_QUOTE", "no quote for this symbol at or before the fill")
            repriceable = False
            continue
        qts, bid, ask, bsz, asz, qline = tape[1][i]
        age = f["ts"] - qts
        if age > max_quote_age:
            bad(f, "STALE_QUOTE", f"last quote {age:g} s old > {max_quote_age:g}")
        if bid > ask:
            bad(f, "CROSSED_QUOTE", f"bid {bid} > ask {ask} (quotes line {qline})")
        mid = (bid + ask) / 2.0
        if f["side"] == "buy":
            ref = ask if fill_model == "touch" else mid
            if f["price"] < ref - tol - EPS:
                bad(f, "BETTER_THAN_TOUCH" if fill_model == "touch" else "BETTER_THAN_MID",
                    f"buy at {f['price']} < {'ask' if fill_model == 'touch' else 'mid'} {ref}")
            size = asz
            touch_px = ask
        else:
            ref = bid if fill_model == "touch" else mid
            if f["price"] > ref + tol + EPS:
                bad(f, "BETTER_THAN_TOUCH" if fill_model == "touch" else "BETTER_THAN_MID",
                    f"sell at {f['price']} > {'bid' if fill_model == 'touch' else 'mid'} {ref}")
            size = bsz
            touch_px = bid
        if size is not None and f["qty"] > size * max_participation + 1e-9:
            bad(f, "OVER_DISPLAYED_SIZE", f"qty {f['qty']:g} > {max_participation:g} x displayed {size:g}")
        touch_cash += -sign * f["qty"] * touch_px * multiplier - fee_used
    open_pos = {s: q for s, q in pos.items() if abs(q) > 1e-9}
    flat = not open_pos
    if require_flat and not flat:
        violations.append({"fill": None, "line": None, "code": "OPEN_AT_END",
                           "detail": "open positions: " + ", ".join(f"{s} {q:g}" for s, q in sorted(open_pos.items()))})
    pnl = {"flat": flat, "open": {s: q for s, q in sorted(open_pos.items())},
           "reported": None, "at_touch": None, "execution_share": None}
    if flat and repriceable:
        pnl["reported"] = round(rep_cash, 10)
        pnl["at_touch"] = round(touch_cash, 10)
        pnl["execution_share"] = round(rep_cash - touch_cash, 10)
        if rep_cash > 0 and touch_cash <= 0:
            violations.append({"fill": None, "line": None, "code": "EDGE_FROM_FILLS",
                               "detail": f"reported {rep_cash:.2f} > 0 but {touch_cash:.2f} at the touch"})
    counts = {}
    for v in violations:
        counts[v["code"]] = counts.get(v["code"], 0) + 1
    return {"version": VERSION, "fills": len(fills), "fill_model": fill_model,
            "ok": not violations, "counts": dict(sorted(counts.items())),
            "violations": violations, "pnl": pnl}


def main(argv=None):
    ap = argparse.ArgumentParser(prog="fill_gate.py", description=__doc__.splitlines()[0])
    ap.add_argument("--quotes", required=True, help="CSV: ts,symbol,bid,ask[,bid_size,ask_size]")
    ap.add_argument("--fills", required=True, help="JSONL: {id,ts,symbol,side,qty,price[,fee,decision_ts,quote_ts]}")
    ap.add_argument("--fill-model", choices=("touch", "mid"), default="touch")
    ap.add_argument("--max-quote-age", type=float, default=60.0, help="seconds (default 60)")
    ap.add_argument("--tol", type=float, default=0.0, help="absolute price tolerance (default 0)")
    ap.add_argument("--max-participation", type=float, default=1.0, help="share of displayed size (default 1)")
    ap.add_argument("--fee-per-unit", type=float, default=None)
    ap.add_argument("--min-latency", type=float, default=None, help="seconds from decision to fill")
    ap.add_argument("--multiplier", type=float, default=1.0, help="e.g. 100 for US equity options")
    ap.add_argument("--require-flat", action="store_true")
    ap.add_argument("--json", action="store_true")
    try:
        a = ap.parse_args(argv)
    except SystemExit as e:
        return 2 if e.code else 0
    try:
        for name in ("max_quote_age", "tol", "max_participation", "multiplier"):
            v = getattr(a, name)
            if not math.isfinite(v) or v < 0 or (name in ("max_participation", "multiplier") and v == 0):
                raise BadInput(f"--{name.replace('_', '-')} must be finite and {'> 0' if name in ('max_participation', 'multiplier') else '>= 0'}")
        for name in ("fee_per_unit", "min_latency"):
            v = getattr(a, name)
            if v is not None and (not math.isfinite(v) or v < 0):
                raise BadInput(f"--{name.replace('_', '-')} must be finite and >= 0")
        quotes = load_quotes(a.quotes)
        fills = load_fills(a.fills)
    except BadInput as e:
        if a.json:
            print(json.dumps({"version": VERSION, "error": str(e)}))
        else:
            print(f"fill-gate: bad input: {e}", file=sys.stderr)
        return 2
    res = check(quotes, fills, a.fill_model, a.max_quote_age, a.tol, a.max_participation,
                a.fee_per_unit, a.min_latency, a.multiplier, a.require_flat)
    if a.json:
        print(json.dumps(res, indent=1))
    else:
        print(f"fill-gate {VERSION}: {res['fills']} fills, model {res['fill_model']}: {'PASS' if res['ok'] else 'FAIL'}")
        for v in res["violations"]:
            print(f"  {v['code']:<20} {v['fill'] or '-':<8} {v['detail']}")
        p = res["pnl"]
        if p["reported"] is None:
            print("  pnl: not repriced (" + ("open positions" if not p["flat"] else "fill without quote") + ")")
        else:
            print(f"  pnl reported {p['reported']:.2f}, at touch {p['at_touch']:.2f}, from fills {p['execution_share']:.2f}")
    return 0 if res["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
