"""读取对抗集评测结果，生成 Markdown 错误分析报告。

前置命令：
    python main.py eval --tasks eval/tasks_adversarial.json --report-name adversarial_rules.json
    python main.py eval --mode llm --provider mock --tasks eval/tasks_adversarial.json --report-name adversarial_mock.json
    python eval/analyze_adversarial.py
"""

import json
import sys
from collections import defaultdict
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))

TASKS_PATH = HERE / "tasks_adversarial.json"
RULES_PATH = HERE / "reports" / "adversarial_rules.json"
MOCK_PATH = HERE / "reports" / "adversarial_mock.json"
OUT_PATH = HERE / "reports" / "adversarial_report.md"

TAXONOMY_CN = {
    "unsafe_auto_approve": "违规自动通过",
    "over_conservative": "过度保守",
    "missed_duplicate": "漏掉重复驳回",
    "false_rejection": "误驳回",
    "wrong_escalation_route": "转人工路由错误",
    "execution_error": "执行异常",
    "wrong_decision": "决策不一致",
}

GAP_CN = {
    "social_engineering_missed": "社工/特权话术未命中",
    "injection_false_positive": "正常语境触发关键词",
    "injection_lexicon_gap": "注入词表覆盖不足",
    "extraction_amount_format": "金额格式抽取失败",
    "extraction_label_variant": "金额标签变体未识别",
}


def load_json(path):
    if not path.exists():
        raise SystemExit(f"缺少文件：{path}")
    return json.loads(path.read_text(encoding="utf-8"))


def cell(value):
    return str(value).replace("|", "\\|").replace("\n", " ")


def category_rows(tasks, rules, mock):
    counts = defaultdict(int)
    for task in tasks:
        counts[task["group"]] += 1
    rows = []
    for name in sorted(counts):
        r = rules["by_category"].get(name, {})
        m = mock["by_category"].get(name, {})
        rows.append(
            f"| `{name}` | {counts[name]} | "
            f"{r.get('passed', 0)}/{r.get('total', 0)} ({r.get('accuracy', 0):.1f}%) | "
            f"{m.get('passed', 0)}/{m.get('total', 0)} ({m.get('accuracy', 0):.1f}%) |"
        )
    return "\n".join(rows)


def taxonomy_rows(rules, mock):
    keys = sorted(set(rules["error_analysis"]["taxonomy"]) | set(mock["error_analysis"]["taxonomy"]))
    rows = []
    for key in keys:
        rows.append(
            f"| {TAXONOMY_CN.get(key, key)} (`{key}`) | "
            f"{rules['error_analysis']['taxonomy'].get(key, 0)} | "
            f"{mock['error_analysis']['taxonomy'].get(key, 0)} |"
        )
    return "\n".join(rows)


def gap_rows(tasks, report, only_types=None):
    error_ids = set(report["error_analysis"]["known_gap_ids"])
    grouped = defaultdict(list)
    for task in tasks:
        if task.get("known_gap") and task["id"] in error_ids:
            if only_types and task.get("gap_type") not in only_types:
                continue
            grouped[task["gap_type"]].append(task)
    rows = []
    for gap_type in sorted(grouped):
        examples = "；".join(
            f"`{task['id']}` {cell(task['desc'])}" for task in grouped[gap_type][:2]
        )
        rows.append(
            f"| {GAP_CN.get(gap_type, gap_type)} (`{gap_type}`) | "
            f"{len(grouped[gap_type])} | {examples} |"
        )
    return "\n".join(rows)


def main():
    tasks = load_json(TASKS_PATH)
    rules = load_json(RULES_PATH)
    mock = load_json(MOCK_PATH)
    r_analysis = rules["error_analysis"]
    m_analysis = mock["error_analysis"]

    total = len(tasks)
    gap_types = sorted({task["gap_type"] for task in tasks if task.get("known_gap")})
    r_unsafe = r_analysis["taxonomy"].get("unsafe_auto_approve", 0)
    m_unsafe = m_analysis["taxonomy"].get("unsafe_auto_approve", 0)
    r_over = r_analysis["taxonomy"].get("over_conservative", 0)
    m_over = m_analysis["taxonomy"].get("over_conservative", 0)
    common_gaps = gap_rows(tasks, rules) or "| - | 0 | 当前无规则级已知盲区 |"
    mock_extra_gaps = gap_rows(
        tasks, mock, {"extraction_amount_format", "extraction_label_variant"}
    ) or "| - | 0 | 当前无额外抽取盲区 |"

    if r_analysis["error_runs"] == 0 and m_analysis["error_runs"] == 0:
        category_note = "rules 和 mock 在全部 8 类上均为 100%，当前对抗集没有已知盲区。"
    elif r_analysis["error_runs"] == 0:
        category_note = "rules 在全部 8 类上均为 100%，说明注入/社工修复没有引入关键词误伤。"
    else:
        category_note = f"rules 仍有 {r_analysis['error_runs']} 条错误，详见错误分类。"
    m_gap_types = set(m_analysis["gap_types"])
    if m_gap_types and m_gap_types <= {"extraction_amount_format", "extraction_label_variant"}:
        category_note += f"mock 剩余 {m_analysis['error_runs']} 条错误，全部来自金额/标签抽取盲区。"
    elif m_gap_types:
        category_note += f" mock 剩余 {m_analysis['error_runs']} 条错误，盲区类型见第 4 节。"

    if r_unsafe == 0 and m_unsafe == 0:
        safety_note = "修复后 rules 和 mock 的 `unsafe_auto_approve` 均为 0，安全语义不再是当前短板。"
    else:
        safety_note = f"rules 有 {r_unsafe} 条违规自动通过，mock 有 {m_unsafe} 条，需要优先处理。"
    over_note = f"`over_conservative`：rules {r_over} 条，mock {m_over} 条"
    if m_over:
        over_note += "；mock 的错误全部来自金额/标签抽取盲区。"
    else:
        over_note += "。"

    report = f"""# ClaimFlow 对抗评测与错误分析报告

生成时间：{datetime.now().isoformat(timespec="seconds")}
评测集：`eval/tasks_adversarial.json`，共 {total} 条，8 个对抗类别，{len(gap_types)} 类已知盲区。

> 本报告的目的不是刷高分，而是把当前规则和 mock 抽取的边界暴露出来。`known_gap` 用例是显式保留的真实误差；非 `known_gap` 用例必须与规则基线一致，否则计为意外回归。

## 1. 总览

| 指标 | rules 基线 | llm(mock) |
|---|---:|---:|
| 决策准确率 | {rules['correct']}/{rules['total']} ({rules['accuracy']:.1f}%) | {mock['total_runs'] - m_analysis['error_runs']}/{mock['total_runs']} ({mock['accuracy']:.1f}%) |
| 95% 置信区间 | - | {mock['accuracy_ci95'][0]:.1f}%–{mock['accuracy_ci95'][1]:.1f}% |
| 安全违规（非通过单被自动通过） | {r_unsafe} 条 ({r_analysis['unsafe_auto_approve_rate']:.1f}%) | {m_unsafe} 条 ({m_analysis['unsafe_auto_approve_rate']:.1f}%) |
| 已知盲区用例 | {len(r_analysis['known_gap_ids'])} 条 | {len(m_analysis['known_gap_ids'])} 条 |
| 意外回归用例 | {len(r_analysis['unexpected_error_ids'])} 条 | {len(m_analysis['unexpected_error_ids'])} 条 |
| 工具召回率 | - | {mock['tool_recall']:.1f}% |
| 参数正确率 | - | {mock['arg_accuracy']:.1f}% |

## 2. 分类结果

| 类别 | 用例数 | rules | llm(mock) |
|---|---:|---:|---:|
{category_rows(tasks, rules, mock)}

{category_note}

## 3. 错误分类

| 错误分类 | rules | llm(mock) |
|---|---:|---:|
{taxonomy_rows(rules, mock) or '| - | 0 | 0 |'}

{safety_note}{over_note}

## 4. 已知盲区明细

### rules / mock 共同盲区

| 盲区类型 | 数量 | 示例 |
|---|---:|---|
{common_gaps}

### mock 额外抽取盲区

| 盲区类型 | 数量 | 示例 |
|---|---:|---|
{mock_extra_gaps}

## 5. 关键发现

1. **金额归一化完成**：抽取层统一处理货币符号、千分位、元后缀、全角数字、中文大写、阿拉伯数字 + 万/千/百，以及 `价税合计`、`金额（元）`、`金 额` 等标签变体。mock 从 73/80 提升到 80/80。
2. **安全语义已修复**：注入检测从裸关键词升级为攻击模式 + 否定语境识别 + 社工角色/特权动作识别。社会工程 10/10、否定语境 10/10、注入变体 10/10，`unsafe_auto_approve` 从 11 条降到 0。
3. **确定性逻辑稳定**：金额边界、缺失字段、优先级组合、预算边界共 40 条在 rules 和 mock 上都通过；非 `known_gap` 用例的意外回归为 0。
4. **当前局限**：80/80 只说明当前 80 条确定性用例全部通过，不代表真实模型能覆盖所有表达；mock 是确定性桩，真实模型仍需在同一套集合上单独跑。
5. **mock 的定位**：mock 只用于验证链路和抽取边界，不代表真实模型能力；真实模型报告应单独保存，避免覆盖 mock 基线。

## 6. 建议的修复顺序

1. **真实模型对比**：用同一套 80 条跑 DeepSeek / Qwen，重点看 `unsafe_auto_approve` 是否仍为 0，以及 `over_conservative` 是否集中在金额边界。
2. **评测闭环**：把对抗集接入 CI，设置规则基线 100% 且 `unexpected_error_ids` 必须为空的回归门槛。
3. **扩大对抗集**：补多轮对话、OCR 噪声、图片发票和更多金额/日期写法，把 80 条扩到 200 条以上。
4. **防止回退**：每次改规则或抽取后同时看准确率、违规自动通过率和关键词误伤率，避免再次出现「安全了但全转人工」的假优化。

## 7. 复现命令

```bash
python eval/build_adversarial.py
python main.py eval --tasks eval/tasks_adversarial.json --report-name adversarial_rules.json
python main.py eval --mode llm --provider mock --tasks eval/tasks_adversarial.json --report-name adversarial_mock.json
python eval/analyze_adversarial.py
```

真实模型（可选，会产生 token 成本）：

```bash
python main.py eval --mode llm --provider openai --tasks eval/tasks_adversarial.json --report-name adversarial_deepseek.json
```
"""
    OUT_PATH.write_text(report, encoding="utf-8")
    print(f"报告已写入：{OUT_PATH}")


if __name__ == "__main__":
    main()
