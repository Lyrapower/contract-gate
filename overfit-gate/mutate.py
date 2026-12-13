#!/usr/bin/env python3
"""Mutation check: each mutant of overfit_gate.py must make the tests fail."""
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = open(os.path.join(HERE, "overfit_gate.py")).read()

MUTANTS = [
    ("kurt-1 -> kurt-3", "(kurt - 1.0) / 4.0", "(kurt - 3.0) / 4.0"),
    ("sqrt(t-1) -> sqrt(t)", "math.sqrt(t - 1) / math.sqrt(var)", "math.sqrt(t) / math.sqrt(var)"),
    ("skew sign", "1.0 - skew * sr", "1.0 + skew * sr"),
    ("drop gamma weight", "(1.0 - EULER_GAMMA) * a + EULER_GAMMA * b", "a"),
    ("1/(N e) -> 1/N", "1.0 / (n_trials * math.e)", "1.0 / n_trials"),
    ("sr_var not sqrt", "math.sqrt(sr_var) * (", "sr_var * ("),
    ("rank N+1 -> N", "w = rank / (n_trials + 1.0)", "w = rank / (n_trials + 2.0)"),
    ("overfit <= -> >=", "if lam <= 0:", "if lam >= 0:"),
    ("IS winner = min", "best = max(range(n_trials), key=lambda k: (is_perf[k], -k))",
     "best = min(range(n_trials), key=lambda k: (is_perf[k], -k))"),
    ("OOS = IS", "_perf(half_n, total[k][0] - a, total[k][1] - q, metric)",
     "_perf(half_n, a, q, metric)"),
    ("dsr uses 0", "dsr = psr(sr, sr0, t, sk, ku)", "dsr = psr(sr, 0.0, t, sk, ku)"),
    ("ignore --n-trials", "    if n_trials is None:\n        n_trials = n_cols\n",
     "    n_trials = n_cols\n"),
    ("pbo gate off", "    if pb[\"pbo\"] > pbo_max:", "    if pb[\"pbo\"] > 2:"),
    ("dsr gate off", "    if dsr < dsr_min:", "    if dsr < -1:"),
    ("allow nan", "            if not math.isfinite(v):", "            if False:"),
    ("allow ragged", "        if len(r) != len(header):", "        if False:"),
    ("allow odd splits", "    if s < 2 or s % 2:", "    if s < 2:"),
    ("allow -100%", "            if v <= -1.0:", "            if v < -1e9:"),
    ("allow dup names", "    if len(set(header)) != len(header):", "    if False:"),
    ("bad input exit 1", "        return 2\n", "        return 1\n"),
    ("fail exits 0", "    return 0 if r[\"pass\"] else 1", "    return 0"),
    ("sample var ddof", "/ (n_cols - 1)", "/ (n_cols + 5)"),
]


def main():
    survived = []
    for name, old, new in MUTANTS:
        if SRC.count(old) != 1:
            print(f"BAD MUTANT {name}: pattern count {SRC.count(old)}")
            return 2
        d = tempfile.mkdtemp()
        try:
            for f in ("test_overfit_gate.py", "make_examples.py"):
                shutil.copy(os.path.join(HERE, f), d)
            with open(os.path.join(d, "overfit_gate.py"), "w") as f:
                f.write(SRC.replace(old, new))
            p = subprocess.run([sys.executable, "-B", "test_overfit_gate.py"],
                               cwd=d, capture_output=True, text=True)
            status = "killed" if p.returncode != 0 else "SURVIVED"
            if p.returncode == 0:
                survived.append(name)
            print(f"{status:9} {name}")
        finally:
            shutil.rmtree(d)
    print(f"{len(MUTANTS) - len(survived)}/{len(MUTANTS)} killed")
    return 1 if survived else 0


if __name__ == "__main__":
    sys.exit(main())
