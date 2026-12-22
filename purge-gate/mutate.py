#!/usr/bin/env python3
"""Mutation check: each mutant changes one thing in purge_gate.py; the test suite must fail on
every one. Exit 0 only if all mutants are killed."""
import os, shutil, subprocess, sys, tempfile
HERE = os.path.dirname(os.path.abspath(__file__))
SRC = open(os.path.join(HERE, "purge_gate.py"), encoding="utf-8").read()
MUTANTS = [
    ("open interval overlap", "return i >= 0 and union[i][1] >= a", "return i >= 0 and union[i][1] > a"),
    ("bisect left", "i = bisect.bisect_right(starts, b) - 1", "i = bisect.bisect_left(starts, b) - 1"),
    ("merge drops extension", "            if b > out[-1][1]:\n                out[-1][1] = b", "            pass"),
    ("no merge, last only", "    return out\n\n\ndef hits", "    return out[-1:]\n\n\ndef hits"),
    ("same id ignored", 'findings.append({"code": "SAME_ID_IN_TRAIN_AND_TEST", "id": i})', "pass"),
    ("same id kept in fix", "    bad = set(both)", "    bad = set()"),
    ("embargo off by one", "for q in range(start, min(start + embargo, len(order))):", "for q in range(start, min(start + embargo - 1, len(order))):"),
    ("embargo only last block", "ends = [p for k, p in enumerate(tpos) if k + 1 == len(tpos) or tpos[k + 1] != p + 1]", "ends = tpos[-1:]"),
    ("embargo from block start", "if k + 1 == len(tpos) or tpos[k + 1] != p + 1]", "if k == 0 or tpos[k - 1] != p - 1]"),
    ("embargo double counts", "if sid in train_set and sid not in bad:", "if sid in train_set:"),
    ("embargo frac floor", "embargo = math.ceil(args.embargo_frac * len(samples) - 1e-9)", "embargo = int(args.embargo_frac * len(samples) + 1e-9)"),
    ("order by t1", "order = sorted(samples, key=lambda i: (samples[i][0], samples[i][1], i))", "order = sorted(samples, key=lambda i: (samples[i][1], i))"),
    ("walk-forward ignored", "    if walk_forward:\n        first", "    if False:\n        first"),
    ("fix keeps all", "    kept = [i for i in sp[\"train\"] if i not in bad]", "    kept = list(sp[\"train\"])"),
    ("exit 0 on findings", "code = 1 if counts else 0", "code = 0"),
    ("t1<t0 allowed", "if t1 < t0:", "if False:"),
    ("naive time allowed", "if d.tzinfo is None or d.utcoffset() is None:", "if False:"),
    ("tz ignored", "        delta = d - dt.datetime(1970, 1, 1, tzinfo=dt.timezone.utc)", "        delta = d.replace(tzinfo=dt.timezone.utc) - dt.datetime(1970, 1, 1, tzinfo=dt.timezone.utc)"),
    ("bool time allowed", "    if isinstance(v, bool):\n        raise", "    if False:\n        raise"),
    ("mixed kinds allowed", "if k0 != k1 or (kind is not None and k0 != kind):", "if False:"),
    ("unknown id allowed", "        if x not in samples:\n            raise", "        if False:\n            raise"),
    ("repeat id in list allowed", "        if x in seen:\n            raise", "        if False:\n            raise"),
    ("dup sample id allowed", "        if sid in samples:\n            raise", "        if False:\n            raise"),
    ("dup split allowed", "        if name in names:\n            raise", "        if False:\n            raise"),
    ("empty test allowed", "if not train or not test:", "if not train:"),
    ("unknown fields allowed", "    if extra:\n        raise", "    if False:\n        raise"),
    ("dup keys allowed", "        if k in out:\n            raise", "        if False:\n            raise"),
    ("BOM rejected", 'fh = open(path, encoding="utf-8-sig")', 'fh = open(path, encoding="utf-8")'),
    ("negative embargo allowed", "        if args.embargo < 0:\n            raise", "        if False:\n            raise"),
    ("frac 1 allowed", "if not (0.0 <= args.embargo_frac < 1.0) or math.isnan(args.embargo_frac):", "if not (0.0 <= args.embargo_frac <= 1.0) or math.isnan(args.embargo_frac):"),
    # added in v1.1
    ("embargo from block position", "start = bisect.bisect_right(t0s, last_end)", "start = p + 1"),
    ("embargo start inclusive", "start = bisect.bisect_right(t0s, last_end)", "start = bisect.bisect_left(t0s, last_end)"),
    ("block end uses last sample", "last_end = max(samples[order[x]][1] for x in tpos[begin:bisect.bisect_right(tpos, p)])", "last_end = samples[order[p]][1]"),
    ("block end over all blocks", "tpos[begin:bisect.bisect_right(tpos, p)])", "tpos)"),
    ("frac float noise", "len(samples) - 1e-9)", "len(samples))"),
    ("fix overwrites input", "        if args.fix and os.path.exists(args.fix) and any(", "        if False and any("),
    ("fix guard ignores samples", "for x in (args.samples, args.splits)", "for x in (args.splits,)"),
    ("fix write error not caught", "        except OSError as e:\n            print(\"purge-gate: cannot write", "        except ZeroDivisionError as e:\n            print(\"purge-gate: cannot write"),
]
def main():
    env = dict(os.environ, PURGE_GATE_SKIP_SPEED="1")
    surv = []
    for name, old, new in MUTANTS:
        if SRC.count(old) != 1:
            print("MUTANT SETUP ERROR %r: found %d times" % (name, SRC.count(old)))
            return 2
        d = tempfile.mkdtemp()
        try:
            for f in ("test_purge_gate.py", "make_examples.py"):
                shutil.copy(os.path.join(HERE, f), d)
            with open(os.path.join(d, "purge_gate.py"), "w", encoding="utf-8") as fh:
                fh.write(SRC.replace(old, new))
            try:
                r = subprocess.run([sys.executable, "-B", "test_purge_gate.py"], cwd=d, env=env,
                                   capture_output=True, text=True, timeout=120)
                killed = r.returncode != 0
            except subprocess.TimeoutExpired:
                killed = True
        finally:
            shutil.rmtree(d)
        print("%-8s %s" % ("killed" if killed else "SURVIVED", name))
        if not killed:
            surv.append(name)
    print("%d/%d killed" % (len(MUTANTS) - len(surv), len(MUTANTS)))
    return 0 if not surv else 1
if __name__ == "__main__":
    sys.exit(main())
