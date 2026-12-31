#!/usr/bin/env python3
"""Writes examples/: a price table, four small logs and what somebody reported for them.
Handwritten. Models and prices are invented; use your provider's own price page."""
import json
import os
import sys

PRICES = {"per_tokens": 1000000, "note": "invented prices", "models": {
    "sonata-5": {"input": "2.00", "output": "10.00", "cache_read": "0.20", "cache_write": "2.50", "cache_write_long": "4.00"},
    "luna-6": {"input": "0.10", "output": "0.50", "cache_read": "0.01"},
    "home-model": {"input": "0", "output": "0", "no_cache": True}}}


def call(cid, usage, model="sonata-5", api="anthropic", run="a"):
    return {"id": cid, "run": run, "api": api, "model": model, "usage": usage}


def beside(fresh, read, short, long, out):
    """Cached tokens are counted beside input_tokens."""
    return {"input_tokens": fresh, "cache_read_input_tokens": read, "cache_creation_input_tokens": short + long,
            "cache_creation": {"ephemeral_5m_input_tokens": short, "ephemeral_1h_input_tokens": long},
            "output_tokens": out}


def chat(prompt, cached, out, reason=0):
    """Cached tokens are counted inside prompt_tokens."""
    return {"prompt_tokens": prompt, "completion_tokens": out, "total_tokens": prompt + out,
            "prompt_tokens_details": {"cached_tokens": cached}, "completion_tokens_details": {"reasoning_tokens": reason}}


AGENT = [call("m1", beside(1000, 0, 100000, 0, 2000)),        # 0.002 + 0.25 + 0.02          = 0.272
         call("m2", beside(3000, 100000, 0, 20000, 4000)),    # 0.006 + 0.02 + 0.08 + 0.04   = 0.146
         call("m3", beside(2000, 120000, 0, 0, 1000))]        # 0.004 + 0.024 + 0.01         = 0.038
LUNA = [call("r1", chat(1000000, 900000, 20000, 15000), "luna-6", "openai-chat", "b"),   # 0.01 + 0.009 + 0.01 = 0.029
        call("r2", chat(500000, 0, 10000), "luna-6", "openai-chat", "b")]                # 0.05 + 0.005        = 0.055

LOGS = {  # name: (calls, reported amounts)
    # Two runs, priced right. One record is in the log twice, as streaming logs do.
    "good": (AGENT + LUNA + AGENT[1:2], [
        {"name": "agent", "usd": "0.456", "runs": ["a"], "calls": 3},
        {"name": "everything", "usd": "0.54"}]),
    # The dashboard charges every input token at the full price, and adds the repeated record.
    "no_discount": (AGENT + LUNA, [{"name": "dashboard a", "usd": "0.762", "runs": ["a"]},
                                   {"name": "dashboard b", "usd": "0.165", "runs": ["b"]}]),
    "twice": (AGENT + AGENT[1:2], [{"name": "dashboard", "usd": "0.602"}]),
    # An endpoint that drops the cache fields, and a model name with a dot where the table has a dash.
    "silent_gaps": ([call("g1", {"prompt_tokens": 1000000, "completion_tokens": 10000}, api="openai-chat"),
                     call("g2", chat(1000, 0, 10), "luna.6", "openai-chat")],
                    [{"name": "dashboard", "usd": "2.10"}]),
}


def main(out):
    os.makedirs(out, exist_ok=True)

    def write(name, text):
        with open(os.path.join(out, name), "w", encoding="utf-8") as fh:
            fh.write(text)
    write("prices.json", json.dumps(PRICES, indent=1) + "\n")
    for name, (calls, claims) in LOGS.items():
        write(name + ".jsonl", "".join(json.dumps(c) + "\n" for c in calls))
        write(name + ".claims.json", json.dumps(claims, indent=1) + "\n")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "examples")
