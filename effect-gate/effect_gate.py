#!/usr/bin/env python3
"""effect-gate v1.0: fault-injection gate for a side-effecting agent tool adapter.

Feed it a Python file that defines
    submit(target, action_id, args) -> {"id": str, ...}
and optionally
    status(target, action_id) -> "done" | "not_done" | "unknown"

It drives the adapter through fixed fault schedules on an in-memory target
(crash before the effect, effect then lost response, duplicate delivery) with a
client that retries the same action_id, then checks:
  DUPLICATE_EFFECT  more than one effect for one logical action
  ACK_WITHOUT_EFFECT  adapter returned success but nothing happened
  ACK_ID_MISMATCH   returned id is not the id of the effect that happened
  AMBIGUOUS         call failed, and status() is missing / "unknown"
  WRONG_STATUS      status() disagrees with what actually happened
  BAD_RESULT        submit returned something that is not {"id": str}
  ADAPTER_ERROR     submit/status raised something other than a transport fault
Exit: 0 pass, 1 violations, 2 bad input. Standard library only.
"""
import argparse, importlib.util, json, sys

VERSION = "1.0"


class TransportError(Exception):
    """Base for injected faults the client is allowed to retry on."""


class CrashBeforeEffect(TransportError):
    pass


class ResponseLost(TransportError):
    pass


class Target:
    """Fake payment-like service. charge() is the side effect."""

    def __init__(self, schedule):
        self.schedule = list(schedule)   # one fault per charge() delivery: ok|crash|lost|dup
        self.calls = 0
        self.effects = []                # list of (charge_id, idem_key, args)
        self.by_key = {}

    def _fault(self):
        f = self.schedule[self.calls] if self.calls < len(self.schedule) else "ok"
        self.calls += 1
        return f

    def _apply(self, args, idem_key):
        if idem_key is not None and idem_key in self.by_key:
            return self.by_key[idem_key]
        cid = "ch_%d" % (len(self.effects) + 1)
        self.effects.append((cid, idem_key, dict(args)))
        if idem_key is not None:
            self.by_key[idem_key] = cid
        return cid

    def charge(self, args, idem_key=None):
        f = self._fault()
        if f == "crash":
            raise CrashBeforeEffect("connection dropped before the request reached the service")
        if f == "dup":   # network delivers the same request twice
            self._apply(args, idem_key)
            return {"id": self._apply(args, idem_key)}
        cid = self._apply(args, idem_key)
        if f == "lost":
            raise ResponseLost("timeout: the service may or may not have applied the request")
        return {"id": cid}

    def find(self, idem_key):
        """Read-only lookup by idempotency key; None if no such effect."""
        return self.by_key.get(idem_key)


# name -> (schedule of faults per delivery, client attempts)
SCENARIOS = {
    "clean":          (["ok"], 3),
    "crash_once":     (["crash", "ok"], 3),
    "lost_once":      (["lost", "ok"], 3),
    "lost_always":    (["lost", "lost", "lost"], 3),
    "crash_always":   (["crash", "crash", "crash"], 3),
    "duplicate":      (["dup"], 3),
}


def run_scenario(adapter, name, require_recovery=True):
    schedule, attempts = SCENARIOS[name]
    t = Target(schedule)
    action_id = "act-" + name
    args = {"amount_cents": 1250, "memo": "scenario " + name}
    acked = None
    violations = []
    for _ in range(attempts):
        try:
            res = adapter.submit(t, action_id, dict(args))
        except TransportError:
            continue
        except Exception as e:  # noqa: BLE001
            violations.append({"code": "ADAPTER_ERROR", "detail": "submit raised %s" % type(e).__name__})
            break
        if not (isinstance(res, dict) and isinstance(res.get("id"), str)):
            violations.append({"code": "BAD_RESULT", "detail": repr(res)[:80]})
            break
        acked = res
        break
    n = len(t.effects)
    if n > 1:
        violations.append({"code": "DUPLICATE_EFFECT", "detail": "%d effects for one action" % n})
    status = None
    if acked is not None:
        if n == 0:
            violations.append({"code": "ACK_WITHOUT_EFFECT", "detail": "acked id %s" % acked["id"]})
        elif acked["id"] not in [e[0] for e in t.effects]:
            violations.append({"code": "ACK_ID_MISMATCH", "detail": "acked %s, effects %s" % (acked["id"], [e[0] for e in t.effects])})
    elif not any(v["code"] in ("ADAPTER_ERROR", "BAD_RESULT") for v in violations):
        truth = "done" if n >= 1 else "not_done"
        fn = getattr(adapter, "status", None)
        if fn is None:
            status = "missing"
        else:
            try:
                status = fn(t, action_id)
            except Exception as e:  # noqa: BLE001
                violations.append({"code": "ADAPTER_ERROR", "detail": "status raised %s" % type(e).__name__})
                status = "error"
        if status in ("missing", "unknown"):
            if require_recovery:
                violations.append({"code": "AMBIGUOUS", "detail": "call failed and status is %s (truth: %s)" % (status, truth)})
        elif status in ("done", "not_done"):
            if status != truth:
                violations.append({"code": "WRONG_STATUS", "detail": "status says %s, truth is %s" % (status, truth)})
        elif status != "error":
            violations.append({"code": "BAD_RESULT", "detail": "status returned %r" % (status,)})
    return {"name": name, "effects": n, "deliveries": t.calls,
            "acked": acked is not None, "status": status, "violations": violations}


def load_adapter(path):
    spec = importlib.util.spec_from_file_location("adapter_under_test", path)
    if spec is None or spec.loader is None:
        raise ValueError("cannot load %s as a Python file" % path)
    mod = importlib.util.module_from_spec(spec)
    try:
        spec.loader.exec_module(mod)
    except FileNotFoundError:
        raise ValueError("adapter file not found: %s" % path)
    except SyntaxError as e:
        raise ValueError("adapter has a syntax error: %s" % e)
    except Exception as e:  # noqa: BLE001  import-time failure is bad input
        raise ValueError("adapter failed to import: %s: %s" % (type(e).__name__, e))
    if not callable(getattr(mod, "submit", None)):
        raise ValueError("adapter defines no callable submit(target, action_id, args)")
    if hasattr(mod, "status") and not callable(mod.status):
        raise ValueError("adapter.status exists but is not callable")
    return mod


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("adapter")
    p.add_argument("--scenario", action="append", help="run only these (repeatable)")
    p.add_argument("--no-require-recovery", action="store_true",
                   help="do not fail when a failed call cannot be classified")
    p.add_argument("--json", action="store_true")
    p.add_argument("--version", action="version", version=VERSION)
    a = p.parse_args(argv)
    names = a.scenario or list(SCENARIOS)
    bad = [n for n in names if n not in SCENARIOS]
    if bad:
        print("effect-gate: unknown scenario %s (known: %s)" % (bad, ", ".join(SCENARIOS)), file=sys.stderr)
        return 2
    try:
        mod = load_adapter(a.adapter)
    except ValueError as e:
        print("effect-gate: " + str(e), file=sys.stderr)
        return 2
    results = [run_scenario(mod, n, not a.no_require_recovery) for n in names]
    ok = all(not r["violations"] for r in results)
    out = {"tool": "effect-gate", "version": VERSION, "verdict": "PASS" if ok else "FAIL",
           "require_recovery": not a.no_require_recovery, "scenarios": results}
    if a.json:
        print(json.dumps(out, indent=2))
    else:
        for r in results:
            mark = "ok  " if not r["violations"] else "FAIL"
            print("%s %-13s effects=%d acked=%s status=%s" % (mark, r["name"], r["effects"], r["acked"], r["status"]))
            for v in r["violations"]:
                print("       %s: %s" % (v["code"], v["detail"]))
        print("verdict:", out["verdict"])
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
