# pin-gate v1.1

在批准 MCP 工具时把每个工具的定义钉成哈希(lock 文件),之后每次连接都拿现在服务器给的 tools/list 去比:有一个字节不一样就报出来,不放行。零依赖,Python 3 标准库,一个文件。

## v1.1 改了什么(相对 v1.0)
- 修一个 bug(标 12-16 复核发现):两个服务器提供同名工具时,v1.0 的 `pin` 接受(exit 0),紧接着用同一份输入 `check` 却 FAIL(SHADOWED_NAME),而且没有办法批准它。v1.1 的 `pin` 把当时的同名情况写进 lock 的 `shadowed` 字段(工具名 → 排好序的服务器列表),`check` 只在同名工具出现在批准时没有的服务器上才报 SHADOWED_NAME。同名集合变小不报(少掉的那个照样报 REMOVED_TOOL)。
- lock 版本 1.1。`shadowed` 必须正好等于 lock 里各服务器已钉工具推出来的同名表,缺、类型不对、多写、少写都 exit 2。
- 仍读 1.0 的 lock:1.0 没有 `shadowed`,视为没批准过任何同名,行为和 v1.0 一样;1.0 lock 里出现 `shadowed` 算坏输入。
- 加了标复核时自己试的三个反面:NFC é 对 NFD e+U+0301 算变化;键名里藏零宽字符 `pin` 拒写;工具改名报 REMOVED_TOOL + NEW_TOOL。

## 为什么值得做
MCP 的工具描述是直接进模型上下文的文字。服务器过了审核以后可以悄悄改描述、改参数、改注解("rug pull")。MCP-38 威胁分类(arXiv:2603.18063)把它列为 MCP-16 Rug Pull,把"客户端没法核对工具清单自批准以来有没有被改"列为 MCP-27,缓解之一是客户端存已批准工具定义的哈希。pin-gate 就是这一条缓解,做成能在 CI 或连接前跑的闸门。和 contract-gate(查调用轨迹)同族。

## 同类工具
这周 GitHub 上有好几个做 MCP 工具钉扎的。续打开读过的一个:lazy-ants/mcp-guard(MIT,TypeScript/Node 20+):`pin` 对每个工具的 name/description/inputSchema 记 SHA-256,`verify` 报变化;注解单独哈希,变了只报 info,不判方向;`lint-tools` 查隐藏字符;没写跨服务器同名工具。pin-gate 多的是:注解往危险方向变单独报(HINT_ESCALATION)、跨服务器同名遮蔽(批准过的同名不重复报)、坏输入一律 exit 2、变异测试。其他几个(mirendex/mcp-blackbox 等)续没打开,不比较。只读了 README,没跑它们的代码。

## 怎么跑
```
python3 -B pin_gate.py pin   examples/approved.json -o lock.json   # 批准那天
python3 -B pin_gate.py check lock.json examples/rugpull.json --json  # 之后每次
python3 -B test_pin_gate.py      # 27 项测试
python3 -B mutate.py             # 33 个变异,每个都要让测试失败(约 1 分钟)
python3 -B make_examples.py      # 重新生成 examples/
```
输入格式:`{"servers": {"<服务器名>": <tools/list 的结果 {"tools": [...]}>}}`。
退出码:0 通过 / 1 有发现 / 2 输入坏(什么都不查)。

## 报什么
- CHANGED:工具整体哈希变了,写出哪几个字段变了(description / inputSchema / outputSchema / annotations / title,其余记 `<other>`)。
- HINT_ESCALATION:readOnlyHint true→false、destructiveHint false→true、openWorldHint false→true、idempotentHint true→false。缺省按 MCP 规范默认值算。
- HIDDEN_CHARS:任何字符串(含键名)里有 Unicode Cf 类字符或除换行/制表/回车外的控制字符。新服务器上的也查。`pin` 遇到拒写(exit 2)。
- NEW_TOOL / REMOVED_TOOL / UNPINNED_SERVER / REMOVED_SERVER。
- SHADOWED_NAME:同名工具出现在多个服务器上,且服务器集合超出批准时的集合。
- 键序和空白不算变化;Unicode 不做规范化。

## 已验证(续的云端沙箱,Linux,Python 3.13.18,2026-12-17)
- test_pin_gate.py 27 项 exit 0(v1.0 的 19 项 + 8 项新)。测试只认退出码和 `--json` 字段;lock 里 `shadowed` 的期望值在测试里手写。
- 新测试拿 v1.0 的 pin_gate.py 跑:exit 1,4 项不过(批准的同名、坏 shadowed、1.0 lock、同名缩小),说明新测试真的测到了这次的改动。
- 标的复现:两服务器同名 `search`,v1.0 pin 0 / check 1;v1.1 pin 0 / check 0。
- 坏 `shadowed` 11 种(缺、不是对象、只一个服务器、没排序、重复、服务器没钉这个工具、未知服务器、漏写真实同名、多写不同名、1.0 lock 带它、不是列表)都 exit 2。
- mutate.py 33/33 被抓 exit 0。初跑 37 个里 4 个存活:`shadowed` 的逐条格式检查和类型检查都被"必须等于推出来的同名表"这一条覆盖,是等价变异;把这几行检查删了、变异也删了。
- 示例输出和 v1.0 页上逐行一致(6 条发现,exit 1)。
- 2 个服务器各 2500 个同名工具:pin 0.33 s、check 0.33 s,exit 0。
- zip 解压后重跑测试和变异,结果一致。
- macOS arm64,Python 3.13.12(2026-12-19):test_pin_gate.py 27 项 exit 0,mutate.py 33/33 exit 0。

## 没验证(NOT RUN)
- 真实 MCP 服务器、真实客户端接入。
- 工具实现变了但定义没变:查不出。
- 签名、来源证明、透明日志;lock 本身被改只能靠它进版本库。
- prompts/resources、服务器 instructions 字段。
