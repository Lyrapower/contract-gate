#!/usr/bin/env python3
"""Write deterministic example data to examples/ (or the dir given as argv[1])."""
import csv, datetime as dt, os, random, sys

START, END = dt.date(2024, 1, 1), dt.date(2025, 12, 31)
SPLIT_DAY = dt.date(2025, 1, 15)     # SPLT does a 2-for-1
DEAD_LAST = dt.date(2025, 6, 30)     # DEAD's last trading day and last day as member
NEW_JOIN = dt.date(2025, 3, 3)       # NEW joins the index (listed since START)
SYMS = ["AAA", "BBB", "CCC", "DEAD", "NEW", "SPLT"]


def weekdays(a, b):
    d = a
    while d <= b:
        if d.weekday() < 5:
            yield d
        d += dt.timedelta(days=1)


def rebalance_dates():
    seen, out = set(), []
    for d in weekdays(START, END):
        if (d.year, d.month) not in seen:
            seen.add((d.year, d.month)); out.append(d)
    return out


def members(d):
    m = {"AAA", "BBB", "CCC", "SPLT"}
    if d <= DEAD_LAST:
        m.add("DEAD")
    if d >= NEW_JOIN:
        m.add("NEW")
    return m


def write(path, header, rows):
    with open(path, "w", newline="") as f:
        w = csv.writer(f); w.writerow(header); w.writerows(rows)


def main(out):
    os.makedirs(out, exist_ok=True)
    rng = random.Random(7)
    adj, raw = [], []
    for s in SYMS:
        c = 100.0
        for d in weekdays(START, END):
            if s == "DEAD" and d > DEAD_LAST:
                break
            if d != START:
                c *= 1.0 + (0.0 if (s == "SPLT" and d == SPLIT_DAY) else rng.uniform(-0.03, 0.03))
            adj.append([d.isoformat(), s, f"{c:.6f}"])
            r = c * 2.0 if (s == "SPLT" and d < SPLIT_DAY) else c
            raw.append([d.isoformat(), s, f"{r:.6f}"])
    write(os.path.join(out, "prices_adj.csv"), ["date", "symbol", "close"], adj)
    write(os.path.join(out, "prices_raw.csv"), ["date", "symbol", "close"], raw)
    write(os.path.join(out, "splits.csv"), ["date", "symbol", "ratio"], [[SPLIT_DAY.isoformat(), "SPLT", "2"]])
    write(os.path.join(out, "membership.csv"), ["symbol", "start", "end"],
          [["AAA", START.isoformat(), ""], ["BBB", START.isoformat(), ""], ["CCC", START.isoformat(), ""],
           ["SPLT", START.isoformat(), ""], ["DEAD", START.isoformat(), DEAD_LAST.isoformat()],
           ["NEW", NEW_JOIN.isoformat(), ""]])
    rb = rebalance_dates()
    write(os.path.join(out, "universe_pit.csv"), ["date", "symbol"],
          [[d.isoformat(), s] for d in rb for s in sorted(members(d))])
    alive_at_end = sorted(members(END))   # survivor-only: today's members, all history
    write(os.path.join(out, "universe_survivor.csv"), ["date", "symbol"],
          [[d.isoformat(), s] for d in rb for s in alive_at_end])
    # keeps holding DEAD after delisting (membership file not updated either)
    write(os.path.join(out, "universe_zombie.csv"), ["date", "symbol"],
          [[d.isoformat(), s] for d in rb for s in sorted(members(d) | {"DEAD"})])


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else os.path.join(os.path.dirname(os.path.abspath(__file__)), "examples"))
