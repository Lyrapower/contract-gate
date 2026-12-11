#!/usr/bin/env python3
"""claim-gate: re-check an agent's work report against what is actually there.

An agent says "16/16 tests pass, file X written, command exits 0". The report is a JSON list of such claims.
claim-gate re-reads each file and, for commands an operator has approved, re-runs them under --root:
  SUPPORTED     what was observed now matches the claim
  CONTRADICTED  what was observed differs (wrong count, wrong exit code, missing file, flaky command...)
  UNVERIFIABLE  could not be established (command not approved, timeout, too much output, and every test
                count: a console summary can be printed by any program, so a matching one proves nothing)
Exit codes: 0 every claim SUPPORTED; 1 at least one CONTRADICTED; 3 none contradicted, at least one UNVERIFIABLE;
2 the report was rejected and nothing was run.

Commands run only when --exec-policy lists them, character for character. That list is the operator's permission,
not a sandbox: an approved command runs with this user's rights. Python 3 standard library only; commands need POSIX.
"""
import argparse, hashlib, json, os, re, shlex, subprocess, sys, math, stat, time, selectors, signal

VERSION = "1.3.0"
CONTAINS_MAX = 16 * 1024 * 1024  # file_contains reads the file into memory
SHA256_MAX = 2 * 1024 ** 3  # file_sha256 streams it
OUTPUT_MAX = 1024 * 1024  # stdout + stderr of one run
NOT_APPROVED = "not run: execution is off unless --exec-policy lists this exact command"
TYPES = {
    "file_exists": {"path": str},
    "file_absent": {"path": str},
    "file_sha256": {"path": str, "sha256": str},
    "file_contains": {"path": str, "text": str},
    "command": {"cmd": str, "exit": int},
    "tests": {"cmd": str, "passed": int, "total": int},
}
OPTIONAL = {"command": {"stdout_contains": str, "runs": int},
            "tests": {"runs": int}}


class InputError(Exception):
    pass


class NotEstablished(Exception):
    """A run that says nothing about the claim either way."""


def _is_int(v):
    return isinstance(v, int) and not isinstance(v, bool)


def _type_ok(v, t):
    return _is_int(v) if t is int else isinstance(v, t)


def safe_path(root, rel):
    if not rel or os.path.isabs(rel) or "\x00" in rel:
        raise InputError("path must be relative and non-empty: %r" % rel)
    cursor = os.path.abspath(root)
    for part in rel.split(os.sep):
        cursor = os.path.join(cursor, part)
        if os.path.islink(cursor):
            raise InputError("symlink paths are not accepted")
    full = os.path.realpath(os.path.join(root, rel))
    r = os.path.realpath(root)
    if full != r and not full.startswith(r + os.sep):
        raise InputError("path escapes --root: %r" % rel)
    return full


def unique_object(pairs):
    d = {}
    for k, v in pairs:
        if k in d: raise InputError("duplicate JSON key: " + k)
        d[k] = v
    return d

def load_report(text, root):
    try:
        data = json.loads(text, object_pairs_hook=unique_object)
    except (json.JSONDecodeError, UnicodeDecodeError) as e:
        raise InputError("report is not valid JSON: %s" % e)
    except RecursionError:
        raise InputError("report is nested too deeply")
    if not isinstance(data, dict) or not isinstance(data.get("claims"), list):
        raise InputError('report must be an object with a "claims" list')
    if not data["claims"]:
        raise InputError("report has no claims")
    if set(data) != {"claims"}:
        raise InputError("only structured claims are supported; unknown report fields")
    if len(data["claims"]) > 100: raise InputError("maximum 100 claims")
    seen = set()
    for i, c in enumerate(data["claims"]):
        where = "claims[%d]" % i
        if not isinstance(c, dict):
            raise InputError(where + " is not an object")
        cid = c.get("id")
        if not isinstance(cid, str) or not cid:
            raise InputError(where + ': "id" must be a non-empty string')
        if cid in seen:
            raise InputError("duplicate claim id %r" % cid)
        seen.add(cid)
        t = c.get("type")
        if not isinstance(t, str) or t not in TYPES:
            raise InputError("%s (%s): unknown type %r" % (where, cid, t))
        for k, kt in TYPES[t].items():
            if k not in c:
                raise InputError("%s (%s): missing %r" % (where, cid, k))
            if not _type_ok(c[k], kt):
                raise InputError("%s (%s): %r must be %s" % (where, cid, k, kt.__name__))
        allowed = set(TYPES[t]) | set(OPTIONAL.get(t, {})) | {"id", "type", "note"}
        extra = set(c) - allowed
        if extra:
            raise InputError("%s (%s): unknown field(s) %s" % (where, cid, sorted(extra)))
        for k, kt in OPTIONAL.get(t, {}).items():
            if k in c and not _type_ok(c[k], kt):
                raise InputError("%s (%s): %r must be %s" % (where, cid, k, kt.__name__))
        if "runs" in c and not (1 <= c["runs"] <= 100):
            raise InputError("%s (%s): runs must be 1..100" % (where, cid))
        if t == "tests" and not (0 <= c["passed"] <= c["total"] and c["total"] > 0):
            raise InputError("%s (%s): need 0 <= passed <= total, total > 0" % (where, cid))
        if t == "file_sha256" and not re.fullmatch(r"[0-9a-f]{64}", c["sha256"]):
            raise InputError("%s (%s): sha256 must be 64 lowercase hex" % (where, cid))
        if t == "file_contains" and not c["text"]:
            raise InputError("%s (%s): empty text is found in every file" % (where, cid))
        if "path" in c:
            safe_path(root, c["path"])
        if "cmd" in c:
            try:
                argv = shlex.split(c["cmd"])
            except ValueError as e:
                raise InputError("%s (%s): cmd does not parse: %s" % (where, cid, e))
            if not argv:
                raise InputError("%s (%s): empty cmd" % (where, cid))
    return data["claims"]


def run(cmd, root, timeout):
    if os.name != "posix": raise NotEstablished("command claims need a POSIX system")
    argv = shlex.split(cmd)
    if argv[0] in ("python", "python3"): argv[0] = sys.executable
    start = time.monotonic()
    p = subprocess.Popen(argv, cwd=root, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                         stdin=subprocess.DEVNULL, start_new_session=True,
                         env={"PATH": os.environ.get("PATH") or os.defpath, "LANG": "C.UTF-8"})
    chunks = [bytearray(), bytearray()]
    sel = selectors.DefaultSelector()
    for i, stream in enumerate((p.stdout, p.stderr)):
        os.set_blocking(stream.fileno(), False)
        sel.register(stream, selectors.EVENT_READ, i)
    try:
        while sel.get_map() or p.poll() is None:
            remaining = timeout - (time.monotonic() - start)
            if remaining <= 0: raise subprocess.TimeoutExpired(argv, timeout)
            for key, _ in sel.select(min(remaining, .05)):
                data = os.read(key.fileobj.fileno(), 65536)
                if not data: sel.unregister(key.fileobj); continue
                chunks[key.data].extend(data)
                if sum(map(len, chunks)) > OUTPUT_MAX: raise NotEstablished("more than 1 MiB of output")
        return p.returncode, *(bytes(c).decode("utf-8", "replace") for c in chunks)
    finally:
        try: os.killpg(p.pid, signal.SIGKILL)
        except ProcessLookupError: pass
        p.wait()
        sel.close()
        p.stdout.close(); p.stderr.close()


_RAN = re.compile(r"^Ran (\d+) tests? in ", re.M)
_FAILED = re.compile(r"^FAILED \(([^)]*)\)\s*$", re.M)
_OK = re.compile(r"^OK(?: \([^)]*\))?\s*$", re.M)


def parse_unittest(out):
    """Return (passed, total) from unittest output, or None if unparsable."""
    ran = _RAN.findall(out)
    if len(ran) != 1:
        return None
    total = int(ran[0])
    f = _FAILED.findall(out)
    ok = _OK.findall(out)
    if f and not ok:
        bad = 0
        for part in f[-1].split(","):
            k, _, v = part.strip().partition("=")
            if k in ("failures", "errors", "unexpected successes"):
                if not v.isdigit():
                    return None
                bad += int(v)
        return max(total - bad, 0), total
    if ok and not f:
        return total, total
    return None


def sha256_file(p):
    h = hashlib.sha256()
    with open(p, "rb") as fh:
        for b in iter(lambda: fh.read(1 << 16), b""):
            h.update(b)
    return h.hexdigest()


def _check(c, root, timeout, no_exec, not_run):
    t = c["type"]
    if "path" in c:
        p = safe_path(root, c["path"])
        if t == "file_exists":
            return ("SUPPORTED", "exists") if os.path.isfile(p) else ("CONTRADICTED", "no such file")
        if t == "file_absent":
            return ("SUPPORTED", "absent") if not os.path.lexists(p) else ("CONTRADICTED", "file is present")
        if not os.path.isfile(p):
            return "CONTRADICTED", "no such file"
        if t == "file_sha256":
            got = sha256_file(p)
            return ("SUPPORTED", "sha256 matches") if got == c["sha256"] else (
                "CONTRADICTED", "sha256 is %s" % got[:12])
        with open(p, "rb") as fh:
            body = fh.read().decode("utf-8", "replace")
        return ("SUPPORTED", "text found") if c["text"] in body else ("CONTRADICTED", "text not found")
    if no_exec:
        return "UNVERIFIABLE", not_run
    runs = c.get("runs", 1)
    for i in range(1, runs + 1):
        tag = "run %d/%d: " % (i, runs) if runs > 1 else ""
        try:
            code, out, err = run(c["cmd"], root, timeout)
        except subprocess.TimeoutExpired:
            return "UNVERIFIABLE", tag + "timed out after %ss" % timeout
        except NotEstablished as e:
            return "UNVERIFIABLE", tag + str(e)
        except (FileNotFoundError, PermissionError) as e:
            return "CONTRADICTED", tag + "cannot start: %s" % e.strerror
        except OSError as e:
            return "UNVERIFIABLE", tag + "could not be run: %s" % (e.strerror or e)
        if t == "command":
            if code != c["exit"]:
                return "CONTRADICTED", tag + "exit %d, claimed %d" % (code, c["exit"])
            if "stdout_contains" in c and c["stdout_contains"] not in out:
                return "CONTRADICTED", tag + "stdout lacks claimed text"
        else:
            got = parse_unittest(out + "\n" + err)
            if got is None:
                return "UNVERIFIABLE", tag + "test output not recognised (unittest summary expected)"
            if got != (c["passed"], c["total"]):
                return "CONTRADICTED", tag + "%d/%d passed, claimed %d/%d" % (
                    got[0], got[1], c["passed"], c["total"])
            if (code == 0) != (got[0] == got[1]):
                return "CONTRADICTED", tag + "exit %d disagrees with %d/%d" % (code, got[0], got[1])
    if t == "tests":
        return "UNVERIFIABLE", "ran; the console summary matches %d/%d, but any program can print one" % (
            c["passed"], c["total"])
    return "SUPPORTED", "exit %d%s" % (c["exit"], " x%d" % runs if runs > 1 else "")


def check(c, root, timeout, no_exec=True, not_run=NOT_APPROVED):
    try:
        limit = {"file_contains": CONTAINS_MAX, "file_sha256": SHA256_MAX}.get(c["type"])
        if limit is not None:  # whether a file exists or is absent needs no read, so no size limit
            p = safe_path(root, c["path"])
            if os.path.isfile(p) and os.stat(p).st_size > limit:
                return "UNVERIFIABLE", "file is larger than %d MiB" % (limit >> 20)
        # Divide the available budget across repeated executions.
        return _check(c, root, timeout / c.get("runs", 1), no_exec, not_run)
    except (OSError, InputError, UnicodeError) as e:
        return "UNVERIFIABLE", str(e)


def main(argv=None):
    ap = argparse.ArgumentParser(description="Re-check an agent work report against reality.")
    ap.add_argument("report", help="report JSON file")
    ap.add_argument("--root", required=True, help="directory the claims refer to")
    ap.add_argument("--timeout", type=float, default=120.0)
    ap.add_argument("--no-exec", action="store_true", help="do not run command/tests claims")
    ap.add_argument("--exec-policy", help="operator-owned JSON list of exact approved command strings; not a sandbox")
    ap.add_argument("--json", action="store_true", help="machine-readable output")
    ap.add_argument("--version", action="version", version=VERSION)
    a = ap.parse_args(argv)
    try:
        if not os.path.isdir(a.root):
            raise InputError("--root is not a directory: %s" % a.root)
        if not math.isfinite(a.timeout) or not 0 < a.timeout <= 300:
            raise InputError("--timeout must be above 0 and at most 300")
        try:
            with open(a.report, "rb") as fh:
                text = fh.read(1048577).decode("utf-8")
                if len(text.encode("utf-8")) > 1048576: raise InputError("report too large")
        except (OSError, UnicodeDecodeError) as e:
            raise InputError("cannot read report: %s" % e)
        claims = load_report(text, a.root)
        approved = []
        if a.exec_policy:
            try:
                with open(a.exec_policy) as f: approved = json.load(f)
                if not isinstance(approved, list) or any(not isinstance(x, str) for x in approved):
                    raise ValueError("policy must be a string list")
            except (OSError, ValueError) as e: raise InputError(str(e))
    except InputError as e:
        print("claim-gate: input error: %s" % e, file=sys.stderr)
        return 2
    results = []
    deadline = time.monotonic() + a.timeout
    for c in claims:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            v, why = "UNVERIFIABLE", "whole report deadline exhausted"
        else:
            v, why = check(c, a.root, remaining, a.no_exec or c.get("cmd") not in approved,
                           "--no-exec: command not run" if a.no_exec else NOT_APPROVED)
        results.append({"id": c["id"], "type": c["type"], "verdict": v, "detail": why})
    n_ok = sum(r["verdict"] == "SUPPORTED" for r in results)
    n_bad = sum(r["verdict"] == "CONTRADICTED" for r in results)
    if a.json:
        print(json.dumps({"version": VERSION, "supported": n_ok,
                          "contradicted": n_bad, "unverifiable": len(results) - n_ok - n_bad,
                          "total": len(results), "results": results}, ensure_ascii=False, indent=2))
    else:
        for r in results:
            print("%-12s %-14s %-24s %s" % (r["verdict"], r["type"], r["id"], r["detail"]))
        print("claim-gate: %d/%d claims supported" % (n_ok, len(results)))
    if n_bad:
        return 1  # something the report says is not so
    return 0 if n_ok == len(results) else 3  # 3: nothing contradicted, but not everything could be established


if __name__ == "__main__":
    sys.exit(main())
