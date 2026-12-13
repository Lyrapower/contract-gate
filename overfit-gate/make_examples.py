#!/usr/bin/env python3
"""Generate example CSVs (seeded, reproducible) into examples/."""
import csv
import os
import random
import sys


def write(path, cols, names):
    with open(path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(names)
        for i in range(len(cols[0])):
            w.writerow([f"{c[i]:.8f}" for c in cols])


def edge(t=2520, n=20, seed=1):
    """trial 'edge' has real drift (daily SR ~0.12, ~10 years); others are noise."""
    r = random.Random(seed)
    cols = [[r.gauss(0, 0.01) for _ in range(t)] for _ in range(n - 1)]
    cols.insert(0, [r.gauss(0.0012, 0.01) for _ in range(t)])
    return cols, ["edge"] + [f"noise{i}" for i in range(1, n)]


def mined(t=1024, n=200, seed=2):
    """200 pure-noise trials: the best one looks good by luck only."""
    r = random.Random(seed)
    cols = [[r.gauss(0, 0.01) for _ in range(t)] for _ in range(n)]
    return cols, [f"v{i}" for i in range(n)]


if __name__ == "__main__":
    out = sys.argv[1] if len(sys.argv) > 1 else "examples"
    os.makedirs(out, exist_ok=True)
    write(os.path.join(out, "edge.csv"), *edge())
    write(os.path.join(out, "mined.csv"), *mined())
    print("wrote", out)
