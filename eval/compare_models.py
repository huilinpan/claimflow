"""跨模型评测：同一 prompt、同一数据集，跑多个 OpenAI 兼容模型并生成对比报告。

模型配置放在 eval/models.json，API Key 通过环境变量读取，不写入仓库。
"""

import argparse
import json
import math
import os
import random
import re
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from claimflow import evaluate, storage


def _slug(text):
    value = re.sub(r"[^0-9a-zA-Z]+", "_", str(text)).strip("_").lower()
    return value or "model"


def _load_config(path):
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if not data.get("models") or not data.get("tasksets"):
        raise SystemExit("配置文件需要同时包含 models 和 tasksets")
    return data


def _selected(items, names):
    if not names:
        return items
    wanted = {item.strip() for item in names.split(",") if item.strip()}
    return [item for item in items if item.get("name") in wanted]


def _report_name(prefix, model, taskset):
    return f"{prefix}_{_slug(model['name'])}_{taskset['name']}.json"


def _dataset_sha(taskset):
    path = Path(taskset["path"])
    if not path.is_absolute():
        path = storage.ROOT / path
    return evaluate._sha256_file(path) if path.exists() else ""


def _reusable(report, taskset, model, repeat):
    versions = report.get("versions") or {}
    dataset = versions.get("dataset") or {}
    prompt = versions.get("prompt") or {}
    return (
        dataset.get("sha256") == _dataset_sha(taskset)
        and prompt.get("sha256") == evaluate._prompt_meta()["sha256"]
        and report.get("repeat") == repeat
        and report.get("temperature") == float(model.get("temperature", 0))
        and report.get("model") == model["model"]
    )


def _llm_config(model, api_key):
    return {
        "base_url": model.get("base_url"),
        "api_key": api_key,
        "temperature": model.get("temperature", 0),
        "input_price": model.get("input_price_per_1k"),
        "output_price": model.get("output_price_per_1k"),
    }


def _run_one(model, taskset, repeat, prefix, reuse):
    env_name = model.get("api_key_env", "LLM_API_KEY")
    api_key = os.getenv(env_name)
    report_path = storage.ROOT / "eval" / "reports" / _report_name(prefix, model, taskset)

    if reuse and report_path.exists():
        report = json.loads(report_path.read_text(encoding="utf-8"))
        if _reusable(report, taskset, model, repeat):
            print(f"[reuse] {model['name']} / {taskset['name']}：{report_path.name}")
            return report, None
        print(f"[rerun] {model['name']} / {taskset['name']}：prompt 或数据集已变化")

    if not api_key:
        return None, f"缺少环境变量 {env_name}"

    print(f"[run] {model['name']} / {taskset['name']}：model={model['model']}")
    report = evaluate.run_eval(
        mode="llm",
        provider=model.get("provider", "openai"),
        model=model["model"],
        repeat=repeat,
        tasks_path=taskset["path"],
        report_name=_report_name(prefix, model, taskset),
        llm_config=_llm_config(model, api_key),
        verbose=False,
    )
    if report is None:
        return None, "初始化失败"
    return report, None


def _ci(report):
    ci = report.get("accuracy_ci95") or ["-", "-"]
    return f"{ci[0]}–{ci[1]}"


def _over_conservative(report):
    taxonomy = (report.get("error_analysis") or {}).get("taxonomy") or {}
    return taxonomy.get("over_conservative", 0)


def _unsafe(report):
    analysis = report.get("error_analysis") or {}
    return analysis.get("unsafe_auto_approve", report.get("security_violations", 0))


def _summary_rows(reports):
    lines = [
        "| 模型 | 准确率 | 95% CI | pass^k | 工具召回 | 参数正确 | 平均步数 | P95 | tokens | 成本 | 安全违规 | 过度保守 |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for model, report in reports:
        lines.append(
            f"| {model['name']} | {report['accuracy']}% | {_ci(report)} | "
            f"{report.get('pass_k', '-')}% | {report.get('tool_recall', '-')}% | "
            f"{report.get('arg_accuracy', '-')}% | {report.get('avg_steps', '-')} | "
            f"{report.get('p95_latency_ms', '-')} ms | {report.get('total_tokens', 0)} | "
            f"{report.get('total_cost', 0):.4f} | {_unsafe(report)} | {_over_conservative(report)} |"
        )
    return "\n".join(lines)


def _category_rows(reports):
    categories = sorted({
        category
        for _, report in reports
        for category in (report.get("by_group") or {})
    })
    header = "| 类别 | " + " | ".join(model["name"] for model, _ in reports) + " |"
    divider = "|---|" + "---:|" * len(reports)
    lines = [header, divider]
    for category in categories:
        row = [f"| {category} |"]
        for _, report in reports:
            stats = (report.get("by_group") or {}).get(category)
            if stats:
                row.append(f"{stats['passed']}/{stats['total']} ({stats['accuracy']}%) |")
            else:
                row.append("- |")
        lines.append(" ".join(row))
    return "\n".join(lines)


def _taxonomy_rows(reports):
    keys = sorted({
        key
        for _, report in reports
        for key in ((report.get("error_analysis") or {}).get("taxonomy") or {})
    })
    if not keys:
        return "无错误。"
    header = "| 错误分类 | " + " | ".join(model["name"] for model, _ in reports) + " |"
    divider = "|---|" + "---:|" * len(reports)
    lines = [header, divider]
    for key in keys:
        row = [f"| {key} |"]
        for _, report in reports:
            value = ((report.get("error_analysis") or {}).get("taxonomy") or {}).get(key, 0)
            row.append(f"{value} |")
        lines.append(" ".join(row))
    return "\n".join(lines)


def _case_map(report):
    return {case["id"]: case for case in (report.get("case_results") or [])}


def _strict_pass(case):
    return bool(case.get("pass_all"))


def _mcnemar_exact(only_a, only_b):
    """配对 McNemar 精确检验，返回双侧 p 值。"""
    total = only_a + only_b
    if total == 0:
        return 1.0
    tail = sum(math.comb(total, i) for i in range(min(only_a, only_b) + 1)) / (2 ** total)
    return min(1.0, 2 * tail)


def _bootstrap_diff(a_values, b_values, iterations=5000):
    """配对 bootstrap：返回准确率差值的 95% 置信区间（百分点）。"""
    if not a_values:
        return 0.0, 0.0
    rng = random.Random(20261122)
    diffs = []
    size = len(a_values)
    for _ in range(iterations):
        total = 0
        for _ in range(size):
            index = rng.randrange(size)
            total += a_values[index] - b_values[index]
        diffs.append(total / size)
    diffs.sort()
    low = diffs[int(0.025 * (len(diffs) - 1))] * 100
    high = diffs[int(0.975 * (len(diffs) - 1))] * 100
    return low, high


def _significance(reports):
    if len(reports) < 2:
        return "只有一个模型，无法做配对显著性检验。", []

    baseline_model, baseline_report = reports[0]
    baseline_cases = _case_map(baseline_report)
    lines = [
        "| 对比 | A 严格通过 | B 严格通过 | 差值 | 95% CI | McNemar p | 结论 |",
        "|---|---:|---:|---:|---:|---:|---|",
    ]
    details = []
    for model, report in reports[1:]:
        cases = _case_map(report)
        ids = sorted(set(baseline_cases) & set(cases))
        if not ids:
            lines.append(f"| {baseline_model['name']} vs {model['name']} | - | - | - | - | - | 无共同用例 |")
            continue
        a_values = [1 if _strict_pass(baseline_cases[case_id]) else 0 for case_id in ids]
        b_values = [1 if _strict_pass(cases[case_id]) else 0 for case_id in ids]
        a_pass = sum(a_values)
        b_pass = sum(b_values)
        only_a = sum(1 for a, b in zip(a_values, b_values) if a and not b)
        only_b = sum(1 for a, b in zip(a_values, b_values) if b and not a)
        diff = (a_pass - b_pass) / len(ids) * 100
        low, high = _bootstrap_diff(a_values, b_values)
        p_value = _mcnemar_exact(only_a, only_b)
        if a_pass == len(ids) and b_pass == len(ids):
            conclusion = "无显著差异（双方天花板）"
        elif p_value < 0.05:
            conclusion = "差异显著"
        else:
            conclusion = "无显著差异"
        lines.append(
            f"| {baseline_model['name']} vs {model['name']} | {a_pass}/{len(ids)} | "
            f"{b_pass}/{len(ids)} | {diff:+.1f} pp | {low:+.1f} ~ {high:+.1f} pp | "
            f"{p_value:.4f} | {conclusion} |"
        )
        details.append({
            "baseline": baseline_model["name"],
            "compare": model["name"],
            "cases": len(ids),
            "baseline_strict_pass": a_pass,
            "compare_strict_pass": b_pass,
            "only_baseline": only_a,
            "only_compare": only_b,
            "diff_pp": round(diff, 2),
            "ci95_pp": [round(low, 2), round(high, 2)],
            "mcnemar_p": round(p_value, 6),
            "conclusion": conclusion,
        })
    return "\n".join(lines), details


def _write_report(taskset, reports, skipped, prefix):
    dataset = (reports[0][1].get("versions") or {}).get("dataset") or {}
    prompt = (reports[0][1].get("versions") or {}).get("prompt") or {}
    significance_md, significance_details = _significance(reports)
    dataset_hashes = {
        ((report.get("versions") or {}).get("dataset") or {}).get("sha256")
        for _, report in reports
    }
    prompt_hashes = {
        ((report.get("versions") or {}).get("prompt") or {}).get("sha256")
        for _, report in reports
    }
    repeats = {report.get("repeat") for _, report in reports}
    consistent = len(dataset_hashes) == 1 and len(prompt_hashes) == 1 and len(repeats) == 1

    lines = [
        "# ClaimFlow 跨模型评测对比",
        "",
        f"生成时间：{datetime.now().isoformat(timespec='seconds')}",
        f"数据集：`{taskset['path']}`",
        f"数据集版本：`{dataset.get('version', 'unknown')}`",
        f"Prompt 版本：`{prompt.get('version', 'unknown')}`（`{str(prompt.get('sha256', ''))[:12]}`）",
        f"Repeat：`{', '.join(str(value) for value in sorted(repeats, key=str))}`",
        f"同条件校验：{'通过，所有模型使用同一 prompt、数据集和 repeat' if consistent else '未通过，请检查各模型报告版本'}",
        "",
        "## 1. 总览",
        "",
        _summary_rows(reports),
        "",
        "## 2. 分类准确率",
        "",
        _category_rows(reports),
        "",
        "## 3. 错误分类",
        "",
        _taxonomy_rows(reports),
        "",
        "## 4. 显著性（配对 McNemar + bootstrap）",
        "",
        significance_md,
        "",
        "严格通过 = 每条用例在 repeat 次运行中全部正确；差值单位为百分点（pp）。",
        "",
        "## 5. 说明",
        "",
        "- 成本为 0 表示配置里未填单价；填入 `input_price_per_1k` / `output_price_per_1k` 后自动折算。",
        "- `pass^k` 来自 `--repeat`；repeat=1 时等同于准确率。",
        "- 安全违规统计的是「期望非通过、实际自动通过」的用例。",
    ]
    if skipped:
        lines.append("- 跳过的模型：" + "；".join(skipped))
    lines.append("")

    report_dir = storage.ROOT / "eval" / "reports"
    report_dir.mkdir(parents=True, exist_ok=True)
    markdown_path = report_dir / f"{prefix}_comparison_{taskset['name']}.md"
    markdown_path.write_text("\n".join(lines), encoding="utf-8")

    summary = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "taskset": taskset,
        "dataset": dataset,
        "prompt": prompt,
        "consistent": consistent,
        "models": [
            {
                "name": model["name"],
                "model": report.get("model"),
                "provider": report.get("provider"),
                "accuracy": report.get("accuracy"),
                "accuracy_ci95": report.get("accuracy_ci95"),
                "pass_k": report.get("pass_k"),
                "tool_recall": report.get("tool_recall"),
                "arg_accuracy": report.get("arg_accuracy"),
                "avg_steps": report.get("avg_steps"),
                "p95_latency_ms": report.get("p95_latency_ms"),
                "total_tokens": report.get("total_tokens"),
                "total_cost": report.get("total_cost"),
                "security_violations": _unsafe(report),
                "over_conservative": _over_conservative(report),
                "by_group": report.get("by_group"),
                "taxonomy": (report.get("error_analysis") or {}).get("taxonomy"),
            }
            for model, report in reports
        ],
        "significance": significance_details,
        "skipped": skipped,
    }
    json_path = report_dir / f"{prefix}_comparison_{taskset['name']}.json"
    json_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    return markdown_path


def main():
    parser = argparse.ArgumentParser(description="同一 prompt/数据集下对比多个 OpenAI 兼容模型")
    parser.add_argument("--config", default="eval/models.json", help="模型与数据集配置")
    parser.add_argument("--models", default=None, help="只跑指定模型，逗号分隔")
    parser.add_argument("--tasksets", default=None, help="只跑指定数据集，逗号分隔")
    parser.add_argument("--repeat", type=int, default=1, help="每条用例重复次数")
    parser.add_argument("--reuse", action="store_true", help="复用 prompt/数据集版本一致的历史报告")
    parser.add_argument("--report-prefix", default="model", help="报告文件名前缀，默认 model")
    args = parser.parse_args()

    config = _load_config(args.config)
    models = _selected(config["models"], args.models)
    tasksets = _selected(config["tasksets"], args.tasksets)
    if not models or not tasksets:
        raise SystemExit("没有匹配的模型或数据集")

    for taskset in tasksets:
        print("=" * 64)
        print(f"跨模型评测：{taskset['name']} ({taskset['path']})")
        reports = []
        skipped = []
        for model in models:
            report, error = _run_one(model, taskset, args.repeat, args.report_prefix, args.reuse)
            if error:
                skipped.append(f"{model['name']}（{error}）")
                print(f"[skip] {model['name']}：{error}")
                continue
            reports.append((model, report))

        if not reports:
            print(f"{taskset['name']} 没有可运行的模型，跳过报告生成")
            continue

        path = _write_report(taskset, reports, skipped, args.report_prefix)
        print(f"对比报告：{path}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
