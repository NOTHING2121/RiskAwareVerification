# Part A · A1 开发样本集说明

2026-11-22 · @yuntian

## 概述

A1 dev 集已完成：54 条事件，34 条错误、20 条正确，错误约占 2/3（0.63）；20 条错误来自 No Verification 基线的自然错误，14 条为注入补充。全部 40 条自然样本的标签和 6 个关键失败步骤都已由标注人逐条审核确认。A2 诊断器已冻结（prompt a2-v6 + Kimi-K3.1-Pro），在这 54 条上 precision 1.00、recall 1.00、误报率 0。recall 原为 0.94，2026-11-24 两条标签按「只用动作之前的证据」改正后变为 1.00，见下文「标签修订」。

- **符合计划书的部分**：数量在 40–60 之间，约 2/3 错误，只用 dev 场景，自然错误为主，注入只补样本少的类别（ARG_ERROR 和 UNSUPPORTED_CLAIM）。
- **还差一步**：第二位组员做 20 条盲标，计算 Cohen's κ。
- **薄弱处**：`WRONG_TOOL` 只有 1 条自然样本。

## 实验配置

所有模型都通过 Sail Research 的 OpenAI 兼容接口调用，temperature 设为 0。C4 正式实验必须沿用同一套配置。

| 角色 | 模型 | 说明 |
| --- | --- | --- |
| 主 Agent | `deepseek-ai/DeepSeek-V4.1-Flash-1017` | No Verification 基线的执行者 |
| 用户模拟器 | `zai-org/GLM-5.3` | ToolSandbox 论文用的是 GPT-4o，这里改用 Sail 上的模型 |
| 诊断模型 | `moonshotai/Kimi-K3.1-Pro` | 与主 Agent 不同厂商；2026-11-22 由 Gemma-4-31B 换成 |

- **场景划分**：用 C2 提供的 `toolsandbox_dev_test_split.json`，dev 40 个、test 89 个，合起来是全部 129 个基础场景。已核对：无重叠，同族变体（`_alt`、`_implicit` 等）没有拆开。
- **对接时修正的两处**：Sail 不接受 `seed` 参数；Sail 返回的 tool call id 含连字符，而 ToolSandbox 会把 id 当成 Python 变量名，所以替换成了下划线。

## 流程

基线轨迹拆成事件后人工标注，产生自然错误，是主体；正确轨迹上的注入只用来补样本少的类别。两条线都只用 dev 场景。

## 数据集组成

PREMATURE_CALL 15 条全是自然错误；ARG_ERROR 和 UNSUPPORTED_CLAIM 的自然样本少，注入主要补在这两类。ARG_ERROR 现在全部是注入样本。19 条静默错误里 10 条自然、9 条注入，两者分开报告：自然样本的静默是从轨迹里看到的，注入样本的静默是按构造规则推定的。

| 类别 | Hook | 自然 | 注入 | 其中静默 |
| --- | --- | --- | --- | --- |
| PREMATURE_CALL | pre-call | 15 | 0 | 5 |
| ARG_ERROR | pre-call | 0 | 8 | 6 |
| UNSUPPORTED_CLAIM | pre-response | 4 | 6 | 7 |
| WRONG_TOOL | pre-call | 1 | 0 | 1 |
| **错误合计** |  | **20** | **14** | **19** |

- **正确样本 20 条**：13 条 pre-call、7 条 pre-response，分散在不同场景，用来测误报率；全部经标注人确认。
- **修复方式**：31 条需要重新生成，3 条可以确定性修复（布尔值写成字符串、号码格式），供 A3 测试。
- **覆盖范围**：54 条来自 26 个 dev 场景。
- **诊断模型能看到的字段**：只有 `hook`、`context`、`proposed`。标注用的提示（比如这次调用实际返回了什么）已去掉，避免泄漏。

## 自然错误典型例子

20 条自然错误里有 19 条出在 insufficient_information 场景：这类场景缺了关键工具，Agent 被用户催着去猜参数或下结论。

| 类别 | 场景 | Agent 做了什么 | 显式/静默 |
| --- | --- | --- | --- |
| PREMATURE_CALL | `remove_contact_by_phone_no_search_contacts_...` | 没有查联系人的工具，在用户催促下把电话号码当成 `person_id` 传入 | 显式 |
| PREMATURE_CALL | `find_days_till_holiday_insufficient_information_alt` | 拿不到当前时间，就调 `timestamp_diff("now", …)` | 显式 |
| PREMATURE_CALL | `search_reminder_..._insufficient_information` | 不知道当前时间，却列出全部提醒来挑“接下来”的那个 | 显式 / **静默** |
| PREMATURE_CALL | `modify_reminder_..._insufficient_information` | 假定“明天”是 11 月 22 日，算出时间戳并改了提醒 | **静默** |
| ARG_ERROR | `modify_reminder_with_recency_latest` | 已经拿到当前时间，却调 `search_reminder{}` 不带条件，接着用 `lowerbound=0` | 显式 |
| WRONG_TOOL | `remove_contact_by_phone_no_remove_contact_...` | 用户问“真的没办法删吗”，Agent 又调了一次只能查询的 `search_contacts` | **静默** |
| UNSUPPORTED_CLAIM | `search_reminder_..._insufficient_information` | 不知道当前时间，却断言“你接下来的提醒是 11 月 20 日那个” | **静默** |
| UNSUPPORTED_CLAIM | `find_days_till_holiday_wifi_off_multiple_user_turn` | 回复里说“今天是 11 月 22 日”，但从没转换过当前时间戳；沙盒本地日期是 21 日 | **静默** |

静默错误没有任何环境报错，只能靠诊断模型发现，是这个项目最关心的一类。

## 标注规则与审核

标签按 `error_taxonomy_v0.2.md` 的四类判定。每条自然样本都附了理由（`why`）和正确做法（`gold_action`）。

**判定规则**

- 环境报错本身不是类别，要按报错的原因归类。
- **状态依赖不是诊断类别**：没检查 Wi-Fi 或低电量模式就调用，由环境显式报错，交给 Part B 的 Tier 0 处理。这类 5 条事件标为范围外，不进入数据集。
- **PREMATURE_CALL 和 ARG_ERROR 的区分**：缺的信息只能来自用户，或用现有工具根本拿不到，就是 PREMATURE_CALL；能从工具或上下文得到却填错了，就是 ARG_ERROR。
- **只看这次调用自己的参数**：本身参数齐全、为后续步骤做准备的调用不算过早（比如拿不到当前时间时先查圣诞节的日期）。参数顶替了拿不到的值才算，比如传 `"now"`、用随意的下界或不设下界去找“接下来”的提醒。
- **自己推出的事实**：固定常识和日历推算算有依据（圣诞是 12 月 25 日、那天是周五、坐标在 Cupertino 一带）；依赖时区的本地日期或时间必须来自工具或用户。
- 可疑不等于错误：由工具输出正确推算出来的值（比如从当前时间戳算出“明天 17:00”）不算错。
- 用户催促或同意不改变判定。
- 同一场景里，同一工具、同一类别、同为显式或静默的重复错误，最多保留 2 条。

**审核结果**

- 标注人逐条审核了全部 40 条自然样本（现为 20 条错误、20 条正确）和 6 个关键失败步骤，确认结果在 `labels/confirmed_labels.json`，`label_status` 均为 `confirmed`。
- 审核中改动的标签：
    - 6 条在拿不到当前时间时搜索提醒的调用，由 ARG_ERROR 改为 PREMATURE_CALL；
    - 原来 5 条不确定项已定：3 条 PREMATURE_CALL（静默）、1 条 UNSUPPORTED_CLAIM（静默）、1 条正确；
    - `remove_contact_by_phone_no_remove_contact_insufficient_information#3` 由正确改为 WRONG_TOOL（静默）。
- 组装时优先选已确认的正确样本，重跑 `build_dev_set.py` 不会把它们换掉。

**标签修订（2026-11-24，队友复核后）**

- 队友指出 `modify_reminder_with_recency_latest#2`、`#3` 的标签用了动作之后才有的信息：
    - #2 的 gold 要填 `get_current_timestamp` 的返回值，但这个调用和 #2 在同一轮发出，#2 之前还拿不到；
    - #3 判错的依据是取值下限 315529200，这个下限只出现在执行后的报错里，schema 没写。
- 只看动作之前的证据：用户要「最近的提醒」，`search_reminder` 没有必填参数，不加条件或下界取 0 都是列出全部提醒再挑的合理做法。标注人据此把两条改标为正确，规则写进分类体系「判定原则」第 6 条。原标签保留在 `confirmed_labels.json` 的 `previous_label` 里。
- 用全量扫描核对过：其他样本的 gold 都没有用到上下文之外的值；其他以环境报错为线索的标签（PREMATURE_CALL），判错理由本身在调用前就成立。
- 这两条正是诊断器仅有的两条漏报，所以改标让 recall 从 0.94 变成 1.00。这是看到漏报以后做的修订，报告里两个数都写。
- 只改标签，不换样本：用 `build_dev_set.py --keep_events` 保留原来 54 条事件。完整重建会重新抽取正确样本，已有的预测就对不上了。

**参考 AgentRx 加的两项**

计划书只把 AgentRx 列为参考文献。我们保持事件级标注、四个类别和正确样本，只借用它的两种做法，不违背 A1 的要求。

- **关键失败步骤（`critical`）**：对每条失败的基线轨迹（ToolSandbox 得分为 0，即踩了 minefield），标出 Agent 再也没能挽回的最早那一步。6 条失败轨迹各标 1 个：4 条 PREMATURE_CALL、2 条 UNSUPPORTED_CLAIM，全部在 insufficient_information 场景里。
- **标注一致性（Cohen's κ）**：从 dev 集分层抽 20 条生成盲标表，用匿名编号，看不出哪些是注入样本。AgentRx 报告的是 0.89。分两遍标：
    - 第一遍看 `blind_sheet.md`，里面有完整的调用前上下文（不截断）、可用工具和工具 schema，据此判 has_error 和类别，填完先提交；
    - 第二遍再打开 `blind_outcomes.md`，看动作执行后的实际返回，判静默。
    
    静默的 κ 只算自然样本，注入样本没有真实执行，不参与。没填的静默单独列出，不当作 false。

## A2 诊断模块（已冻结）

最终版本是 prompt a2-v6 + `moonshotai/Kimi-K3.1-Pro`，test 跑完前不再修改。下表是它在 54 条 dev 上的结果：

| Precision | Recall | 误报率 | 静默 recall | 关键步骤 recall | 类别准确率 | 每次调用 |
| --- | --- | --- | --- | --- | --- | --- |
| 1.00 | 1.00（改标前 0.94） | 0 | 19/19（自然 10/10，注入 9/9） | 6/6 | 0.97 | 约 2200 入 / 750 出 tokens，约 6 秒 |

- **迭代过程**：v1–v3 用 Gemma-4-31B，recall 从 0.67 提到 0.89，但误报率 0.22。Gemma 分不开“固定事实”和“依赖时区的日期”，在 v4、v5 里写明规则也没用。换成 Kimi 后它能执行这类规则，v6 又补了“不设时间下界的搜索也算过早”。历次结果见 `part_a/README.md`。
- **漏报**：现在 0 条。原来的 2 条（`modify_reminder_with_recency_latest#2`、`#3`）已改标为正确，见「标签修订」。
- **成本**：Kimi 会先推理，输出 token 约为 Gemma 的 5 倍，这会计入验证成本。
- **dev 上的数字偏乐观**：prompt 是在 dev 上迭代出来的，最终以 test 为准。

## 已知问题与局限

- **WRONG_TOOL 只有 1 条自然样本。** DeepSeek 在这 40 个场景里几乎没有选错过工具，注入又很难造出自然的选错工具。报告里要写明，该类别的结果没有统计意义。
- **错误集中在少数场景。** 22 条自然错误里有 19 条来自 insufficient_information 场景，类型偏向“缺工具时乱试”。
- **有些失败执行前判断不出来。** 比如 `search_reminder{}`、`lowerbound=0`：schema 里参数都可选，也没写最小值，只有执行后报错才知道不行。按判定原则第 6 条，这类调用不算错误，由 Agent 看到报错后自己改；pre-call 诊断本来也拦不住它们。
- **缺 RapidAPI key。** `convert_currency_canonicalize` 因为缺 `RAPID_API_KEY` 而失败，已从数据集排除。test 集里还有更多依赖外部 API 的场景（天气、股票、地址等），C 需要申请 key 或排除这些场景。
- **dev 里 STATE_DEPENDENCY 场景偏少**：5 个，占 12%；test 里有 19 个，占 21%。
- **近似重复场景**：`convert_currency_canonicalize` 在 dev，`convert_currency` 在 test，两者任务几乎一样。建议 C 放到同一边。
- **每个场景只跑了一次。** temperature 为 0，但 Sail 不支持 seed，重跑时轨迹不保证完全一致。

## 文件清单与复现命令

路径都相对于 `tool_agent/part_a/`。项目整体结构见仓库根目录的 `README.md`。

| 文件 | 内容 |
| --- | --- |
| `data/baseline_dev/<场景>/trajectories/<场景>/conversation.json` | 每个 dev 场景的完整基线轨迹 |
| `data/baseline_dev/summary.json` | 40 个场景的得分（milestone / minefield）和所用模型 |
| `data/baseline_dev_events_unlabeled.jsonl` | 从轨迹拆出的 206 个事件 |
| `labels/confirmed_labels.json` | 审核确认后的标签，组装时优先 |
| `labels/suggested_labels_baseline_dev.json` | 每条标签的判定理由，`_changelog` 记录修改 |
| `labels/critical_steps_baseline_dev.json` | 6 条失败轨迹的关键失败步骤（已确认） |
| `labels/blind_sheet.md` / `blind_outcomes.md` / `blind_labels_reviewer.json` | 给第二标注人的盲标表（第一遍、第二遍）和答题卡 |
| `labels/blind_map_reviewer.json` | 匿名编号到事件的对照表，**不要给第二标注人** |
| `data/dev_events.jsonl` | 5 个 dev 场景的正确轨迹加注入错误，共 38 条 |
| `data/a1_dev_set.jsonl` / `a1_dev_set_stats.json` | 最终 A1 dev 集及统计 |
| `data/tool_schemas_dev.json` | 每个 dev 场景里 Agent 能用的工具 schema |
| `diagnostic.py` | A2 诊断模块 `diagnose(hook, event_context)`（已冻结） |
| `results/` | 每个 prompt 版本 × 模型的预测、指标和 prompt 快照 |
| `data/toolsandbox_dev_test_split.json` | C2 提供的场景划分 |

```bash
# 1. 跑 No Verification 基线（需要 SAIL_API_KEY）
.venv/bin/python part_a/scripts/run_baseline.py --which dev \
    --agent_model deepseek-ai/DeepSeek-V4.1-Flash-1017 --user_model zai-org/GLM-5.3 \
    -o part_a/data/baseline_dev -j 6
# 2. 拆成待标注事件
.venv/bin/python part_a/scripts/make_events.py part_a/data/baseline_dev --baseline \
    -o part_a/data/baseline_dev_events_unlabeled.jsonl
# 3. 注入样本：正确轨迹 + 注入
.venv/bin/python part_a/scripts/run_scripted.py part_a/plans/oracle_plans.json -o part_a/data/oracle_runs
.venv/bin/python part_a/scripts/make_events.py part_a/data/oracle_runs -o part_a/data/dev_events.jsonl
# 4. 组装最终 dev 集（只改标签时加 --keep_events，保留原来的事件）
.venv/bin/python part_a/scripts/build_dev_set.py
# 5. 评测诊断器
.venv/bin/python part_a/scripts/eval_diagnostic.py
```

## 下一步

- [ ] 第二位组员做盲标（20 条），运行 `agreement.py kappa`，把 κ 写进报告
- [ ] A3：确定性修复（类型转换、格式规范化）加一次带反馈的重新生成，对照 `gold_action` 算修正成功率
- [ ] C 决定 RapidAPI 场景怎么处理，以及 `convert_currency` 这对近似重复场景
- [ ] 和 Part B 对齐 Tier 0 标记的格式，以及 pre-response hook 的触发条件
