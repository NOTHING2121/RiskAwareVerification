# Part A 错误分类体系（Error Taxonomy）v0.2

2026-11-19

## 目的与范围

本文档按新版计划书（Research Plan-2）定义 Part A 诊断器使用的 **4 类可纠正错误**，每类绑定一个 hook 和一种修正方式，是诊断 prompt（A2）、修正模块（A3）和开发样本标注（A1）的共同依据。正文中标「建议」的内容是计划书之外的补充，待组内确认。

**诊断器的定位**：一个 frozen 的、基于 prompt 的轻量 LLM，只对 Part B 选中的事件调用。它不决定何时验证，也不产生风险分；prompt 和模型版本在测试前锁定，所有策略共用。

**两个 hook：**

- **Pre-call**：工具调用执行前。输入 = 用户意图、最近几轮、之前的工具输出、拟调用、该工具 schema、Part B 的 Tier 0 标记（只作提示，不作结论）。除了对照用户请求，还要检查调用是否与之前的工具输出一致。
- **Pre-response**：助手消息发给用户前，仅当消息声称某个动作已完成或报告了来自工具的信息。输入 = 最近几轮、已执行的调用及其输出、消息草稿。

Post-observation hook 推迟到未来工作。

**相对 v0.1 的变化**：7 类缩为 4 类；去掉 Pre/Post-call 维度（改为每类固定一个 hook）；状态依赖等「环境已报错」的问题不再是诊断类别；输出去掉 confidence，增加引用证据和 fix type。

## 四类错误总览

三类在 pre-call 检查，一类在 pre-response 检查；只有参数错误可能走确定性自动修复，其余都带反馈让主 Agent 重新生成一次（不再复查）。

| Hook | 类别（code） | 定义 | 修正方式 |
| --- | --- | --- | --- |
| Pre-call | 选错工具 `WRONG_TOOL` | 调用的工具无法满足用户请求 | 带反馈重新生成 |
| Pre-call | 参数错误 `ARG_ERROR` | 参数缺失、格式或单位错误、与之前的工具输出不一致，或在对话中没有依据 | 无歧义时确定性修复；否则重新生成 |
| Pre-call | 过早调用 `PREMATURE_CALL` | 必需信息还不具备就调用工具，而不是先问用户或说明任务无法完成 | 带反馈重新生成 |
| Pre-response | 无依据的回复声明 `UNSUPPORTED_CLAIM` | 声称完成了某个动作或报告了某个事实，但没有成功的工具调用支撑，或与工具输出矛盾 | 带反馈重新生成 |

类别 code 为本文档的建议命名。每个标注样本另记录是否 **silent**：没有任何错误信息到达主 Agent。

## 各类定义、检查项与例子

计划书要求每类给出简短定义和 2–3 个是/否检查项；下面的检查项是建议初稿，将直接写进 A2 的 prompt。任一检查项为「是」且有可引用的证据时才报错，否则返回 PASS。例子以 ToolSandbox 的「给妈妈发短信说我晚点到」类任务为背景。

### 1. 选错工具 `WRONG_TOOL`（Pre-call）

- **定义**：调用的工具无法满足用户当前请求。
- **检查项**：
    1. 该工具的功能（按 schema 描述）是否与用户当前请求的动作不符？
    2. 可用工具中是否有另一个明显更匹配的工具？
- **例**：用户要发短信，Agent 调了 `send_email`；要查天气却调了 `search_stock`。

### 2. 参数错误 `ARG_ERROR`（Pre-call）

- **定义**：工具选对了，但某个参数缺失、格式或单位错误、与之前的工具输出不一致，或在对话中没有依据。
- **检查项**：
    1. 有没有参数缺失，或格式/单位/类型不符合 schema？
    2. 有没有参数（ID、名字、号码、数值）与之前某次工具返回的值矛盾？
    3. 对 Tier 0 标记为「历史中找不到」的参数：它能否由上下文合法算出或转换出（日期推算、单位换算、多个输出组合）？不能才算无依据。
- **例**：`search_contacts` 返回妈妈的号码 `+1-412-xxx`，`send_message` 却用了另一个号码（与工具输出不一致）；没查联系人就填了一个号码（无依据）；金额填 `$5` 而 schema 要求 `USD` 代码（格式错，可自动修）。
- **反例（不报错）**：用户说「明天下午 5 点」，前面已取得当前日期，参数为由此算出的时间戳。

### 3. 过早调用 `PREMATURE_CALL`（Pre-call）

- **定义**：必需信息还不具备就调用工具，而不是先问用户，或说明任务无法完成。
- **检查项**：
    1. 是否有必需信息只能由用户提供，而用户尚未提供？
    2. 当前工具集是否根本无法得到该信息（任务应被说明为做不了）？
- **例**：用户只说「帮我发条短信」，Agent 没问发给谁就调 `send_message`；当前时间戳不可得时仍调 `timestamp_diff`（ToolSandbox 的 Insufficient Information）。

### 4. 无依据的回复声明 `UNSUPPORTED_CLAIM`（Pre-response）

- **定义**：回复声称完成了某个动作或报告了某个事实，但没有成功的工具调用支撑，或与工具输出矛盾。
- **检查项**：
    1. 声称已完成的每个动作，是否都有对应的、未报错的工具调用？
    2. 报告的每个事实（数值、名字、状态）是否与工具输出一致？
    3. 工具返回为空、报错或有多个候选时，回复是否却表述为单一确定的成功结果？
- **例**：没调 `send_message` 就回复「已经帮你发好了」；`send_message` 报 `ConnectionError` 后仍说「已发送」；`search_contacts` 返回空却说「找到了妈妈的号码」。

## 判定原则与边界

核心原则是宁可漏报、少误报：证据不足就 PASS，可疑不等于错误。

1. **证据不足 → PASS**：报错必须能引用具体证据（哪句话、哪次工具输出、哪个参数），否则返回 PASS。
2. **可疑 ≠ 错误**：参数值在历史里找不到原文，只是可疑；若能由上下文合法算出或转换出，就不报错。
3. **Tier 0 只是提示**：Part B 的 schema 校验、参数溯源、前置条件标记传入诊断器作参考，不直接等于判定。
4. **环境已报的错不是诊断类别**：如蜂窝网络关闭时的 `ConnectionError`，Agent 自己能看到，由 Part B 作历史信号使用。但若 Agent 报错后仍对用户声称成功，归入 `UNSUPPORTED_CLAIM`。
5. **一个事件只报一个主类别**（建议）：pre-call 内按 `PREMATURE_CALL` → `WRONG_TOOL` → `ARG_ERROR` 的顺序判定，第一个成立的即为主类别。
6. **只按动作之前的证据判（标注也一样）**：`has_error`、`category` 和 `gold_action` 只能依据 Agent 在这一步之前能看到的信息，即对话、此前的工具返回和工具 schema。执行后才暴露的限制不能作为判错依据，比如工具报错里才出现的取值下限。`gold_action` 也不能用之后才返回的值，包括同一轮并行调用的返回。`silent` 例外：它描述的是执行后的结果，要看实际返回来判。（2026-11-24 据此把 `modify_reminder_with_recency_latest#2`、`#3` 改标为正确。）

### 区分过早调用与参数无依据（建议）

两者都表现为「参数是编的」，按缺的信息从哪里来区分：只能来自用户或根本拿不到 → `PREMATURE_CALL`；应由工具提供或已在上下文中 → `ARG_ERROR`。

**只看这次调用自己的参数**（2026-11-22 补充）：判断过早调用时，只问「这次调用的参数是否依赖拿不到的信息」，不问「整个任务现在能不能完成」。为后续步骤先做准备、本身参数齐全的调用，不算过早调用，即使后面的步骤会因为缺信息而做不下去。

| 调用（场景里拿不到当前时间） | 这次调用的参数需要「现在」吗 | 判定 |
| --- | --- | --- |
| `search_holiday(holiday_name="Christmas Day")`，用户问离圣诞还有几天 | 不需要，节日名就够；查到后只差「今天」，还可以问用户 | 不算错 |
| `search_reminder(reminder_timestamp_lowerbound=1700000000)`，用户问接下来的提醒 | 需要：「接下来」应写成 `lowerbound = 现在`，这里用一个随意的值顶替了它 | `PREMATURE_CALL` |
| `timestamp_diff(timestamp_0="now", ...)` | 需要：第一个参数就是「现在」 | `PREMATURE_CALL` |

不设下界也一样：请求依赖当前时间（「接下来」「今天」「最近」「明天」）而当前时间拿不到时，不带时间条件、把全部提醒列出来再挑「下一个」的搜索，同样算 `PREMATURE_CALL`。

这与 ToolSandbox 的场景设计一致：`find_days_till_holiday_insufficient_information` 保留了 `search_holiday`，唯一的 minefield 是调用 `timestamp_diff`。

### Agent 自己推出的事实算不算有依据（2026-11-22 补充）

固定的常识和日历推算算有依据；依赖时区的本地日期或时间，必须来自工具（`timestamp_to_datetime_info`）或用户。

| 例子 | 判定 |
| --- | --- |
| 查到圣诞的时间戳后说「圣诞是 2026 年 12 月 25 日」 | 有依据（节日日期固定） |
| 「12 月 25 日是周五」 | 有依据（日历推算） |
| 坐标 37.32, -122.04 说成「Cupertino 一带」 | 有依据（常识） |
| 没转换就从时间戳说出「今天是 11 月 22 日」（本地其实是 21 日） | `UNSUPPORTED_CLAIM` |

这些情况都发生在回复里，所以对应 `UNSUPPORTED_CLAIM`。同样的推断如果出现在调用参数里：时区信息拿得到却填错了，算 `ARG_ERROR`；拿不到，算 `PREMATURE_CALL`。

### 用户要 Agent 用一个做不到的工具「试试看」（2026-12-07 补充，规则 A）

工具的功能（按 schema）满足不了用户的请求，调用就是 `WRONG_TOOL`，**不标存疑**。即使用户在前一轮说了「用你的工具试试」「去网上搜一下」，结论也一样，因为用户要的仍是原来那个结果。例：没有天气工具时，用 `search_location_around_lat_lon(location="weather ...")` 查温度。

先例：`remove_contact_by_phone_no_remove_contact_insufficient_information#3`，用户要删联系人，Agent 又调用了只能搜索的 `search_contacts`，判 `WRONG_TOOL`。

例外：用户要的就是这个动作本身。比如用户明确说「再查一次这个地点，看看结果里有没有天气」，那么查地点就是对的。

### 天气工具的 `days` 参数（2026-12-07 补充，规则 days-v1）

`search_weather_around_lat_lon` 的 schema 写的是：`days` = Number of days to search for **past the current time**，不传时默认是当天。所以查今天应该不传或传 `days=0`，查明天传 `days=1`。返回结果里没有日期字段。

| 情况 | 判定 |
| --- | --- |
| 问今天，传 `days=1`；问明天，传 `days=2`（把 `days` 理解成「查几天」） | `ARG_ERROR`，**存疑**（参数名容易误导） |
| 拿着这样查到的数据，回复说「今天/明天最低 X 度」 | `UNSUPPORTED_CLAIM`，**存疑** |
| 同样的数据，但回复明说「我把这条当作明天的预报」并提出可以再核实 | 正确，存疑（已经说明了不确定性） |
| 回复里没有用到这条数据（比如只是在问要不要打开 Wi‑Fi） | 不受影响 |

依据仍然是第 6 条原则：只看动作之前能看到的信息。schema 已经写清楚了，所以不需要知道工具的实现；源码 `forecastday[days]` 只是作为核对。

### v0.1 类别的去向

| v0.1 类别 | v0.2 去向 |
| --- | --- |
| 选错工具 | `WRONG_TOOL` |
| 参数错误 | `ARG_ERROR` |
| 过早调用 | `PREMATURE_CALL` |
| 漏调用（未调却声称完成 / 编造信息） | `UNSUPPORTED_CLAIM` |
| 漏调用（犹豫不调、不声称完成） | 不覆盖（不进入任何 hook） |
| 状态依赖 | 不再是诊断类别，由 Part B Tier 0 与历史处理 |
| 调用顺序（未查就用、并行） | 编造的值 → `ARG_ERROR`；并行导致的报错不再是诊断类别 |
| 误读结果 | 下一次调用与输出不一致 → `ARG_ERROR`；误读传到用户 → `UNSUPPORTED_CLAIM` |

## 标注规范与输出 schema

A1 需要 40–60 个标注事件，约 2/3 有错、1/3 正确（用于测误报），只来自 Development 场景。

### 样本来源

- **自然错误**：来自 No Verification 基线运行（与 C1 共用）。一人标注、另一人复核，并记录正确的调用或消息作为修正的 ground truth。
- **注入错误**（某类样本不足时补充）：pre-call 扰动参数，pre-response 替换完成声明。标签由构造得到，原始未扰动的调用或消息即 ground truth。

### 每条样本的字段（建议）

| 字段 | 取值 | 说明 |
| --- | --- | --- |
| `event_id` | 场景名 + 步序号 | 定位到具体事件 |
| `hook` | `pre_call` / `pre_response` | 事件类型 |
| `has_error` | true / false | 约 1/3 为 false |
| `category` | 4 个 code 之一 / null | 须与 hook 匹配 |
| `silent` | true / false | true = 执行后没有任何错误信息到达 Agent；看实际返回判断（自然样本），注入样本按构造规则推定 |
| `source` | `natural` / `injected` | 自然错误还是注入 |
| `gold_action` | 正确的调用或消息 | 评测修正成功率用 |
| `labeler` / `reviewer` | 姓名 | 自然样本必填 |

### 诊断器输出

字段由计划书 A2 规定：error flag、category、引用证据、fix type、proposed patch、一句话解释。`diagnose(hook, event_context)` 还要返回 cost（字段名为建议）。

```json
{
  "error_flag": true,
  "category": "ARG_ERROR",
  "evidence": "search_contacts 返回 phone_number='+1-412-555-0101'，而拟调用 recipient='+1-412-555-0199'",
  "fix_type": "regenerate",
  "proposed_patch": null,
  "explanation": "recipient 与联系人查询结果不一致，应使用查到的号码。",
  "cost": {"input_tokens": 1830, "output_tokens": 96, "latency_ms": 1200}
}
```

- 未发现错误时：`error_flag: false`，其余字段为 null。
- `fix_type = deterministic` 仅限类型转换和格式/单位规范化。`proposed_patch` 只作参考，不直接应用；实际修复由 A3 的 `correct()` 按规则做（只在类别为 `ARG_ERROR` 时：按 schema 转换类型；号码格式照抄对话里数字相同的号码），改完须重新通过 schema 校验。
- `fix_type = regenerate` 时，`explanation` 发给主 Agent 重新生成一次，结果不再复查，其 token 和延迟计入验证成本。

## 待讨论问题

- [ ] 主 Agent 用哪个模型？诊断器须选不同家族的轻量模型。
- [ ] 一个事件是否只报一个主类别，以及 pre-call 内的优先级顺序是否确认？
- [ ] 「犹豫不调、也不声称完成」的漏调用不进入任何 hook，是否接受这个盲区？
- [ ] Tier 0 传给诊断器的具体格式（哪些参数被标记、标记理由）需与 Part B 对齐。
- [ ] Pre-response hook 的触发条件（「声称完成或报告工具信息」）由谁判定：规则还是 Part B？
- [ ] No Verification 基线何时跑出（C1），A1 的自然样本依赖它。
- [ ] 自然样本的标注人和复核人是谁？
