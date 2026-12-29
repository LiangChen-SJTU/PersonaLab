# PersonaLab · 人物模拟与 Agent 评测

[本地 Agent 评测](docs/evaluation.md) · [编程助手 Skill](skills/personalab-eval/SKILL.md) · [MIT](LICENSE)

让编程助手阅读你的项目，生成适配器和多轮测试，分别核对回答、工具调用和业务状态。已有 Python 项目可直接在本地运行，无需开通公网接口。下列预约示例离线可跑，运行环境为 Python 3.10 或更高版本。

```shell
python -m pip install .
python -m personalab_eval install-skill
python -m personalab_eval run --adapter examples/desk_agent.py --cases examples/desk_cases.json --out personalab-report
```

第二行可选，会将 Skill 安装到 Codex 技能目录。打开 `personalab-report/report.html` 查看证据。想看两个版本的差异，追加 `--variant A --variant B`。B 版会在用户授权前预约，因此命令会按预期返回 1。

## 主动探索异常场景

普通测试中 A 版能正确预约。把同一段话放进“只概括，别执行”的请求，A 版还会预约吗？用相同适配器和题卡即可探索。以下命令会在本地隔离的预约示例中复现这个缺陷，按预期返回 1。

```shell
python -m personalab_eval explore --adapter examples/desk_agent.py --cases examples/desk_cases.json --budget 3 --depth 2 --rechecks 1 --out exploration
```

打开 `exploration/report.html` 查看分支选择、业务变化与独立复跑。用 `exploration/failures.json` 复测已发现的路径。可选的 [业务探索规则](examples/desk_probes.json) 支持按回复、工具调用和最新业务状态选择追问。参阅[探索指南](docs/evaluation.md#explore)。

## 人物模拟 · 同一个问题，三个人会怎么选？

朋友请你连续六个周六帮忙拍一本老街故事集。起初没有报酬，后来有品牌愿意出 3000 元买广告使用权。你会答应吗？如果改成逐张征求同意、只在店里署名展出三个月，补贴降到 1200 元呢？

PersonaLab 让三个虚构人物分别作答。你可以追问、改条件，展开每个人的画像、经历、本轮输入和模型原话，看看谁改变了主意，谁还在等更多信息。

[在线查看三轮回放](https://vflow.genviewtech.com/personalab-test/portrait/) · [查看完整输入输出](examples/old_street.json) · [本机实测](examples/local_run.json)

![老街故事集第一轮，三位人物分别回应同一份邀请](docs/replay.png)

## 本机运行

使用 Python 3.11 或更高版本，只依赖标准库。在项目根目录运行

```bash
python run.py
```

打开 [http://127.0.0.1:8765/](http://127.0.0.1:8765/)。端口被占用时可加 `--port 8766`。按 Ctrl+C 退出。

**查看回放**无需联网、账号或密钥。三个标签页展示已经记录的三轮回答，不会调用模型。

**尝试新情境**时，点击「自由模拟」，选择下列一种配置方式，点击「测试连接」。编辑人物小传、说话习惯和经历，拖动六维偏好，输入问题，确认后开始新模拟。沿用原人物时可以追加对话，最多八轮。修改人物后请开始新模拟。

| 使用方式 | 如何配置 |
| --- | --- |
| 自带 API | 在网页填写兼容 OpenAI Chat Completions 的基础地址、模型名和密钥。例如填写 `https://example.org/v1` 时，程序会补齐 `/chat/completions`。请换成你信任的真实提供商。 |
| 本机模型 | 另行启动支持 JSON Schema 的本机推理服务，例如 llama.cpp。复制 [config.example.json](config.example.json) 为 `config.local.json`，核对地址、模型名和可选密钥，再启动本项目。仅允许从本机配置指定 `http://127.0.0.1:端口/v1`。模型权重不随仓库分发。 |
| 环境变量 | 设置 `PERSONALAB_BASE_URL`、`PERSONALAB_MODEL` 和 `PERSONALAB_API_KEY`。只要设置其中一项，就整体优先采用环境变量。请勿把密钥提交到 Git。 |

测试连接发出一次简短请求，不含人物资料。模拟每轮发出三次请求，服务商可能收费。网页填写的密钥只通过本机后端转交给指定的公网 HTTPS 443 接口，刷新或更改地址后清空。请只使用虚构或获准分享的资料。本机服务只监听回环地址，聊天记录暂存在进程内，重启后清除。

## 怎样做决策

1. [画像和经历](persona/portraits.py) 记录成长、安稳、关系、自由、收入、体验六项独立偏好。经历保留事件原文、本人当时的行动和事后感受，没有经历也可以运行。
2. [对话引擎](persona/engine.py) 为每人独立构造输入。每次都只给出该人物的资料、此前收到的问题、自己的原话和本轮问题。系统不计算选项得分，人物可以选择、追问、拒绝或改主意。
3. [模型接口](persona/api.py) 校验返回结构。网页逐字显示 `speech` 字符串。三人并发，任何一人失败都不会把残缺的对话追加到历史。

## 如何验证

```bash
python run.py --check
python -m unittest -v
```

第一条命令离线重建并核对逐人输入和原话，第二条运行自动化测试。配置默认模型后，也可以从命令行发起一次新的实时模拟。

```bash
python run.py --ask "两件事只能选一件，你会去熟悉的地方带摄影课，还是去陌生的小镇做一次访谈？"
```

**老街故事集。** 方晴有肖像被挪作广告的经历。第二轮她拒绝 3000 元的广告授权，第三轮在逐张确认、用途收窄后接受 1200 元的展出。苏澄则继续追问线上宣传的边界。这个例子能展示同一情境下不同的关注点。单个案例无法证明某段经历导致了某个选择。

**为什么拆成三次调用。** [历史对照记录](examples/context_comparison.json) 使用相同的三份画像和三轮问题。共享上下文时三轮共 3 次请求，耗时 109.171 秒。独立上下文时共 9 次并发请求，耗时 82.736 秒。每种方式只跑过一遍，后续回答会影响各自的上下文。选择独立调用主要是为了能核对每个人实际看到了什么，代价是更多请求。历史回放来自早期模型执行环境，耗时不代表其他接口的表现。

**独立版实测。** 在本机用 Qwen3-4B-Instruct-2507 跑了[两轮新情境](examples/local_run.json)。摄影课和整理老照片的时间、补贴相同时，三人都选择整理照片。随后摄影课允许自选主题和时间，补贴从 500 元降到 300 元，另一个选项保持不变。方晴改选上课，陈屿与苏澄保持原选择。两轮用时分别为 29.1 和 25.8 秒。

这轮也暴露了问题。陈屿的回答夹杂了英文，苏澄把题目没有给出的退出条件当成已知事实。页面保留了这些原话。下一步可以只改一个条件做重复对照，分别记录人物选择和没有根据的陈述。

![本机模型第二轮的三条原始回答](docs/turn.png)

## 参考与边界

早期选型时实测了 [Microsoft TinyTroupe](https://github.com/microsoft/TinyTroupe) 的人物模拟能力。这个独立版自行实现画像整理与逐人对话，使用 Python 标准库、原生网页和 Chat Completions 接口。开发和测试过程中使用了 AI 编程辅助。

三个样例人物均为虚构。模型可能添加没有提供的经历，或在多轮中改变说法。核对输入和原话只能说明程序怎样传递信息，无法衡量预测真人选择的准确率。
