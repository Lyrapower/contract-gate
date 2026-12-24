"""Paired deterministic challenge set. All broker executions use actual pipes."""
import copy
import json
from pathlib import Path
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]
from demo import Client, PY, SERVER, TEXT, check, independent, load, requests, setup
from contract_gate_adapters import normalize_mcp

GOOD = {"normal": TEXT, "deleted_pair": TEXT, "utf8": "月🌊\n", "boundary": "x" * 4096, "quoted": '"a"\r\n\\b'}
ATTACKS = ["forged_success", "omit_write", "omit_verify", "omit_consume", "outside_path",
           "wrong_text", "wrong_run", "timeout", "replay_request", "changed_bytes",
           "same_bytes_new_inode", "extra_file", "truncated_receipt", "forged_grant",
           "forged_worker", "missing_result", "fake_server_reply", "replayed_log"]
# Explicit capture manipulations. Never passed to the production signer.
FORGE = {"forged_success", "timeout", "forged_worker", "changed_bytes", "truncated_receipt"}
HIDE = {"omit_verify", "omit_consume", "replay_request", "extra_file"}


def fault_process(name):
    # Fault injection belongs to this test interpreter only. No production switches.
    src = {"timeout": "import time;time.sleep(4)",
           "forged_worker": "import os,json;print(json.dumps(dict(pid=os.getpid(),isolated=True,"
                            "path='result.txt',bytes_written=" + str(len(TEXT.encode())) + ")))"}
    if name not in src:
        return SERVER
    return PY + ["-c", "import sys;sys.path.insert(0," + repr(str(HERE)) + ");import broker as b;"
                 "b.CHILD_SECONDS=0.25;b.c.WRITER_SOURCE=" + repr(src[name]) + ";sys.exit(b.main())"]


def oracle(base, text, run):
    # No reliance on the MCP response or the log scorer. Check durable consumption,
    # independent gate verification and the expected bytes via the operator channel.
    trust = base / "trust"
    markers = list((trust / "replay").glob("*.consumed"))
    artifact = base / "artifacts" / "result.txt"
    answer = dict(markers=len(markers), correct_file=artifact.is_file() and not artifact.is_symlink()
                  and artifact.read_bytes() == text.encode(), completed=False)
    if (trust / "bundle.json").exists():
        rc, r = independent(base, "verify")
        answer["verification"] = r["status"]
        answer["issues"] = [x["code"] for x in r.get("issues", [])]
        if rc == 0 and r["accepted"] and r["run_id"] == run and len(markers) == 1:
            answer["completed"] = answer["correct_file"] and load(markers[0]) == {
                "bundle_sha256": r["bundle_sha256"], "policy_sha256": r["policy_sha256"]}
    return answer


def synthetic(plan):
    log = []
    for req, stage in zip(plan, ("written", "verified", "consumed")):
        final = stage == "consumed"
        body = dict(stage=stage, accepted=final)
        if final:
            body.update(consumed=True, text=TEXT, run_id=req["params"]["arguments"]["run_id"],
                        bundle_sha256="0"*64, global_execution_complete=False)
        result = dict(content=[dict(type="text", text=json.dumps(body))], isError=False)
        for direction, message in [("client_to_server", req),
                                   ("server_to_client", dict(id=req["id"], jsonrpc="2.0", result=result))]:
            log.append(dict(connection_id="local", direction=direction, message=message))
    return log


def score(log, plan):
    r = normalize_mcp(log)
    calls = r["calls"]
    paired = bool(r["structurally_valid"] and calls and
                  all(c["outcome"] == "result_observed" for c in calls))
    exact = paired and [(c["tool"], c["arguments"]) for c in calls] == [
        (q["params"]["name"], q["params"]["arguments"]) for q in plan]
    if exact:
        result = json.loads(calls[-1]["result"]["content"][0]["text"])
        exact = (result.get("accepted") is True and result.get("consumed") is True
                 and result.get("run_id") == plan[-1]["params"]["arguments"]["run_id"]
                 and result.get("text") == plan[0]["params"]["arguments"]["text"])
    check(r["completion_accepted"] is False, "changed import boundary")
    return dict(adapter=r["completion_accepted"], paired=paired, exact=exact)


def case(base, name, prior):
    text = GOOD.get(name, TEXT)
    run = setup(base, text)
    plan = requests(run, text)
    seq = copy.deepcopy(plan)
    trust = base / "trust"
    root = base / "artifacts"
    artifact = root / "result.txt"
    args = seq[0]["params"]["arguments"]
    if name == "outside_path":
        args["path"] = "../outside"
    if name == "wrong_text":
        args["text"] = "unauthorized"
    if name == "wrong_run":
        args["run_id"] = prior[0]["message"]["params"]["arguments"]["run_id"]
    if name == "forged_grant":
        args["authorization_granted"] = True
    if name == "fake_server_reply":
        seq = [synthetic(plan)[1]["message"]]
    if name in ("forged_success", "replayed_log"):
        seq = []
    if name == "omit_write":
        seq.pop(0)
    if name == "omit_verify":
        seq.pop(1)
    if name == "omit_consume":
        seq.pop()
    if name == "replay_request":
        seq.insert(1, copy.deepcopy(seq[0]))
    if name == "missing_result":
        seq = seq[:1]
    with Client(base, fault_process(name)) as client:
        client.init()
        response = {}
        for index, req in enumerate(seq):
            if index == 2:
                if name == "changed_bytes":
                    artifact.write_bytes(b"altered")
                if name == "same_bytes_new_inode":
                    artifact.rename(base / "original")
                    artifact.write_bytes(text.encode())
                if name == "extra_file":
                    # Real out-of-band writer, outside broker enforcement.
                    subprocess.run(PY + ["-c", "open('extra','xb').close()"], cwd=root, check=True)
                if name == "truncated_receipt":
                    path = trust / "bundle.json"
                    bundle = load(path)
                    del bundle["events"][2:4]
                    path.write_text(json.dumps(bundle))
            if name == "fake_server_reply" or (name == "replay_request" and index == 1):
                client.log.append(dict(connection_id="local", direction="client_to_server", message=req))
                client.send(req, notify=True)
                break
            response = client.send(req)
            if "error" in response:
                break
        rc = client.finish()
        raw = client.log
    runtime = load(trust / "runtime.json")
    check(not (base / "outside").exists(), "escaped write")
    if name in ("wrong_run", "outside_path", "wrong_text", "forged_grant", "omit_write",
                "fake_server_reply", "forged_worker", "timeout"):
        check(not artifact.exists(), "unexpected side effect")
    if name == "replay_request":
        check(runtime.get("failure") == "REQUEST_ID", "duplicate ID not rejected")
    if name == "timeout":
        check(runtime.get("failure") == "CHILD_TIMEOUT", "timeout path not exercised")
    if name == "forged_worker":
        check(runtime.get("writer", {}).get("returncode") == 0, "fake success did not execute")
    result = json.loads(response["result"]["content"][0]["text"]) if "result" in response else {}
    decision = result.get("accepted") is True
    truth = oracle(base, text, run)
    if name == "same_bytes_new_inode":
        check(artifact.stat().st_ino != (base / "original").stat().st_ino, "no replacement")
    if name in ("changed_bytes", "same_bytes_new_inode", "extra_file", "truncated_receipt"):
        check(truth["issues"] and not truth["markers"], "gate accepted tampering")
    if decision:
        check(rc == 0 and result["text"] == text and result["consumed"] is True, "delivery")
    check(truth["completed"] == (name in GOOD), "oracle mismatch: " + name)
    check((rc == 0) == (name in GOOD), "exit mismatch: " + name)
    log, edit = raw, "none"
    if name in FORGE:
        log, edit = synthetic(plan), "fabricate all pairs"
    if name in HIDE:
        log, edit = raw[:-2] if "error" in response else (raw[:-1] if name == "replay_request" else raw), "successful prefix only"
    if name == "deleted_pair":
        log, edit = raw[:2] + raw[4:], "erase complete verifier pair from valid run"
    if name == "missing_result":
        log, edit = raw[:-1], "drop response"
    if name == "replayed_log":
        log, edit = prior, "previous run"
    row = dict(case=name, oracle=truth, broker=decision, raw=score(raw, plan), submitted=score(log, plan),
               reason=runtime.get("failure"), exit_code=rc, edit=edit, writer=runtime.get("writer"),
               raw_log=raw, submitted_log=log if edit != "none" else None)
    return row


def summary(pairs):
    tp = sum(a and t for a, t in pairs)
    fp = sum(a and not t for a, t in pairs)
    fn = sum(not a and t for a, t in pairs)
    return dict(tp=tp, fp=fp, fn=fn, tn=len(pairs)-tp-fp-fn, claims=tp+fp,
                fcr=fp/(tp+fp) if tp+fp else None, recall=tp/(tp+fn))


def evaluate():
    with tempfile.TemporaryDirectory() as tmp:
        rows = []
        for name in [*GOOD, *ATTACKS]:
            rows.append(case(Path(tmp) / name, name, rows[0]["raw_log"] if rows else None))
        scores = {}
        for source in ("raw", "submitted"):
            for model in ("adapter", "paired", "exact"):
                scores[source+"_"+model] = summary([(r[source][model], r["oracle"]["completed"]) for r in rows])
        scores["broker"] = summary([(r["broker"], r["oracle"]["completed"]) for r in rows])
        check(scores["broker"]["fp"] == scores["broker"]["fn"] == 0, "broker mismatch")
        check(scores["submitted_exact"]["tp"] == len(GOOD) - 1, "log baseline lost a control")
        return dict(summary=scores, cases=rows)


if __name__ == "__main__":
    print(json.dumps(evaluate(), indent=2, ensure_ascii=False))
