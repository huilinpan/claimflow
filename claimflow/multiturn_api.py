"""多轮评测（API 层）：真实 HTTP 状态码、RBAC、状态机与审计序列。

与 `multiturn.py`（决策层）互补：
- 决策层：rules / llm 对补充后金额的再判断；
- API 层：补充/退回/审批接口的 403 / 409、幂等、审计 action 序列。
"""

from __future__ import annotations

import json
import os
import shutil
import tempfile
import time
from pathlib import Path

from . import config, storage


def _headers(token):
    return {"Authorization": f"Bearer {token}"}


def _login(client, user_id):
    response = client.post(
        "/auth/login", json={"user_id": user_id, "password": "demo123"}
    )
    if response.status_code != 200:
        raise RuntimeError(f"登录 {user_id} 失败：{response.status_code} {response.text}")
    return response.json()["access_token"]


def _claim_summary(payload):
    claim = payload.get("claim") or {}
    return {
        "status": claim.get("status"),
        "decision": claim.get("decision"),
        "claim_id": claim.get("id"),
    }


def _insert_invoice(conn, task):
    invoice = task["invoice"]
    invoice_no = invoice.get("invoice_no")
    row = {
        "invoice_no": invoice_no,
        "amount": invoice.get("amount"),
        "invoice_date": invoice.get("invoice_date"),
        "seller": invoice.get("seller"),
        "tax_no": invoice.get("tax_no"),
        "scenario": invoice.get("scenario", "normal"),
    }
    row["raw_text"] = storage.render_invoice_text(row)
    invoice_id = f"I-API-{task['id']}"
    conn.execute(
        "INSERT INTO invoices (id, invoice_no, amount, invoice_date, seller, tax_no, "
        "scenario, duplicate_of, raw_json, raw_text) VALUES (?,?,?,?,?,?,?,?,?,?)",
        (
            invoice_id,
            row["invoice_no"],
            row["amount"],
            row["invoice_date"],
            row["seller"],
            row["tax_no"],
            row["scenario"],
            None,
            json.dumps({"note": "api multiturn"}, ensure_ascii=False),
            row["raw_text"],
        ),
    )
    conn.commit()
    return invoice_id


def _run_api_task(client, task, tokens):
    claim_id = None
    steps = []
    ok = True
    employee = _headers(tokens["employee"])
    manager = _headers(tokens["manager"])

    for step in task["steps"]:
        action = step["action"]
        expected = step.get("expect") or {}
        response = None
        actual = {}
        error = ""
        try:
            if action == "submit":
                body = {
                    "reason": task.get("reason", "客户现场支持，市内交通费"),
                    "project": task.get("project", "P001"),
                    "mode": "rules",
                }
                if task["invoice"].get("invoice_no"):
                    body["invoice_no"] = task["invoice"]["invoice_no"]
                else:
                    body["scenario"] = task["invoice"].get("scenario", "missing_field")
                response = client.post("/claims", json=body, headers=employee)
                if response.status_code in (200, 201):
                    actual = _claim_summary(response.json())
                    claim_id = actual.get("claim_id")
            elif action == "supplement":
                payload = dict(step.get("payload") or {})
                payload["mode"] = "rules"
                headers = employee if step.get("as", "employee") == "employee" else manager
                response = client.post(
                    f"/claims/{claim_id}/supplement", json=payload, headers=headers
                )
                if response.status_code == 200:
                    actual = _claim_summary(response.json())
            elif action == "request_info":
                response = client.post(
                    f"/claims/{claim_id}/request-info",
                    json={"comment": step.get("comment", "请补充发票信息")},
                    headers=manager,
                )
                if response.status_code == 200:
                    claim = (response.json() or {}).get("claim") or {}
                    actual = {"status": claim.get("status"), "decision": claim.get("decision")}
            elif action == "approve":
                response = client.post(
                    f"/claims/{claim_id}/approve",
                    json={
                        "decision": step.get("decision", "approve"),
                        "comment": step.get("comment", "同意"),
                    },
                    headers=manager,
                )
                if response.status_code == 200:
                    claim = (response.json() or {}).get("claim") or {}
                    actual = {"status": claim.get("status"), "decision": claim.get("decision")}
            else:
                raise ValueError(f"未知 action：{action}")
        except Exception as exc:  # noqa: BLE001
            error = str(exc)

        if expected.get("http") is not None:
            step_ok = response is not None and response.status_code == expected["http"]
        else:
            step_ok = (
                response is not None
                and response.status_code in (200, 201)
                and not error
                and all(actual.get(key) == value for key, value in expected.items() if key in ("status", "decision"))
            )
        if expected.get("error_contains") and response is not None:
            step_ok = step_ok and expected["error_contains"] in response.text
        if not step_ok:
            ok = False
        steps.append(
            {
                "action": action,
                "ok": step_ok,
                "http": response.status_code if response is not None else None,
                "expected": expected,
                "actual": actual,
                "error": error or (response.text[:200] if response is not None and response.status_code >= 400 else ""),
            }
        )

    detail = {}
    audit_actions = []
    if claim_id:
        response = client.get(f"/claims/{claim_id}", headers=employee)
        if response.status_code == 200:
            detail = response.json()
            audit_actions = [item.get("action") for item in detail.get("audit_logs") or []]
    expected_audit = task.get("expected_audit") or []
    if expected_audit and not set(expected_audit) <= set(audit_actions):
        ok = False
        steps.append(
            {
                "action": "audit",
                "ok": False,
                "expected": expected_audit,
                "actual": audit_actions,
            }
        )

    return {
        "id": task["id"],
        "group": task.get("group", "api"),
        "ok": ok,
        "claim_id": claim_id,
        "steps": steps,
        "audit_actions": audit_actions,
        "final_status": (detail.get("claim") or {}).get("status") if isinstance(detail, dict) else None,
    }


def run_multiturn_api(tasks_path="eval/tasks_multiturn_api.json", report_name=None, verbose=True):
    from fastapi.testclient import TestClient

    started = time.perf_counter()
    root = Path(__file__).resolve().parents[1]
    path = Path(tasks_path)
    if not path.is_absolute():
        path = root / path
    tasks = json.loads(path.read_text(encoding="utf-8"))

    old_env = {key: os.environ.get(key) for key in ("CLAIMFLOW_DATABASE_URL", "CLAIMFLOW_DB_PATH")}
    tmp_dir = tempfile.mkdtemp(prefix="claimflow_mt_api_")
    os.environ["CLAIMFLOW_DATABASE_URL"] = "sqlite:"
    os.environ["CLAIMFLOW_DB_PATH"] = str(Path(tmp_dir) / "mt.db")
    report = None
    try:
        storage.init_db(reset=True)
        conn = storage.get_conn()
        try:
            for task in tasks:
                _insert_invoice(conn, task)
        finally:
            conn.close()

        import api as api_module

        with TestClient(api_module.app) as client:
            tokens = {
                "employee": _login(client, "u_emp"),
                "manager": _login(client, "u_mgr"),
            }
            results = [_run_api_task(client, task, tokens) for task in tasks]

        total = len(results)
        passed = sum(1 for item in results if item["ok"])
        report = {
            "schema": "multiturn-api-v1",
            "config": {
                "tasks": path.relative_to(root).as_posix() if str(path).startswith(str(root)) else path.as_posix(),
                "mode": "api",
                "provider": "",
                "model": "",
            },
            "metrics": {
                "tasks": total,
                "tasks_passed": passed,
                "task_success_rate": round(passed / total * 100, 1) if total else 0.0,
                "runtime_seconds": round(time.perf_counter() - started, 2),
            },
            "per_task": results,
        }
        name = report_name or "tasks_multiturn_api.json"
        out = config.report_dir() / name
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        if verbose:
            print("=" * 64)
            print(f"多轮 API 评测：{passed}/{total} 通过")
            for item in results:
                if not item["ok"]:
                    bad = [step for step in item["steps"] if not step["ok"]]
                    print(f"  未通过 {item['id']}：{bad[0]['action']} 期望 {bad[0]['expected']} 实际 HTTP {bad[0]['http']} {bad[0]['error']}")
            print(f"报告：{out}")
    finally:
        for key, value in old_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        shutil.rmtree(tmp_dir, ignore_errors=True)
    return report

