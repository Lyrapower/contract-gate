#!/usr/bin/env python3
"""Writes examples/: 40 daily samples whose label is the return over the next 5 days
(t1 = t0 + 5, in days), split by plain 4-fold KFold with no purging."""
import json, os, sys
out = sys.argv[1] if len(sys.argv) > 1 else os.path.join(os.path.dirname(os.path.abspath(__file__)), "examples")
os.makedirs(out, exist_ok=True)
ids = ["d%02d" % i for i in range(40)]
with open(os.path.join(out, "samples.jsonl"), "w") as f:
    for i, s in enumerate(ids):
        f.write(json.dumps({"id": s, "t0": i, "t1": i + 5}) + "\n")
with open(os.path.join(out, "splits_kfold.jsonl"), "w") as f:
    for k in range(4):
        test = ids[10 * k:10 * k + 10]
        train = [s for s in ids if s not in test]
        f.write(json.dumps({"split": "fold%d" % k, "train": train, "test": test}) + "\n")
print("wrote", out)
