"""Breaks void_gate.py in every small way below and checks that the tests notice.

Each mutant changes one spot: a comparison, and/or, a dropped "not", a whole
number, or an if-condition forced true/false. A mutant is caught when the test
process exits non-zero or hangs. exit 0 = all caught, except the ones in SAME,
which do not change any result (reason given). An argument such as 2/4 runs
the second quarter only.
"""
import ast
import concurrent.futures as cf
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
SKIP = ("show", "main", "Parser")          # printed text and command-line plumbing
SWAP = {ast.Eq: ast.NotEq, ast.NotEq: ast.Eq, ast.Lt: ast.LtE, ast.LtE: ast.Lt, ast.Gt: ast.GtE,
        ast.GtE: ast.Gt, ast.In: ast.NotIn, ast.NotIn: ast.In, ast.Is: ast.IsNot, ast.IsNot: ast.Is}
SAME = {}
SAME_FILE = os.path.join(HERE, "mutate_same.txt")
if os.path.exists(SAME_FILE):
    with open(SAME_FILE, encoding="utf-8") as f:
        for row in f:
            if row.strip() and not row.startswith("#"):
                key, why = row.rstrip("\n").split("  ## ")
                SAME[key] = why


def spots(tree):
    for top in tree.body:
        if getattr(top, "name", None) in SKIP or not isinstance(top, (ast.FunctionDef, ast.ClassDef)):
            continue
        for node in ast.walk(top):
            if isinstance(node, ast.Compare):
                for i in range(len(node.ops)):
                    yield top.name, node, "cmp%d" % i
            elif isinstance(node, ast.BoolOp):
                yield top.name, node, "bool"
            elif isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
                yield top.name, node, "not"
            elif isinstance(node, ast.Constant) and type(node.value) is int:
                yield top.name, node, "int"
            if isinstance(node, (ast.If, ast.IfExp)):
                yield top.name, node, "true"
                yield top.name, node, "false"


def build(source, k):
    tree = ast.parse(source)
    name, node, how = list(spots(tree))[k]
    before = ast.unparse(node.test if how in ("true", "false") else node)
    if how.startswith("cmp"):
        i = int(how[3:])
        node.ops[i] = SWAP[type(node.ops[i])]()
    elif how == "bool":
        node.op = ast.Or() if isinstance(node.op, ast.And) else ast.And()
    elif how == "not":
        node.op = ast.UAdd() if isinstance(node.operand, ast.Constant) else ast.Not()
        node.operand = ast.UnaryOp(ast.Not(), node.operand)
    elif how == "int":
        node.value += 1
    else:
        node.test = ast.Constant(how == "true")
    return "%s | %s | %s" % (name, how, " ".join(before.split())), ast.unparse(tree)


def run(source, k):
    label, text = build(source, k) if k is not None else ("unchanged", ast.unparse(ast.parse(source)))
    d = tempfile.mkdtemp()
    try:
        for n in ("test_void_gate.py", "make_examples.py"):
            shutil.copy(os.path.join(HERE, n), d)
        with open(os.path.join(d, "void_gate.py"), "w", encoding="utf-8") as f:
            f.write(text)
        try:
            code = subprocess.run([sys.executable, "-B", "test_void_gate.py", "-f"], cwd=d, timeout=60,
                                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode
        except subprocess.TimeoutExpired:
            code = "timeout"
        return label, code
    finally:
        shutil.rmtree(d)


def main(share="1/1"):
    part, parts = map(int, share.split("/"))
    with open(os.path.join(HERE, "void_gate.py"), encoding="utf-8") as f:
        source = f.read()
    if run(source, None)[1] != 0:
        print("the tests fail on the unchanged program, so nothing below would mean anything")
        return 2
    n = len(list(spots(ast.parse(source))))
    mine = range(part - 1, n, parts)
    with cf.ThreadPoolExecutor(os.cpu_count()) as pool:
        got = list(pool.map(lambda k: run(source, k), mine))
    alive = [label for label, code in got if code == 0]
    bad = [a for a in alive if a not in SAME]
    stale = [s for s in SAME if s not in alive] if parts == 1 else []
    for a in bad:
        print("SURVIVED", a)
    for s in stale:
        print("NOT NEEDED IN mutate_same.txt", s)
    print("%d mutants, %d caught, %d listed as same result, %d survived" % (
        len(mine), len(mine) - len(alive), len(alive) - len(bad), len(bad)))
    return 1 if bad or stale else 0


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:]))
