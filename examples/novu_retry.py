"""Offline regression. Only synthetic inputs, never send requests."""

import argparse
import asyncio
import importlib.util
import json
import pathlib
import sys
import uuid

import httpx
import novu_py
from novu_py import Novu


def verify(cond, msg):
    if not cond:
        raise RuntimeError(msg)


def offline(event, args):
    if event in {"socket.connect", "socket.getaddrinfo"}:
        raise RuntimeError("network forbidden")


sys.addaudithook(offline)
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument(
    "--strict", action="store_true", help="exit 4 on any changed retry key"
)
parser.add_argument(
    "--explicit-only",
    action="store_true",
    help="test the per-operation key workaround only",
)
options = parser.parse_args()
gate = pathlib.Path(__file__).resolve().parents[1] / "contract_gate.py"
spec = importlib.util.spec_from_file_location("contract_gate", gate)
cg = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cg)
contract = {
    "tools": {
        "trigger": {
            "side_effect": "external_write",
            "idempotent": False,
            "input_schema": {"type": "object"},
        }
    }
}
verify(not cg.lint_contracts(contract), "contract invalid")


def rules(rows):
    return [r[0] for r in cg.check_trace(contract, rows)]


async def test(mode, explicit):
    # Capture actual request attempts before the synthetic 502 or 201.
    rows = []

    def respond(req):
        verify(
            req.method == "POST" and req.url.host == "fixture.example",
            "unexpected request",
        )
        key = req.headers.get("Idempotency-Key")
        verify(key and key.strip(), "missing key")
        i = len(rows)
        row = {
            "call_id": str(i),
            "tool": "trigger",
            "args": json.loads(req.content),
            "idempotency_key": key,
            "result": {"status": "error" if i % 2 == 0 else "ok"},
        }
        if i % 2:
            row["retry_of"] = str(i - 1)
        rows.append(row)
        if not i % 2:
            return httpx.Response(502, json={"message": "synthetic lost reply"})
        return httpx.Response(201, json={"acknowledged": True, "status": "processed"})

    t = httpx.MockTransport(respond)
    async with httpx.AsyncClient(transport=t) as ac:
        with httpx.Client(transport=t) as c:
            sdk = Novu(
                secret_key="fixture",
                server_url="https://fixture.example",
                client=c,
                async_client=ac,
            )
            for i in range(2):
                args = {
                    "trigger_event_request_dto": {
                        "workflow_id": "fixture-notification",
                        "to": f"synthetic-{i}",
                    }
                }
                if explicit:
                    args["idempotency_key"] = str(uuid.uuid4())
                if mode == "sync":
                    result = sdk.trigger(**args)
                else:
                    result = await sdk.trigger_async(**args)
                verify(result.result.acknowledged, "missing acknowledgement")
                verify(len(rows) == 2 * i + 2, "retry count")
                a, b = rows[-2:]
                verify(a["args"] == b["args"], "payload changed")
                if explicit:
                    verify(
                        a["idempotency_key"]
                        == b["idempotency_key"]
                        == args["idempotency_key"],
                        "explicit key changed",
                    )
    keys = [r["idempotency_key"] for r in rows]
    verify(set(keys[:2]).isdisjoint(keys[2:]), "key leaked across operations")
    verdict = rules(rows)
    expected = ["R4" for a, b in ((0, 1), (2, 3)) if keys[a] != keys[b]]
    verify(verdict == expected, "trace mismatch")
    # Negative controls over copies of captured attempts.
    verify(
        rules([rows[0], dict(rows[2], idempotency_key=keys[0])]) == ["R8"],
        "key conflict missed",
    )
    verify(
        rules([rows[0], dict(rows[1], idempotency_key=keys[0], retry_of="absent")])
        == ["R4"],
        "orphan missed",
    )
    verify(not rules(rows[::2]), "unexpected truncated trace result")
    print(
        mode,
        "explicit" if explicit else "generated",
        "attempts",
        len(rows),
        "distinct_keys",
        len(set(keys)),
        "rules",
        verdict,
        "conflict R8, orphan R4, dropped retries undetected",
        flush=True,
    )
    return len(verdict)


async def main():
    print("novu-py", novu_py.__version__, "httpx", httpx.__version__)
    drift = 0
    for mode in ["sync", "async"]:
        for explicit in [True] if options.explicit_only else [False, True]:
            drift += await test(mode, explicit)
    print("changed retry keys", drift)
    if options.strict and drift:
        sys.exit(4)


asyncio.run(main())
