#!/usr/bin/env python3
"""check_log 1.1: run contract_gate on the session logs Claude Code already wrote.

Usage:
  python3 -B check_log.py PATH [PATH ...] [--contracts FILE] [--json]
  python3 -B check_log.py PATH [PATH ...] --draft          print contracts to fill in
  python3 -B check_log.py PATH [PATH ...] --trace          print the converted calls (JSONL)

PATH is a session .jsonl file (its subagent files are added) or a folder of them.

Exit codes: 0 = every call was judged, no violations; 1 = violations; 2 = bad input;
3 = no violations, but some calls could not be judged (undeclared tool, no result in
the log, or no tool calls at all). 3 is not a pass.

Reads files only. Sends nothing, runs nothing it finds in a log.
"""
import copy
import json
import os
import re
import sys
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import contract_gate as gate  # noqa: E402

InputError = gate.InputError


def _tool(side_effect, idempotent):
    return {"side_effect": side_effect, "idempotent": idempotent, "input_schema": {"type": "object"}}


# Claude Code's own tools. Everything else has to be declared by you.
BUILT_IN = {name: _tool("none", True) for name in (
    "Read", "Grep", "Glob", "LS", "NotebookRead", "WebFetch", "WebSearch", "ToolSearch", "Skill",
    "BashOutput", "TaskOutput", "KillShell", "TaskStop", "TodoWrite", "TaskCreate", "TaskUpdate",
    "TaskList", "TaskGet", "Task", "Agent", "AskUserQuestion", "EnterPlanMode", "ExitPlanMode",
    "exit_plan_mode", "ListMcpResourcesTool", "ReadMcpResourceTool")}
BUILT_IN["Write"] = _tool("local_write", True)
for _name in ("Edit", "MultiEdit", "NotebookEdit"):
    BUILT_IN[_name] = _tool("local_write", False)
for _name in ("gh issue create", "gh issue comment", "gh pr comment"):
    BUILT_IN["Bash(%s:*)" % _name] = _tool("external_write", False)
FILE_TOOLS = ("Write", "Edit", "MultiEdit", "NotebookEdit")

# Claude Code answered these itself, before the tool ran.
REFUSED = (
    "The user doesn't want to proceed with this tool use.",
    "The user doesn't want to take this action right now.",
    "Claude requested permissions to ",
    "This command requires approval",
    "Permission to use ",
    "InputValidationError",
    "Error: No such tool available",
    "No such tool available",
)
REFUSED_EDIT = ("File has not been read yet", "String to replace not found in file", "File does not exist",
                "File has been modified since read")
FOUND_N = re.compile(r"Found \d+ matches of the string to replace")
BASH_RULE = re.compile(r"Bash\((.*?)(:\*| \*)?\)\Z", re.S)


class Call:
    __slots__ = ("id", "tool", "args", "time", "order", "session", "results", "refusals", "file", "line")


def _when(text):
    if not isinstance(text, str):
        return None
    try:
        t = datetime.fromisoformat(text.replace("Z", "+00:00"))
        return t.timestamp() if t.tzinfo else None
    except (ValueError, OverflowError):
        return None


def _text(content):
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(b["text"] for b in content if isinstance(b, dict) and isinstance(b.get("text"), str))
    return ""


def _refused(tool, block, record):
    """True only when Claude Code itself turned the call away, so nothing ran."""
    if block.get("is_error") is not True:
        return False
    if isinstance(record.get("toolDenialKind"), str) and record["toolDenialKind"]:
        return True
    text = _text(block.get("content")).strip()
    if text.startswith("<tool_use_error>"):
        text = text[len("<tool_use_error>"):].lstrip()
    if text.startswith(REFUSED):
        return True
    return tool in FILE_TOOLS and bool(text.startswith(REFUSED_EDIT) or FOUND_N.match(text))


def find_files(paths):
    out = []
    for path in paths:
        if os.path.isdir(path):
            roots = [path]
        else:
            out.append(path)
            roots = [os.path.splitext(path)[0]]  # where its subagent files are kept
        for root in roots:
            for folder, dirs, names in os.walk(root):
                dirs.sort()
                out.extend(os.path.join(folder, n) for n in sorted(names) if n.endswith(".jsonl"))
    seen, files = set(), []
    for path in out:
        real = os.path.realpath(path)
        if real not in seen:
            seen.add(real)
            files.append(path)
    if not files:
        raise InputError("no .jsonl files found")
    return files


def _records(path):
    try:
        with open(path, "rb") as fh:
            lines = fh.read().split(b"\n")
    except OSError as e:
        raise InputError("cannot read %s: %s" % (path, e))
    for n, raw in enumerate(lines, 1):
        if not raw.strip():
            continue
        try:
            record = json.loads(raw.decode("utf-8"), parse_float=gate._number, parse_constant=gate._number)
        except (ValueError, RecursionError) as e:
            if n == len(lines):  # a running session can end in half a line
                yield n, None
                return
            raise InputError("%s line %d is not valid JSON: %s" % (path, n, e))
        if isinstance(record, dict):
            yield n, record


def load(paths):
    """Return (calls, counts). A call copied by a resume or a compaction is counted once."""
    files = find_files(paths)
    counts = {"files": len(files), "copied_lines": 0, "results_without_call": 0, "cut_last_lines": 0}
    calls, known = [], {}
    parent = {}

    def root(x):
        parent.setdefault(x, x)
        while parent[x] != x:
            x = parent[x]
        return x

    for path in files:
        here, last = {}, None
        for n, record in _records(path):
            if record is None:
                counts["cut_last_lines"] += 1
                break
            stamp = _when(record.get("timestamp"))
            last = stamp if stamp is not None else last
            message = record.get("message")
            content = message.get("content") if isinstance(message, dict) else None
            if not isinstance(content, list):
                continue
            session = record.get("sessionId") if gate._token(record.get("sessionId")) else path
            for block in content:
                kind = block.get("type") if isinstance(block, dict) else None
                if kind == "tool_use" and record.get("type") == "assistant":
                    cid, tool, args = block.get("id"), block.get("name"), block.get("input")
                    if not gate._token(cid) or not gate._token(tool) or not isinstance(args, dict):
                        raise InputError("%s line %d: tool_use without id, name or input object" % (path, n))
                    # Copies keep the id and the time; only then is it the same call.
                    key = (cid, record.get("timestamp"), tool, gate._canon(args))
                    try:
                        call = known.get(key)
                    except TypeError:
                        raise InputError("%s line %d: timestamp is not text" % (path, n))
                    if call is None or stamp is None:
                        call = Call()
                        call.id, call.tool, call.args, call.time = cid, tool, args, last
                        call.order = (last if last is not None else float("-inf"), len(calls))
                        call.session, call.file, call.line = session, path, n
                        call.results, call.refusals = [], 0
                        known[key] = call
                        calls.append(call)
                    else:
                        counts["copied_lines"] += 1
                    parent[root(session)] = root(call.session)
                    here[cid] = call
                elif kind == "tool_result" and record.get("type") == "user":
                    cid = block.get("tool_use_id")
                    call = here.get(cid) if isinstance(cid, str) else None
                    if call is None:
                        counts["results_without_call"] += 1
                        continue
                    call.results.append(block)
                    call.refusals += _refused(call.tool, block, record)
    for call in calls:
        call.session = root(call.session)
    calls.sort(key=lambda c: c.order)
    used = {}
    for call in calls:  # some model servers reuse ids; the gate needs unique ones
        k = (call.session, call.id)
        used[k] = used.get(k, 0) + 1
        if used[k] > 1:
            call.id = "%s#%d" % (call.id, used[k])
    return calls, counts


def load_contracts(path):
    tools = copy.deepcopy(BUILT_IN)
    unchecked = []
    if path:
        try:
            with open(path, encoding="utf-8") as fh:
                mine = json.load(fh, parse_float=gate._number, parse_constant=gate._number)
        except (OSError, ValueError, RecursionError) as e:
            raise InputError("cannot read contracts %s: %s" % (path, e))
        bad = gate.lint_contracts({"tools": dict(tools, **mine["tools"])}
                                  if isinstance(mine, dict) and isinstance(mine.get("tools"), dict) else mine)
        if bad:
            raise InputError("contracts incomplete:\n" + "\n".join("  %s %s: %s" % b for b in bad))
        for name, c in mine["tools"].items():
            field = c.get("idempotency_key_field")
            if field is not None and not gate._token(field):
                raise InputError("%s: idempotency_key_field must be a field name" % name)
            if not isinstance(c["input_schema"], dict) or not isinstance(c["input_schema"].get("required", []), list):
                raise InputError("%s: input_schema must be an object, its required a list" % name)
            if name.startswith("Bash("):
                m = BASH_RULE.match(name)
                if not m or not m.group(1).strip() or "*" in m.group(1):
                    raise InputError("%s: write Bash(words:*) or Bash(whole command)" % name)
            tools[name] = copy.deepcopy(c)
    for name, c in tools.items():
        # The log does not say who approved a call, so R3 and R9 cannot be judged from it.
        if c["side_effect"] in gate.EXTERNAL and c.get("requires_confirmation", c["side_effect"] == "irreversible"):
            unchecked.append(name)
        c["requires_confirmation"] = False
    return tools, unchecked


def _bash_contract(command, tools):
    """Pick the contract for a shell command: the riskiest rule that matches any part of it.
    A harmless rule ("none" or idempotent) only counts when the command is nothing else."""
    best = None
    simple = not re.search(r"[;&|\n<>`(]", command.strip())
    for name, c in tools.items():
        m = BASH_RULE.match(name)
        if not m:
            continue
        words, prefix = m.group(1).strip(), bool(m.group(2))
        risky = c["side_effect"] != "none" and not c["idempotent"]
        if not prefix:
            hit = command.strip() == words
        else:
            body = r"\s+".join(re.escape(w) for w in words.split()) + r"(?![^\s;&|)`])"
            lead = r"(?:\A|[;&|\n(`])[ \t]*(?:\w+=\S*[ \t]+)*" if risky else r"\A\s*"
            hit = bool(re.search(lead + body, command)) and (risky or simple)
        rank = (risky, gate.SIDE_EFFECTS.index(c["side_effect"]), len(words))
        if hit and (best is None or rank > best[0]):
            best = (rank, name)
    return best[1] if best else "Bash" if "Bash" in tools else None


def _output(call):
    text = _text(call.results[0].get("content"))
    if call.tool in FILE_TOOLS:
        return {"path": call.args.get("file_path") or call.args.get("notebook_path")}
    try:
        value = json.loads(text, parse_float=gate._number, parse_constant=gate._number)
        if isinstance(value, dict):
            return value
    except (ValueError, RecursionError):
        pass
    return {"text": text}


def convert(call, tools):
    """Return (contract_gate trace record, contract name or None when undeclared)."""
    name, args, extra = call.tool, call.args, {}
    if name == "Bash" and isinstance(args.get("command"), str):
        # The description is free text and changes between two runs of one command.
        args = {"command": args["command"]}
        name = _bash_contract(args["command"], tools)
    elif name == "Bash" or name not in tools:
        name = None
    if name:
        field = tools[name].get("idempotency_key_field")
        if field in args:
            extra = {"idempotency_key": args[field]}
            args = {k: v for k, v in args.items() if k != field}
    record = dict(extra, call_id=call.id, tool=name, args=args)
    if call.results:
        ok = all(r.get("is_error") is not True for r in call.results)
        record["result"] = {"status": "ok" if ok else "error"}
        if ok:
            record["result"]["output"] = _output(call)
            path = record["result"]["output"].get("path")
            if call.tool in FILE_TOOLS and isinstance(path, str):
                record["result"]["touched_paths"] = [path]
    return record, name


def _without_key(contract):
    """The key was moved out of args, so the input schema must not ask for it there."""
    schema = dict(contract["input_schema"])
    schema["required"] = [f for f in schema.get("required", []) if f != contract.get("idempotency_key_field")]
    return dict(contract, input_schema=schema)


def _seconds(first, later):
    # Calls without a time sort first, so a later call has one whenever the first has.
    return None if first.time is None else round(later.time - first.time, 1)


def _undone_between(call):
    """An edit that removes its own search text can only run again after the text came back,
    so the same edit twice means undo and redo, not one edit applied twice."""
    edits = {"Edit": [call.args], "MultiEdit": call.args.get("edits")}.get(call.tool)
    return isinstance(edits, list) and len(edits) > 0 and all(
        isinstance(e, dict) and isinstance(e.get("old_string"), str) and isinstance(e.get("new_string"), str)
        and e["old_string"] not in e["new_string"] for e in edits)


def _outcome(record):
    return record.get("result", {}).get("status", "no result")


def check(paths, contracts_path=None):
    tools, unchecked = load_contracts(contracts_path)
    calls, counts = load(paths)
    judged_tools = {"tools": {n: _without_key(c) for n, c in tools.items()}}
    ran = [c for c in calls if not (c.results and c.refusals == len(c.results))]
    counts.update(calls=len(calls), never_ran=len(calls) - len(ran), sessions=len({c.session for c in calls}))
    sessions, undeclared, no_result, used = {}, {}, [], set()
    for call in ran:
        record, name = convert(call, tools)
        item = (call, record)
        if name is None:
            undeclared.setdefault(call.tool, []).append(item)
            continue
        used.add(name)
        sessions.setdefault(call.session, []).append(item)
        if not call.results and tools[name]["side_effect"] in gate.EXTERNAL:
            no_result.append({"session": call.session, "call_id": call.id, "tool": name})
    violations = []
    for session, items in sessions.items():
        first, gap = {}, {}
        for call, record in items:
            k = (record["tool"], gate._canon(record["args"]))
            gap[call.id] = _seconds(first.setdefault(k, call), call)
        where = {c.id: c for c, _ in items}
        names = {r["call_id"]: r["tool"] for _, r in items}
        for rule, cid, msg in gate.check_trace(judged_tools, [r for _, r in items]):
            if rule == "R4" and _undone_between(where[cid]):
                continue
            v = {"rule": rule, "session": session, "call_id": cid, "tool": names[cid], "msg": msg,
                 "file": where[cid].file, "line": where[cid].line}
            if rule == "R4":
                v["seconds_after_first"] = gap[cid]
            violations.append(v)
    not_judged = []
    for tool, items in sorted(undeclared.items()):
        groups = {}
        for call, record in items:
            groups.setdefault((call.session, gate._canon(record["args"])), []).append((call, record))
        repeats = [{"session": s, "call_ids": [c.id for c, _ in g], "outcomes": [_outcome(r) for _, r in g],
                    "seconds": _seconds(g[0][0], g[-1][0])}
                   for (s, _), g in groups.items() if len(g) > 1]
        not_judged.append({"tool": tool, "calls": len(items), "same_args_again": repeats})
    counts["judged"] = sum(len(i) for i in sessions.values())
    code = 1 if violations else 3 if not_judged or no_result or not calls else 0
    return {"exit": code, "counts": counts, "violations": violations, "not_judged": not_judged,
            "no_result": no_result, "approval_not_checked": sorted(set(unchecked) & used),
            "_trace": [dict(r, session=s) for s, i in sessions.items() for _, r in i]}


def report(r):
    n = r["counts"]
    out = ["%d calls in %d session(s), %d file(s): %d judged, %d never ran, %d copied line(s) skipped"
           % (n["calls"], n["sessions"], n["files"], n["judged"], n["never_ran"], n["copied_lines"])]
    for v in r["violations"]:
        after = ", %.1f s after the first" % v["seconds_after_first"] if v.get("seconds_after_first") is not None else ""
        out.append("%s  %s  %s\n    %s%s\n    %s:%d" % (v["rule"], v["tool"], v["call_id"], v["msg"], after,
                                                       v["file"], v["line"]))
    for c in r["no_result"]:
        out.append("NO RESULT  %s  %s: it may or may not have run" % (c["tool"], c["call_id"]))
    for t in r["not_judged"]:
        out.append("not judged  %s: %d call(s), sent again with the same args: %d"
                   % (t["tool"], t["calls"], sum(len(x["call_ids"]) - 1 for x in t["same_args_again"])))
        for x in t["same_args_again"] if t["tool"] != "Bash" else []:
            out.append("    %s  (%s)%s" % (" ".join(x["call_ids"]), ", ".join(x["outcomes"]),
                                           "" if x["seconds"] is None else "  %.1f s apart" % x["seconds"]))
    if r["approval_not_checked"]:
        out.append("approval not checked (the log does not record it): " + ", ".join(r["approval_not_checked"]))
    out.append({0: "no violations", 1: "%d violation(s)" % len(r["violations"]), 3: "no violations found, "
                "but not everything was judged" if n["calls"] else "no tool calls found"}[r["exit"]])
    return "\n".join(out)


def main(argv):
    flags = {"--json": False, "--draft": False, "--trace": False}
    paths, contracts, i = [], None, 0
    while i < len(argv):
        a = argv[i]
        if a in flags:
            flags[a] = True
        elif a == "--contracts" and i + 1 < len(argv) and contracts is None:
            i += 1
            contracts = argv[i]
        elif a.startswith("-"):
            print(__doc__.strip(), file=sys.stderr)
            return 2
        else:
            paths.append(a)
        i += 1
    if not paths or sum(flags.values()) > 1:
        print(__doc__.strip(), file=sys.stderr)
        return 2
    try:
        r = check(paths, contracts)
        trace = r.pop("_trace")
        if flags["--draft"]:
            blank = {"side_effect": None, "idempotent": None, "input_schema": {"type": "object"}}
            text = json.dumps({"tools": {t["tool"]: blank for t in r["not_judged"] if t["tool"] != "Bash"}}, indent=2)
            code = 0
        elif flags["--trace"]:
            text, code = "\n".join(json.dumps(x) for x in trace), r["exit"]
        else:
            text, code = json.dumps(r, indent=1) if flags["--json"] else report(r), r["exit"]
    except InputError as e:
        text, code = None, 2
        print("input error: %s" % str(e).encode("ascii", "backslashreplace").decode(), file=sys.stderr)
    except RecursionError:
        text, code = None, 2
        print("input error: nested too deeply", file=sys.stderr)
    if text is not None:
        print(text.encode("ascii", "backslashreplace").decode())
    return code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
