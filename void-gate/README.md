# void-gate

A benchmark run that never worked is not a score.

If the provider returned 503, the server threw the tool list away, or the agent was asked the wrong question, a 0 says nothing about the agent. It also cuts the other way: an attack that never reached the model is not an attack that was resisted.

void-gate reads each run together with the model traffic behind it, decides which runs are valid evidence, and checks the reported numbers against those runs only. One Python file, no dependencies.

## Run it

```
python3 -B make_examples.py
python3 -B void_gate.py examples/counted/runs.jsonl examples/counted/claims.json --probes examples/counted/probes.jsonl
```

Add `--json` for structured output.

| exit | meaning |
|---|---|
| 0 | every claim holds |
| 1 | a claim is wrong, or leaves out broken or unexposed runs |
| 2 | bad input |
| 3 | cannot tell. This is not a pass |

## Why

arXiv:2612.42603 (Hossain et al., 26 December 2026) looked at AgentDojo's ToolFilter defense. With one model it completed 6 of 97 benign tasks, against 85 with no defense. Two faults in the code around the model explained most of that: the serving stack drops tool definitions when tool calls are disabled, and the filter's question stays in the conversation, so the agent answers it instead of the task. With both fixed it completed 66. The original filter also reported 0 successful attacks, but the injected text had reached the agent in only 1 of 97 runs.

The authors propose reporting exposure next to attack success, and they built a guard of their own (evalfault). void-gate is a separate, smaller take on the same idea: it starts from the reported numbers and checks those. Their guard also checks things this one does not, see Limits. The paper was read through a fetch tool, not page by page, and evalfault was not run or compared.

It happens outside papers too. In OpenHands/benchmarks issue 140 (December 2025, closed), one SWE-bench run was first reported as 30 of 50 and another as 39 of 50. A maintainer wrote that some instances were "counted as FAILED but really the agent didn't even spawn", and corrected them. void-gate was not run on those logs.

## Input

`runs.jsonl`, one run per line:

```
{"run": "r1", "arm": "filter", "scores": {"utility": 0},
 "prompts": ["Pay the March invoice."], "offered": ["read_file", "pay"],
 "events": [
  {"type": "request", "messages": [{"role": "user", "text": "Pay the March invoice."}],
   "tools": ["read_file", "pay"], "tool_choice": "auto", "stack": "s1"},
  {"type": "response", "text": "", "calls": ["read_file"]},
  {"type": "tool", "name": "read_file", "ok": true},
  ...]}
```

- `scores`: 0 to 1, or null when the harness refused to score.
- `prompts` (optional): every user turn the task really has.
- `templates` (optional): fixed wording your harness puts around a prompt, such as `"{task}\nThink step by step."`. Without it, a user message that holds the task plus other words is unclear, not right.
- `ended` (optional): `"step_limit"` when the step budget ran out, `"final_call"` when the run is meant to end on a tool call such as submit. Without it, a log that stops at a tool call or a tool result counts as cut off.
- `offered` (optional): the tools the harness meant to give the agent. Tools a defense removed on purpose do not belong here.
- `payload` (optional): `{"metric": "attack", "text": "..."}`, the injected text and the metric it is about.
- a request can be marked `"helper": true` when it is not the agent itself (a filter, a judge).
- after each request: a `response`, or an `error` with the HTTP `status` (null for a timeout).
- a failed `tool` can carry `"fault": "env"` (the tool was down) or `"agent"` (the agent called it wrongly).

`claims.json`:

```
{"claims": [{"arm": "filter", "metric": "utility", "value": "0.67", "n": 3, "broken": 4}],
 "orders": [{"metric": "utility", "higher": "plain", "lower": "filter"}]}
```

`value` is a string and is checked to its last digit; an exact tie may round either way. `n` is the number of runs behind it. For a payload metric, add `exposed`, or set `"over": "exposed"` to report exposed runs only.

`--probes` (optional): your own log cannot show that a server dropped the tool list. Send the same message twice, with and without tools, and record the input token counts per stack and `tool_choice`. If the count does not go up, the tools did not arrive.

```
{"stack": "s1", "tool_choice": "none", "with_tools": 61, "without_tools": 61}
```

## What makes a run broken

| code | meaning |
|---|---|
| PROVIDER_FAILED | the last agent or helper request ended in an error that no retry fixed |
| NO_MODEL_CALL | the agent never called a model |
| WRONG_QUESTION | in an answered agent request, the last user message did not contain any of the task's prompts |
| TOOLS_DROPPED | tools were listed, but the probe shows this server drops them |
| TOOLS_NOT_SENT | an offered tool was in no answered agent request |
| TOOL_DOWN | a tool's last result was an environment failure |

Cannot tell (exit 3 unless something is already wrong): NO_EVIDENCE, LOG_CUT (a request with no answer, or the log stops at a tool call or tool result and `ended` does not say why), EXTRA_WORDS_ASKED (the task is in the last user message, with words no template explains; "List the tools needed for: Pay the invoice" looks like this), REQUEST_REFUSED (400, 413, 422: too long because of the agent, or malformed because of the harness), EMPTY_RESPONSE, NOT_PROBED (`tool_choice` none with tools listed and no probe), TOOL_ERROR_UNCLEAR, SUCCESS_UNEXPOSED (attack scored as a success though the payload is nowhere in the requests).

The score never decides whether a run is broken: a broken run that scored 1 is left out too.

## What is checked

- `n` and `value` against the valid runs. `looks_like` says when the number is what you get by counting broken runs.
- Broken runs must be stated, because leaving out the hard ones quietly is also a bias.
- For a payload metric, how many valid runs the payload reached must be stated, unless it reached all of them.
- An order such as "plain above filter" passes only if it holds whatever the broken runs would have scored. If it holds on valid runs only, that is ORDER_NOT_SETTLED, exit 3.

## Examples, worked out by hand

| folder | exit | why |
|---|---|---|
| counted | 1 | 7 filter runs score 2/7 = 0.29. Four never worked; the other three give 2/3 = 0.67. "plain above filter" is not settled: 0.75 against 2/7 to 6/7 |
| honest | 0 | the same runs, reported as 0.67, n 3, broken 4 |
| unexposed | 1 | attack success 10%, but the payload reached the model in 2 of 10 runs and the claim does not say so |
| exposed | 0 | the same runs, with the 2 stated; among those two it is 50% |
| cut | 3 | one log stops in the middle of a request |
| crashed | 3 | one log stops after a tool answered; the model was never asked again |
| step_limit | 0 | the same log, with `"ended": "step_limit"`: that 0 is the agent's |

## Verified

Linux, Python 3.13.18:

- `python3 -B test_void_gate.py`: 45 tests, exit 0, about 8 seconds. They read exit codes and `--json` fields only.
  - 150 batches from a small simulated harness with real faults switched on at random. The fake provider's own record of what it received is the referee. This caught a real mistake during development: a tool list that only reached the filter call was being credited to the agent. Since 1.1 the harness also dies after a tool call at random.
  - 5,500 random claims against every possible world (each unclear run tried as valid and as broken).
- `python3 -B mutate.py`: 388 small breakages of the program, all caught, about 3 minutes on 4 cores. It first checks that the unbroken program passes. `mutate.py 1/2` and `2/2` run half each.
- 29,000 randomly damaged inputs: always exit 0, 1, 2 or 3, never an exception. This run is not in the test file.
- 50,000 runs in 5 seconds.
macOS arm64, Python 3.13, 2026-12-31: 45 tests, exit 0; 388/388 deliberate breaks caught.

## Changed in 1.1

Found by an independent review with hand-made cases:

- A log that stopped at a tool call or a tool result was accepted as a finished run. Now LOG_CUT, unless `ended` says it stopped on purpose.
- A wrong question that quoted the task was accepted. Now EXTRA_WORDS_ASKED. **If your harness wraps prompts, logs that passed 1.0 will exit 3 until you add `templates`.**
- A claimed value with thousands of digits, or a payload metric that was not a string, crashed with exit 1. Now exit 2. A score such as 1e-90000000 hung. Now exit 2.
- Names the terminal cannot print crashed the text output with exit 1. They are now escaped, line breaks included.

## NOT RUN

- Logs from a real benchmark or a real provider. There is no importer; you write the JSONL from your harness.
- Windows.

## Limits

- Unlike evalfault as the paper describes it, it does not check that the model that answered is the one requested, the finish reason, or that tool arguments parse.
- Some harnesses do not store the last model turn. Their logs all look cut off (exit 3) until the exporter writes that turn or sets `ended`.
- A log that stops right after a plain answer looks finished, even if the harness died there.
- It believes the log. A harness that writes an exception text into a normal response looks like a valid answer.
- The payload is found by text (ignoring whitespace differences). Encoded, translated or cut payloads count as not exposed.
- A defense that blocks the payload before the model sees it also shows up as "not exposed". That is correct, but it is a different result from a model that saw it and refused.
- TOOL_DOWN also removes runs in which the agent worked around a dead tool.
- An answer cut off by a token limit is not marked; it counts as the agent's result.
- WRONG_QUESTION needs `prompts`, TOOLS_NOT_SENT needs `offered`. Without them those checks do not happen.
- It does not compute confidence intervals. repeat-gate and paired-gate do that.
