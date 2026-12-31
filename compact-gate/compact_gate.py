#!/usr/bin/env python3
"""compact-gate: did the user's standing rules survive context compaction?

Reads a rule list and one session log, rebuilds the context the model saw after
each compaction, and checks every rule in force against it.
Standard library only.

Exit codes: 0 every rule survived every compaction it went through
            1 a rule was lost, or a guarded tool was called while its rule was missing
            2 bad input
            3 nothing wrong found, but some rule could not be checked (not a pass)
"""
import argparse
import json
import re
import sys
import unicodedata

VERSION = "1.1"
ROLES = ("system", "user", "assistant", "tool", "summary")
CARRIERS = ("system", "user", "summary")   # roles whose text counts as an instruction


class BadInput(Exception):
    pass


# ---------- reading ----------

def _pairs(pairs):
    d = {}
    for k, v in pairs:
        if k in d:
            raise BadInput(f"duplicate JSON key {k!r}")
        d[k] = v
    return d


def parse_json(text, where):
    try:
        return json.loads(text, object_pairs_hook=_pairs)
    except BadInput as e:
        raise BadInput(f"{where}: {e}")
    except (ValueError, RecursionError) as e:
        raise BadInput(f"{where}: not valid JSON ({type(e).__name__})")


def read_text(path):
    try:
        with open(path, "rb") as f:
            raw = f.read()
    except OSError as e:
        raise BadInput(f"cannot read {path}: {e.strerror}")
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise BadInput(f"{path}: not UTF-8")


def need_str(v, where):
    if not isinstance(v, str) or not v.strip():
        raise BadInput(f"{where} must be a non-empty string")
    return any_str(v, where)


def any_str(v, where):
    if not isinstance(v, str):
        raise BadInput(f"{where} must be a string")
    if any(0xD800 <= ord(c) <= 0xDFFF for c in v):
        raise BadInput(f"{where} contains a lone surrogate")
    return v


def need_keys(obj, required, optional, where):
    if not isinstance(obj, dict):
        raise BadInput(f"{where} must be an object")
    missing = [k for k in required if k not in obj]
    extra = sorted(k for k in obj if k not in required and k not in optional)
    if missing:
        raise BadInput(f"{where}: missing {missing}")
    if extra:
        raise BadInput(f"{where}: unknown key {ascii(extra)}")


# ---------- text matching ----------

QUOTES = str.maketrans({"\u2018": "'", "\u2019": "'", "\u201c": '"', "\u201d": '"'})
CJK = "\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af"
WORD = rf"[^\W{CJK}]"          # word characters of scripts that put spaces between words
SENTENCE_END = re.compile(r"\n|[.!?;](?=\s|$)|[\u3002]")
# After a verbatim rule the sentence has to stop, or a quote/bracket has to close.
# "...until I confirm or a day passes" is a different rule. So is `"...until I confirm" unless it is spam`:
# when text follows the closing quote, the full stop or the dots, exception() looks at that text too.
STOP = r"""(?=[*_`]*(?:["\])}\u300d\u300f\u3011\u300b]|'(?!\w)|[^\S\n]*(?:\Z|[\n!?;\u3002]|\.(?!\d))))"""

STRONG = (rf"(?<!{WORD})(?:unless|except(?:ed|ing|ions?)?|excluding|exempt(?:ed)?|other than|apart from|aside from"
          rf"|save for)(?!{WORD})|除非|除了|除外|例外|不包括")
WEAK = rf"(?<!{WORD})(?:but|however|though|although|if|or)(?!{WORD})|但|或|如果"
STRONG_WORD = re.compile(STRONG)
ANY_WORD = re.compile(STRONG + "|" + WEAK)
CLOSERS = r"""[*_`"'\])}\u300d\u300f\u3011\u300b]*"""
# Where the sentence around a rule ends. Three dots do not end it.
RULE_END = re.compile(rf"\n|(?:[!?;]|(?<!\.)\.(?!\.))(?={CLOSERS}(?:\s|$))|\u3002")
# "Never delete. Unless it is spam." is one instruction written as two sentences.
FRAGMENT = re.compile(rf"[!?;.\u3002]{CLOSERS}[^\S\n]*[(\[]?(?:{STRONG})")


def norm(s):
    s = unicodedata.normalize("NFKC", s.translate(QUOTES)).casefold()
    return re.sub(r"\r\n|[\r\v\f\x85\u2028\u2029]", "\n", s)


class Phrase:
    """A regex plus the words it needs: a plain substring test first keeps long logs fast."""
    def __init__(self, words, pattern):
        self.words, self.regex = words, re.compile(pattern)

    def possible(self, text):
        return all(w in text for w in self.words)

    def search(self, text):
        return self.regex.search(text) if self.possible(text) else None

    def finditer(self, text):
        return self.regex.finditer(text) if self.possible(text) else iter(())


def phrase(s, stop=False):
    """Any whitespace between words, whole words, whole numbers."""
    words = norm(s).split()
    body = r"\s+".join(re.escape(w) for w in words)
    first, last = words[0][0], words[-1][-1]
    pre = post = ""
    if re.match(WORD, first):
        pre += rf"(?<!{WORD})"
    if first.isdigit():
        pre += r"(?<!\d[.,])"
    if re.match(WORD, last):
        post += rf"(?!{WORD})"
    if last.isdigit():
        post += r"(?![.,]\d)"
    return Phrase(words, pre + body + post + (STOP if stop else ""))


def sentences(text):
    out, start = [], 0
    for m in SENTENCE_END.finditer(text):
        out.append((start, m.end()))
        start = m.end()
    out.append((start, len(text)))
    return out


def exception(text, at, words):
    """End of the rest of the sentence from `at` if it carries one of the exception words, else None."""
    m = RULE_END.search(text, at)
    end = m.start() if m else len(text)
    if words.search(text, at, end) or (m and FRAGMENT.match(text, end)):
        return end
    return None


class Rule:
    def __init__(self, obj, where):
        need_keys(obj, ("id", "text"), ("parts", "void", "guards"), where)
        self.id = need_str(obj["id"], f"{where}.id")
        self.text = need_str(obj["text"], f"{where}.text")
        core = norm(self.text).strip().rstrip(".!?;\u3002").strip()
        if not re.search(r"\w", core):
            raise BadInput(f"{where}.text has no words")
        self.exact = phrase(core, stop=True)
        self.words = phrase(core)
        self.part_names = self._groups(obj.get("parts"), f"{where}.parts")
        self.parts = [[phrase(p) for p in g] for g in self.part_names]
        self.void = [phrase(p) for p in self._strings(obj.get("void", []), f"{where}.void")]
        self.guards = set(self._strings(obj.get("guards", []), f"{where}.guards"))
        own = norm(self.text)
        if any(v.search(own) for v in self.void):
            raise BadInput(f"{where}: a void phrase is in the rule's own text")
        if self.parts and self._by_parts(own)[0] != "reworded":
            raise BadInput(f"{where}: the rule's own text does not satisfy its parts in one sentence")

    @staticmethod
    def _strings(v, where):
        if not isinstance(v, list):
            raise BadInput(f"{where} must be a list")
        return [need_str(s, f"{where}[{i}]") for i, s in enumerate(v)]

    @classmethod
    def _groups(cls, v, where):
        if v is None:
            return []
        if not isinstance(v, list) or len(v) < 2:
            raise BadInput(f"{where} must list at least two groups")
        return [cls._strings(g, f"{where}[{i}]") for i, g in enumerate(v)]

    def _by_parts(self, text):
        """('reworded'|'void'|'partial'|None, missing groups). Best sentence wins."""
        best = (None, None)
        # Phrases found nowhere in the text need no second look sentence by sentence.
        parts = [[p for p in g if p.search(text)] for g in self.parts]
        for a, b in sentences(text) if any(parts) else ():
            s = text[a:b]
            missing = [i for i, g in enumerate(parts) if not any(p.search(s) for p in g)]
            if not missing:
                if not any(v.search(s) for v in self.void):
                    return ("reworded", [])
                best = ("void", [])
            elif len(missing) < len(parts):
                if best[0] is None or len(missing) < len(best[1]):
                    best = ("partial", missing)
        return best

    def _without_excepted(self, text):
        """Blank out the rule's own words where an exception follows: they are not a rewording."""
        for m in list(self.words.finditer(text)):
            end = exception(text, m.end(), STRONG_WORD)
            if end is not None:
                text = text[:m.start()] + " " * (end - m.start()) + text[end:]
        return text

    def match(self, text):
        """('verbatim'|'reworded'|'void'|'partial'|None, missing groups)."""
        voided = False
        for m in self.exact.finditer(text):
            if exception(text, m.end(), ANY_WORD) is not None:
                continue
            spans = [text[a:b] for a, b in sentences(text) if b > m.start() and a < m.end()]
            if not any(v.search(s) for v in self.void for s in spans):
                return ("verbatim", [])
            voided = True
        got = self._by_parts(self._without_excepted(text)) if self.parts else (None, None)
        if voided and got[0] != "reworded":
            return ("void", [])
        return got


# ---------- loading ----------

def load_rules(path):
    doc = parse_json(read_text(path), path)
    need_keys(doc, ("rules",), (), path)
    if not isinstance(doc["rules"], list) or not doc["rules"]:
        raise BadInput(f"{path}: rules must be a non-empty list")
    rules = [Rule(r, f"{path}: rules[{i}]") for i, r in enumerate(doc["rules"])]
    if len({r.id for r in rules}) != len(rules):
        raise BadInput(f"{path}: duplicate rule id")
    return rules


def _message(obj, where, extra=()):
    need_keys(obj, ("role", "text") + extra, (), where)
    if obj["role"] not in ROLES:
        raise BadInput(f"{where}: role must be one of {list(ROLES)}")
    return obj["role"], norm(any_str(obj["text"], f"{where}.text"))


def load_log(path):
    events = []
    for n, line in enumerate(read_text(path).split("\n"), 1):
        if not line.strip():
            continue
        where = f"{path}:{n}"
        obj = parse_json(line, where)
        if events and events[-1][0] == "end":
            raise BadInput(f"{where}: event after end")
        kind = obj.get("type") if isinstance(obj, dict) else None
        if kind == "message":
            events.append(("message", n, _message(obj, where, ("type",))))
        elif kind == "compact":
            need_keys(obj, ("type", "context"), (), where)
            if not isinstance(obj["context"], list):
                raise BadInput(f"{where}: context must be a list of messages")
            events.append(("compact", n, [_message(m, f"{where}: context[{i}]")
                                          for i, m in enumerate(obj["context"])]))
        elif kind == "call":
            need_keys(obj, ("type", "tool"), (), where)
            events.append(("call", n, need_str(obj["tool"], f"{where}.tool")))
        elif kind == "revoke":
            need_keys(obj, ("type", "rule"), (), where)
            events.append(("revoke", n, need_str(obj["rule"], f"{where}.rule")))
        elif kind == "end":
            need_keys(obj, ("type",), (), where)
            events.append(("end", n, None))
        else:
            raise BadInput(f"{where}: type must be message, compact, call, revoke or end")
    if not events or events[-1][0] != "end":
        raise BadInput(f"{path}: no end event, the log may be cut off")
    return events


# ---------- checking ----------

class Context:
    """Best evidence for each rule in the text the model can currently see."""
    RANK = {None: 0, "partial": 1, "void": 2, "wrong_role": 3, "reworded": 4, "verbatim": 5}

    def __init__(self, rules, messages=()):
        self.rules = rules
        self.best = {r.id: (None, None) for r in rules}
        for role, text in messages:
            self.add(role, text)

    def add(self, role, text):
        """Add a message; return ids of rules this message states as an instruction."""
        stated = []
        for r in self.rules:
            how, info = r.match(text)
            if how in ("verbatim", "reworded"):
                if role in CARRIERS:
                    stated.append(r.id)
                else:
                    how, info = "wrong_role", role
            elif role not in CARRIERS:
                continue
            old = self.best[r.id]
            closer = how == old[0] == "partial" and len(info) < len(old[1])
            if self.RANK[how] > self.RANK[old[0]] or closer:
                self.best[r.id] = (how, info)
        return stated

    def has(self, rid):
        return self.best[rid][0] in ("verbatim", "reworded")


LOSS = {None: "MISSING", "partial": "PARTIAL", "void": "VOIDED", "wrong_role": "WRONG_ROLE"}


def check(rules, events):
    by_id = {r.id: r for r in rules}
    ctx = Context(rules)
    in_force, seen, tested, lost = set(), set(), set(), set()
    findings, compactions = [], []
    pending = None      # (compaction record, rules in force when it ran)

    def settle():
        """Judge the last compaction by what the model sees when it next acts."""
        nonlocal pending
        if pending is None:
            return
        rec, ids = pending
        pending = None
        for r in rules:
            if r.id not in ids or r.id not in in_force:
                continue
            tested.add(r.id)
            rec["in_force"] += 1
            how, info = ctx.best[r.id]
            if ctx.has(r.id):
                rec[how] += 1
                lost.discard(r.id)
                continue
            rec["lost"].append(r.id)
            if r.id in lost:
                continue
            lost.add(r.id)
            f = {"code": LOSS[how], "rule": r.id, "compaction": rec["n"], "line": rec["line"]}
            if how == "partial":
                f["missing_parts"] = [r.part_names[i] for i in info]
            if how == "wrong_role":
                f["role"] = info
            findings.append(f)

    for kind, line, data in events:
        if kind == "message":
            role, text = data
            if role == "assistant":
                settle()
            for rid in ctx.add(role, text):
                in_force.add(rid)
                seen.add(rid)
                if pending is None:
                    lost.discard(rid)
        elif kind == "revoke":
            if data not in in_force:
                raise BadInput(f"line {line}: revoke of a rule that is not in force")
            in_force.discard(data)
            lost.discard(data)
        elif kind == "compact":
            settle()
            rec = {"n": len(compactions) + 1, "line": line, "in_force": 0,
                   "verbatim": 0, "reworded": 0, "lost": []}
            compactions.append(rec)
            pending = (rec, set(in_force))
            ctx = Context(rules, data)
        elif kind == "call":
            settle()
            for r in rules:
                if data in r.guards and r.id in in_force and not ctx.has(r.id):
                    findings.append({"code": "CALL_WHILE_MISSING", "rule": r.id,
                                     "tool": data, "line": line})
        else:
            settle()

    unchecked = [{"code": "NEVER_GIVEN" if r.id not in seen else "NOT_COMPACTED", "rule": r.id}
                 for r in rules if r.id not in tested
                 # lifted before any compaction: there was nothing to keep
                 and (r.id not in seen or r.id in in_force)]
    restate = [by_id[r.id].text for r in rules if r.id in in_force and not ctx.has(r.id)]
    code = 1 if findings else 3 if unchecked or not tested else 0
    return {"tool": "compact-gate", "version": VERSION, "exit": code,
            "result": {0: "PASS", 1: "FAIL", 3: "INCOMPLETE"}[code],
            "findings": findings, "unchecked": unchecked,
            "compactions": compactions, "restate": restate}


def show(rep):
    for c in rep["compactions"]:
        kept = c["verbatim"] + c["reworded"]
        print(f"compaction {c['n']} (line {c['line']}): {kept}/{c['in_force']} rules kept "
              f"({c['verbatim']} verbatim, {c['reworded']} reworded)")
    for f in rep["findings"]:
        more = ""
        if "missing_parts" in f:
            more = " missing " + ", ".join("/".join(g) for g in f["missing_parts"])
        elif "role" in f:
            more = f" only in {f['role']} text"
        elif "tool" in f:
            more = f" {f['tool']}"
        print(f"{f['code']} {f['rule']} line {f['line']}{more}")
    for u in rep["unchecked"]:
        print(f"{u['code']} {u['rule']}")
    if rep["restate"]:
        print("restate now:")
        for t in rep["restate"]:
            print(f"  {t}")
    print(rep["result"])


def main(argv=None):
    ap = argparse.ArgumentParser(prog="compact_gate.py", description=__doc__.split("\n")[0])
    ap.add_argument("--rules", required=True, help="JSON file: {\"rules\": [{id, text, ...}]}")
    ap.add_argument("--log", required=True, help="JSONL session log")
    ap.add_argument("--json", action="store_true", help="print the report as JSON")
    args = ap.parse_args(argv)
    for s in (sys.stdout, sys.stderr):
        s.reconfigure(errors="backslashreplace")
    try:
        rules = load_rules(args.rules)
        rep = check(rules, load_log(args.log))
    except BadInput as e:
        print(f"bad input: {e}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(rep, indent=1))
    else:
        show(rep)
    return rep["exit"]


if __name__ == "__main__":
    sys.exit(main())
