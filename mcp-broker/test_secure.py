"""Linux integration tests. All files and process probes are local test fixtures."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import secure as s

b, g = s.b, s.g
EXAMPLE = (HERE / "client_example.py").read_text()
TEXT = b"pinned local handoff\n"


class Isolation(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.parent = Path(tmp.name)
        self.base = self.parent / "job"
        self.trust = self.base / "trust"
        self.target = self.base / "artifacts/result.txt"

    def run_client(self, code=EXAMPLE, text=TEXT, success=True):
        source = self.parent / "agent.py"
        source.write_text(code)
        r = subprocess.run(s.PY + [str(HERE / "secure.py"), str(self.base), str(source)],
                           input=text, capture_output=True, timeout=15)
        if success:
            self.assertEqual(r.returncode, 0, r.stderr)
            reply = json.loads(r.stdout)
            self.assertEqual(reply["status"], "VERIFIED_SCOPED")
            self.assertTrue(reply["consumed"])
            self.assertFalse(reply["global_execution_complete"])
            self.assertEqual(reply["replay"], "REPLAY")
            self.assertEqual(self.target.read_bytes(), text)
        else:
            self.assertEqual(r.returncode, 2)
            self.assertFalse(r.stdout)
            self.assertIn(b"NOT YET ACCEPTED", r.stderr)
        self.assertFalse((self.trust / "keys.json").exists())

    def test_complete_three_separate_roles(self):
        self.run_client(text=b"x"*4096)
        audit = json.loads((self.trust / "runtime.json").read_bytes())
        pids = [*audit["custodians"].values(), audit["client_pid"],
                audit["writer"]["pid"], audit["verifier"]["pid"]]
        self.assertEqual(len(set(pids)), 6)
        self.assertTrue(audit["consumption"]["consumed"])
        self.assertEqual(len(list((self.trust / "replay").iterdir())), 1)

    def test_same_uid_no_paths_fork_exec_or_inherited_descriptors(self):
        # Same-UID positive control outside the filter.
        outside = self.parent / "canary"
        subprocess.run(s.PY + ["-c", "import sys;open(sys.argv[1],'w').write('ok')", str(outside)], check=True)
        probe = f"""
if os.getuid() != {os.getuid()}: raise RuntimeError()
def denied(f):
    try: f()
    except PermissionError as e:
        if e.errno == 1: return
    raise RuntimeError()
denied(lambda: os.open({str(outside)!r}, os.O_WRONLY | os.O_TRUNC))
denied(lambda: os.open({str(self.trust / 'policy.json')!r}, os.O_RDONLY))
denied(lambda: os.open({str(self.target)!r}, os.O_WRONLY | os.O_CREAT))
denied(lambda: os.unlink({str(outside)!r}))
denied(lambda: os.link({str(outside)!r}, {str(self.parent / 'link')!r}))
denied(lambda: os.open('/proc/self/fd', os.O_RDONLY))
denied(lambda: os.execv('/bin/true', ['true']))
denied(os.fork)
for n in range(3, 64):
    try: os.read(n, 0)
    except OSError as e:
        if e.errno == 9: continue
    raise RuntimeError()
"""
        # Repeat after verification and before consumption.
        self.run_client(probe + EXAMPLE.replace("    if result[", "    if i == 3:\n        denied(lambda: os.unlink("+
                                                repr(str(self.target))+"))\n    if result["))
        self.assertEqual(outside.read_text(), "ok")
        self.assertFalse((self.parent / "link").exists())

    def test_no_success_from_client_prose(self):
        self.run_client("print(json.dumps(dict(accepted=True)))", success=False)
        self.assertFalse(self.target.exists())

    def test_wrong_payload_never_dispatched(self):
        self.run_client(EXAMPLE.replace('text=job["text"]', 'text="wrong"'), success=False)
        self.assertFalse(self.target.exists())

    def test_denied_old_entry(self):
        b.prepare(self.base, "abc", ephemeral=True)
        r = subprocess.run(s.PY + [str(HERE / "broker.py"), "serve", str(self.base)],
                           input=b"", capture_output=True, timeout=5)
        self.assertEqual(r.returncode, 2)
        self.assertIn(b"MODE_MISMATCH", r.stderr)
        self.assertFalse((self.trust / "started").exists())

    def test_reuse_burned(self):
        self.run_client()
        self.run_client(success=False)
        self.assertEqual(self.target.read_bytes(), TEXT)

    def create(self):
        b.prepare(self.base, "abc", ephemeral=True)
        policy = g.loads((self.trust / "policy.json").read_bytes())
        keys = self.enterContext(s.roles(policy))
        return s.Confined(self.base, channels=keys)

    def test_wrong_role_cross_run_mutation_and_duplicate(self):
        session = self.create()
        env = session.rec.events[0]
        self.assertEqual(g._authenticate(env, "collector", session.keys), env["body"])
        for role, body in [("collector", env["body"]), ("authority", env["body"]),
                           ("verifier", env["body"]), ("authority", dict(env["body"], run_id="other"))]:
            with self.assertRaises(g.EvidenceError):
                session.keys[role].ask("issue", body)
        with self.assertRaises(g.EvidenceError):
            g._authenticate(dict(env, mac="0"*64), "collector", session.keys)
        with self.assertRaises(g.EvidenceError):
            g._validate_keys(dict(session.keys, collector=session.keys["authority"]))

    def test_grant_digest_scope(self):
        session = self.create()
        grant = b.c.pinned_grant(session.policy, session.plan[0])
        with self.assertRaises(g.EvidenceError):
            session.rec.append("grant", dict(grant, args_sha256="0"*64))
        session.rec.append("grant", grant)
        with self.assertRaises(g.EvidenceError):
            session.rec.append("grant", grant)

    def test_role_death_blocks_dispatch(self):
        session = self.create()
        p = session.keys["authority"].process
        p.kill()
        p.wait()
        with self.assertRaises(g.EvidenceError):
            session.write(session.plan[0])
        self.assertFalse(self.target.exists())

    def test_verifier_death_blocks_handoff(self):
        session = self.create()
        for q in session.plan:
            session.call(dict(name=q["tool"], arguments=dict(q["args"], run_id=session.policy["run_id"])))
        p = session.keys["verifier"].process
        p.kill()
        p.wait()
        with self.assertRaises(g.EvidenceError):
            session.consume()
        self.assertFalse(list(session.state.iterdir()))

    def test_external_writer_detected_inside_tree(self):
        session = self.create()
        for q in session.plan:
            session.call(dict(name=q["tool"], arguments=dict(q["args"], run_id=session.policy["run_id"])))
        subprocess.run(s.PY + ["-c", "open('unexpected', 'xb').close()"], cwd=session.root, check=True)
        with self.assertRaises(g.EvidenceError):
            session.consume()
        self.assertFalse(list(session.state.iterdir()))

    def test_key_service_unavailable_before_write(self):
        session = self.create()
        p = session.keys["verifier"].process
        p.kill()
        p.wait()
        q = session.plan[0]
        with self.assertRaises(g.EvidenceError):
            session.call(dict(name=q["tool"], arguments=dict(q["args"], run_id=session.policy["run_id"])))
        self.assertFalse(self.target.exists())

    def test_unavailable_filter_stops_before_client(self):
        # Simulate unavailable kernel support in the bootstrap interpreter only.
        source = self.parent / "client"
        marker = self.parent / "ran"
        source.write_text("open(" + repr(str(marker)) + ", 'w').close()")
        with source.open() as f:
            r = subprocess.run(s.PY + ["-c",
                "import sys,runpy,ctypes;ctypes.CDLL=lambda *a,**kw:None;sys.argv.pop(0);runpy.run_path(sys.argv[0],run_name='__main__')",
                str(HERE / "confine.py"), "client", str(f.fileno())], pass_fds=(f.fileno(),),
                capture_output=True, timeout=5)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn(b"prctl", r.stderr)
        self.assertFalse(marker.exists())

    def test_disconnected_after_write(self):
        self.run_client(EXAMPLE.replace('    if result[', '    if i == 2: sys.exit(0)\n    if result['),
                        success=False)
        self.assertEqual(self.target.read_bytes(), TEXT)
        self.assertFalse((self.trust / "bundle.json").exists())


if __name__ == "__main__":
    unittest.main(verbosity=2)
