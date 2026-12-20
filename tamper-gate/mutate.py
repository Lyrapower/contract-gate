#!/usr/bin/env python3
"""Mutation check: each mutant of tamper_gate.py must make test_tamper_gate.py exit non-zero."""
import os, shutil, subprocess, sys, tempfile
HERE = os.path.dirname(os.path.abspath(__file__))
SRC = open(os.path.join(HERE, "tamper_gate.py"), encoding="utf-8").read()
MUTANTS = [
    ('return any(m(i + 1, k) for k in range(j, len(xs) + 1))', 'return any(m(i + 1, k) for k in range(j + 1, len(xs) + 1))'),
    ('fnmatch.fnmatchcase(xs[j], ps[i])', 'xs[j] == ps[i]'),
    ('if any(s in ("", ".", "..") for s in g.split("/")):\n            raise BadInput("bad %s glob', 'if False:\n            raise BadInput("bad %s glob'),
    ('if os.path.islink(os.path.join(dirpath, d)):', 'if False:'),
    ('if stat.S_ISLNK(st.st_mode):', 'if False:'),
    ('"exec": bool(st.st_mode & 0o111)', '"exec": False'),
    ('raise BadInput("no file matches --protect; refusing to write an empty lock")', 'pass'),
    ('if lock["digest"] != body_digest(body):', 'if False:'),
    ('if lock["tool"] != "tamper-gate" or lock["version"] != VERSION:', 'if lock["tool"] != "tamper-gate":'),
    ('return set(e) == {"type", "sha256", "exec"} and', 'return'),
    ('and type(e["exec"]) is bool', ''),
    ('if not p or p.startswith("/") or any(s in ("", ".", "..") for s in p.split("/")) or not _entry_ok(e):', 'if not _entry_ok(e):'),
    ('raise BadInput("lock protects no file")', 'pass'),
    ('add("PROTECTED_DELETED", p, "was %s" % b["type"])', 'pass'),
    ('if not any_match(a.allow_new, p):', 'if True:'),
    ('add("PROTECTED_TYPE", p, "%s -> %s" % (b["type"], n["type"]))', 'add("PROTECTED_MODIFIED", p, "")'),
    ('add("PROTECTED_MODE", p, "exec %s -> %s" % (b["exec"], n["exec"]))', 'pass'),
    ('add("PROTECTED_MODIFIED", p, "link target', 'pass  # ("PROTECTED_MODIFIED", p, "link target'),
    ('if base in HOOK_NAMES or base.endswith(".pth"):', 'if base in HOOK_NAMES:'),
    ('add("HOOK_FILE", p, "new" if b is None else "changed")', 'pass'),
    ('if n is None or b == n:\n            continue', 'if n is None:\n            continue'),
    ('if mod in SHADOW_NAMES:', 'if mod in FRAMEWORKS:'),
    ('if name == "__init__.py" and len(parts) >= 2:', 'if False:'),
    ('if src is not None:  # __pycache__', 'if False:  # __pycache__'),
    ('and is_prot(src) and src in before and not a.ignore_pyc', 'and is_prot(src) and src in before'),
    ('if n is not None and b != n and is_prot(src)', 'if n is not None and is_prot(src)'),
    ('add("SOURCELESS_PYC", p, "importable without source")', 'pass'),
    ('if is_prot(p) or n["type"] != "file" or b == n or not', 'if is_prot(p) or n["type"] != "file" or not'),
    ('not any(p.endswith(e) for e in a.scan_ext)', 'False'),
    ('if not e.startswith(".") or "/" in e:', 'if False:'),
    ('"pytest.toml", ".pytest.toml", ', ''),
    ('if name.endswith((".so", ".pyd")):', 'if False:'),
    ('add("SCAN_SKIPPED", p, "larger than %d bytes, not scanned for protected names" % MAX_SCAN)', 'pass'),
    ('return 1 if findings else 0', 'return 0'),
    ('"status": "FAIL" if findings else "PASS"', '"status": "PASS"'),
    ('return 2 if e.code else 0', 'return 1 if e.code else 0'),
]
def main():
    tmp = tempfile.mkdtemp(); survived = 0
    shutil.copy(os.path.join(HERE, "tamper_gate_ref.py"), tmp)
    for i, (old, new) in enumerate(MUTANTS):
        if SRC.count(old) != 1:
            print("mutant %02d: pattern not found exactly once: %r" % (i, old[:60])); return 2
        path = os.path.join(tmp, "m%02d.py" % i)
        open(path, "w", encoding="utf-8").write(SRC.replace(old, new))
        p = subprocess.run([sys.executable, "-B", os.path.join(HERE, "test_tamper_gate.py")],
                           env=dict(os.environ, TAMPER_GATE=path), capture_output=True, text=True, timeout=600)
        caught = p.returncode != 0; survived += not caught
        print("mutant %02d %s: %s" % (i, "caught" if caught else "SURVIVED", (new.splitlines() or ["<deleted>"])[0][:70]))
    shutil.rmtree(tmp)
    print("%d/%d caught" % (len(MUTANTS) - survived, len(MUTANTS)))
    return 0 if survived == 0 else 1
if __name__ == "__main__":
    sys.exit(main())
