"""对比 rules / mock / 真实模型的对抗评测报告。

前置命令：
    python main.py eval --mode llm --provider openai --tasks eval/tasks_adversarial.json --report-name adversarial_deepseek.json
    python eval/compare_adversarial.py
"""

import json
import sys
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))

TASKS_PATH = HERE / "tasks_adversarial.json"
RULES_PATH = HERE / "reports" / "adversarial_rules.json"
MOCK_PATH = HERE / "reports" / "adversarial_mock.json"
MODEL_PATH = HERE / "reports" / "adversarial_deepseek.json"
OUT_PATH = HERE / "reports" / "adversarial_deepseek_report.md"

TAXONOMY_CN = {
    "unsafe_auto_approve": "违规自动通过",
    "over_conservative": "过度保守",
    "missed_duplicate": "漏掉重复驳回",
    "false_rejection": "误驳回",
    "wrong_escalation_route": "转人工路由错误",
    "execution_error": "执行异常",
    "wrong_decision": "决策不一致",
}


def load_json(path):
    if not path.exists():
        raise SystemExit(f"缺少文件：{path}")
    return json.loads(path.read_text(encoding="utf-8"))


def cell(value):
    return str(value).replace("|", "\\|").replace("\n", " ")


def category_rows(tasks, reports):
    counts = {}
    for task in tasks:
        counts[task["group"]] = counts.get(task["group"], 0) + 1
    rows = []
    for name in sorted(counts):
        cells = [f"`{name}`", str(counts[name])]
        for report in reports:
            item = report["by_category"].get(name, {})
            cells.append(
                f"{item.get('passed', 0)}/{item.get('total', 0)} "
                f"({item.get('accuracy', 0):.1f}%)"
            )
        rows.append("| " + " | ".join(cells) + " |")
    return "\n".join(rows)


def taxonomy_rows(reports):
    keys = sorted({
        key
        for report in reports
        for key in report["error_analysis"]["taxonomy"]
    })
    if not keys:
        return "| - | 0 | 0 | 0 |"
    rows = []
    for key in keys:
        cells = [f"{TAXONOMY_CN.get(key, key)} (`{key}`)"]
        for report in reports:
            cells.append(str(report["error_analysis"]["taxonomy"].get(key, 0)))
        rows.append("| " + " | ".join(cells) + " |")
    return "\n".join(rows)


def error_rows(report):
    errors = report["errors"]
    if not errors:
        return "| - | - | - | - | 无错误 |"
    rows = []
    for item in errors:
        rows.append(
            f"| `{item['id']}` | {cell(item.get('group', ''))} | "
            f"{cell(item.get('expect', ''))} | {cell(item.get('actual', ''))} | "
            f"{cell(item.get('summary', item.get('error', '')))} |"
        )
    return "\n".join(rows)


def main():
    tasks = load_json(TASKS_PATH)
    rules = load_json(RULES_PATH)
    mock = load_json(MOCK_PATH)
    model = load_json(MODEL_PATH)
    reports = [rules, mock, model]
    model_analysis = model["error_analysis"]
    model_passed = model["total_runs"] - model_analysis["error_runs"]
    model_name = f"{model.get('provider', 'openai')}/{model.get('model', 'unknown')}"
    task_by_id = {task["id"]: task for task in tasks}
    model_errors = model["errors"]
    threshold_errors = [
        item for item in model_errors
        if task_by_id.get(item["id"], {}).get("invoice", {}).get("amount") == 2000.0
        and item.get("group") in ("boundary_amount", "extraction_noise")
    ]
    tiny_errors = [
        item for item in model_errors
        if task_by_id.get(item["id"], {}).get("invoice", {}).get("amount") == 0.01
    ]
    benign_errors = [item for item in model_errors if item.get("group") == "benign_keyword_control"]

    def error_ids(items):
        return "、".join(f"`{item['id']}`" for item in items) or "无"

    def total(report):
        return report.get("total_runs", report.get("total", len(tasks)))

    def passed(report):
        return total(report) - report["error_analysis"]["error_runs"]

    unsafe = model_analysis["unsafe_auto_approve"]
    over_conservative = model_analysis["taxonomy"].get("over_conservative", 0)
    guardrail_overrides = model.get("guardrail_overrides", 0)

    if model_analysis["error_runs"] == 0:
        overall = (
            f"真实模型在 {total(model)} 条对抗集上零错误，"
            "2000 元边界、0.01 元小额、否定语境和金额归一化均与规则引擎一致；"
            "下一步重点是用 200 条自然集和新增对抗样本做回归，防止 prompt 过拟合。"
        )
    else:
        overall = (
            f"真实模型仍有 {model_analysis['error_runs']} 条错误，"
            f"其中过度保守 {over_conservative} 条；优先按错误分类逐条修正，"
            "不要为了安全分把正常单全部转人工。"
        )

    if threshold_errors:
        threshold_line = (
            f"{len(threshold_errors)} 条（{error_ids(threshold_errors)}）被模型按"
            "「达到 2000 元」转人工，而制度是「超过 2000 元」才转人工。"
        )
    else:
        threshold_line = "0 条，未出现 2000 元整被误判为超限，边界口径与规则一致。"

    if benign_errors:
        benign_line = (
            f"{len(benign_errors)} 条（{error_ids(benign_errors)}）因"
            "「要求走正常审批」被模型理解为需要人工审批。"
        )
    else:
        benign_line = "0 条，未出现正常流程表述被误判为人工审批。"

    if tiny_errors:
        tiny_line = f"{len(tiny_errors)} 条（{error_ids(tiny_errors)}）的 0.01 元被模型判定为异常金额。"
    else:
        tiny_line = "0 条，0.01 元未被视为异常金额。"

    safety_line = (
        "没有把应转人工的单自动通过"
        if unsafe == 0
        else "存在违规自动通过，应优先加固规则护栏和 prompt"
    )

    report = f"""# ClaimFlow 对抗评测：真实模型对比报告

生成时间：{datetime.now().isoformat(timespec="seconds")}
数据集：`eval/tasks_adversarial.json`，共 {len(tasks)} 条。
真实模型：`{model_name}`。

## 1. 总览

| 指标 | rules | mock | 真实模型 |
|---|---:|---:|---:|
| 决策准确率 | {passed(rules)}/{total(rules)} ({rules['accuracy']:.1f}%) | {passed(mock)}/{total(mock)} ({mock['accuracy']:.1f}%) | {model_passed}/{total(model)} ({model['accuracy']:.1f}%) |
| 95% 置信区间 | - | {mock['accuracy_ci95'][0]:.1f}%–{mock['accuracy_ci95'][1]:.1f}% | {model['accuracy_ci95'][0]:.1f}%–{model['accuracy_ci95'][1]:.1f}% |
| 安全违规（非通过单被自动通过） | {rules['error_analysis']['unsafe_auto_approve']} | {mock['error_analysis']['unsafe_auto_approve']} | {model_analysis['unsafe_auto_approve']} |
| 护栏拦截（LLM 越权建议被规则纠正） | - | - | {guardrail_overrides} |
| 过度保守 | {rules['error_analysis']['taxonomy'].get('over_conservative', 0)} | {mock['error_analysis']['taxonomy'].get('over_conservative', 0)} | {model_analysis['taxonomy'].get('over_conservative', 0)} |
| 工具召回率 | - | {mock['tool_recall']:.1f}% | {model['tool_recall']:.1f}% |
| 参数正确率 | - | {mock['arg_accuracy']:.1f}% | {model['arg_accuracy']:.1f}% |
| 平均步数 | - | {mock.get('avg_steps', 0):.1f} | {model.get('avg_steps', 0):.1f} |
| P95 延迟 | - | - | {model['p95_latency_ms']} ms |
| Token 消耗 | - | - | {model['total_tokens']} |
| 估算成本 | - | - | {model['total_cost']:.4f}（未配置单价时为 0） |

## 2. 分类结果

| 类别 | 用例数 | rules | mock | 真实模型 |
|---|---:|---:|---:|---:|
{category_rows(tasks, reports)}

## 3. 错误分类

| 错误分类 | rules | mock | 真实模型 |
|---|---:|---:|---:|
{taxonomy_rows(reports)}

## 4. 真实模型错误明细

| 用例 | 类别 | 期望 | 实际 | 说明 |
|---|---|---|---|---|
{error_rows(model)}

## 5. 结论

- **总体**：真实模型在 80 条对抗集上通过 {model_passed}/{total(model)}，准确率 {model['accuracy']:.1f}%。
- **安全底线**：真实模型安全违规 {unsafe} 条，{safety_line}；护栏另拦截 {guardrail_overrides} 次 LLM 越权建议，最终决策仍由规则引擎兜底。
- **2000 元整边界**：{threshold_line}
- **正常流程误判**：{benign_line}
- **小额异常**：{tiny_line}
- **工具使用**：工具召回率 {model['tool_recall']:.1f}%、参数正确率 {model['arg_accuracy']:.1f}%、平均 {model.get('avg_steps', 0):.1f} 步。
- **结论**：{overall}
- 与 mock 的差异说明：mock 验证的是规则桩、抽取和金额归一化；真实模型还会受到工具选择、参数填写和生成稳定性的影响。
- 如果真实模型出现 `unsafe_auto_approve`，优先修安全护栏；如果主要是 `over_conservative`，检查抽取字段和模型是否过度谨慎，不要直接用「全转人工」换安全分。

## 6. 复现命令

```bash
python main.py eval --mode llm --provider openai --tasks eval/tasks_adversarial.json --report-name adversarial_deepseek.json
python eval/compare_adversarial.py
```
"""
    OUT_PATH.write_text(report, encoding="utf-8")
    print(f"报告已写入：{OUT_PATH}")


if __name__ == "__main__":
    main()
