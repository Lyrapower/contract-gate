#!/usr/bin/env python3
"""cost-gate: does a reported LLM bill follow from the logged usage?

Prices every logged model call from the provider's own usage block and compares
the sum with the amounts someone reports (a dashboard, a paper table, a provider
ledger). What cannot be priced is never filled in with a default: it widens the
answer to a range, and the result is not a pass. Standard library only.

Exit codes: 0 every call priced, every reported amount agrees
            1 a reported amount cannot be right, or a usage block contradicts itself
            2 bad input
            3 nothing contradicts, but something could not be priced (not a pass)
"""
import argparse
import json
import re
import sys
from decimal import Decimal
from fractions import Fraction

VERSION = "1.0"
MAX_TOKENS = 10 ** 15
KINDS = ("input", "output", "cache_read", "cache_write", "cache_write_long")
MONEY = re.compile(r"(0|[1-9][0-9]{0,11})(\.[0-9]{1,12})?")


class BadInput(Exception):
    pass


class Broken(Exception):
    """A usage block that contradicts itself."""


# ---------- reading ----------

def _pairs(pairs):
    d = {}
    for k, v in pairs:
        if k in d:
            raise BadInput(f"duplicate JSON key {ascii(k)}")
        d[k] = v
    return d


def _nan(name):
    raise BadInput(f"{name} is not a number")


def parse(text, where):
    try:
        return json.loads(text, object_pairs_hook=_pairs, parse_constant=_nan)
    except BadInput as e:
        raise BadInput(f"{where}: {e}")
    except (ValueError, ArithmeticError, RecursionError) as e:
        raise BadInput(f"{where}: not valid JSON ({type(e).__name__})")


def read(path):
    try:
        with open(path, "rb") as fh:
            return fh.read().decode("utf-8-sig")
    except OSError as e:
        raise BadInput(f"cannot read {path}: {e.strerror}")
    except UnicodeDecodeError:
        raise BadInput(f"{path}: not UTF-8")


def fields(o, need, may, where):
    if not isinstance(o, dict):
        raise BadInput(f"{where} must be an object")
    if need - set(o) or set(o) - need - may:
        raise BadInput(f"{where}: missing {sorted(need - set(o))}, unknown {ascii(sorted(set(o) - need - may))}")


def name(v, where):
    if not isinstance(v, str) or not v.strip():
        raise BadInput(f"{where} must be a non-empty string")
    return v


def money(v, where):
    """Amounts are strings, so that 12.30 keeps its last digit. Returns (value, half of the last digit)."""
    if not isinstance(v, str) or not MONEY.fullmatch(v):
        raise BadInput(f'{where} must be a plain decimal in quotes, such as "0.15"')
    return Fraction(v), Fraction(1, 2 * 10 ** len(v.partition(".")[2]))


def load_prices(path):
    o = parse(read(path), path)
    fields(o, {"per_tokens", "models"}, {"note"}, path)
    per = o["per_tokens"]
    if type(per) is not int or per not in (1, 1000, 10 ** 6):
        raise BadInput(f"{path}: per_tokens must be 1, 1000 or 1000000")
    if not isinstance(o["models"], dict) or not o["models"]:
        raise BadInput(f"{path}: models must be a non-empty object")
    out = {}
    for m, p in o["models"].items():
        where = f"{path}: {ascii(m)}"
        fields(p, {"input", "output"}, {"cache_read", "cache_write", "cache_write_long", "no_cache"}, where)
        if "no_cache" in p and p["no_cache"] is not True:
            raise BadInput(f"{where}: no_cache can only be true")
        if "no_cache" in p and len(p) != 3:
            raise BadInput(f"{where}: no_cache excludes cache prices")
        out[m] = {k: money(p[k], f"{where}.{k}")[0] / per for k in KINDS if k in p}
        out[m]["no_cache"] = "no_cache" in p
    return out


def load_calls(path):
    calls = []
    for n, line in enumerate(read(path).split("\n"), 1):
        if not line.strip():
            continue
        where = f"line {n}"
        o = parse(line, where)
        fields(o, {"id", "run", "api", "model", "usage"}, set(), where)
        for k in ("id", "run", "model"):
            name(o[k], f"{where}: {k}")
        if not isinstance(o["api"], str) or o["api"] not in APIS:
            raise BadInput(f"{where}: api must be one of {sorted(APIS)}")
        if o["usage"] is not None and not isinstance(o["usage"], dict):
            raise BadInput(f"{where}: usage must be an object or null")
        o["line"] = n
        calls.append(o)
    return calls


def load_claims(path, runs):
    o = parse(read(path), path)
    if not isinstance(o, list) or not o:
        raise BadInput(f"{path} must be a non-empty list")
    out, seen = [], set()
    for i, c in enumerate(o):
        where = f"{path}[{i}]"
        fields(c, {"name", "usd"}, {"runs", "calls"}, where)
        if name(c["name"], f"{where}.name") in seen:
            raise BadInput(f"{where}: name used twice")
        seen.add(c["name"])
        scope = c.get("runs")
        if "runs" in c:
            if not isinstance(scope, list) or not scope or len({name(r, f"{where}.runs") for r in scope}) != len(scope):
                raise BadInput(f"{where}: runs must be a non-empty list without repeats")
            if set(scope) - runs:
                raise BadInput(f"{where}: runs not in the log: {ascii(sorted(set(scope) - runs))}")
        if "calls" in c and (type(c["calls"]) is not int or c["calls"] < 0):
            raise BadInput(f"{where}: calls must be a whole number")
        usd, half = money(c["usd"], f"{where}.usd")
        out.append({"name": c["name"], "text": c["usd"], "usd": usd, "half": half,
                    "runs": scope, "calls": c.get("calls")})
    return out


# ---------- usage blocks ----------

class Block:
    """Reads a usage block and remembers which fields it understood."""

    def __init__(self, usage):
        self.usage, self.seen = usage, set()

    def count(self, *path):
        """A token count, or None when the provider did not say."""
        self.seen.add(path)
        v = self.usage
        for i, k in enumerate(path):
            if v is None:
                return None
            if not isinstance(v, dict):
                raise Broken(f"{'.'.join(path[:i])} is not an object")
            v = v.get(k)
        if v is not None and (type(v) is not int or not 0 <= v <= MAX_TOKENS):
            raise Broken(f"{'.'.join(path)} is not a token count")
        return v

    def must(self, *path):
        v = self.count(*path)
        if v is None:
            raise Broken(f"{'.'.join(path)} is missing")
        return v

    def leftovers(self):
        """Non-empty fields nobody read: possibly billed, so not ignored."""
        out, todo = [], [((), self.usage)]
        while todo:
            path, v = todo.pop()
            if path in self.seen or not v or (path == ("service_tier",) and v == "standard"):
                continue
            if isinstance(v, dict):
                todo += [(path + (k,), x) for k, x in v.items()]
            else:
                out.append(".".join(path))
        return sorted(out)


def same(what, a, b):
    if a != b:
        raise Broken(f"{what}: {a} is not {b}")


def writes(b, total, short, long):
    """(short-lived, long-lived, not said) cache writes. `total` may be None."""
    s, l = b.count(*short), b.count(*long)
    if s is None and l is None:
        return (0, 0, total or 0)
    if total is not None:
        same("cache writes by lifetime", (s or 0) + (l or 0), total)
    return (s or 0, l or 0, 0)


def anthropic(b):
    """input_tokens leaves out cached tokens; reads and writes are counted beside it."""
    read = b.count("cache_read_input_tokens")
    total = b.count("cache_creation_input_tokens")
    w = writes(b, total, ("cache_creation", "ephemeral_5m_input_tokens"), ("cache_creation", "ephemeral_1h_input_tokens"))
    said = read is not None and (total is not None or any(w))
    return {"fresh": b.must("input_tokens"), "read": read or 0, "write": w, "out": b.must("output_tokens"),
            "gap": None if said else "beside", "reason": 0}


def inclusive(b, prompt, output, details, out_details):
    """The prompt count includes cached and written tokens; the output count includes reasoning."""
    total, out = b.must(prompt), b.must(output)
    read, wrote = b.count(details, "cached_tokens"), b.count(details, "cache_write_tokens")
    w = writes(b, wrote, (details, "cache_write_tokens_details", "ttl_30m_tokens"),
               (details, "cache_write_tokens_details", "ttl_12h_tokens"))
    reason = b.count(out_details, "reasoning_tokens") or 0
    for k in ("accepted_prediction_tokens", "rejected_prediction_tokens"):
        b.count(out_details, k)
    if (read or 0) + sum(w) > total:
        raise Broken(f"more cached tokens than {prompt}")
    if reason > out:
        raise Broken(f"more reasoning_tokens than {output}")
    whole = b.count("total_tokens")
    if whole is not None:
        same("total_tokens", whole, total + out)
    return {"fresh": total - (read or 0) - sum(w), "read": read or 0, "write": w, "out": out, "reason": reason,
            "gap": "inside" if read is None else "writes" if wrote is None and not any(w) else None}


def openai_responses(b):
    return inclusive(b, "input_tokens", "output_tokens", "input_tokens_details", "output_tokens_details")


def openai_chat(b):
    return inclusive(b, "prompt_tokens", "completion_tokens", "prompt_tokens_details", "completion_tokens_details")


def deepseek(b):
    """prompt_tokens = hit + miss. Writing to the cache has no price of its own."""
    hit, miss = b.count("prompt_cache_hit_tokens"), b.count("prompt_cache_miss_tokens")
    twin = b.count("prompt_tokens_details", "cached_tokens")
    t = inclusive(b, "prompt_tokens", "completion_tokens", "prompt_tokens_details", "completion_tokens_details")
    if any(t["write"]):
        raise Broken("cache writes in an api that does not charge for them")
    prompt = b.must("prompt_tokens")
    if hit is None and miss is not None:
        hit = prompt - miss
    if hit is None:
        hit = twin
    if hit is None:
        return dict(t, gap="inside")
    if hit > prompt or hit < 0:
        raise Broken("more cached tokens than prompt_tokens")
    if miss is not None:
        same("hit + miss", hit + miss, prompt)
    if twin is not None:
        same("cached_tokens", twin, hit)
    return dict(t, fresh=prompt - hit, read=hit, write=(0, 0, 0), gap=None)


APIS = {"anthropic": anthropic, "openai-responses": openai_responses, "openai-chat": openai_chat, "deepseek": deepseek}


# ---------- pricing ----------

def price(t, p):
    """(low, high, gaps). high is None when nothing limits it."""
    gaps = []
    if t["gap"] == "writes" and "cache_write" not in p and "cache_write_long" not in p:
        t = dict(t, gap=None)                               # a model that charges nothing extra for writes
    if t["gap"] and p["no_cache"]:
        t = dict(t, gap=None)
    short, long, unsaid = t["write"]
    low = high = Fraction(0)
    for kind, n in (("input", t["fresh"]), ("output", t["out"]), ("cache_read", t["read"]),
                    ("cache_write", short), ("cache_write_long", long)):
        if n and kind not in p:
            gaps.append(("NO_PRICE", kind))
            high = None
        elif n:
            low += n * p[kind]
            high = high if high is None else high + n * p[kind]
    if unsaid:
        known = [p[k] for k in ("cache_write", "cache_write_long") if k in p]
        if not known:
            gaps.append(("NO_PRICE", "cache_write"))
            high = None
        else:
            low += unsaid * min(known)
            high = high if high is None else high + unsaid * max(known)
            if min(known) != max(known):
                gaps.append(("NO_WRITE_LIFETIME", unsaid))
    if t["gap"]:
        n = t["fresh"]
        gaps.append(("NO_CACHE_SPLIT", n))
        if t["gap"] == "beside":                            # tokens may be missing from the block altogether
            high = None
        elif t["gap"] == "inside" and "cache_read" not in p:
            low, high = low - n * p["input"], None
        else:
            rates = [p[k] for k in KINDS if k in p and k != "output" and (t["gap"], k) != ("writes", "cache_read")]
            low += n * (min(rates) - p["input"])
            high = high if high is None else high + n * (max(rates) - p["input"])
    return low, high, gaps


def cold(t, p):
    return (t["fresh"] + t["read"] + sum(t["write"])) * p["input"] + t["out"] * p["output"]


def mistakes(t, p, api):
    """What well-known accounting errors would charge for a call that could be priced exactly."""
    get = lambda k: p.get(k, Fraction(0))
    short, long, unsaid = t["write"]
    w, i, o = short + long + unsaid, p["input"], t["out"] * p["output"]
    right = price(t, p)[0]
    paid = short * get("cache_write") + long * get("cache_write_long")
    if unsaid:
        paid += unsaid * min(p[k] for k in KINDS[3:] if k in p)
    out = {
        "cached tokens charged at the full input price": right + t["read"] * (i - get("cache_read")),
        "cached tokens not charged": right - t["read"] * get("cache_read"),
        "cache writes charged at the plain input price": right + w * i - paid,
        "long-lived cache writes charged at the short-lived price": right - long * (get("cache_write_long") - get("cache_write")),
        "all input charged at the full price": cold(t, p),
        "reasoning tokens added to output that already has them": right + t["reason"] * p["output"],
        "output not charged": right - o,
    }
    if api == "anthropic":
        out["only input_tokens and output_tokens charged"] = t["fresh"] * i + o
        out["cached tokens subtracted from input that never had them"] = right - (t["read"] + w) * i
    else:
        out["cached tokens charged twice (full price and cached price)"] = right + (t["read"] + w) * i
    return out


def alike(model):
    return re.sub(r"[^a-z0-9]+", "-", model.lower().rpartition("/")[2])


def show_usd(x):
    if x is None:
        return None
    n = 0
    while (x * 10 ** n).denominator != 1:
        n += 1
    return f"{Decimal(int(x * 10 ** n)).scaleb(-n):f}"


def check(calls, prices, claims, ignore=()):
    gaps, broken, groups = [], [], {}
    for c in calls:
        groups.setdefault(c["id"], []).append(c)
    items, repeats = [], 0
    for cid, group in groups.items():
        c = group[0]
        if len({(g["run"], g["model"], g["api"]) for g in group}) > 1:
            raise BadInput(f"line {group[1]['line']}: call {ascii(cid)} appears with another run, model or api")
        repeats += len(group) - 1
        uses = {}
        for g in group:
            text = json.dumps(g["usage"], sort_keys=True)
            if text not in uses:
                uses[text] = g["usage"]
        at = {"line": c["line"], "id": cid, "run": c["run"]}
        item = {"run": c["run"], "low": Fraction(0), "high": None, "cold": None, "sums": None}
        items.append(item)

        def gap(code, **more):
            if {"code": code, **at, **more} not in gaps:
                gaps.append({"code": code, **at, **more})

        p = prices.get(c["model"])
        if p is None:
            near = [m for m in prices if alike(m) == alike(c["model"])]
            gap("UNKNOWN_MODEL", model=c["model"], did_you_mean=near)
        if len(uses) > 1:
            gap("CONFLICTING_USAGE", records=len(uses))
        spans = []
        for u in uses.values():
            if u is None:
                gap("NO_USAGE")
                spans.append((Fraction(0), None))
                continue
            b = Block(u)
            try:
                t = APIS[c["api"]](b)
            except Broken as e:
                broken.append({"code": "BROKEN_USAGE", **at, "why": str(e)})
                spans.append((Fraction(0), None))
                continue
            extra = [f for f in b.leftovers() if f not in ignore]
            for f in extra:
                gap("UNPRICED_FIELD", field=f)
            if p is None:
                spans.append((Fraction(0), None))
                continue
            low, high, more = price(t, p)
            for code, what in more:
                gap(code, **{"kind" if code == "NO_PRICE" else "tokens": what})
            # An unknown field can be a surcharge or a discount, so nothing is certain any more.
            spans.append((Fraction(0), None) if extra else (low, high))
            if len(uses) == 1 and not extra and t["gap"] != "beside":
                item["cold"] = cold(t, p)
            if len(uses) == 1 and spans[0][0] == spans[0][1]:
                item["sums"] = (mistakes(t, p, c["api"]), len(group))
        item["low"] = min(s[0] for s in spans)
        item["high"] = None if any(s[1] is None for s in spans) else max(s[1] for s in spans)

    def total(part):
        exact = all(i["cold"] is not None for i in part)
        return {"calls": len(part), "low": sum((i["low"] for i in part), Fraction(0)),
                "high": None if any(i["high"] is None for i in part) else sum((i["high"] for i in part), Fraction(0)),
                "cold": sum((i["cold"] for i in part), Fraction(0)) if exact else None}

    findings, results = list(broken), []
    for c in claims:
        part = [i for i in items if c["runs"] is None or i["run"] in c["runs"]]
        t = total(part)
        if c["calls"] is not None and c["calls"] != len(part):
            findings.append({"code": "CALLS_DIFFER", "claim": c["name"], "reported": c["calls"], "logged": len(part)})
        lo, hi = c["usd"] - c["half"], c["usd"] + c["half"]
        verdict = ("TOO_LOW" if hi < t["low"] else "TOO_HIGH" if t["high"] is not None and lo > t["high"]
                   else "AGREES" if t["high"] is not None and lo <= t["low"] and t["high"] <= hi else "CANNOT_TELL")
        results.append({"name": c["name"], "reported": c["text"], "verdict": verdict,
                        "low": show_usd(t["low"]), "high": show_usd(t["high"])})
        if verdict.startswith("TOO"):
            findings.append({"code": "CLAIM_" + verdict, "claim": c["name"], "reported": c["text"],
                             "low": show_usd(t["low"]), "high": show_usd(t["high"]),
                             "looks_like": explain(part, lo, hi)})
    code = 1 if findings else 3 if gaps or not calls or any(r["verdict"] == "CANNOT_TELL" for r in results) else 0
    runs = {}
    for i in items:
        runs.setdefault(i["run"], []).append(i)
    as_text = lambda t: {k: v if k == "calls" else show_usd(v) for k, v in t.items()}
    return {"tool": "cost-gate", "version": VERSION, "exit": code,
            "result": {0: "PASS", 1: "FAIL", 3: "INCOMPLETE"}[code],
            "total": as_text(total(items)), "runs": {r: as_text(total(v)) for r, v in runs.items()},
            "repeated_records": repeats, "claims": results, "findings": findings, "gaps": gaps}


def explain(part, lo, hi):
    """Names of the mistakes that would give the reported amount. A hint, not a proof."""
    if not part or any(i["sums"] is None for i in part):
        return []
    names = dict.fromkeys(k for i in part for k in i["sums"][0])
    out = []
    for times in (False, True):
        if times and all(i["sums"][1] == 1 for i in part):
            continue
        base = sum((i["low"] * (i["sums"][1] if times else 1) for i in part), Fraction(0))
        if times and lo <= base <= hi:
            out.append("repeated records added up")
        for n in names:
            wrong = sum((i["sums"][0].get(n, i["low"]) * (i["sums"][1] if times else 1) for i in part), Fraction(0))
            if lo <= wrong <= hi and wrong != base:
                out.append(n + ("; repeated records added up" if times else ""))
    return out


# ---------- output ----------

def show(rep):
    for f in rep["findings"] + rep["gaps"]:
        print(f["code"] + "".join(f" {k}={v}" for k, v in f.items() if k != "code"))
    span = lambda t: t["low"] if t["low"] == t["high"] else f"{t['low']} to {t['high'] or 'no upper limit'}"
    for r in rep["claims"]:
        print(f"{r['name']}: reported {r['reported']}, from usage {span(r)}: {r['verdict']}")
    t = rep["total"]
    print(f"{t['calls']} calls, cost {span(t)}" + (f", without any cache {t['cold']}" if t["cold"] else ""))
    print(rep["result"])


def main(argv=None):
    ap = argparse.ArgumentParser(prog="cost_gate.py", description=__doc__.split("\n")[0])
    ap.add_argument("calls", help="JSONL, one line per model call")
    ap.add_argument("--prices", required=True, help="JSON price table")
    ap.add_argument("--claims", help="JSON list of reported amounts")
    ap.add_argument("--ignore-field", action="append", default=[], metavar="FIELD",
                    help="a usage field you know is not billed, such as inference_geo")
    ap.add_argument("--json", action="store_true", help="print the report as JSON")
    args = ap.parse_args(argv)
    for s in (sys.stdout, sys.stderr):
        s.reconfigure(errors="backslashreplace")
    try:
        prices, calls = load_prices(args.prices), load_calls(args.calls)
        claims = load_claims(args.claims, {c["run"] for c in calls}) if args.claims else []
        rep = check(calls, prices, claims, args.ignore_field)
    except BadInput as e:
        print(f"bad input: {e}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(rep, indent=1))
    else:
        show(rep)
    return rep["exit"]


if __name__ == "__main__":
    sys.exit(main())
