#!/usr/bin/env python3
"""Write examples/ : good, first_biased, majority (exact match 0.9, kappa 0), and gold files."""
import json, os, random, sys

FLIP = {"1": "2", "2": "1", "tie": "tie"}


def pick_for(order, verdict):
    if verdict == "tie":
        return "tie"
    shown_first = "1" if order == "12" else "2"
    return "first" if verdict == shown_first else "second"


def write(path, rows):
    with open(path, "w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")


def main(out):
    os.makedirs(out, exist_ok=True)
    rng = random.Random(7)
    names = ["q%03d" % i for i in range(60)]
    gold = {}
    for i, n in enumerate(names):
        gold[n] = "tie" if i % 10 == 0 else ("1" if i % 2 else "2")
    write(os.path.join(out, "gold.jsonl"), [{"item": n, "gold": gold[n]} for n in names])
    good, biased = [], []
    for n in names:
        # the judge is wrong on about 10% of items, the same way every time
        v = gold[n] if rng.random() < 0.9 else (FLIP[gold[n]] if gold[n] != "tie" else "1")
        for order in ("12", "21"):
            for rep in range(3):
                good.append({"item": n, "order": order, "rep": rep, "pick": pick_for(order, v)})
                biased.append({"item": n, "order": order, "rep": rep, "pick": "first"})
    write(os.path.join(out, "good.jsonl"), good)
    write(os.path.join(out, "first_biased.jsonl"), biased)
    mg, mj = [], []
    for i, n in enumerate(names):
        g = "2" if i % 10 == 0 else "1"
        mg.append({"item": n, "gold": g})
        for order in ("12", "21"):
            for rep in range(3):
                mj.append({"item": n, "order": order, "rep": rep, "pick": pick_for(order, "1")})
    write(os.path.join(out, "majority_gold.jsonl"), mg)
    write(os.path.join(out, "majority.jsonl"), mj)


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "examples")
