#!/usr/bin/env python3
"""Write N synthetic 1-minute OHLCV bars: make_bars.py out.csv N [seed]"""
import csv
import random
import sys
from datetime import datetime, timedelta, timezone


def make(n, seed=7):
    rng = random.Random(seed)
    t0 = datetime(2026, 12, 1, 14, 30, tzinfo=timezone.utc)
    px, rows = 100.0, []
    for i in range(n):
        o = px
        c = max(1.0, o * (1 + rng.gauss(0, 0.002)))
        h = max(o, c) * (1 + abs(rng.gauss(0, 0.001)))
        lo = min(o, c) * (1 - abs(rng.gauss(0, 0.001)))
        v = rng.randint(1000, 50000)
        ts = (t0 + timedelta(minutes=i)).strftime("%Y-%m-%dT%H:%M:%SZ")
        rows.append([ts, "%.4f" % o, "%.4f" % h, "%.4f" % lo, "%.4f" % c, v])
        px = c
    return rows


def main():
    if len(sys.argv) not in (3, 4):
        print(__doc__, file=sys.stderr)
        return 2
    out, n = sys.argv[1], int(sys.argv[2])
    seed = int(sys.argv[3]) if len(sys.argv) == 4 else 7
    with open(out, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["ts", "open", "high", "low", "close", "volume"])
        w.writerows(make(n, seed))
    return 0


if __name__ == "__main__":
    sys.exit(main())
