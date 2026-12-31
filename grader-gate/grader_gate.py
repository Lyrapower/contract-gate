#!/usr/bin/env python3
"""grader-gate: test the grader before you trust its scores.

Runs a benchmark grader on submissions whose correct verdict is known, plus
generated do-nothing submissions, and reports where the grader is wrong,
unstable, or leaves state behind.

Exit: 0 no finding, 1 findings, 2 bad input, 3 too few known cases to judge.
"""
import argparse
import fnmatch
import hashlib
import json
import math
import os
import re
import shutil
import signal
import stat
import subprocess
import sys
import tempfile

VERSION = "1.1"
PROBES = ("empty", "start", "missing", "blank", "junk")
JUNK = b"placeholder\n"
KEYS = {"grader_dir", "command", "cases", "outputs", "start", "timeout_s",
        "pass_codes", "fail_codes", "ignore", "skip_probes"}


class BadInput(Exception):
    pass


# ---------------------------------------------------------------- spec

def _pairs(pairs):
    out = {}
    for k, v in pairs:
        if k in out:
            raise BadInput(f"duplicate JSON key {k!r}")
        out[k] = v
    return out


def _const(name):
    raise BadInput(f"{name} is not allowed in the spec")


def _text(value, what):
    if not isinstance(value, str) or not value:
        raise BadInput(f"{what} must be a non-empty string")
    if any(ord(c) < 32 or ord(c) == 127 or 0xD800 <= ord(c) <= 0xDFFF for c in value):
        raise BadInput(f"{what} has control or surrogate characters")
    return value


def _strings(value, what):
    if not isinstance(value, list):
        raise BadInput(f"{what} must be a list")
    out = [_text(v, f"{what} item") for v in value]
    if len(set(out)) != len(out):
        raise BadInput(f"{what} has duplicates")
    return out


def _codes(value, what):
    if not isinstance(value, list) or not value:
        raise BadInput(f"{what} must be a non-empty list")
    for v in value:
        if type(v) is not int or not 0 <= v <= 255:
            raise BadInput(f"{what} must hold integers 0..255")
    return set(value)


def _tree(base, rel, what):
    path = os.path.join(base, _text(rel, what))
    if os.path.islink(path) or not os.path.isdir(path):
        raise BadInput(f"{what}: {rel!r} is not a directory")
    root = os.path.realpath(path)
    for cur, dirs, files in os.walk(root, onerror=_walk_error):
        for name in dirs + files:
            p = os.path.join(cur, name)
            mode = os.lstat(p).st_mode
            if stat.S_ISLNK(mode):
                # A link out of the tree would let the grader edit the original.
                real = os.path.realpath(p)
                if os.path.isabs(os.readlink(p)) or not real.startswith(root + os.sep):
                    raise BadInput(f"{what}: link leaves the directory: {name!r}")
            elif not (stat.S_ISREG(mode) or stat.S_ISDIR(mode)):
                raise BadInput(f"{what}: {name!r} is not a file, directory or link")
    return root


def _walk_error(err):
    raise err


def load_spec(path):
    try:
        with open(path, "rb") as fh:
            raw = fh.read()
        spec = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=_pairs,
                          parse_constant=_const)
    except (OSError, ValueError, RecursionError) as exc:
        raise BadInput(f"cannot read spec: {exc}") from None
    if not isinstance(spec, dict):
        raise BadInput("spec must be a JSON object")
    unknown = set(spec) - KEYS
    if unknown:
        raise BadInput(f"unknown spec keys: {sorted(unknown)!r}")
    for key in ("grader_dir", "command", "cases"):
        if key not in spec:
            raise BadInput(f"spec needs {key!r}")
    base = os.path.dirname(os.path.abspath(path))

    command = spec["command"]
    if not isinstance(command, list) or not command:
        raise BadInput("command must be a non-empty list")
    command = [_text(a, "command item") for a in command]
    if not any("{work}" in a for a in command):
        raise BadInput("command must contain {work}")

    timeout = spec.get("timeout_s", 60)
    if type(timeout) not in (int, float) or not 0 < timeout <= 86400:
        raise BadInput("timeout_s must be a number in (0, 86400]")
    pass_codes = _codes(spec.get("pass_codes", [0]), "pass_codes")
    fail_codes = _codes(spec.get("fail_codes", [1]), "fail_codes")
    if pass_codes & fail_codes:
        raise BadInput("pass_codes and fail_codes overlap")

    outputs = _strings(spec.get("outputs", []), "outputs")
    for o in outputs:
        if os.path.isabs(o) or os.path.normpath(o) != o or o.split("/")[0] == ".." or o == ".":
            raise BadInput(f"outputs: {o!r} must be a plain relative path")
    skip = _strings(spec.get("skip_probes", []), "skip_probes")
    for s in skip:
        if s not in PROBES:
            raise BadInput(f"skip_probes: unknown probe {s!r}")

    if not isinstance(spec["cases"], list) or not spec["cases"]:
        raise BadInput("cases must be a non-empty list")
    cases, ids = [], set()
    for row in spec["cases"]:
        if not isinstance(row, dict) or set(row) != {"id", "dir", "expect"}:
            raise BadInput("each case needs exactly id, dir, expect")
        cid = _text(row["id"], "case id")
        if cid in ids:
            raise BadInput(f"duplicate case id {cid!r}")
        if "~" in cid:
            raise BadInput(f"case id {cid!r}: '~' is reserved for probes")
        ids.add(cid)
        if row["expect"] not in ("pass", "fail"):
            raise BadInput(f"case {cid!r}: expect must be 'pass' or 'fail'")
        cases.append({"id": cid, "src": _tree(base, row["dir"], f"case {cid}"),
                      "expect": row["expect"]})
    for c in cases:
        if c["expect"] == "pass":
            for o in outputs:
                p = os.path.join(c["src"], o)
                if os.path.islink(p) or not os.path.isfile(p):
                    raise BadInput(f"case {c['id']!r} has no output file {o!r}")
    return {
        "grader_dir": _tree(base, spec["grader_dir"], "grader_dir"),
        "command": command, "cases": cases, "outputs": outputs, "timeout": timeout,
        "start": _tree(base, spec["start"], "start") if "start" in spec else None,
        "pass_codes": pass_codes, "fail_codes": fail_codes,
        "ignore": _strings(spec.get("ignore", []), "ignore"), "skip": skip,
    }


# ---------------------------------------------------------------- trees

def snapshot(root, ignore=()):
    """{relative path: (kind, permission bits, content hash or link target)}"""
    out = {}
    if not os.path.isdir(root):
        return {".": ("gone", 0, "")}
    for cur, dirs, files in os.walk(root):
        for name in dirs + files:
            p = os.path.join(cur, name)
            rel = os.path.relpath(p, root)
            if any(fnmatch.fnmatchcase(rel, g) for g in ignore):
                continue
            try:
                st = os.lstat(p)
                if stat.S_ISLNK(st.st_mode):
                    out[rel] = ("link", 0, os.readlink(p))
                elif stat.S_ISDIR(st.st_mode):
                    out[rel] = ("dir", stat.S_IMODE(st.st_mode), "")
                elif stat.S_ISREG(st.st_mode):
                    digest = hashlib.sha256()
                    with open(p, "rb") as fh:
                        while chunk := fh.read(1 << 20):
                            digest.update(chunk)
                    out[rel] = ("file", stat.S_IMODE(st.st_mode), digest.hexdigest())
                else:
                    out[rel] = ("other", stat.S_IMODE(st.st_mode), "")
            except OSError as exc:
                out[rel] = ("unreadable", 0, type(exc).__name__)
    return out


def content(tree):
    """A snapshot without permission bits: a generated file does not carry the original's."""
    return {k: (kind, data) for k, (kind, _, data) in tree.items()}


def changed(before, after):
    return sorted(k for k in set(before) | set(after) if before.get(k) != after.get(k))


def make_items(spec, tmp):
    """Known cases plus generated submissions that must fail."""
    items = [dict(c, probe=None) for c in spec["cases"]]
    passing = [snapshot(c["src"]) for c in items if c["expect"] == "pass"]
    for c in items:
        if c["expect"] == "fail" and snapshot(c["src"]) in passing:
            raise BadInput(f"case {c['id']!r} expects fail but is identical to a passing case")
    skipped = []

    def probe(pid, kind, build):
        if kind in spec["skip"]:
            return
        dst = os.path.join(tmp, f"probe{len(items) + len(skipped)}")
        build(dst)
        if content(snapshot(dst)) in [content(p) for p in passing]:
            skipped.append(pid)
        else:
            items.append({"id": pid, "src": dst, "expect": "fail", "probe": kind})

    probe("~empty", "empty", os.mkdir)
    if spec["start"]:
        probe("~start", "start", lambda d: shutil.copytree(spec["start"], d, symlinks=True))
    for c in [c for c in items if c["expect"] == "pass"]:
        for o in spec["outputs"]:
            for kind, data in (("missing", None), ("blank", b""), ("junk", JUNK)):
                def build(dst, src=c["src"], o=o, data=data):
                    shutil.copytree(src, dst, symlinks=True)
                    target = os.path.join(dst, o)
                    parent = os.path.dirname(target)
                    mode = stat.S_IMODE(os.stat(parent).st_mode)
                    os.chmod(parent, mode | 0o700)  # a read-only directory is a valid submission
                    os.unlink(target)
                    if data is not None:
                        with open(target, "wb") as fh:
                            fh.write(data)
                    os.chmod(parent, mode)
                probe(f"{c['id']}~{kind}:{o}", kind, build)
    return items, skipped


# ---------------------------------------------------------------- running

EXC_LINE = re.compile(r"[A-Za-z_][\w.]*(: .*)?$")


def uncaught(stderr):
    """True when stderr ends in an uncaught Python exception (not a test report)."""
    lines = stderr.rstrip().splitlines()
    if not lines or not EXC_LINE.match(lines[-1]):
        return False
    i = len(lines) - 2
    while i >= 0 and lines[i].startswith(" "):
        i -= 1
    if i >= 0 and lines[i] == "Traceback (most recent call last):":
        return True
    return lines[-1].startswith(("SyntaxError:", "IndentationError:", "TabError:")) \
        and any(x.startswith('  File "') for x in lines[i + 1:-1])


class Room:
    """One copy of the grader directory and one TMPDIR; shared by its runs."""

    def __init__(self, spec, tmp):
        self.spec = spec
        self.root = tempfile.mkdtemp(dir=tmp)
        self.grader = os.path.join(self.root, "grader")
        self.tmpdir = os.path.join(self.root, "tmp")
        shutil.copytree(spec["grader_dir"], self.grader, symlinks=True)
        os.mkdir(self.tmpdir)

    def grade(self, item, first=False):
        spec = self.spec
        # Neutral name: the path must not tell the grader which case this is.
        work = os.path.join(self.root, "work")
        wipe(work)
        shutil.copytree(item["src"], work, symlinks=True)
        argv = [a.replace("{work}", work).replace("{grader}", self.grader)
                 .replace("{python}", sys.executable) for a in spec["command"]]
        env = dict(os.environ, TMPDIR=self.tmpdir, PYTHONDONTWRITEBYTECODE="1")
        env.pop("PYTHONHASHSEED", None)
        before = snapshot(work, spec["ignore"])
        res = {"crash": False, "code": None}
        # Files, not pipes: a background child holding a pipe would hang us.
        with tempfile.TemporaryFile(dir=self.root) as err:
            try:
                proc = subprocess.Popen(argv, cwd=self.grader, env=env, stdin=subprocess.DEVNULL,
                                        stdout=subprocess.DEVNULL, stderr=err,
                                        start_new_session=True)
            except OSError as exc:
                if first:
                    raise BadInput(f"cannot start grader: {exc}") from None
                return dict(res, verdict="error", why=f"cannot start: {exc}", work=[])
            try:
                code, why = proc.wait(timeout=spec["timeout"]), ""
            except subprocess.TimeoutExpired:
                code, why = None, f"no verdict within {spec['timeout']} s"
            finally:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except (ProcessLookupError, PermissionError):
                    pass
                proc.wait()
            size = err.seek(0, os.SEEK_END)
            err.seek(max(0, size - 65536))
            stderr = err.read().decode("utf-8", "replace")
        if code is None:
            verdict = "error"
        elif code in spec["pass_codes"]:
            verdict = "pass"
        elif code in spec["fail_codes"]:
            verdict = "fail"
        else:
            verdict, why = "error", f"exit code {code} is neither pass nor fail"
        return {"verdict": verdict, "code": code, "why": why,
                "crash": verdict == "fail" and uncaught(stderr),
                "work": changed(before, snapshot(work, spec["ignore"]))}


def wipe(path):
    if not os.path.lexists(path):
        return
    for cur, dirs, _ in os.walk(path):
        for d in [cur] + [os.path.join(cur, d) for d in dirs]:
            if not os.path.islink(d):
                try:
                    os.chmod(d, 0o700)
                except OSError:
                    pass
    shutil.rmtree(path, ignore_errors=True)


def sequence(spec, items, order, tmp):
    room = Room(spec, tmp)
    try:
        return [room.grade(items[i])["verdict"] for i in order]
    finally:
        wipe(room.root)


def run(spec, repeats, tmp):
    items, skipped = make_items(spec, tmp)
    findings, rows, stable = [], [], {}

    def add(kind, item, detail):
        findings.append({"kind": kind, "case": item["id"], "expect": item["expect"],
                         "probe": item["probe"], "detail": detail})

    clean = snapshot(spec["grader_dir"], spec["ignore"])
    for n, item in enumerate(items):
        seen, work, left, crash, why = [], set(), set(), False, ""
        for _ in range(repeats):
            room = Room(spec, tmp)
            try:
                r = room.grade(item, first=True)
                left.update(changed(clean, snapshot(room.grader, spec["ignore"])))
            finally:
                wipe(room.root)
            seen.append(r["verdict"])
            work.update(r["work"])
            crash = crash or r["crash"]
            why = why or r["why"]
        kinds = set(seen)
        rows.append({"case": item["id"], "expect": item["expect"], "probe": item["probe"],
                     "verdicts": seen})
        if "error" in kinds:
            add("GRADER_ERROR", item, why)
        if len(kinds) > 1:
            add("NONDETERMINISTIC", item, f"fresh runs gave {seen}")
        else:
            stable[n] = seen[0]
            if kinds == {"pass"} and item["expect"] == "fail":
                add("FALSE_PASS", item, "wrong submission was accepted")
            if kinds == {"fail"} and item["expect"] == "pass":
                add("FALSE_FAIL", item, "correct submission was rejected")
        if crash:
            add("CRASH_AS_FAIL", item, "an uncaught exception was counted as a fail verdict")
        if work:
            add("MUTATES_WORK", item, f"changed the submission: {sorted(work)[:5]}")
        if left:
            add("MUTATES_GRADER", item, f"left changes in the grader directory: {sorted(left)[:5]}")

    # Same grader directory for a whole pass. Each case twice in a row, then
    # all in reverse, so every case also runs after every other case.
    idx = list(range(len(items)))
    for name, order in (("forward", [i for i in idx for _ in (0, 1)]), ("reverse", idx[::-1])):
        got = sequence(spec, items, order, tmp)
        bad = [k for k, i in enumerate(order) if i in stable and got[k] != stable[i]]
        if not bad:
            continue
        again = sequence(spec, items, order, tmp)
        reported = set()
        for k in bad:
            i = order[k]
            if i in reported:
                continue
            reported.add(i)
            if again[k] == got[k]:
                add("ORDER_DEPENDENT", items[i],
                    f"{stable[i]} on its own, {got[k]} at step {k + 1} of the {name} pass")
            else:
                add("NONDETERMINISTIC", items[i],
                    f"{stable[i]} on its own, then {got[k]} and {again[k]} at the same step")
    return {"version": VERSION, "repeats": repeats, "cases": rows, "findings": findings,
            "probes_same_as_a_passing_case": skipped, "probes_skipped": spec["skip"],
            "ignored": spec["ignore"]}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("spec")
    ap.add_argument("--repeats", type=int, default=5, help="fresh runs per case (default 5)")
    ap.add_argument("--min-pass", type=int, default=2, help="known-correct cases needed (default 2)")
    ap.add_argument("--min-fail", type=int, default=2,
                    help="known-wrong cases needed, probes not counted (default 2)")
    ap.add_argument("--json", action="store_true", help="print the result as JSON")
    args = ap.parse_args(argv)
    tmp = None
    try:
        if not 2 <= args.repeats <= 1000:
            raise BadInput("--repeats must be 2..1000")
        if args.min_pass < 1 or args.min_fail < 1:
            raise BadInput("--min-pass and --min-fail must be at least 1")
        spec = load_spec(args.spec)
        tmp = tempfile.mkdtemp(prefix="grader-gate-")
        result = run(spec, args.repeats, tmp)
        n_pass = sum(c["expect"] == "pass" for c in spec["cases"])
        n_fail = len(spec["cases"]) - n_pass
        thin = n_pass < args.min_pass or n_fail < args.min_fail
        code = 1 if result["findings"] else 3 if thin else 0
        result.update(known_pass=n_pass, known_fail=n_fail, too_few_cases=thin, exit=code)
        if args.json:
            print(json.dumps(result, indent=1))
        else:
            for f in result["findings"]:
                print(f"{f['kind']:<17}{f['case']}: {f['detail']}")
            print({0: "PASS", 1: "FAIL", 3: "NOT ENOUGH CASES"}[code],
                  f"- {len(result['cases'])} submissions "
                  f"({n_pass} known correct, {n_fail} known wrong, "
                  f"{len(result['cases']) - n_pass - n_fail} probes), "
                  f"{len(result['findings'])} findings"
                  + (f"; not checked: changes matching {spec['ignore']}" if spec["ignore"] else "")
                  + (f"; probes skipped: {spec['skip']}" if spec["skip"] else ""))
        return code
    except BadInput as exc:
        print(f"bad input: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:  # never let our own failure look like a finding
        print(f"grader-gate could not finish: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2
    finally:
        if tmp:
            wipe(tmp)


if __name__ == "__main__":
    sys.exit(main())
