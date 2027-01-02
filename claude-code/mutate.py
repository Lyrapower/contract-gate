#!/usr/bin/env python3
"""Mutation check for check_log.py: break it in one place at a time and run the whole test suite on each
broken copy. Exit 0 only if the unbroken copy passes and every broken one fails. Uses exit codes only.

A change that only touches wording (report layout, error text, usage) is not generated."""
import ast
import os
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
SOURCE = open(os.path.join(HERE, "check_log.py"), encoding="utf-8").read()
FLIP = {ast.Eq: ast.NotEq, ast.NotEq: ast.Eq, ast.Lt: ast.GtE, ast.Gt: ast.LtE, ast.GtE: ast.Lt, ast.Is: ast.IsNot,
        ast.IsNot: ast.Is, ast.In: ast.NotIn, ast.NotIn: ast.In}
SKIP = {"report"}


def places(tree):
    for top in tree.body:
        if isinstance(top, ast.FunctionDef) and top.name in SKIP:
            continue
        if isinstance(top, ast.Expr):  # sys.path line and docstring
            continue
        cosmetic = {id(k.value) for n in ast.walk(top) if isinstance(n, ast.Call) for k in n.keywords if k.arg == "indent"}
        for node in ast.walk(top):
            if id(node) in cosmetic:
                continue
            if isinstance(node, ast.Compare):
                yield node, "flip comparison"
            elif isinstance(node, ast.BoolOp):
                yield node, "swap and/or"
                for i in range(len(node.values)):
                    yield node, "drop term %d" % i
            elif isinstance(node, (ast.If, ast.IfExp)):
                yield node, "always true"
                yield node, "always false"
            elif isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
                yield node, "drop not"
            elif isinstance(node, ast.Continue):
                yield node, "break instead"
            elif isinstance(node, ast.Constant) and type(node.value) is int:
                yield node, "plus one"
            elif isinstance(node, ast.Constant) and type(node.value) is bool:
                yield node, "flip constant"
        if isinstance(top, ast.Assign) and getattr(top.targets[0], "id", "") in ("REFUSED", "REFUSED_EDIT"):
            for i in range(len(top.value.elts)):
                yield top.value, "drop phrase %d" % i


def broken(index):
    tree = ast.parse(SOURCE)
    node, how = list(places(tree))[index]
    label = "line %d: %s" % (node.lineno, how)
    if how == "flip comparison":
        node.ops[0] = FLIP[type(node.ops[0])]()
    elif how == "swap and/or":
        node.op = ast.Or() if isinstance(node.op, ast.And) else ast.And()
    elif how.startswith("drop term"):
        del node.values[int(how.split()[-1])]
        if len(node.values) == 1:
            node.values.append(node.values[0])
    elif how.startswith("always"):
        node.test = ast.Constant(how == "always true")
    elif how == "drop not":
        node.op, node.operand = ast.Not(), ast.UnaryOp(ast.Not(), node.operand)
    elif how == "break instead":
        node.__class__ = ast.Break
    elif how == "plus one":
        node.value += 1
    elif how == "flip constant":
        node.value = not node.value
    else:
        del node.elts[int(how.split()[-1])]
    return label, ast.unparse(ast.fix_missing_locations(tree))


def passes(text):
    with tempfile.TemporaryDirectory() as d:
        shutil.copy(os.path.join(HERE, "..", "contract_gate.py"), d)
        work = os.path.join(d, "claude-code")
        shutil.copytree(HERE, work, ignore=shutil.ignore_patterns("__pycache__"))
        with open(os.path.join(work, "check_log.py"), "w", encoding="utf-8") as fh:
            fh.write(text)
        try:
            return subprocess.run([sys.executable, "-B", "test_check_log.py", "-f"], cwd=work, timeout=120,
                                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0
        except subprocess.TimeoutExpired:
            return False


def main():
    if not passes(ast.unparse(ast.parse(SOURCE))):
        print("the unbroken copy fails its tests", file=sys.stderr)
        return 2
    jobs = [broken(i) for i in range(len(list(places(ast.parse(SOURCE)))))]
    with ThreadPoolExecutor(min(4, os.cpu_count() or 1)) as pool:
        alive = [label for (label, _), ok in zip(jobs, pool.map(lambda j: passes(j[1]), jobs)) if ok]
    for label in alive:
        print("not caught:", label)
    print("%d of %d caught" % (len(jobs) - len(alive), len(jobs)))
    return 1 if alive else 0


if __name__ == "__main__":
    sys.exit(main())
