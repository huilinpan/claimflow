"""审批人退回补充：权限、状态流转和与员工补充的完整闭环。"""


def submit(client, headers, scenario, reason="客户拜访住宿费", project="P001"):
    response = client.post(
        "/claims",
        headers=headers,
        json={"scenario": scenario, "project": project, "reason": reason},
    )
    assert response.status_code == 201, response.text
    return response.json()["claim"]


def request_info(client, headers, claim_id, comment):
    return client.post(
        f"/claims/{claim_id}/request-info",
        headers=headers,
        json={"comment": comment},
    )


def supplement(client, headers, claim_id, **payload):
    return client.post(
        f"/claims/{claim_id}/supplement",
        headers=headers,
        json=payload,
    )


def test_manager_can_request_info(client, login):
    employee_headers, _ = login("u_emp")
    manager_headers, _ = login("u_mgr")
    claim = submit(client, employee_headers, "over_limit")
    assert claim["status"] == "pending_approval"

    response = request_info(client, manager_headers, claim["id"], "请补充住宿发票的税号")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["claim"]["status"] == "need_info"
    assert body["claim"]["decision"] == "request_more_info"
    approvals = body["approvals"]
    assert approvals[-1]["decision"] == "request_info"
    assert approvals[-1]["comment"] == "请补充住宿发票的税号"

    detail = client.get(f"/claims/{claim['id']}", headers=employee_headers).json()
    actions = [log["action"] for log in detail["audit_logs"]]
    assert "claim.request_info" in actions


def test_request_info_requires_comment(client, login):
    employee_headers, _ = login("u_emp")
    manager_headers, _ = login("u_mgr")
    claim = submit(client, employee_headers, "over_limit")

    empty = client.post(f"/claims/{claim['id']}/request-info", headers=manager_headers, json={})
    assert empty.status_code == 422

    blank = request_info(client, manager_headers, claim["id"], "   ")
    assert blank.status_code == 422


def test_employee_cannot_request_info(client, login):
    employee_headers, _ = login("u_emp")
    claim = submit(client, employee_headers, "over_limit")

    response = request_info(client, employee_headers, claim["id"], "请补充材料")
    assert response.status_code == 403


def test_cannot_request_own_claim(client, login):
    manager_headers, _ = login("u_mgr")
    claim = submit(client, manager_headers, "over_limit")
    assert claim["status"] == "pending_approval"

    response = request_info(client, manager_headers, claim["id"], "请补充材料")
    assert response.status_code == 403
    assert "不能退回自己的报销单" in response.json()["detail"]


def test_request_info_requires_pending_status(client, login):
    employee_headers, _ = login("u_emp")
    manager_headers, _ = login("u_mgr")
    claim = submit(client, employee_headers, "normal")
    assert claim["status"] == "approved"

    response = request_info(client, manager_headers, claim["id"], "请补充材料")
    assert response.status_code == 409


def test_request_info_then_supplement_closes_loop(client, login):
    employee_headers, _ = login("u_emp")
    manager_headers, _ = login("u_mgr")
    claim = submit(client, employee_headers, "over_limit")
    assert claim["status"] == "pending_approval"

    requested = request_info(client, manager_headers, claim["id"], "请补充住宿发票的税号")
    assert requested.status_code == 200, requested.text
    assert requested.json()["claim"]["status"] == "need_info"

    supplied = supplement(
        client,
        employee_headers,
        claim["id"],
        amount=688.0,
        invoice_no="LOOP-0001",
        invoice_date="2026-11-01",
        seller="上海某酒店",
        tax_no="913100001234567890",
    )
    assert supplied.status_code == 200, supplied.text
    assert supplied.json()["round"] == 2
    assert supplied.json()["claim"]["status"] == "approved"

    detail = client.get(f"/claims/{claim['id']}", headers=employee_headers).json()
    assert {step["round_no"] for step in detail["agent_steps"]} == {1, 2}
    actions = [log["action"] for log in detail["audit_logs"]]
    assert actions.count("claim.request_info") == 1
    assert actions.count("claim.supplement") == 1
    assert [item["decision"] for item in detail["approvals"]] == ["request_info"]
    assert detail["oa_draft"] is not None
