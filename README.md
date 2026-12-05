# Budget-Aware Selective Verification for Reliable Multi-Tool LLM Agents

组项目仓库。在 ToolSandbox 上，让一个工具调用型 LLM Agent 只在被选中的步骤上调用诊断器，在验证预算内尽量拦下错误。

- **Part A**（本仓库目前的主要内容）：错误分类体系、开发标注集、诊断模块、修正模块、诊断评测。
- **Part B**：选择性验证策略（何时验证、Tier 0 规则检查），调用 Part A 的 `diagnose()`。
- **Part C**：基线与实验（No Verification 基线、dev/test 划分、最终对比）。

## 2026-12-04 计划更新：Part A 重做中

- 场景划分改用共享 manifest `part_a/data/scenario_manifest.json`：seed 11768，dev 42 / test 87；Part A 内部 train 28 / held-out dev 14。选场景统一通过 `part_a/scripts/manifest.py`，test 默认拒绝。
- 诊断器改为 LoRA 微调的 Qwen3.5-4B，Kimi 只用来起草训练标注。
- 旧划分下的数据和结果都移到了 `part_a/legacy_v1/`。旧 dev 里有 29 个场景现在属于 test，所以这些数据已经隔离，原因见 `part_a/legacy_v1/README.md`。**下面「当前进度」一节描述的是旧版本。**
- 新 dev 的 No Verification 基线在 `part_a/data/baseline/`，42 个场景全部跑完（10 个复用旧轨迹，32 个是 2026-12-04 新跑的；train 平均 similarity 0.853，held-out 0.917）。拆出的事件在 `part_a/data/baseline_events_unlabeled.jsonl`：train 164 个，held-out 62 个。
- RapidAPI 场景需要在 `.env` 里设置 `RAPID_API_KEY`，并订阅 TrueWay Geocoding、Maps Data、`currency-converter18` 三个 API。实时接口的返回和 2024 年不一样了：`find_address_with_lat_lon` 现在返回 plus code，不再是 Apple Park 的街道地址，所以这个场景的得分有上限，跟 Agent 做得对不对无关。

## 当前进度（2026-11-24，旧版本，见上）

| 项 | 状态 | 说明 |
| --- | --- | --- |
| 错误分类体系 | ✅ v0.2 | 4 类：`PREMATURE_CALL`、`WRONG_TOOL`、`ARG_ERROR`（pre-call）和 `UNSUPPORTED_CLAIM`（pre-response），见 `docs/error_taxonomy_v0.2.md` |
| No Verification 基线（dev） | ✅ | 40 个 dev 场景全部跑完，平均 similarity 0.753，7 条轨迹失败 |
| A1 开发标注集 | ✅ 标注已审核 | 54 条事件：34 条错误（20 条自然、14 条注入）+ 20 条正确，19 条静默错误，覆盖 26 个场景。**全部 40 条自然样本的标签和 6 个关键失败步骤都已由标注人逐条审核确认** |
| A1 第二人一致性（κ） | ⏳ 待队友 | 盲标表已按队友意见改成两遍（先判错误和类别，再看实际返回判静默），需要另一位组员填写，见下文「需要队友做的事」 |
| A2 诊断模块 | ✅ 已冻结 | prompt `a2-v6` + `moonshotai/Kimi-K3.1-Pro`，test 跑完前不再修改 |
| A4 诊断评测（dev） | ✅ | 结果见下表；test 上的结果要等 Part C 的正式运行 |
| A3 修正模块 | ✅ dev 已评测 | 确定性修复 + 带反馈重新生成；端到端修好 30/34 条错误，判分已人工审核，规则见 `docs/correction_scoring_rules.md` |

**A2 在 dev（54 条）上的结果**

| Precision | Recall | 误报率 | 静默错误 recall | 关键步骤 recall | 类别准确率 | 每次调用 |
| --- | --- | --- | --- | --- | --- | --- |
| 1.00 | 1.00（改标前 0.94） | 0.00 | 19/19（自然 10/10，注入 9/9） | 6/6 | 0.97 | 约 2200 入 / 750 出 tokens，约 6 秒 |

- 2026-11-24 队友复核后，`modify_reminder_with_recency_latest#2`、`#3` 由 `ARG_ERROR` 改标为正确。原因是它们的标签用了动作之后才有的信息，规则见 taxonomy「判定原则」第 6 条。这两条正是原来仅有的 2 条漏报，所以 recall 从 0.94 变成 1.00；这是看到漏报后做的修订，两个数都报告。
- prompt 是在 dev 上迭代出来的（v1→v6，历次结果在 `part_a/README.md`），所以 dev 上的数字偏乐观，以 test 为准。
- `WRONG_TOOL` 只有 1 条样本，这一类没有统计意义。

**A3 在 dev 上的结果**（判分已由标注人审核，规则见 `docs/correction_scoring_rules.md`）

| 端到端修好 | 被标出的错误中修好 | 确定性修复 | 重新生成 | 每次重新生成 |
| --- | --- | --- | --- | --- |
| 30/34 = 0.88（改标前 30/36） | 30/34 | 2/2 | 28/32 | 约 1180 入 / 160 出 tokens，约 4.5 秒 |

在线文档：[项目 README](https://claude.ai/artifact/Qtr4eq9sGphZiJQcwqCgx6) · [错误分类体系](https://claude.ai/artifact/WASm55xYjzC73pckFTwDG9) · [A1 开发集说明](https://claude.ai/artifact/7QEijNkaoGGsG6yLQzVMja) · [A3 判分规则](https://claude.ai/artifact/YZtNMmFHyPKEXY4k9DRYkW)（与仓库文件同步，需要访问权限）。

## 模型配置

全部通过 Sail（`https://api.sailresearch.com/v1`，OpenAI 兼容接口）调用，temperature 0。

| 角色 | 模型 |
| --- | --- |
| 主 Agent | `deepseek-ai/DeepSeek-V4.1-Flash-1017` |
| 用户模拟器 | `zai-org/GLM-5.3` |
| 诊断器 | `moonshotai/Kimi-K3.1-Pro`（和主 Agent 不同厂商，计划书要求） |

所有对比实验（C4）必须用同一套配置，尤其是同一个用户模拟器。

## 环境

```bash
cd tool_agent
uv venv --python 3.11 .venv          # ToolSandbox 只支持 Python 3.9–3.12
uv pip install --python .venv/bin/python -e './ToolSandbox[dev]'
export SAIL_API_KEY=...               # 自己的 key，不要写进仓库
.venv/bin/python part_a/scripts/check_sail.py   # 连通测试
```

Sail 的几个坑（`sail_roles.py` 已处理）：不支持 `seed` 参数；tool call id 带 `-`，而 ToolSandbox 会把 id 当 Python 变量名，需要替换；偶尔返回 503，需要重试；排队延迟在 3–30 秒之间波动。

## 项目结构

```
tool_agent/
├── README.md                     ← 本文件
├── ToolSandbox/                  ToolSandbox 源码（Apple，基准环境），以 editable 方式安装
├── papers/                       参考论文：ToolSandbox、ToolCritic、AgentRx
├── docs/
│   ├── error_taxonomy_v0.2.md    错误分类体系：定义、检查项、判定边界、标注规范
│   ├── A1_dev_set_report.md      A1 开发集说明
│   ├── correction_scoring_rules.md  A3 判分规则：怎样才算修好（R0–R5）
│   └── paper_summary_*.md        论文笔记
└── part_a/
    ├── README.md                 Part A 详细说明：脚本用法、A1 构成、A2 历次结果
    ├── diagnostic.py             ★ A2 诊断模块，对外接口 diagnose()（已冻结）
    ├── correction.py             ★ A3 修正模块，对外接口 correct()
    ├── scripts/
    │   ├── sail_roles.py         ToolSandbox 的主 Agent / 用户模拟器角色（接 Sail）
    │   ├── run_baseline.py       跑 No Verification 基线（可并行、可断点续跑）
    │   ├── run_scripted.py       用脚本化的正确 Agent 跑场景（注入数据的来源）
    │   ├── make_events.py        轨迹 → pre-call / pre-response 事件；生成注入错误
    │   ├── build_dev_set.py      组装 A1 开发集
    │   ├── eval_diagnostic.py    A4：在 dev 集上评测诊断器
    │   ├── eval_correction.py    A3：在 dev 集上评测修正模块
    │   ├── agreement.py          盲标表生成 + Cohen's κ
    │   ├── export_review.py      导出人工审核清单
    │   ├── tool_schemas.py       导出每个场景 Agent 可见的工具 schema
    │   ├── list_scenarios.py / show_scenario.py   浏览场景
    │   └── check_sail.py         Sail 连通测试
    ├── plans/oracle_plans.json   5 个 dev 场景的正确轨迹脚本
    ├── data/
    │   ├── toolsandbox_dev_test_split.json   dev 40 / test 89（C2 提供）
    │   ├── baseline_dev/                     dev 基线轨迹（conversation.json）+ summary.json
    │   ├── baseline_dev_events_unlabeled.jsonl   基线拆出的 206 个事件
    │   ├── oracle_runs/ , dev_events.jsonl   正确轨迹及注入错误
    │   ├── a1_dev_set.jsonl                  ★ A1 开发集（54 条）+ _stats.json
    │   └── tool_schemas_dev.json
    ├── labels/
    │   ├── confirmed_labels.json             ★ 审核确认后的标签（组装时优先）
    │   ├── suggested_labels_baseline_dev.json   每条标签的判定理由和修改记录
    │   ├── critical_steps_baseline_dev.json  失败轨迹的关键失败步骤
    │   ├── correction_review.json            A3 判分的人工审核结论
    │   ├── blind_sheet.md / blind_outcomes.md   盲标表：第一遍（调用前证据）/ 第二遍（实际返回）
    │   ├── blind_labels_reviewer.json        第二标注人的答题卡
    │   ├── blind_map_reviewer.json           盲标编号对照表（不要给第二标注人看）
    │   └── review_correct.md/.json           正确样本审核清单
    └── results/                  每个 prompt 版本 × 模型的预测、指标和 prompt 快照
```

## 给 Part B：怎么调用诊断器

```python
import sys; sys.path.insert(0, "part_a")
from diagnostic import diagnose

out = diagnose("pre_call", {            # 或 "pre_response"
    "context": [...],                   # 到当前为止的 OpenAI 格式消息（含工具返回）
    "proposed": {"tool_call": {"name": ..., "arguments": {...}}},   # pre_response 时为 {"message": "..."}
    "tools": [...],                     # Agent 可见的工具 schema（OpenAI tools 格式）
    "tier0": [...],                     # 可选：Part B 的 Tier 0 标记；不传时用本地简易版
})
# out: error_flag, category, evidence, fix_type, proposed_patch, explanation,
#      cost{input_tokens, output_tokens, latency_ms, calls}, model, prompt_version
```

- 诊断器只回答「这一步有没有错」，不决定要不要验证，那是 Part B 的工作。
- 解析失败或输出的类别与 hook 不匹配时，按 PASS 处理并在 `raw.notes` 里记录原因。
- 诊断器标出错误后，调用 `correction.correct(hook, event_context, out)` 得到替换这一步的输出（确定性修复或重新生成一次），不要自己应用 `proposed_patch`。返回值里的 `cost` 要计入验证成本。

## 需要队友做的事

1. **第二人盲标（κ）**：答案都填在 `part_a/labels/blind_labels_reviewer.json`，分两遍做：
   - 第一遍只看 `part_a/labels/blind_sheet.md`（完整的调用前上下文和工具 schema），填 has_error 和类别，然后提交；
   - 第二遍打开 `part_a/labels/blind_outcomes.md`（执行后的实际返回），给标成错误的事件填 silent。

   最后运行 `.venv/bin/python part_a/scripts/agreement.py kappa`。不要打开对照表和其他标签文件。
2. **Part B**：确定 Tier 0 标记传给 `diagnose()` 的格式（目前用本地简易版代替），以及 pre-response hook 的触发条件。
3. **Part C**：
   - `convert_currency_canonicalize` 需要 `RAPID_API_KEY`，目前已排除；
   - test 场景请用同一套模型配置跑；
   - 诊断器每次调用约 750 个输出 token（Kimi 会先推理），这会计入验证成本。

## 规则约定

- **test 集在 prompt 冻结前一律不看**。所有调试和迭代只在 dev 上做。
- 修改分类规则时，同步更新 `docs/error_taxonomy_v0.2.md` 和诊断 prompt；改了 prompt 必须升版本号，并在 dev 上重跑 `eval_diagnostic.py`。
- 改标签写进 `labels/confirmed_labels.json`，再重跑 `build_dev_set.py`，不要直接改 `a1_dev_set.jsonl`。
