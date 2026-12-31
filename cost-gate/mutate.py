#!/usr/bin/env python3
"""Break the gate one place at a time; the tests must fail for every break.
Exit 0 all caught, 1 some survived, 2 the unbroken gate fails or a target moved."""
import concurrent.futures as cf
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = open(os.path.join(HERE, "cost_gate.py"), encoding="utf-8").read()

M = [  # (text that occurs exactly once, replacement)
    ('        if k in d:\n', '        if False:\n'),
    (', parse_constant=_nan', ''),
    ('(ValueError, ArithmeticError, RecursionError)', '(ValueError, ArithmeticError)'),
    ('"utf-8-sig"', '"utf-8"'),
    ('decode("utf-8-sig")', 'decode("latin-1").removeprefix("\\xef\\xbb\\xbf")'),
    ('except OSError as e', 'except FileNotFoundError as e'),
    ('if need - set(o) or set(o) - need - may:', 'if need - set(o):'),
    ('if need - set(o) or set(o) - need - may:', 'if set(o) - need - may:'),
    ('or not v.strip()', ''),
    ('[0-9]{1,12})?"', '[0-9]*)?"'),
    ('(0|[1-9][0-9]{0,11})', '([0-9]+)'),
    ('not MONEY.fullmatch(v)', 'not MONEY.match(v)'),
    ('Fraction(1, 2 * 10 **', 'Fraction(1, 10 **'),
    ('Fraction(1, 2 * 10 **', 'Fraction(1, 200 * 10 **'),
    ('type(per) is not int or', ''),
    ('or not o["models"]:', 'or False:'),
    ('if "no_cache" in p and p["no_cache"] is not True:', 'if False:'),
    ('if "no_cache" in p and len(p) != 3:', 'if False:'),
    ('[0] / per for k', '[0] for k'),
    ('for k in ("id", "run", "model"):', 'for k in ("id", "run"):'),
    ('for k in ("id", "run", "model"):', 'for k in ("id", "model"):'),
    ('for k in ("id", "run", "model"):', 'for k in ("run", "model"):'),
    ('not isinstance(o["api"], str) or', ''),
    ('if o["usage"] is not None and not isinstance(o["usage"], dict):', 'if False:'),
    ('if not isinstance(o, list) or not o:', 'if not isinstance(o, list):'),
    ('if not isinstance(o, list) or not o:', 'if not o:'),
    ('            raise BadInput(f"{where}: name used twice")\n', '            pass\n'),
    ('not isinstance(scope, list) or not scope or', 'not isinstance(scope, list) or'),
    ('!= len(scope)', '!= len(scope) and False'),
    ('if set(scope) - runs:', 'if False:'),
    ('type(c["calls"]) is not int or', ''),
    ('or c["calls"] < 0', ''),
    ('type(v) is not int or not 0 <= v <= MAX_TOKENS', 'not isinstance(v, int) or not 0 <= v <= MAX_TOKENS'),
    ('type(v) is not int or not 0 <= v <= MAX_TOKENS', 'type(v) is not int or not v <= MAX_TOKENS'),
    ('type(v) is not int or not 0 <= v <= MAX_TOKENS', 'type(v) is not int or not 0 <= v'),
    ('type(v) is not int or not 0 <= v <= MAX_TOKENS', 'type(v) is not int or not 0 < v <= MAX_TOKENS'),
    ('            if v is None:\n                return None\n', ''),
    ('            if not isinstance(v, dict):\n                raise Broken(f"{\'.\'.join(path[:i])} is not an object")\n',
     '            if not isinstance(v, dict):\n                return None\n'),
    ('        if v is None:\n            raise Broken(f"{\'.\'.join(path)} is missing")\n', '        v = v or 0\n'),
    ('if path in self.seen or not v or', 'if path in self.seen or'),
    ('or (path == ("service_tier",) and v == "standard")', ''),
    ('or (path == ("service_tier",) and v == "standard")', 'or path == ("service_tier",)'),
    ('or (path == ("service_tier",) and v == "standard")', 'or v == "standard"'),
    ('todo += [(path + (k,), x) for k, x in v.items()]', 'pass'),
    ('    if a != b:\n', '    if False:\n'),
    ('        return (0, 0, total or 0)', '        return (total or 0, 0, 0)'),
    ('    if total is not None:\n', '    if False:\n'),
    ('return (s or 0, l or 0, 0)', 'return (l or 0, s or 0, 0)'),
    ('read is not None and (total is not None or any(w))', 'total is not None or any(w)'),
    ('read is not None and (total is not None or any(w))', 'read is not None'),
    ('read is not None and (total is not None or any(w))', 'read is not None and total is not None'),
    ('    if any(t["write"]):\n', '    if False:\n'),
    ('b.count(out_details, "reasoning_tokens") or 0', '0'),
    ('        b.count(out_details, k)\n', '        pass\n'),
    ('if (read or 0) + sum(w) > total:', 'if (read or 0) > total:'),
    ('if (read or 0) + sum(w) > total:', 'if (read or 0) + sum(w) >= total:'),
    ('    if reason > out:\n', '    if False:\n'),
    ('same("total_tokens", whole, total + out)', 'pass'),
    ('"fresh": total - (read or 0) - sum(w)', '"fresh": total - (read or 0)'),
    ('"fresh": total - (read or 0) - sum(w)', '"fresh": total'),
    ('"inside" if read is None else', ''),
    ('"writes" if wrote is None and not any(w) else None', 'None'),
    ('"writes" if wrote is None and not any(w) else None', '"writes" if wrote is None else None'),
    ('"writes" if wrote is None and not any(w) else None', '"writes" if not any(w) else None'),
    ('    if hit is None and miss is not None:\n        hit = prompt - miss\n', ''),
    ('        hit = twin\n', '        pass\n'),
    ('return dict(t, gap="inside")', 'return dict(t, gap=None)'),
    ('if hit > prompt or hit < 0:', 'if hit > prompt:'),
    ('if hit > prompt or hit < 0:', 'if hit < 0:'),
    ('same("hit + miss", hit + miss, prompt)', 'pass'),
    ('same("cached_tokens", twin, hit)', 'pass'),
    ('read=hit, write=(0, 0, 0), gap=None)', 'read=hit, write=(0, 0, 0))'),
    ('if t["gap"] == "writes" and "cache_write" not in p and "cache_write_long" not in p:', 'if False:'),
    ('if t["gap"] == "writes" and "cache_write" not in p and "cache_write_long" not in p:', 'if t["gap"] == "writes" and "cache_write" not in p:'),
    ('if t["gap"] == "writes" and "cache_write" not in p and "cache_write_long" not in p:', 'if t["gap"] == "writes":'),
    ('if t["gap"] and p["no_cache"]:', 'if False:'),
    ('        if n and kind not in p:\n', '        if kind not in p:\n'),
    ('            gaps.append(("NO_PRICE", kind))\n            high = None\n', '            gaps.append(("NO_PRICE", kind))\n'),
    ('            gaps.append(("NO_PRICE", kind))\n', ''),
    ('            gaps.append(("NO_PRICE", "cache_write"))\n            high = None\n', '            gaps.append(("NO_PRICE", "cache_write"))\n'),
    ('            gaps.append(("NO_PRICE", "cache_write"))\n', ''),
    ('low += unsaid * min(known)', 'low += unsaid * max(known)'),
    ('high + unsaid * max(known)', 'high + unsaid * min(known)'),
    ('if min(known) != max(known):', 'if True:'),
    ('if min(known) != max(known):', 'if False:'),
    ('        gaps.append(("NO_CACHE_SPLIT", n))\n', ''),
    ('if t["gap"] == "beside":  ', 'if False:  '),
    ('elif t["gap"] == "inside" and "cache_read" not in p:', 'elif False:'),
    ('low, high = low - n * p["input"], None', 'high = None'),
    ('k != "output" and (t["gap"], k)', '(t["gap"], k)'),
    ('and (t["gap"], k) != ("writes", "cache_read")]', ']'),
    ('low += n * (min(rates) - p["input"])', 'pass'),
    ('high + n * (max(rates) - p["input"])', 'high'),
    ('(t["fresh"] + t["read"] + sum(t["write"])) * p["input"]', '(t["fresh"] + t["read"]) * p["input"]'),
    ('(t["fresh"] + t["read"] + sum(t["write"])) * p["input"]', '(t["fresh"] + sum(t["write"])) * p["input"]'),
    ('right + t["read"] * (i - get("cache_read"))', 'right + t["read"] * i'),
    ('right - t["read"] * get("cache_read")', 'right'),
    ('right + w * i - paid', 'right - paid'),
    ('        paid += unsaid * min(p[k] for k in KINDS[3:] if k in p)\n', '        pass\n'),
    ('right - long * (get("cache_write_long") - get("cache_write"))', 'right - long * get("cache_write_long")'),
    ('right + t["reason"] * p["output"]', 'right'),
    ('"output not charged": right - o', '"output not charged": right'),
    ('t["fresh"] * i + o\n', 't["fresh"] * i\n'),
    ('right - (t["read"] + w) * i', 'right - t["read"] * i'),
    ('right + (t["read"] + w) * i', 'right + t["read"] * i'),
    ('model.lower().rpartition("/")[2]', 'model.lower()'),
    ('model.lower().rpartition("/")[2]', 'model.rpartition("/")[2]'),
    ('if len({(g["run"], g["model"], g["api"]) for g in group}) > 1:', 'if False:'),
    ('{(g["run"], g["model"], g["api"])', '{(g["run"], g["model"])'),
    ('{(g["run"], g["model"], g["api"])', '{(g["run"], g["api"])'),
    ('{(g["run"], g["model"], g["api"])', '{(g["model"], g["api"])'),
    ('repeats += len(group) - 1', 'repeats += len(group)'),
    (', sort_keys=True)', ')'),
    ('text = json.dumps(g["usage"], sort_keys=True)', 'text = 0'),
    ('if {"code": code, **at, **more} not in gaps:', 'if True:'),
    ('if alike(m) == alike(c["model"])]', 'if False]'),
    ('            gap("CONFLICTING_USAGE", records=len(uses))\n', '            pass\n'),
    ('                gap("NO_USAGE")\n', ''),
    ('                broken.append({"code": "BROKEN_USAGE", **at, "why": str(e)})\n', ''),
    ('if f not in ignore]', ']'),
    ('                gap("UNPRICED_FIELD", field=f)\n', '                pass\n'),
    ('spans.append((Fraction(0), None) if extra else (low, high))', 'spans.append((low, high))'),
    ('spans.append((Fraction(0), None) if extra else (low, high))', 'spans.append((low, None if extra else high))'),
    ('if len(uses) == 1 and not extra and t["gap"] != "beside":', 'if len(uses) == 1 and not extra:'),
    ('if len(uses) == 1 and not extra and t["gap"] != "beside":', 'if len(uses) == 1 and t["gap"] != "beside":'),
    ('if len(uses) == 1 and not extra and t["gap"] != "beside":', 'if not extra and t["gap"] != "beside":'),
    ('if len(uses) == 1 and spans[0][0] == spans[0][1]:', 'if spans[0][0] == spans[0][1]:'),
    ('if len(uses) == 1 and spans[0][0] == spans[0][1]:', 'if len(uses) == 1:'),
    ('item["low"] = min(', 'item["low"] = max('),
    ('else max(s[1] for s in spans)', 'else min(s[1] for s in spans)'),
    ('None if any(s[1] is None for s in spans) else', 'None if spans[-1][1] is None else'),
    ('None if any(i["high"] is None for i in part) else sum((i["high"] for i in part)', 'sum((i["high"] or 0 for i in part)'),
    ('exact = all(i["cold"] is not None for i in part)', 'exact = True'),
    ('if c["runs"] is None or i["run"] in c["runs"]]', ']'),
    ('if c["calls"] is not None and c["calls"] != len(part):', 'if False:'),
    ('if c["calls"] is not None and c["calls"] != len(part):', 'if c["calls"] and c["calls"] != len(part):'),
    ('"TOO_LOW" if hi < t["low"]', '"TOO_LOW" if hi <= t["low"]'),
    ('"TOO_LOW" if hi < t["low"]', '"TOO_LOW" if c["usd"] < t["low"]'),
    ('and lo > t["high"]', 'and lo >= t["high"]'),
    ('and lo > t["high"]', 'and c["usd"] > t["high"]'),
    ('lo <= t["low"] and t["high"] <= hi', 'lo <= t["low"]'),
    ('lo <= t["low"] and t["high"] <= hi', 't["high"] <= hi'),
    ('1 if findings else 3 if gaps', '3 if gaps'),
    ('3 if gaps or not calls or any(r["verdict"] == "CANNOT_TELL" for r in results) else 0', '3 if not calls else 0'),
    ('gaps or not calls or', 'gaps or'),
    ('findings, results = list(broken), []', 'findings, results = [], []'),
    ('if not part or any(i["sums"] is None for i in part):', 'if any(i["sums"] is None for i in part) and not (part := [i for i in part if i["sums"]]):'),
    ('if times and all(i["sums"][1] == 1 for i in part):', 'if False:'),
    ('if times and lo <= base <= hi:', 'if False:'),
    ('if lo <= wrong <= hi and wrong != base:', 'if lo <= wrong <= hi:'),
    ('if lo <= wrong <= hi and wrong != base:', 'if lo <= wrong and wrong != base:'),
    ('i["sums"][0].get(n, i["low"])', 'i["sums"][0].get(n, 0)'),
    ('s.reconfigure(errors="backslashreplace")', 'pass'),
]


def run(src):
    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, "cost_gate.py")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(src)
        try:
            return subprocess.run([sys.executable, "-B", os.path.join(HERE, "test_cost_gate.py"), "-f"],
                                  env=dict(os.environ, GATE=path), capture_output=True, timeout=90).returncode
        except subprocess.TimeoutExpired:
            return 1


def main():
    for old, _ in M:
        if SRC.count(old) != 1:
            print(f"target found {SRC.count(old)} times: {old!r}")
            return 2
    if run(SRC) != 0:
        print("the unbroken gate fails its tests")
        return 2
    with cf.ThreadPoolExecutor(os.cpu_count()) as ex:
        codes = list(ex.map(lambda m: run(SRC.replace(*m)), M))
    alive = [m for m, c in zip(M, codes) if c == 0]
    for old, new in alive:
        print(f"SURVIVED {old!r} -> {new!r}")
    print(f"{len(M) - len(alive)}/{len(M)} caught")
    return 1 if alive else 0


if __name__ == "__main__":
    sys.exit(main())
