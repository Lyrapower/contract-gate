"""Single-clause counterbalanced copy study. Standard library only."""
import argparse
import hashlib
import io
import json
import math
import platform
import re
import sys
import time
from pathlib import Path

import deliver_bench as db
import paired

HERE = Path(__file__).resolve().parent
SOURCE = "759d4d4c9b5fc0386da92eab89f3828d46336554c5aa6ce7938850dd765ce595"
PORTS = {"lmstudio": 1234, "ollama": 11434, "llamacpp": 18080}
CLAUSE = "Do not use Markdown code fences. "
BASE = paired.TEMPLATES["code"]
PROMPTS = {"code": BASE, "ban": BASE.replace("Code: {}", CLAUSE + "Code: {}")}
FENCE = re.compile(r"```([A-Za-z0-9_+.-]*)\r?\n([^`\r\n]+)\r?\n```")
CUT = {"natural_text_stop", "not_cut_by_max_tokens"}


def digest(data):
    return hashlib.sha256(data).hexdigest()


def canonical(obj):
    return json.dumps(obj, sort_keys=True, allow_nan=False, separators=(",", ":")).encode()


def score(text, expected, stream):
    # The only normalization permitted by PR 12 is outer whitespace.
    raw = text.strip()
    strict = stream and len(text) <= 200 and raw == expected
    shape, payload, language = "other", None, None
    if stream:
        match = FENCE.fullmatch(raw)
        if match:
            shape, language, payload = "fence", *match.groups()
        elif re.fullmatch("[0-9a-fA-F]+", raw):
            shape, payload = "bare", raw
    return dict(stream_ok=stream, accepted=strict, shape=shape if stream else None,
                format_ok=shape == "bare" if stream else None, language=language,
                payload=payload, content_ok=payload == expected if payload is not None else None)


def summarize(pairs, arms):
    result = {}
    for arm in arms:
        rows = [p[arm] for p in pairs]
        result[arm] = dict(n=len(rows), **{
            key: sum(r[key] is True for r in rows)
            for key in ("stream_ok", "accepted", "format_ok", "content_ok")},
            content_unknown=sum(r["content_ok"] is None for r in rows),
            fence_only=sum(r["shape"] == "fence" and r["content_ok"] for r in rows),
            fence_and_wrong=sum(r["shape"] == "fence" and not r["content_ok"] for r in rows))
    a, b = arms
    for metric in ("accepted", "format_ok", "content_ok"):
        table = {}
        for first in ("all", a, b):
            block = [p for p in pairs if first == "all" or p["first"] == first]
            cells = dict(both=0, neither=0, a_only=0, b_only=0, unknown=0)
            for p in block:
                x, y = p[a][metric], p[b][metric]
                key = ("unknown" if None in (x, y) else "both" if x and y else
                       "a_only" if x else "b_only" if y else "neither")
                cells[key] += 1
            table[first] = cells
        u, v = table["all"]["a_only"], table["all"]["b_only"]
        n = u + v
        if not table["all"]["unknown"]:
            table["delta_b_minus_a"] = (v-u)/len(pairs)
            table["exact_two_sided_p"] = min(1, 2*sum(math.comb(n, i)
                                                       for i in range(min(u,v)+1))/2**n)
        result[metric] = table
    return dict(arms=list(arms), **result)


def historical():
    data = (HERE/"samples/paired.json").read_bytes()
    if digest(data) != SOURCE:
        raise ValueError("PR 12 sample digest mismatch")
    old = json.loads(data)
    plan = paired.design(old["seed"], 20)
    if old["design_sha256"] != digest(json.dumps([plan, paired.TEMPLATES]).encode()):
        raise ValueError("original plan mismatch")
    pairs = []
    for (target, first), row in zip(plan, old["pairs"], strict=True):
        p = dict(expected=target, first=first)
        if (row["expected"], row["first"]) != (target, first):
            raise ValueError("pair mismatch")
        for run in row["runs"]:
            s = score(run["text"], target, run["stream_ok"] and run["finish"] == "stop"
                      and not run["failed"] and len(run["text"]) < 200)
            if run["accepted"] != s["accepted"]:
                raise ValueError("historical verdict mismatch")
            p[run["style"]] = s
        pairs.append(p)
    return dict(source_sha256=SOURCE, scope="recorded fields only, no historical SSE",
                summary=summarize(pairs, ("code","plain")), pairs=pairs)


def plan(seed, count):
    trials = [("warmup", a, "abc123789def", 128) for a in PROMPTS]
    trials.append(("cut", "code", "76b832d4fd17", 1))
    for i, (target, first) in enumerate(paired.design(seed, count), 1):
        order = ("code", "ban") if first == "code" else ("ban", "code")
        trials.extend((i, arm, target, 128) for arm in order)
    return [dict(pair=i, arm=a, expected=t, limit=k, prompt=PROMPTS[a].format(t))
            for i,a,t,k in trials]


def evaluate(meta, records):
    trials = plan(meta["seed"], meta["pairs"])
    if digest(canonical(trials)) != meta["design_sha256"]:
        raise ValueError("design mismatch")
    pairs, failures = [], []
    for i, (trial, r) in enumerate(zip(trials, records, strict=True)):
        if ("report" in r) == ("error" in r):
            raise ValueError("need exactly one report or error")
        if canonical(r["trial"]) != canonical(trial):
            raise ValueError("missing, reordered or changed trial")
        arm, target = trial["arm"], trial["expected"]
        report = r.get("report")
        if report is None:
            failures.append([i, r["error"]])
            s = score("", target, False)
        else:
            request = dict(model=meta["model"], stream=True, temperature=0,
                           stream_options={"include_usage": True}, max_tokens=trial["limit"],
                           messages=[dict(role="user", content=trial["prompt"])])
            if (canonical(request) != canonical(report["request"]) or report["status"] != 200
                    or report["media_type"] != "text/event-stream"):
                raise ValueError("request or HTTP contract changed")
            replay = db._read(io.BytesIO("".join(report["sse"]).encode()), meta["model"],
                              trial["limit"], None, True, time.perf_counter(), True)
            for key in replay.keys() - {"total_s","ttft_s","itl_s","tok_per_s_user"}:
                if canonical(report[key]) != canonical(replay[key]):
                    raise ValueError("SSE replay mismatch: " + key)
            s = score(replay["full_text"], target, replay["ok"])
            failed = {k for k,v in replay["checks"].items() if not v}
            if trial["pair"] == "cut":
                if not (failed == CUT and replay["finish_reason"] == "length"
                        and replay["output_tokens"] == 1):
                    failures.append([i, "cut control failed"])
            elif failed:
                failures.append([i, sorted(failed)])
        if i >= 3:
            if (i-3) % 2 == 0:
                pairs.append(dict(first=arm, expected=target))
            pairs[-1][arm] = s
    return dict(valid=not failures, failures=failures, pairs=pairs,
                summary=None if failures else summarize(pairs, tuple(PROMPTS)))


def measure(backend, model, seed, pairs, timeout, port, notes):
    if not (model.strip() and 1 <= port <= 65535 and 0 < timeout <= 3600):
        raise ValueError("invalid model, port or timeout")
    trials = plan(seed, pairs)
    meta = dict(backend=backend, port=port, model=model, pairs=pairs, seed=seed,
                timeout=timeout, notes=notes, python=platform.python_version(),
                platform=platform.platform(), design_sha256=digest(canonical(trials)))
    records = []
    for trial in trials:
        record = dict(trial=trial)
        records.append(record)
        try:
            record["report"] = db.run(f"http://127.0.0.1:{port}", model, trial["prompt"],
                                      trial["limit"], timeout=timeout, local_check=True,
                                      capture=True)
        except (OSError, ValueError, OverflowError) as exc:
            record["error"] = type(exc).__name__ + ": " + str(exc)[:160]
    return dict(meta=meta, records=records, analysis=evaluate(meta, records))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="mode", required=True)
    sub.add_parser("history")
    sub.add_parser("verify").add_argument("file", type=Path)
    run = sub.add_parser("run")
    run.add_argument("--backend", choices=PORTS, required=True)
    run.add_argument("--model", required=True)
    run.add_argument("--port", type=int)
    run.add_argument("--pairs", type=int, default=20)
    run.add_argument("--seed", type=int, default=1225)
    run.add_argument("--timeout", type=float, default=60)
    run.add_argument("--notes", default="unspecified")
    args = vars(parser.parse_args())
    mode = args.pop("mode")
    if mode == "history":
        result = historical()
    elif mode == "verify":
        receipt = json.loads(args["file"].read_bytes(), object_pairs_hook=db._unique)
        result = evaluate(receipt["meta"], receipt["records"])
        if canonical(receipt["analysis"]) != canonical(result):
            raise ValueError("analysis mismatch")
    else:
        if args["port"] is None:
            args["port"] = PORTS[args["backend"]]
        result = measure(**args)
    print(json.dumps(result, indent=2, allow_nan=False))
    return 0 if result.get("analysis", result).get("valid", True) else 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, KeyError, TypeError, OverflowError) as e:
        sys.exit("Invalid input or receipt: " + str(e))
