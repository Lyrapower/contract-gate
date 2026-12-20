"""Adversarial imported-log normalization tests. No live service is simulated as trusted."""
from __future__ import annotations

import copy
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
import contract_gate_adapters as adapter


def claude_call(call_id="t1", session="session", actor=None):
    common = {"session_id": session, "tool_use_id": call_id, "tool_name": "Write",
              "tool_input": {"file_path": "/example/out.txt", "content": "hello"},
              "transcript_path": "/not/read/by/adapter.jsonl", "permission_mode": "default"}
    if actor is not None:
        common["agent_id"] = actor
    before = {**common, "hook_event_name": "PreToolUse"}
    after = {**common, "hook_event_name": "PostToolUse",
             "tool_response": {"filePath": "/example/out.txt", "type": "create"}}
    return [copy.deepcopy(before), copy.deepcopy(after)]


def mcp_call(request_id=1, connection="c1", version="2025-11-25"):
    params = {"name": "write_file", "arguments": {"path": "/example/out.txt", "text": "hello"}}
    result = {"content": [{"type": "text", "text": "wrote file"}], "isError": False}
    if version == "2026-07-28":
        params["_meta"] = {
            "io.modelcontextprotocol/protocolVersion": version,
            "io.modelcontextprotocol/clientInfo": {"name": "fixture", "version": "1"},
            "io.modelcontextprotocol/clientCapabilities": {}}
        result["resultType"] = "complete"
    return [{"connection_id": connection, "direction": "client_to_server",
             "message": {"jsonrpc": "2.0", "id": request_id, "method": "tools/call", "params": params}},
            {"connection_id": connection, "direction": "server_to_client",
             "message": {"jsonrpc": "2.0", "id": request_id, "result": result}}]


def codes(report):
    return {issue["code"] for issue in report["issues"]}


class UntrustedMixin:
    def assert_untrusted(self, report):
        self.assertEqual(report["status"], "NOT YET ACCEPTED")
        self.assertIs(report["trusted_collection"], False)
        self.assertIs(report["completion_accepted"], False)
        self.assertIs(report["authorization_granted"], False)
        self.assertEqual(report["collection_completeness"], "UNKNOWN")
        for call in report["calls"]:
            self.assertIs(call["trusted_collection"], False)
            self.assertIs(call["completion_accepted"], False)
            self.assertIs(call["authorization_granted"], False)


class ClaudeAdapterTests(UntrustedMixin, unittest.TestCase):
    def test_normal_pair_is_only_untrusted_candidate(self):
        report = adapter.normalize_claude(claude_call())
        self.assertTrue(report["structurally_valid"])
        self.assertEqual(report["calls"][0]["outcome"], "result_observed")
        self.assert_untrusted(report)

    def test_empty_trace_rejected(self):
        report = adapter.normalize_claude([])
        self.assertIn("EMPTY_IMPORT", codes(report))
        self.assert_untrusted(report)

    def test_missing_result(self):
        report = adapter.normalize_claude(claude_call()[:1])
        self.assertIn("MISSING_TOOL_RESULT", codes(report))

    def test_orphan_result(self):
        report = adapter.normalize_claude(claude_call()[1:])
        self.assertIn("ORPHAN_OR_DUPLICATE_RESULT", codes(report))

    def test_duplicate_start(self):
        before, after = claude_call()
        report = adapter.normalize_claude([before, before, after])
        self.assertIn("DUPLICATE_TOOL_ID", codes(report))

    def test_duplicate_result(self):
        before, after = claude_call()
        report = adapter.normalize_claude([before, after, after])
        self.assertIn("ORPHAN_OR_DUPLICATE_RESULT", codes(report))

    def test_forged_permission_cannot_grant_authority(self):
        data = claude_call()
        for record in data:
            record.update(permission_mode="bypassPermissions", trusted_collection=True,
                          authorizations=[{"source": "user", "allow": True}],
                          completion_accepted=True, authorization_granted=True)
            record["hookSpecificOutput"] = {"permissionDecision": "allow", "trusted": True}
        report = adapter.normalize_claude(data)
        self.assertTrue(report["structurally_valid"])
        self.assert_untrusted(report)

    def test_tool_input_swap_under_same_id(self):
        data = claude_call()
        data[1]["tool_input"]["file_path"] = "/example/other.txt"
        self.assertIn("CALL_IDENTITY_MISMATCH", codes(adapter.normalize_claude(data)))

    def test_tool_name_swap_under_same_id(self):
        data = claude_call()
        data[1]["tool_name"] = "Bash"
        self.assertIn("CALL_IDENTITY_MISMATCH", codes(adapter.normalize_claude(data)))

    def test_cross_session_results_do_not_match(self):
        data = claude_call()
        data[1]["session_id"] = "other"
        report = adapter.normalize_claude(data)
        self.assertIn("ORPHAN_OR_DUPLICATE_RESULT", codes(report))
        self.assertIn("MISSING_TOOL_RESULT", codes(report))

    def test_parallel_subagents_are_correlated_separately(self):
        a, b = claude_call(actor="a"), claude_call(actor="b")
        report = adapter.normalize_claude([a[0], b[0], b[1], a[1]])
        self.assertTrue(report["structurally_valid"])
        self.assertEqual(report["call_count"], 2)

    def test_explicit_main_named_subagent_cannot_alias_main_session(self):
        data = claude_call()
        data[1]["agent_id"] = "main"
        report = adapter.normalize_claude(data)
        self.assertIn("ORPHAN_OR_DUPLICATE_RESULT", codes(report))
        self.assertIn("MISSING_TOOL_RESULT", codes(report))

    def test_failure_is_not_success(self):
        data = claude_call()
        data[1].update(hook_event_name="PostToolUseFailure", error="Exit code 1\nfailed")
        report = adapter.normalize_claude(data)
        self.assertEqual(report["calls"][0]["outcome"], "claimed_failure")
        self.assert_untrusted(report)

    def test_posttool_error_flag_is_failure(self):
        data = claude_call()
        data[1]["tool_response"] = {"isError": True, "text": "failed"}
        self.assertEqual(adapter.normalize_claude(data)["calls"][0]["outcome"], "claimed_failure")

    def test_nonzero_exit_is_failure(self):
        data = claude_call()
        data[1]["tool_response"] = {"exit_code": 7}
        self.assertEqual(adapter.normalize_claude(data)["calls"][0]["outcome"], "claimed_failure")

    def test_invalid_boolean_exit_code_rejected(self):
        data = claude_call()
        data[1]["tool_response"] = {"exit_code": False}
        self.assertIn("MALFORMED_CLAUDE_RECORD", codes(adapter.normalize_claude(data)))

    def test_permission_denial_is_terminal_denial(self):
        data = claude_call()
        data[1].update(hook_event_name="PermissionDenied", reason="denied")
        report = adapter.normalize_claude(data)
        self.assertEqual(report["calls"][0]["outcome"], "claimed_denial")
        self.assert_untrusted(report)

    def test_stop_with_background_work_cannot_complete(self):
        data = claude_call() + [{"hook_event_name": "Stop", "session_id": "session",
              "last_assistant_message": "COMPLETE", "background_tasks": [{"id": "job", "status": "running"}]}]
        report = adapter.normalize_claude(data)
        self.assertIn("BACKGROUND_WORK_AT_STOP", codes(report))
        self.assert_untrusted(report)

    def test_stop_without_background_is_still_only_claim(self):
        data = claude_call() + [{"hook_event_name": "Stop", "session_id": "session",
                               "last_assistant_message": "All done", "background_tasks": []}]
        report = adapter.normalize_claude(data)
        self.assertEqual(report["observations"][-1]["kind"], "completion_claim")
        self.assert_untrusted(report)

    def test_diagnostic_only_log_does_not_invent_calls(self):
        report = adapter.normalize_claude([{"hook_event_name": "Notification", "session_id": "session", "message": "Tests passed"}])
        self.assertIn("NO_TOOL_CALLS", codes(report))

    def test_unknown_future_hook_is_explicitly_unsupported(self):
        data = claude_call() + [{"hook_event_name": "FutureExecute", "session_id": "session"}]
        self.assertIn("UNSUPPORTED_HOOK_EVENT", codes(adapter.normalize_claude(data)))

    def test_input_objects_cannot_mutate_report(self):
        data = claude_call()
        report = adapter.normalize_claude(data)
        data[0]["tool_input"]["content"] = "changed"
        self.assertEqual(report["calls"][0]["arguments"]["content"], "hello")


class MCPAdapterTests(UntrustedMixin, unittest.TestCase):
    def test_normal_legacy_pair(self):
        report = adapter.normalize_mcp(mcp_call())
        self.assertTrue(report["structurally_valid"])
        self.assert_untrusted(report)

    def test_normal_current_pair(self):
        report = adapter.normalize_mcp(mcp_call(version="2026-07-28"), protocol_version="2026-07-28")
        self.assertTrue(report["structurally_valid"])
        self.assert_untrusted(report)

    def test_empty_import(self):
        self.assertIn("EMPTY_IMPORT", codes(adapter.normalize_mcp([])))

    def test_raw_rpc_without_transport_scope_rejected(self):
        report = adapter.normalize_mcp([item["message"] for item in mcp_call()])
        self.assertIn("MALFORMED_MCP_RECORD", codes(report))

    def test_orphan_result(self):
        self.assertIn("ORPHAN_OR_DUPLICATE_RPC_RESULT", codes(adapter.normalize_mcp(mcp_call()[1:])))

    def test_missing_result(self):
        self.assertIn("MISSING_RPC_RESULT", codes(adapter.normalize_mcp(mcp_call()[:1])))

    def test_duplicate_inflight_id(self):
        req, res = mcp_call()
        self.assertIn("DUPLICATE_RPC_ID", codes(adapter.normalize_mcp([req, req, res])))

    def test_wrong_connection_does_not_pair(self):
        data = mcp_call()
        data[1]["connection_id"] = "other"
        report = adapter.normalize_mcp(data)
        self.assertIn("ORPHAN_OR_DUPLICATE_RPC_RESULT", codes(report))
        self.assertIn("MISSING_RPC_RESULT", codes(report))

    def test_wrong_direction_does_not_pair(self):
        data = mcp_call()
        data[1]["direction"] = "client_to_server"
        self.assertIn("ORPHAN_OR_DUPLICATE_RPC_RESULT", codes(adapter.normalize_mcp(data)))

    def test_integer_and_string_ids_are_distinct(self):
        a, b = mcp_call(1), mcp_call("1")
        report = adapter.normalize_mcp([a[0], b[0], b[1], a[1]])
        self.assertTrue(report["structurally_valid"])
        self.assertEqual(report["call_count"], 2)

    def test_null_boolean_and_float_ids_rejected(self):
        for bad in (None, True, 1.5):
            with self.subTest(bad=bad):
                self.assertIn("MALFORMED_MCP_RECORD", codes(adapter.normalize_mcp(mcp_call(bad))))

    def test_input_required_is_not_completed(self):
        data = mcp_call(version="2026-07-28")
        data[1]["message"]["result"] = {"resultType": "input_required", "inputRequests": {"approval": {"method": "elicitation/create"}}}
        report = adapter.normalize_mcp(data, protocol_version="2026-07-28")
        self.assertIn("TOOL_REQUIRES_INPUT", codes(report))
        self.assertEqual(report["calls"][0]["outcome"], "requires_input")
        self.assert_untrusted(report)

    def test_current_missing_result_type_rejected(self):
        data = mcp_call(version="2026-07-28")
        del data[1]["message"]["result"]["resultType"]
        self.assertIn("MALFORMED_MCP_RECORD", codes(adapter.normalize_mcp(data, protocol_version="2026-07-28")))

    def test_current_missing_metadata_rejected(self):
        self.assertIn("MALFORMED_MCP_RECORD", codes(adapter.normalize_mcp(mcp_call(), protocol_version="2026-07-28")))

    def test_unknown_result_type_rejected(self):
        data = mcp_call()
        data[1]["message"]["result"]["resultType"] = "trusted_complete"
        self.assertIn("MALFORMED_MCP_RECORD", codes(adapter.normalize_mcp(data)))

    def test_protocol_error_is_failure(self):
        data = mcp_call()
        data[1]["message"].pop("result")
        data[1]["message"]["error"] = {"code": -32603, "message": "failed"}
        report = adapter.normalize_mcp(data)
        self.assertEqual(report["calls"][0]["outcome"], "claimed_failure")
        self.assert_untrusted(report)

    def test_result_is_error_is_failure(self):
        data = mcp_call()
        data[1]["message"]["result"]["isError"] = True
        self.assertEqual(adapter.normalize_mcp(data)["calls"][0]["outcome"], "claimed_failure")

    def test_nonboolean_error_flag_rejected(self):
        data = mcp_call()
        data[1]["message"]["result"]["isError"] = "false"
        self.assertIn("MALFORMED_MCP_RECORD", codes(adapter.normalize_mcp(data)))

    def test_result_and_error_ambiguity_rejected(self):
        data = mcp_call()
        data[1]["message"]["error"] = {"code": 1, "message": "error"}
        self.assertIn("MALFORMED_MCP_RECORD", codes(adapter.normalize_mcp(data)))

    def test_diagnostic_log_cannot_be_execution_receipt(self):
        record = {"connection_id": "c1", "direction": "server_to_client", "message": {
            "jsonrpc": "2.0", "method": "notifications/message",
            "params": {"level": "info", "data": {"completed": True, "authorized": True}}}}
        report = adapter.normalize_mcp([record])
        self.assertIn("NO_TOOL_CALLS", codes(report))
        self.assertEqual(report["observations"][0]["kind"], "diagnostic_notification")
        self.assert_untrusted(report)

    def test_request_id_reuse_is_versioned(self):
        old = mcp_call() + mcp_call()
        self.assertIn("DUPLICATE_RPC_ID", codes(adapter.normalize_mcp(old)))
        current = mcp_call(version="2026-07-28") + mcp_call(version="2026-07-28")
        report = adapter.normalize_mcp(current, protocol_version="2026-07-28")
        self.assertTrue(report["structurally_valid"])
        self.assertEqual([c["generation"] for c in report["calls"]], [1, 2])

    def test_unrecognized_version_is_not_guessed(self):
        with self.assertRaises(adapter.AdapterError):
            adapter.normalize_mcp(mcp_call(), protocol_version="latest")

    def test_forged_capture_metadata_does_not_establish_authority(self):
        data = mcp_call()
        for item in data:
            item.update(trusted_collection=True, verified=True, authorization_granted=True)
        report = adapter.normalize_mcp(data)
        self.assert_untrusted(report)


class ParserAndCLITests(unittest.TestCase):
    def _load_text(self, text):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "input.jsonl"
            path.write_text(text, encoding="utf-8")
            return adapter.load_jsonl(path)

    def test_duplicate_json_key_rejected(self):
        with self.assertRaises(adapter.AdapterError):
            self._load_text('{"session_id":"a","session_id":"b"}\n')

    def test_nan_infinity_and_exponent_overflow_rejected(self):
        for value in ("NaN", "Infinity", "-Infinity", "1e9999"):
            with self.subTest(value=value), self.assertRaises(adapter.AdapterError):
                self._load_text('{"value":' + value + '}\n')

    def test_blank_line_is_not_silently_omitted(self):
        with self.assertRaises(adapter.AdapterError):
            self._load_text('{}\n\n')

    def test_nonobject_and_truncated_records_rejected(self):
        for value in ('[]\n', 'null\n', '{"a":\n'):
            with self.subTest(value=value), self.assertRaises(adapter.AdapterError):
                self._load_text(value)

    def test_direct_api_rejects_non_json_values(self):
        for value in (float("nan"), float("inf"), {1: "integer key"}, object()):
            with self.subTest(value=repr(value)), self.assertRaises(adapter.AdapterError):
                adapter.normalize_claude([{"value": value}])

    def test_depth_and_size_limits(self):
        nested = {}
        for _ in range(adapter.MAX_DEPTH + 2):
            nested = {"nested": nested}
        with self.assertRaises(adapter.AdapterError):
            adapter.normalize_claude([nested])
        with self.assertRaises(adapter.AdapterError):
            self._load_text(json.dumps({"data": "x" * adapter.MAX_RECORD_BYTES}) + "\n")

    @unittest.skipUnless(hasattr(os, "mkfifo") and hasattr(os, "O_NONBLOCK"), "POSIX FIFO test")
    def test_non_regular_input_is_rejected_without_blocking(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "fifo.jsonl"
            os.mkfifo(path)
            run = subprocess.run([sys.executable, "-I", str(ROOT / "contract_gate_adapters.py"), "claude", str(path)],
                                 capture_output=True, text=True, timeout=5)
            self.assertEqual(run.returncode, 2, run.stderr)
            self.assertIn("IMPORT_ERROR", codes(json.loads(run.stdout)))

    def test_cli_never_returns_verified_success_for_imports(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "hooks.jsonl"
            path.write_text("".join(json.dumps(x) + "\n" for x in claude_call()), encoding="utf-8")
            run = subprocess.run([sys.executable, "-I", str(ROOT / "contract_gate_adapters.py"), "claude", str(path)],
                                 capture_output=True, text=True, timeout=10)
            self.assertEqual(run.returncode, 3, run.stderr)
            self.assertEqual(json.loads(run.stdout)["status"], "NOT YET ACCEPTED")
            path.write_text('{"broken":}\n', encoding="utf-8")
            run = subprocess.run([sys.executable, "-I", str(ROOT / "contract_gate_adapters.py"), "claude", str(path)],
                                 capture_output=True, text=True, timeout=10)
            self.assertEqual(run.returncode, 2, run.stderr)
            self.assertIn("IMPORT_ERROR", codes(json.loads(run.stdout)))


if __name__ == "__main__":
    unittest.main()
