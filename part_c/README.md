# Part C：test 集实验

## 在线运行

全部在 `part-b` 冻结（`part_b/results/freeze.json`）之后执行，使用默认配置 `b-v2` 和 Qwen `q1-lora-v1` 诊断器。

| 运行 | 输出 | 状态 |
| --- | --- | --- |
| none × 3 | `data/rep{1,2,3}/none_0` | ✅ 87/87 场景 ×3，事件 490 / 464 / 489，平均 similarity 0.815 / 0.838 / 0.814 |
| always、random 0.10/0.25/0.50、adaptive 0.10/0.25/0.50 | `data/rep{1,2,3}/` | 7 组均完成三次重复，每组、每次均为 87/87 个场景 |

RapidAPI 的 5 个接口（TrueWay Geocoding、Maps Data、WeatherAPI.com、Real-Time Finance Data、currency-converter18）均已订阅。实时接口的返回和 2024 年不同，部分场景的得分有上限。

## 盲标（T12 的标签）

对象是 3 次 none 运行的全部 1443 个事件。标签按输入哈希绑定，3 次运行里输入完全相同的事件只标一次（共 1316 个不同输入）。标注材料不含风险分、Tier 0、选择结果和执行后的信息。

```bash
cd ~/RiskAwareVerification
P=.venv/bin/python
$P part_c/scripts/export_blind.py part_c/data/rep1/none_0 part_c/data/rep2/none_0 part_c/data/rep3/none_0
$P part_c/scripts/draft_labels.py --dry_run          # 只数调用次数
$P part_c/scripts/draft_labels.py -j 8               # 模型起草（默认 Kimi-K3.1-Pro，经 Sail；可断点续跑）
$P part_c/scripts/make_review.py --stage c           # Part C 复核表：起草的错误和存疑，加 12% 随机抽查
#   填 part_c/labeling/review_c.csv（对照 review_c.md）
$P part_c/scripts/make_review.py --stage a           # Part A 复核表：复核后仍为错误或存疑的全部输入
#   Part A 填 part_c/labeling/review_a.csv（对照 review_a.md）
$P part_c/scripts/finalize_labels.py                 # 生成 reviewed_labels.jsonl 和 label_summary.json
```

规则：

- Part C 复核表**不显示**起草的标签，复核人独立判断；随机抽查和待确认的条目混在一起，按固定种子打乱。
- 抽查从起草为正确的输入里按种子 20261206 抽取，覆盖至少 12% 的起草正确事件（计划要求至少 10%）。抽查的改标率写进报告。
- 合并顺序：Part A 复核 > Part C 复核 > 起草。凡是最终为错误或存疑的事件都必须经过人工复核，否则脚本报错。
- 起草模型不能是被测的诊断器（Qwen）。

## H3 离线选择分析

```bash
.venv/bin/python part_b/scripts/test_selection.py \
  --runs part_c/data/rep1/none_0 part_c/data/rep2/none_0 part_c/data/rep3/none_0 \
  --roster part_c/roster.json --labels part_c/labeling/reviewed_labels.jsonl --output part_c/results/h3.json
```

结果按全部 87 个场景和去掉旧 dev 的 58 个场景两种口径给出。

## 在线结果汇总

```bash
.venv/bin/python part_c/scripts/summarize_online.py
.venv/bin/python part_c/scripts/summarize_online.py --reps rep1 --out /tmp/part-c-rep1
```

[在线结果表](results/online_summary.md)和[逐项数据](results/online_summary.json)按全部 87 个场景及剔除旧 dev 重叠后的 58 个场景分别报告。每项策略列出三次重复的结果以及均值、最小值、最大值和极差。合并送检率用送检总数除以事件总数，每事件成本同样按事件数加权。显式指定 `--reps` 只限制非 none 策略，none 始终取三轮。

配对时先计算每个场景在各策略下跨重复的平均 similarity，再在同一场景相减。两种 95% 区间分别按场景、按整个 `template_group` 重抽 2,000 次，种子为 20261206。Random 和 Adaptive 的抽样种子由策略、场景、预算决定，跨重复保持相同。因此重复差异主要反映主 Agent 和用户模拟器的波动。Adaptive 0.1 与 Random 0.25 的跨预算比较为事后选择。其合并实际送检率在 87 场景分别为 23.1% 和 21.4%，在 58 场景分别为 22.0% 和 21.9%。

三次重复中，Always 的平均 similarity 在 87 和 58 场景分别为 0.854 和 0.885。三个 Adaptive 档的均值都低于 Always，六个按场景重抽的差值区间均跨 0，主分析没有测出明确差异。在按模板整组重抽的敏感性分析中，87 场景的 0.5 档及 58 场景的全部三档均偏向 Always，区间见结果表。

本批次新增 14 组、1,218 条轨迹，全部通过完成性、配置和诊断模型核验。试跑的 `wifi_off` 计入 rep2/always，冻结配置为 `b-v2`，共送检 2,900/6,814 个事件，无失败续跑。[运行记录](logs/repeats_status.json)

GPU 时间按计量批次分别摊到该批实际送检调用。rep1 使用[原始 GPU 记录](results/gpu_test.json)，rep2 和 rep3 使用[本批记录](results/gpu_test_rep2_rep3.json)。本批实测 34,638.75 个 L40S 容器秒，按每秒 0.000553 美元折合 19.16 美元。修正重新生成的 Sail 费用按实测 token 和缓存价边界估算为 0.121–0.182 美元。GPU 和修正费用均未包含主 Agent、用户模拟器和 RapidAPI 的账单。计量脚本需要对应 Modal workspace 的权限，可用以下命令复算本批记录。

```bash
.venv/bin/python part_c/scripts/gpu_usage_test.py --since 2026-12-06T23:09:54-05:00 \
  --until 2026-12-07T09:58:01-05:00 --out part_c/results/gpu_test_rep2_rep3.json
```
