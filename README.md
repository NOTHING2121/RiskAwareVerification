# Budget-Aware Selective Verification for Reliable Multi-Tool LLM Agents

组项目仓库。在 ToolSandbox 上，让一个工具调用型 LLM Agent 只在被选中的步骤上调用诊断器，在验证预算内尽量拦下错误。

- **Part A**（本仓库目前的主要内容）：错误分类体系、开发标注集、诊断模块、修正模块、诊断评测。
- **Part B**：选择性验证策略（何时验证、Tier 0 规则检查），调用 Part A 的 `diagnose()`。
- **Part C**：基线与实验（No Verification 基线、dev/test 划分、最终对比）。

## 当前进度（2026-12-05，计划 v2：Part A 重做）

计划书更新后 Part A 按新要求重做：诊断器改成 LoRA 微调的 `Qwen/Qwen3.5-4B`，只训练一次，关闭推理模式。它只在 pre-call 和 pre-response 两个时点检查，类别仍是 4 类：`PREMATURE_CALL`、`WRONG_TOOL`、`ARG_ERROR`、`UNSUPPORTED_CLAIM`。

| 项 | 状态 | 说明 |
| --- | --- | --- |
| 场景划分 | ✅ | 使用共享 manifest `part_a/data/scenario_manifest.json`（seed 11768），dev 42 / test 87；Part A 内部再分为 train 28 / held-out dev 14。选场景统一通过 `part_a/scripts/manifest.py`，默认拒绝读取 test |
| No Verification 基线（dev） | ✅ | `part_a/data/baseline/`，42 个场景，主 Agent DeepSeek，用户模拟器 GLM-5.3。平均 similarity 0.874（train 0.853，held-out 0.917），共 226 个事件（train 164，held-out 62） |
| A1 held-out 标注 | ✅ | `part_a/labels/heldout_dev_labels.json`：62 个事件**全部正确**，其中 7 个是环境报错，3 个存疑 |
| A1 train 标注 | ✅ 待复核 | `part_a/labels/train_labels.json`：164 个事件中 6 个错误（4 个 `PREMATURE_CALL`、2 个 `UNSUPPORTED_CLAIM`，都和拿不到当前时间有关），5 个存疑 |
| 跨模型对比 | ✅ 标签未审 | `part_a/data/baseline_xmodel/`：gemma-4-31B-it、GLM-5.3-Flash 跑同样 42 个场景 |
| 重要发现 | ✅ | 拿不到当前时间时，三个模型都会出错，见 `docs/finding_missing_current_time.md`；探针实验在 `part_a/probes/`，只做机制分析，不进训练 |
| A2 训练数据 | ✅ | `part_a/finetune/data/`：自然样本 + 只改动一处、历史不变的扰动样本 + 看起来可疑但其实正确的样本，共 376 条，只用 DeepSeek 的轨迹 |
| A2 LoRA 训练 | ✅ `q1-lora-v1` | 在 Modal 上用 L40S 训练，r=16，3 轮；adapter 已公开在 Hugging Face [`yuntianbi/qwen3.5-4b-diag-lora-q1`](https://huggingface.co/yuntianbi/qwen3.5-4b-diag-lora-q1)，Modal 存储卷 `qwen-diagnostic` 的 `adapters/q1-lora-v1` 里也有一份 |
| A4 base 与 LoRA 对比 | ✅ | 见下表 |
| 冻结 | ⏳ 待组内确认 | 建议直接冻结 `q1-lora-v1`，不针对 held-out 结果再训 |
| A3 修正模块 | ⏳ | 需要按新约束（确定性修复 + 重新生成一次）检查 `correction.py` |

**A4：base 与 LoRA 的对比**

两者在同一个 vLLM 服务、同一套 prompt `q1` 下评测，temperature 0，关闭推理，评的是同一批 held-out 事件：

| 指标 | Qwen3.5-4B base | `q1-lora-v1` |
| --- | --- | --- |
| 自然事件误报率（62 个都是正确事件） | 32/62 = 0.516 | **2/62 = 0.032** |
| 其中环境报错事件被误报 | 1/7 | 0/7 |
| 扰动样本 recall | 95/99 = 0.96 | 86/99 = 0.869 |
| ├ `ARG_ERROR` | 52/52 | 52/52 |
| ├ `WRONG_TOOL` | 13/15 | 14/15 |
| └ `UNSUPPORTED_CLAIM` | 30/32 | 20/32 |
| 静默错误 recall | 39/42 | 29/42 |
| 检出的错误中类别判对 | 88/95 | 79/86 |
| 无效 JSON（单独统计，按 PASS 处理） | 12 | 0 |
| 每次检查 | 约 1165 输入 / 136 输出 tokens，2.65 秒 | 约 1165 输入 / 70 输出 tokens，1.77 秒 |

局限：
- held-out 上没有自然错误，所以 recall 全部来自扰动样本，单独报告。
- 扰动样本和训练数据出自同一个生成器，recall 偏乐观。
- 至少 3 条扰动样本的标签本身有问题：只改了大小写的名字、问句、合理的工具替换。
- held-out 里没有缺时钟的场景，`PREMATURE_CALL` 没有评测。
- 最弱的是在回复末尾追加没做过的动作（`extra_action`），只检出 2/8。
- 详细结果见 `part_a/finetune/runs/`（`eval_*.json`、`preds_*.jsonl`，以及训练日志）。

其他说明：
- 旧划分下的数据和结果都移到了 `part_a/legacy_v1/`。旧 dev 里有 29 个场景现在属于 test，因此隔离，原因见 `part_a/legacy_v1/README.md`。`a2-v6` prompt 不再使用。
- RapidAPI 场景要在 `.env` 里设置 `RAPID_API_KEY`，并订阅 TrueWay Geocoding、Maps Data、`currency-converter18` 三个 API。实时接口的返回和 2024 年不一样了：`find_address_with_lat_lon` 现在返回 plus code，所以这个场景的得分有上限，和 Agent 做得对不对无关。

## 旧版本进度（2026-11-24，旧划分，仅供参考）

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

除诊断器外，全部通过 Sail（`https://api.sailresearch.com/v1`，OpenAI 兼容接口）调用，temperature 0。

| 角色 | 模型 |
| --- | --- |
| 主 Agent | `deepseek-ai/DeepSeek-V4.1-Flash-1017` |
| 用户模拟器 | `zai-org/GLM-5.3` |
| 诊断器（计划 v2） | `Qwen/Qwen3.5-4B` + LoRA `q1-lora-v1`，在 Modal 上用 vLLM 部署（`part_a/finetune/modal_serve.py`），不走 Sail |
| 诊断器（旧版） | `moonshotai/Kimi-K3.1-Pro`，只用于 `legacy_v1` |
| 跨模型对比 | `google/gemma-4-31B-it`、`zai-org/GLM-5.3-Flash` |

所有对比实验（C4）必须用同一套配置，尤其是同一个用户模拟器。

## 环境

```bash
cd tool_agent
uv venv --python 3.11 .venv          # ToolSandbox 只支持 Python 3.9–3.12
uv pip install --python .venv/bin/python -e './ToolSandbox[dev]'
export SAIL_API_KEY=...               # 自己的 key，不要写进仓库
.venv/bin/python part_a/scripts/check_sail.py   # 连通测试
```

微调和部署用单独的 venv：`uv venv .venv-modal && uv pip install --python .venv-modal/bin/python modal`，然后运行 `.venv-modal/bin/modal setup`。

```bash
.venv/bin/python part_a/finetune/build_sft_data.py                          # 生成训练集和 held-out 评测集
.venv-modal/bin/modal run part_a/finetune/modal_train.py --run-name q1-lora-v1   # L40S 训练
DIAG_LORAS=q1-lora-v1 .venv-modal/bin/modal deploy part_a/finetune/modal_serve.py # 部署（接口没有鉴权，用完要停）
.venv/bin/python part_a/finetune/eval_qwen.py --url <URL> --model q1-lora-v1 --tag lora_q1v1
.venv-modal/bin/modal app stop qwen-diagnostic-serve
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
│   ├── finding_missing_current_time.md  ★ 发现：拿不到当前时间时模型的错误
│   └── paper_summary_*.md        论文笔记
└── part_a/
    ├── README.md                 Part A 详细说明：脚本用法、A1 构成、A2 历次结果
    ├── diagnostic.py             旧版 A2 诊断模块（Kimi + a2-v6）；计划 v2 下会改成调用 Qwen LoRA
    ├── finetune/                 ★ 计划 v2 的诊断器
    │   ├── prompt_q1.py          诊断 prompt q1、输出 JSON 格式和解析
    │   ├── perturb.py            只改一处、历史不变的扰动生成器
    │   ├── build_sft_data.py     组装训练集、held-out 自然集和扰动集
    │   ├── modal_train.py / modal_serve.py   Modal 训练 / vLLM 部署
    │   ├── eval_qwen.py          A4 评测
    │   ├── data/                 train.jsonl、heldout_*.jsonl、stats.json
    │   └── runs/                 评测结果、逐条预测、训练日志
    ├── probes/                   缺当前时间的探针实验（mock 工具，不进训练）
    ├── legacy_v1/                旧划分下的数据、标签、plans、results（隔离，含旧盲标表）
    ├── correction.py             ★ A3 修正模块，对外接口 correct()
    ├── scripts/
    │   ├── sail_roles.py         ToolSandbox 的主 Agent / 用户模拟器角色（接 Sail）
    │   ├── manifest.py           读取共享 manifest，选 train / heldout_dev / dev（test 默认拒绝）
    │   ├── render_transcripts.py 把轨迹渲染成带事件编号的审核文本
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
    ├── data/
    │   ├── scenario_manifest.json            ★ 共享场景划分（dev 42 / test 87）
    │   ├── baseline/                         新 dev 基线轨迹 + summary.json
    │   ├── baseline_events_unlabeled.jsonl   基线拆出的 226 个事件
    │   ├── baseline_xmodel/                  gemma / GLM-Flash 对比轨迹
    │   └── tool_schemas_dev.json
    └── labels/
        ├── heldout_dev_labels.json / train_labels.json   ★ 计划 v2 标签
        └── heldout_dev_transcripts.txt / train_transcripts.txt   带事件编号的审核文本
```

## 给 Part B：怎么调用诊断器

> 下面是旧版接口（Kimi）。计划 v2 冻结后，`diagnose()` 会改成调用 Modal 上的 Qwen LoRA，输入输出格式不变，届时再更新。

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

> 计划 v2 待办：复核 train 的 6 个错误和存疑样本；确认是否冻结 `q1-lora-v1`；Part B 确定 pre-response 的触发条件（目前没有工具调用就直接回复的事实声明不会被检查）；是否把主 Agent 换成自然错误更多的模型。下面的 1–3 是旧版待办，盲标文件现在在 `part_a/legacy_v1/labels/`。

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
