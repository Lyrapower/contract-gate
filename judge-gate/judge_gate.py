#!/usr/bin/env python3
"""judge-gate v1.0: check an LLM judge's pairwise verdicts before trusting it.

Input: --judgments JSONL, one judgment per line:
  {"item": str, "order": "12"|"21", "rep": int, "pick": "first"|"second"|"tie"}
  order "12" = answer 1 shown first; "21" = answer 2 shown first.
Optional --gold JSONL: {"item": str, "gold": "1"|"2"|"tie"} (human label).

Reports exact match and Cohen's kappa against gold (kappa lower bound by
item-level bootstrap), position bias |P(first wins)-0.5| over non-tie picks,
flip rate between the two orders (minus within-order disagreement when there
are several reps), and test-retest agreement.
Exit: 0 pass, 1 fail, 2 bad input, 3 unverifiable (no gold, too few items,
kappa undefined). Test-retest alone never makes a pass.
"""
import argparse, json, math, random, sys

VERSION = "1.0"
PICKS = ("first", "second", "tie")
ORDERS = ("12", "21")
GOLDS = ("1", "2", "tie")


class BadInput(Exception):
    pass


def underlying(order, pick):
    if pick == "tie":
        return "tie"
    if order == "12":
        return "1" if pick == "first" else "2"
    return "2" if pick == "first" else "1"


def _load_jsonl(path):
    out = []
    try:
        fh = open(path, encoding="utf-8")
    except OSError as e:
        raise BadInput("cannot open %s: %s" % (path, e))
    with fh:
        for n, line in enumerate(fh, 1):
            if not line.strip():
                continue
            try:
                obj = json.loads(line, parse_constant=lambda c: (_ for _ in ()).throw(ValueError(c)))
            except ValueError as e:
                raise BadInput("%s line %d: not JSON (%s)" % (path, n, e))
            if not isinstance(obj, dict):
                raise BadInput("%s line %d: not an object" % (path, n))
            out.append((n, obj))
    return out


def load_judgments(path, expect_reps=None):
    rows = _load_jsonl(path)
    if not rows:
        raise BadInput("no judgments")
    seen = {}
    for n, o in rows:
        for k in ("item", "order", "rep", "pick"):
            if k not in o:
                raise BadInput("line %d: missing %s" % (n, k))
        item, order, rep, pick = o["item"], o["order"], o["rep"], o["pick"]
        if not isinstance(item, str) or not item:
            raise BadInput("line %d: item must be a non-empty string" % n)
        if order not in ORDERS:
            raise BadInput("line %d: order must be \"12\" or \"21\"" % n)
        if type(rep) is not int or rep < 0:
            raise BadInput("line %d: rep must be an int >= 0" % n)
        if pick not in PICKS:
            raise BadInput("line %d: pick must be first/second/tie" % n)
        key = (item, order, rep)
        if key in seen:
            raise BadInput("line %d: duplicate item/order/rep %r" % (n, key))
        seen[key] = pick
    items = {}
    for (item, order, rep), pick in seen.items():
        items.setdefault(item, {}).setdefault(order, {})[rep] = pick
    for item, by_order in items.items():
        for order in ORDERS:
            if order not in by_order:
                raise BadInput("item %r: missing order %s (every item needs both orders)" % (item, order))
        reps12 = sorted(by_order["12"])
        reps21 = sorted(by_order["21"])
        for order, reps in (("12", reps12), ("21", reps21)):
            if reps != list(range(len(reps))):
                raise BadInput("item %r order %s: reps must be 0..n-1 with no gaps" % (item, order))
        if len(reps12) != len(reps21):
            raise BadInput("item %r: unequal reps in the two orders" % item)
        if expect_reps is not None and len(reps12) != expect_reps:
            raise BadInput("item %r: %d reps, expected %d" % (item, len(reps12), expect_reps))
    return items


def load_gold(path):
    gold = {}
    for n, o in _load_jsonl(path):
        if set(o) - {"item", "gold"} or "item" not in o or "gold" not in o:
            raise BadInput("gold line %d: need exactly item and gold" % n)
        if not isinstance(o["item"], str) or not o["item"]:
            raise BadInput("gold line %d: item must be a non-empty string" % n)
        if o["gold"] not in GOLDS:
            raise BadInput("gold line %d: gold must be \"1\", \"2\" or \"tie\"" % n)
        if o["item"] in gold:
            raise BadInput("gold line %d: duplicate item %r" % (n, o["item"]))
        gold[o["item"]] = o["gold"]
    return gold


def kappa(pairs):
    """Cohen's kappa over (judge, gold) labels. None when undefined."""
    n = len(pairs)
    if n == 0:
        return None
    po = sum(1 for a, b in pairs if a == b) / n
    pe = 0.0
    for c in GOLDS:
        pa = sum(1 for a, _ in pairs if a == c) / n
        pb = sum(1 for _, b in pairs if b == c) / n
        pe += pa * pb
    if pe >= 1.0:
        return None
    return (po - pe) / (1.0 - pe)


def pairs_for(items, gold, names):
    out = []
    for name in names:
        g = gold[name]
        for order in ORDERS:
            for rep in sorted(items[name][order]):
                out.append((underlying(order, items[name][order][rep]), g))
    return out


def analyse(items, gold, boot=2000, seed=0, alpha=0.05):
    names = sorted(items)
    res = {"items": len(names)}
    first = second = 0
    flips = flip_pairs = 0
    agree = total_pairs = 0
    for name in names:
        bo = items[name]
        for order in ORDERS:
            for pick in bo[order].values():
                if pick == "first":
                    first += 1
                elif pick == "second":
                    second += 1
            reps = sorted(bo[order])
            for i in range(len(reps)):
                for j in range(i + 1, len(reps)):
                    total_pairs += 1
                    agree += bo[order][reps[i]] == bo[order][reps[j]]
        for rep in sorted(bo["12"]):
            flip_pairs += 1
            flips += underlying("12", bo["12"][rep]) != underlying("21", bo["21"][rep])
    res["judgments"] = sum(len(bo[o]) for bo in items.values() for o in ORDERS)
    nt = first + second
    res["position_bias"] = None if nt == 0 else abs(first / nt - 0.5)
    res["p_first"] = None if nt == 0 else first / nt
    res["flip_rate"] = flips / flip_pairs
    res["retest"] = None if total_pairs == 0 else agree / total_pairs
    # with several reps, part of the flip rate is plain noise; subtract the
    # within-order disagreement so ORDER_FLIP measures the order effect
    res["flip_excess"] = None if res["retest"] is None else res["flip_rate"] - (1.0 - res["retest"])
    if gold is None:
        res["exact_match"] = res["kappa"] = res["kappa_lower"] = None
        return res
    pairs = pairs_for(items, gold, names)
    res["exact_match"] = sum(1 for a, b in pairs if a == b) / len(pairs)
    res["kappa"] = kappa(pairs)
    if res["kappa"] is None:
        res["kappa_lower"] = None
        return res
    rng = random.Random(seed)
    per_item = {name: pairs_for(items, gold, [name]) for name in names}
    ks = []
    for _ in range(boot):
        sample = []
        for _ in names:
            sample.extend(per_item[names[rng.randrange(len(names))]])
        k = kappa(sample)
        ks.append(-1.0 if k is None else k)
    ks.sort()
    res["kappa_lower"] = ks[int(math.floor(alpha * boot))]
    return res


def decide(res, gold_given, min_kappa, max_bias, max_flip, min_items):
    problems = []
    if res["position_bias"] is not None and res["position_bias"] > max_bias:
        problems.append("POSITION_BIAS")
    flip = res["flip_rate"] if res["flip_excess"] is None else res["flip_excess"]
    if flip > max_flip:
        problems.append("ORDER_FLIP")
    if not gold_given:
        return (1 if problems else 3), problems + ["NO_GOLD"]
    if res["items"] < min_items:
        return (1 if problems else 3), problems + ["TOO_FEW_ITEMS"]
    if res["kappa"] is None:
        return (1 if problems else 3), problems + ["KAPPA_UNDEFINED"]
    if res["kappa_lower"] < min_kappa:
        problems.append("LOW_KAPPA")
    return (1 if problems else 0), problems


def main(argv=None):
    ap = argparse.ArgumentParser(description="judge-gate " + VERSION)
    ap.add_argument("--judgments", required=True)
    ap.add_argument("--gold")
    ap.add_argument("--min-kappa", type=float, default=0.6)
    ap.add_argument("--max-position-bias", type=float, default=0.05)
    ap.add_argument("--max-flip", type=float, default=0.10)
    ap.add_argument("--min-items", type=int, default=30)
    ap.add_argument("--expect-reps", type=int)
    ap.add_argument("--bootstrap", type=int, default=2000)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--json", action="store_true")
    try:
        a = ap.parse_args(argv)
    except SystemExit as e:
        return 2 if e.code else 0
    try:
        for name, v, lo, hi in (("--min-kappa", a.min_kappa, -1, 1),
                                ("--max-position-bias", a.max_position_bias, 0, 0.5),
                                ("--max-flip", a.max_flip, 0, 1)):
            if not (lo <= v <= hi):
                raise BadInput("%s must be in [%s, %s]" % (name, lo, hi))
        if a.min_items < 1 or a.bootstrap < 100 or (a.expect_reps is not None and a.expect_reps < 1):
            raise BadInput("--min-items >= 1, --bootstrap >= 100, --expect-reps >= 1")
        items = load_judgments(a.judgments, a.expect_reps)
        gold = None
        if a.gold:
            gold = load_gold(a.gold)
            if set(gold) != set(items):
                miss = sorted(set(items) - set(gold))[:5]
                extra = sorted(set(gold) - set(items))[:5]
                raise BadInput("gold and judgments cover different items (no gold: %s; no judgments: %s)" % (miss, extra))
    except BadInput as e:
        if a.json:
            print(json.dumps({"version": VERSION, "status": "BAD_INPUT", "exit": 2, "error": str(e)}))
        else:
            print("judge-gate: bad input: %s" % e, file=sys.stderr)
        return 2
    res = analyse(items, gold, a.bootstrap, a.seed)
    code, problems = decide(res, gold is not None, a.min_kappa, a.max_position_bias, a.max_flip, a.min_items)
    status = {0: "PASS", 1: "FAIL", 3: "UNVERIFIABLE"}[code]
    out = dict(res, version=VERSION, status=status, exit=code, problems=problems)
    if a.json:
        print(json.dumps(out, sort_keys=True))
    else:
        f = lambda x: "n/a" if x is None else "%.3f" % (x + 0.0 if x != 0 else 0.0)
        print("judge-gate %s: %s  items=%d judgments=%d" % (VERSION, status, res["items"], res["judgments"]))
        print("  exact match %s  kappa %s  kappa lower %s (min %.2f)" % (f(res["exact_match"]), f(res["kappa"]), f(res["kappa_lower"]), a.min_kappa))
        print("  position bias %s (max %.2f)  flip rate %s, beyond noise %s (max %.2f)  test-retest %s" % (f(res["position_bias"]), a.max_position_bias, f(res["flip_rate"]), f(res["flip_excess"]), a.max_flip, f(res["retest"])))
        for p in problems:
            print("  " + p)
    return code


if __name__ == "__main__":
    sys.exit(main())
