#!/usr/bin/env python3
"""paired-gate v1.1 - is the new agent/model really better (or not worse) than the old one?

Compares a baseline and a candidate run on the SAME tasks, paired per task.
Input: two JSONL files, one line per run: {"task": str, "run": int, "ok": bool}
Per task score = fraction of runs ok. d_i = cand_i - base_i.
  - CI: paired bootstrap over tasks (seeded), percentile interval on mean d.
  - p-value: exact sign-flip permutation test on d_i (exact when <=20 nonzero d_i,
    seeded Monte Carlo otherwise). With one run per task this equals exact McNemar.
Claims:
  --claim better       PASS iff CI low > --margin (default 0) AND p <= 1 - level
  --claim noninferior  PASS iff CI low > -margin (margin > 0 required)
Exit: 0 pass, 1 fail, 2 bad input, 3 too few tasks to judge (never a pass).
Zero dependencies, Python 3.9+.
"""
import argparse, json, math, random, sys

VERSION = "1.1"

class BadInput(Exception):
    pass

def _no_dupes(pairs):
    out = {}
    for k, v in pairs:
        if k in out:
            raise BadInput(f"duplicate key {k!r}")
        out[k] = v
    return out

def load_runs(path, label):
    tasks = {}
    try:
        fh = open(path, encoding="utf-8")
    except OSError as e:
        raise BadInput(f"{label}: cannot open {path}: {e.strerror}")
    with fh:
        for ln, line in enumerate(fh, 1):
            if not line.strip():
                continue
            try:
                row = json.loads(line, object_pairs_hook=_no_dupes)
            except json.JSONDecodeError:
                raise BadInput(f"{label}:{ln}: not JSON")
            except BadInput as e:
                raise BadInput(f"{label}:{ln}: {e}")
            if not isinstance(row, dict):
                raise BadInput(f"{label}:{ln}: not an object")
            t, r, ok = row.get("task"), row.get("run"), row.get("ok")
            if not isinstance(t, str) or not t:
                raise BadInput(f"{label}:{ln}: task must be a non-empty string")
            if isinstance(r, bool) or not isinstance(r, int) or r < 0:
                raise BadInput(f"{label}:{ln}: run must be an integer >= 0")
            if not isinstance(ok, bool):
                raise BadInput(f"{label}:{ln}: ok must be true/false")
            runs = tasks.setdefault(t, {})
            if r in runs:
                raise BadInput(f"{label}:{ln}: duplicate run {r} for task {t}")
            runs[r] = ok
    if not tasks:
        raise BadInput(f"{label}: no runs")
    for t, runs in tasks.items():
        ids = sorted(runs)
        start = ids[0]
        if start not in (0, 1) or ids != list(range(start, start + len(ids))):
            raise BadInput(f"{label}: task {t} run ids not contiguous from 0 or 1: {ids}")
    return tasks

def scores(tasks, label, expect_runs):
    out = {}
    for t, runs in tasks.items():
        if expect_runs is not None and len(runs) != expect_runs:
            raise BadInput(f"{label}: task {t} has {len(runs)} runs, expected {expect_runs}")
        out[t] = sum(runs.values()) / len(runs)
    return out

def sign_flip_p(d, mc, seed):
    """Two-sided p = P(|sum of random sign flips| >= |observed sum|)."""
    nz = [x for x in d if x != 0]
    obs = abs(sum(nz))
    eps = 1e-12
    if not nz:
        return 1.0, "exact"
    n = len(nz)
    if n <= 20:
        hit = 0
        for mask in range(1 << n):
            s = 0.0
            for i, x in enumerate(nz):
                s += -x if (mask >> i) & 1 else x
            if abs(s) >= obs - eps:
                hit += 1
        return hit / (1 << n), "exact"
    rng = random.Random(seed + 1)
    hit = 0
    for _ in range(mc):
        s = sum(x if rng.random() < 0.5 else -x for x in nz)
        if abs(s) >= obs - eps:
            hit += 1
    return (hit + 1) / (mc + 1), "monte_carlo"

def bootstrap_ci(d, level, b, seed):
    rng = random.Random(seed)
    n = len(d)
    means = []
    for _ in range(b):
        s = 0.0
        for _ in range(n):
            s += d[rng.randrange(n)]
        means.append(s / n)
    means.sort()
    alpha = (1 - level) / 2
    lo = means[int(math.floor(alpha * (b - 1)))]
    hi = means[int(math.ceil((1 - alpha) * (b - 1)))]
    return lo, hi

def wilson(k, n, z=1.959963984540054):
    if n == 0:
        return (0.0, 1.0)
    p = k / n
    den = 1 + z * z / n
    c = (p + z * z / (2 * n)) / den
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / den
    return (c - h, c + h)

def judge(base, cand, *, claim, margin, level, b, mc, seed, min_tasks,
          expect_runs=None, task_list=None):
    sb = scores(base, "base", expect_runs)
    sc = scores(cand, "cand", expect_runs)
    if task_list is not None:
        want = set(task_list)
        for label, s in (("base", sb), ("cand", sc)):
            miss, extra = sorted(want - set(s)), sorted(set(s) - want)
            if miss:
                raise BadInput(f"{label}: missing tasks from --task-list: {miss[:5]}")
            if extra:
                raise BadInput(f"{label}: tasks not in --task-list: {extra[:5]}")
    only_b, only_c = sorted(set(sb) - set(sc)), sorted(set(sc) - set(sb))
    if only_b or only_c:
        raise BadInput(f"task sets differ: only in base {only_b[:5]}, only in cand {only_c[:5]}")
    names = sorted(sb)
    d = [sc[t] - sb[t] for t in names]
    n = len(names)
    rb, rc = {len(v) for v in base.values()}, {len(v) for v in cand.values()}
    res = {
        "version": VERSION, "claim": claim, "margin": margin, "level": level,
        "n_tasks": n, "runs_base": sorted(rb), "runs_cand": sorted(rc),
        "base_mean": sum(sb.values()) / n, "cand_mean": sum(sc.values()) / n,
        "diff": sum(d) / n,
        "wins": sum(1 for x in d if x > 0), "losses": sum(1 for x in d if x < 0),
        "ties": sum(1 for x in d if x == 0),
    }
    if rb == {1} and rc == {1}:
        kb = sum(1 for t in names if sb[t] == 1.0)
        kc = sum(1 for t in names if sc[t] == 1.0)
        res["unpaired_wilson"] = {"base": wilson(kb, n), "cand": wilson(kc, n)}
        wb, wc = res["unpaired_wilson"]["base"], res["unpaired_wilson"]["cand"]
        res["unpaired_wilson"]["overlap"] = not (wb[1] < wc[0] or wc[1] < wb[0])
    if n < min_tasks:
        res["verdict"] = "UNVERIFIABLE"
        res["reasons"] = [f"only {n} paired tasks, need >= {min_tasks}"]
        return res, 3
    p, method = sign_flip_p(d, mc, seed)
    lo, hi = bootstrap_ci(d, level, b, seed)
    res.update({"p_value": p, "p_method": method, "ci": [lo, hi]})
    bar = margin if claim == "better" else -margin
    reasons = []
    if not lo > bar:
        reasons.append(f"CI low {lo:.4f} <= {bar:.4f} ({claim})")
    # v1.1: with few non-tied tasks the percentile bootstrap is too narrow (4 wins, 0 losses
    # clears 0 at p = 0.125), so "better" also needs the exact paired test
    if claim == "better" and p > 1 - level + 1e-12:
        reasons.append(f"p {p:.4f} > {1 - level:.4f} (paired sign-flip test)")
    if not reasons:
        res["verdict"], res["reasons"] = "PASS", []
        return res, 0
    res["verdict"], res["reasons"] = "FAIL", reasons
    return res, 1

def main(argv=None):
    ap = argparse.ArgumentParser(description="paired comparison gate for agent evals")
    ap.add_argument("--base", required=True)
    ap.add_argument("--cand", required=True)
    ap.add_argument("--claim", choices=["better", "noninferior"], default="better")
    ap.add_argument("--margin", type=float, default=0.0)
    ap.add_argument("--level", type=float, default=0.95)
    ap.add_argument("--bootstrap", type=int, default=5000)
    ap.add_argument("--mc", type=int, default=20000)
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--min-tasks", type=int, default=10)
    ap.add_argument("--expect-runs", type=int)
    ap.add_argument("--task-list")
    ap.add_argument("--json", action="store_true")
    try:
        a = ap.parse_args(argv)
    except SystemExit as e:
        return 2 if e.code else 0
    try:
        if not (0.5 < a.level < 1):
            raise BadInput("--level must be in (0.5, 1)")
        if not (math.isfinite(a.margin) and 0 <= a.margin < 1):
            raise BadInput("--margin must be in [0, 1)")
        if a.claim == "noninferior" and a.margin <= 0:
            raise BadInput("--claim noninferior needs --margin > 0")
        if a.bootstrap < 1000 or a.mc < 1000:
            raise BadInput("--bootstrap and --mc must be >= 1000")
        if a.min_tasks < 1:
            raise BadInput("--min-tasks must be >= 1")
        if a.expect_runs is not None and a.expect_runs < 1:
            raise BadInput("--expect-runs must be >= 1")
        tl = None
        if a.task_list:
            try:
                with open(a.task_list, encoding="utf-8") as fh:
                    tl = [x.strip() for x in fh if x.strip()]
            except OSError as e:
                raise BadInput(f"cannot open task list: {e.strerror}")
            if not tl or len(set(tl)) != len(tl):
                raise BadInput("task list empty or has duplicates")
        base = load_runs(a.base, "base")
        cand = load_runs(a.cand, "cand")
        res, code = judge(base, cand, claim=a.claim, margin=a.margin, level=a.level,
                          b=a.bootstrap, mc=a.mc, seed=a.seed, min_tasks=a.min_tasks,
                          expect_runs=a.expect_runs, task_list=tl)
    except BadInput as e:
        if a.json:
            print(json.dumps({"version": VERSION, "verdict": "BAD_INPUT", "reasons": [str(e)]}))
        else:
            print(f"BAD_INPUT: {e}", file=sys.stderr)
        return 2
    if a.json:
        print(json.dumps(res, sort_keys=True))
    else:
        print(f"{res['verdict']}  tasks={res['n_tasks']} base={res['base_mean']:.3f} "
              f"cand={res['cand_mean']:.3f} diff={res['diff']:+.3f} "
              f"W/L/T={res['wins']}/{res['losses']}/{res['ties']}")
        if "ci" in res:
            print(f"  {int(res['level']*100)}% CI [{res['ci'][0]:+.4f}, {res['ci'][1]:+.4f}]  "
                  f"p={res['p_value']:.4g} ({res['p_method']})")
        for r in res["reasons"]:
            print("  " + r)
    return code

if __name__ == "__main__":
    sys.exit(main())
