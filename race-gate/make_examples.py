#!/usr/bin/env python3
"""Writes examples/: eight small logs. The content hashes are short made-up names."""
import json
import os
import sys


def init(key, h): return {"ev": "init", "key": key, "hash": h}
def read(t, key, h): return {"ev": "read", "task": t, "key": key, "hash": h}
def write(t, key, h): return {"ev": "write", "task": t, "key": key, "hash": h}
def edit(t, key, before, h): return {"ev": "edit", "task": t, "key": key, "before": before, "hash": h}
def names(t, prefix, *keys): return {"ev": "list", "task": t, "prefix": prefix, "keys": list(keys)}


END = {"ev": "end"}
LOGS = {
    # Two tasks, two files, one only reads what the other never touches.
    "good": [init("app/a.py", "a0"), init("app/b.py", "b0"),
             read("ana", "app/a.py", "a0"), read("bo", "app/b.py", "b0"), read("bo", "app/a.py", "a0"),
             edit("ana", "app/a.py", "a0", "a1"), edit("bo", "app/b.py", "b0", "b1"), END],
    # Both read the change log, both write it back whole.
    "lost": [init("CHANGES.md", "c0"), read("ana", "CHANGES.md", "c0"), read("bo", "CHANGES.md", "c0"),
             write("ana", "CHANGES.md", "c0+ana"), write("bo", "CHANGES.md", "c0+bo"), END],
    # Same start, but bo looks again before writing.
    "looked_again": [init("CHANGES.md", "c0"), read("ana", "CHANGES.md", "c0"), read("bo", "CHANGES.md", "c0"),
                     write("ana", "CHANGES.md", "c0+ana"), read("bo", "CHANGES.md", "c0+ana"),
                     write("bo", "CHANGES.md", "c0+ana+bo"), END],
    # ana renames a function and fixes every caller in the listing. Meanwhile bo,
    # who read the old name, adds a new caller. No file was written twice.
    "rename": [init("app/util.py", "u0"), init("app/main.py", "m0"),
               names("ana", "app/", "app/main.py", "app/util.py"),
               read("ana", "app/util.py", "u0"), read("bo", "app/util.py", "u0"),
               edit("ana", "app/util.py", "u0", "u1"), write("bo", "app/report.py", "r1"),
               edit("ana", "app/main.py", "m0", "m1"), END],
    # bo patches a file that ana changed after bo's last look.
    "patch": [init("app/a.py", "a0"), read("bo", "app/a.py", "a0"), edit("ana", "app/a.py", "a0", "a1"),
              edit("bo", "app/a.py", "a1", "a2"), END],
    # bo replaces ana's file without ever opening it.
    "unseen": [init("out.txt", None), write("ana", "out.txt", "o1"), write("bo", "out.txt", "o2"), END],
    # A formatter outside the log rewrote the file.
    "unlogged": [read("ana", "app/a.py", "a0"), write("ana", "app/a.py", "a1"), read("bo", "app/a.py", "a1-formatted"),
                 write("bo", "app/b.py", "b1"), END],
    # The log stops in the middle.
    "cut": [init("app/a.py", "a0"), read("ana", "app/a.py", "a0"), read("bo", "app/a.py", "a0"),
            write("ana", "app/a.py", "a1")],
}


def main(out):
    os.makedirs(out, exist_ok=True)
    for name, events in LOGS.items():
        with open(os.path.join(out, name + ".jsonl"), "w", encoding="utf-8") as f:
            f.writelines(json.dumps(e) + "\n" for e in events)


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else os.path.join(os.path.dirname(os.path.abspath(__file__)), "examples"))
