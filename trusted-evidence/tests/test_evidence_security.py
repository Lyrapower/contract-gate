"""Adversarial application-security tests using real disposable filesystem effects.

Fixture signing models controlled producers; mutation/re-signing cases test
semantic rejection even when a producer authenticates a bad claim. No test seeks
to weaken or analyze any cryptographic primitive.
"""
import concurrent.futures
import copy
import hashlib
import importlib.util
import json
import marshal
import os
from pathlib import Path
import subprocess
import struct
import sys
import unittest
from unittest.mock import patch

from evidence_fixture import CONTENT, KEYS, REPO, SOURCE, Fixture, canonical, digest, gate, rechain, tag


class SecurityTests(unittest.TestCase):
    def setUp(self):
        self.f = Fixture()
        self.addCleanup(self.f.close)

    def rejected(self, report=None, code=None):
        report = self.f.verify() if report is None else report
        self.assertIs(report["accepted"], False, report)
        self.assertIs(report["global_execution_complete"], False)
        self.assertNotEqual(report["status"], "VERIFIED_SCOPED")
        self.assertTrue(report["issues"])
        if code is not None:
            self.assertEqual(report["issues"][0]["code"], code, report)
        return report

    def test_valid_real_artifact_and_independent_producer(self):
        r = self.f.verify()
        self.assertIs(r["accepted"], True, r)
        self.assertEqual(r["status"], "VERIFIED_SCOPED")
        self.assertEqual(r["calls_checked"], 2)
        self.assertEqual(r["events_checked"], 9)
        self.assertFalse(r["global_execution_complete"])

    def test_external_side_effect_needs_grant_and_remote_effect_proof(self):
        f = Fixture(side_effect="external_write", requires_confirmation=False)
        self.addCleanup(f.close)
        report = self.rejected(f.verify(), "EXTERNAL_EFFECT_UNVERIFIED")
        self.assertEqual(report["status"], "NOT YET ACCEPTED")
        f.bundle["events"] = [e for e in f.bundle["events"] if e["body"]["kind"] != "grant"]
        f.payload("dispatch")["grant_id"] = None
        f.resign()
        self.rejected(f.verify(), "AUTHORIZATION_REQUIRED")

    def test_local_effect_without_confirmation_can_be_planned(self):
        f = Fixture(requires_confirmation=False)
        self.addCleanup(f.close)
        self.assertTrue(f.verify()["accepted"])

    def test_empty_trace_is_not_accepted(self):
        self.f.bundle["events"] = []
        self.f.resign()
        self.rejected(code="EMPTY_TRACE")

    def test_empty_plan_is_not_accepted(self):
        self.f.policy["required_calls"] = []
        self.f.rebind_policy()
        self.rejected(code="EMPTY_PLAN")

    def test_empty_artifact_requirements_are_not_completion(self):
        self.f.policy["artifacts"] = {}
        self.f.policy["allowed_write_paths"] = []
        self.f.rebind_policy()
        self.rejected(code="EMPTY_REQUIREMENTS")

    def test_deleting_every_event_individually_is_detected(self):
        original = copy.deepcopy(self.f.bundle)
        for index in range(len(original["events"])):
            with self.subTest(index=index):
                self.f.bundle = copy.deepcopy(original)
                self.f.bundle["events"].pop(index)
                self.rejected()

    def test_deleting_semantic_events_and_resealing_is_detected(self):
        original = copy.deepcopy(self.f.bundle)
        for index in range(len(original["events"])):
            with self.subTest(index=index):
                self.f.bundle = copy.deepcopy(original)
                self.f.bundle["events"].pop(index)
                self.f.resign()
                self.rejected()

    def test_suffix_and_prefix_truncation_are_detected(self):
        original = copy.deepcopy(self.f.bundle)
        for events in (original["events"][:-2], original["events"][2:]):
            self.f.bundle = copy.deepcopy(original)
            self.f.bundle["events"] = copy.deepcopy(events)
            self.rejected()

    def test_seal_count_bound_to_stream(self):
        self.f.bundle["seal"]["body"]["count"] += 1
        seal = self.f.bundle["seal"]
        seal["mac"] = tag(KEYS["collector"], "collector", seal["body"])
        self.rejected(code="EVENT_COUNT")

    def test_seal_head_bound_to_stream(self):
        self.f.bundle["seal"]["body"]["head"] = "f" * 64
        seal = self.f.bundle["seal"]
        seal["mac"] = tag(KEYS["collector"], "collector", seal["body"])
        self.rejected(code="SEAL_HEAD")

    def test_unclosed_seal_rejected(self):
        self.f.bundle["seal"]["body"]["closed"] = False
        self.f.resign()
        self.rejected(code="SEAL_BINDING")

    def test_unauthenticated_seal_rejected(self):
        self.f.bundle["seal"]["mac"] = "0" * 64
        self.rejected(code="AUTHENTICATION")

    def test_event_reorder_without_reauthentication_rejected(self):
        events = self.f.bundle["events"]
        events[2], events[3] = events[3], events[2]
        self.rejected(code="EVENT_CHAIN")

    def test_previous_hash_and_boolean_sequence_rejected(self):
        original = copy.deepcopy(self.f.bundle)
        for field, value in (("previous", "f" * 64), ("seq", True)):
            self.f.bundle = copy.deepcopy(original)
            e = self.f.envelope("grant")
            e["body"][field] = value
            e["mac"] = tag(KEYS["authority"], "authority", e["body"])
            self.rejected(code="EVENT_CHAIN")

    def test_cross_run_bundle_replay_rejected(self):
        self.f.bundle["run_id"] = "another-run"
        self.rejected(code="RUN_BINDING")

    def test_cross_challenge_replay_rejected(self):
        self.f.bundle["challenge"] = "b" * 64
        self.rejected(code="RUN_BINDING")

    def test_cross_policy_replay_rejected(self):
        self.f.policy["valid_until_ns"] += 1
        self.rejected(code="RUN_BINDING")

    def test_spliced_event_from_other_run_rejected(self):
        self.f.envelope("grant")["body"]["run_id"] = "another-run"
        self.f.resign()
        self.rejected(code="EVENT_RUN")

    def test_seal_from_other_run_rejected(self):
        self.f.bundle["seal"]["body"]["run_id"] = "another-run"
        self.f.resign()
        self.rejected(code="SEAL_BINDING")

    def test_replacing_trust_key_rejected(self):
        self.f.keys["authority"] = b"X" * 32
        self.rejected(code="AUTHENTICATION")

    def test_identical_role_keys_are_blocked(self):
        self.f.keys["authority"] = self.f.keys["collector"]
        self.f.resign()
        self.rejected(code="ROLE_SEPARATION")

    def test_short_role_keys_are_blocked(self):
        self.f.keys["authority"] = b"short"
        self.f.resign()
        self.rejected(code="TRUST_ROOTS")

    def test_duplicate_lifecycle_start_rejected(self):
        self.f.bundle["events"].insert(1, copy.deepcopy(self.f.envelope("start")))
        self.f.resign()
        self.rejected(code="LIFECYCLE")

    def test_start_context_bound_to_policy(self):
        self.f.payload("start")["contracts_sha256"] = "0" * 64
        self.f.resign()
        self.rejected(code="START_BINDING")

    def test_collector_coverage_claim_cannot_be_invented(self):
        self.f.payload("start")["collection"] = "all-processes"
        self.f.resign()
        self.rejected(code="COLLECTION_MODE")

    def test_collector_cannot_authenticate_approval(self):
        e = self.f.envelope("grant")
        e["mac"] = tag(KEYS["collector"], "authority", e["body"])
        self.rejected(code="AUTHENTICATION")

    def test_collector_cannot_authenticate_verifier(self):
        e = self.f.envelope("verify")
        e["mac"] = tag(KEYS["collector"], "verifier", e["body"])
        self.rejected(code="AUTHENTICATION")

    def test_actor_label_cannot_replace_authenticated_role(self):
        self.f.envelope("grant")["body"]["source"] = "collector"
        self.f.resign()
        self.rejected(code="SOURCE_ROLE")

    def test_missing_grant_not_replaced_by_legacy_confirmed_by(self):
        self.f.bundle["events"] = [e for e in self.f.bundle["events"] if e["body"]["kind"] != "grant"]
        self.f.payload("dispatch")["call"]["confirmed_by"] = "invented-admin"
        self.f.resign()
        self.rejected()

    def test_late_authorization_rejected(self):
        events = self.f.bundle["events"]
        events[1], events[2] = events[2], events[1]
        self.f.resign()
        self.rejected(code="AUTHORIZATION_REQUIRED")

    def test_grant_bound_to_exact_arguments(self):
        self.f.payload("grant")["args_sha256"] = digest({"path": "other.txt"})
        self.f.resign()
        self.rejected(code="GRANT_SCOPE")

    def test_grant_bound_to_exact_tool(self):
        self.f.payload("grant")["tool"] = "inspect"
        self.f.resign()
        self.rejected(code="GRANT_SCOPE")

    def test_expired_authorization_rejected(self):
        self.f.payload("grant")["expires_ns"] = self.f.now - 200
        self.f.resign()
        self.rejected(code="AUTHORIZATION_EXPIRED")

    def test_authorization_not_yet_effective_rejected(self):
        self.f.payload("grant")["not_before_ns"] = self.f.now
        self.f.resign()
        self.rejected(code="AUTHORIZATION_EXPIRED")

    def test_authorization_window_outside_policy_rejected(self):
        self.f.payload("grant")["expires_ns"] = self.f.policy["valid_until_ns"] + 1
        self.f.resign()
        self.rejected(code="GRANT_TIME")

    def test_grant_reuse_for_second_dispatch_rejected(self):
        self.f.contracts["tools"]["inspect"]["requires_confirmation"] = True
        self.f.payload("dispatch", 1)["grant_id"] = "grant-1"
        self.f.rebind_policy()
        self.rejected(code="AUTHORIZATION_REQUIRED")

    def test_duplicate_grant_rejected(self):
        self.f.bundle["events"].insert(2, copy.deepcopy(self.f.envelope("grant")))
        self.f.resign()
        self.rejected(code="GRANT_ID")

    def test_unconsumed_grant_rejected(self):
        e = copy.deepcopy(self.f.envelope("grant"))
        e["body"]["payload"]["grant_id"] = "unused-grant"
        self.f.bundle["events"].insert(2, e)
        self.f.resign()
        self.rejected(code="UNUSED_GRANTS")

    def test_future_dispatch_rejected(self):
        self.f.payload("dispatch")["time_ns"] = self.f.now + 1
        self.f.resign()
        self.rejected(code="DISPATCH_TIME")

    def test_expired_run_rejected(self):
        self.rejected(self.f.verify(now_ns=self.f.policy["valid_until_ns"] + 1), "EXPIRED_RUN")

    def test_dispatch_arguments_bound_to_plan(self):
        self.f.payload("dispatch")["call"]["args"]["path"] = "other.txt"
        self.f.resign()
        self.rejected(code="CALL_IDENTITY")

    def test_duplicate_dispatch_rejected(self):
        self.f.bundle["events"].insert(3, copy.deepcopy(self.f.envelope("dispatch")))
        self.f.resign()
        self.rejected(code="CALL_IDENTITY")

    def test_orphan_and_duplicate_results_rejected(self):
        original = copy.deepcopy(self.f.bundle)
        self.f.payload("result")["call_id"] = "unknown-call"
        self.f.resign()
        self.rejected(code="RESULT_PAIR")
        self.f.bundle = original
        self.f.bundle["events"].insert(4, copy.deepcopy(self.f.envelope("result")))
        self.f.resign()
        self.rejected(code="RESULT_PAIR")

    def test_failed_execution_not_completed(self):
        self.f.payload("result")["result"]["status"] = "error"
        self.f.resign()
        self.rejected(code="EXECUTION_FAILED")

    def test_fake_write_without_artifact_receipt_rejected(self):
        self.f.payload("result")["artifacts"] = []
        self.f.resign()
        self.rejected(code="WRITE_EVIDENCE")

    def test_write_effect_list_must_equal_observed_artifacts(self):
        self.f.payload("result")["result"]["touched_paths"] = []
        self.f.resign()
        self.rejected(code="WRITE_EVIDENCE")

    def test_result_path_not_equal_artifact_rejected(self):
        self.f.payload("result")["result"]["output"]["path"] = "other.txt"
        self.f.resign()
        self.rejected(code="OUTPUT_IDENTITY")

    def test_readonly_report_cannot_hide_effects(self):
        self.f.payload("result", 1)["result"]["touched_paths"] = ["output.txt"]
        self.f.resign()
        self.rejected(code="READ_ONLY_EFFECT")

    def test_false_completion_wrong_measured_bytes_rejected(self):
        self.f.payload("result")["artifacts"][0]["sha256"] = "0" * 64
        self.f.resign()
        self.rejected(code="FALSE_COMPLETION")

    def test_actual_bytes_must_satisfy_independent_expected_predicate(self):
        self.f.policy["artifacts"]["output.txt"]["sha256"] = "f" * 64
        self.f.rebind_policy()
        self.rejected(code="FALSE_COMPLETION")

    def test_actual_missing_artifact_not_accepted(self):
        (self.f.root / "output.txt").unlink()
        self.rejected()

    def test_same_path_different_inode_even_identical_bytes_rejected(self):
        replacement = self.f.root / "replacement.txt"
        replacement.write_bytes(CONTENT)
        os.replace(replacement, self.f.root / "output.txt")
        self.rejected(code="CURRENT_TREE_CHANGED")

    def test_same_inode_modified_bytes_rejected(self):
        path = self.f.root / "output.txt"
        original_inode = path.stat().st_ino
        path.write_bytes(b"changed content\n")
        self.assertEqual(path.stat().st_ino, original_inode)
        self.rejected(code="CURRENT_TREE_CHANGED")

    def test_verified_file_identity_is_bound_to_write(self):
        self.f.payload("verify")["checks"][0]["artifact"]["ino"] += 1
        self.f.resign()
        self.rejected(code="FILE_IDENTITY")

    def test_false_verifier_verdict_cannot_discharge_write(self):
        self.f.payload("verify")["checks"][0]["ok"] = False
        self.f.resign()
        self.rejected(code="VERIFICATION_FAILED")

    def test_empty_checks_cannot_discharge_write(self):
        self.f.payload("verify")["checks"] = []
        self.f.resign()
        self.rejected(code="EMPTY_VERIFICATION")

    def test_verifier_result_output_still_checked_by_legacy_contract(self):
        self.f.payload("result", 1)["result"]["output"]["valid"] = False
        self.f.resign()
        self.rejected(code="LEGACY_CONTRACT")

    def test_verification_must_target_artifact(self):
        self.f.policy["required_calls"][1]["args"]["path"] = "input.txt"
        self.f.payload("dispatch", 1)["call"]["args"]["path"] = "input.txt"
        self.f.rebind_policy()
        self.rejected(code="VERIFY_TARGET")

    def test_verification_requires_declared_readonly_role(self):
        self.f.contracts["tools"]["write"]["verify_with"] = []
        self.f.rebind_policy()
        self.rejected(code="VERIFIER_ROLE")

    def test_verifier_dispatched_before_write_finishes_rejected(self):
        events = self.f.bundle["events"]
        events[3], events[4] = events[4], events[3]
        self.f.resign()
        self.rejected(code="VERIFIER_ROLE")

    def test_false_completion_missing_expected_call_rejected(self):
        self.f.payload("claim")["call_ids"] = ["write-1"]
        self.f.resign()
        self.rejected(code="FALSE_COMPLETION")

    def test_completion_before_independent_verification_rejected(self):
        events = self.f.bundle["events"]
        events[6], events[7] = events[7], events[6]
        self.f.resign()
        self.rejected(code="PREMATURE_COMPLETION")

    def test_pending_or_dropped_collection_rejected(self):
        original = copy.deepcopy(self.f.bundle)
        for field in ("pending", "dropped"):
            self.f.bundle = copy.deepcopy(original)
            self.f.payload("end")[field] = 1
            self.f.resign()
            self.rejected(code="INCOMPLETE_COLLECTION")

    def test_collector_inventory_matches_actual_events(self):
        self.f.payload("end")["result_ids"].pop()
        self.f.resign()
        self.rejected(code="INVENTORY")

    def test_signed_unlogged_persistent_effect_rejected(self):
        (self.f.root / "shadow.txt").write_bytes(b"unrecorded local effect")
        self.f.payload("end")["final_tree"] = gate.fs.snapshot_tree(self.f.root)
        self.f.resign()
        self.rejected(code="UNLOGGED_EFFECT")

    def test_unreported_persistent_effect_after_closure_rejected(self):
        (self.f.root / "shadow.txt").write_bytes(b"unrecorded local effect")
        self.rejected(code="CURRENT_TREE_CHANGED")

    def test_undeclared_input_modification_rejected(self):
        (self.f.root / "input.txt").write_bytes(b"overwritten input")
        self.f.payload("end")["final_tree"] = gate.fs.snapshot_tree(self.f.root)
        self.f.resign()
        self.rejected(code="UNLOGGED_EFFECT")

    def test_post_verification_tamper_in_signed_closure_rejected(self):
        (self.f.root / "output.txt").write_bytes(b"post verification alteration")
        self.f.payload("end")["final_tree"] = gate.fs.snapshot_tree(self.f.root)
        self.f.resign()
        self.rejected(code="POST_VERIFY_TAMPER")

    def test_symlink_output_rejected(self):
        (self.f.root / "output.txt").unlink()
        (self.f.root / "output.txt").symlink_to(self.f.root / "input.txt")
        self.rejected()

    def test_hardlinked_output_rejected(self):
        os.link(self.f.root / "output.txt", self.f.root / "alias.txt")
        self.rejected(code="HARDLINK")

    def test_root_identity_substitution_rejected(self):
        self.f.root.rename(self.f.base / "old-root")
        self.f.root.mkdir(mode=0o700)
        (self.f.root / "input.txt").write_bytes(b"unchanged input\n")
        (self.f.root / "output.txt").write_bytes(CONTENT)
        self.rejected(code="ROOT_IDENTITY")

    def test_unknown_tool_never_bypasses_legacy_contract(self):
        self.f.policy["required_calls"][0]["tool"] = "unknown"
        self.f.rebind_policy()
        self.rejected(code="PLAN_CALL")

    def test_contracts_pinned_against_substitution(self):
        self.f.contracts["tools"]["write"]["requires_confirmation"] = False
        self.rejected(code="CONTRACT_BINDING")

    def test_missing_contract_field_not_accepted(self):
        del self.f.contracts["tools"]["write"]["idempotent"]
        self.f.rebind_policy()
        self.rejected(code="CONTRACTS")

    def test_unsupported_schema_not_silently_ignored(self):
        self.f.contracts["tools"]["write"]["input_schema"]["not"] = {}
        self.f.rebind_policy()
        r = self.rejected(code="UNSUPPORTED_SCHEMA")
        self.assertEqual(r["status"], "NOT YET ACCEPTED")

    def test_global_completeness_claim_is_not_supported(self):
        self.f.policy["claim_scope"] = "all-execution"
        self.f.rebind_policy()
        r = self.rejected(code="UNPROVEN_COVERAGE")
        self.assertEqual(r["status"], "NOT YET ACCEPTED")

    def test_imported_transcript_cannot_be_authenticated_bundle(self):
        self.f.bundle = {"trusted_collection": False, "calls": [], "status": "NOT YET ACCEPTED"}
        r = self.rejected(code="UNTRUSTED_IMPORT")
        self.assertEqual(r["status"], "NOT YET ACCEPTED")

    def test_untrusted_true_label_does_not_bypass_schema(self):
        self.f.bundle["trusted_collection"] = True
        self.rejected(code="SCHEMA")

    def test_verify_does_not_consume_challenge_but_consume_does(self):
        self.assertTrue(self.f.verify()["accepted"])
        self.assertTrue(self.f.verify()["accepted"])
        first = self.f.consume()
        self.assertTrue(first["report"]["accepted"], first)
        self.assertEqual(first["bytes"], {"output.txt": CONTENT})
        second = self.f.consume()
        self.rejected(second["report"], "REPLAY")
        self.assertEqual(second["bytes"], {})

    def test_consumed_bytes_immutable_after_path_replacement(self):
        first = self.f.consume()
        self.assertTrue(first["report"]["accepted"], first)
        (self.f.root / "output.txt").write_bytes(b"later tamper")
        self.assertEqual(first["bytes"]["output.txt"], CONTENT)
        self.assertIs(type(first["bytes"]["output.txt"]), bytes)
        self.rejected()

    def test_handoff_revalidates_before_returning_bytes(self):
        original = gate.fs.read_verified
        def tamper(root, expected, *args, **kwargs):
            (self.f.root / "output.txt").write_bytes(b"concurrent change")
            return original(root, expected, *args, **kwargs)
        with patch.object(gate.fs, "read_verified", tamper):
            result = self.f.consume()
        self.rejected(result["report"])
        self.assertEqual(result["bytes"], {})

    def test_handoff_rejects_unlogged_write_after_byte_read(self):
        original = gate.fs.read_verified
        def extra_write(root, expected, *args, **kwargs):
            data = original(root, expected, *args, **kwargs)
            (self.f.root / "shadow.txt").write_bytes(b"late shadow effect")
            return data
        with patch.object(gate.fs, "read_verified", extra_write):
            result = self.f.consume()
        self.rejected(result["report"], "HANDOFF_CHANGED")
        self.assertEqual(result["bytes"], {})

    def test_concurrent_consumption_allows_exactly_one_winner(self):
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda _: self.f.consume(), (0, 1)))
        self.assertEqual(sum(r["report"]["accepted"] for r in results), 1, results)
        loser = next(r for r in results if not r["report"]["accepted"])
        self.rejected(loser["report"], "REPLAY")
        self.assertEqual(loser["bytes"], {})

    def test_policy_change_cannot_reset_consumption_identity(self):
        self.assertTrue(self.f.consume()["report"]["accepted"])
        self.f.policy["valid_until_ns"] += 1
        self.f.rebind_policy()
        self.rejected(self.f.consume()["report"], "REPLAY")

    def test_world_accessible_state_is_blocked(self):
        self.f.state.chmod(0o755)
        self.rejected(self.f.consume()["report"], "STATE_PERMISSIONS")

    def test_state_within_artifact_root_is_blocked(self):
        self.f.state = self.f.root / ".state"
        self.f.state.mkdir(mode=0o700)
        self.rejected(self.f.consume()["report"], "TRUST_LOCATION")

    def test_duplicate_json_keys_and_nonfinite_numbers_rejected(self):
        for raw in (b'{"x":1,"x":2}', b'{"x":NaN}', b'{"x":Infinity}', b'{"x":1e10000}'):
            with self.subTest(raw=raw), self.assertRaises(gate.EvidenceError):
                gate.loads(raw)

    def test_oversized_json_input_rejected(self):
        with self.assertRaises(gate.EvidenceError):
            gate.loads(b" " * (gate.MAX_JSON + 1))

    def test_malformed_bundle_returns_structured_rejection(self):
        for value in (None, [], True, {"trusted_collection": False}, {"events": [None]}):
            self.f.bundle = value
            self.rejected()

    def test_boolean_identity_metadata_rejected(self):
        self.f.payload("result")["artifacts"][0]["ino"] = True
        self.f.resign()
        self.rejected(code="SNAPSHOT")

    def test_cli_true_runtime_verify_and_replay(self):
        for name, value in (("contracts", self.f.contracts), ("policy", self.f.policy),
                            ("bundle", self.f.bundle), ("keys", {k: v.hex() for k, v in KEYS.items()})):
            p = self.f.trust / (name + ".json")
            p.write_bytes(canonical(value))
            p.chmod(0o600)
        cmd = [sys.executable, "-I", "-B", str(SOURCE), "verify", "--root", str(self.f.root)]
        for name in ("contracts", "policy", "bundle", "keys"):
            cmd += ["--" + name, str(self.f.trust / (name + ".json"))]
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
        self.assertEqual(p.returncode, 0, p.stderr + p.stdout)
        self.assertTrue(json.loads(p.stdout)["accepted"])
        cmd[4] = "consume"
        cmd += ["--state-dir", str(self.f.state)]
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
        self.assertEqual(p.returncode, 0, p.stderr + p.stdout)
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
        self.assertEqual(p.returncode, 1, p.stderr + p.stdout)
        self.assertEqual(json.loads(p.stdout)["issues"][0]["code"], "REPLAY")

    def test_cli_without_isolation_flag_is_blocked(self):
        for name, value in (("contracts", self.f.contracts), ("policy", self.f.policy),
                            ("bundle", self.f.bundle), ("keys", {k: v.hex() for k, v in KEYS.items()})):
            p = self.f.trust / (name + ".json")
            p.write_bytes(canonical(value))
            p.chmod(0o600)
        cmd = [sys.executable, "-B", str(SOURCE), "verify", "--root", str(self.f.root)]
        for name in ("contracts", "policy", "bundle", "keys"):
            cmd += ["--" + name, str(self.f.trust / (name + ".json"))]
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
        self.assertEqual(p.returncode, 2, p.stderr + p.stdout)
        report = json.loads(p.stdout)
        self.assertFalse(report["accepted"])
        self.assertEqual(report["issues"][0]["code"], "ISOLATED_PYTHON_REQUIRED")

    def test_isolated_cli_ignores_cwd_pythonpath_and_planted_pyc(self):
        runner = self.f.trust / "runner"
        runner.mkdir()
        for filename in ("evidence_gate.py", "evidence_fs.py", "contract_gate.py"):
            (runner / filename).write_bytes((SOURCE.parent / filename).read_bytes())
        hostile = self.f.base / "hostile"
        hostile.mkdir()
        marker = hostile / "MODULE_EXECUTED"
        payload = "open(%r, 'w').write('injected')\n" % str(marker)
        for filename in ("json.py", "sitecustomize.py", "hashlib.py"):
            (hostile / filename).write_text(payload)
        for filename in ("evidence_fs.py", "contract_gate.py"):
            src = runner / filename
            st = src.stat()
            cached = Path(importlib.util.cache_from_source(str(src)))
            cached.parent.mkdir(exist_ok=True)
            body = compile(payload, str(src), "exec")
            cached.write_bytes(importlib.util.MAGIC_NUMBER + struct.pack("<III", 0,
                               int(st.st_mtime) & 0xffffffff, st.st_size & 0xffffffff) + marshal.dumps(body))
        for name, value in (("contracts", self.f.contracts), ("policy", self.f.policy),
                            ("bundle", self.f.bundle), ("keys", {k: v.hex() for k, v in KEYS.items()})):
            p = self.f.trust / (name + ".json")
            p.write_bytes(canonical(value))
            p.chmod(0o600)
        cmd = [sys.executable, "-I", "-B", str(runner / "evidence_gate.py"), "verify", "--root", str(self.f.root)]
        for name in ("contracts", "policy", "bundle", "keys"):
            cmd += ["--" + name, str(self.f.trust / (name + ".json"))]
        env = dict(os.environ, PYTHONPATH=str(hostile))
        p = subprocess.run(cmd, cwd=hostile, env=env, capture_output=True, text=True, timeout=10)
        self.assertEqual(p.returncode, 0, p.stderr + p.stdout)
        self.assertTrue(json.loads(p.stdout)["accepted"])
        self.assertFalse(marker.exists(), "untrusted module or planted bytecode executed")


if __name__ == "__main__":
    unittest.main()
