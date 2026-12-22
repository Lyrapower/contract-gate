# paired-gate v1.1

**结论先行**:新版 agent / 模型比旧版"高了几个点"时,先过这道闸门。它把两边按**同一批任务逐题配对**,用任务层配对 bootstrap 的置信区间下界判"真的更好"或"没有变差",区间下界不过线就拦。零依赖,Python 3.9+ 标准库,一个文件。

## 为什么值得做
- 50 道题,旧版对 30、新版对 33,看着是 +6 个点。逐题看是新版多对 8 道、多错 5 道,精确 McNemar p = 0.58,95% 区间 [-0.08, +0.20]。这不是进步,是抽样。
- 反过来,100 道题 60 → 70,两边各自的 Wilson 区间是重叠的(0.50–0.69 和 0.60–0.78),只看不配对的区间会说"分不出"。可逐题看是 10 道多对、0 道多错,配对 p = 0.002,区间 [+0.05, +0.16]。
- arXiv:2610.07274(A Trust Layer for Agent Evaluation)只报了各配置的 Wilson 区间,原文说区间重叠,所以这些数"不用来给配置排名"。paired-gate 做的就是那一步缺的配对比较。
- 和 repeat-gate(同一任务多次运行的稳定性)、claim-gate(核交活汇报)同族:那边看一个版本稳不稳,这边看两个版本之间的差是不是真的。

## 怎么跑
```
python3 -B make_examples.py
python3 -B paired_gate.py --base examples/noise_base.jsonl --cand examples/noise_cand.jsonl           # exit 1
python3 -B paired_gate.py --base examples/paired_base.jsonl --cand examples/paired_cand.jsonl         # exit 0
python3 -B paired_gate.py --base examples/drop_base.jsonl --cand examples/drop_cand.jsonl             # exit 2
python3 -B paired_gate.py --base examples/multi_base.jsonl --cand examples/multi_cand.jsonl --expect-runs 5   # exit 0
python3 -B paired_gate.py --base old.jsonl --cand new.jsonl --claim noninferior --margin 0.03 --json
```
输入:每个文件一行一次运行 `{"task": str, "run": int, "ok": bool}`(和 repeat-gate 同一格式)。每题得分 = 该题各次运行通过的比例;d_i = 新 − 旧。

- `--claim better`(默认):区间下界 > `--margin`(默认 0),并且配对 p ≤ 1 − level(默认 0.05)才过。
- `--claim noninferior`:区间下界 > −margin 才过,必须给 margin > 0。
- p 值:对 d_i 做精确符号翻转置换检验(非零 d_i ≤ 20 时枚举全部,否则固定种子蒙特卡洛,p = (hit+1)/(mc+1));每题只跑一次时它等于精确 McNemar。`better` 同时看区间和 p;`noninferior` 只看区间。
- 防挑着报:两边任务集合必须完全相同(新版删掉做错的题 = 坏输入);run 编号必须从 0 或 1 连续;`--expect-runs` 要求每题次数相同;`--task-list` 缺或多都算坏输入。
- 退出码:0 过 / 1 不过 / 2 输入坏 / 3 题数 < `--min-tasks`(默认 10),查不了,不算过。

## v1.1 改了什么
- `--claim better` 加上 p ≤ 1 − level 的要求。v1.0 只看区间:50 题里 4 胜 0 负,区间下界是 +0.02,判通过,可精确 p = 0.125。
- 一行 JSON 里同一个键出现两次算坏输入(以前后一个覆盖前一个)。
- 测试 24 项,变异 30/30,Linux(Python 3.13)和 macOS arm64(Python 3.13.12)都跑过。下面"已验证"一节是 v1.0 当时的记录。

## 已验证(云端沙箱,Linux,Python 3.13.18,2026-12-15)
- `python3 -B test_paired_gate.py`:17 项,exit 0。测试只认退出码和 `--json` 字段,不读打印的摘要。
- p 值的期望值在测试里用闭式精确 McNemar(math.comb)独立算,和闸门的枚举实现无关;25 组随机胜负对上,误差 < 1e-12。
- bootstrap 区间:构造 d = 10 个 1 和 90 个 0,这时 bootstrap 均值恰好是 Binomial(100, 0.1)/100,测试用 math.comb 算分位点,95% 和 90% 两个水平的上下界都逐值对上。
- 示例:noise(+6 点,8 胜 5 负)exit 1;paired(Wilson 区间重叠,10 胜 0 负)exit 0;drop(新版删了 3 道错题)exit 2;multi(40 题 × 5 次)exit 0。
- 坏输入:11 种坏行 + 重复 run + run 编号缺口 + run 从 2 起 + 空文件 + 文件不存在 + 11 种坏参数 + 重复任务清单,都是 exit 2。
- `python3 -B mutate.py`:25/25 个植入的错误被测试抓到,exit 0(初跑 26 个里 7 个存活:6 个补了用例,1 个"只取交集"在任务集合检查之后不可区分,判为等价变异删掉)。
- 2000 题 × 5 次、bootstrap 5000 次:4.9 s。
- zip 解压到新目录后重跑测试和变异,结果一致。

## 没验证(NOT RUN)
- 真实评测日志(SWE-bench、τ-bench、Terminal-Bench 等)。
- 同一题多次运行之间不独立、题与题之间相关(同一仓库的多道题)时,任务层 bootstrap 偏乐观。
- 多个候选版本一起比时的多重比较校正:没做,一次只比一对。
- 题数很少(几十道)时百分位 bootstrap 区间偏窄;默认下限 10 题只是"能算",不是"可靠"。
- 用的是均值差,不区分"新版在难题上进步、简单题上退步"这类结构。
