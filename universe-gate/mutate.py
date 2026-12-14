#!/usr/bin/env python3
"""Mutation check: each mutant of universe_gate.py must make the test suite fail.
Exit 0 only if every mutant is caught. Judges the test run's exit code only."""
import os, subprocess, sys, tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = open(os.path.join(HERE, "universe_gate.py"), encoding="utf-8").read()
MUTANTS = [
    ("split tolerance ignored", "if abs(ratio * k - 1.0) <= tol:", "if abs(ratio * k - 1.0) <= 0.5:"),
    ("reverse split not checked", "if abs(ratio / k - 1.0) <= tol:", "if False:"),
    ("no 3:2 ratio", "SPLIT_RATIOS = [1.5, ", "SPLIT_RATIOS = ["),
    ("membership end exclusive", "(b is None or d <= b)", "(b is None or d < b)"),
    ("membership start exclusive", "a <= d and", "a < d and"),
    ("missing-member check off", "if is_member(mem[s], d) and s not in uni[d]:", "if False:"),
    ("not-a-member check off", "if not is_member(mem.get(s, []), d):", "if False:"),
    ("no-price check off", "if (s, d) not in have:", "if False:"),
    ("unverifiable becomes pass", 'verdict, code = "UNVERIFIABLE", 3', 'verdict, code = "PASS", 0'),
    ("fail exit 0", 'verdict, code = "FAIL", 1', 'verdict, code = "FAIL", 0'),
    ("reject exit 1", "        code = 2\n", "        code = 1\n"),
    ("close>0 not enforced", "if c <= 0:", "if c < 0:"),
    ("nan accepted", "if not math.isfinite(v):", "if False:"),
    ("dup prices accepted", "if (s, d) in px:", "if False:"),
    ("overlap accepted", "if not ((b is not None and b < a2) or (b2 is not None and b2 < a)):", "if False:"),
    ("end<start accepted", "if b is not None and b < a:", "if False:"),
    ("split ratio 1 accepted", "if r <= 0 or r == 1:", "if r <= 0:"),
    ("tol range unchecked", "if args.tol <= 0 or args.tol >= 0.2:", "if False:"),
    ("listed split not labelled", "if known is not None and abs(r * known - 1.0) <= args.tol:", "if False:"),
    ("ragged rows accepted", "if None in row or any(row.get(c) is None for c in need):", "if False:"),
    ("series unsorted", "        series[s].sort()\n", "        pass\n"),
    ("dup universe accepted", "if (d, s) in seen:", "if False:"),
]


def main():
    survived = []
    with tempfile.TemporaryDirectory() as td:
        for name, old, new in MUTANTS:
            if SRC.count(old) != 1:
                print(f"BAD MUTANT (pattern count {SRC.count(old)}): {name}"); return 2
            mp = os.path.join(td, "universe_gate.py")
            with open(mp, "w", encoding="utf-8") as f:
                f.write(SRC.replace(old, new))
            env = dict(os.environ, UG_GATE=mp)
            r = subprocess.run([sys.executable, "-B", os.path.join(HERE, "test_universe_gate.py")],
                               env=env, capture_output=True)
            caught = r.returncode != 0
            print(f"{'caught  ' if caught else 'SURVIVED'} {name}")
            if not caught:
                survived.append(name)
    print(f"{len(MUTANTS) - len(survived)}/{len(MUTANTS)} caught")
    return 1 if survived else 0


if __name__ == "__main__":
    sys.exit(main())
