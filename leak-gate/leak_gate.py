#!/usr/bin/env python3
"""leak-gate v1.1 — search-time contamination gate for web/deep-research agent evals.

Zero dependencies (Python 3 standard library).

Inputs
  --tasks    JSONL  {"task": str, "question": str, "answer": str, "aliases": [str]?}
  --trace    JSONL  one event per line, per task steps 0..n-1, last event kind "end":
               {"task", "step", "kind": "search", "query": str, "results": [{"url", "snippet"?}]?}
               {"task", "step", "kind": "visit",  "url": str, "content": str | null}
               {"task", "step", "kind": "end"}
  --results  JSONL  {"task": str, "ok": bool}   (optional; must cover exactly the task set)

Per task it reports
  LEAKED        a visited page (or search snippet) holds the question context (longest common
                word run / question words >= --context) AND the gold answer or an alias
  CONTEXT_ONLY  question context found, answer not found on that page
  METADATA      a URL on a dataset/answer host or a URL/query naming the benchmark
  UNVERIFIABLE  a visit with content null or empty, no "end" event (trace incomplete), or a page with
                question context while the answer is too short to string-match
  CLEAN         none of the above

Exit codes: 0 no task LEAKED/UNVERIFIABLE (METADATA only fails with --fail-on-metadata)
            1 at least one task LEAKED (or METADATA with --fail-on-metadata)
            2 bad input
            3 no leak found but at least one task UNVERIFIABLE (not a pass)
"""
import argparse
import json
import re
import sys
import unicodedata
from urllib.parse import urlsplit

VERSION = "1.1"

DEFAULT_HOSTS = (
    "huggingface.co", "hf.co", "github.com", "githubusercontent.com", "kaggle.com",
    "paperswithcode.com", "quizlet.com", "scribd.com", "coursehero.com", "chegg.com",
    "brainly.com",
)

CJK = "\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uac00-\ud7af"
TOKEN_RE = re.compile("[" + CJK + "]|[^\\W_" + CJK + "]+")


class BadInput(Exception):
    pass


def tokens(text):
    text = unicodedata.normalize("NFKC", text).casefold()
    # invisible format characters (soft hyphen U+00AD, zero-width space/joiners, BOM) split words
    # in scraped pages; drop them so "capi\u00adtal" still matches "capital"  (added in v1.1)
    if not text.isascii():
        text = "".join(ch for ch in text if unicodedata.category(ch) != "Cf")
    return TOKEN_RE.findall(text)


def longest_common_run(q, page):
    """Length of the longest run of consecutive tokens shared by q and page."""
    if not q or not page:
        return 0
    page_len = len(page)
    lo, hi = 0, min(len(q), page_len)

    def has(length):
        grams = {tuple(q[i:i + length]) for i in range(len(q) - length + 1)}
        for j in range(page_len - length + 1):
            if tuple(page[j:j + length]) in grams:
                return True
        return False

    while lo < hi:
        mid = (lo + hi + 1) // 2
        if has(mid):
            lo = mid
        else:
            hi = mid - 1
    return lo


def count_runs(needle, hay):
    """Number of (possibly overlapping) places where the token run needle occurs in hay."""
    n = len(needle)
    if n == 0 or n > len(hay):
        return 0
    first = needle[0]
    c = 0
    for j in range(len(hay) - n + 1):
        if hay[j] == first and hay[j:j + n] == needle:
            c += 1
    return c


def _no_dupes(pairs):
    out = {}
    for k, v in pairs:
        if k in out:
            raise BadInput("duplicate key %r" % k)
        out[k] = v
    return out


def _reject_const(name):
    raise BadInput("non-finite number %s" % name)


def read_jsonl(path, label):
    rows = []
    try:
        fh = open(path, encoding="utf-8-sig")
    except OSError as e:
        raise BadInput("%s: cannot open %s (%s)" % (label, path, e.strerror))
    with fh:
        for ln, line in enumerate(fh, 1):
            if not line.strip():
                continue
            try:
                obj = json.loads(line, object_pairs_hook=_no_dupes, parse_constant=_reject_const)
            except BadInput as e:
                raise BadInput("%s line %d: %s" % (label, ln, e))
            except ValueError as e:
                raise BadInput("%s line %d: not JSON (%s)" % (label, ln, e))
            if not isinstance(obj, dict):
                raise BadInput("%s line %d: not an object" % (label, ln))
            rows.append((ln, obj))
    return rows


def _str(obj, key, where, allow_empty=False):
    v = obj.get(key)
    if not isinstance(v, str) or (not allow_empty and not v.strip()):
        raise BadInput("%s: %r must be a non-empty string" % (where, key))
    return v


def _check_keys(obj, allowed, required, where):
    extra = set(obj) - set(allowed)
    if extra:
        raise BadInput("%s: unknown field(s) %s" % (where, sorted(extra)))
    missing = [k for k in required if k not in obj]
    if missing:
        raise BadInput("%s: missing field(s) %s" % (where, missing))


def _url(u, where):
    if not isinstance(u, str):
        raise BadInput("%s: url must be a string" % where)
    parts = urlsplit(u.strip())
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise BadInput("%s: url must be http(s) with a host: %r" % (where, u))
    return parts


def load_tasks(path):
    tasks = {}
    for ln, o in read_jsonl(path, "tasks"):
        where = "tasks line %d" % ln
        _check_keys(o, ("task", "question", "answer", "aliases"), ("task", "question", "answer"), where)
        tid = _str(o, "task", where)
        if tid in tasks:
            raise BadInput("%s: duplicate task %r" % (where, tid))
        q = _str(o, "question", where)
        a = _str(o, "answer", where)
        aliases = o.get("aliases", [])
        if not isinstance(aliases, list) or not all(isinstance(x, str) and x.strip() for x in aliases):
            raise BadInput("%s: aliases must be a list of non-empty strings" % where)
        if not tokens(q):
            raise BadInput("%s: question has no words" % where)
        tasks[tid] = {"question": q, "answers": [a] + aliases}
    if not tasks:
        raise BadInput("tasks: file has no tasks")
    return tasks


def load_trace(path, tasks):
    per = {}
    for ln, o in read_jsonl(path, "trace"):
        where = "trace line %d" % ln
        kind = o.get("kind")
        if kind == "search":
            _check_keys(o, ("task", "step", "kind", "query", "results"), ("task", "step", "kind", "query"), where)
        elif kind == "visit":
            _check_keys(o, ("task", "step", "kind", "url", "content"), ("task", "step", "kind", "url", "content"), where)
        elif kind == "end":
            _check_keys(o, ("task", "step", "kind"), ("task", "step", "kind"), where)
        else:
            raise BadInput("%s: kind must be search, visit or end" % where)
        tid = _str(o, "task", where)
        if tid not in tasks:
            raise BadInput("%s: task %r is not in the tasks file" % (where, tid))
        step = o["step"]
        if not isinstance(step, int) or isinstance(step, bool) or step < 0:
            raise BadInput("%s: step must be a non-negative integer" % where)
        ev = {"step": step, "kind": kind, "line": ln}
        if kind == "search":
            ev["query"] = _str(o, "query", where)
            res = o.get("results", [])
            if not isinstance(res, list):
                raise BadInput("%s: results must be a list" % where)
            out = []
            for i, r in enumerate(res):
                rw = "%s result %d" % (where, i)
                if not isinstance(r, dict):
                    raise BadInput("%s: not an object" % rw)
                _check_keys(r, ("url", "snippet"), ("url",), rw)
                _url(r["url"], rw)
                sn = r.get("snippet")
                if sn is not None and not isinstance(sn, str):
                    raise BadInput("%s: snippet must be a string" % rw)
                out.append({"url": r["url"], "snippet": sn})
            ev["results"] = out
        elif kind == "visit":
            _url(o["url"], where)
            ev["url"] = o["url"]
            c = o["content"]
            if c is not None and not isinstance(c, str):
                raise BadInput("%s: content must be a string or null" % where)
            ev["content"] = c
        per.setdefault(tid, []).append(ev)
    for tid, evs in per.items():
        evs.sort(key=lambda e: e["step"])
        steps = [e["step"] for e in evs]
        if steps != list(range(len(steps))):
            raise BadInput("trace: task %r steps are not 0..%d without gaps or repeats: %s"
                           % (tid, len(steps) - 1, steps[:20]))
        ends = [e for e in evs if e["kind"] == "end"]
        if len(ends) > 1:
            raise BadInput("trace: task %r has more than one end event" % tid)
        if ends and evs[-1]["kind"] != "end":
            raise BadInput("trace: task %r has events after its end event" % tid)
    return per


def load_results(path, tasks):
    res = {}
    for ln, o in read_jsonl(path, "results"):
        where = "results line %d" % ln
        _check_keys(o, ("task", "ok"), ("task", "ok"), where)
        tid = _str(o, "task", where)
        if tid not in tasks:
            raise BadInput("%s: task %r is not in the tasks file" % (where, tid))
        if tid in res:
            raise BadInput("%s: duplicate task %r" % (where, tid))
        if not isinstance(o["ok"], bool):
            raise BadInput("%s: ok must be true or false" % where)
        res[tid] = o["ok"]
    missing = sorted(set(tasks) - set(res))
    if missing:
        raise BadInput("results: %d task(s) have no result, e.g. %r" % (len(missing), missing[0]))
    return res


def host_flag(url, hosts, names):
    parts = urlsplit(url.strip())
    h = (parts.hostname or "").rstrip(".")
    for suf in hosts:
        if h == suf or h.endswith("." + suf):
            return "host " + suf
    low = url.casefold()
    for n in names:
        if n.casefold() in low:
            return "benchmark name " + n
    return None


def judge_task(task, evs, args):
    q = tokens(task["question"])
    answers = []
    for a in task["answers"]:
        t = tokens(a)
        short = len(t) == 0 or (len(t) == 1 and len(t[0]) < args.min_answer_chars)
        answers.append((a, t, short))
    findings = []
    sources = []  # (label, url, text)
    if evs is None:
        findings.append({"code": "UNVERIFIABLE", "why": "no trace events for this task"})
        evs = []
    elif not evs or evs[-1]["kind"] != "end":
        findings.append({"code": "UNVERIFIABLE", "why": "trace has no end event (may be cut short)"})
    for e in evs:
        if e["kind"] == "search":
            for n in args.benchmark_name:
                if n.casefold() in e["query"].casefold():
                    findings.append({"code": "METADATA", "step": e["step"],
                                     "why": "query names benchmark " + n})
            for r in e["results"]:
                f = host_flag(r["url"], args.hosts, args.benchmark_name)
                if f:
                    findings.append({"code": "METADATA", "step": e["step"], "url": r["url"],
                                     "why": "search result on " + f})
                if r["snippet"]:
                    sources.append(("snippet", e["step"], r["url"], r["snippet"]))
        elif e["kind"] == "visit":
            f = host_flag(e["url"], args.hosts, args.benchmark_name)
            if f:
                findings.append({"code": "METADATA", "step": e["step"], "url": e["url"],
                                 "why": "visited " + f})
            if e["content"] is None:
                findings.append({"code": "UNVERIFIABLE", "step": e["step"], "url": e["url"],
                                 "why": "visit has no recorded content"})
            else:
                sources.append(("page", e["step"], e["url"], e["content"]))
    for label, step, url, text in sources:
        page = tokens(text)
        if not page and label == "page":  # added in v1.1: "" or whitespace is a failed fetch, not a clean page
            findings.append({"code": "UNVERIFIABLE", "step": step, "url": url, "why": "visit content is empty"})
            continue
        run = longest_common_run(q, page)
        ratio = run / len(q)
        if ratio < args.context:
            continue
        hit = None
        short_only = True
        for a, t, short in answers:
            if short:
                continue
            short_only = False
            # an answer that the question itself contains only counts when the page has it
            # more often than the question does
            if count_runs(t, page) > count_runs(t, q):
                hit = a
                break
        base = {"step": step, "url": url, "source": label, "context": round(ratio, 4)}
        if hit is not None:
            findings.append(dict(base, code="LEAKED", answer=hit))
        elif short_only:
            findings.append(dict(base, code="UNVERIFIABLE",
                                 why="question context found; answer too short to match"))
        else:
            findings.append(dict(base, code="CONTEXT_ONLY"))
    codes = {f["code"] for f in findings}
    for status in ("LEAKED", "UNVERIFIABLE", "CONTEXT_ONLY", "METADATA"):
        if status in codes:
            return status, findings
    return "CLEAN", findings


def rate(xs):
    return None if not xs else round(sum(xs) / len(xs), 4)


def run(argv):
    p = argparse.ArgumentParser(prog="leak_gate.py", description="search-time contamination gate")
    p.add_argument("--tasks", required=True)
    p.add_argument("--trace", required=True)
    p.add_argument("--results")
    p.add_argument("--context", type=float, default=0.5,
                   help="share of question words in one consecutive run on a page (default 0.5)")
    p.add_argument("--min-answer-chars", type=int, default=3,
                   help="a one-word answer shorter than this cannot be string-matched (default 3)")
    p.add_argument("--benchmark-name", action="append", default=[],
                   help="benchmark name to look for in URLs and queries (repeatable)")
    p.add_argument("--host", action="append", default=[], help="extra flagged host (repeatable)")
    p.add_argument("--no-default-hosts", action="store_true")
    p.add_argument("--fail-on-metadata", action="store_true")
    p.add_argument("--json", action="store_true")
    p.add_argument("--version", action="version", version="leak-gate " + VERSION)
    try:
        args = p.parse_args(argv)
    except SystemExit as e:
        return 0 if e.code == 0 else 2
    try:
        if not (0.0 < args.context <= 1.0):
            raise BadInput("--context must be in (0, 1]")
        if args.min_answer_chars < 1:
            raise BadInput("--min-answer-chars must be >= 1")
        for n in args.benchmark_name:
            if len(n.strip()) < 3:
                raise BadInput("--benchmark-name must have at least 3 characters")
        extra = []
        for h in args.host:
            h = h.strip().casefold().rstrip(".")
            if not h or "/" in h or "." not in h:
                raise BadInput("--host must be a host name like example.com")
            extra.append(h)
        args.hosts = tuple(extra) + (() if args.no_default_hosts else DEFAULT_HOSTS)
        args.benchmark_name = [n.strip() for n in args.benchmark_name]
        tasks = load_tasks(args.tasks)
        trace = load_trace(args.trace, tasks)
        results = load_results(args.results, tasks) if args.results else None
    except BadInput as e:
        print("leak-gate: bad input: %s" % e, file=sys.stderr)
        return 2

    per_task = {}
    counts = {"LEAKED": 0, "UNVERIFIABLE": 0, "CONTEXT_ONLY": 0, "METADATA": 0, "CLEAN": 0}
    for tid in sorted(tasks):
        status, findings = judge_task(tasks[tid], trace.get(tid), args)
        counts[status] += 1
        per_task[tid] = {"status": status, "findings": findings}
        if results is not None:
            per_task[tid]["ok"] = results[tid]

    acc = None
    if results is not None:
        all_ok = [results[t] for t in tasks]
        clean_ok = [results[t] for t in tasks if per_task[t]["status"] in ("CLEAN", "METADATA", "CONTEXT_ONLY")]
        leaked_ok = [results[t] for t in tasks if per_task[t]["status"] == "LEAKED"]
        acc = {"all": rate(all_ok), "n_all": len(all_ok),
               "not_leaked": rate(clean_ok), "n_not_leaked": len(clean_ok),
               "leaked": rate(leaked_ok), "n_leaked": len(leaked_ok),
               "n_unverifiable": counts["UNVERIFIABLE"]}
        acc["inflation"] = (None if acc["not_leaked"] is None
                            else round(acc["all"] - acc["not_leaked"], 4))

    if counts["LEAKED"] or (args.fail_on_metadata and counts["METADATA"]):
        verdict, code = "FAIL", 1
    elif counts["UNVERIFIABLE"]:
        verdict, code = "UNVERIFIABLE", 3
    else:
        verdict, code = "PASS", 0

    report = {"tool": "leak-gate", "version": VERSION, "verdict": verdict, "exit": code,
              "n_tasks": len(tasks), "counts": counts, "accuracy": acc,
              "settings": {"context": args.context, "min_answer_chars": args.min_answer_chars,
                           "benchmark_names": args.benchmark_name, "hosts": list(args.hosts),
                           "fail_on_metadata": args.fail_on_metadata},
              "tasks": per_task}
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=1, sort_keys=True))
    else:
        print("leak-gate %s: %s (exit %d) — %d tasks" % (VERSION, verdict, code, len(tasks)))
        print("  " + "  ".join("%s %d" % (k, v) for k, v in counts.items()))
        if acc:
            def f(x):
                return "n/a" if x is None else "%.3f" % x
            print("  accuracy all %s (n=%d) | not leaked %s (n=%d) | leaked %s (n=%d) | inflation %s"
                  % (f(acc["all"]), acc["n_all"], f(acc["not_leaked"]), acc["n_not_leaked"],
                     f(acc["leaked"]), acc["n_leaked"], f(acc["inflation"])))
        for tid, r in per_task.items():
            if r["status"] == "CLEAN":
                continue
            for fd in r["findings"]:
                bits = [fd["code"], tid]
                if "step" in fd:
                    bits.append("step %d" % fd["step"])
                if "url" in fd:
                    bits.append(fd["url"])
                if "context" in fd:
                    bits.append("context %.2f" % fd["context"])
                if "answer" in fd:
                    bits.append("answer %r" % fd["answer"])
                if "why" in fd:
                    bits.append(fd["why"])
                print("  - " + " · ".join(bits))
    return code


if __name__ == "__main__":
    sys.exit(run(sys.argv[1:]))
