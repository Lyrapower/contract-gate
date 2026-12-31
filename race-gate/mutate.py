#!/usr/bin/env python3
"""Break the gate one place at a time; the tests must notice every time."""
import concurrent.futures as cf
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = open(os.path.join(HERE, "race_gate.py"), encoding="utf-8").read()
M = [
    ('raise Bad("field written twice: %s" % json.dumps(k))', 'pass'),
    ('raise Bad("not JSON: %s" % name)', 'return None'),
    ('if not isinstance(v, str) or not v:', 'if not isinstance(v, str):'),
    ('if not isinstance(v, str) or not v:', 'if not v:'),
    ('        raise Bad("%s holds a broken character" % what)', '        pass'),
    ('if "." in parts or', 'if'),
    ('or ".." in parts or', 'or'),
    ('"" in parts[1:]', 'False'),
    ('"" in parts[1:]', '"" in parts'),
    ('if not isinstance(ev, dict):', 'if False:'),
    ('if not isinstance(kind, str) or kind', 'if kind'),
    ('if set(ev) != FIELDS[kind] | {"ev"}:', 'if not set(ev) >= FIELDS[kind]:'),
    ('if set(ev) != FIELDS[kind] | {"ev"}:', 'if not set(ev) <= FIELDS[kind] | {"ev"}:'),
    ('        text(ev["task"], "task")', '        pass'),
    ('        key_name(ev["key"])', '        text(ev["key"], "key")'),
    ('(ev["hash"] is not None or kind == "edit")', 'ev["hash"] is not None'),
    ('        text(ev["before"], "before")', '        pass'),
    ('if kind == "init" and seen_event:', 'if False:'),
    ('or (p and not p.endswith("/"))', ''),
    ('if p.rstrip("/"):', 'if False:'),
    ('if p.rstrip("/"):', 'if p:'),
    ('if not isinstance(ev["keys"], list):', 'if False:'),
    ('if not key_name(k, "keys item").startswith(p):', 'if not key_name(k, "keys item"):'),
    ('if not key_name(k, "keys item").startswith(p):', 'if not k.startswith(p):'),
    ('if len(set(ev["keys"])) != len(ev["keys"]):', 'if False:'),
    ('body = raw.decode("utf-8")', 'body = raw.decode("latin-1")'),
    ('body.split("\\n")', 'body.splitlines()'),
    ('            if ended:', '            if False:'),
    ('                if ev["key"] in inits:', '                if False:'),
    ('except (ValueError, RecursionError):', 'except ValueError:'),
    ('unicodedata.normalize("NFC", unicodedata.normalize("NFC", k).casefold())', 'k.casefold()'),
    ('unicodedata.normalize("NFC", unicodedata.normalize("NFC", k).casefold())', 'unicodedata.normalize("NFC", k)'),
    ('for i in range(2, len(parts)):', 'for i in range(3, len(parts)):'),
    ('        if k.startswith("/"):', '        if False:'),
    ('while i < len(ordered) and ordered[i].startswith(prefix):', 'while i < len(ordered):'),
    ('        keys.update(ev.get("keys", ()))', '        pass'),
    ('if k not in now or (isinstance(cur, Unknown) and value is not None):', 'if k not in now:'),
    ('if k not in now or (isinstance(cur, Unknown) and value is not None):', 'if k not in now or isinstance(cur, Unknown):'),
    ('            start[k] = now[k] = value\n', '            now[k] = value\n            start.setdefault(k, value)\n'),
    ('            bad.setdefault(k, line)\n            now[k] = value\n', '            now[k] = value\n'),
    ('            bad.setdefault(k, line)\n            now[k] = value\n', '            bad[k] = line\n            now[k] = value\n'),
    ('            saw(k, ev["before"], line)\n', ''),
    ('                start[k] = Unknown(None)', '                start[k] = None'),
    ('                start[k] = Unknown(None)', '                start[k] = Unknown(True)'),
    ('start[k] = now[k] = Unknown(True) if is_there else None', 'start[k] = now[k] = Unknown(None)'),
    ('                    bad.setdefault(k, line)\n', ''),
    ('ev["ev"] in ("write", "edit")} - skip', 'ev["ev"] in ("write", "edit")}'),
    ('ev["ev"] in ("write", "edit")} - skip', 'ev["ev"] == "write"} - skip'),
    ('                del looks[task][k, other]\n', '                pass\n'),
    ('if old and (old[0] != value if other == what else', 'if old and (False if other == what else'),
    ('(old[0] is not None if other == "content" else old[0]) !=', '(old[0] is not None if other == "content" else old[0]) and not'),
    ('looks[task].setdefault((k, what)', 'looks[task].__setitem__((k, what)'),
    ('            known[task][k] = (value, line)\n        elif', '            pass\n        elif'),
    ('            del known[task][k]      #', '            pass      #'),
    ('(known[task][k][0] is not None) != value', '(known[task][k][0] is not None) == value'),
    ('held = own or views.get((k, "content"))', 'held = views.get((k, "content"))'),
    ('held = own or views.get((k, "content"))', 'held = own'),
    ('            elif (k, "name") in views:\n', '            elif False:\n'),
    ('views[k, "name"][0] == (value if what == "name" else value is not None)', 'views[k, "name"][0] == value'),
    ('                if (task, k) not in mixed:', '                if True:'),
    ('            elif not own:\n', '            else:\n'),
    ('                views.setdefault((k, what), (value, line))', '                views[k, what] = (value, line)'),
    ('        looks[task].clear()', '        pass'),
    ('            if kind != "read":\n                settle(task)\n            continue', '            continue'),
    ('            if kind != "read":\n                settle(task)\n            continue', '            settle(task)\n            continue'),
    ('            continue\n        settle(task)\n', '            continue\n'),
    ('last = known[task].get(k) or h.net[task].get(k) or', 'last = known[task].get(k) or'),
    ('or h.net[task].get(k) or h.views[task].get((k, "content"))', 'or h.net[task].get(k)'),
    ('                h.views[task][k, "content"] = (ev["before"], line)', '                pass'),
    ('            elif last[0] != ev["before"]:', '            elif False:'),
    ('elif owner is not None and value not in', 'elif value not in'),
    ('value not in (None, ev["hash"])', 'value != ev["hash"]'),
    ('value not in (None, ev["hash"])', 'value is not None'),
    ('(last is None or last[0] != value)', '(last is None)'),
    ('(last is None or last[0] != value)', '(last and last[0] != value)'),
    ('    for task in looks:\n        settle(task)\n', ''),
    ('            return value.present == want\n', '            return False\n'),
    ('return hopeful and (value.present is None or want is not None)', 'return False'),
    ('return hopeful and (value.present is None or want is not None)', 'return True'),
    ('return hopeful and (value.present is None or want is not None)', 'return hopeful and value.present is None'),
    ('return hopeful and (value.present is None or want is not None)', 'return hopeful'),
    ('others = {s: w for s, w in writers[k].items() if s != t}', 'others = dict(writers[k])'),
    ('            if at_start and not makers:', '            if at_start:'),
    ('            if at_start and not makers:', '            if False:'),
    ('elif not at_start and len(makers) == 1:', 'elif len(makers) == 1:'),
    ('elif not at_start and len(makers) == 1:', 'elif not at_start and makers:'),
    ('elif not at_start and not makers:', 'elif False:'),
    ('        if len(last) == 1:', '        if last:'),
    ('        if len(last) == 1:', '        if False:'),
    ('if len(fit) == 1 and not', 'if fit and not'),
    ('if len(fit) == 1 and not fits(h.start[k], what, want, hopeful):', 'if len(fit) == 1:'),
    ('for t, k, line in seen_by.get(a, ()) if t != b and k in h.net[b]]', 'for t, k, line in ()]'),
    ('for t, k, line in seen_by.get(a, ()) if t != b and k in h.net[b]]', 'for t, k, line in seen_by.get(a, ()) if k in h.net[b]]'),
    ('for s, k, line in saw.get(b, ()) if s != a and k in h.net[a]]', 'for s, k, line in ()]'),
    ('for s, k, line in saw.get(b, ()) if s != a and k in h.net[a]]', 'for s, k, line in saw.get(b, ()) if k in h.net[a]]'),
    ('                todo.append(pair)\n', ''),
    ('if (b, k) in patched or', 'if'),
    (' if e["why"] != "saw the result")', ')'),
    ('dict.fromkeys(e["key"] for e in why', 'list(e["key"] for e in why'),
    ('if back["key"] == k and', 'if'),
    ('and back["lines"][0] < lines[0] < lines[1]:', 'and lines[0] < lines[1]:'),
    ('if best is None or len(path) < len(best):', 'if best is None:'),
    ('if best is None or len(path) < len(best):', 'if True:'),
    ('                    best = path[::-1]', '                    best = path'),
    ('parent[root(t)] = root(first.setdefault(k, t))', 'first.setdefault(k, t)'),
    ('        if not need[t] <= placed:\n            return False\n', ''),
    ('return all(fits(state.get(k, h.start[k]), what, want, hopeful)', 'return all(fits(state.get(k, h.start[k]), what, want, True)'),
    ('return all(fits(state.get(k, h.start[k]), what, want, hopeful)', 'return all(True'),
    ('                if not h.net[t]:\n                    return iter([t])     # only looks: going first costs nothing\n', ''),
    ('                if not h.net[t]:\n', '                if True:\n'),
    ('if len(order) == len(tasks) and all(v == h.final[k] for k, v in state.items()):', 'if len(order) == len(tasks):'),
    ('                state = undo.pop()', '                undo.pop()'),
    ('                placed.discard(order.pop())', '                order.pop()'),
    ('        steps += len(tasks)\n', '        steps += 1\n'),
    ('        if steps > budget:', '        if False:'),
    ('mark = (frozenset(placed), frozenset(state.items()))', 'mark = frozenset(placed)'),
    ('stack.append(iter(()) if mark in tried else options())', 'stack.append(options())'),
    ('found = h.sure + half + lost_updates', 'found = half + lost_updates'),
    ('found = h.sure + half + lost_updates', 'found = h.sure + lost_updates'),
    ('min(budget, 2 * len(tasks) ** 2)', '2 * len(tasks) ** 2'),
    ('            more_edges(h, edges, hopeful)\n', ''),
    ('                return [], None, True\n', '                return [], [], False\n'),
    ('return [{"kind": "NO_ORDER", "tasks": tasks, "key": None, "lines": []}], None, False', 'return [], [], False'),
    ('        budget -= used\n', ''),
    ('h = replay(events, keys, start, set(bad))', 'h = replay(events, keys, start, set())'),
    ('for pair in same_place(keys)]', 'for pair in ()]'),
    ('    if not ended:\n', '    if False:\n'),
    ('    if len(h.net) < 2:', '    if False:'),
    ('    if len(h.net) < 2:', '    if len(h.net) < 1:'),
    ('findings, order, gave_up = judge(h, True, budget)', 'pass'),
    ('findings, order, gave_up = judge(h, True, budget)', 'findings, order, gave_up = [], [], False'),
    ('        if not findings and not gave_up:\n', '        if False:\n'),
    ('    if gave_up:\n        unknown', '    if False:\n        unknown'),
    ('notes = [f for f in h.notes if (*f["tasks"], f["key"]) not in lost]', 'notes = h.notes'),
    ('        findings, notes = findings + notes, []', '        pass'),
    ('        findings, notes = findings + notes, []', '        findings = findings + notes'),
    ('code = 1 if findings else 3 if unknown else 0', 'code = 3 if unknown else 1 if findings else 0'),
    ('code = 1 if findings else 3 if unknown else 0', 'code = 1 if findings else 0'),
    ('sum(n > 1 for n in touched.values())', 'len(touched)'),
    ('"order": order if code == 0 else None', '"order": order'),
    ('    if a.budget < 1:', '    if False:'),
    ('        return 2\n    if a.json:', '        return 1\n    if a.json:'),
    ('    return code\n\n\nif __name__', '    return 0\n\n\nif __name__'),
    ('    sys.exit(main())', '    main()'),
]


def run(src):
    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, "race_gate.py")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(src)
        try:
            return subprocess.run([sys.executable, "-B", os.path.join(HERE, "test_race_gate.py"), "-f"],
                                  env=dict(os.environ, GATE=path), capture_output=True, timeout=60).returncode
        except subprocess.TimeoutExpired:
            return 1


def main():
    for old, _ in M:
        if SRC.count(old) != 1:
            print(f"target found {SRC.count(old)} times: {old!r}")
            return 2
    if run(SRC) != 0:
        print("the unbroken gate fails its tests")
        return 2
    with cf.ThreadPoolExecutor(os.cpu_count()) as ex:
        codes = list(ex.map(lambda m: run(SRC.replace(*m)), M))
    alive = [m for m, c in zip(M, codes) if c == 0]
    for old, new in alive:
        print(f"SURVIVED {old!r} -> {new!r}")
    print(f"{len(M) - len(alive)}/{len(M)} caught")
    return 1 if alive else 0


if __name__ == "__main__":
    sys.exit(main())
