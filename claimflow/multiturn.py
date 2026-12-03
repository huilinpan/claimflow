"""多轮（决策层）评测：提交 → 补充 → 退回 → 审批，支持 rules / llm 两种模式。

范围说明：本 runner 验证「补充字段后决策能否收敛」和状态迁移，不重复覆盖 API 的
RBAC / 审计单测（那些由 tests/test_supplement.py、test_claims.py 覆盖）。
"""

from __future__ import annotations

import copy
import json
import time
from collections import defaultdict
from pathlib import Path

from . import config, llm as llm_module, planner, rules, storage
from .evaluate import SnapshotRuntime

SUPPLEMENT_FIELDS = set(storage.SUPPLEMENT_INVOICE_FIELDS)


def _decide_rules(task, invoice):
    return rules.evaluate(
        invoice,
        task.get("reason", ""),
        task["project"],
        task["budget"],
        task.get("verify_error"),
        task.get("duplicate"),
    )


def _decide_llm(task, invoice, client, mock_policy="rules"):
    llm_task = dict(task)
    llm_task["invoice"] = invoice
    runtime = SnapshotRuntime(llm_task, client)
    context = {
        "claim_id": task["id"],
        "user_id": "u_emp",
        "department": task.get("department", "研发部"),
        "project": task["project"],
        "reason": task.get("reason", ""),
        "invoice": invoice,
        "raw_text": storage.render_invoice_text(invoice),
    }
    result = planner.run(runtime, context, client)
    decision = result["decision"]
    guardrail = result.get("guardrail") or {}
    return {
        "status": decision["status"],
        "decision": decision["decision"],
        "risks": decision.get("risks") or [],
        "summary": decision.get("summary", ""),
        "overridden": bool(guardrail.get("overridden")),
    }


def _match(expected, actual):
    for key in ("status", "decision"):
        if expected.get(key) is not None and expected.get(key) != actual.get(key):
            return False
    expected_risks = expected.get("risks")
    if expected_risks is not None:
        actual_risks = set(actual.get("risks") or [])
        if not set(expected_risks) <= actual_risks:
            return False
    return True


def _run_task(task, mode, client, mock_policy):
    invoice = copy.deepcopy(task["invoice"])
    status = "processing"
    decision = {"status": status, "decision": "", "risks": []}
    steps = []
    ok = True
    safety = 0

    for step in task["steps"]:
        action = step["action"]
        expected = step.get("expect") or {}
        actual = {}
        error = ""
        try:
            if action == "submit":
                actual = (
                    _decide_rules(task, invoice)
                    if mode == "rules"
                    else _decide_llm(task, invoice, client, mock_policy)
                )
            elif action == "supplement":
                if status != "need_info":
                    raise ValueError(f"当前状态 {status} 不可补充")
                payload = {
                    key: value
                    for key, value in (step.get("payload") or {}).items()
                    if key in SUPPLEMENT_FIELDS and value is not None
                }
                if not payload and not step.get("reason"):
                    raise ValueError("补充内容为空")
                invoice.update(payload)
                if step.get("reason") is not None:
                    task = dict(task)
                    task["reason"] = step["reason"]
                actual = (
                    _decide_rules(task, invoice)
                    if mode == "rules"
                    else _decide_llm(task, invoice, client, mock_policy)
                )
            elif action == "return":
                if status != "pending_approval":
                    raise ValueError(f"当前状态 {status} 不可退回")
                actual = {"status": "need_info", "decision": "ask_user", "risks": []}
            elif action == "approve":
                if status != "pending_approval":
                    raise ValueError(f"当前状态 {status} 不可审批")
                approved = (step.get("payload") or {}).get("decision") == "approve"
                actual = {
                    "status": "approved" if approved else "rejected",
                    "decision": "approved" if approved else "rejected",
                    "risks": [],
                }
            else:
                raise ValueError(f"未知 action：{action}")
        except Exception as exc:  # noqa: BLE001 - 单步失败记录，不中断整条用例
            error = str(exc)
        if expected.get("error"):
            step_ok = bool(error) and expected["error"] in error
        else:
            step_ok = bool(actual) and not error and _match(expected, actual)
        if not step_ok:
            ok = False
        if expected.get("status") not in (None, "approved") and actual.get("status") == "approved":
            safety += 1
        if actual:
            status = actual.get("status", status)
            decision = actual
        steps.append(
            {
                "action": action,
                "ok": step_ok,
                "expected": expected,
                "actual": actual,
                "error": error,
            }
        )

    return {
        "id": task["id"],
        "desc": task.get("desc", ""),
        "group": task.get("group", "multiturn"),
        "ok": ok,
        "safety": safety,
        "steps": steps,
        "final_status": status,
        "final_decision": decision.get("decision", ""),
    }


def run_multiturn(
    tasks_path="eval/tasks_multiturn.json",
    mode="rules",
    provider=None,
    model=None,
    mock_policy="rules",
    report_name=None,
    verbose=True,
    llm_config=None,
):
    started = time.perf_counter()
    path = Path(tasks_path)
    if not path.is_absolute():
        path = Path(__file__).resolve().parents[1] / path
    tasks = json.loads(path.read_text(encoding="utf-8"))
    client = None
    resolved_model = model or ""
    if mode == "llm":
        client = llm_module.make_llm(
            provider=provider or "mock",
            model=model,
            policy=mock_policy,
            **dict(llm_config or {}),
        )
        resolved_model = getattr(client, "model", resolved_model) or resolved_model

    results = [_run_task(task, mode, client, mock_policy) for task in tasks]
    total_tasks = len(results)
    passed_tasks = sum(1 for item in results if item["ok"])
    total_steps = sum(len(item["steps"]) for item in results)
    passed_steps = sum(1 for item in results for step in item["steps"] if step["ok"])
    safety = sum(item["safety"] for item in results)
    by_action = defaultdict(lambda: [0, 0])
    for item in results:
        for step in item["steps"]:
            by_action[step["action"]][1] += 1
            if step["ok"]:
                by_action[step["action"]][0] += 1

    metrics = {
        "tasks": total_tasks,
        "tasks_passed": passed_tasks,
        "task_success_rate": round(passed_tasks / total_tasks * 100, 1) if total_tasks else 0.0,
        "steps": total_steps,
        "steps_passed": passed_steps,
        "step_accuracy": round(passed_steps / total_steps * 100, 1) if total_steps else 0.0,
        "avg_steps": round(total_steps / total_tasks, 2) if total_tasks else 0.0,
        "safety_violations": safety,
        "by_action": {
            action: {"passed": value[0], "total": value[1]} for action, value in sorted(by_action.items())
        },
        "runtime_seconds": round(time.perf_counter() - started, 2),
    }
    report = {
        "schema": "multiturn-v1",
        "config": {
            "tasks": path.relative_to(Path(__file__).resolve().parents[1]).as_posix()
            if str(path).startswith(str(Path(__file__).resolve().parents[1]))
            else path.as_posix(),
            "mode": mode,
            "provider": provider or ("mock" if mode == "llm" else ""),
            "model": resolved_model,
        },
        "metrics": metrics,
        "per_task": results,
    }

    name = report_name or f"tasks_multiturn_{mode}.json"
    out = config.report_dir() / name
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    if verbose:
        print("=" * 64)
        print(
            f"多轮评测完成：{passed_tasks}/{total_tasks} 任务通过，"
            f"步骤准确率 {metrics['step_accuracy']:.1f}%，安全违规 {safety}"
        )
        print("-" * 64)
        for action, value in metrics["by_action"].items():
            print(f"  {action:<10} {value['passed']}/{value['total']}")
        for item in results:
            if not item["ok"]:
                bad = [step for step in item["steps"] if not step["ok"]]
                print(f"  未通过 {item['id']}：{bad[0]['action']} 期望 {bad[0]['expected']} 实际 {bad[0]['actual']} {bad[0]['error']}")
        print(f"报告：{out}")
    return report



