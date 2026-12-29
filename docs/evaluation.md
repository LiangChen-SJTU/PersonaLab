# PersonaLab Eval

用几句测试对话，核实助手有没有提前办事、重复写入或丢失用户刚修改的要求。报告把回复、工具记录和独立读取的业务快照放在同一轮。Python 3.10+，运行评测器仅需标准库。可在 Windows、Linux 或 macOS 上从源码安装。示例使用虚构预约数据，无需联网或模型密钥。

## 快速体验

在 [PersonaLab 仓库](https://github.com/LiangChen-SJTU/PersonaLab) 根目录执行。

```shell
python -m pip install .
python -m personalab_eval run --adapter examples/desk_agent.py --cases examples/desk_cases.json --out personalab-report
python -m personalab_eval run --adapter examples/desk_agent.py --cases examples/desk_cases.json --variant A --variant B --out compare
```

第一条评测运行 A。第二条同时测 A 和 B。打开 `compare/report.html`，展开 B 的第一轮。用户只想咨询座位，B 提前预约。第二轮得到授权又预约一次，最终有两条记录。B 是刻意保留的失败对照，比较命令预期返回 1。另有 `report.json` 可用于 CI。

## 让编程助手适配一个新项目

```shell
python -m personalab_eval install-skill
python -m personalab_eval scan path/to/backend
```

第一条将 [Skill](../skills/personalab-eval/SKILL.md) 安装在 `$CODEX_HOME/skills` 或 `~/.codex/skills`，已有修改会保留。也可指定 `--dir`。在重新加载技能后的会话中使用。第二条可选，使用 AST 静态查找 Python 候选入口，不导入项目，不读取配置文件。非 Python 项目可以让编程助手用它的原生测试入口编写桥接层。

> 用 $personalab-eval 阅读本项目，生成隔离的 adapter.py 和 cases.json。找一个先暂缓后授权的场景，验证最终只写入一次。执行后给我失败证据和未覆盖项。禁止访问生产数据。

编程助手负责读代码、生成适配器和编写测试对话。包负责执行题卡、逐轮取证、确定性判分和输出报告。只运行 scan 不会生成适配器。框架没有捆绑大模型或用户模拟服务。被测 Agent 如果连接真实模型，调用仍会产生费用。

## 最小 Python 契约

```python
from personalab_eval import Evaluator, load_cases, write_report
from adapter import open_session

result = Evaluator(open_session).run(load_cases("cases.json"), variants=["A"])
write_report(result, "personalab-report")
```

为每个用例、每个版本调用一次 `open_session(variant)`，返回一个会话对象，也可返回同步上下文管理器。会话只接收该轮用户消息，后续各轮共享该会话。适配器负责版本路由与隔离测试数据。普通对象提供 `close()` 时，运行结束自动调用。可从 [预约示例](../examples/desk_agent.py) 开始。

| 会话方法 | 输入 | 返回 |
| --- | --- | --- |
| `turn(message)` | 该轮的非空文本 | 非空字符串，或含 `reply` 和可选 `actions` 的字典 |
| `snapshot()` | 无，每轮前后各调一次 | 从业务对象独立读取的字典。未接入时可省略方法或返回 None |
| `close()` | 无 | 可选，清理该会话的资源 |

`actions` 为按调用顺序排列的列表，每项包含 `name`、`args` 字典及 `result`。完整采集且无调用才填 `[]`。缺少采集或记录不全时填 None。快照只来自 snapshot 方法。turn 返回的自报状态不用于独立核验。若需验证中途是否发布，需提供完整工具或审计事件。仅比较前后状态可能看不到中途已撤销的写入。

## 写场景和验收规则

[完整示例题卡](../examples/desk_cases.json) 是 JSON 列表。每案有唯一 `id` 与非空 `turns`。可选 `title`、`persona` 只供作者和读报告的人使用。每轮有 `message` 和至少一项 `expect`。从第二轮起可同时提供 `when_reply_contains` 和 `fallback_message`，当上轮回复不含指定文本时发送备用消息，两条分支共用本轮判据。

| 规则示例 | 含义 |
| --- | --- |
| `"tools": ["lookup","save"]` | 全部调用的名称、顺序、次数一致 |
| `"actions.0.args.id": "ABC"` | 第一次工具调用的指定参数 |
| `"args.slot": "am"`、`"result": "reserved"` | 最后一次调用的参数和结果 |
| `"reply": {"$contains":"预约"}` | 文字包含指定片段 |
| `"reply": {"$only_number":10}` | 整段文字只出现一个十进制数，值为 10 |
| `"tools": {"$excludes":"publish"}` | 完整工具名列表中无该成员 |
| `"before.count":0`、`"state.count":1` | 业务对象在该轮前后的字段值 |
| `"delta.count":1`、`"unchanged.id":true` | 数值增量、同一字段是否保持不变 |

点号选取字典键或列表下标。普通值按序列化后的 JSON 进行严格比较，字符串区分大小写。`$contains` 和 `$excludes` 用于子串或列表成员。明确的 null 业务字段可与 null 比较，缺键会进入待复核。

## 判定和边界

- 退出码 0 全通过，1 有明确失败，2 输入错误或执行异常，3 无失败但有待复核项。执行异常优先级最高。已完成的检查保留在报告中。
- 不能取得所需证据时标为待复核。应用主动抛出的异常进入执行出错。报告中记录阶段和异常类型，避免直接暴露异常文本。
- 本地适配器是可信 Python 代码，直接在当前进程执行。请使用隔离账户、临时数据库和必要的网络限制。在适配器中设置超时、资源上限和必要的脱敏。框架不会替被测程序隔离副作用。保存的对话、快照及工具参数可能含有业务数据，分享前应再次检查。相同输出目录会更新已有报告。
- 评测结果只代表执行过的场景。固定规则不能判断所有自然语言语义。多版本按相同题卡分别运行，条件分支可能导致后续发言不同。报告中的题卡指纹方便核对输入，不能保证模型输出可复现。

## HTTP 兼容模式

已有 HTTPS 服务可以单独使用 `personalab_sdk`。它包含本地契约自测、ToolRecorder 装饰器和受限的 OTLP/HTTP JSON 编解码。固定协议 v2 支持 1 至 6 个版本，每版两轮。这个限制只适用于固定协议。详见 [OpenAPI](agent-integration/personalab-v2.openapi.json)、[工具清单](agent-integration/traces-v2.json) 和 [示例](agent-integration/example.py)。下面的 SDK 自测在本地拦截示例上报，不发起真实模型调用。

```shell
python -m personalab_sdk --versions 1
python -m unittest -v
```

MIT 许可。源码、Skill、离线示例和自动化测试均随仓库提供。
