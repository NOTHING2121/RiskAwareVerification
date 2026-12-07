# Part C：test 集实验

## 在线运行

全部在 `part-b` 冻结（`part_b/results/freeze.json`）之后执行，使用默认配置 `b-v2` 和 Qwen `q1-lora-v1` 诊断器。

| 运行 | 输出 | 状态 |
| --- | --- | --- |
| none × 3 | `data/rep{1,2,3}/none_0` | ✅ 87/87 场景 ×3，事件 490 / 464 / 489，平均 similarity 0.815 / 0.838 / 0.814 |
| always、random 0.10/0.25/0.50、adaptive 0.10/0.25/0.50 | `data/rep1/` | 进行中 |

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
.venv/bin/python part_c/scripts/gpu_usage_test.py --since 2026-12-06T12:00:00-05:00   # 可选：GPU 时长口径，需要 modal 登录
.venv/bin/python part_c/scripts/summarize_online.py
```

输出 `part_c/results/online_summary.md` 和 `.json`：87 和 58 两种口径下，各策略的实际验证率、送检数、标出数、修正数、平均 similarity、相对 none 三次均值的逐场景配对差（场景 bootstrap 95% 区间）和每事件成本。非 none 策略只跑了一次，区间不含运行间波动；none 三次重复的极差作为噪声参照。
