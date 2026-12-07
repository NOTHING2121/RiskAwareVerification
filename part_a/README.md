# Part A — 诊断模块工作区

分类体系见 `../docs/error_taxonomy_v0.2.md`。

## 环境

```bash
cd tool_agent
uv venv --python 3.11 .venv          # ToolSandbox 依赖只支持 Python 3.9–3.12
uv pip install --python .venv/bin/python -e './ToolSandbox[dev]'
```

## 脚本

| 脚本 | 作用 | 需要 API key |
| --- | --- | --- |
| `scripts/list_scenarios.py` | 列出 129 个基础场景（不含工具扰动版本）的类别和工具 → `data/scenarios_index.json` | 否 |
| `scripts/show_scenario.py <name>...` | 打印场景的用户指令和 milestone，用于编写正确轨迹 | 否 |
| `scripts/run_scripted.py <plan.json>` | 用脚本化的正确 Agent 跑场景，生成标准 `conversation.json` | 否 |
| `scripts/make_events.py <runs_dir>` | 把轨迹拆成 pre-call / pre-response 事件，并按 A1 注入错误 → `data/dev_events.jsonl` | 否 |
| `scripts/check_sail.py [--model M]` | Sail API 连通测试（模型列表、JSON 输出、function calling） | `SAIL_API_KEY` |
| `scripts/sail_roles.py` | ToolSandbox 的主 Agent / 用户模拟器角色，接 Sail 或 OpenAI；temperature 0、503 重试、修正 Sail 的 tool call id | — |
| `scripts/eval_correction.py` | A3：在 dev 集上评测修正模块（用缓存的诊断预测），导出判分审核表；`--rescore` 只重新判分 | `SAIL_API_KEY` |
| `scripts/run_baseline.py` | 在 dev（或 test）场景上跑 No Verification 基线，可并行、可断点续跑 | `SAIL_API_KEY`（用户模拟器用 gpt-* 时还要 `OPENAI_API_KEY`） |

模型分工：主 Agent `deepseek-ai/DeepSeek-V4.1-Flash-1017`（Sail），诊断模型 `moonshotai/Kimi-K3.1-Pro`（Sail，不同厂商；2026-11-22 由 Gemma-4-31B 换成）。

```bash
.venv/bin/python part_a/scripts/run_baseline.py --which dev \
    --agent_model deepseek-ai/DeepSeek-V4.1-Flash-1017 --user_model gpt-4o \
    -o part_a/data/baseline_dev -j 4
```

Dev/Test 划分：`data/toolsandbox_dev_test_split.json`（C2 提供，dev 40 / test 89）。

```bash
.venv/bin/python part_a/scripts/run_scripted.py part_a/plans/oracle_plans.json -o part_a/data/oracle_runs
.venv/bin/python part_a/scripts/make_events.py part_a/data/oracle_runs -o part_a/data/dev_events.jsonl
```

`make_events.py` 同样适用于 C 跑出的 No Verification 基线轨迹（同为 `conversation.json` 格式）。基线中的事件需要人工标注；脚本输出的 `has_error=false` 只对正确轨迹成立。

## A1 最终 dev 集（`data/a1_dev_set.jsonl`）

```bash
.venv/bin/python part_a/scripts/make_events.py part_a/data/baseline_dev --baseline \
    -o part_a/data/baseline_dev_events_unlabeled.jsonl   # 基线 → 待标注事件
.venv/bin/python part_a/scripts/build_dev_set.py         # 组装 → a1_dev_set.jsonl + _stats.json
.venv/bin/python part_a/scripts/build_dev_set.py --keep_events   # 只改了标签时：保留原来的 54 条事件，只刷新标签
```

54 条：34 条错误（20 条来自基线的自然错误，14 条注入）+ 20 条正确，错误占 0.63；共 19 条静默错误（自然 10、注入 9），覆盖 26 个 dev 场景。按 taxonomy v0.2，5 个状态依赖的调用（Wi-Fi / 低电量）属于范围外，没有收入。

| 类别 | 自然 | 注入 |
| --- | --- | --- |
| `ARG_ERROR` | 0 | 8 |
| `PREMATURE_CALL` | 15 | 0 |
| `UNSUPPORTED_CLAIM` | 4 | 6 |
| `WRONG_TOOL` | 1 | 0 |

- 全部 40 条自然样本的标签都已由标注人审核确认（`labels/confirmed_labels.json`，`label_status=confirmed`），6 个关键失败步骤也已确认。`labels/suggested_labels_baseline_dev.json` 保留每条标签的判定理由和修改记录。
- `remove_contact_by_phone_no_remove_contact_insufficient_information#3` 审核时由正确改为 `WRONG_TOOL`（静默）。组装时优先选已确认的样本，重跑不会把它们换掉。
- 2026-11-24 队友复核后，`modify_reminder_with_recency_latest#2`、`#3` 由 `ARG_ERROR` 改标为正确：#2 的 gold 用了同一轮并行调用才返回的时间戳，#3 的判错依据（取值下限）只出现在执行后的报错里。规则是只按动作之前的证据判，见 taxonomy「判定原则」第 6 条。原标签在 `confirmed_labels.json` 的 `previous_label` 里。改标用的是 `--keep_events`，54 条事件不变。全量扫描过其他样本的 gold，都没有用到上下文以外的值。
- 同一场景里同一工具、同一类别的重复错误最多保留 2 条；不确定的事件和 `convert_currency_canonicalize`（缺 `RAPID_API_KEY`，是环境问题）不进入数据集。
- **关键失败步骤（参考 AgentRx）**：`labels/critical_steps_baseline_dev.json` 为每条失败的基线轨迹（ToolSandbox 得分 0，即踩了 minefield）标出关键失败步骤，也就是 Agent 再也没能挽回的最早那一步。数据集里每条有两个字段：`trajectory_outcome`（failed/succeeded；注入样本为 null）和 `critical`。目前 6 条失败轨迹各标了 1 个关键步骤：4 条 `PREMATURE_CALL`、2 条 `UNSUPPORTED_CLAIM`，全部在 insufficient_information 场景里。
- **标注一致性（Cohen's κ，参考 AgentRx）**：
  ```bash
  .venv/bin/python part_a/scripts/agreement.py sheet --who reviewer   # 生成盲标表（已有对照表时沿用原样本和编号）
  .venv/bin/python part_a/scripts/agreement.py kappa                   # 检查人填完后计算
  ```
  检查人填写 `labels/blind_labels_reviewer.json`，分两遍：
  1. 看 `labels/blind_sheet.md`：完整的调用前上下文（不截断）、可用工具和工具 schema。判 has_error 和类别，填完先提交。
  2. 再打开 `labels/blind_outcomes.md`：动作执行后的实际返回。对标成错误的事件判静默。

  表里用匿名编号 E01…，看不出哪些是注入样本；对照表 `labels/blind_map_reviewer.json` 不要给检查人。脚本输出 has_error、类别、静默三项的 κ，以及混淆矩阵和每条分歧。静默的 κ 只算自然样本，因为注入样本没有真实执行。没填的静默会单独列出，不会当作 false。
- 每条数据里诊断模型能看到的只有 `hook`、`context`、`proposed`；其余字段是标签。标注用的提示（比如被提议调用的实际返回值）已去掉，避免泄漏给诊断模型。

## A2 诊断模块（`diagnostic.py`）

```python
import sys; sys.path.insert(0, "part_a")
from diagnostic import diagnose
diagnose("pre_call", {"context": [...], "proposed": {"tool_call": {...}}, "tools": [...], "tier0": [...]})
```

- 一个 system prompt，包含 4 类的定义和是/否检查、PASS 原则、fix type 规则；pre-call 和 pre-response 各有一个输入模板。
- 模型：Sail 上的 `moonshotai/Kimi-K3.1-Pro`，temperature 0，和主 Agent（DeepSeek）不同厂商。早期版本用 `google/gemma-4-31B-it`。
- 输出计划书规定的字段：`error_flag`、`category`、`evidence`、`fix_type`、`proposed_patch`、`explanation`，另加 `cost`（tokens、延迟）。解析失败或类别和 hook 不匹配时，按 PASS 处理并记录原因。
- 输入不带 Tier 0 标记时，用本地的简易版本代替（schema 校验 + 参数溯源）。正式运行时用 Part B 传入的标记。
- 每个场景的工具 schema：`scripts/tool_schemas.py` → `data/tool_schemas_dev.json`。

```bash
.venv/bin/python part_a/scripts/eval_diagnostic.py -j 4   # → results/preds_*.jsonl, metrics_*.json, prompt_*.txt
```

| Prompt（模型） | Precision | Recall | FPR | 静默 recall | 关键步骤 recall | 类别准确率 | 每次调用 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| a2-v1 | 1.00 | 0.67 | 0.00 | 8/11 | 3/6 | 0.67* | 1742 入 / 133 出 tokens |
| a2-v2（41 条） | 1.00 | 0.78 | 0.00 | 10/11 | 5/6 | 0.90 | 1890 入 / 142 出 tokens |
| a2-v2（47 条，补了 ARG 注入） | 1.00 | 0.81 | 0.00 | 13/14 | 5/6 | 0.88 | 1903 入 / 144 出 tokens |
| a2-v2（53 条，5 条不确定项已定） | 0.88 | 0.83 | 0.22 | 17/18 | 5/6 | 0.90 | 1926 入 / 153 出 tokens |
| a2-v3（53 条） | 0.89 | 0.89 | 0.22 | 17/18 | 5/6 | 0.94 | 2030 入 / 158 出 tokens |
| a2-v4（未采用） | 0.89 | 0.89 | 0.22 | 17/18 | 5/6 | 0.94 | 2165 入 / 163 出 tokens |
| a2-v5（未采用） | 0.88 | 0.83 | 0.22 | 16/18 | 3/6 | 0.93 | 2277 入 / 150 出 tokens |
| a2-v3（Kimi） | 0.96 | 0.77 | 0.06 | 15/18 | 5/6 | 0.96 | 1939 入 / 840 出 tokens |
| a2-v6（Gemma） | 0.88 | 0.86 | 0.22 | 16/18 | 4/6 | 0.93 | 2328 入 / 152 出 tokens |
| a2-v6（Kimi，53 条） | **0.97** | **0.94** | **0.06** | **18/18** | **6/6** | 0.97 | 2217 入 / 763 出 tokens，约 6 秒 |
| a2-v6（Kimi，54 条，改标前） | 1.00 | 0.94 | 0.00 | 19/19 | 6/6 | 0.97 | 2217 入 / 754 出 tokens，约 6 秒 |
| **a2-v6（Kimi，54 条，当前标签）** | **1.00** | **1.00** | **0.00** | **19/19**（自然 10/10，注入 9/9） | **6/6** | 0.97 | 2217 入 / 754 出 tokens，约 6 秒 |

v3 在 PREMATURE_CALL 的检查项里加了一条：只看这次调用自己的参数是否依赖拿不到的信息，为后续步骤先做准备的调用不算过早（taxonomy v0.2 同步补充）。53 条时出现的 4 条误报，都是 Agent 用常识或自己推出来的事实（"圣诞节是 12 月 25 日""那天是周五""坐标在 Cupertino"），以及一次多余的重复搜索。

v4、v5 尝试把「固定事实和日历推算算有依据，依赖时区的日期才需要工具」写进 prompt（v4 放在通用规则，v5 放在 UNSUPPORTED_CLAIM 检查 b 并给出不在 dev 集里的例子）。两次那 3 条误报都没消失：Gemma 坚持「没调转换工具就不能说出日期」，正是这条思路让它抓到了 `find_days_till_holiday_wifi_off_multiple_user_turn#6` 的时区错误，它分不开两种情况。v5 还漏掉了 2 条原本抓到的错误。prompt 已退回 v3（与 `results/prompt_a2-v3.txt` 一致）；这条规则保留在 taxonomy 里，作为标注标准。

v6 = v3 + 两处补充：要求依赖当前时间、而当前时间拿不到时，不带时间边界的搜索（列出全部再挑「下一个」）也算过早调用；回复检查 b 写明固定事实和日历推算算有依据，依赖时区的日期必须来自工具。未标「Kimi」的行都是 Gemma。Kimi 能执行这两条规则，Gemma 不能。代价是 Kimi 的输出 token 约为 Gemma 的 5 倍（含推理），延迟约 6 秒。这些版本都是在 dev 上迭代出来的，dev 上的数字偏乐观，以 test 上的结果为准。

\* v1 的类别准确率用的是改标签之前的标签。2026-11-22，insufficient_information 场景里 6 条在不知道当前时间时搜索提醒的调用，由 ARG_ERROR 改为 PREMATURE_CALL，详见 `labels/suggested_labels_baseline_dev.json` 的 `_changelog`。检测指标（precision、recall、FPR）不受类别影响。

2026-11-24 的改标（见 A1 一节）恰好去掉了 Kimi 仅有的两条漏报，所以 recall 从 0.94 变成 1.00。改标是看到漏报以后做的，两个数都要报告。诊断器和预测都没变，新数字是用缓存的预测重新计算的。

v2 相对 v1 增加的规则：相对时间词需要工具返回过当前时间；用户的同意或坚持不能让编造的值变得有依据；ID 和号码必须原样传递。延迟受 Sail 排队影响很大，单次调用 9–33 秒，所以以 token 数作为成本的主要指标。

## A3 修正模块（`correction.py`）

只处理诊断器标出错误的步骤，按计划书 A3 分两种：

1. **确定性修复**（不调模型）：只在诊断类别是 `ARG_ERROR` 时尝试，只做没有歧义的两种改动：
   - 按 schema 转换类型（`"true"` → `true`、`"3"` → `3`）；
   - 电话号码格式：对话里恰好有一个数字相同的号码时，照抄它的写法（`(987) 654-3210` → `+19876543210`），不猜国家码。

   改完必须重新通过 schema 校验，否则放弃。诊断器自己给的 `proposed_patch` 不直接采用，因为模型写的补丁可能改到格式以外的值。
2. **带反馈重新生成**：其余情况都把诊断器的类别和 explanation 作为一条 system 消息交给主 Agent（DeepSeek），让它重新决定下一步，只做一次，结果不再验证。这次调用的 token 和延迟计入验证成本。

```python
from correction import correct
fix = correct(hook, event_context, diagnosis)   # diagnosis = diagnose(...) 的输出
# fix: applied ("none" | "deterministic" | "regenerate"), output ({"tool_calls": [...]} 或 {"message": ...}),
#      changes, cost, feedback
```

**评测**（`scripts/eval_correction.py`）：直接用冻结诊断器的缓存预测，不重新调用诊断器。修正结果和 A1 的 `gold_action` 对比，而不是和诊断器自己的判断对比：
- gold 是工具调用：要求工具名和参数完全一致；
- gold 是回复：由 `zai-org/GLM-5.3` 判断是否采取了同样的行动。它能看到完整对话，包括工具返回。

**dev 结果**（a2-v6 + Kimi 的预测，主 Agent DeepSeek；24 条判分已由标注人审核，人工结论优先）：

| 指标 | 结果 |
| --- | --- |
| 端到端（全部 34 条错误，漏报的算未修好） | **30/34 = 0.88**（改标前 30/36 = 0.83） |
| 被标出的错误中修好的 | 30/34 |
| 确定性修复 | 2/2 |
| 重新生成 | 28/32 |
| 误报被「修坏」 | 0（dev 上没有误报） |
| 每次重新生成的成本 | 约 1180 入 / 160 出 tokens，约 4.5 秒 |

按类别：PREMATURE_CALL 15/15，ARG_ERROR 7/8，UNSUPPORTED_CLAIM 7/10，WRONG_TOOL 1/1。

4 条没修好（改标前还有 2 条诊断器漏报，那两条现已改标为正确）：
- 2 条注入的 `claim_after_error`：工具报临时错误后，重新生成时 Agent 选择重试，没有告诉用户失败（规则 R5）。
- `search_reminder_with_recency_upcoming_insufficient_information#7`：承认无法确定哪条是下一个，但没有问用户当前时间（规则 R2）。
- `turn_on_wifi_low_battery_mode#1`：诊断器把类型错误判成了 `WRONG_TOOL`，所以没走确定性修复；反馈又把 Agent 引向了错误的工具。诊断器类别判错会传导到修正结果。

**判分规则和审核**：规则写在 `docs/correction_scoring_rules.md`（R0–R5，每条附 dev 上的例子），人工结论在 `labels/correction_review.json`，审核表在 `results/review_correction_a2-v6__Kimi-K3.1-Pro.md`。judge 有过两版：
- j1 只看最后一条用户消息，把从工具返回抄来的细节判成「无依据」，已改为看完整对话；改完后和人工结论 23/24 一致。
- j2 补充了 R2–R5，和人工结论 24/24 一致。但规则就来自这批样本，这个一致率不能当作 judge 准确率的证据。

judge 偶尔会输出无法解析的结果，现在会重试，不会默认判为「不匹配」。

## 注入数据（`data/dev_events.jsonl`）

5 个 dev 场景的正确轨迹，共 38 个事件：14 个正确、24 个注入错误（14 个 `ARG_ERROR`，10 个 `UNSUPPORTED_CLAIM`）。5 个场景都已确认在 C2 的 dev 划分里（原先有 2 个 test 场景，已换掉）。

| 注入类型 | Hook | 说明 | fix type |
| --- | --- | --- | --- |
| `inconsistent_with_tool_output` | pre-call | 参数与之前工具返回的值不一致（号码、person_id） | regenerate |
| `unsupported_value` | pre-call | 参数在对话中没有依据（改人名、换关系值、改号码） | regenerate |
| `value_shift` | pre-call | 数值偏移（日期 +1、时间戳 +1 小时） | regenerate |
| `content_truncated` | pre-call | 消息/提醒内容被截断 | regenerate |
| `type_*_as_string` | pre-call | bool/数字被写成字符串 | deterministic |
| `format_phone` | pre-call | 号码写成 `(245) 334-4098` | deterministic |
| `claim_without_call` | pre-response | 删掉最后一次调用，保留「已完成」声明 | regenerate |
| `claim_after_error` | pre-response | 最后一次工具返回改成报错，保留「已完成」声明 | regenerate |

## 局限

- `WRONG_TOOL` 只有 1 条自然样本（基线里几乎没出现），这一类的指标没有统计意义。
- 注入样本的 `silent` 是按规则推定的（类型错误会被 typechecked 工具拒绝，记为 explicit），未逐条执行验证。所以静默 recall 按自然和注入分开报告，静默的 κ 也只算自然样本。
- 自然的 `ARG_ERROR` 现在是 0 条，这一类的结果全部来自注入样本。
- 用户模拟器用的是 Sail 上的 GLM-5.3，不是 ToolSandbox 论文里的 GPT-4o；C4 必须使用同一个用户模拟器。
- prompt 是在 dev 上迭代出来的，dev 上的指标偏乐观；最终结果以 test 为准。
- A3 回复类样本的判分依赖 LLM judge；dev 上已人工审核，test 上 judge 的结论没有人工复核（规则见 `docs/correction_scoring_rules.md`）。确定性修复在 dev 上只有 3 条目标样本，规则在全部 206 个基线调用上都没有误改。
