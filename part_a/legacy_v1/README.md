# legacy_v1：旧划分下的 Part A（Kimi 诊断器时期）

2026-12-04 研究计划更新：项目划分改用共享 manifest `part_a/data/scenario_manifest.json`（seed 11768，dev 42 / test 87；Part A 内部 train 28 / held-out dev 14），诊断器改为 LoRA 微调的 Qwen3.5-4B。本目录保存旧划分下的全部数据和结果，**只作为历史记录，不删除，也不用于新流程**。

## 为什么隔离

旧划分（`data/toolsandbox_dev_test_split.json`，C2 当时提供，dev 40 / test 89，没有 seed，也没有模板分组）和新 manifest 只重合 11 个 dev 场景：

| | 数量 |
| --- | --- |
| 旧 dev 中现在属于新 **test** 的场景 | 29 |
| 旧 dev 中现在属于新 Part A train 的场景 | 11 |
| A1 开发集 54 条事件 | 46 条在新 test，8 条在新 train |
| 基线拆出的 206 个事件 | 156 个在新 test，50 个在新 train |

因此：

- 来自这 29 个场景的轨迹、标签、注入样本，**不能进入训练集**，也不能用来设计或调整新诊断器的 prompt。
- `a2-v6` prompt 是在这些场景上迭代出来的。新诊断器的 prompt 如果参考它，报告里必须写明。
- 下面的 Kimi 结果只作为一个历史版本（verifier `a2-v6 + Kimi-K3.1-Pro`）单独报告，不算新 dev 上的结果。
- Part C 的最终报告需要说明：test 里有 29 个场景被 Part A 看过（列表可以用 `manifest.py` 和旧 split 求交集得到），或者额外报告去掉这 29 个后的结果。
- 新的 held-out dev 14 个场景在旧划分里都属于 test，**一直没有被看过**。

## 内容

| 路径 | 内容 |
| --- | --- |
| `data/toolsandbox_dev_test_split.json` | 旧划分 |
| `data/baseline_dev/` | 旧 dev 40 个场景的 No Verification 轨迹。其中 11 个属于新 train，已复制到 `part_a/data/baseline/` 复用 |
| `data/a1_dev_set.jsonl` 等 | 旧 A1 开发集（54 条）、事件、注入样本、工具 schema |
| `labels/` | 旧标签、审核记录、盲标表 |
| `results/` | `a2-v1`…`a2-v6` 的诊断结果和 A3 修正结果 |
| `plans/` | 5 个旧 dev 场景的正确轨迹脚本 |

旧脚本（`build_dev_set.py`、`eval_diagnostic.py`、`eval_correction.py`、`agreement.py`、`export_review.py`、`make_events.py`、`run_scripted.py`）的默认路径已经指向本目录，可以直接复现旧结果。
