#!/usr/bin/env python3
"""race-gate: did tasks that ran side by side get in each other's way?

Reads a log of what each task saw and wrote in a shared place (files, rows)
and looks for one task-after-task order that explains all of it: the same
things seen by every task, the same content left at the end.

exit 0  such an order exists (it is printed)
exit 1  no such order exists
exit 2  bad input
exit 3  cannot tell: incomplete log, unlogged change, unknown start, ...
"""
import argparse
import bisect
import json
import sys
import unicodedata

VERSION = "1.0"
FIELDS = {
    "init": {"key", "hash"},
    "read": {"task", "key", "hash"},
    "write": {"task", "key", "hash"},
    "edit": {"task", "key", "before", "hash"},
    "list": {"task", "prefix", "keys"},
    "end": set(),
}


MAX_EDGES = 300000    # stop deducing after this many; the search still runs


class Bad(Exception):
    pass


class Unknown:
    """Content that was there (or not) before the log says anything."""

    def __init__(self, present):
        self.present = present  # True, or None when even that is unknown


# ---------------------------------------------------------------- input

def no_dups(pairs):
    out = {}
    for k, v in pairs:
        if k in out:
            raise Bad("field written twice: %s" % json.dumps(k))
        out[k] = v
    return out


def no_const(name):
    raise Bad("not JSON: %s" % name)


def text(v, what):
    if not isinstance(v, str) or not v:
        raise Bad("%s must be a non-empty string" % what)
    try:
        v.encode("utf-8")
    except UnicodeEncodeError:
        raise Bad("%s holds a broken character" % what)
    return v


def key_name(v, what="key"):
    text(v, what)
    parts = v.split("/")
    if "." in parts or ".." in parts or "" in parts[1:]:
        raise Bad("%s is not in its plain form (./, ../, // or a trailing /): %s" % (what, json.dumps(v)))
    return v


def check(ev, seen_event):
    if not isinstance(ev, dict):
        raise Bad("must be an object")
    kind = ev.get("ev")
    if not isinstance(kind, str) or kind not in FIELDS:
        raise Bad("ev must be one of %s" % ", ".join(FIELDS))
    if set(ev) != FIELDS[kind] | {"ev"}:
        odd = sorted(set(ev) ^ (FIELDS[kind] | {"ev"}))
        raise Bad("%s: missing or unknown field: %s" % (kind, ", ".join(map(json.dumps, odd))))
    if "task" in ev:
        text(ev["task"], "task")
    if "key" in ev:
        key_name(ev["key"])
    if "hash" in ev and (ev["hash"] is not None or kind == "edit"):
        text(ev["hash"], "hash")
    if kind == "edit":
        text(ev["before"], "before")
    if kind == "init" and seen_event:
        raise Bad("init must come before every other event")
    if kind == "list":
        p = ev["prefix"]
        if not isinstance(p, str) or (p and not p.endswith("/")):
            raise Bad('prefix must be "" or end with /')
        if p.rstrip("/"):
            key_name(p[:-1], "prefix")
        if not isinstance(ev["keys"], list):
            raise Bad("keys must be a list")
        for k in ev["keys"]:
            if not key_name(k, "keys item").startswith(p):
                raise Bad("listed key is outside the prefix: %s" % json.dumps(k))
        if len(set(ev["keys"])) != len(ev["keys"]):
            raise Bad("a key is listed twice")


def load(path):
    """-> list of (line number, event), complete?"""
    try:
        with open(path, "rb") as f:
            raw = f.read()
    except OSError as e:
        raise Bad("cannot read %s: %s" % (path, e.strerror))
    try:
        body = raw.decode("utf-8")
    except UnicodeDecodeError:
        raise Bad("not UTF-8")
    if body.endswith("\n"):
        body = body[:-1]
    events, started, inits, ended = [], False, set(), False
    for n, line in enumerate(body.split("\n"), 1):
        try:
            if ended:
                raise Bad("something follows end")
            ev = json.loads(line, object_pairs_hook=no_dups, parse_constant=no_const)
            check(ev, started)
            if ev["ev"] == "init":
                if ev["key"] in inits:
                    raise Bad("init twice for one key")
                inits.add(ev["key"])
            elif ev["ev"] == "end":
                ended = True
                continue
            else:
                started = True
            events.append((n, ev))
        except Bad as e:
            raise Bad("line %d: %s" % (n, e))
        except (ValueError, RecursionError):
            raise Bad("line %d: not JSON" % n)
    return events, ended


def same_place(keys):
    """Pairs of spellings that may name one file. The gate must not guess."""
    out, folded = [], {}
    for k in sorted(keys):
        f = unicodedata.normalize("NFC", unicodedata.normalize("NFC", k).casefold())
        if f in folded:
            out.append([folded[f], k])
        else:
            folded[f] = k
    for k in sorted(keys):
        if k.startswith("/"):
            parts = k.split("/")
            for i in range(2, len(parts)):
                tail = "/".join(parts[i:])
                if tail in keys:
                    out.append([tail, k])
    return out


# ---------------------------------------------------------------- replay

class History:
    """What each task saw from outside and what it left behind."""

    def __init__(self):
        self.start = {}      # key -> hash, None (absent) or Unknown
        self.views = {}      # task -> {(key, "content"|"name"): (value, line)}
        self.net = {}        # task -> {key: (hash or None, line)}
        self.final = {}      # key -> hash or None, for written keys
        self.sure = []       # findings that need no search
        self.notes = []


def under(ordered, prefix):
    i = bisect.bisect_left(ordered, prefix)
    while i < len(ordered) and ordered[i].startswith(prefix):
        yield ordered[i]
        i += 1


def all_keys(events):
    keys = set()
    for _, ev in events:
        if "key" in ev:
            keys.add(ev["key"])
        keys.update(ev.get("keys", ()))
    return keys


def find_unlogged(events, keys):
    """Replay the log as it happened. Returns the starting content and the
    keys whose content changed without a logged write."""
    ordered = sorted(keys)
    start, now, bad = {}, {}, {}

    def saw(k, value, line):
        cur = now.get(k)
        if k not in now or (isinstance(cur, Unknown) and value is not None):
            start[k] = now[k] = value
        elif isinstance(cur, Unknown) or cur != value:
            bad.setdefault(k, line)
            now[k] = value

    for line, ev in events:
        kind, k = ev["ev"], ev.get("key")
        if kind == "init":
            start[k] = now[k] = ev["hash"]
        elif kind == "read":
            saw(k, ev["hash"], line)
        elif kind == "edit":
            saw(k, ev["before"], line)
            now[k] = ev["hash"]
        elif kind == "write":
            if k not in now:
                start[k] = Unknown(None)
            now[k] = ev["hash"]
        else:
            listed = set(ev["keys"])
            for k in under(ordered, ev["prefix"]):
                is_there = k in listed
                if k not in now:
                    start[k] = now[k] = Unknown(True) if is_there else None
                elif (now[k] is not None) != is_there:
                    bad.setdefault(k, line)
                    now[k] = Unknown(True) if is_there else None
    return start, bad


def replay(events, keys, start, skip):
    h = History()
    h.start = start
    written = {ev["key"] for _, ev in events if ev["ev"] in ("write", "edit")} - skip
    ordered = sorted(written)
    now = {k: (start[k], None, 0) for k in written}   # value, task, line
    looks = {}   # task -> {(key, what): (value, line, who wrote it, where)} not acted on yet
    known = {}   # task -> {key: (content, line)} last seen or written
    mixed = set()

    def look(task, k, what, value, line):
        """Looking again before acting replaces an earlier, different look."""
        for other in ("content", "name"):
            old = looks[task].get((k, other))
            if old and (old[0] != value if other == what else
                        (old[0] is not None if other == "content" else old[0]) !=
                        (value if other == "content" else value is not None)):
                del looks[task][k, other]
        looks[task].setdefault((k, what), (value, line, now[k][1], now[k][2]))
        if what == "content":
            known[task][k] = (value, line)
        elif k in known[task] and (known[task][k][0] is not None) != value:
            del known[task][k]      # it came or went; what is in it now was not seen

    def settle(task):
        """The task acts, or is done: what it last saw now counts."""
        for (k, what), (value, line, owner, where) in looks[task].items():
            own, views = h.net[task].get(k), h.views[task]
            held = own or views.get((k, "content"))
            if held:
                agree, since = fits(held[0], what, value, False), held[1]
            elif (k, "name") in views:
                agree, since = views[k, "name"][0] == (value if what == "name" else value is not None), views[k, "name"][1]
            else:
                agree = True
            if not agree:
                if (task, k) not in mixed:
                    mixed.add((task, k))
                    h.sure.append({"kind": "MIXED_VIEW", "tasks": [task, owner], "key": k,
                                   "lines": sorted({since, where, line})})
            elif not own:
                views.setdefault((k, what), (value, line))
        looks[task].clear()

    for line, ev in events:
        kind, k = ev["ev"], ev.get("key")
        if kind == "init":
            continue
        task = ev["task"]
        if task not in h.net:
            h.net[task], h.views[task], looks[task], known[task] = {}, {}, {}, {}
        if kind == "list":
            listed = set(ev["keys"])
            for k in under(ordered, ev["prefix"]):
                look(task, k, "name", k in listed, line)
            continue
        if k not in written:
            if kind != "read":
                settle(task)
            continue
        if kind == "read":
            look(task, k, "content", ev["hash"], line)
            continue
        settle(task)
        value, owner, where = now[k]
        last = known[task].get(k) or h.net[task].get(k) or h.views[task].get((k, "content"))
        if kind == "edit":
            if last is None:
                h.views[task][k, "content"] = (ev["before"], line)
            elif last[0] != ev["before"]:
                h.sure.append({"kind": "EDIT_OVER_UNSEEN", "tasks": [task, owner], "key": k,
                               "lines": sorted({last[1], where, line})})
        elif owner is not None and value not in (None, ev["hash"]) and (last is None or last[0] != value):
            h.notes.append({"kind": "OVERWROTE_UNSEEN", "tasks": [task, owner], "key": k,
                            "lines": [where, line]})
        h.net[task][k] = known[task][k] = (ev["hash"], line)
        now[k] = (ev["hash"], task, line)
    for task in looks:
        settle(task)
    h.final = {k: v[0] for k, v in now.items()}
    return h


# ---------------------------------------------------------------- judging

def fits(value, what, want, hopeful):
    """Would a task looking at this content have seen what it saw?"""
    if isinstance(value, Unknown):
        if what == "name" and value.present is not None:
            return value.present == want
        return hopeful and (value.present is None or want is not None)
    return (value is not None) == want if what == "name" else value == want


def must_edges(h, hopeful):
    """(before, after) -> evidence, for orders that hold in every explanation.
    Also returns views that no order can give."""
    writers = {}
    for t, net in h.net.items():
        for k, (v, line) in net.items():
            writers.setdefault(k, {})[t] = (v, line)
    edges, half = {}, []

    def add(a, b, key, why, lines):
        edges.setdefault((a, b), []).append({"before": a, "after": b, "key": key, "why": why, "lines": lines})

    for t, views in h.views.items():
        for (k, what), (want, line) in views.items():
            others = {s: w for s, w in writers[k].items() if s != t}
            makers = [s for s, w in others.items() if fits(w[0], what, want, hopeful)]
            at_start = fits(h.start[k], what, want, hopeful)
            if at_start and not makers:
                for s, w in others.items():
                    add(t, s, k, "saw it before the change", [line, w[1]])
            elif not at_start and len(makers) == 1:
                add(makers[0], t, k, "saw the result", [others[makers[0]][1], line])
            elif not at_start and not makers:
                half.append({"kind": "HALF_DONE", "tasks": [t] + sorted(others), "key": k, "lines": [line]})
    for k, who in writers.items():
        last = [t for t, w in who.items() if w[0] == h.final[k]]
        if len(last) == 1:
            for t, w in who.items():
                if t != last[0]:
                    add(t, last[0], k, "the later write is what remains", [w[1], who[last[0]][1]])
    return edges, half


def more_edges(h, edges, hopeful):
    """t saw what s left, so no other writer c of that key fits between them.
    When c is known to follow s it must follow t; when it precedes t, also s."""
    makers = {}
    for t, net in h.net.items():
        for k, (v, line) in net.items():
            makers.setdefault(k, []).append(t)
    seen_by, saw = {}, {}   # s -> [(t, key, line)] and t -> [(s, key, line)]
    for t, views in h.views.items():
        for (k, what), (want, line) in views.items():
            fit = [s for s in makers[k] if s != t and fits(h.net[s][k][0], what, want, hopeful)]
            if len(fit) == 1 and not fits(h.start[k], what, want, hopeful):
                seen_by.setdefault(fit[0], []).append((t, k, line))
                saw.setdefault(t, []).append((fit[0], k, line))
    todo = list(edges)
    for a, b in todo:       # grows while it is read
        if len(todo) > MAX_EDGES:
            break
        new = [((t, b), k, "saw an earlier version", [line, h.net[b][k][1]])
               for t, k, line in seen_by.get(a, ()) if t != b and k in h.net[b]]
        new += [((a, s), k, "its version was already replaced", [h.net[a][k][1], line])
                for s, k, line in saw.get(b, ()) if s != a and k in h.net[a]]
        for pair, k, why, lines in new:
            if pair not in edges:
                edges[pair] = [{"before": pair[0], "after": pair[1], "key": k, "why": why, "lines": lines}]
                todo.append(pair)
                if pair[::-1] in edges and lines[0] < lines[1]:
                    return


def lost_updates(h, edges, patched):
    """b looked at a key, a changed it, b wrote its own version over that.
    Not when b patched on top of the change: then a's work is still in there."""
    out = []
    for (a, b), why in edges.items():
        # Any reason about the key will do, except that b saw what a left.
        for k in dict.fromkeys(e["key"] for e in why if e["why"] != "saw the result"):
            if (b, k) in patched or k not in h.net[a]:
                continue
            lines = [h.net[a][k][1], h.net[b][k][1]]
            for back in edges.get((b, a), ()):
                if back["key"] == k and back["lines"][0] < lines[0] < lines[1]:
                    out.append({"kind": "LOST_UPDATE", "tasks": [a, b], "key": k, "lines": [back["lines"][0], *lines]})
    return out


def shortest_cycle(edges, tasks):
    """A cycle of must-edges as a list of tasks, or None. The shortest one,
    unless hundreds of tasks are tangled; then the best of the first tries."""
    for a, b in edges:
        if (b, a) in edges:
            return [a, b]
    after = {t: [] for t in tasks}
    left = dict.fromkeys(tasks, 0)
    for a, b in edges:
        after[a].append(b)
        left[b] += 1
    free = [t for t in tasks if not left[t]]
    while free:
        t = free.pop()
        del left[t]
        for b in after[t]:
            left[b] -= 1
            if not left[b]:
                free.append(b)
    best = None
    for tries, s in enumerate(left):
        if best and tries > 100:
            break
        came, line = {s: None}, [s]
        for t in line:
            if s in after[t]:
                path = [t]
                while came[path[-1]] is not None:
                    path.append(came[path[-1]])
                if best is None or len(path) < len(best):
                    best = path[::-1]
                break
            for b in after[t]:
                if b not in came:
                    came[b] = t
                    line.append(b)
    return best


def groups(h):
    """Tasks that share a written key, directly or through others."""
    parent = {t: t for t in h.net}

    def root(t):
        while parent[t] != t:
            parent[t] = parent[parent[t]]
            t = parent[t]
        return t

    first = {}
    for t in h.net:
        for k in set(h.net[t]) | {k for k, _ in h.views[t]}:
            parent[root(t)] = root(first.setdefault(k, t))
    out = {}
    for t in h.net:
        out.setdefault(root(t), []).append(t)
    return list(out.values())


def find_order(h, tasks, edges, hopeful, budget):
    """Try orders until one gives every task what it saw and leaves what was
    left. -> (order or None, steps used, gave up?)"""
    need = {t: set() for t in tasks}
    for a, b in edges:
        if b in need:
            need[b].add(a)
    state = {}
    order, undo, tried, steps = [], [], set(), 0

    def ready(t):
        if not need[t] <= placed:
            return False
        return all(fits(state.get(k, h.start[k]), what, want, hopeful)
                   for (k, what), (want, _) in h.views[t].items())

    def options():
        out = []
        for t in tasks:
            if t not in placed and ready(t):
                if not h.net[t]:
                    return iter([t])     # only looks: going first costs nothing
                out.append(t)
        return iter(out)

    placed = set()
    stack = [options()]
    while stack:
        if len(order) == len(tasks) and all(v == h.final[k] for k, v in state.items()):
            return order, steps, False
        t = next(stack[-1], None)
        if t is None:
            stack.pop()
            if order:
                placed.discard(order.pop())
                state = undo.pop()
            continue
        steps += len(tasks)
        if steps > budget:
            return None, steps, True
        undo.append(state)
        state = {**state, **{k: v[0] for k, v in h.net[t].items()}}
        order.append(t)
        placed.add(t)
        mark = (frozenset(placed), frozenset(state.items()))
        stack.append(iter(()) if mark in tried else options())
        tried.add(mark)
    return None, steps, False


def judge(h, hopeful, budget):
    """-> findings, order, gave up?"""
    edges, half = must_edges(h, hopeful)
    patched = {(f["tasks"][0], f["key"]) for f in h.sure if f["kind"] == "EDIT_OVER_UNSEEN"}

    def proof():
        found = h.sure + half + lost_updates(h, edges, patched)
        cycle = None if found else shortest_cycle(edges, list(h.net))
        if cycle:
            steps = [edges[t, cycle[(i + 1) % len(cycle)]][0] for i, t in enumerate(cycle)]
            found = [{"kind": "ORDER_CYCLE", "tasks": cycle, "key": steps[0]["key"],
                      "lines": sorted({n for s in steps for n in s["lines"]}), "steps": steps}]
        return found

    found = proof()
    if found:
        return found, None, False
    order = []
    for tasks in groups(h):
        # A short try first: most logs need no search at all.
        part, used, gave_up = find_order(h, tasks, edges, hopeful, min(budget, 2 * len(tasks) ** 2))
        if part is None:
            more_edges(h, edges, hopeful)
            found = proof()
            if found:
                return found, None, False
            if gave_up:
                part, used, gave_up = find_order(h, tasks, edges, hopeful, budget)
            if gave_up:
                return [], None, True
            if part is None:
                return [{"kind": "NO_ORDER", "tasks": tasks, "key": None, "lines": []}], None, False
        budget -= used
        order += part
    return [], order, False


def run(path, budget, fail_on_unseen):
    events, ended = load(path)
    keys = all_keys(events)
    start, bad = find_unlogged(events, keys)
    h = replay(events, keys, start, set(bad))
    unknown = [{"kind": "UNLOGGED_CHANGE", "key": k, "line": n} for k, n in sorted(bad.items())]
    unknown += [{"kind": "SAME_PLACE", "keys": pair} for pair in same_place(keys)]
    if not ended:
        unknown.append({"kind": "NO_END"})
    if len(h.net) < 2:
        unknown.append({"kind": "ONE_TASK"})
    findings, order, gave_up = judge(h, False, budget)
    if findings and any(isinstance(start[k], Unknown) for k in h.final):
        # Some starting content is unknown. Keep only what holds whatever it was.
        first = findings
        findings, order, gave_up = judge(h, True, budget)
        if not findings and not gave_up:
            unknown.append({"kind": "UNKNOWN_START", "keys": sorted(
                k for k in h.final if isinstance(start[k], Unknown)), "would_be": first})
    if gave_up:
        unknown.append({"kind": "TOO_MANY_ORDERS", "budget": budget})
    lost = {(f["tasks"][1], f["tasks"][0], f["key"]) for f in findings if f["kind"] == "LOST_UPDATE"}
    notes = [f for f in h.notes if (*f["tasks"], f["key"]) not in lost]
    if fail_on_unseen:
        findings, notes = findings + notes, []
    code = 1 if findings else 3 if unknown else 0
    touched = {}
    for t in h.net:
        for k in set(h.net[t]) | {k for k, _ in h.views[t]}:
            touched[k] = touched.get(k, 0) + 1
    return code, {
        "verdict": {0: "PASS", 1: "FAIL", 3: "UNKNOWN"}[code],
        "version": VERSION, "tasks": len(h.net), "keys": len(keys),
        "shared_keys": sum(n > 1 for n in touched.values()),
        "findings": findings, "notes": notes, "unknown": unknown,
        "order": order if code == 0 else None,
    }


# ---------------------------------------------------------------- output

def q(v):
    return json.dumps(v)


def explain(f):
    t, k = [q(x) for x in f["tasks"]], q(f["key"])
    at = "line " + ", ".join(map(str, f["lines"]))
    kind = f["kind"]
    if kind == "LOST_UPDATE":
        return "%s looked at %s, %s changed it, then %s wrote over it from the old copy (%s)" % (t[1], k, t[0], t[1], at)
    if kind == "EDIT_OVER_UNSEEN":
        return "%s patched %s, but %s had changed it since %s last saw it (%s)" % (t[0], k, t[1], t[0], at)
    if kind == "MIXED_VIEW":
        return "%s acted on one version of %s and then met another, from %s (%s)" % (t[0], k, t[1], at)
    if kind == "HALF_DONE":
        return "%s saw %s in a state its writer had not finished with (%s)" % (t[0], k, at)
    if kind == "OVERWROTE_UNSEEN":
        return "%s replaced %s, written by %s, without having seen that version (%s)" % (t[0], k, t[1], at)
    if kind == "NO_ORDER":
        return "tried every order of %s; none fits" % ", ".join(t)
    return "each must come before the next:" + "".join(
        "\n      %s before %s: %s, %s (line %d, %d)" % (
            q(s["before"]), q(s["after"]), q(s["key"]), s["why"], *s["lines"]) for s in f["steps"])


UNKNOWN_TEXT = {
    "UNLOGGED_CHANGE": lambda u: "%s changed without a logged write (noticed at line %d); this key was left out" % (q(u["key"]), u["line"]),
    "SAME_PLACE": lambda u: "%s and %s may be the same file" % tuple(map(q, u["keys"])),
    "NO_END": lambda u: "the log has no end event, so it may be cut short",
    "ONE_TASK": lambda u: "fewer than two tasks: nothing ran side by side",
    "UNKNOWN_START": lambda u: "depends on what was there before the run; add init events for: " + ", ".join(map(q, u["keys"])),
    "TOO_MANY_ORDERS": lambda u: "gave up searching; raise --budget (now %d)" % u["budget"],
}


def main(argv=None):
    p = argparse.ArgumentParser(description="Did tasks that ran side by side get in each other's way?")
    p.add_argument("log", help="JSONL log")
    p.add_argument("--json", action="store_true", help="print the report as JSON")
    p.add_argument("--fail-on-unseen", action="store_true",
                   help="also fail when a task replaces another's work without having seen it")
    p.add_argument("--budget", type=int, default=3000000, help="how much searching before giving up (default 3000000)")
    a = p.parse_args(argv)
    if a.budget < 1:
        p.error("--budget must be at least 1")
    try:
        code, r = run(a.log, a.budget, a.fail_on_unseen)
    except Bad as e:
        print("race-gate: bad input: %s" % e, file=sys.stderr)
        return 2
    if a.json:
        print(json.dumps(r, indent=1))
        return code
    print("%s  %d tasks, %d keys, %d touched by more than one task" % (r["verdict"], r["tasks"], r["keys"], r["shared_keys"]))
    for f in r["findings"]:
        print("  %s  %s" % (f["kind"], explain(f)))
    for u in r["unknown"]:
        print("  %s  %s" % (u["kind"], UNKNOWN_TEXT[u["kind"]](u)))
    for f in r["notes"]:
        print("  note %s  %s" % (f["kind"], explain(f)))
    if r["order"]:
        print("  same result as running: " + " -> ".join(map(q, r["order"])))
    return code


if __name__ == "__main__":
    sys.exit(main())
