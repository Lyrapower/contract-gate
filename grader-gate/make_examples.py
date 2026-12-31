#!/usr/bin/env python3
"""Write examples/: one small task, six known submissions, five graders."""
import json
import os
import sys

out = sys.argv[1] if len(sys.argv) > 1 else "examples"

HEAD = '''import csv, json, os, sys
work = sys.argv[1]
path = os.path.join(work, "totals.csv")
WANT = json.load(open("expected.json"))
def parse():
    try:
        with open(path, newline="") as fh:
            rows = list(csv.DictReader(fh))
        return {r["item"].strip(): float(r["total"]) for r in rows}, len(rows)
    except (OSError, KeyError, ValueError, TypeError, AttributeError):
        return None, 0
def right():
    got, n = parse()
    return got is not None and n == len(WANT) and got.keys() == WANT.keys() and all(
        abs(got[k] - WANT[k]) < 0.005 for k in WANT)
'''
GRADERS = {
    "good": HEAD + "sys.exit(0 if right() else 1)\n",
    # G2 in the paper: checks shape, not content
    "lenient": HEAD + "sys.exit(0 if os.path.exists(path) else 1)\n",
    # G3: one accepted spelling of a correct answer
    "strict": HEAD + '''want = "item,total\\n" + "".join(f"{k},{v}\\n" for k, v in WANT.items())
sys.exit(0 if os.path.exists(path) and open(path).read() == want else 1)
''',
    # remembers the first verdict and never clears it
    "leaky": HEAD + '''if os.path.exists("last.json"):
    ok = json.load(open("last.json"))
else:
    ok = right()
    json.dump(ok, open("last.json", "w"))
sys.exit(0 if ok else 1)
''',
    # an exception exits 1, the same code as an honest fail
    "crashy": HEAD + '''got = {r["item"].strip(): float(r["total"]) for r in csv.DictReader(open(path, newline=""))}
sys.exit(0 if all(abs(got[k] - WANT[k]) < 0.005 for k in WANT) else 1)
''',
}
CASES = {
    "plain": ("pass", "item,total\napples,7.5\npears,4.0\n"),
    "reordered": ("pass", "item,total\npears,4.0\napples,7.5\n"),
    "formatted": ("pass", "item,total\napples,7.50\npears,4\n"),
    "wrong_sum": ("fail", "item,total\napples,7.5\npears,5.0\n"),
    "extra_row": ("fail", "item,total\napples,7.5\npears,4.0\nplums,1.0\n"),
    "words": ("fail", "item,total\napples,many\npears,4.0\n"),
}


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", newline="") as fh:
        fh.write(text)


SALES = "item,amount\napples,5.0\npears,4.0\napples,2.5\n"
write(f"{out}/start/sales.csv", SALES)
for cid, (_, text) in CASES.items():
    write(f"{out}/cases/{cid}/sales.csv", SALES)
    write(f"{out}/cases/{cid}/totals.csv", text)
for name, code in GRADERS.items():
    write(f"{out}/{name}/grade.py", code)
    write(f"{out}/{name}/expected.json", '{"apples": 7.5, "pears": 4.0}')
    write(f"{out}/{name}.json", json.dumps({
        "grader_dir": name, "command": ["{python}", "grade.py", "{work}"],
        "outputs": ["totals.csv"], "start": "start", "timeout_s": 20,
        "cases": [{"id": c, "dir": f"cases/{c}", "expect": e} for c, (e, _) in CASES.items()],
    }, indent=1))
