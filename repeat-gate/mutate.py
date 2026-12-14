#!/usr/bin/env python3
"""Mutation check: each mutant of repeat_gate.py must make test_repeat_gate.py exit non-zero.
Exit 0 only if every mutant is caught and the unmutated copy passes."""
import os, shutil, subprocess, sys, tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = open(os.path.join(HERE, "repeat_gate.py"), encoding="utf-8").read()
MUTANTS = [
    ("pass^k uses c-1", "math.comb(c, k) / math.comb(n, k)", "math.comb(max(c - 1, 0), k) / math.comb(n, k)"),
    ("pass^k = pass1**k", "    return math.comb(c, k) / math.comb(n, k)", "    return (c / n) ** k"),
    ("pass@k wrong", "1.0 - math.comb(n - c, k)", "1.0 - math.comb(n - c + 1, k)"),
    ("threshold <=", 'if out["mean_pass_hat_k"] < min_hat:', 'if out["mean_pass_hat_k"] < min_hat - 0.5:'),
    ("lower ignored", "        if lo < min_lower:", "        if lo < min_lower - 1:"),
    ("short not unverifiable", "        if n < k:", "        if n < k - 100:"),
    ("unverifiable exit 0", "        return out, 3", "        return out, 0"),
    ("gap allowed", "if base not in (0, 1) or ids != list(range(base, base + len(ids))):", "if base not in (0, 1):"),
    ("base any", "if base not in (0, 1) or", "if base < 0 or"),
    ("duplicates allowed", "        if r[\"run\"] in runs:", "        if False:"),
    ("ok any type", 'if not isinstance(r["ok"], bool):', 'if r["ok"] is None:'),
    ("run bool accepted", 'if isinstance(r["run"], bool) or not', 'if not'),
    ("infra+ok allowed", 'if r.get("infra") and r["ok"]:', 'if False:'),
    ("infra not counted", 'infra = sum(1 for r in runs.values() if r.get("infra"))', 'infra = 0'),
    ("flaky wrong", '"flaky": 0 < c < n', '"flaky": c < n'),
    ("expect-runs ignored", "            if len(tasks[task]) != expect_runs:", "            if len(tasks[task]) > expect_runs:"),
    ("missing tasks ok", "        if missing:", "        if False:"),
    ("extra tasks ok", "        if extra:", "        if False:"),
    ("empty input ok", "    if not rows:\n        raise BadInput", "    if False:\n        raise BadInput"),
    ("k range", 'if a.k < 1:', 'if a.k < 0:'),
    ("threshold range", "not 0.0 <= v <= 1.0", "not 0.0 <= v <= 2.0"),
    ("bad input exit 1", "        return 2\n    out, code", "        return 1\n    out, code"),
    ("bootstrap upper", "    return means[idx]", "    return means[-1]"),
    ("mean over wrong denom", 'out["mean_pass_hat_k"] = sum(hats) / len(hats)', 'out["mean_pass_hat_k"] = sum(hats) / (len(hats) + 1)'),
]

def run_tests(src):
    d = tempfile.mkdtemp(prefix="rg_mut_")
    try:
        for name in ("test_repeat_gate.py", "make_examples.py"):
            shutil.copy(os.path.join(HERE, name), d)
        with open(os.path.join(d, "repeat_gate.py"), "w", encoding="utf-8") as f:
            f.write(src)
        p = subprocess.run([sys.executable, "-B", os.path.join(d, "test_repeat_gate.py")],
                           capture_output=True, text=True, timeout=300)
        return p.returncode
    finally:
        shutil.rmtree(d, ignore_errors=True)

def main():
    if run_tests(SRC) != 0:
        print("baseline tests fail"); return 2
    survived = 0
    for name, old, new in MUTANTS:
        if SRC.count(old) != 1:
            print("BAD MUTANT (pattern count %d): %s" % (SRC.count(old), name)); return 2
        code = run_tests(SRC.replace(old, new))
        caught = code != 0
        survived += not caught
        print("%-24s %s" % (name, "caught" if caught else "SURVIVED"))
    print("%d/%d caught" % (len(MUTANTS) - survived, len(MUTANTS)))
    return 0 if survived == 0 else 1

if __name__ == "__main__":
    sys.exit(main())
