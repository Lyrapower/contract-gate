#!/usr/bin/env python3
"""Writes examples/*.jsonl. Counts are hand-set so expected verdicts are known."""
import json, os, random, sys
here = os.path.dirname(os.path.abspath(__file__))
out = os.path.join(sys.argv[1] if len(sys.argv) > 1 else here, "examples")
os.makedirs(out, exist_ok=True)

def write(name, rows):
    with open(os.path.join(out, name), "w") as fh:
        for r in rows:
            fh.write(json.dumps(r) + "\n")

def single(pattern):
    """pattern: list of (base_ok, cand_ok, count) -> base rows, cand rows (1 run each)."""
    b, c, i = [], [], 0
    for bo, co, k in pattern:
        for _ in range(k):
            t = f"t{i:03d}"; i += 1
            b.append({"task": t, "run": 0, "ok": bo})
            c.append({"task": t, "run": 0, "ok": co})
    return b, c

# 1. "+6 points" on 50 tasks: base 30, cand 33; 8 wins 5 losses -> not significant
b, c = single([(True, True, 25), (False, False, 12), (False, True, 8), (True, False, 5)])
write("noise_base.jsonl", b); write("noise_cand.jsonl", c)
# 2. overlapping unpaired Wilson intervals, but paired: 10 wins 0 losses on 100 tasks
b, c = single([(True, True, 60), (False, False, 30), (False, True, 10)])
write("paired_base.jsonl", b); write("paired_cand.jsonl", c)
# 3. cand drops 3 tasks it failed -> bad input
b, c = single([(True, True, 40), (False, False, 7), (False, False, 3)])
write("drop_base.jsonl", b); write("drop_cand.jsonl", c[:-3])
# 4. multi-run: 40 tasks x 5 runs, cand gains 1 run on each of 30 tasks -> pass
rng = random.Random(3)
b, c = [], []
for i in range(40):
    t = f"m{i:03d}"
    kb = rng.randint(1, 3)
    kc = kb + (1 if i < 30 else 0)
    for r in range(5):
        b.append({"task": t, "run": r, "ok": r < kb})
        c.append({"task": t, "run": r, "ok": r < kc})
write("multi_base.jsonl", b); write("multi_cand.jsonl", c)
print(out)
