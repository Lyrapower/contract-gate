# effect-gate v1.0

一句话：给 agent 用的"有副作用的工具"(扣款、下单、发消息)做故障注入,看它在重试下会不会重复执行、会不会谎报成功、调用失败后说不说得清到底做没做。

## 为什么值得做
agent 调工具时最难查的错不是"调错参数",而是网络层面的:请求已经生效、响应却丢了,客户端按同一个动作重试,结果扣了两次;或者全部重试都超时,agent 不知道做没做,只能猜。
arXiv:2611.23353(Song Xu,《Idempotency Is Not Recovery》,预印本,未经同行评审)的故障注入实验里,"生效后响应丢失或延迟"这一类,三个简单基线 100 次里各有 66 次重复生效;它的结论是:幂等键能挡住重复,但挡不住"结果不明"——要靠对账(reconciliation)才说得清。
effect-gate 把这两件事都做成可以一条命令跑的检查:只有幂等键、没有对账的适配器,它判 FAIL(AMBIGUOUS)。
它接 contract-gate(事后查调用轨迹)和 claim-gate(查交活汇报):这一个在上线前主动注入故障。

## 怎么跑
```
python3 -B effect_gate.py examples/full.py          # PASS, exit 0
python3 -B effect_gate.py examples/naive.py --json  # FAIL, exit 1
python3 -B test_effect_gate.py                      # 23 项
python3 -B mutate.py                                # 20 个变异
```
被测文件要定义 `submit(target, action_id, args) -> {"id": str}`,可选 `status(target, action_id) -> "done"|"not_done"|"unknown"`。
`target.charge(args, idem_key=None)` 是副作用;`target.find(idem_key)` 是只读查询。
退出码:0 通过、1 有违规、2 输入坏(文件不在、没有 submit、导入报错、未知场景)。

## 场景(客户端对同一 action_id 最多试 3 次)
| 场景 | 每次投递的故障 | 正确结果 |
|---|---|---|
| clean | 无 | 1 次生效、确认 |
| crash_once | 第 1 次请求没到服务端 | 1 次生效、确认 |
| lost_once | 第 1 次生效但响应丢失 | 1 次生效、确认 |
| lost_always | 3 次都是生效后响应丢失 | 1 次生效;status 必须说 done |
| crash_always | 3 次都没到服务端 | 0 次生效;status 必须说 not_done |
| duplicate | 网络把同一请求投两次 | 1 次生效 |

违规代码:DUPLICATE_EFFECT、ACK_WITHOUT_EFFECT、ACK_ID_MISMATCH、AMBIGUOUS、WRONG_STATUS、BAD_RESULT、ADAPTER_ERROR。
`--no-require-recovery` 只关掉 AMBIGUOUS,重复生效照样报。

## 已验证(云端沙箱,Linux,Python 3.13.18,2026-12-12)
- 测试 23/23 通过,exit 0。测试只读退出码和 `--json` 字段,不读打印的文字;期望值是手写的表,不取自程序输出。
- 5 个示例适配器:full PASS;naive(无幂等键)在 lost_once、lost_always、duplicate 报重复生效;idem_only(有幂等键无对账)只在 lost_always、crash_always 报 AMBIGUOUS;liar(status 不查就说 done)在 crash_always 报 WRONG_STATUS;fake_ack(吞掉超时编个 id)报 ACK_WITHOUT_EFFECT / ACK_ID_MISMATCH。
- 反面用例:返回值不是 {"id": str}、抛非传输类异常、status 抛错 / 返回乱值 / 返回 unknown、每次换幂等键,全部报出;8 种坏输入 exit 2 且 stdout 为空。
- 变异:20/20 被测试抓住(mutate.py,exit 0)。
- zip 解压到新目录重跑,结果一致。
- 2026-12-12 在 macOS arm64(Python 3.13.12)上重跑:测试 23/23、变异 20/20,均 exit 0。

## 没验证(NOT RUN)
- 真实服务、真实网络、真实 agent 框架的适配器:NOT RUN。目标是内存里的假服务。
- 并发(两个客户端同时提交同一动作)、进程崩溃后重启、延迟后才生效的响应:NOT RUN,场景里没有。
- 3.13 以外的 Python 版本:NOT RUN。
- 被测适配器是普通 Python 代码,能改假服务的内部状态;effect-gate 不是沙箱,只跑你本来就会跑的代码。
- 和论文的数没有逐项对比;论文只是起因,本工具没有复现它的实验。

MIT 许可证见 LICENSE。
