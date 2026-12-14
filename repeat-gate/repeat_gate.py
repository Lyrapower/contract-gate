#!/usr/bin/env python3
"""repeat-gate v1.0 - does an agent pass the same task every time, not just once?

Input: JSONL, one row per run: {"task": str, "run": int, "ok": bool}
Optional per row: "infra": bool (run broke for infrastructure reasons; still counts as a failure).

For each task with n runs and c successes it computes the unbiased estimators
  pass@1  = c / n
  pass^k  = C(c,k) / C(n,k)        (all k of k fresh runs succeed)
  pass@k  = 1 - C(n-c,k) / C(n,k)  (at least one of k succeeds)
and averages over tasks. The gate passes only if mean pass^k >= --min-pass-hat-k
(and, if given, the bootstrap lower bound over tasks >= --min-lower).

Exit codes: 0 pass, 1 fail, 2 bad input (nothing is judged), 3 unverifiable
(some task has fewer than k runs; never counted as a pass).
Standard library only.
"""
import argparse
import json
import math
import random
import sys

VERSION = "1.0"


class BadInput(Exception):
    pass


def load_rows(path):
    rows = []
    try:
        fh = sys.stdin if path == "-" else open(path, encoding="utf-8")
    except OSError as e:
        raise BadInput("cannot open %s: %s" % (path, e))
    with fh:
        for lineno, line in enumerate(fh, 1):
            if not line.strip():
                continue
            try:
                r = json.loads(line)
            except json.JSONDecodeError as e:
                raise BadInput("line %d: not JSON (%s)" % (lineno, e.msg))
            if not isinstance(r, dict):
                raise BadInput("line %d: row must be an object" % lineno)
            for key in ("task", "run", "ok"):
                if key not in r:
                    raise BadInput("line %d: missing field %r" % (lineno, key))
            if not isinstance(r["task"], str) or not r["task"]:
                raise BadInput("line %d: task must be a non-empty string" % lineno)
            if isinstance(r["run"], bool) or not isinstance(r["run"], int) or r["run"] < 0:
                raise BadInput("line %d: run must be an integer >= 0" % lineno)
            if not isinstance(r["ok"], bool):
                raise BadInput("line %d: ok must be true or false" % lineno)
            if "infra" in r and not isinstance(r["infra"], bool):
                raise BadInput("line %d: infra must be true or false" % lineno)
            if r.get("infra") and r["ok"]:
                raise BadInput("line %d: a run cannot be both ok and infra" % lineno)
            rows.append((lineno, r))
    if not rows:
        raise BadInput("no runs in input")
    return rows


def group(rows):
    tasks = {}
    for lineno, r in rows:
        runs = tasks.setdefault(r["task"], {})
        if r["run"] in runs:
            raise BadInput("line %d: duplicate run %d for task %r" % (lineno, r["run"], r["task"]))
        runs[r["run"]] = r
    for task, runs in tasks.items():
        ids = sorted(runs)
        base = ids[0]
        if base not in (0, 1) or ids != list(range(base, base + len(ids))):
            raise BadInput("task %r: run ids must be contiguous from 0 or 1 (got %s); "
                           "dropped runs cannot be told apart from failures" % (task, ids))
    return tasks


def check_coverage(tasks, expect_runs, task_list):
    if expect_runs is not None:
        if expect_runs < 1:
            raise BadInput("--expect-runs must be >= 1")
        for task in sorted(tasks):
            if len(tasks[task]) != expect_runs:
                raise BadInput("task %r has %d runs, expected %d" % (task, len(tasks[task]), expect_runs))
    if task_list is not None:
        try:
            with open(task_list, encoding="utf-8") as f:
                want = [ln.strip() for ln in f if ln.strip()]
        except OSError as e:
            raise BadInput("cannot open task list: %s" % e)
        if not want:
            raise BadInput("task list is empty")
        if len(set(want)) != len(want):
            raise BadInput("task list has duplicate ids")
        missing = sorted(set(want) - set(tasks))
        extra = sorted(set(tasks) - set(want))
        if missing:
            raise BadInput("tasks with no runs: %s" % ", ".join(missing[:10]))
        if extra:
            raise BadInput("tasks not in the task list: %s" % ", ".join(extra[:10]))


def pass_hat_k(n, c, k):
    return math.comb(c, k) / math.comb(n, k)


def pass_at_k(n, c, k):
    return 1.0 - math.comb(n - c, k) / math.comb(n, k)


def bootstrap_lower(values, iters, alpha, seed):
    rng = random.Random(seed)
    m = len(values)
    means = []
    for _ in range(iters):
        s = 0.0
        for _ in range(m):
            s += values[rng.randrange(m)]
        means.append(s / m)
    means.sort()
    idx = max(0, int(math.floor(alpha * iters)) - 1)
    return means[idx]


def evaluate(tasks, k, min_hat, min_lower, iters, seed):
    per = []
    short = []
    for task in sorted(tasks):
        runs = tasks[task]
        n = len(runs)
        c = sum(1 for r in runs.values() if r["ok"])
        infra = sum(1 for r in runs.values() if r.get("infra"))
        entry = {"task": task, "n": n, "c": c, "infra_failures": infra,
                 "pass_at_1": c / n, "flaky": 0 < c < n}
        if n < k:
            short.append(task)
        else:
            entry["pass_hat_k"] = pass_hat_k(n, c, k)
            entry["pass_at_k"] = pass_at_k(n, c, k)
        per.append(entry)
    out = {"version": VERSION, "k": k, "tasks": len(per), "per_task": per,
           "flaky_tasks": [e["task"] for e in per if e["flaky"]],
           "infra_failures": sum(e["infra_failures"] for e in per),
           "min_pass_hat_k": min_hat, "min_lower": min_lower}
    out["mean_pass_at_1"] = sum(e["pass_at_1"] for e in per) / len(per)
    if short:
        out["verdict"] = "UNVERIFIABLE"
        out["reasons"] = ["task %r has %d runs, fewer than k=%d" % (t, len(tasks[t]), k)
                          for t in short]
        return out, 3
    hats = [e["pass_hat_k"] for e in per]
    out["mean_pass_hat_k"] = sum(hats) / len(hats)
    out["mean_pass_at_k"] = sum(e["pass_at_k"] for e in per) / len(per)
    out["naive_pass_at_1_pow_k"] = out["mean_pass_at_1"] ** k
    reasons = []
    if out["mean_pass_hat_k"] < min_hat:
        reasons.append("mean pass^%d %.4f < %.4f" % (k, out["mean_pass_hat_k"], min_hat))
    if min_lower is not None:
        lo = bootstrap_lower(hats, iters, 0.05, seed)
        out["bootstrap_lower_95"] = lo
        if lo < min_lower:
            reasons.append("bootstrap 95%% lower bound of pass^%d %.4f < %.4f" % (k, lo, min_lower))
    out["reasons"] = reasons
    out["verdict"] = "FAIL" if reasons else "PASS"
    return out, (1 if reasons else 0)


def main(argv=None):
    ap = argparse.ArgumentParser(description="repeat-gate: consistency (pass^k) gate for agent eval runs")
    ap.add_argument("runs", help="JSONL file of runs, or - for stdin")
    ap.add_argument("--k", type=int, required=True, help="runs that must all succeed")
    ap.add_argument("--min-pass-hat-k", type=float, required=True)
    ap.add_argument("--min-lower", type=float, default=None,
                    help="also require the bootstrap 95%% lower bound over tasks to reach this")
    ap.add_argument("--bootstrap", type=int, default=2000)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--expect-runs", type=int, default=None,
                    help="every task must have exactly this many runs (catches runs cut off at the end)")
    ap.add_argument("--task-list", default=None,
                    help="file with one expected task id per line; missing or extra tasks are bad input")
    ap.add_argument("--json", action="store_true")
    try:
        a = ap.parse_args(argv)
    except SystemExit as e:
        return 2 if e.code else 0
    try:
        if a.k < 1:
            raise BadInput("--k must be >= 1")
        for name, v in (("--min-pass-hat-k", a.min_pass_hat_k), ("--min-lower", a.min_lower)):
            if v is not None and (math.isnan(v) or not 0.0 <= v <= 1.0):
                raise BadInput("%s must be in [0, 1]" % name)
        if a.bootstrap < 100:
            raise BadInput("--bootstrap must be >= 100")
        tasks = group(load_rows(a.runs))
        check_coverage(tasks, a.expect_runs, a.task_list)
    except BadInput as e:
        if a.json:
            print(json.dumps({"version": VERSION, "verdict": "BAD_INPUT", "reasons": [str(e)]}))
        else:
            print("repeat-gate: BAD INPUT: %s" % e, file=sys.stderr)
        return 2
    out, code = evaluate(tasks, a.k, a.min_pass_hat_k, a.min_lower, a.bootstrap, a.seed)
    if a.json:
        print(json.dumps(out, indent=1, sort_keys=True))
    else:
        print("repeat-gate %s: %s  (%d tasks, k=%d)" % (VERSION, out["verdict"], out["tasks"], a.k))
        print("  mean pass@1 %.4f" % out["mean_pass_at_1"])
        if "mean_pass_hat_k" in out:
            print("  mean pass^%d %.4f   (pass@1^%d would say %.4f)"
                  % (a.k, out["mean_pass_hat_k"], a.k, out["naive_pass_at_1_pow_k"]))
            print("  mean pass@%d %.4f" % (a.k, out["mean_pass_at_k"]))
        if "bootstrap_lower_95" in out:
            print("  bootstrap 95%% lower pass^%d %.4f" % (a.k, out["bootstrap_lower_95"]))
        print("  flaky tasks: %d   infra failures: %d" % (len(out["flaky_tasks"]), out["infra_failures"]))
        for r in out["reasons"]:
            print("  - " + r)
    return code


if __name__ == "__main__":
    sys.exit(main())
