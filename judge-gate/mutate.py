#!/usr/bin/env python3
"""Mutation check: each mutant of judge_gate.py must make the test suite fail. Exit 0 only if all are caught."""
import os, shutil, subprocess, sys, tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = open(os.path.join(HERE, "judge_gate.py"), encoding="utf-8").read()

MUTANTS = [
    ('return "2" if pick == "first" else "1"', 'return "1" if pick == "first" else "2"'),
    ('if order == "12":', 'if order == "21":'),
    ("if pe >= 1.0:", "if pe > 1.0:"),
    ("return (po - pe) / (1.0 - pe)", "return po"),
    ("pe += pa * pb", "pe += pa * pa"),
    ('res["position_bias"] = None if nt == 0 else abs(first / nt - 0.5)', 'res["position_bias"] = None if nt == 0 else first / nt - 0.5'),
    ("flips += underlying(\"12\", bo[\"12\"][rep]) != underlying(\"21\", bo[\"21\"][rep])", "flips += bo[\"12\"][rep] != bo[\"21\"][rep]"),
    ("agree += bo[order][reps[i]] == bo[order][reps[j]]", "agree += 1"),
    ('res["kappa_lower"] = ks[int(math.floor(alpha * boot))]', 'res["kappa_lower"] = ks[len(ks) // 2]'),
    ("ks.append(-1.0 if k is None else k)", "ks.append(1.0 if k is None else k)"),
    ("sample.extend(per_item[names[rng.randrange(len(names))]])", "sample.extend(per_item[_])"),
    ('if res["position_bias"] is not None and res["position_bias"] > max_bias:', 'if res["position_bias"] is not None and res["position_bias"] >= max_bias:'),
    ("if flip > max_flip:", "if flip >= max_flip:"),
    ('flip = res["flip_rate"] if res["flip_excess"] is None else res["flip_excess"]', 'flip = res["flip_rate"]'),
    ('res["flip_rate"] - (1.0 - res["retest"])', 'res["flip_rate"] - res["retest"]'),
    ('if res["kappa_lower"] < min_kappa:', 'if res["kappa"] < min_kappa:'),
    ("return (1 if problems else 3), problems + [\"NO_GOLD\"]", "return (1 if problems else 0), problems + [\"NO_GOLD\"]"),
    ('if res["items"] < min_items:', 'if res["items"] < 0:'),
    ("return (1 if problems else 3), problems + [\"KAPPA_UNDEFINED\"]", "return 0, problems"),
    ("if key in seen:\n            raise", "if False:\n            raise"),
    ("if reps != list(range(len(reps))):", "if False:"),
    ("if len(reps12) != len(reps21):", "if False:"),
    ("if order not in by_order:", "if False:"),
    ("if type(rep) is not int or rep < 0:", "if not isinstance(rep, int):"),
    ("if set(gold) != set(items):", "if not set(items) <= set(gold):"),
    ("if o[\"item\"] in gold:", "if False:"),
    ("if set(o) - {\"item\", \"gold\"} or", "if"),
    ("obj = json.loads(line, parse_constant=lambda c: (_ for _ in ()).throw(ValueError(c)))", "obj = json.loads(line)"),
    ("if expect_reps is not None and len(reps12) != expect_reps:", "if False:"),
    ("for rep in sorted(items[name][order]):", "for rep in sorted(items[name][order])[:1]:"),
]


def main():
    tmp = tempfile.mkdtemp()
    survived = 0
    for i, (old, new) in enumerate(MUTANTS):
        if SRC.count(old) != 1:
            print("mutant %d: pattern not found exactly once: %r" % (i, old))
            return 2
        path = os.path.join(tmp, "m%02d.py" % i)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(SRC.replace(old, new))
        env = dict(os.environ, JUDGE_GATE=path)
        p = subprocess.run([sys.executable, "-B", os.path.join(HERE, "test_judge_gate.py")], env=env,
                           capture_output=True, text=True, timeout=600)
        caught = p.returncode != 0
        survived += not caught
        print("mutant %02d %s: %s" % (i, "caught" if caught else "SURVIVED", new.splitlines()[0][:70]))
    shutil.rmtree(tmp)
    print("%d/%d caught" % (len(MUTANTS) - survived, len(MUTANTS)))
    return 0 if survived == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
