# Part B 选择性验证

当前实验按仓库根目录的 [Part B 实验计划](../experiment_plan_partB.md) 执行。线上诊断使用 Qwen3.5-4B 的 `q1-lora-v1` 和 Part A 的 `q1` 提示词。旧的 `b-v1` 权重、阈值及 Kimi 配 `a2-v6` 的后端已废弃。两个起点核对脚本读取 [隔离配置](legacy_v1/risk_config.json)。Kimi 配 `q1` 只用于计划中的对照。

## 开发集实验

开发集的选中数、误报、成本和在线验收结果见 [dev 实验报告](results/dev_report.md)。交给 Part C 的源码、参数、证据门槛及结果指纹见 [冻结清单](results/freeze.json)。

从仓库根目录运行，使用安装了项目固定版本 ToolSandbox 的 Python 3.11。在线工具另需 OpenAI SDK、Modal 客户端以及计划指定的 Sail、RapidAPI、Modal 凭据。Qwen 默认调用私有 Modal RPC，也可以将 `QWEN_BASE_URL` 设为提供同一 adapter 的 OpenAI 兼容服务的 `/v1` 地址。

| 阶段 | 入口 | 产物 |
| --- | --- | --- |
| T0 | `scripts/bv1_on_new_dev.py`、`scripts/bv2_candidate.py` | 起点复核和样本内方向性复核 |
| T1 | `python -m unittest discover part_b/tests` | 特征、历史状态、顺序执行和修正写回测试 |
| T2 | `python part_b/scripts/fit_dev.py` | `config/risk_candidate.json` 和 `results/T2.json` |
| T3 | `python part_b/scripts/probe_events.py` | 事件清单、触发次数和 `results/probe_review.jsonl` 人工确认表 |
| T4 | `scripts/run_policy.py --policy none --config part_b/config/risk_candidate.json --scenarios add_contact_with_name_and_phone_number get_cellular -o part_b/data/t4`，随后运行 `scripts/check_parity.py part_b/data/t4/none_0` | 线上与重建的事件、上下文、schema 对照 |
| T5、T6 | `scripts/offline_verdicts.py qwen`、`scripts/offline_verdicts.py kimi` | 分模型逐事件判定，按完整提示词、模型及解码参数的哈希复用 |
| T7 | `scripts/run_policy.py --policy none --config part_b/config/risk_candidate.json -o part_b/data/t7`，将策略换成 `always` 再运行 | 42 个 dev 场景的事件、修正、计费及场景得分，汇总入口 `scripts/summarize_t7.py` |
| T8 | `scripts/calibrate_history.py` | 按策略可见的历史拟合阈值，保存冻结配置与 200 个种子的实际验证率 |
| T9 | `scripts/compare_arms.py` | 七臂按数据片、扰动样本、探针分别回放及判定 |
| T10 | `scripts/acceptance.py` | 五个 dev 场景，每个选择决策可按种子重建 |

T2 以手工档位为起点。在每个留出模板组之外，用训练族拟合工具先验和两个候选 M6 档位（0、1），按三档总选中数择优，同分取 1。场景去重统计“至少选中该场景的一次错误”的概率，再除以期望送检次数。同一场景跨主 Agent 合并。

T3 的原始记录只保留了顺序动作和返回值。重建使用确定性的调用 ID；原始并行批次边界及随调用附带的文本无法恢复。人工复核员可以从确认表的事件 ID 在同目录的 `probe_events.jsonl` 查看动作前上下文。`human_confirmed` 填 true 或 false，必要时校正类别。只有确认的错误计入检出条件。

T8 会复用 `results/qwen/t8_supplement.jsonl`。T9 从 `results/repair_costs.json` 读取自然 dev 的逐输入修正用量，对缺失记录按 T7 同一 hook 的实测平均 token 数估算。复算已存结果可直接运行标定和回放脚本。需要启动在线 Qwen 时，在当前 Modal workspace 中部署 `modal deploy part_b/modal_q1.py`，完成后可用 `modal app stop risk-aware-part-b-q1` 停止该服务。

## Part C 交接

在线 runner 的默认配置路径为 `part_b/config/risk_config.json`，由 T8 生成。T2 候选在 T7 之前通过 `--config part_b/config/risk_candidate.json` 显式指定。Part C 的 test 共 87 个场景。T12 须等待冻结清单提交，以及 Part C 的独立盲标和 Part A 对错误的复核。全量标签覆盖、正确事件抽查和 87/58 双口径见实验计划 §9、§11。

以下线上命令供 Part C 在提交冻结清单后独立执行。每次重复分别指定输出目录。选择器使用冻结的 `b-v2`，送检后使用 Qwen。正式策略为 none、always、random 和 adaptive，后两者的预算为 0.10、0.25、0.50。风险分把关已做功能验收，C1 的证据不足。

```bash
python part_b/scripts/run_policy.py --which test --allow_test --policy none -o part_c/data/rep1 -j 4
python part_b/scripts/run_policy.py --which test --allow_test --policy adaptive --budget 0.25 -o part_c/data/rep1 -j 4
```

独立事件标签完成后，Part C 可在自己持有的日志上运行下列命令。每个 `--runs` 参数是一次独立重复的 none 目录，按传入顺序编号为字符串 `1`、`2`、`3`。

```bash
python part_b/scripts/test_selection.py --runs RUN_1/none_0 RUN_2/none_0 RUN_3/none_0 \
  --roster roster.json --labels reviewed_labels.jsonl --output h3.json
```

`roster.json` 提供 `scenarios` 和 `old_dev_overlap` 两个 ID 列表。盲标文件逐事件提供 `run`、`scenario`、`event_id`、`input_hash`、`has_error`、`borderline` 和 `reviewed`。正确标签的随机抽查使用 `random_audit` 和 `initial_has_error` 记录抽查及改标情况。Part C 在给标注人发放材料时去除风险分、Tier 0、选择结果和执行后信息。H3 在固定 none 轨迹上只评选择器，历史中的已验证次数为零。含诊断反馈的策略使用 T9 的逐臂回放。
