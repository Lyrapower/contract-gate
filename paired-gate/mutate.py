#!/usr/bin/env python3
"""Plants one fault at a time in a copy of paired_gate.py and runs the tests against it.
Every mutant must make the test suite fail (non-zero exit). Exit 0 only if all are caught."""
import os, shutil, subprocess, sys, tempfile
HERE = os.path.dirname(os.path.abspath(__file__))
SRC = open(os.path.join(HERE, "paired_gate.py"), encoding="utf-8").read()
MUTANTS = [
    ("pass on CI low >= bar", "if not lo > bar:", "if not lo >= bar:"),
    ("noninferior uses +margin", 'bar = margin if claim == "better" else -margin', "bar = margin"),
    ("one-sided p", "if abs(s) >= obs - eps:\n                hit += 1\n        return hit / (1 << n)", "if s >= obs - eps:\n                hit += 1\n        return hit / (1 << n)"),
    ("ties counted in permutation", "nz = [x for x in d if x != 0]", "nz = list(d) or [0]"),
    ("unpaired diff (means only)", "d = [sc[t] - sb[t] for t in names]", "d = sorted(sc.values()); d = [x - y for x, y in zip(d, sorted(sb.values()))]"),
    ("allow missing tasks", "if only_b or only_c:", "if False:"),
    ("min-tasks off by one", "if n < min_tasks:", "if n < min_tasks - 1:"),
    ("unverifiable exit 0", 'return res, 3', 'return res, 0'),
    ("no gap check", "if start not in (0, 1) or ids != list(range(start, start + len(ids))):", "if False:"),
    ("duplicates overwrite", "if r in runs:", "if False:"),
    ("ok accepts ints", "if not isinstance(ok, bool):", "if not isinstance(ok, (bool, int)):"),
    ("run accepts bools", "if isinstance(r, bool) or not isinstance(r, int) or r < 0:", "if not isinstance(r, int) or r < 0:"),
    ("expect-runs ignored", "if expect_runs is not None and len(runs) != expect_runs:", "if False:"),
    ("task-list extra ignored", "if extra:\n                raise", "if False:\n                raise"),
    ("task-list missing ignored", "if miss:\n                raise", "if False:\n                raise"),
    ("CI percentile too narrow", "lo = means[int(math.floor(alpha * (b - 1)))]", "lo = means[int(math.floor(2 * alpha * (b - 1)))]"),
    ("bootstrap without replacement", "s += d[rng.randrange(n)]", "s += d[_ % n]"),
    ("mc p without +1", "return (hit + 1) / (mc + 1)", "return hit / mc if hit else 0.0"),
    ("noninferior margin check off", 'if a.claim == "noninferior" and a.margin <= 0:', "if False:"),
    ("margin nan allowed", "if not (math.isfinite(a.margin) and 0 <= a.margin < 1):", "if not (0 <= a.margin < 1) and False:"),
    ("level range off", "if not (0.5 < a.level < 1):", "if not (0 < a.level <= 1.5):"),
    ("wins/losses swapped", '"wins": sum(1 for x in d if x > 0)', '"wins": sum(1 for x in d if x < 0)'),
    ("wilson overlap inverted", 'res["unpaired_wilson"]["overlap"] = not (', 'res["unpaired_wilson"]["overlap"] = ('),
    ("score uses first run", "out[t] = sum(runs.values()) / len(runs)", "out[t] = float(runs[min(runs)])"),
    # added in v1.1
    ("p not required", 'if claim == "better" and p > 1 - level + 1e-12:', "if False:"),
    ("p required for noninferior", 'if claim == "better" and p > 1 - level + 1e-12:', "if p > 1 - level + 1e-12:"),
    ("p bar ignores level", "p > 1 - level + 1e-12", "p > 0.05 + 1e-12"),
    ("CI not required", "    if not lo > bar:", "    if False:"),
    ("dup keys allowed", "        if k in out:\n            raise", "        if False:\n            raise"),
    ("dup task list allowed", "if not tl or len(set(tl)) != len(tl):", "if not tl:"),
]

def main():
    caught, survived = 0, []
    for name, old, new in MUTANTS:
        if SRC.count(old) != 1:
            print(f"MUTANT SETUP ERROR: {name!r} pattern found {SRC.count(old)} times")
            return 2
        td = tempfile.mkdtemp()
        try:
            path = os.path.join(td, "paired_gate.py")
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(SRC.replace(old, new))
            env = dict(os.environ, PAIRED_GATE_PATH=path)
            p = subprocess.run([sys.executable, "-B", os.path.join(HERE, "test_paired_gate.py")],
                               env=env, capture_output=True, text=True, timeout=600)
            if p.returncode != 0:
                caught += 1
            else:
                survived.append(name)
        finally:
            shutil.rmtree(td, ignore_errors=True)
    print(f"mutants caught {caught}/{len(MUTANTS)}")
    for s in survived:
        print("SURVIVED:", s)
    return 0 if not survived else 1

if __name__ == "__main__":
    sys.exit(main())
