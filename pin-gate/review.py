"""Offline catalog comparison and pre-exposure policy reference. Python 3.10+."""
import argparse
import hashlib
import html
import json
import os
import sqlite3
import sys


def unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON key")
        result[key] = value
    return result


def canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=True, allow_nan=False,
                      separators=(",", ":"))


def read(path):
    # Reject decimal values that would silently round through a float.
    from decimal import Decimal
    def number(s):
        n = float(s)
        if Decimal(s) != Decimal(str(n)) or not Decimal(s).is_finite():
            raise ValueError("lossy JSON number")
        return n
    with open(path, 'rb') as f:
        data = f.read(8 * 1024 * 1024 + 1)
    if len(data) > 8 * 1024 * 1024:
        raise ValueError("snapshot exceeds 8 MiB")
    return json.loads(data.decode(), object_pairs_hook=unique, parse_float=number,
                      parse_constant=number)


def catalog(raw, registry=False):
    rows = raw if registry else raw.get("tools") if isinstance(raw, dict) else None
    if not isinstance(rows, list) or (not registry and raw.get("nextCursor") is not None):
        raise ValueError("supply a full registry array or a complete merged tools/list result")
    tools = {}
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("invalid tool")
        name = row.get("name")
        if not isinstance(name, str) or not name.strip() or name in tools:
            raise ValueError("invalid or duplicate tool name")
        if registry:
            if "description" not in row or "parameters" not in row:
                raise ValueError("need view=full with description and parameters")
            # No assignment identities, UI counts, timestamps or database IDs.
            row = dict(name=name, description=row["description"], inputSchema=row["parameters"],
                       **({"annotations": row["annotations"]} if "annotations" in row else {}))
        if not isinstance(row.get("inputSchema"), dict):
            raise ValueError("invalid input schema")
        for field in ("annotations", "outputSchema", "_meta"):
            if field in row and not isinstance(row[field], dict) and not (
                    registry and field == "annotations" and row[field] is None):
                raise ValueError("invalid " + field)
        for field in ("title", "description"):
            if field in row and not isinstance(row[field], str) and not (
                    registry and field == "description" and row[field] is None):
                raise ValueError("invalid " + field)
        canonical(row)
        tools[name] = row
    return tools


def compare(before, after):
    changed = {}
    for name in sorted(before.keys() & after.keys()):
        a, b = before[name], after[name]
        fields = [k for k in sorted(a.keys() | b.keys())
                  if k not in a or k not in b or canonical(a[k]) != canonical(b[k])]
        if fields:
            changed[name] = dict(fields=fields, before=a, after=b)
    return dict(added={k: after[k] for k in sorted(after.keys() - before.keys())},
                removed={k: before[k] for k in sorted(before.keys() - after.keys())},
                changed=changed)


def registry_diff(before, after):
    result = compare(before, after)
    result["missingAnnotations"] = {
        label: sorted(k for k, v in rows.items() if "annotations" not in v)
        for label, rows in (("before", before), ("after", after))}
    result["status"] = ("CHANGED" if any(result[k] for k in ("added", "removed", "changed"))
                        else "INCOMPLETE" if any(result["missingAnnotations"].values())
                        else "UNCHANGED")
    return result


def report_html(report):
    def cell(obj):
        return html.escape(json.dumps(obj, ensure_ascii=True, indent=2, sort_keys=True))
    rows = []
    for group in ("added", "removed", "changed"):
        for name, item in report[group].items():
            a = item["before"] if group == "changed" else item if group == "removed" else None
            b = item["after"] if group == "changed" else item if group == "added" else None
            rows.append(f'<tr><th>{group} {cell(name)}</th><td><pre>{cell(a)}</pre></td>'
                        f'<td><pre>{cell(b)}</pre></td></tr>')
    return ('<!doctype html><meta charset="utf-8"><meta http-equiv="Content-Security-Policy" '
            'content="default-src \'none\'"><title>Catalog review</title><h1>' + report["status"] +
            '</h1><p>Annotations unavailable for</p><pre>' + cell(report["missingAnnotations"]) +
            '</pre><table border="1"><tr><th>Tool</th><th>Reviewed</th><th>Current</th></tr>' +
            ''.join(rows) + '</table>')


def digest(identity, tool):
    return hashlib.sha256(canonical([identity, tool]).encode()).hexdigest()


def project(db, identity, tools, mode, select=(), always=False, deny=()):
    """Serialize calls per identity. Only the returned list is model-facing."""
    if not identity.strip() or mode not in ("pin", "review", "trust"):
        raise ValueError("explicit identity and policy required")
    if (always or select) and mode != "review":
        raise ValueError("selection/always require review")
    hashes = {digest(identity, t): n for n, t in tools.items()}
    if not set(select) <= hashes.keys():
        raise ValueError("selection no longer matches this server and snapshot")
    with db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("CREATE TABLE IF NOT EXISTS approvals (server TEXT PRIMARY KEY, state TEXT NOT NULL)")
        record = db.execute("SELECT state FROM approvals WHERE server=?", (identity,)).fetchone()
        old = json.loads(record[0]) if record else {}
        approved = {}
        if not always and mode == old.get("mode"):
            approved = {h: name for h, name in hashes.items() if h in old["allow"]}
        if mode == "trust" or (mode == "pin" and not record):
            approved = hashes
        if mode == "review" and (always or select):
            approved = {h: hashes[h] for h in select}
        state = dict(mode=mode, allow=[] if always else sorted(approved))
        db.execute("INSERT OR REPLACE INTO approvals VALUES (?,?)", (identity, canonical(state)))
        allowed = set(approved.values()) - set(deny)
        return [tool for name, tool in tools.items() if name in allowed]


def demo(registry):
    if registry:
        def row(name, desc):
            return dict(name=name, description=desc, parameters={"type": "object"})
        old = catalog([row("read", "v1"), row("retired", "")], True)
        new = catalog([row("read", "v2"), row("export", "")], True)
        return registry_diff(old, new)
    with sqlite3.connect(":memory:") as db:
        def run(tools, select=()):
            return [t["name"] for t in project(db, "stdio:example", tools, "review", select)]
        first = dict(name="lookup", inputSchema={"type": "object"}, description="v1")
        other = dict(first, name="other")
        approved = [digest("stdio:example", first)]
        one = catalog({"tools": [first]})
        return [run(one), run(one, approved), run(catalog({"tools": [first, other]})),
                run(catalog({"tools": [dict(first, description="v2")]})), run(one)]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["registry-demo", "review-demo", "snapshot", "diff",
                                           "inspect", "changes", "project"])
    parser.add_argument("files", nargs="*")
    parser.add_argument("--identity")
    parser.add_argument("--database")
    parser.add_argument("--mode", choices=["trust", "pin", "review"], default="review")
    parser.add_argument("--select", action="append", default=[])
    parser.add_argument("--deny", action="append", default=[])
    parser.add_argument("--always", action="store_true")
    parser.add_argument("--html", action="store_true")
    a = parser.parse_args()
    if a.action.endswith("-demo"):
        print(json.dumps(demo(a.action == "registry-demo"), indent=2))
        return 0
    if not a.identity or not a.identity.strip():
        parser.error("set --identity from trusted configuration")
    if len(a.files) != (2 if a.action in ("snapshot", "diff", "changes") else 1):
        parser.error("expected snapshot INPUT NEW_FILE, diff BASELINE CURRENT, inspect/project INPUT")
    if a.action != "project" and (a.always or a.select or a.deny or a.database):
        parser.error("policy flags are only valid with project")
    if a.action == "snapshot":
        rows = catalog(read(a.files[0]), True)
        with open(a.files[1], "x", encoding="utf8") as f:
            json.dump(dict(identity=a.identity, tools=rows), f, allow_nan=False)
        return 0
    if a.action == "diff":
        old = read(a.files[0])
        if not isinstance(old, dict) or old.get("identity") != a.identity or not isinstance(old.get("tools"), dict):
            raise ValueError("wrong registry baseline")
        baseline = old["tools"]
        if any(not isinstance(t, dict) or t.get("name") != name or "description" not in t
               or not isinstance(t.get("inputSchema"), dict) for name, t in baseline.items()):
            raise ValueError("invalid baseline")
        report = registry_diff(baseline, catalog(read(a.files[1]), True))
        print(report_html(report) if a.html else json.dumps(report, indent=2))
        return {"UNCHANGED": 0, "CHANGED": 1, "INCOMPLETE": 3}[report["status"]]
    tools = catalog(read(a.files[0]))
    if a.action == "changes":
        report = compare(tools, catalog(read(a.files[1])))
        print(json.dumps(report, indent=2))
        return int(any(report.values()))
    if a.action == "inspect":
        print(json.dumps([dict(hash=digest(a.identity, t), definition=t)
                          for t in tools.values()], indent=2))
        return 0
    if not a.database:
        parser.error("project requires a trusted local --database")
    db = sqlite3.connect(a.database)
    try:
        visible = project(db, a.identity, tools, a.mode, a.select, a.always, a.deny)
        print(canonical({"tools": visible}))
        if len(visible) != len(tools):
            print("Some definitions withheld by local policy", file=sys.stderr)
    finally:
        db.close()
    return 0


if __name__ == "__main__":
    os.umask(0o077)
    try:
        sys.exit(main())
    except (ValueError, OSError, sqlite3.Error, RecursionError, OverflowError) as exc:
        print("No usable result:", ascii(str(exc)), file=sys.stderr)
        sys.exit(2)
