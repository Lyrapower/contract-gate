# repeat-gate v1.0

一句话:agent 评测跑一次过了不算,repeat-gate 看同一个任务**连跑 k 次是不是次次都过**(pass^k),不够就拦。

## 为什么
pass@1 90% 听起来很好。可如果每个任务 10 次里错 1 次,随机挑 5 次全对的概率只有 C(9,5)/C(10,5) = 50%。
上线后用户碰到的是"每次都要对",不是"平均对"。这个量叫 pass^k(k 次独立运行全部成功的概率),由 τ-bench 提出;ReliabilityBench(arXiv:2601.06112,Gupta,2026-01)沿用它来量 agent 在重复执行下的一致性。

## 它做什么
输入 JSONL,一行一次运行:`{"task": "...", "run": 0, "ok": true}`,可选 `"infra": true`(基础设施原因失败,仍算失败,单独计数)。
对每个任务(n 次运行、c 次成功)用无偏估计:
- pass@1 = c/n
- pass^k = C(c,k)/C(n,k)
- pass@k = 1 − C(n−c,k)/C(n,k)

按任务取平均;`--min-lower` 时再按任务做 bootstrap(固定种子)取 95% 下界。还列出 flaky 任务(0<c<n),并给出 pass@1^k 作对照。

防"挑着报":
- 同一任务的 run 编号必须从 0 或 1 起连续,中间缺号 = 坏输入(删掉的失败和没跑分不清)。
- `--expect-runs N`:每个任务必须正好 N 次(抓结尾被截掉的运行)。
- `--task-list FILE`:任务清单里缺的、多的都算坏输入(抓整个任务被删)。

退出码:0 过 / 1 不过 / 2 输入坏(什么都不判)/ 3 查不了(有任务运行次数 < k,不算过)。

## 怎么跑
```
python3 -B make_examples.py
python3 -B repeat_gate.py examples/one_slip.jsonl --k 5 --min-pass-hat-k 0.9 --min-lower 0.8 --json
python3 -B test_repeat_gate.py
python3 -B mutate.py
```
只用 Python 标准库(3.8+ 有 math.comb)。

## 已验证(续的云端沙箱,Linux,Python 3.13.18)
- test_repeat_gate.py:16 项,exit 0。期望的 pass^k / pass@k 用"枚举全部 k 子集"算,不调被测公式;40 组随机数据逐任务对上(12 位小数)。
- 示例(手算):steady 全过;one_slip 每任务 9/10 → pass@1 0.9、pass^5 0.5、pass@1^5 0.59049,exit 1;infra 一次失败 → pass^5 0.975;dropped 缺号 → exit 2;short 3 次 < k=5 → exit 3。
- 坏输入:18 种行格式 + 7 种坏参数 + 文件不存在,全部 exit 2。
- mutate.py:24 个变异 24/24 被抓,exit 0(初跑 2 个存活:flaky 判定、多出的任务 → 补用例)。
- 2000 任务 × 20 次(4 万行)+ bootstrap 2000 次:0.8 s。
- zip 解压后重跑测试和变异,结果一致。
- 测试只认退出码和 --json 字段,不认打印的摘要。
- 2026-12-14 在 macOS arm64(/usr/local/bin/python3,Python 3.13.12)上重跑:测试 16/16、变异 24/24,均 exit 0。

## 没验证(NOT RUN)
- 真实 agent 评测日志(τ-bench、ReliabilityBench 等的原始运行记录)。
- 运行之间不独立(同一种子、缓存、共享状态)时 pass^k 估计会偏乐观,工具查不出来。
- bootstrap 只在任务层面重抽,任务数很少(<10)时下界不可靠。
- 没有 run 编号的日志、尾部截断但没给 --expect-runs 的情况,它查不出来(后者已钉成用例)。

## 同族
[overfit-gate](../overfit-gate/)、[universe-gate](../universe-gate/) 查回测;[contract_gate](../)、[claim-gate](../claim-gate/)、[effect-gate](../effect-gate/) 查 agent;repeat-gate 查 agent 评测的稳定性。
