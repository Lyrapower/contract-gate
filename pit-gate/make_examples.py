#!/usr/bin/env python3
"""Write the small worked example into examples/. Expected results are written out by hand in README and tests."""
import json, os, sys

VINTAGES = """symbol,field,period_end,value,published_at
AAA,revenue,2026-03-31,100.0,2026-05-05T21:05:00Z
AAA,revenue,2026-03-31,98.0,2026-08-04T21:00:00Z
AAA,revenue,2026-06-30,110.0,2026-08-04T21:00:00Z
BBB,revenue,2026-03-31,50.0,2026-04-28T20:10:00Z
BBB,revenue,2026-06-30,55.0,2026-07-28T20:10:00Z
CCC,revenue,2026-03-31,20.0,2026-06-12T12:00:00Z
"""

def u(i, sym, pe, ts, v):
    return {"id": i, "symbol": sym, "field": "revenue", "period_end": pe, "decision_ts": ts, "value": v}

APR, MAY, JUN, JUL, AUG = ("2026-04-30T20:00:00Z", "2026-05-29T20:00:00Z", "2026-06-30T20:00:00Z",
                           "2026-07-31T20:00:00Z", "2026-08-31T20:00:00Z")
Q1, Q2 = "2026-03-31", "2026-06-30"

PIT = [u("p1", "AAA", Q1, MAY, 100.0), u("p2", "AAA", Q1, JUN, 100.0), u("p3", "AAA", Q1, JUL, 100.0),
       u("p4", "BBB", Q1, APR, 50.0), u("p5", "BBB", Q1, MAY, 50.0), u("p6", "BBB", Q1, JUN, 50.0),
       u("p7", "BBB", Q2, JUL, 55.0), u("p8", "CCC", Q1, JUN, 20.0), u("p9", "AAA", Q2, AUG, 110.0)]

# "period_end + 30 days" availability and today's (restated) database values
NAIVE = [u("n1", "AAA", Q1, APR, 98.0), u("n2", "AAA", Q1, MAY, 98.0), u("n3", "AAA", Q1, JUN, 98.0),
         u("n4", "AAA", Q1, JUL, 98.0), u("n5", "BBB", Q1, APR, 50.0), u("n6", "CCC", Q1, APR, 20.0),
         u("n7", "CCC", Q1, MAY, 20.0), u("n8", "CCC", Q1, JUN, 20.0), u("n9", "AAA", Q2, JUL, 110.0),
         u("n10", "BBB", Q2, JUL, 55.0), u("n11", "DDD", Q1, MAY, 10.0), u("n12", "BBB", Q1, MAY, 51.0)]

STALE = [u("s1", "BBB", Q1, JUL, 50.0), u("s2", "BBB", Q2, JUL, 55.0)]
UNKNOWN = [u("x1", "DDD", Q1, MAY, 10.0), u("x2", "BBB", Q1, MAY, 50.0)]


def main(out):
    os.makedirs(out, exist_ok=True)
    with open(os.path.join(out, "vintages.csv"), "w", newline="") as f:
        f.write(VINTAGES)
    for name, rows in (("pit", PIT), ("naive", NAIVE), ("stale", STALE), ("unknown", UNKNOWN)):
        with open(os.path.join(out, name + ".jsonl"), "w") as f:
            for r in rows:
                f.write(json.dumps(r) + "\n")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else os.path.join(os.path.dirname(os.path.abspath(__file__)), "examples"))
