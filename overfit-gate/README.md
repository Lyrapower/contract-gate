# overfit-gate v1.0

一句话：把一次策略搜索里试过的全部变体交给闸门，算 Deflated Sharpe Ratio 和 CSCV 的过拟合概率（PBO），两个都过才放行。

200 条纯噪声里挖出的冠军，PSR(0) 0.987，看着显著；DSR 0.43、PBO 0.70，被拦下。

零依赖，只用 python3 标准库。退出码：0 通过、1 不过、2 输入坏。示例数据是固定种子的合成数据。

它和查前视泄漏的闸门配着用：那边查有没有偷看未来，这边查结果是不是试验次数堆出来的。这个闸门查不了泄漏，泄漏策略的 DSR 照样 1.00（测试里钉住了这个限制）。

## 怎么跑
```
python3 -B make_examples.py
python3 -B overfit_gate.py examples/edge.csv
python3 -B overfit_gate.py examples/edge.csv --n-trials 5000
python3 -B overfit_gate.py examples/mined.csv --json
python3 -B test_overfit_gate.py     # 13 项
python3 -B mutate.py                # 22 个变异
```
输入：每列一个试验、每行一期收益的 CSV。`--n-trials` 填搜索实际跑过的变体数，可以大于列数；少报就是自欺。

| 示例 | 按几次试验算 | 结果 | PSR(0) | DSR | PBO |
|---|---|---|---|---|---|
| mined.csv（200 条噪声） | 200 | FAIL | 0.987 | 0.430 | 0.700 |
| edge.csv（真漂移） | 20 | PASS | 1.000 | 1.000 | 0.000 |
| edge.csv（同一份数据） | 实际 5000 | FAIL | 1.000 | 0.785 | 0.000 |

门槛：DSR ≥ 0.95，PBO ≤ 0.5。

## 算什么
| 指标 | 含义 |
|---|---|
| PSR(0) | Sharpe 显著大于 0 的概率，计入偏度、峰度、样本长度 |
| SR0 | N 次独立试验下，纯运气能得到的最大 Sharpe 的期望 |
| DSR | PSR(SR0)：门槛抬到 SR0 之后的显著性（Bailey & López de Prado 2014） |
| PBO | 切 16 段、取全部 12870 种对半分，样本内冠军在样本外落到下半区的比例（Bailey, Borwein, López de Prado, Zhu 2015） |

约定：余数行丢最早的；样本外并列算低；λ = 0 算过拟合；峰度为原始峰度（正态 = 3）。

## 已验证
- 13/13 测试通过，22/22 变异被抓。Linux（Python 3.13）与 macOS arm64（Python 3.13）都跑过。
- 期望值独立推出：两点交替序列的 PSR 退化为 Φ(SR·√(T−1))；两值偏斜序列的偏度、峰度、PSR 用闭式公式核对；SR0 对比蒙特卡洛最大值（N=10、100 误差 < 0.06）。
- 每列总和为 0 → 样本外 = −样本内 → PBO 恰为 1.0；排名处处不变 → PBO 恰为 0；纯噪声 40 组平均 PBO 落在 [0.4, 0.6]。
- 反面：噪声冠军 exit 1；只开 PBO 门槛也能单独拦；少报试验数能过、按 5000 次不过；18 种坏输入全部 exit 2。

## 没验证（NOT RUN）
- 真实行情和真实搜索记录。
- 相关试验的有效独立次数估计（未实现，靠你填 `--n-trials`）。
- 与 R 的 pbo 包、mlfinlab 逐数对比。

## 起因
arXiv:2608.27734（Gençay，2026-08，《What survives honest evaluation?》）用 DSR + CSCV PBO 评估 LLM 自动挖出的交易策略：没有一个过 DSR 0.95；故意泄漏的策略 DSR 却是 1.00，说明通缩和查泄漏要配着用。

MIT 许可证见 LICENSE。
