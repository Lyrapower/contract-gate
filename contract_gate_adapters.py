#!/usr/bin/env python3
"""Untrusted Claude Code / MCP log normalization; Python standard library only.

These adapters do not authenticate collection, establish complete mediation, grant
permission, or accept completion. Imported logs always remain NOT YET ACCEPTED.
The output is deliberately a different schema from the trusted verifier's bundle.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import stat
import sys
from pathlib import Path
from typing import Any, Iterable

MAX_RECORD_BYTES = 1024 * 1024
MAX_RECORDS = 10000
MAX_TOTAL_BYTES = 32 * 1024 * 1024
MAX_DEPTH = 64
MCP_VERSIONS = ("2025-03-26", "2025-06-18", "2025-11-25", "2026-07-28")
DIRECTIONS = ("client_to_server", "server_to_client")


class AdapterError(ValueError):
    """Input cannot be normalized safely and without ambiguity."""


def _pairs(items: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in items:
        if key in result:
            raise AdapterError("duplicate JSON key: " + key)
        result[key] = value
    return result


def _constant(value: str) -> Any:
    raise AdapterError("non-finite JSON number: " + value)


def _validate_json(value: Any, depth: int = 0) -> None:
    if depth > MAX_DEPTH:
        raise AdapterError("JSON nesting limit exceeded")
    if value is None or type(value) in (str, bool, int):
        return
    if type(value) is float:
        if not math.isfinite(value):
            raise AdapterError("non-finite JSON number")
        return
    if type(value) is list:
        for child in value:
            _validate_json(child, depth + 1)
        return
    if type(value) is dict:
        for key, child in value.items():
            if type(key) is not str:
                raise AdapterError("JSON object key is not a string")
            _validate_json(child, depth + 1)
        return
    raise AdapterError("unsupported non-JSON value")


def _canonical(value: Any) -> bytes:
    _validate_json(value)
    try:
        return json.dumps(value, sort_keys=True, separators=(",", ":"),
                          ensure_ascii=False, allow_nan=False).encode("utf-8")
    except (ValueError, TypeError, UnicodeError, RecursionError) as exc:
        raise AdapterError("invalid JSON representation") from exc


def load_jsonl(path: str | Path) -> list[dict[str, Any]]:
    """Load bounded UTF-8 JSONL, rejecting duplicate keys and blank records.

    File existence or successful parsing conveys no authenticity. The file path
    is an explicit operator input; no path inside imported data is opened.
    """
    records: list[dict[str, Any]] = []
    total = 0
    flags = os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_CLOEXEC", 0)
    descriptor = os.open(path, flags)
    try:
        if not stat.S_ISREG(os.fstat(descriptor).st_mode):
            raise AdapterError("input must be a regular JSONL file")
        stream = os.fdopen(descriptor, "rb")
    except BaseException:
        os.close(descriptor)
        raise
    with stream:
        while True:
            line = stream.readline(MAX_RECORD_BYTES + 2)
            if not line:
                break
            total += len(line)
            if len(line) > MAX_RECORD_BYTES:
                raise AdapterError("record byte limit exceeded")
            if total > MAX_TOTAL_BYTES:
                raise AdapterError("total byte limit exceeded")
            if len(records) >= MAX_RECORDS:
                raise AdapterError("record count limit exceeded")
            if not line.strip():
                raise AdapterError("blank JSONL record")
            try:
                value = json.loads(line.decode("utf-8"), object_pairs_hook=_pairs,
                                   parse_constant=_constant)
            except (ValueError, UnicodeError, RecursionError) as exc:
                raise AdapterError("invalid JSONL record at line " + str(len(records) + 1)) from exc
            if type(value) is not dict:
                raise AdapterError("each JSONL record must be an object")
            _validate_json(value)
            records.append(value)
    return records


def _records(records: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    total = 0
    for record in records:
        if len(result) >= MAX_RECORDS:
            raise AdapterError("record count limit exceeded")
        if type(record) is not dict:
            raise AdapterError("each record must be an object")
        raw = _canonical(record)
        total += len(raw)
        if len(raw) > MAX_RECORD_BYTES or total > MAX_TOTAL_BYTES:
            raise AdapterError("record or total byte limit exceeded")
        # A detached copy prevents callers changing records after normalization.
        result.append(json.loads(raw))
    return result


def _string(value: Any, name: str, *, maximum: int = 1024) -> str:
    if type(value) is not str or not value or len(value) > maximum or "\x00" in value:
        raise AdapterError(name + " must be a nonempty bounded string")
    return value


def _identifier(value: Any) -> tuple[str, str | int]:
    # bool is a subclass of int in Python but is not a JSON-RPC request ID.
    if type(value) is int:
        return ("integer", value)
    if type(value) is str:
        return ("string", _string(value, "JSON-RPC id"))
    raise AdapterError("JSON-RPC id must be a string or integer")


def _report(source: str) -> dict[str, Any]:
    return {
        "schema": "contract-gate.untrusted-import/v1",
        "source_format": source,
        "status": "NOT YET ACCEPTED",
        "trusted_collection": False,
        "authorization_granted": False,
        "completion_accepted": False,
        "collection_completeness": "UNKNOWN",
        "structurally_valid": False,
        "observations": [],
        "calls": [],
        "issues": [],
        "limitations": [
            "Log bytes and metadata may be supplied by the agent being evaluated.",
            "Request/result correlation cannot prove that all execution paths were recorded.",
            "Tool success, Stop, TaskCompleted, and diagnostic messages are claims, not independently verified effects.",
            "Live Claude Code/MCP interception and enforcement are NOT YET ACCEPTED.",
        ],
    }


def _issue(report: dict[str, Any], code: str, index: int | None, detail: str) -> None:
    report["issues"].append({"code": code, "record_index": index, "detail": detail})


def _observation(report: dict[str, Any], index: int, record: dict[str, Any], kind: str,
                 **fields: Any) -> dict[str, Any]:
    result = {"record_index": index, "kind": kind,
              "record_sha256": hashlib.sha256(_canonical(record)).hexdigest(),
              "trusted_collection": False, **fields}
    report["observations"].append(result)
    return result


def _finish(report: dict[str, Any], records: list[dict[str, Any]]) -> dict[str, Any]:
    if not records:
        _issue(report, "EMPTY_IMPORT", None, "No records supplied; no execution can be inferred.")
    if not report["calls"]:
        _issue(report, "NO_TOOL_CALLS", None, "No correlated tool request candidates exist.")
    report["record_count"] = len(records)
    report["call_count"] = len(report["calls"])
    report["structurally_valid"] = not report["issues"]
    report["normalized_records_sha256"] = hashlib.sha256(_canonical(records)).hexdigest()
    return report


CLAUDE_TOOL_EVENTS = {"PreToolUse", "PostToolUse", "PostToolUseFailure", "PermissionDenied"}
CLAUDE_OBSERVATIONS = {
    "SessionStart", "SessionEnd", "Stop", "StopFailure", "Interrupt", "Notification",
    "TaskCreated", "TaskCompleted", "SubagentStart", "SubagentStop", "PermissionRequest",
    "PostToolBatch", "ConfigChange", "PreCompact", "PostCompact", "FileChanged",
}


def normalize_claude(records: Iterable[dict[str, Any]]) -> dict[str, Any]:
    """Normalize raw hook-input objects; never read transcript_path or execute input.

    Correlation scope is (session_id, agent_id-or-main, tool_use_id). Post hooks
    with changed tool name/input are flagged, even if a legitimate rewrite could
    explain the mismatch; an external capture must document such rewrites.
    """
    data = _records(records)
    report = _report("claude-code-hooks")
    pending: dict[tuple[str, bool, str, str], dict[str, Any]] = {}
    seen: set[tuple[str, bool, str, str]] = set()
    for index, record in enumerate(data):
        try:
            event = _string(record.get("hook_event_name"), "hook_event_name")
            session = _string(record.get("session_id"), "session_id")
            actor = _string(record.get("agent_id", "main"), "agent_id")
            if event in CLAUDE_TOOL_EVENTS:
                call_id = _string(record.get("tool_use_id"), "tool_use_id")
                tool = _string(record.get("tool_name"), "tool_name")
                arguments = record.get("tool_input")
                if type(arguments) is not dict:
                    raise AdapterError("tool_input must be an object")
                key = (session, "agent_id" in record, actor, call_id)
                _observation(report, index, record, event, session_id=session,
                             actor_id=actor, call_id=call_id)
                if event == "PreToolUse":
                    if key in seen:
                        _issue(report, "DUPLICATE_TOOL_ID", index, "Repeated tool_use_id in the same session/actor.")
                        continue
                    seen.add(key)
                    call = {"source": "claude-code-hooks", "session_id": session,
                            "actor_id": actor, "actor_scope": "agent" if "agent_id" in record else "main",
                            "call_id": call_id, "tool": tool,
                            "arguments": arguments, "request_index": index,
                            "result_index": None, "outcome": "no_result_observed",
                            "trusted_collection": False, "authorization_granted": False,
                            "completion_accepted": False}
                    report["calls"].append(call)
                    pending[key] = call
                    continue
                call = pending.pop(key, None)
                if call is None:
                    _issue(report, "ORPHAN_OR_DUPLICATE_RESULT", index, "No unmatched PreToolUse for this session/actor/tool ID.")
                    continue
                call["result_index"] = index
                if call["tool"] != tool or _canonical(call["arguments"]) != _canonical(arguments):
                    _issue(report, "CALL_IDENTITY_MISMATCH", index, "Pre/post tool name or input differs.")
                if event == "PostToolUseFailure":
                    if type(record.get("error")) is not str:
                        raise AdapterError("PostToolUseFailure requires an error string")
                    call["outcome"] = "claimed_failure"
                    call["result"] = {"error": record["error"]}
                elif event == "PermissionDenied":
                    call["outcome"] = "claimed_denial"
                    call["result"] = {"reason": record.get("reason")}
                else:
                    if "tool_response" not in record:
                        raise AdapterError("PostToolUse requires tool_response")
                    response = record["tool_response"]
                    call["result"] = response
                    call["outcome"] = "result_observed"
                    if type(response) is dict:
                        if "isError" in response and type(response["isError"]) is not bool:
                            raise AdapterError("tool_response.isError must be boolean")
                        if response.get("isError") is True or response.get("interrupted") is True:
                            call["outcome"] = "claimed_failure"
                        for field in ("exit_code", "exitCode"):
                            if field in response:
                                if type(response[field]) is not int:
                                    raise AdapterError(field + " must be integer")
                                if response[field] != 0:
                                    call["outcome"] = "claimed_failure"
            elif event in CLAUDE_OBSERVATIONS:
                kind = "completion_claim" if event in {"Stop", "SubagentStop", "TaskCompleted"} else "lifecycle_observation"
                _observation(report, index, record, kind, hook_event_name=event,
                             session_id=session, actor_id=actor)
                if event in {"Stop", "SubagentStop"}:
                    for field in ("background_tasks", "session_crons"):
                        if field in record and type(record[field]) is not list:
                            raise AdapterError(field + " must be an array")
                        if record.get(field):
                            _issue(report, "BACKGROUND_WORK_AT_STOP", index, field + " is nonempty; Stop is not quiescence.")
            else:
                _observation(report, index, record, "unsupported_hook_event", hook_event_name=event)
                _issue(report, "UNSUPPORTED_HOOK_EVENT", index, "This adapter does not interpret this hook type.")
        except AdapterError as exc:
            _issue(report, "MALFORMED_CLAUDE_RECORD", index, str(exc))
    for call in pending.values():
        _issue(report, "MISSING_TOOL_RESULT", call["request_index"], "PreToolUse has no terminal result/denial.")
    return _finish(report, data)


def normalize_mcp(records: Iterable[dict[str, Any]], *, protocol_version: str = "2025-11-25") -> dict[str, Any]:
    """Normalize transport observations, not server-generated diagnostic logs.

    Each record is {connection_id, direction, message}. Direction is one of
    client_to_server/server_to_client; message is a JSON-RPC 2.0 object. This
    wrapper is this adapter's capture interface, NOT an MCP wire format.
    Select protocol_version using collector configuration, not data assertions.
    """
    if protocol_version not in MCP_VERSIONS:
        raise AdapterError("unsupported MCP protocol version")
    data = _records(records)
    report = _report("mcp-jsonrpc-capture")
    report["protocol_version"] = protocol_version
    pending: dict[tuple[str, str, tuple[str, str | int]], dict[str, Any]] = {}
    seen: set[tuple[str, str, tuple[str, str | int]]] = set()
    generation: dict[tuple[str, str, tuple[str, str | int]], int] = {}
    for index, record in enumerate(data):
        try:
            connection = _string(record.get("connection_id"), "connection_id")
            direction = record.get("direction")
            if direction not in DIRECTIONS:
                raise AdapterError("direction must identify the transport direction")
            message = record.get("message")
            if type(message) is not dict or message.get("jsonrpc") != "2.0":
                raise AdapterError("message must be a JSON-RPC 2.0 object")
            method = message.get("method")
            if method is not None:
                _string(method, "method")
                if "result" in message or "error" in message:
                    raise AdapterError("request/notification cannot contain result or error")
                if "params" in message and type(message["params"]) is not dict:
                    raise AdapterError("MCP params must be an object")
                if "id" not in message:
                    _observation(report, index, record, "diagnostic_notification" if method == "notifications/message" else "notification",
                                 connection_id=connection, method=method)
                    continue
                request_id = _identifier(message["id"])
                key = (connection, direction, request_id)
                if key in pending or (protocol_version != "2026-07-28" and key in seen):
                    _issue(report, "DUPLICATE_RPC_ID", index, "Request ID reused within its prohibited scope.")
                    continue
                if protocol_version == "2026-07-28":
                    meta = message.get("params", {}).get("_meta")
                    if (type(meta) is not dict or meta.get("io.modelcontextprotocol/protocolVersion") != protocol_version
                            or type(meta.get("io.modelcontextprotocol/clientInfo")) is not dict
                            or type(meta.get("io.modelcontextprotocol/clientCapabilities")) is not dict):
                        raise AdapterError("2026-07-28 requests require explicit protocol/client metadata")
                seen.add(key)
                generation[key] = generation.get(key, 0) + 1
                entry = {"method": method, "request_index": index, "call": None}
                if method == "tools/call":
                    if direction != "client_to_server":
                        raise AdapterError("tools/call requires client_to_server direction")
                    params = message.get("params", {})
                    tool = _string(params.get("name"), "tool name")
                    arguments = params.get("arguments", {})
                    if type(arguments) is not dict:
                        raise AdapterError("tool arguments must be an object")
                    call = {"source": "mcp-jsonrpc-capture", "connection_id": connection,
                            "request_id": message["id"], "request_id_type": request_id[0],
                            "generation": generation[key], "tool": tool, "arguments": arguments,
                            "request_index": index, "result_index": None,
                            "outcome": "no_result_observed", "trusted_collection": False,
                            "authorization_granted": False, "completion_accepted": False}
                    report["calls"].append(call)
                    entry["call"] = call
                pending[key] = entry
                _observation(report, index, record, "tool_request" if method == "tools/call" else "rpc_request",
                             connection_id=connection, request_id=message["id"], direction=direction)
                continue
            if "method" in message:
                raise AdapterError("method cannot be null")
            if ("result" in message) == ("error" in message):
                raise AdapterError("response must contain exactly one of result or error")
            request_id = _identifier(message.get("id"))
            opposite = DIRECTIONS[1] if direction == DIRECTIONS[0] else DIRECTIONS[0]
            key = (connection, opposite, request_id)
            entry = pending.pop(key, None)
            _observation(report, index, record, "rpc_result", connection_id=connection,
                         request_id=message["id"], direction=direction)
            if entry is None:
                _issue(report, "ORPHAN_OR_DUPLICATE_RPC_RESULT", index, "No opposite-direction request in this connection with matching typed ID.")
                continue
            call = entry["call"]
            if "error" in message:
                error = message["error"]
                if type(error) is not dict or type(error.get("code")) is not int or type(error.get("message")) is not str:
                    raise AdapterError("JSON-RPC error requires integer code and string message")
                if call is not None:
                    call.update(result_index=index, result={"error": error}, outcome="claimed_failure")
                continue
            result = message["result"]
            if type(result) is not dict:
                raise AdapterError("MCP result must be an object")
            result_type = result.get("resultType", "complete" if protocol_version != "2026-07-28" else None)
            if result_type not in {"complete", "input_required"}:
                raise AdapterError("missing or unsupported MCP resultType")
            if "isError" in result and type(result["isError"]) is not bool:
                raise AdapterError("MCP result.isError must be boolean")
            if call is not None:
                outcome = "claimed_failure" if result.get("isError") is True else "result_observed"
                if result_type == "input_required":
                    outcome = "requires_input"
                    _issue(report, "TOOL_REQUIRES_INPUT", index, "Tool has not completed; any retry is a separate request.")
                call.update(result_index=index, result=result, outcome=outcome)
        except (AdapterError, TypeError) as exc:
            _issue(report, "MALFORMED_MCP_RECORD", index, str(exc))
    for entry in pending.values():
        _issue(report, "MISSING_RPC_RESULT", entry["request_index"], "Request has no matching opposite-direction response.")
    return _finish(report, data)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("format", choices=("claude", "mcp"))
    parser.add_argument("input", type=Path)
    parser.add_argument("--mcp-version", choices=MCP_VERSIONS, default="2025-11-25")
    args = parser.parse_args(argv)
    try:
        records = load_jsonl(args.input)
        report = normalize_claude(records) if args.format == "claude" else normalize_mcp(records, protocol_version=args.mcp_version)
    except (AdapterError, OSError, RecursionError) as exc:
        report = _report(args.format)
        _issue(report, "IMPORT_ERROR", None, str(exc))
    print(json.dumps(report, indent=2, sort_keys=True, ensure_ascii=True, allow_nan=False))
    # There is deliberately no exit-0 verification path for imported logs.
    return 3 if report["structurally_valid"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
