"""Actual collector/executor/verifier CLI smoke and trusted-API boundary regressions."""
from __future__ import annotations

import copy
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
import evidence_collector as collector


def problem(report, code):
    return any(item["code"] == code for item in report["issues"])


class RecorderBoundaryTests(unittest.TestCase):
    def setUp(self):
        self.policy = {"schema": collector.gate.POLICY_VERSION, "run_id": "unit-run",
                       "challenge": "a" * 64, "valid_until_ns": 99,
                       "required_calls": [{"call_id": "one", "tool": "write", "args": {"path": "out"}}]}
        self.keys = {"collector": b"c" * 32, "authority": b"a" * 32, "verifier": b"v" * 32}

    def test_missing_start_rejected_before_signing(self):
        recorder = collector.Recorder(self.policy, self.keys)
        with self.assertRaises(collector.gate.EvidenceError) as ctx:
            recorder.append("result", {})
        self.assertEqual(ctx.exception.code, "RECORDER_LIFECYCLE")
        self.assertEqual(recorder.events, [])

    def test_empty_or_unclosed_recorder_cannot_seal(self):
        recorder = collector.Recorder(self.policy, self.keys)
        with self.assertRaises(collector.gate.EvidenceError):
            recorder.finish()
        recorder.append("start", {})
        with self.assertRaises(collector.gate.EvidenceError):
            recorder.finish()

    def test_duplicate_start_and_event_after_end_rejected(self):
        recorder = collector.Recorder(self.policy, self.keys)
        recorder.append("start", {})
        with self.assertRaises(collector.gate.EvidenceError):
            recorder.append("start", {})
        recorder.append("end", {})
        with self.assertRaises(collector.gate.EvidenceError):
            recorder.append("claim", {})
        recorder.finish()
        with self.assertRaises(collector.gate.EvidenceError):
            recorder.finish()

    def test_role_is_bound_by_kind_not_payload_source(self):
        recorder = collector.Recorder(self.policy, self.keys)
        recorder.append("start", {})
        envelope = recorder.append("grant", {"source": "collector", "claimed_role": "user"})
        self.assertEqual(envelope["body"]["source"], "authority")
        self.assertEqual(envelope["mac"], collector.gate._mac(self.keys["authority"], "authority", envelope["body"]))
        with self.assertRaises(collector.gate.EvidenceError):
            recorder.append("imported_trusted_log", {})

    def test_aliases_cannot_rewrite_recorded_evidence(self):
        policy = copy.deepcopy(self.policy)
        recorder = collector.Recorder(policy, self.keys)
        payload = {"nested": {"value": "original"}}
        returned = recorder.append("start", payload)
        payload["nested"]["value"] = "forged"
        returned["body"]["payload"]["nested"]["value"] = "forged-return"
        policy["challenge"] = "b" * 64
        external = recorder.events
        external[0]["body"]["payload"]["nested"]["value"] = "forged-list"
        recorder.append("end", {})
        bundle = recorder.finish()
        self.assertEqual(bundle["challenge"], "a" * 64)
        self.assertEqual(bundle["events"][0]["body"]["payload"]["nested"]["value"], "original")
        self.assertEqual(bundle["seal"]["body"]["head"], collector.gate.digest(bundle["events"][-1]))

    def test_roles_require_distinct_external_keys(self):
        duplicate = dict(self.keys, verifier=self.keys["collector"])
        with self.assertRaises(collector.gate.EvidenceError) as ctx:
            collector.Recorder(self.policy, duplicate)
        self.assertEqual(ctx.exception.code, "ROLE_SEPARATION")

    def test_authority_accepts_only_exact_pinned_call(self):
        call = copy.deepcopy(self.policy["required_calls"][0])
        grant = collector.pinned_grant(self.policy, call, now_ns=10)
        self.assertEqual(grant["args_sha256"], collector.gate.digest(call["args"]))
        call["args"]["path"] = "different"
        with self.assertRaises(collector.gate.EvidenceError) as ctx:
            collector.pinned_grant(self.policy, call, now_ns=10)
        self.assertEqual(ctx.exception.code, "AUTHORITY_SCOPE")

    def test_expired_authority_plan_rejected(self):
        with self.assertRaises(collector.gate.EvidenceError) as ctx:
            collector.pinned_grant(self.policy, self.policy["required_calls"][0], now_ns=100)
        self.assertEqual(ctx.exception.code, "AUTHORITY_EXPIRED")


class RealCollectorRuntimeTests(unittest.TestCase):
    def test_actual_writer_independent_verifier_and_gate_cli(self):
        with tempfile.TemporaryDirectory() as directory:
            demo = collector.run_demo(Path(directory) / "run")
            self.assertTrue(demo["report"]["accepted"])
            self.assertEqual(demo["report"]["status"], "VERIFIED_SCOPED")
            self.assertFalse(demo["report"]["global_execution_complete"])
            self.assertEqual(demo["report"]["calls_checked"], 2)
            self.assertEqual(demo["report"]["events_checked"], 9)
            writer = collector.gate.loads(demo["runtime"]["writer"]["stdout"])
            verifier = collector.gate.loads(demo["runtime"]["independent_verifier"]["stdout"])
            self.assertNotEqual(writer["pid"], os.getpid())
            self.assertNotEqual(verifier["pid"], os.getpid())
            self.assertNotEqual(writer["pid"], verifier["pid"])
            self.assertTrue(writer["isolated"])
            self.assertTrue(verifier["isolated"])
            self.assertEqual(demo["runtime"]["gate_cli_verify"]["returncode"], 0)
            actual = (demo["root"] / collector.SAMPLE_PATH).read_bytes()
            self.assertEqual(hashlib.sha256(actual).hexdigest(), demo["policy"]["artifacts"][collector.SAMPLE_PATH]["sha256"])
            self.assertEqual(os.stat(demo["paths"]["keys"]).st_mode & 0o777, 0o600)
            self.assertEqual(os.stat(demo["state_dir"]).st_mode & 0o777, 0o700)
            self.assertEqual(len(set(demo["keys"].values())), 3)

    def test_cli_consumes_once_and_rejects_replay(self):
        with tempfile.TemporaryDirectory() as directory:
            demo = collector.run_demo(Path(directory) / "run")
            first = collector.run_gate_cli(demo, "consume")
            first_report = collector.gate.loads(first["stdout"])
            self.assertEqual(first["returncode"], 0)
            self.assertTrue(first_report["consumed"])
            second = collector.run_gate_cli(demo, "consume")
            second_report = collector.gate.loads(second["stdout"])
            self.assertEqual(second["returncode"], 1)
            self.assertFalse(second_report["accepted"])
            self.assertTrue(problem(second_report, "REPLAY"))

    def test_actual_tamper_after_successful_cli_verification_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            demo = collector.run_demo(Path(directory) / "run")
            (demo["root"] / collector.SAMPLE_PATH).write_bytes(b"tampered after verify")
            run = collector.run_gate_cli(demo, "consume")
            report = collector.gate.loads(run["stdout"])
            self.assertEqual(run["returncode"], 1)
            self.assertFalse(report["accepted"])
            self.assertEqual(list(demo["state_dir"].iterdir()), [])

    def test_actual_same_bytes_replacement_is_not_same_file_identity(self):
        with tempfile.TemporaryDirectory() as directory:
            demo = collector.run_demo(Path(directory) / "run")
            destination = demo["root"] / collector.SAMPLE_PATH
            replacement = demo["root"] / "replacement.tmp"
            replacement.write_bytes(destination.read_bytes())
            os.replace(replacement, destination)
            run = collector.run_gate_cli(demo, "verify")
            self.assertEqual(run["returncode"], 1)
            self.assertFalse(collector.gate.loads(run["stdout"])["accepted"])

    def test_public_export_contains_no_role_keys(self):
        with tempfile.TemporaryDirectory() as directory:
            demo = collector.run_demo(Path(directory) / "run")
            exported = collector.public_evidence(demo)
            encoded = json.dumps(exported)
            self.assertNotIn("keys", exported)
            self.assertFalse(exported["key_material_included"])
            for key in demo["keys"].values():
                self.assertNotIn(key.hex(), encoded)
            self.assertIn("NOT YET ACCEPTED", encoded)

    def test_preexisting_work_is_not_overwritten(self):
        with tempfile.TemporaryDirectory() as directory:
            sentinel = Path(directory) / "user-file"
            sentinel.write_text("keep", encoding="utf-8")
            with self.assertRaises(collector.gate.EvidenceError) as ctx:
                collector.run_demo(directory)
            self.assertEqual(ctx.exception.code, "DEMO_DIRECTORY_NOT_EMPTY")
            self.assertEqual(sentinel.read_text(), "keep")

    def test_executor_failure_cannot_be_reported_as_success(self):
        with tempfile.TemporaryDirectory() as directory:
            run = collector._child([sys.executable, "-I", "-B", "-c", "raise SystemExit(7)"], directory)
            self.assertEqual(run["returncode"], 7)
            with self.assertRaises(collector.gate.EvidenceError) as ctx:
                collector._successful_output(run, "failing executor")
            self.assertEqual(ctx.exception.code, "DEMO_PROCESS_FAILED")

    def test_executor_timeout_does_not_create_successful_output(self):
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaises(subprocess.TimeoutExpired):
                collector._child([sys.executable, "-I", "-B", "-c", "import time; time.sleep(3)"], directory, timeout=0.03)

    def test_parent_environment_and_descriptors_not_inherited(self):
        with tempfile.TemporaryDirectory() as directory:
            fd = os.open(Path(directory) / "private", os.O_CREAT | os.O_WRONLY, 0o600)
            previous = os.environ.get("CONTRACT_GATE_DEMO_SECRET")
            os.environ["CONTRACT_GATE_DEMO_SECRET"] = "must-not-reach-writer"
            try:
                os.set_inheritable(fd, True)
                source = '''import json, os, sys
try:
    os.fstat(int(sys.argv[1]))
    descriptor_inherited = True
except OSError:
    descriptor_inherited = False
print(json.dumps({"secret_in_environment": "CONTRACT_GATE_DEMO_SECRET" in os.environ, "descriptor_inherited": descriptor_inherited}))
'''
                run = collector._child([sys.executable, "-I", "-B", "-c", source, str(fd)], directory)
                output = collector._successful_output(run, "environment probe")
                self.assertFalse(output["secret_in_environment"])
                self.assertFalse(output["descriptor_inherited"])
            finally:
                os.close(fd)
                if previous is None:
                    os.environ.pop("CONTRACT_GATE_DEMO_SECRET", None)
                else:
                    os.environ["CONTRACT_GATE_DEMO_SECRET"] = previous

    def test_published_demo_entrypoint_runs_real_scenarios(self):
        with tempfile.TemporaryDirectory() as directory:
            evidence = Path(directory) / "smoke.json"
            run = subprocess.run([sys.executable, "-I", "-B", str(ROOT / "trusted-evidence/demo.py"), "--evidence", str(evidence)],
                                 capture_output=True, text=True, timeout=20)
            self.assertEqual(run.returncode, 0, run.stderr)
            report = json.loads(evidence.read_text())
            self.assertTrue(report["smoke_assertions_met"])
            self.assertTrue(all(report["checks"].values()))
            self.assertFalse(report["valid_run"]["key_material_included"])


if __name__ == "__main__":
    unittest.main()
