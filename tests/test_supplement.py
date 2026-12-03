"""多轮补充材料：状态回流、RBAC、轨迹轮次、审计和失败回滚。"""

import pytest

from claimflow import agent, storage


def submit(client, headers, scenario, reason="出差交通费", project="P001"):
    response = client.post(
        "/claims",
        headers=headers,
        json={"scenario": scenario, "project": project, "reason": reason},
    )
    assert response.status_code == 201, response.text
    return response.json()


def supplement(client, headers, claim_id, **payload):
    return client.post(
        f"/claims/{claim_id}/supplement",
        headers=headers,
        json=payload,
    )


def complete_fields(**overrides):
    fields = {
        "amount": 688.0,
        "invoice_no": "SUP-0001",
        "invoice_date": "2026-11-01",
        "seller": "上海某酒店",
        "tax_no": "913100001234567890",
    }
    fields.update(overrides)
    return fields


def test_supplement_reprocesses_and_keeps_rounds(client, login):
    headers, _ = login("u_emp")
    claim = submit(client, headers, "missing_field")["claim"]
    assert claim["status"] == "need_info"
    assert claim["decision"] == "ask_user"

    response = supplement(client, headers, claim["id"], **complete_fields())
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["round"] == 2
    assert body["claim"]["status"] == "approved"
    assert body["claim"]["decision"] == "auto_approve"
    assert body["claim"]["invoice_no"] == "SUP-0001"

    detail = client.get(f"/claims/{claim['id']}", headers=headers).json()
    rounds = {step["round_no"] for step in detail["agent_steps"]}
    assert rounds == {1, 2}
    for round_no in (1, 2):
        steps = [step for step in detail["agent_steps"] if step["round_no"] == round_no]
        assert [step["step_no"] for step in steps] == list(range(1, len(steps) + 1))
    round_two = [step for step in detail["agent_steps"] if step["round_no"] == 2]
    assert all(step["status"] == "ok" for step in round_two)

    audit_actions = [log["action"] for log in detail["audit_logs"]]
    assert audit_actions.count("claim.supplement") == 1
    supplement_log = next(log for log in detail["audit_logs"] if log["action"] == "claim.supplement")
    payload = supplement_log["detail"]
    assert isinstance(payload, dict)
    assert payload["round"] == 2
    assert payload["after"]["amount"] == 688.0
    assert payload["after"]["invoice_no"] == "SUP-0001"
    assert detail["oa_draft"] is not None


def test_only_owner_can_supplement(client, login):
    employee_headers, _ = login("u_emp")
    manager_headers, _ = login("u_mgr")
    claim = submit(client, employee_headers, "missing_field")["claim"]

    denied = supplement(client, manager_headers, claim["id"], **complete_fields(invoice_no="SUP-0002"))
    assert denied.status_code == 403
    assert "只能补充自己的报销单" in denied.json()["detail"]


def test_supplement_requires_need_info_status(client, login):
    headers, _ = login("u_emp")
    claim = submit(client, headers, "normal")["claim"]
    assert claim["status"] == "approved"

    response = supplement(client, headers, claim["id"], amount=100.0)
    assert response.status_code == 409


def test_supplement_cannot_be_repeated_after_resolution(client, login):
    headers, _ = login("u_emp")
    claim = submit(client, headers, "missing_field")["claim"]

    first = supplement(client, headers, claim["id"], **complete_fields(invoice_no="SUP-0003"))
    assert first.status_code == 200, first.text

    second = supplement(client, headers, claim["id"], amount=100.0)
    assert second.status_code == 409


def test_supplement_rejects_empty_payload(client, login):
    headers, _ = login("u_emp")
    claim = submit(client, headers, "missing_field")["claim"]

    response = supplement(client, headers, claim["id"])
    assert response.status_code == 422


def test_supplement_can_update_amount(client, login):
    headers, _ = login("u_emp")
    claim = submit(client, headers, "missing_field")["claim"]

    response = supplement(
        client,
        headers,
        claim["id"],
        **complete_fields(invoice_no="SUP-0004", amount=2000.0),
    )
    assert response.status_code == 200, response.text
    assert response.json()["claim"]["invoice_amount"] == 2000.0
    assert response.json()["claim"]["status"] == "approved"


def test_supplement_rebuilds_invoice_text(client, login):
    headers, _ = login("u_emp")
    claim = submit(client, headers, "missing_field")["claim"]

    response = supplement(client, headers, claim["id"], **complete_fields(invoice_no="SUP-0005"))
    assert response.status_code == 200, response.text

    detail = client.get(f"/claims/{claim['id']}", headers=headers).json()
    raw_text = detail["claim"]["invoice_raw_text"]
    assert "SUP-0005" in raw_text
    assert "上海某酒店" in raw_text
    assert "（缺失）" not in raw_text


def test_supplement_failure_restores_need_info(client, login, monkeypatch):
    headers, _ = login("u_emp")
    claim = submit(client, headers, "missing_field")["claim"]
    assert claim["status"] == "need_info"

    def boom(*args, **kwargs):
        raise RuntimeError("simulated agent failure")

    monkeypatch.setattr(agent, "_rules_flow", boom)
    conn = storage.get_conn()
    try:
        with pytest.raises(RuntimeError):
            agent.supplement_claim(
                conn,
                claim["id"],
                "u_emp",
                {"amount": 688.0},
                mode="rules",
            )
    finally:
        conn.close()

    detail = client.get(f"/claims/{claim['id']}", headers=headers).json()
    assert detail["claim"]["status"] == "need_info"
    audit_actions = [log["action"] for log in detail["audit_logs"]]
    assert "claim.supplement_failed" in audit_actions
