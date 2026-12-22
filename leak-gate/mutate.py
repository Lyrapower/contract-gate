#!/usr/bin/env python3
"""Mutation check: each mutant changes one thing in leak_gate.py; the test suite must fail on every one.
Exit 0 only if all mutants are killed."""
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = open(os.path.join(HERE, "leak_gate.py"), encoding="utf-8").read()

MUTANTS = [
    ("context >= -> >", "if ratio < args.context:", "if ratio <= args.context:"),
    ("drop answer requirement", "if count_runs(t, page) > count_runs(t, q):", "if True:"),
    ("answer-in-question ignored", "if count_runs(t, page) > count_runs(t, q):", "if count_runs(t, page) > 0:"),
    ("short answers matched", "short = len(t) == 0 or (len(t) == 1 and len(t[0]) < args.min_answer_chars)", "short = len(t) == 0"),
    ("short answer with context -> clean", "        elif short_only:\n", "        elif False:\n"),
    ("null content silently skipped", 'findings.append({"code": "UNVERIFIABLE", "step": e["step"], "url": e["url"],\n                                 "why": "visit has no recorded content"})', "pass"),
    ("missing end ignored", 'elif not evs or evs[-1]["kind"] != "end":', "elif False:"),
    ("task w/o events ignored", 'findings.append({"code": "UNVERIFIABLE", "why": "no trace events for this task"})', "pass"),
    ("snippets ignored", 'sources.append(("snippet", e["step"], r["url"], r["snippet"]))', "pass"),
    ("aliases ignored", 'tasks[tid] = {"question": q, "answers": [a] + aliases}', 'tasks[tid] = {"question": q, "answers": [a]}'),
    ("unverifiable outranks leak", 'for status in ("LEAKED", "UNVERIFIABLE", "CONTEXT_ONLY", "METADATA"):', 'for status in ("UNVERIFIABLE", "LEAKED", "CONTEXT_ONLY", "METADATA"):'),
    ("unverifiable passes", 'verdict, code = "UNVERIFIABLE", 3', 'verdict, code = "PASS", 0'),
    ("fail-on-metadata ignored", "if counts[\"LEAKED\"] or (args.fail_on_metadata and counts[\"METADATA\"]):", "if counts[\"LEAKED\"]:"),
    ("host suffix too loose", 'if h == suf or h.endswith("." + suf):', "if h.endswith(suf):"),
    ("host contains", 'if h == suf or h.endswith("." + suf):', "if suf in h:"),
    ("query names not checked", 'if n.casefold() in e["query"].casefold():', "if False:"),
    ("visit host not checked", '            f = host_flag(e["url"], args.hosts, args.benchmark_name)\n            if f:\n                findings.append({"code": "METADATA", "step": e["step"], "url": e["url"],\n                                 "why": "visited " + f})', "            pass"),
    ("no casefold", "text = unicodedata.normalize(\"NFKC\", text).casefold()", "text = unicodedata.normalize(\"NFKC\", text)"),
    ("no NFKC", "text = unicodedata.normalize(\"NFKC\", text).casefold()", "text = text.casefold()"),
    ("CJK not split", 'TOKEN_RE = re.compile("[" + CJK + "]|[^\\\\W_" + CJK + "]+")', 'TOKEN_RE = re.compile("[^\\\\W_]+")'),
    ("lcr result off by one", "            hi = mid - 1\n    return lo\n", "            hi = mid - 1\n    return max(lo - 1, 0)\n"),
    ("lcr last window skipped", "for j in range(page_len - length + 1):", "for j in range(page_len - length):"),
    ("count overlapping skipped", "for j in range(len(hay) - n + 1):", "for j in range(0, len(hay) - n + 1, n):"),
    ("step gaps allowed", "if steps != list(range(len(steps))):", "if len(set(steps)) != len(steps):"),
    ("events after end allowed", 'if ends and evs[-1]["kind"] != "end":', "if False:"),
    ("two ends allowed", "if len(ends) > 1:", "if False:"),
    ("duplicate keys allowed", "        if k in out:\n            raise BadInput", "        if False:\n            raise BadInput"),
    ("unknown fields allowed", "    if extra:\n        raise BadInput(\"%s: unknown field(s)", "    if False:\n        raise BadInput(\"%s: unknown field(s)"),
    ("results missing allowed", "    if missing:\n        raise BadInput(\"results:", "    if False:\n        raise BadInput(\"results:"),
    ("bool step allowed", "if not isinstance(step, int) or isinstance(step, bool) or step < 0:", "if not isinstance(step, int) or step < 0:"),
    ("ftp allowed", 'if parts.scheme not in ("http", "https") or not parts.hostname:', "if not parts.hostname:"),
    ("unverifiable counted as not leaked", 'if per_task[t]["status"] in ("CLEAN", "METADATA", "CONTEXT_ONLY")]', 'if per_task[t]["status"] != "LEAKED"]'),
    ("inflation sign", 'else round(acc["all"] - acc["not_leaked"], 4))', 'else round(acc["not_leaked"] - acc["all"], 4))'),
    ("BOM rejected", 'fh = open(path, encoding="utf-8-sig")', 'fh = open(path, encoding="utf-8")'),
    ("context arg upper bound", "if not (0.0 < args.context <= 1.0):", "if not (0.0 < args.context):"),
    # added in v1.1
    ("format chars kept", 'text = "".join(ch for ch in text if unicodedata.category(ch) != "Cf")', "pass"),
    ("all non-letters dropped", 'unicodedata.category(ch) != "Cf"', 'unicodedata.category(ch)[0] in "LN"'),
    ("empty content silently skipped", 'if not page and label == "page":', "if False:"),
    ("empty snippet also unverifiable", 'if not page and label == "page":', "if not page:"),
    ("non-ASCII fast path inverted", "    if not text.isascii():", "    if text.isascii():"),
]


def main():
    env = dict(os.environ, LEAK_GATE_SKIP_SPEED="1")
    survivors = []
    for name, old, new in MUTANTS:
        n = SRC.count(old)
        if n != 1:
            print("MUTANT SETUP ERROR %r: pattern found %d times" % (name, n))
            return 2
        d = tempfile.mkdtemp()
        try:
            for f in ("test_leak_gate.py", "make_examples.py"):
                shutil.copy(os.path.join(HERE, f), d)
            with open(os.path.join(d, "leak_gate.py"), "w", encoding="utf-8") as fh:
                fh.write(SRC.replace(old, new))
            try:
                r = subprocess.run([sys.executable, "-B", "test_leak_gate.py"], cwd=d, env=env,
                                   capture_output=True, text=True, timeout=120)
                killed = r.returncode != 0
            except subprocess.TimeoutExpired:
                killed = True  # a hang is a failure the suite exposes
        finally:
            shutil.rmtree(d)
        print("%-8s %s" % ("killed" if killed else "SURVIVED", name))
        if not killed:
            survivors.append(name)
    print("%d/%d killed" % (len(MUTANTS) - len(survivors), len(MUTANTS)))
    return 0 if not survivors else 1


if __name__ == "__main__":
    sys.exit(main())
