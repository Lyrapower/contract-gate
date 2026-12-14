#!/usr/bin/env python3
"""Writes examples/*.jsonl. Numbers in the README and tests are worked out by hand from these shapes."""
import json, os, sys

def write(path, rows):
    with open(path, "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r) + "\n")

def main(outdir):
    os.makedirs(outdir, exist_ok=True)
    # steady: 20 tasks x 10 runs, all succeed
    write(os.path.join(outdir, "steady.jsonl"),
          [{"task": "t%02d" % t, "run": r, "ok": True} for t in range(20) for r in range(10)])
    # one_slip: 20 tasks x 10 runs, every task fails exactly once (run index = task % 10)
    write(os.path.join(outdir, "one_slip.jsonl"),
          [{"task": "t%02d" % t, "run": r, "ok": r != t % 10} for t in range(20) for r in range(10)])
    # infra: like steady but task t00 run 3 is an infra failure (counts as a failure)
    rows = [{"task": "t%02d" % t, "run": r, "ok": True} for t in range(20) for r in range(10)]
    rows[3] = {"task": "t00", "run": 3, "ok": False, "infra": True}
    write(os.path.join(outdir, "infra.jsonl"), rows)
    # dropped: task t05 lost runs 4 and 7 (the failures were filtered out)
    rows = [{"task": "t%02d" % t, "run": r, "ok": True} for t in range(20) for r in range(10)
            if not (t == 5 and r in (4, 7))]
    write(os.path.join(outdir, "dropped.jsonl"), rows)
    # short: one task only has 3 runs
    rows = [{"task": "t%02d" % t, "run": r, "ok": True} for t in range(5) for r in range(10)]
    rows += [{"task": "t99", "run": r, "ok": True} for r in range(3)]
    write(os.path.join(outdir, "short.jsonl"), rows)

if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else os.path.join(os.path.dirname(os.path.abspath(__file__)), "examples"))
