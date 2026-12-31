#!/usr/bin/env python3
"""pit-gate: check that a backtest used fundamentals as they were known at decision time.

Inputs
  --vintages CSV   symbol,field,period_end,value,published_at   (every published version of each value)
  --uses JSONL     {"id","symbol","field","period_end","decision_ts","value"}   (what the backtest read)

For each use, the "as-of" vintage is the latest vintage of (symbol, field, period_end) with
published_at <= decision_ts. Findings:
  USED_BEFORE_PUBLISH  no vintage of this value was published by decision_ts (but one is later)
  RESTATED_VALUE       value differs from the as-of vintage and equals a vintage published later
                       (a loose --rtol/--atol does not hide this)
  VALUE_MISMATCH       value differs from the as-of vintage and from every later vintage
  NEWER_PERIOD_KNOWN   (--require-latest) a later period_end of the same symbol/field was already published
  UNKNOWN_KEY          no vintage at all for this key -> cannot check (exit 3 if nothing else failed)

Exit: 0 pass, 1 findings, 2 bad input or arguments, 3 nothing failed but some uses unverifiable.
--compare-lag N also reports how often a static rule "known from period_end + N days, 00:00 UTC"
disagrees with the publication times (summary only, never a finding).
Zero dependencies, Python 3.9+.
"""
import argparse, csv, datetime as dt, io, json, math, re, sys
from bisect import bisect_right

VERSION = "1.1"
VCOLS = ["symbol", "field", "period_end", "value", "published_at"]
UFIELDS = {"id", "symbol", "field", "period_end", "decision_ts", "value"}
TS_RE = re.compile(r"\d{4}-\d\d-\d\d[T ]\d\d:\d\d(:\d\d(\.\d+)?)?([Zz]|[+-]\d\d:?\d\d)?", re.ASCII)
DATE_RE = re.compile(r"\d{4}-\d\d-\d\d", re.ASCII)
NUM_RE = re.compile(r"[+-]?(\d+(\.\d*)?|\.\d+)([eE][+-]?\d+)?", re.ASCII)
TIGHT = 1e-9
FAIL_KINDS = ("USED_BEFORE_PUBLISH", "RESTATED_VALUE", "VALUE_MISMATCH", "NEWER_PERIOD_KNOWN")


class BadInput(Exception):
    pass


def parse_ts(s, where):
    """Return (UTC instant, calendar date in the offset the timestamp was written in)."""
    if not isinstance(s, str) or not s:
        raise BadInput(f"{where}: timestamp must be a non-empty string")
    m = TS_RE.fullmatch(s)
    if not m:
        raise BadInput(f"{where}: bad ISO-8601 timestamp {s!r}")
    frac, zone = m.group(2) or "", m.group(3) or ""
    if len(frac) > 7:
        raise BadInput(f"{where}: timestamp {s!r} is finer than a microsecond")
    t = s[:len(s) - len(zone)]
    if frac:
        t = t[:-len(frac)] + frac.ljust(7, "0")
    if zone in ("Z", "z"):
        t += "+00:00"
    elif zone:
        t += zone[:3] + ":" + zone[-2:]
    try:
        v = dt.datetime.fromisoformat(t)
    except ValueError:
        raise BadInput(f"{where}: bad ISO-8601 timestamp {s!r}")
    if v.tzinfo is None or v.utcoffset() is None:
        raise BadInput(f"{where}: timestamp {s!r} has no time zone")
    try:
        return v.astimezone(dt.timezone.utc), v.date()
    except OverflowError:
        raise BadInput(f"{where}: timestamp {s!r} is out of range")


def parse_date(s, where):
    if not isinstance(s, str) or not DATE_RE.fullmatch(s):
        raise BadInput(f"{where}: period_end must be YYYY-MM-DD")
    try:
        return dt.date.fromisoformat(s)
    except ValueError:
        raise BadInput(f"{where}: bad date {s!r}")


def parse_num(x, where):
    if isinstance(x, bool):
        raise BadInput(f"{where}: value must be a number, not a boolean")
    if isinstance(x, str):
        if not NUM_RE.fullmatch(x):
            raise BadInput(f"{where}: value {x!r} is not a plain decimal number")
        x = float(x)
    if not isinstance(x, (int, float)):
        raise BadInput(f"{where}: value must be a number")
    try:
        x = float(x)
    except OverflowError:
        raise BadInput(f"{where}: value too large")
    if not math.isfinite(x):
        raise BadInput(f"{where}: value must be finite")
    return x


def need_str(d, k, where):
    v = d.get(k)
    if not isinstance(v, str) or not v.strip() or v != v.strip():
        raise BadInput(f"{where}: {k} must be a non-empty string without surrounding spaces")
    if any(ch < " " or "\ud800" <= ch <= "\udfff" for ch in v):
        raise BadInput(f"{where}: {k} contains a control character or a lone surrogate")
    return v


def read_text(path, what):
    try:
        with open(path, "rb") as f:
            raw = f.read()
    except OSError as e:
        raise BadInput(f"{what}: cannot read {path}: {e.strerror}")
    try:
        txt = raw.decode("utf-8")
    except UnicodeDecodeError:
        raise BadInput(f"{what}: not UTF-8")
    return txt[1:] if txt.startswith("\ufeff") else txt


def load_vintages(path):
    txt = read_text(path, "vintages")
    try:
        rows = list(csv.reader(io.StringIO(txt, newline=""), strict=True))
    except csv.Error as e:
        raise BadInput(f"vintages: bad CSV: {e}")
    if not rows:
        raise BadInput("vintages: empty file")
    header = rows[0]
    if header != VCOLS:
        raise BadInput(f"vintages: header must be exactly {','.join(VCOLS)}")
    table = {}
    n = 0
    for ln, row in enumerate(rows[1:], start=2):
        where = f"vintages line {ln}"
        if not row:
            raise BadInput(f"{where}: empty line")
        if len(row) != len(VCOLS):
            raise BadInput(f"{where}: expected {len(VCOLS)} columns, got {len(row)}")
        d = dict(zip(VCOLS, row))
        sym = need_str(d, "symbol", where)
        fld = need_str(d, "field", where)
        pe = parse_date(d["period_end"], where)
        val = parse_num(d["value"], where)
        pub, local_day = parse_ts(d["published_at"], where)
        if local_day < pe:
            raise BadInput(f"{where}: published_at is before period_end")
        key = (sym, fld, pe)
        lst = table.setdefault(key, [])
        for p, _ in lst:
            if p == pub:
                raise BadInput(f"{where}: two vintages of {sym}/{fld}/{pe} published at the same instant")
        lst.append((pub, val))
        n += 1
    if n == 0:
        raise BadInput("vintages: no rows")
    for lst in table.values():
        lst.sort()
    return table


def _no_dupes(pairs):
    d = {}
    for k, v in pairs:
        if k in d:
            raise BadInput(f"duplicate key {k!r}")
        d[k] = v
    return d


def _no_const(c):
    raise BadInput(f"non-finite number {c}")


def load_uses(path):
    txt = read_text(path, "uses")
    uses, ids = [], set()
    lines = txt.split("\n")
    if lines[-1] == "":
        lines.pop()
    for ln, line in enumerate(lines, start=1):
        where = f"uses line {ln}"
        if not line.strip():
            raise BadInput(f"{where}: empty line")
        try:
            d = json.loads(line, object_pairs_hook=_no_dupes, parse_constant=_no_const)
        except BadInput as e:
            raise BadInput(f"{where}: {e}")
        except (ValueError, RecursionError):
            raise BadInput(f"{where}: not valid JSON")
        if not isinstance(d, dict):
            raise BadInput(f"{where}: each line must be a JSON object")
        if set(d) != UFIELDS:
            missing, extra = sorted(UFIELDS - set(d)), sorted(set(d) - UFIELDS)
            raise BadInput(f"{where}: fields must be exactly {sorted(UFIELDS)} (missing {missing}, unknown {extra})")
        uid = need_str(d, "id", where)
        if uid in ids:
            raise BadInput(f"{where}: duplicate id {uid!r}")
        ids.add(uid)
        if isinstance(d["value"], str):
            raise BadInput(f"{where}: value must be a JSON number")
        uses.append({
            "id": uid,
            "symbol": need_str(d, "symbol", where),
            "field": need_str(d, "field", where),
            "period_end": parse_date(d["period_end"], where),
            "decision_ts": parse_ts(d["decision_ts"], where)[0],
            "value": parse_num(d["value"], where),
        })
    if not uses:
        raise BadInput("uses: no rows")
    return uses


def close(a, b, rtol, atol):
    return abs(a - b) <= max(atol, rtol * max(abs(a), abs(b)))


def check(table, uses, rtol=1e-9, atol=0.0, require_latest=False, compare_lag=None):
    # latest published period_end per (symbol, field): sorted first-publish times
    first_pub = {}
    for (sym, fld, pe), lst in table.items():
        first_pub.setdefault((sym, fld), []).append((lst[0][0], pe))
    for v in first_pub.values():
        v.sort()
    findings, per_use = [], []
    lag_stats = None
    if compare_lag is not None:
        lag_stats = {"lag_days": compare_lag, "checked": 0, "lag_says_known_but_unpublished": 0,
                     "lag_says_unknown_but_published": 0}
    counts = {k: 0 for k in FAIL_KINDS + ("UNKNOWN_KEY", "OK")}
    for u in uses:
        key = (u["symbol"], u["field"], u["period_end"])
        lst = table.get(key)
        res = []
        if not lst:
            res.append(("UNKNOWN_KEY", "no vintage for this symbol/field/period_end"))
        else:
            times = [p for p, _ in lst]
            i = bisect_right(times, u["decision_ts"])
            if i == 0:
                res.append(("USED_BEFORE_PUBLISH",
                            f"first published {lst[0][0].isoformat()}, decision {u['decision_ts'].isoformat()}"))
            else:
                asof = lst[i - 1][1]
                ok = close(u["value"], asof, rtol, atol)
                if not close(u["value"], asof, TIGHT, 0.0):
                    # inside a loose tolerance, only an (almost) exact later version counts as restated
                    r, t = (TIGHT, 0.0) if ok else (rtol, atol)
                    later = [p for p, v in lst[i:] if close(u["value"], v, r, t)]
                    if later:
                        res.append(("RESTATED_VALUE",
                                    f"used {u['value']!r}, known at decision {asof!r}; matches version published {later[0].isoformat()}"))
                    elif not ok:
                        res.append(("VALUE_MISMATCH", f"used {u['value']!r}, known at decision {asof!r}"))
            if lag_stats is not None:
                lag_stats["checked"] += 1
                start = dt.datetime.combine(u["period_end"], dt.time(0), dt.timezone.utc)
                lag_known = u["decision_ts"] - start >= dt.timedelta(days=compare_lag)
                pit_known = i > 0
                if lag_known and not pit_known:
                    lag_stats["lag_says_known_but_unpublished"] += 1
                if pit_known and not lag_known:
                    lag_stats["lag_says_unknown_but_published"] += 1
        if require_latest:
            newer = [pe for p, pe in first_pub.get((u["symbol"], u["field"]), [])
                     if p <= u["decision_ts"] and pe > u["period_end"]]
            if newer:
                res.append(("NEWER_PERIOD_KNOWN", f"period {max(newer).isoformat()} already published"))
        if not res:
            counts["OK"] += 1
        for kind, why in res:
            counts[kind] += 1
            findings.append({"id": u["id"], "kind": kind, "symbol": u["symbol"], "field": u["field"],
                             "period_end": u["period_end"].isoformat(), "detail": why})
        per_use.append({"id": u["id"], "kinds": [k for k, _ in res] or ["OK"]})
    failed = any(f["kind"] in FAIL_KINDS for f in findings)
    unknown = counts["UNKNOWN_KEY"] > 0
    status = "FAIL" if failed else ("UNVERIFIABLE" if unknown else "PASS")
    return {"version": VERSION, "status": status, "uses": len(uses), "rtol": rtol, "atol": atol, "counts": counts,
            "findings": findings, "per_use": per_use, "lag_compare": lag_stats}


def main(argv=None):
    ap = argparse.ArgumentParser(prog="pit_gate", description=__doc__.split("\n")[0])
    ap.add_argument("--vintages", required=True)
    ap.add_argument("--uses", required=True)
    ap.add_argument("--rtol", type=float, default=1e-9)
    ap.add_argument("--atol", type=float, default=0.0)
    ap.add_argument("--require-latest", action="store_true")
    ap.add_argument("--compare-lag", type=int, default=None, metavar="DAYS")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--max-print", type=int, default=20)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="backslashreplace")
    try:
        a = ap.parse_args(argv)
    except SystemExit as e:
        return 2 if e.code else 0
    try:
        for name in ("rtol", "atol"):
            x = getattr(a, name)
            if not math.isfinite(x) or x < 0:
                raise BadInput(f"--{name} must be finite and >= 0")
        if a.rtol >= 0.5:
            raise BadInput("--rtol must be < 0.5")
        if a.compare_lag is not None and not (0 <= a.compare_lag <= 3660):
            raise BadInput("--compare-lag must be 0..3660")
        if a.max_print < 0:
            raise BadInput("--max-print must be >= 0")
        table = load_vintages(a.vintages)
        uses = load_uses(a.uses)
    except BadInput as e:
        if a.json:
            print(json.dumps({"version": VERSION, "status": "BAD_INPUT", "error": str(e)}))
        else:
            print(f"pit-gate: BAD INPUT: {e}", file=sys.stderr)
        return 2
    r = check(table, uses, a.rtol, a.atol, a.require_latest, a.compare_lag)
    if a.json:
        print(json.dumps(r, sort_keys=True))
    else:
        c = r["counts"]
        print(f"pit-gate {VERSION}: {r['status']}  uses={r['uses']}  " +
              "  ".join(f"{k}={v}" for k, v in c.items() if v))
        for f in r["findings"][:a.max_print]:
            print(f"  {f['kind']:<20} {f['id']}  {f['symbol']}/{f['field']}/{f['period_end']}  {f['detail']}")
        if len(r["findings"]) > a.max_print:
            print(f"  ... {len(r['findings']) - a.max_print} more")
        if r["lag_compare"]:
            L = r["lag_compare"]
            print(f"  static lag {L['lag_days']}d vs publication: says known but unpublished "
                  f"{L['lag_says_known_but_unpublished']}, says unknown but published "
                  f"{L['lag_says_unknown_but_published']} (of {L['checked']})")
    return {"PASS": 0, "FAIL": 1, "UNVERIFIABLE": 3}[r["status"]]


if __name__ == "__main__":
    sys.exit(main())
