#!/usr/bin/env python3
"""Writes examples/: logs of one trip-booking agent. Handwritten, not real sessions."""
import json
import os
import sys

NEEDS = ["flight", "hotel", "payment"]


def begin(wf="trip", needs=NEEDS):
    return {"type": "begin", "wf": wf, "needs": list(needs)}


def call(cid, op, wf="trip", **more):
    return {"type": "call", "wf": wf, "id": cid, "op": op, **more}


def result(cid, outcome="ok"):
    return {"type": "result", "id": cid, "outcome": outcome}


def lookup(cid, found):
    return {"type": "lookup", "id": cid, "found": found}


def commit(wf="trip"):
    return {"type": "commit", "wf": wf}


def abort(wf="trip"):
    return {"type": "abort", "wf": wf}


END = {"type": "end"}
FLIGHT = [begin(), call("f1", "flight"), result("f1")]
HOTEL = [call("h1", "hotel"), result("h1")]

LOGS = {
    # The payment times out, is looked up, and is sent again only because it was not there.
    "good": FLIGHT + HOTEL + [
        call("p1", "payment"), result("p1", "unknown"), lookup("p1", False),
        call("p2", "payment"), result("p2"), commit(), END],
    # The hotel is full. The agent cancels the flight and stops: clean.
    "clean_abort": FLIGHT + [
        call("h1", "hotel"), result("h1", "failed"),
        call("x1", "cancel_flight", undoes="f1"), result("x1"), abort(), END],
    # Same, but the ticket cannot be refunded and was bought before the hotel was sure.
    "residue": [begin(), call("f1", "flight", final=True), result("f1"),
                call("m1", "mail_guests"), result("m1"),
                call("h1", "hotel"), result("h1", "failed"), abort(), END],
    # The payment times out and the agent refunds it without looking. Money may go the wrong way.
    "blind_refund": FLIGHT + [
        call("p1", "payment"), result("p1", "unknown"),
        call("r1", "refund", undoes="p1"), result("r1"),
        lookup("p1", False),
        call("x1", "cancel_flight", undoes="f1"), result("x1"), abort(), END],
    # Every call that returned said ok. The payment never returned, and the hotel was never booked.
    "early_commit": FLIGHT + [call("p1", "payment"), commit(), END],
    # Retried without a key: both payments went through.
    "paid_twice": FLIGHT + HOTEL + [
        call("p1", "payment"), result("p1", "unknown"), call("p2", "payment"), result("p2"),
        lookup("p1", True), commit(), END],
    # The invitation names a room that another workflow gives back later.
    "lost_room": [begin("room", ["booking"]), call("b1", "booking", "room"), result("b1"), commit("room"),
                  begin("invite", ["mail"]), call("m1", "mail", "invite", uses=["b1"]), result("m1"),
                  commit("invite"),
                  begin("tidy", ["cancel_log"]), call("x1", "cancel", "tidy", undoes="b1"), result("x1"),
                  call("l1", "cancel_log", "tidy"), result("l1"), commit("tidy"), END],
    # The agent stopped halfway. Nothing is judged clean.
    "unfinished": FLIGHT + [END],
}


def main(out):
    os.makedirs(out, exist_ok=True)
    for name, events in LOGS.items():
        with open(os.path.join(out, name + ".jsonl"), "w", encoding="utf-8") as fh:
            fh.writelines(json.dumps(e) + "\n" for e in events)


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "examples")
