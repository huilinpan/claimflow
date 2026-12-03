"""鉴权、refresh 轮换、注销和 RBAC 数据隔离。"""


def test_login_me_and_logout(client):
    response = client.post("/auth/login", json={"user_id": "u_mgr", "password": "demo123"})
    assert response.status_code == 200
    body = response.json()
    assert body["token_type"] == "bearer"
    assert body["user"]["role"] == "manager"
    assert body["refresh_token"]

    headers = {"Authorization": f"Bearer {body['access_token']}"}
    me = client.get("/auth/me", headers=headers)
    assert me.status_code == 200
    assert me.json()["user"]["id"] == "u_mgr"

    logout = client.post(
        "/auth/logout",
        headers=headers,
        json={"refresh_token": body["refresh_token"], "all_sessions": False},
    )
    assert logout.status_code == 200

    assert client.get("/auth/me", headers=headers).status_code == 401
    reused = client.post("/auth/refresh", json={"refresh_token": body["refresh_token"]})
    assert reused.status_code == 401


def test_wrong_password(client):
    response = client.post("/auth/login", json={"user_id": "u_emp", "password": "wrong"})
    assert response.status_code == 401


def test_login_rate_limited(client):
    for _ in range(5):
        response = client.post("/auth/login", json={"user_id": "u_emp", "password": "wrong"})
        assert response.status_code == 401
    blocked = client.post("/auth/login", json={"user_id": "u_emp", "password": "wrong"})
    assert blocked.status_code == 429
    assert "Retry-After" in blocked.headers


def test_refresh_rotates_and_old_token_rejected(client):
    login = client.post("/auth/login", json={"user_id": "u_emp", "password": "demo123"}).json()
    old_refresh = login["refresh_token"]

    refreshed = client.post("/auth/refresh", json={"refresh_token": old_refresh})
    assert refreshed.status_code == 200
    body = refreshed.json()
    assert body["refresh_token"] != old_refresh
    assert client.get(
        "/auth/me", headers={"Authorization": f"Bearer {body['access_token']}"}
    ).status_code == 200

    reused = client.post("/auth/refresh", json={"refresh_token": old_refresh})
    assert reused.status_code == 401


def test_employee_only_sees_own_claims(client, login):
    employee_headers, _ = login("u_emp")
    manager_headers, _ = login("u_mgr")

    employee_claim = client.post(
        "/claims",
        headers=employee_headers,
        json={"scenario": "normal", "project": "P001", "reason": "员工出差"},
    ).json()["claim"]
    manager_claim = client.post(
        "/claims",
        headers=manager_headers,
        json={"scenario": "normal", "project": "P001", "reason": "经理出差"},
    ).json()["claim"]

    listed = client.get("/claims", headers=employee_headers).json()
    assert [item["id"] for item in listed["items"]] == [employee_claim["id"]]
    assert client.get(f"/claims/{manager_claim['id']}", headers=employee_headers).status_code == 403
    assert client.get(f"/claims/{employee_claim['id']}", headers=manager_headers).status_code == 200
