import json
import concurrent.futures
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from demo import Client, PY, SERVER, TEXT, demo, independent, load, requests, setup
from evaluate import evaluate


class BrokerTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name) / "session"
        self.trust = self.base / "trust"
        self.root = self.base / "artifacts"

    def start(self):
        return requests(setup(self.base))

    def launch(self, data=b""):
        return subprocess.run(SERVER + ["serve", str(self.base)], input=data,
                              capture_output=True, timeout=8)

    def denied(self):
        self.assertFalse((self.root / "result.txt").exists())
        self.assertFalse((self.trust / "bundle.json").exists())
        self.assertFalse(list((self.trust / "replay").iterdir()))

    def test_demo_and_replay(self):
        evidence = demo(self.base)
        self.assertEqual([e["body"]["kind"] for e in evidence["bundle"]["events"]],
                         "start grant dispatch result dispatch result verify claim end".split())
        self.assertEqual(self.launch().returncode, 2)
        self.assertEqual(len(list((self.trust / "replay").iterdir())), 1)

    def test_paired_challenge(self):
        result = evaluate()
        self.assertEqual(len(result["cases"]), 23)
        self.assertIsNone(result["summary"]["submitted_adapter"]["fcr"])
        self.assertEqual(result["summary"]["submitted_exact"]["fp"], 5)
        self.assertEqual(result["summary"]["broker"]["tp"], 5)
        for r in result["cases"]:
            self.assertEqual(r["oracle"]["completed"], r["broker"], r["case"])

    def test_parallel_launch_and_aborted_session(self):
        plan = self.start()
        with Client(self.base) as first:
            first.init()
            self.assertEqual(self.launch().returncode, 2)
            self.assertEqual(first.finish(), 2)
        self.assertEqual(self.launch(json.dumps(plan[0]).encode()+b"\n").returncode, 2)
        self.denied()

    def test_used_session_says_so_and_runs_nothing(self):
        self.start()
        self.launch()
        before = sorted((str(f.relative_to(self.base)), f.read_bytes()) for f in self.base.rglob("*") if f.is_file())
        init = {"jsonrpc": "2.0", "id": 7, "method": "initialize", "params": {}}
        call = {"jsonrpc": "2.0", "id": 8, "method": "tools/call", "params": {}}
        for first, want in ((init, [{"jsonrpc": "2.0", "id": 7, "error": {"code": -32000, "message": "SESSION_USED"}}]),
                            (call, []), (dict(init, id=True), []), (dict(init, id=None), []), ([init], [])):
            p = self.launch(b"".join(json.dumps(x).encode() + b"\n" for x in (first, call)))
            self.assertEqual((p.returncode, [json.loads(x) for x in p.stdout.splitlines()]), (2, want))
            self.assertIn(b"SESSION_USED", p.stderr)
        self.assertEqual(self.launch().stdout, b"")
        after = sorted((str(f.relative_to(self.base)), f.read_bytes()) for f in self.base.rglob("*") if f.is_file())
        self.assertEqual(before, after)

    def test_early_tool(self):
        req = self.start()[0]
        self.assertEqual(self.launch(json.dumps(req).encode()+b"\n").returncode, 2)
        self.denied()

    def test_duplicate_keys_and_invalid_frames(self):
        for frame in [b'{"id":1,"id":1}\n', b'[{}]\n', b'\xff\n', b'{"id":NaN}\n',
                      b'x'*65536, b'{"incomplete":1}']:
            self.base = self.base.with_name(self.base.name + "x")
            self.root, self.trust = self.base / "artifacts", self.base / "trust"
            self.start()
            with Client(self.base) as c:
                c.init()
                c.p.stdin.write(frame)
                self.assertEqual(c.finish(), 2)
            self.denied()

    def test_partial_frame_timeout(self):
        self.start()
        command = PY + ["-c", "import sys;sys.path.insert(0," + repr(str(HERE)) +
                        ");import broker as b;b.SESSION_SECONDS=0.4;sys.exit(b.main())"]
        with Client(self.base, command) as c:
            c.p.stdin.write(b'{"jsonrpc":')
            self.assertEqual(c.p.wait(timeout=4), 2)
        self.assertEqual(load(self.trust / "runtime.json")["failure"], "TIMEOUT")
        self.denied()

    def test_expired_policy(self):
        self.start()
        p = self.trust / "policy.json"
        p.write_text(json.dumps(dict(load(p), valid_until_ns=1)))
        result = self.launch()
        self.assertIn(b"EXPIRED_RUN", result.stderr)
        self.denied()

    def test_private_keys_required(self):
        self.start()
        (self.trust / "keys.json").chmod(0o644)
        self.assertIn(b"KEY_PERMISSIONS", self.launch().stderr)
        self.denied()

    def test_link_before_dispatch(self):
        req = self.start()[0]
        target = self.base / "outside"
        target.write_bytes(b"unchanged")
        with Client(self.base) as c:
            c.init()
            (self.root / "result.txt").symlink_to(target)
            self.assertIn("error", c.send(req))
            self.assertEqual(c.finish(), 2)
        self.assertEqual(target.read_bytes(), b"unchanged")
        self.assertFalse((self.trust / "bundle.json").exists())

    def test_hidden_write_before_dispatch(self):
        req = self.start()[0]
        with Client(self.base) as c:
            c.init()
            (self.root / "unexpected").touch()
            self.assertIn("error", c.send(req))
            self.assertEqual(c.finish(), 2)
        self.denied()

    def test_forged_result_and_trailing_good_request(self):
        plan = self.start()
        with Client(self.base) as c:
            c.init()
            c.p.stdin.write(b'{"jsonrpc":"2.0","id":2,"result":{"accepted":true}}\n'
                            + json.dumps(plan[0]).encode()+b"\n")
            self.assertEqual(c.finish(), 2)
        self.denied()

    def test_forged_verifier(self):
        plan = self.start()
        command = PY + ["-c", "import sys;sys.path.insert(0," + repr(str(HERE)) +
                        ");import broker as b;b.c.VERIFIER_SOURCE=" +
                        repr("import json,os;print(json.dumps(dict(pid=os.getpid(),isolated=True,"
                             "verified=True,artifact={})))") + ";sys.exit(b.main())"]
        with Client(self.base, command) as c:
            c.init()
            c.call(plan[0])
            self.assertEqual(c.send(plan[1])["error"]["message"], "PREDICATE")
            self.assertEqual(c.finish(), 2)
        self.assertFalse((self.trust / "bundle.json").exists())

    def test_consumer_race(self):
        plan = self.start()
        with Client(self.base) as c:
            c.init()
            for q in plan[:2]:
                c.call(q)
            rc, report = independent(self.base, "consume")
            self.assertEqual(rc, 0)
            self.assertTrue(report["consumed"])
            self.assertIn("error", c.send(plan[2]))
            self.assertEqual(c.finish(), 2)
        self.assertEqual(len(list((self.trust / "replay").iterdir())), 1)

    def test_ambient_scope_negative_control(self):
        # A separate same-UID process can write outside the watched tree.
        plan = self.start()
        with Client(self.base) as c:
            c.init()
            c.call(plan[0])
            subprocess.run(PY + ["-c", "open('outside','xb').close()"], cwd=self.base, check=True)
            c.call(plan[1])
            out = c.call(plan[2])
            self.assertEqual(c.finish(), 0)
        self.assertTrue((self.base / "outside").exists())
        self.assertTrue(out["accepted"])
        self.assertFalse(out["global_execution_complete"])

    def test_two_consumers_exactly_one_wins(self):
        plan = self.start()
        with Client(self.base) as c:
            c.init()
            for q in plan[:2]:
                c.call(q)
            with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
                results = list(pool.map(lambda _: independent(self.base, "consume"), range(2)))
            self.assertEqual(sorted(rc for rc, _ in results), [0, 1])
            self.assertEqual(sum(r.get("consumed") is True for _, r in results), 1)
            self.assertTrue(any(i["code"] == "REPLAY" for _, r in results for i in r.get("issues", [])))
            self.assertEqual(c.finish(), 2)

    def test_timeout_after_side_effect(self):
        plan = self.start()
        source = "open('result.txt','xb').write(b'partial');import time;time.sleep(5)"
        command = PY + ["-c", "import sys;sys.path.insert(0," + repr(str(HERE)) +
                        ");import broker as b;b.CHILD_SECONDS=0.5;b.c.WRITER_SOURCE=" +
                        repr(source) + ";sys.exit(b.main())"]
        with Client(self.base, command) as c:
            c.init()
            self.assertEqual(c.send(plan[0])["error"]["message"], "CHILD_TIMEOUT")
            self.assertEqual(c.finish(), 2)
        self.assertEqual((self.root / "result.txt").read_bytes(), b"partial")
        self.assertFalse((self.trust / "bundle.json").exists())
        self.assertEqual(self.launch().returncode, 2)

    def test_no_other_tools(self):
        req = self.start()[0]
        req["params"]["name"] = "shell"
        with Client(self.base) as c:
            c.init()
            self.assertEqual(c.send(req)["error"]["message"], "OUT_OF_PLAN")
            self.assertEqual(c.finish(), 2)
        self.denied()

    def test_tools_list_without_params(self):
        # The reference MCP Python client omits params on tools/list.
        self.start()
        with Client(self.base) as c:
            c.init()
            listed = c.send({"jsonrpc": "2.0", "id": "list", "method": "tools/list"})
            self.assertEqual([t["name"] for t in listed["result"]["tools"]],
                             ["write_artifact", "verify_file", "consume"])
        for frame in [{"jsonrpc": "2.0", "id": 9, "method": "tools/call"},
                      {"jsonrpc": "2.0", "id": 9, "method": "tools/list", "params": None},
                      {"jsonrpc": "2.0", "id": 9, "method": "tools/list", "params": {"cursor": "x"}},
                      {"jsonrpc": "2.0", "id": 9, "method": "tools/list", "extra": 1}]:
            self.base = self.base.with_name(self.base.name + "x")
            self.root, self.trust = self.base / "artifacts", self.base / "trust"
            self.start()
            with Client(self.base) as c:
                c.init()
                c.p.stdin.write(json.dumps(frame).encode() + b"\n")
                c.p.stdin.close()
                self.assertEqual(c.p.wait(timeout=8), 2, frame)
            self.denied()

    def test_midflight_swap(self):
        plan = self.start()
        with Client(self.base) as c:
            c.init()
            c.call(plan[0])
            f = self.root / "result.txt"
            f.rename(self.base / "original")
            f.write_bytes(TEXT.encode())
            self.assertEqual(c.send(plan[1])["error"]["message"], "IDENTITY_CHANGED")
            self.assertEqual(c.finish(), 2)
        self.assertFalse((self.trust / "bundle.json").exists())

    def test_typed_ids(self):
        plan = self.start()
        plan[0]["id"] = "1"
        with Client(self.base) as c:
            c.init()
            c.call(plan[0])
            self.assertEqual(c.finish(), 2)


if __name__ == "__main__":
    unittest.main(verbosity=2)
