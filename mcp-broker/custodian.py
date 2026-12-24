"""One ephemeral role per process. Only a trusted supervisor holds the pipe."""
import hmac
import os
from pathlib import Path
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
import broker as b
from confine import lock

g = b.g
ORDER = ["start", "grant", "dispatch", "result", "dispatch", "result", "verify", "claim", "end", "seal"]


def check_body(role, body, policy, expected):
    for k in ("run_id", "challenge"):
        b.need(body[k] == policy[k], "RUN")
    kind = body["kind"]
    b.need(expected and kind == expected[0][1], "ORDER")
    if kind == "seal":
        b.need(body["count"] == 9 and body["policy_sha256"] == g.digest(policy), "SEAL")
        return
    b.need(body["source"] == role and body["seq"] == expected[0][0], "ROLE")
    p = body["payload"]
    calls = policy["required_calls"]
    if kind == "grant":
        call = calls[0]
        b.need(p["tool"] == call["tool"] and p["call_id"] == call["call_id"]
               and p["args_sha256"] == g.digest(call["args"])
               and p["not_before_ns"] <= time.time_ns() <= p["expires_ns"] == policy["valid_until_ns"], "GRANT")
    if kind == "dispatch":
        b.need(p["call"] == calls[int(body["seq"] == 4)], "CALL")
    if kind == "verify":
        item, = p["checks"]
        snap = item["artifact"]
        b.need(item["ok"] is True and snap["path"] == b.TARGET and
               all(snap[k] == v for k, v in policy["artifacts"][b.TARGET].items()), "PREDICATE")


def run(role):
    lock()
    secret = os.urandom(32)
    policy = g.loads(sys.stdin.buffer.readline(65536))
    expected = [(i, k) for i, k in enumerate(ORDER) if g.ROLES.get(k, "collector") == role]
    issued = set()
    for line in sys.stdin.buffer:
        try:
            req = g.loads(line)
            body = req["body"]
            if req["op"] == "ready":
                value = [role, g.digest(policy)]
            elif req["op"] == "issue":
                check_body(role, body, policy, expected)
                value = g._mac(secret, role, body)
                issued.add(g.digest(body))
                expected.pop(0)
            else:
                b.need(req["op"] == "check", "OP")
                value = g.digest(body) in issued and hmac.compare_digest(g._mac(secret, role, body), req["tag"])
            response = dict(ok=True, value=value)
        except Exception:
            response = dict(ok=False)
        sys.stdout.buffer.write(g.canonical(response) + b"\n")
        sys.stdout.buffer.flush()


if __name__ == "__main__":
    run(sys.argv[1])
