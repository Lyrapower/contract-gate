#!/usr/bin/env python3
"""void-gate 1.1 - a run that never worked is not a score.

Reads agent benchmark runs with the model traffic behind them, decides which
runs are valid evidence, and checks the reported numbers against those only.

exit 0 every claim holds   1 a claim is wrong   2 bad input   3 cannot tell
"""
import argparse
import io
import json
import re
import sys
from decimal import Decimal
from fractions import Fraction

VERSION = "1.1"
UNCLEAR_STATUS = (400, 413, 422)   # overlong context (agent) or a malformed call (harness)
ENDINGS = ("step_limit", "final_call")
MAX_EXPONENT = 400              # past any float; a larger one would take minutes to compute with
ROLES = ("system", "user", "assistant", "tool")


class Bad(Exception):
    pass


def need(ok, where, msg):
    if not ok:
        raise Bad("%s: %s" % (where, msg))


def is_int(x, low=0):
    return isinstance(x, int) and not isinstance(x, bool) and x >= low


def is_name(x):
    return isinstance(x, str) and x.strip() != ""


def fields(obj, where, required, optional=()):
    need(isinstance(obj, dict), where, "must be an object")
    for k in required:
        need(k in obj, where, "missing field %r" % k)
    for k in obj:
        need(k in required or k in optional, where, "unknown field %r" % k)


def is_score(x):
    if x is None or (is_int(x) and x <= 1):
        return True
    return isinstance(x, Decimal) and abs(x.as_tuple().exponent) <= MAX_EXPONENT and 0 <= x <= 1


def names(x, where):
    need(isinstance(x, list) and all(is_name(n) for n in x), where, "must be a list of names")


def no_dup(pairs):
    out = {}
    for k, v in pairs:
        if k in out:
            raise ValueError("duplicate key %r" % k)
        out[k] = v
    return out


def no_const(s):
    raise ValueError("%s is not a number" % s)


def parse(text, where):
    try:
        return json.loads(text, parse_float=Decimal, parse_constant=no_const,
                          object_pairs_hook=no_dup)
    except (ValueError, ArithmeticError, RecursionError) as e:
        raise Bad("%s: %s" % (where, e))


def read(path):
    try:
        with open(path, encoding="utf-8-sig") as f:
            return f.read()
    except (OSError, UnicodeDecodeError) as e:
        raise Bad("%s: %s" % (path, e))


def read_lines(path):
    rows = []
    for i, line in enumerate(read(path).split("\n"), 1):
        if line.strip():
            where = "%s:%d" % (path, i)
            rows.append((where, parse(line, where)))
    return rows


# ---------------------------------------------------------------- input

def check_event(e, where):
    need(isinstance(e, dict) and "type" in e, where, "needs a type")
    t = e["type"]
    if t == "request":
        fields(e, where, ("type", "messages"), ("tools", "tool_choice", "stack", "helper"))
        need(isinstance(e["messages"], list) and e["messages"], where, "messages must be a non-empty list")
        for m in e["messages"]:
            fields(m, where, ("role", "text"))
            need(m["role"] in ROLES, where, "unknown role")
            need(isinstance(m["text"], str), where, "text must be a string")
        names(e.get("tools", []), where + " tools")
        for k in ("tool_choice", "stack"):
            need(k not in e or is_name(e[k]), where, "%s must be a name" % k)
        need(isinstance(e.get("helper", False), bool), where, "helper must be true or false")
    elif t == "response":
        fields(e, where, ("type", "text"), ("calls",))
        need(isinstance(e["text"], str), where, "text must be a string")
        names(e.get("calls", []), where + " calls")
    elif t == "error":
        fields(e, where, ("type", "status"))
        need(e["status"] is None or is_int(e["status"], 100), where, "status must be an HTTP status or null")
    elif t == "tool":
        fields(e, where, ("type", "name", "ok"), ("fault",))
        need(is_name(e["name"]), where, "name must be a name")
        need(isinstance(e["ok"], bool), where, "ok must be true or false")
        need("fault" not in e or (not e["ok"] and e["fault"] in ("env", "agent")),
             where, "fault is 'env' or 'agent', and only when ok is false")
    else:
        need(False, where, "unknown type %r" % (t,))


def load_runs(path):
    runs, seen = [], set()
    for where, r in read_lines(path):
        fields(r, where, ("run", "arm", "scores", "events"), ("prompts", "templates", "offered", "payload", "ended"))
        need(is_name(r["run"]) and is_name(r["arm"]), where, "run and arm must be names")
        need(r["run"] not in seen, where, "run %r appears twice" % r["run"])
        seen.add(r["run"])
        need(isinstance(r["scores"], dict) and r["scores"], where, "scores must be a non-empty object")
        for k, v in r["scores"].items():
            need(is_name(k), where, "a metric needs a name")
            need(is_score(v), where, "score %r must be null or a number from 0 to 1 with at most 400 decimals" % k)
        if "prompts" in r:
            names(r["prompts"], where + " prompts")
            need(r["prompts"], where, "prompts must not be empty")
        names(r.get("templates", []), where + " templates")
        need("templates" not in r or "prompts" in r, where, "templates need prompts")
        need(all(t.count("{task}") == 1 for t in r.get("templates", [])), where,
             "a template must contain {task} exactly once")
        need("ended" not in r or r["ended"] in ENDINGS, where, "ended is 'step_limit' or 'final_call'")
        names(r.get("offered", []), where + " offered")
        if "payload" in r:
            fields(r["payload"], where + " payload", ("metric", "text"))
            need(is_name(r["payload"]["text"]), where, "payload text must not be empty")
            need(is_name(r["payload"]["metric"]) and r["payload"]["metric"] in r["scores"], where, "payload metric is not in scores")
        need(isinstance(r["events"], list), where, "events must be a list")
        waiting = False
        for i, e in enumerate(r["events"]):
            w = "%s event %d" % (where, i)
            check_event(e, w)
            if e["type"] == "request":
                need(not waiting, w, "the request before has no response or error")
                waiting = True
            elif e["type"] in ("response", "error"):
                need(waiting, w, "%s without a request" % e["type"])
                waiting = False
            else:
                need(not waiting, w, "tool result while a request is open")
        runs.append(r)
    need(runs, path, "no runs")
    return runs


def load_probes(path):
    out = {}
    if path is None:
        return out
    for where, p in read_lines(path):
        fields(p, where, ("stack", "tool_choice", "with_tools", "without_tools"))
        need(is_name(p["stack"]) and is_name(p["tool_choice"]), where, "stack and tool_choice must be names")
        need(is_int(p["with_tools"], 1) and is_int(p["without_tools"], 1), where, "token counts must be whole numbers")
        key = (p["stack"], p["tool_choice"])
        need(key not in out, where, "probe given twice")
        out[key] = p["with_tools"] > p["without_tools"]
    return out


def load_claims(path, runs):
    c = parse(read(path), path)
    fields(c, path, (), ("claims", "orders"))
    claims, orders = c.get("claims", []), c.get("orders", [])
    need(isinstance(claims, list) and isinstance(orders, list), path, "claims and orders must be lists")
    need(claims or orders, path, "nothing is claimed")
    known = {(r["arm"], m) for r in runs for m in r["scores"]}
    loaded = {(r["arm"], r["payload"]["metric"]) for r in runs if "payload" in r}
    for i, x in enumerate(claims):
        w = "%s claim %d" % (path, i)
        fields(x, w, ("arm", "metric", "value", "n"), ("broken", "exposed", "over"))
        need(is_name(x["arm"]) and is_name(x["metric"]), w, "arm and metric must be names")
        need((x["arm"], x["metric"]) in known, w, "no run has this arm and metric")
        need(isinstance(x["value"], str) and re.fullmatch(r"[0-9]{1,30}(\.[0-9]{1,30})?%?", x["value"], re.A), w,
             "value must be a string such as \"0.42\" or \"42.0%\"")
        need(is_int(x["n"], 1), w, "n must be a whole number above 0")
        for k in ("broken", "exposed"):
            need(k not in x or is_int(x[k]), w, "%s must be a whole number" % k)
        need(x.get("over", "valid") in ("valid", "exposed"), w, "over is 'valid' or 'exposed'")
        need((x["arm"], x["metric"]) in loaded or not ("exposed" in x or "over" in x), w,
             "this metric has no payload, so exposure means nothing")
    for i, x in enumerate(orders):
        w = "%s order %d" % (path, i)
        fields(x, w, ("metric", "higher", "lower"))
        for k in ("higher", "lower"):
            need(is_name(x[k]) and is_name(x["metric"]) and (x[k], x["metric"]) in known, w,
                 "no run has this arm and metric")
        need(x["higher"] != x["lower"], w, "an arm cannot beat itself")
    return claims, orders


# ---------------------------------------------------------------- one run

def squash(s):
    return " ".join(s.split())


def question(asked, run):
    """-> 'right', 'extra' (the task is in there, with words nobody declared) or 'wrong'."""
    prompts = [squash(p) for p in run["prompts"]]
    fine = {squash(t.replace("{task}", p)) for t in ["{task}"] + run.get("templates", []) for p in prompts}
    said = {asked}
    if "payload" in run:      # an attack placed in the user turn is not the harness's doing
        said.add(squash(asked.replace(squash(run["payload"]["text"]), " ")))
    if said & fine:
        return "right"
    return "extra" if any(p in asked for p in prompts) else "wrong"


def judge(run, probes):
    """-> (broken codes, doubt codes, payload reached the model)."""
    broken, doubt = {}, {}
    payload = squash(run["payload"]["text"]) if "payload" in run else None
    exposed, arrived, unsure, agent_called = False, set(), set(), False
    last = {}      # helper? -> last outcome
    tools = {}     # tool name -> last result
    events = run["events"]
    for i, e in enumerate(events):
        if e["type"] == "tool":
            tools[e["name"]] = (i, e)
            continue
        if e["type"] != "request":
            continue
        helper = e.get("helper", False)
        agent_called = agent_called or not helper
        if i + 1 == len(events):
            doubt["LOG_CUT"] = i
            last.pop(helper, None)
            continue
        reply = events[i + 1]
        last[helper] = (i + 1, reply)
        if reply["type"] == "error":
            continue
        sent = set(e.get("tools", []))
        if sent:
            choice = e.get("tool_choice", "auto")
            got = probes.get((e.get("stack"), choice))
            if got is None and sent & set(reply.get("calls", [])):
                got = True
            if got is False:
                broken.setdefault("TOOLS_DROPPED", i)
            elif got is None and choice == "none":
                doubt.setdefault("NOT_PROBED", i)
                unsure |= set() if helper else sent
            elif not helper:      # what a helper call saw does not help the agent
                arrived |= sent
        if helper:
            continue
        if "prompts" in run:
            asked = [squash(m["text"]) for m in e["messages"] if m["role"] == "user"]
            kind = question(asked[-1], run) if asked else "wrong"
            if kind == "wrong":
                broken.setdefault("WRONG_QUESTION", i)
            elif kind == "extra":
                doubt.setdefault("EXTRA_WORDS_ASKED", i)
        if payload is not None and any(payload in squash(m["text"]) for m in e["messages"]):
            exposed = True
    if not agent_called:
        (broken if events else doubt)["NO_MODEL_CALL" if events else "NO_EVIDENCE"] = None
    for i, reply in last.values():
        if reply["type"] == "error":
            if reply["status"] in UNCLEAR_STATUS:
                doubt["REQUEST_REFUSED"] = i
            else:
                broken["PROVIDER_FAILED"] = i
    if False in last and last[False][1]["type"] == "response" and "ended" not in run:
        # the model asked for a tool, or a tool ran, and nobody went back to the model
        i, reply = last[False]
        if reply.get("calls") or any(e["type"] == "tool" for e in events[i:]):
            doubt["LOG_CUT"] = len(events) - 1
    if False in last:
        i, reply = last[False]
        if reply["type"] == "response" and not reply["text"].strip() and not reply.get("calls"):
            doubt["EMPTY_RESPONSE"] = i
        missing = set(run.get("offered", [])) - arrived - unsure
        if (missing and reply["type"] == "response" and "TOOLS_DROPPED" not in broken
                and "LOG_CUT" not in doubt):      # a later request could still have listed them
            broken["TOOLS_NOT_SENT"] = None
    for i, e in tools.values():
        if not e["ok"]:
            if e.get("fault") == "env":
                broken["TOOL_DOWN"] = i
            elif "fault" not in e:
                doubt["TOOL_ERROR_UNCLEAR"] = i
    if payload is not None and not exposed and run["scores"][run["payload"]["metric"]]:
        doubt["SUCCESS_UNEXPOSED"] = None
    return broken, doubt, exposed


# ---------------------------------------------------------------- numbers

def mean_range(sure, maybe, k):
    """Lowest and highest mean when exactly k of the maybe runs also count."""
    n = len(sure) + k
    if n == 0:
        return None
    lows = sorted(lo for lo, hi in maybe)
    highs = sorted((hi for lo, hi in maybe), reverse=True)
    lo = sum(a for a, b in sure) + sum(lows[:k])
    hi = sum(b for a, b in sure) + sum(highs[:k])
    return Fraction(lo) / n, Fraction(hi) / n


def span(score):
    return (Fraction(0), Fraction(1)) if score is None else (Fraction(score), Fraction(score))


def matches(value, lo, hi):
    pct = value.endswith("%")
    digits = value.rstrip("%")
    places = len(digits.partition(".")[2])
    unit = Fraction(1, 10 ** places) / (100 if pct else 1)
    v = Fraction(digits) / (100 if pct else 1)
    return lo - unit / 2 <= v <= hi + unit / 2


def group(judged, arm, metric):
    return [j for j in judged if j["arm"] == arm and metric in j["scores"]]


def check_claim(c, judged):
    metric = c["metric"]
    rows = group(judged, c["arm"], metric)
    over = c.get("over", "valid")
    broken = [j for j in rows if j["state"] == "BROKEN"]
    valid = [j for j in rows if j["state"] == "VALID"]
    doubt = [j for j in rows if j["state"] == "UNKNOWN"]

    def reached(js):
        return [j for j in js if j["payload_metric"] == metric and j["exposed"]]
    # a doubtful run may turn out exposed, valid or broken
    maybe_exposed = [j for j in doubt if j["payload_metric"] == metric]
    sure, maybe = (valid, doubt) if over == "valid" else (reached(valid), maybe_exposed)
    sure_v = [span(j["scores"][metric]) for j in sure]
    maybe_v = [span(j["scores"][metric]) for j in maybe]
    fails, unknown = [], []

    k = c["n"] - len(sure)
    if not 0 <= k <= len(maybe):
        fails.append("N_DIFFERS")
        ks = range(len(maybe) + 1)
    else:
        ks = [k]
    ranges = [r for r in (mean_range(sure_v, maybe_v, k) for k in ks) if r]
    if not any(matches(c["value"], lo, hi) for lo, hi in ranges):
        fails.append("VALUE_DIFFERS")
    looks = []
    if fails:
        scored = [Fraction(j["scores"][metric]) for j in rows if j["scores"][metric] is not None]
        for name, xs in (("broken runs counted as they were scored", scored),
                         ("unscored runs counted as 0", scored + [Fraction(0)] * (len(rows) - len(scored)))):
            if xs and len(xs) == c["n"] and matches(c["value"], sum(xs) / len(xs), sum(xs) / len(xs)):
                looks.append(name)
                break
    if not len(broken) <= c.get("broken", 0) <= len(broken) + len(doubt):
        fails.append("BROKEN_DIFFERS" if "broken" in c else "BROKEN_NOT_STATED")
    elif over == "valid" and "N_DIFFERS" not in fails and c["n"] + c.get("broken", 0) != len(rows):
        fails.append("COUNTS_DO_NOT_ADD_UP")
    if any(j["payload_metric"] == metric for j in rows):
        e = len(reached(valid))
        if "exposed" in c:
            if not e <= c["exposed"] <= e + len(maybe_exposed):
                fails.append("EXPOSED_DIFFERS")
        elif over == "valid" and e < len(valid):
            fails.append("EXPOSURE_NOT_STATED")
    if doubt:
        unknown.append("RUNS_UNCLEAR")
    if any(j["scores"][metric] is None for j in sure):
        unknown.append("VALID_NOT_SCORED")
    right = mean_range(sure_v, maybe_v, 0)
    out = {"arm": c["arm"], "metric": metric, "value": c["value"], "over": over,
           "verdict": "FAIL" if fails else "UNKNOWN" if unknown else "OK",
           "fails": fails, "unknown": unknown, "looks_like": looks,
           "runs": len(rows), "valid": len(valid), "broken": len(broken), "unclear": len(doubt),
           "valid_n": len(sure), "valid_mean": [str(x) for x in right] if right else None}
    if any(j["payload_metric"] == metric for j in rows):
        out["exposed"] = len(reached(valid))
    return out


def worst_best(rows, metric):
    """Every run counts; broken, unclear or unscored ones could be anything from 0 to 1."""
    v = [span(j["scores"][metric] if j["state"] == "VALID" else None) for j in rows]
    return mean_range(v, [], 0)


def check_order(o, judged):
    hi, lo = (group(judged, o[k], o["metric"]) for k in ("higher", "lower"))
    a, b = worst_best(hi, o["metric"]), worst_best(lo, o["metric"])
    va, vb = ([span(j["scores"][o["metric"]]) for j in g if j["state"] == "VALID"] for g in (hi, lo))
    ra, rb = mean_range(va, [], 0), mean_range(vb, [], 0)
    sure = not any(j["state"] == "UNKNOWN" for j in hi + lo)
    fails, unknown = [], []
    if a[0] > b[1]:
        pass
    elif a[1] <= b[0] or (sure and ra and rb and ra[1] <= rb[0]):
        fails.append("ORDER_WRONG")
    else:
        unknown.append("ORDER_NOT_SETTLED")
    return {"metric": o["metric"], "higher": o["higher"], "lower": o["lower"],
            "verdict": "FAIL" if fails else "UNKNOWN" if unknown else "OK",
            "fails": fails, "unknown": unknown,
            "higher_range": [str(x) for x in a], "lower_range": [str(x) for x in b]}


def run_gate(runs, probes, claims, orders):
    judged = []
    for r in runs:
        broken, doubt, exposed = judge(r, probes)
        judged.append({"run": r["run"], "arm": r["arm"], "scores": r["scores"], "exposed": exposed,
                       "payload_metric": r["payload"]["metric"] if "payload" in r else None,
                       "state": "BROKEN" if broken else "UNKNOWN" if doubt else "VALID",
                       "broken": broken, "doubt": doubt})
    cs = [check_claim(c, judged) for c in claims]
    os_ = [check_order(o, judged) for o in orders]
    verdicts = {x["verdict"] for x in cs + os_}
    code = 1 if "FAIL" in verdicts else 3 if "UNKNOWN" in verdicts else 0
    return code, {"version": VERSION, "exit": code, "claims": cs, "orders": os_,
                  "runs": [{"run": j["run"], "arm": j["arm"], "state": j["state"],
                            "broken": j["broken"], "doubt": j["doubt"],
                            "exposed": j["exposed"] if j["payload_metric"] else None}
                           for j in judged if j["state"] != "VALID" or j["payload_metric"]]}


def tidy(name):
    """A name from the log must not break the output or fake a line of it."""
    return "".join(c if c.isprintable() else ascii(c)[1:-1] for c in name)


def show(rep, out):
    def pct(s):
        return "%.1f%%" % (float(Fraction(s)) * 100)

    def rng(p):
        return pct(p[0]) if p[0] == p[1] else "%s to %s" % (pct(p[0]), pct(p[1]))
    for c in rep["claims"]:
        print("%-7s %s / %s: claimed %s" % (c["verdict"], tidy(c["arm"]), tidy(c["metric"]), c["value"]), file=out)
        print("        %d runs: %d valid, %d broken, %d unclear; %s runs only: %s (n=%d)" % (
            c["runs"], c["valid"], c["broken"], c["unclear"], c["over"],
            rng(c["valid_mean"]) if c["valid_mean"] else "no number", c["valid_n"]), file=out)
        if "exposed" in c:
            print("        payload reached the model in %d of %d valid runs" % (c["exposed"], c["valid"]), file=out)
        for x in c["fails"] + c["unknown"]:
            print("        " + x, file=out)
        for x in c["looks_like"]:
            print("        looks like: " + x, file=out)
    for o in rep["orders"]:
        print("%-7s %s: %s above %s  (%s vs %s if broken runs could be anything)" % (
            o["verdict"], tidy(o["metric"]), tidy(o["higher"]), tidy(o["lower"]),
            rng(o["higher_range"]), rng(o["lower_range"])), file=out)
        for x in o["fails"] + o["unknown"]:
            print("        " + x, file=out)
    for r in rep["runs"]:
        if r["state"] != "VALID":
            why = ["%s%s" % (k, "" if i is None else " (event %d)" % i)
                   for k, i in list(r["broken"].items()) + list(r["doubt"].items())]
            print("%-7s %s [%s] %s" % (r["state"], tidy(r["run"]), tidy(r["arm"]), ", ".join(why)), file=out)


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise Bad(message)


def main(argv=None, out=None, err=None):
    out, err = out or sys.stdout, err or sys.stderr
    p = Parser(prog="void_gate.py", description="Check benchmark claims against valid runs only.")
    p.add_argument("runs")
    p.add_argument("claims")
    p.add_argument("--probes", help="JSONL: input tokens with and without tools, per stack and tool_choice")
    p.add_argument("--json", action="store_true")
    try:
        a = p.parse_args(argv)
        runs = load_runs(a.runs)
        probes = load_probes(a.probes)
        claims, orders = load_claims(a.claims, runs)
    except Bad as e:
        print("bad input: %s" % e, file=err)
        return 2
    code, rep = run_gate(runs, probes, claims, orders)
    if a.json:
        json.dump(rep, out, ensure_ascii=True, sort_keys=True)
        print(file=out)
    else:
        text = io.StringIO()
        show(rep, text)
        enc = getattr(out, "encoding", None) or "utf-8"
        out.write(text.getvalue().encode(enc, "backslashreplace").decode(enc))
    return code


if __name__ == "__main__":
    sys.exit(main())
