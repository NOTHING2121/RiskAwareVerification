# Part A 参考论文总结：ToolCritic 与 ToolSandbox

2026-11-16

## 概览

ToolCritic 提供了我们 Part A 诊断器的方法原型（错误分类 + 带解释的反馈），ToolSandbox 是我们跑实验的环境（有状态、多轮、可交互）。

| 论文 | 机构 | 一句话 | 对 Part A 的作用 |
| --- | --- | --- | --- |
| [ToolCritic](https://arxiv.org/abs/2510.17052)（2025） | Amazon / USC | 微调一个 8B 小模型，逐轮检查主 LLM 的工具调用，发现错误时给出文字反馈让主 LLM 修改 | 错误分类体系（A1）、诊断器输出格式（A2）、错误注入构造数据（A4） |
| [ToolSandbox](https://arxiv.org/abs/2408.04682)（2024/2025） | Apple | 有状态工具 + LLM 用户模拟器 + Milestone/Minefield 评测的工具使用 benchmark | 状态依赖类错误的来源、静默错误的典型场景、评测环境 |

本地 PDF：`papers/ToolCritic_2510.17052.pdf`、`papers/ToolSandbox_2408.04682.pdf`；代码：[apple/ToolSandbox](https://github.com/apple/ToolSandbox)。

## ToolCritic：外部诊断器把 Claude 3 Sonnet 的对话成功率从 14.2% 提到 27.9%

ToolCritic 在多轮对话的每一轮检查主 LLM 的回复（无论是否调了工具），发现错误就输出「类别 + 解释」，主 LLM 据此修改一次，修改后的回复不再复查。

### 8 类错误

| 类别 | 定义 |
| --- | --- |
| Premature Invocation | 还没从用户处收集齐必要信息就调用工具（如用户没说日期就随便填一个） |
| Tool-Prediction Error | 调用了错误的工具（要车票却调了 FindFlights） |
| Required Arguments | 必填参数出错，从拼写错误到与用户意图不符的值 |
| Optional Arguments | 可选参数填错、漏填用户要求的可选参数，或多加了不必要的可选参数 |
| Observation Reasoning | 工具调用正确，但误读返回结果，给出错误或编造的回复 |
| Non-Invocation Confirmation | 没调用工具就告诉用户「已完成」 |
| Non-Invocation Hesitation | 该调用工具时犹豫不调 |
| Non-Invocation Hallucination | 不调工具，直接编造服务信息 |

一轮里可能有多个连带错误（如过早调用导致参数缺失），ToolCritic **只报最主要的一个**。作者刻意拆开必填/可选参数，认为细粒度让反馈更具体。

### 数据与训练

- **数据来源**：SGD（Schema-Guided Dialogue）数据集，40 个工具，每轮只有一个工具调用。
- **错误注入**：每类手写 5–7 个种子例子，用 Claude 3.5 Sonnet few-shot 在正确对话的随机一轮注入 1 个错误，并生成「类别 + 解释」标签，之后的轮次丢弃。每类 300 条，共 2400 条，再配 2400 条无错对话。
- **质量控制**：每类抽 10 条人工检查，超过 1 条不符合定义就改 prompt 重新生成，噪声标签 ≤ 10%。
- **训练**：全量微调 LLaMA 3.1 8B Instruct，5 epoch，lr 1e-5；70/15/15 划分。
- **评测方式（值得借鉴）**：把 K 轮对话展开成 K 个样本，错误只在最后一轮，所以负样本占绝大多数，模拟真实世界错误稀少的分布。

### 结果

- **合成测试集**：recall 约 90%，precision 约 80%；误报最多的是 Non-Invocation Hesitation。
- **真实错误（SGD 测试集，teacher forcing）**：

| 主 LLM | Baseline 成功率 | Self-Correction | ToolCritic（仅类别） | ToolCritic（类别 + 解释） |
| --- | --- | --- | --- | --- |
| Claude 3 Sonnet | 14.15% | 16.62% | 19.95% | 27.88% |
| Mistral Large 2 | 7.35% | 6.26% | 8.16% | 10.61% |
| LLaMA 3.1 70B | 5.46% | 3.90% | 3.90% | 10.15% |

- **自我纠错基本无效**，有时反而变差，说明需要外部诊断器。
- **解释很关键**：只给类别不给解释时提升明显变小，参数类错误尤其需要指出是哪个参数。
- **最常见的真实错误**是过早调用，其次是参数错误；77% 的轮次没有错误。
- **人工评估（100 段对话）**：26.67% 的回复被修正确，另 26.67% 变好；没有发现分类体系覆盖不到的错误。

### 作者自述局限（即我们项目的切入点）

1. **推理成本**：每轮跑一次 critic，有错还要再调一次主 LLM；作者提出未来要「减少调用频率」——这正是 Part B / H2。
2. **单工具调用**：只支持每轮一个调用，作者说链式调用需要新的错误类型——所以我们加了状态依赖和调用顺序。
3. **泛化与标注成本**：微调依赖 SGD 的工具集，不保证泛化到新工具——我们用 prompt 方式，不微调。

## ToolSandbox：有状态、多轮、可交互的工具使用评测环境，1032 个场景、最强的 GPT-4o 也只有 73 分

ToolSandbox 是一个 Python 原生环境：User、Agent、Execution Environment 三个角色通过 Message Bus 对话，工具是 Python 函数，世界状态存在 Execution Context 里，对话结束后用 Milestone/Minefield 打分。

### 三个核心设计

- **Stateful（有状态工具）**：34 个工具，11 个领域（联系人、短信、提醒、系统设置、时间、数学、地图、天气、股票、换算、节假日）。44% 是有状态工具，依赖 4 个状态：蜂窝网络（发短信）、WiFi（RapidAPI 工具）、定位服务、低电量模式（开启时无法打开前三者，形成嵌套依赖）。条件不满足时工具抛出 `ConnectionError` 等异常。
- **Conversational（用户模拟器）**：GPT-4o 扮演用户，on-policy 多轮对话。prompt 里加了 Knowledge Boundary（用户该知道什么）和 Demonstration（示例对话），模拟器出错率降到约 8%，且对不同 Agent 一致。
- **Interactive（Milestone + Minefield 评测）**：Milestone 是必须发生的关键事件，组成有先后依赖的 DAG，在轨迹里找最佳匹配（需满足拓扑序），所以允许不同解法和试错；Minefield 是不能发生的事件。效率由单独的轮次数指标衡量。

```latex
\text{score} = \text{score}_{M^+} \times \mathbb{1}\left(\text{score}_{M^-} = 0\right)
```

踩中任何一个雷，整条轨迹记 0 分。例：发短信任务的 milestone = 蜂窝状态变为 True → 调 `search_contacts` → 调 `send_message` → 消息库里出现号码精确匹配、内容模糊匹配的消息。

### 场景类别

| 类别 | 含义 |
| --- | --- |
| Single / Multiple Tool Call | 需要一次 / 多次工具调用 |
| Single / Multiple User Turn | 首句信息完整 / 需要向用户澄清 |
| State Dependency | 工具执行依赖世界状态，只能靠常识或试错发现，可嵌套 |
| Canonicalization | 把自然语言转为规范形式：模型自己能做的（`$`→USD、1B→1_000_000_000），和需要工具的（「这周五」→具体日期、地名→经纬度） |
| Insufficient Information | 故意拿掉必需工具，考 Agent 是否认识到做不了而不是编造，用 minefield 评测 |

另有工具扰动（加 3/10 个干扰工具、打乱工具名/描述/参数描述/参数类型）。85% 的场景至少属于一个困难类别。

### 主要发现

- **整体**：GPT-4o 73.0 分最高，Claude-3-Opus 69.2 分其次（且轮次数更少）；开源模型落后 20 分以上。
- **状态依赖上大模型反而更差**：GPT-4、Opus 喜欢对有依赖的工具发**并行调用**，环境会暴露竞态。嵌套依赖里模型常忘记未解决的问题、重复犯错。
- **规范化最难**：编造时间戳、相对日期转错；工具返回多个地点时直接取第一个，不回头问用户。
- **信息不足与其他能力负相关**：越强的模型越容易编造工具名或参数；任务步骤越多，模型越容易忘记主目标。
- **多工具调用、多用户轮次**随模型变小退化得最快。

## 对 Part A 的启示

最重要的两点：诊断输出必须带具体解释，诊断器的价值集中在 ToolSandbox 里的静默错误上。

1. **输出格式**：仿照 ToolCritic 的「类别 + 解释」，再加上计划书要求的 confidence 和 suggested correction。解释要点名到具体参数。
2. **构造 dev 诊断集**：用 ToolCritic 的错误注入法，在 ToolSandbox 正确轨迹上每条注入一个错误；用 roll-out 展开保持负样本占多数，precision 才有意义。
3. **重点放在静默错误**：状态依赖错误常被工具直接报出（显式）；真正值得抓的是规范化错误、信息不足时编造参数、歧义时直接取第一个结果、并行发出有依赖的调用。
4. **单步标签单独标注**：Milestone 分数只说明任务成不成，不说明哪一步错，与计划书 C3 一致。
5. **安全修正边界**：确定性的规范化（`$`→USD、数字格式）可自动修；「这周五」等需要外部信息的、选错工具、过早调用都退回主 Agent。
6. **诊断器输入要带世界状态**：否则状态依赖在调用前看不出来。
7. **小心误报**：ToolCritic 最大的误报来源是「该调不调」类，写 prompt 时要给出明确判定标准。

### 精读建议

| 论文 | 重点章节 | 看什么 |
| --- | --- | --- |
| ToolCritic | 第 3 节 + 附录 A、B | 每类错误的对话例子、错误注入 prompt 模板 |
| ToolCritic | 第 5 节 + 附录 E | 反馈循环流程、人工评估的 6 种结果类别 |
| ToolSandbox | 第 2–3 节 | 状态依赖、场景类别定义 |
| ToolSandbox | 附录 A.7 + 第 4 节引用的失败示例图 | Milestone 匹配细节；并行调用、时间戳编造等真实失败轨迹 |

## Sources

- [ToolCritic: Detecting and Correcting Tool-Use Errors in Dialogue Systems](https://arxiv.org/abs/2510.17052)
- [ToolSandbox: A Stateful, Conversational, Interactive Evaluation Benchmark for LLM Tool Use Capabilities](https://arxiv.org/abs/2408.04682)
