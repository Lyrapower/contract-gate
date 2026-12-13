"""Mutation check: break effect_gate.py one way at a time; the test suite must fail each time.
Runs on a temp copy; the original file is never changed. Exit 0 only if every mutant is caught."""
import os, shutil, subprocess, sys, tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
MUTANTS = [
    ("dup check off", "if n > 1:", "if n > 99:"),
    ("dup off-by-one", "if n > 1:", "if n > 2:"),
    ("ack-without-effect off", "if n == 0:", "if n == -1:"),
    ("id mismatch off", 'elif acked["id"] not in', 'elif "x" in'),
    ("ambiguous off", 'if status in ("missing", "unknown"):\n            if require_recovery:', 'if status in ("missing", "unknown"):\n            if False:'),
    ("truth flipped", 'truth = "done" if n >= 1 else "not_done"', 'truth = "done" if n >= 0 else "not_done"'),
    ("wrong status off", "if status != truth:", "if False:"),
    ("lost does not apply", "        cid = self._apply(args, idem_key)\n        if f == \"lost\":", "        if f == \"lost\":\n            raise ResponseLost('x')\n        cid = self._apply(args, idem_key)\n        if f == \"lost\":"),
    ("dup delivers once", "            self._apply(args, idem_key)\n            return", "            return"),
    ("idempotency ignored", "if idem_key is not None and idem_key in self.by_key:", "if False:"),
    ("no retry", "    for _ in range(attempts):", "    for _ in range(1):"),
    ("crash applies effect", 'if f == "crash":\n            raise', 'if f == "crash":\n            self._apply(args, idem_key)\n            raise'),
    ("bad result accepted", 'if not (isinstance(res, dict) and isinstance(res.get("id"), str)):', 'if False:'),
    ("adapter error swallowed", '            violations.append({"code": "ADAPTER_ERROR", "detail": "submit raised', '            pass  # {"code": "ADAPTER_ERROR", "detail": "submit raised'),
    ("exit code always 0", "return 0 if ok else 1", "return 0"),
    ("verdict always PASS", '"verdict": "PASS" if ok else "FAIL"', '"verdict": "PASS"'),
    ("unknown scenario accepted", "    if bad:\n", "    if False:\n"),
    ("missing submit accepted", 'if not callable(getattr(mod, "submit", None)):', 'if False:'),
    ("import error not bad input", "    except Exception as e:  # noqa: BLE001  import-time", "    except ArithmeticError as e:  # import-time"),
    ("status garbage accepted", '        elif status != "error":\n            violations.append', '        elif False:\n            violations.append'),
]


def main():
    src = open(os.path.join(HERE, "effect_gate.py")).read()
    survived = []
    for name, old, new in MUTANTS:
        if src.count(old) != 1:
            print("mutant %r: pattern found %d times" % (name, src.count(old)))
            return 2
        d = tempfile.mkdtemp()
        shutil.copytree(os.path.join(HERE, "examples"), os.path.join(d, "examples"))
        shutil.copy(os.path.join(HERE, "test_effect_gate.py"), d)
        with open(os.path.join(d, "effect_gate.py"), "w") as f:
            f.write(src.replace(old, new))
        r = subprocess.run([sys.executable, "-B", os.path.join(d, "test_effect_gate.py")],
                           capture_output=True, text=True, timeout=120)
        caught = r.returncode != 0
        print("%-28s %s" % (name, "caught" if caught else "SURVIVED"))
        if not caught:
            survived.append(name)
        shutil.rmtree(d)
    print("%d/%d caught" % (len(MUTANTS) - len(survived), len(MUTANTS)))
    return 0 if not survived else 1


if __name__ == "__main__":
    sys.exit(main())
