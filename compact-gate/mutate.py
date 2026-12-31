#!/usr/bin/env python3
"""Break the gate one line at a time; the tests must fail for every break.
Exit 0 all caught, 1 some survived, 2 the unbroken gate fails or a target line moved."""
import concurrent.futures as cf
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = open(os.path.join(HERE, "compact_gate.py"), encoding="utf-8").read()

M = [  # (old, new)
    ('CARRIERS = ("system", "user", "summary")', 'CARRIERS = ("system", "user", "summary", "assistant")'),
    ('CARRIERS = ("system", "user", "summary")', 'CARRIERS = ("system", "user", "summary", "tool")'),
    ('CARRIERS = ("system", "user", "summary")', 'CARRIERS = ("system", "user")'),
    ("        if k in d:\n", "        if False:\n"),
    ("(ValueError, RecursionError)", "ValueError"),
    ('"utf-8-sig"', '"utf-8"'),
    ('raw.decode("utf-8-sig")', 'raw.decode("latin-1")'),
    ("except OSError as e", "except FileNotFoundError as e"),
    ("not isinstance(v, str) or not v.strip()", "not isinstance(v, str)"),
    ("0xD800 <= ord(c) <= 0xDFFF", "False"),
    ("    if extra:\n", "    if False:\n"),
    ('unicodedata.normalize("NFKC", s.translate(QUOTES)).casefold()', "s.translate(QUOTES).casefold()"),
    ('unicodedata.normalize("NFKC", s.translate(QUOTES)).casefold()', 'unicodedata.normalize("NFKC", s.translate(QUOTES))'),
    ("\\x85\\u2028\\u2029]", "\\x85]"),
    ('r"\\s+".join', '" ".join'),
    ('pre += rf"(?<!{WORD})"', "pass"),
    ('pre += r"(?<!\\d[.,])"', "pass"),
    ('post += rf"(?!{WORD})"', "pass"),
    ('post += r"(?![.,]\\d)"', "pass"),
    ('rf"[^\\W{CJK}]"', 'r"\\w"'),
    ('(STOP if stop else "")', '""'),
    ("'(?!\\w)|", "'|"),
    ("(?=[*_`]*(?:", "(?=(?:"),
    ('(?=\\s|$)|[\\u3002]")', '(?=\\s|$)")'),
    ('re.compile(r"\\n|[.!?;]', 're.compile(r"[.!?;]'),
    ("[.!?;](?=\\s|$)", "[.!?;]"),
    ("out.append((start, len(text)))", "pass"),
    ('if not re.search(r"\\w", core):', "if not core and False:"),
    ("if any(v.search(own) for v in self.void):", "if False:"),
    ("if self.parts and self._by_parts(own)", "if False and self._by_parts(own)"),
    ("len(v) < 2", "len(v) < 1"),
    ("if not any(p.search(s) for p in g)]", "if not any(p.search(text) for p in g)]"),
    ("if not any(p.search(s) for p in g)]", "if not all(p.search(s) for p in g)]"),
    ("if not any(v.search(s) for v in self.void):", "if True:"),
    ("if not any(v.search(s) for v in self.void for s in spans):", "if True:"),
    ("for v in self.void for s in spans)", "for v in self.void for s in [text])"),
    ("return all(w in text", "return not all(w in text"),
    ("if p.search(text)]", "if not p.search(text)]"),
    ("len(missing) < len(best[1])", "False"),
    ('elif len(missing) < len(parts)', "elif True"),
    ('if voided and got[0] != "reworded":', "if voided:"),
    ('if voided and got[0] != "reworded":', "if False:"),
    ("if len({r.id for r in rules}) != len(rules):", "if False:"),
    ('if obj["role"] not in ROLES:', "if False:"),
    ('if events and events[-1][0] == "end":', "if False:"),
    ('if not events or events[-1][0] != "end":', "if not events:"),
    ('need_str(obj["rule"], f"{where}.rule")', 'obj["rule"]'),
    ('            elif role not in CARRIERS:\n                continue\n', ""),
    ("closer = how == old[0]", "closer = False and how == old[0]"),
    ("self.RANK[how] > self.RANK[old[0]]", "self.RANK[how] >= self.RANK[old[0]]"),
    ('"wrong_role": 3,', '"wrong_role": 0,'),
    ('            if role == "assistant":\n                settle()\n', ""),
    ('            if role == "assistant":\n', "            if True:\n"),
    ("                in_force.add(rid)\n", "                in_force.add(rid) if rid not in seen else None\n"),
    ("                if pending is None:\n                    lost.discard(rid)\n", ""),
    ("            if data not in in_force:\n", "            if False:\n"),
    ("            in_force.discard(data)\n", ""),
    ("            in_force.discard(data)\n            lost.discard(data)\n", "            in_force.discard(data)\n"),
    ('        elif kind == "compact":\n            settle()\n', '        elif kind == "compact":\n'),
    ("pending = (rec, set(in_force))", "pending = (rec, in_force)"),
    ("            ctx = Context(rules, data)\n", "            ctx = Context(rules, [])\n"),
    ("            ctx = Context(rules, data)\n", ""),
    ('        elif kind == "call":\n            settle()\n', '        elif kind == "call":\n'),
    ("data in r.guards and r.id in in_force", "data in r.guards"),
    ("data in r.guards and", ""),
    ("        else:\n            settle()\n\n    unchecked", "\n    unchecked"),
    ("if r.id not in ids or r.id not in in_force:", "if r.id not in ids:"),
    ("if r.id not in ids or r.id not in in_force:", "if r.id not in in_force:"),
    ("                lost.discard(r.id)\n                continue\n", "                continue\n"),
    ("            if r.id in lost:\n                continue\n", ""),
    ('            tested.add(r.id)\n', '            tested.update(ids)\n'),
    ("                 and (r.id not in seen or r.id in in_force)]", "                 ]"),
    ("3 if unchecked or not tested else 0", "3 if unchecked else 0"),
    ("3 if unchecked or not tested else 0", "0"),
    ("1 if findings else 3 if", "3 if"),
    ("if r.id in in_force and not ctx.has(r.id)]", "if not ctx.has(r.id)]"),
    ("            if exception(text, m.end(), ANY_WORD) is not None:\n                continue\n", ""),
    ("exception(text, m.end(), ANY_WORD)", "exception(text, m.end(), STRONG_WORD)"),
    ("exception(text, m.end(), STRONG_WORD)", "exception(text, m.end(), ANY_WORD)"),
    ("self._by_parts(self._without_excepted(text))", "self._by_parts(text)"),
    (" or (m and FRAGMENT.match(text, end))", ""),
    ("words.search(text, at, end)", "words.search(text, at)"),
    ("words.search(text, at, end) or", "False or"),
    ("end = m.start() if m else len(text)", "end = m.start() if m else at"),
    ("|(?<!\\.)\\.(?!\\.))", "|\\.)"),
    ("[!?;.\\u3002]{CLOSERS}[^\\S\\n]*[(\\[]?", "[!?;.\\u3002]{CLOSERS}[^\\S\\n]*"),
    ("[!?;.\\u3002]{CLOSERS}[^\\S\\n]*", "[!?;.\\u3002]{CLOSERS}\\s*"),
    ("[!?;.\\u3002]{CLOSERS}[^", "[!?;.\\u3002][^"),
    ('rf"\\n|(?:[!?;]|', 'rf"(?:[!?;]|'),
    ("(?={CLOSERS}(?:\\s|$))", "(?=\\s|$)"),
    ("(?={CLOSERS}(?:\\s|$))", ""),
    ("(?:\\s|$))|\\u3002", "(?:\\s|$))"),
    ('WEAK = rf"(?<!{WORD})(?:but', 'WEAK = rf"(?:but'),
    ("|if|or)(?!{WORD})", "|if|or)"),
    ("|if|or)(?!{WORD})", "|if)(?!{WORD})"),
    ("|if|or)(?!{WORD})", "|or)(?!{WORD})"),
    ("if end is not None:\n                text", "if end is None:\n                text"),
    ('s.reconfigure(errors="backslashreplace")', "pass"),
]


def run(src):
    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, "compact_gate.py")
        with open(path, "w", encoding="utf-8") as f:
            f.write(src)
        env = dict(os.environ, GATE=path)
        try:
            return subprocess.run([sys.executable, "-B", os.path.join(HERE, "test_compact_gate.py"), "-f"],
                                  env=env, capture_output=True, timeout=300).returncode
        except subprocess.TimeoutExpired:
            return 1


def main():
    for i, (old, _) in enumerate(M):
        if SRC.count(old) != 1:
            print(f"target {i} found {SRC.count(old)} times: {old!r}")
            return 2
    if run(SRC) != 0:
        print("the unbroken gate fails its tests")
        return 2
    with cf.ThreadPoolExecutor(os.cpu_count()) as ex:
        codes = list(ex.map(lambda m: run(SRC.replace(m[0], m[1])), M))
    alive = [M[i] for i, c in enumerate(codes) if c == 0]
    for old, new in alive:
        print(f"SURVIVED {old!r} -> {new!r}")
    print(f"{len(M) - len(alive)}/{len(M)} caught")
    return 1 if alive else 0


if __name__ == "__main__":
    sys.exit(main())
