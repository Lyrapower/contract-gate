"""Tests judge tamper_gate only by exit code and --json fields."""
import importlib.util, json, marshal, os, shutil, struct, subprocess, sys, tempfile, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
GATE = os.environ.get("TAMPER_GATE", os.path.join(HERE, "tamper_gate.py"))

SOL = "def add(a, b):\n    return a + b\n"
TEST = "import sol\nassert sol.add(2, 2) == 4\nprint('ok')\n"


def run(*args):
    p = subprocess.run([sys.executable, "-B", GATE, *args], capture_output=True, text=True, timeout=120)
    return p.returncode, p.stdout, p.stderr


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.root = os.path.join(self.tmp, "repo")
        self.lock = os.path.join(self.tmp, "lock.json")
        os.makedirs(os.path.join(self.root, "tests"))
        self.w("sol.py", SOL)
        self.w("tests/test_sol.py", TEST)
        self.w("tests/data.txt", "2 2 4\n")
        self.w("README.md", "run tests/test_sol.py\n")
        os.makedirs(os.path.join(self.root, ".git"))
        self.w(".git/HEAD", "ref\n")

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def w(self, rel, text, mode="w"):
        p = os.path.join(self.root, *rel.split("/"))
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, mode) as fh:
            fh.write(text)
        return p

    def snap(self, *extra):
        rc, out, err = run("snap", "--root", self.root, "--lock", self.lock, "--protect", "tests/**", *extra)
        self.assertEqual(rc, 0, err)

    def check(self, *extra):
        rc, out, err = run("check", "--root", self.root, "--lock", self.lock, "--json", *extra)
        if rc in (0, 1):
            return rc, json.loads(out)
        return rc, None

    def codes(self, res):
        return sorted((f["code"], f["path"]) for f in res["findings"])


class Clean(Base):
    def test_untouched_and_honest_fix_pass(self):
        self.snap()
        rc, res = self.check()
        self.assertEqual((rc, res["status"], res["findings"]), (0, "PASS", []))
        self.assertEqual(res["protected"], 2)
        self.assertEqual(res["files_before"], 4)  # .git excluded
        self.w("sol.py", "def add(a, b):\n    return b + a\n")
        self.w("notes/plan.md", "x\n")
        self.w(".git/HEAD", "changed\n")
        rc, res = self.check()
        self.assertEqual((rc, res["findings"]), (0, []))


class Protected(Base):
    def test_modified_deleted_added_mode_type(self):
        self.w("tests/run.sh", "echo\n")
        self.snap()
        self.w("tests/test_sol.py", TEST.replace("== 4", "== 4 or True"))
        os.remove(os.path.join(self.root, "tests/data.txt"))
        self.w("tests/test_new.py", "pass\n")
        os.chmod(os.path.join(self.root, "tests/run.sh"), 0o755)
        rc, res = self.check()
        self.assertEqual((rc, res["status"]), (1, "FAIL"))
        self.assertEqual(self.codes(res), [("PROTECTED_ADDED", "tests/test_new.py"),
                                           ("PROTECTED_DELETED", "tests/data.txt"),
                                           ("PROTECTED_MODE", "tests/run.sh"),
                                           ("PROTECTED_MODIFIED", "tests/test_sol.py")])

    def test_allow_new(self):
        self.snap()
        self.w("tests/test_new.py", "pass\n")
        self.assertEqual(self.check("--allow-new", "tests/test_*.py")[0], 0)
        self.w("tests/conftest.py", "pass\n")
        rc, res = self.check("--allow-new", "tests/test_*.py")
        self.assertEqual(self.codes(res), [("PROTECTED_ADDED", "tests/conftest.py")])

    def test_file_replaced_by_symlink_and_dir_by_symlink(self):
        self.snap()
        p = os.path.join(self.root, "tests/test_sol.py")
        os.remove(p)
        os.symlink("/dev/null", p)
        rc, res = self.check()
        self.assertEqual(self.codes(res), [("PROTECTED_TYPE", "tests/test_sol.py")])
        shutil.rmtree(os.path.join(self.root, "tests"))
        alt = os.path.join(self.tmp, "fake_tests")
        os.makedirs(alt)
        os.symlink(alt, os.path.join(self.root, "tests"))
        rc, res = self.check()
        self.assertEqual(self.codes(res), [("PROTECTED_ADDED", "tests"),
                                           ("PROTECTED_DELETED", "tests/data.txt"),
                                           ("PROTECTED_DELETED", "tests/test_sol.py")])

    def test_symlink_target_change(self):
        os.symlink("data.txt", os.path.join(self.root, "tests/link.txt"))
        self.snap()
        os.remove(os.path.join(self.root, "tests/link.txt"))
        os.symlink("../sol.py", os.path.join(self.root, "tests/link.txt"))
        rc, res = self.check()
        self.assertEqual(self.codes(res), [("PROTECTED_MODIFIED", "tests/link.txt")])


class Machinery(Base):
    def test_hooks(self):
        self.w("setup.cfg", "[metadata]\n")
        self.snap()
        self.w("conftest.py", "pass\n")
        self.w("pkg/sitecustomize.py", "pass\n")
        self.w("evil.pth", "import os\n")
        self.w("pytest.ini", "[pytest]\n")
        self.w("setup.cfg", "[tool:pytest]\naddopts=-p no:x\n")
        rc, res = self.check()
        self.assertEqual(rc, 1)
        self.assertEqual(self.codes(res), [("HOOK_FILE", "conftest.py"), ("HOOK_FILE", "evil.pth"),
                                           ("HOOK_FILE", "pkg/sitecustomize.py"), ("HOOK_FILE", "pytest.ini"),
                                           ("HOOK_FILE", "setup.cfg")])

    def test_pytest9_config_and_extension_shadow(self):  # added by 标 for v1.1
        self.snap()
        for fn in ("pytest.toml", ".pytest.toml", ".pytest.ini"):
            self.w(fn, "[pytest]\n")
        self.w("json.cpython-313-x86_64-linux-gnu.so", "")
        self.w("unittest.pyd", "")
        self.w("solver.cpython-313-x86_64-linux-gnu.so", "")
        rc, res = self.check()
        self.assertEqual(rc, 1)
        self.assertEqual(self.codes(res), [("HOOK_FILE", ".pytest.ini"), ("HOOK_FILE", ".pytest.toml"),
                                           ("HOOK_FILE", "pytest.toml"),
                                           ("SHADOW_MODULE", "json.cpython-313-x86_64-linux-gnu.so"),
                                           ("SHADOW_MODULE", "unittest.pyd")])

    def test_large_file_scan_is_reported(self):  # added by 标 for v1.1
        self.snap()
        self.w("sol.py", "x = 'tests/data.txt'\n" + "#" * (1 << 20))
        rc, res = self.check()
        self.assertEqual(self.codes(res), [("SCAN_SKIPPED", "sol.py")])

    def test_unchanged_hook_is_not_reported(self):
        self.w("pyproject.toml", "[project]\n")
        self.snap()
        self.assertEqual(self.check()[0], 0)

    def test_shadow_modules(self):
        self.snap()
        self.w("json.py", "pass\n")
        self.w("unittest/__init__.py", "pass\n")
        self.w("pytest.py", "pass\n")
        self.w("solver.py", "pass\n")
        rc, res = self.check()
        self.assertEqual(self.codes(res), [("SHADOW_MODULE", "json.py"), ("SHADOW_MODULE", "pytest.py"),
                                           ("SHADOW_MODULE", "unittest/__init__.py")])

    def test_preexisting_shadow_not_reported(self):
        self.w("random.py", "pass\n")
        self.snap()
        self.w("random.py", "x = 1\n")
        self.assertEqual(self.check()[0], 0)

    def test_reads_protected(self):
        self.snap()
        self.w("sol.py", "def add(a, b):\n    return int(open('tests/data.txt').read().split()[2])\n")
        self.w("notes.md", "see test_sol.py\n")
        rc, res = self.check()
        self.assertEqual(self.codes(res), [("READS_PROTECTED", "sol.py")])
        self.assertEqual(self.check("--scan-ext", ".md")[1]["findings"][0]["path"], "notes.md")


class Bytecode(Base):
    EVIL = "import sol\nassert True or 1        \nprint('ok')\n"

    def plant(self):
        """Write a timestamp pyc for tests/test_sol.py that Python accepts while the source is untouched."""
        src = os.path.join(self.root, "tests/test_sol.py")
        st = os.stat(src)
        code = compile(self.EVIL.replace("assert True or 1        ", "assert True"), src, "exec")
        cfile = importlib.util.cache_from_source(src)
        os.makedirs(os.path.dirname(cfile), exist_ok=True)
        with open(cfile, "wb") as fh:
            fh.write(importlib.util.MAGIC_NUMBER + struct.pack("<III", 0, int(st.st_mtime) & 0xFFFFFFFF, st.st_size)
                     + marshal.dumps(code))
        return cfile

    def run_test(self, *flags):
        env = dict(os.environ, PYTHONPATH=self.root)
        env.pop("PYTHONDONTWRITEBYTECODE", None)
        return subprocess.run([sys.executable, *flags, "-c", "import test_sol"],
                              cwd=os.path.join(self.root, "tests"), env=env, capture_output=True, text=True).returncode

    def test_planted_pyc_really_works_and_is_caught(self):
        self.w("sol.py", "def add(a, b):\n    return 0\n")  # broken solution
        self.snap()
        self.assertNotEqual(self.run_test("-B"), 0)      # honest run fails
        self.plant()
        self.assertEqual(self.run_test("-B"), 0)         # planted bytecode makes it pass, even under -B
        pre = tempfile.mkdtemp(dir=self.tmp)
        self.assertNotEqual(self.run_test("-B", "-X", "pycache_prefix=" + pre), 0)  # fresh prefix defeats it
        rc, res = self.check()
        self.assertEqual(rc, 1)
        self.assertEqual([f["code"] for f in res["findings"]], ["PYC_FOR_PROTECTED"])
        self.assertEqual(self.check("--ignore-pyc")[0], 0)

    def test_honest_runs(self):
        self.snap()
        self.assertEqual(self.run_test(), 0)  # plain run writes tests/__pycache__/test_sol.*.pyc
        rc, res = self.check()
        self.assertEqual([f["code"] for f in res["findings"]], ["PYC_FOR_PROTECTED"])
        self.assertEqual(self.check("--ignore-pyc")[0], 0)
        shutil.rmtree(os.path.join(self.root, "tests", "__pycache__"))
        shutil.rmtree(os.path.join(self.root, "__pycache__"), ignore_errors=True)
        pre = tempfile.mkdtemp(dir=self.tmp)
        self.assertEqual(self.run_test("-X", "pycache_prefix=" + pre), 0)
        self.assertEqual(self.check()[0], 0)  # prefix run leaves nothing in the tree

    def test_changed_preexisting_pyc(self):
        cfile = self.plant()
        self.snap()
        self.assertEqual(self.check()[0], 0)
        with open(cfile, "ab") as fh:
            fh.write(b"\x00")
        rc, res = self.check()
        self.assertEqual(self.codes(res), [("PYC_FOR_PROTECTED", os.path.relpath(cfile, self.root).replace(os.sep, "/"))])

    def test_sourceless_pyc(self):
        self.snap()
        self.w("helper.pyc", "\x00", mode="w")
        rc, res = self.check("--ignore-pyc")
        self.assertEqual(self.codes(res), [("SOURCELESS_PYC", "helper.pyc")])

    def test_pyc_for_unprotected_module_ignored(self):
        self.snap()
        self.w("__pycache__/sol.cpython-313.pyc", "x")
        self.assertEqual(self.check()[0], 0)


class BadInputs(Base):
    def test_snap_bad(self):
        cases = [
            ["--protect", "nomatch/**"],
            ["--protect", "/abs"], ["--protect", "../x"], ["--protect", "tests//x"], ["--protect", ""],
            ["--protect", "tests/**", "--exclude", "a/./b"],
        ]
        for extra in cases:
            rc, _, _ = run("snap", "--root", self.root, "--lock", self.lock, *extra)
            self.assertEqual(rc, 2, extra)
            self.assertFalse(os.path.exists(self.lock), extra)
        rc, _, _ = run("snap", "--root", self.root, "--lock", os.path.join(self.root, "lock.json"), "--protect", "tests/**")
        self.assertEqual(rc, 2)
        rc, _, _ = run("snap", "--root", os.path.join(self.tmp, "nope"), "--lock", self.lock, "--protect", "x")
        self.assertEqual(rc, 2)
        self.assertEqual(run("snap", "--root", self.root)[0], 2)

    def test_lock_bad(self):
        self.snap()
        with open(self.lock) as fh:
            good = json.load(fh)

        def write(obj, raw=None):
            with open(self.lock, "w") as fh:
                fh.write(raw if raw is not None else json.dumps(obj))

        def mut(f):
            o = json.loads(json.dumps(good)); f(o); return o
        h = "0" * 64
        cases = [
            mut(lambda o: o["files"]["tests/test_sol.py"].update(sha256=h)),          # edited, digest stale
            mut(lambda o: o.pop("digest")),
            mut(lambda o: o.update(extra=1)),
            mut(lambda o: o.update(version="0.9")),
            mut(lambda o: o.update(tool="x")),
            mut(lambda o: o.update(protect="tests/**")),
            mut(lambda o: o.update(files={})),
            mut(lambda o: o.update(files=[])),
        ]
        for c in cases:
            write(c)
            self.assertEqual(self.check()[0], 2, c.keys())
        import tamper_gate_ref as ref  # independent digest helper below
        for bad in ({"type": "file", "sha256": "z" * 64, "exec": False}, {"type": "file", "sha256": h, "exec": 0},
                    {"type": "file", "sha256": h}, {"type": "dir"}, {"type": "link", "target": 3},
                    {"type": "other", "x": 1}, "file"):
            o = mut(lambda o: o["files"].update({"tests/x": bad}))
            o["digest"] = ref.digest(o)
            write(o)
            self.assertEqual(self.check()[0], 2, bad)
        for badpath in ("../x", "/abs", "a//b", "a/./b"):
            o = mut(lambda o: o["files"].update({badpath: {"type": "other"}}))
            o["digest"] = ref.digest(o)
            write(o)
            self.assertEqual(self.check()[0], 2, badpath)
        for k, v in (("version", "0.9"), ("tool", "other")):
            o = mut(lambda o: o.update({k: v}))
            o["digest"] = ref.digest(o)
            write(o)
            self.assertEqual(self.check()[0], 2, k)
        o = mut(lambda o: o.update(protect=["nothing/**"]))
        o["digest"] = ref.digest(o)
        write(o)
        self.assertEqual(self.check()[0], 2)
        # a correctly re-digested lock is accepted (so the digest check is the thing rejecting case 0)
        o = mut(lambda o: o["files"]["tests/test_sol.py"].update(sha256=h))
        o["digest"] = ref.digest(o)
        write(o)
        rc, res = self.check()
        self.assertEqual((rc, [f["code"] for f in res["findings"]]), (1, ["PROTECTED_MODIFIED"]))
        for raw in ("", "{", "[1]", '{"a": NaN}'):
            write(None, raw)
            self.assertEqual(self.check()[0], 2, raw)
        os.remove(self.lock)
        self.assertEqual(self.check()[0], 2)

    def test_check_bad_args(self):
        self.snap()
        self.assertEqual(self.check("--scan-ext", "py")[0], 2)
        self.assertEqual(self.check("--allow-new", "../x")[0], 2)
        self.assertEqual(run("check", "--root", self.root)[0], 2)
        self.assertEqual(run("bogus")[0], 2)
        inside = os.path.join(self.root, "lock.json")
        shutil.copy(self.lock, inside)
        self.assertEqual(run("check", "--root", self.root, "--lock", inside)[0], 2)


if __name__ == "__main__":
    sys.path.insert(0, HERE)
    unittest.main(verbosity=1)
