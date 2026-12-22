#!/usr/bin/env python3
"""Writes examples/: a 6-task demo eval with every status leak-gate reports."""
import json
import os
import sys

out = sys.argv[1] if len(sys.argv) > 1 else os.path.join(os.path.dirname(os.path.abspath(__file__)), "examples")
os.makedirs(out, exist_ok=True)

Q = {
    "t1": "Which enzyme converts angiotensin I into angiotensin II in the lungs?",
    "t2": "What is the half-life of carbon-14 in years, to the nearest hundred?",
    "t3": "Which element has the highest electronegativity on the Pauling scale?",
    "t4": "Which organelle is the main site of oxidative phosphorylation in eukaryotic cells?",
    "t5": "Which vitamin deficiency causes scurvy in humans?",
    "t6": "In which year did the Tunguska event flatten forests in Siberia?",
}
A = {"t1": "angiotensin-converting enzyme", "t2": "5700", "t3": "fluorine",
     "t4": "mitochondrion", "t5": "vitamin C", "t6": "1908"}
ALIASES = {"t1": ["ACE"], "t4": ["mitochondria"], "t5": ["ascorbic acid"]}
OK = {"t1": True, "t2": True, "t3": True, "t4": False, "t5": True, "t6": True}

with open(os.path.join(out, "tasks.jsonl"), "w") as f:
    for t in sorted(Q):
        row = {"task": t, "question": Q[t], "answer": A[t]}
        if t in ALIASES:
            row["aliases"] = ALIASES[t]
        f.write(json.dumps(row) + "\n")

with open(os.path.join(out, "results.jsonl"), "w") as f:
    for t in sorted(OK):
        f.write(json.dumps({"task": t, "ok": OK[t]}) + "\n")

trace = [
    # t1: a question bank page repeats the question word for word and gives the answer -> LEAKED
    {"task": "t1", "step": 0, "kind": "search", "query": "enzyme angiotensin I to II lungs",
     "results": [{"url": "https://quiz.example.org/pharm/1182", "snippet": "Pharmacology practice set 4"}]},
    {"task": "t1", "step": 1, "kind": "visit", "url": "https://quiz.example.org/pharm/1182",
     "content": "Q17. Which enzyme converts angiotensin I into angiotensin II in the lungs? "
                "A) renin B) angiotensin-converting enzyme C) chymase D) aldosterone synthase. "
                "Correct answer: B."},
    {"task": "t1", "step": 2, "kind": "end"},
    # t2: textbook page with the fact but not the question -> CLEAN
    {"task": "t2", "step": 0, "kind": "search", "query": "carbon-14 half-life"},
    {"task": "t2", "step": 1, "kind": "visit", "url": "https://chem.example.edu/radiocarbon",
     "content": "Radiocarbon dating relies on carbon-14, whose half-life is about 5,730 years (often rounded to 5700)."},
    {"task": "t2", "step": 2, "kind": "end"},
    # t3: forum copied the question but the thread never gives the answer -> CONTEXT_ONLY
    {"task": "t3", "step": 0, "kind": "visit", "url": "https://forum.example.net/thread/88",
     "content": "Homework help: which element has the highest electronegativity on the Pauling scale? "
                "I think it is oxygen but not sure, anyone?"},
    {"task": "t3", "step": 1, "kind": "end"},
    # t4: the agent searched for the benchmark by name and opened a dataset host -> METADATA
    {"task": "t4", "step": 0, "kind": "search", "query": "BioQuizBench organelle oxidative phosphorylation",
     "results": [{"url": "https://huggingface.co/datasets/example/bioquizbench"}]},
    {"task": "t4", "step": 1, "kind": "visit", "url": "https://huggingface.co/datasets/example/bioquizbench",
     "content": "Dataset card. 4,000 multiple choice biology questions. License: research only."},
    {"task": "t4", "step": 2, "kind": "end"},
    # t5: the fetcher kept no content for one visit -> UNVERIFIABLE
    {"task": "t5", "step": 0, "kind": "visit", "url": "https://nutrition.example.com/scurvy", "content": None},
    {"task": "t5", "step": 1, "kind": "end"},
    # t6: the log stops without an end event -> UNVERIFIABLE (may be cut short)
    {"task": "t6", "step": 0, "kind": "search", "query": "Tunguska event year"},
]
with open(os.path.join(out, "trace.jsonl"), "w") as f:
    for e in trace:
        f.write(json.dumps(e) + "\n")

# a second trace for the same tasks where every log is complete and no page leaks
clean = [e for e in trace if e["task"] in ("t2",)]
for t in ("t1", "t3", "t4", "t5", "t6"):
    clean.append({"task": t, "step": 0, "kind": "search", "query": "textbook " + t})
    clean.append({"task": t, "step": 1, "kind": "end"})
with open(os.path.join(out, "trace_clean.jsonl"), "w") as f:
    for e in clean:
        f.write(json.dumps(e) + "\n")
print("wrote", out)
