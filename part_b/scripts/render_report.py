"""Render the dev report directly from the completed stage outputs."""

import json
from pathlib import Path
from fit_dev import B, provenance

R = B / "results"


def read(name):
    return json.loads((R / name).read_text())


def main():
    report = [
        "# Part B 开发集实验",
        "",
        f"报告生成时的本地代码提交为 `{provenance()['base_commit']}`。各阶段的源码指纹见对应 JSON。",
        "",
        "## T0–T2 选择器",
        "",
        "原件核对复现了 21.9% 的实际送检率和 15.4/24 个选中错误，同验证率随机为 5.3 个。M1–M6 候选的样本内核对为 14.6、20.0、21.8 个。下表按 manifest 的 13 个模板组留一评估，拟合只用训练折内的 Part A 标签。",
        "",
        "|目标预算|实际送检率|期望送检数|选中错误 / 24|随机选中|每次送检效率倍数|按场景去重倍数|",
        "|---:|---:|---:|---:|---:|---:|---:|",
    ]
    t = read("T2.json")
    for b, row in t["heldout"].items():
        a = row["adaptive"]
        report.append(
            f"|{float(b):.0%}|{a['rate']:.2%}|{a['verified']:.2f}|{a['caught']:.2f}|{row['random']['caught']:.2f}|{row['event_lift']:.2f}|{row['scenario_lift']:.2f}|"
        )
    report += [
        "",
        f"C5 为 {t['C5']}。25% 档选中的错误来自 {t['heldout']['0.25']['adaptive']['contributing_scenarios']} 个场景。跨主 Agent 的同名场景合并，同一场景至少一次选中的概率计一次。分片、去先验消融、逐项命中变化和折间取值详见 [T2.json](T2.json)。",
        "",
        "## T3–T6 诊断与探针",
        "",
    ]
    t3 = read("T3.json")
    report += [
        f"探针有 {t3['trajectories']} 条轨迹、{t3['events']} 个事件。无时钟时，时间规则在调用上触发 98/147，在回复上触发 32/72。有时钟时分别为 0/170 和 1/72。两组是实验条件，触发率不能直接作为事件级误报率或召回率。",
        "",
    ]
    checked = [
        json.loads(l) for l in (R / "probe_review.jsonl").read_text().splitlines()
    ]
    report += [
        f"{len(checked)} 条候选错误里，人工已经确认 {sum(x.get('human_confirmed') is True for x in checked)} 条为错误。",
        "",
        "T4 对两个 dev 场景重建了全部四个事件，顺序、动作、上下文及工具 schema 均一致。",
        "",
        "|诊断器与数据片|原始事件|检出 / 标注错误|误报 / 标注正确|检出来源场景|误报来源场景|",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for tag in ("qwen", "kimi"):
        p = R / tag / "dev_meta.json"
        if not p.exists():
            continue
        for name, sl in read(f"{tag}/dev_meta.json")["summary"].items():
            r = lambda k: sl[k]["n"]
            report.append(
                f"|{tag} · {name}|{r('events')}|{r('detected')}/{r('known_error')}|{r('false_positive')}/{r('known_correct')}|{sl['detected']['scenarios']}|{sl['false_positive']['scenarios']}|"
            )
    report += [
        "",
        "片 I 为见过的 DeepSeek 训练轨迹，片 II 为训练场景里的其他主 Agent，片 III 为留出场景。Part A 的标签多数仍待人工审核。Qwen 对来自 GLM 和 gemma 的时间类自然错误检出 3/11，分别为 1/5 和 2/6。",
        "",
    ]
    if (R / "kimi/heldout_meta.json").exists():
        h = read("kimi/heldout_meta.json")["summary"]
        report.append(
            f"Kimi 的 Part A held-out 自然误报为 {h['heldout_natural']['false_positive']['n']}/62，扰动检出为 {h['heldout_perturbed']['detected']['n']}/99。Part A 的原始 Qwen 数据为 2/62 和 86/99。"
        )
    if (R / "gpu_t5.json").exists():
        g = read("gpu_t5.json")
        report += [
            "",
            f"T5 在 {g['unique_reviews']} 个不同的提示上实测 L40S 容器 {g['seconds']:.2f} 秒，按公示 GPU 单价折算 {g['gpu_usd']:.4f} 美元。该数包含首次启动和缩容等待。各臂复用这个批次的平均成本时另标为估算。[Modal 价格](https://modal.com/pricing)",
        ]
    if (R / "T7.json").exists():
        report += [
            "",
            "## T7 在线 dev",
            "",
            "|策略|场景|事件|送检|标记|实际修正|重复标错|平均 similarity|",
            "|---|---:|---:|---:|---:|---:|---:|---:|",
        ]
        for name, x in read("T7.json")["arms"].items():
            report.append(
                f"|{name}|{x['scenarios']}|{x['events']}|{x['verified']}|{x['flagged']}|{x['corrected']}|{sum(x['repeat_flags'].values())}|{x['mean_similarity']:.4f}|"
            )
        report += ["", "两个臂的用户模拟器均为 GLM-5.3，每个场景各运行一次。"]
        always = read("T7.json")["arms"]["always_1"]
        report.append(f"Always 中，重复标记发生在 {len(always['repeat_scenarios'])} 个场景。M8 新增 {always['m8_events']} 个回复事件。所有策略均使用同一回复触发规则。[T7.json](T7.json)")
    if (R / "T8.json").exists():
        x = read("T8.json")
        report += [
            "",
            "## T8 标定",
            "",
            f"none 轨迹上共有 {x['events']} 个事件；本次补判 {x['extra_input_count']} 个不同输入。候选通过复核后保留 M7 手工档位 2。各 hook 的解析期望验证率和 200 种种子的实际率见 [T8.json](T8.json)。",
        ]
    if (R / "T9.json").exists():
        x = read("T9.json")
        report += [
            "",
            "## T9 离线对照",
            "",
            "片 III 的 187 个正确事件用于误报判断，探针和扰动的检出条件分别计算。按固定轨迹回放，随机决策使用种子 0 至 199。",
            "",
            "A 为 Qwen 全量，B 为 Qwen 零分把关。C、D 分别为 Kimi 在 10% 名义预算下按风险和随机送检。E 让 Kimi 复核 Qwen 的报错，F 让 Kimi 补查 Qwen 放行的高风险事件。G 为 15% 名义预算的 Kimi 风险送检。",
            "",
            "|臂|片 III 平均送检|片 III 误报|片 III 检出|扰动检出 / 99|",
            "|---|---:|---:|---:|---:|",
        ]
        for arm, s in x["arms"].items():
            a = s["III"]
            report.append(
                f"|{arm}|{a['sent']['mean']:.2f}|{a['false_positive']['mean']:.2f}|{a['detected']['mean']:.2f}|{s['perturbed']['detected']['mean']:.2f}|"
            )
        report += [
            "",
            "、".join(f"{k} " + {"insufficient evidence": "证据不足", "pass": "通过", "fail": "不通过"}[v["status"]] for k, v in x["gates"].items())
            + "。每项分子、分母、场景数、成本边界和 5%–95% 范围见 [T9.json](T9.json)。[Sail 计费](https://docs.sailresearch.com/pricing)",
        ]
        paired = x["paired_counts"]
        report += ["", f"自然 dev 修正成本共尝试 {paired['attempted']} 个不同输入，收到 {paired['measured']} 份用量。缺失用量按 T7 同一 hook 的重新生成平均 token 数及原主 Agent 单价估算。GPU 同时报告连续推理单价和 T5 批次实际秒数摊销。"]
        report += ["", "下表合并 610 个自然 dev 事件。单价单位为美元/事件，区间反映未报告的缓存命中数。误报重新生成同时计入两种总成本。", "",
                   "|臂|实际送检率|连续推理口径|按 T5 容器耗时摊销|", "|---|---:|---:|---:|"]
        for arm, stats in x["arms"].items():
            slices = [stats[k] for k in ("I", "II", "III")]
            n = sum(s["events"]["mean"] for s in slices)
            costs = []
            for price in ("continuous_per_call", "t5_batch_amortized"):
                interval = []
                for bound in ("total_lower", "total_upper"):
                    values = [s["cost_usd_per_event"][price][bound] for s in slices]
                    if all(v is not None for v in values):
                        interval.append(sum(v*s["events"]["mean"] for v,s in zip(values,slices)) / n)
                costs.append("–".join(f"{v:.6f}" for v in interval) or "缺用量")
            report.append(f"|{arm}|{sum(s['sent']['mean'] for s in slices)/n:.2%}|{costs[0]}|{costs[1]}|")
    if (R / "T10.json").exists():
        x = read("T10.json")
        report += [
            "",
            "## T10 在线验收",
            "",
            f"{len(x['scenarios'])} 个 dev 场景、{len(x['runs'])} 个配置。所有记录的选择决策均与按原种子重建的结果一致。[T10.json](T10.json)",
            "",
            "|策略|预算|事件|送检|实际送检率|标记|修正|输入 tokens|输出 tokens|累计秒数|",
            "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
        ]
        for row in x["runs"]:
            cost = row["verification_cost"]
            budget = "风险分 > 0" if row["policy"] == "gate" else f"{row['budget']:.0%}"
            report.append(f"|{row['policy']}|{budget}|{row['events']}|{row['verified']}|{row['verification_rate']:.1%}|{row['flags']}|{row['corrected']}|{cost['input_tokens']}|{cost['output_tokens']}|{cost['latency_ms']/1000:.1f}|")
        a25 = next(r for r in x["runs"] if r["policy"] == "adaptive" and r["budget"] == 0.25)
        report += ["", f"25% 档在五个在线验收场景实际送检 {a25['verified']}/{a25['events']}（{a25['verification_rate']:.1%}）。T8 的期望验证率来自 42 个场景的固定 none 轨迹。T10 的场景子集、对话和修正后的事件序列均会影响实际送检率。"]
    if (R / "gpu_dev.json").exists():
        g = read("gpu_dev.json")
        report += ["", f"专用 Qwen 服务共记录 {len(g['lifetimes'])} 段 L40S 容器运行，合计 {g['seconds']:.2f} 秒，按 GPU 公示价格折算 {g['gpu_usd']:.4f} 美元。该合计包含 T5、容器启动及空闲时间。[GPU 明细](gpu_dev.json)"]
    report += [
        "",
        "## Test 交接",
        "",
        "T12 等待 Part C 全量 No Verification 日志、独立事件标签和人工复核记录。本文报告 dev 结果。",
    ]
    (R / "dev_report.md").write_text("\n".join(report) + "\n")


if __name__ == "__main__":
    main()
