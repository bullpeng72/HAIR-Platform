"""오프보딩한 에이전트·사람 다시 쓰기(2026-12-01) — 예전엔 화면에 되돌리는 버튼이 없어 "DB를 직접 고쳐야" 했다."""

from __future__ import annotations


def _login(client, name, pw):
    client.post("/logout")
    assert client.post("/login", json={"username": name, "password": pw}).status_code == 200


def test_deprecated_agent_can_be_reactivated_by_admin(client_and_conn):
    client, conn = client_and_conn
    agent = conn.execute("SELECT id FROM agent_pool WHERE status = 'active' LIMIT 1").fetchone()[0]
    _login(client, "admin1", "adminpass")
    assert client.post(f"/api/agent-pool/{agent}/deprecate").status_code == 200
    assert conn.execute("SELECT status FROM agent_pool WHERE id = ?", (agent,)).fetchone()[0] == "deprecated"
    _login(client, "manager1", "managerpass")
    assert client.post(f"/api/agent-pool/{agent}/onboard").status_code == 403  # admin만
    _login(client, "admin1", "adminpass")
    # 다시 배치하려면 책임자가 있어야 한다(ACC-02, 2026-12-17) — 기본 에이전트는 책임자가 비어 있다
    conn.execute("UPDATE agent_pool SET owner_user_id = (SELECT id FROM users WHERE username = 'manager1') WHERE id = ?", (agent,))
    conn.commit()
    assert client.post(f"/api/agent-pool/{agent}/onboard", json={"reason": "표준 보안 체크리스트로 점검"}).status_code == 200
    assert conn.execute("SELECT status FROM agent_pool WHERE id = ?", (agent,)).fetchone()[0] == "active"
    action = conn.execute("SELECT action FROM audit_log WHERE subject_id = ? AND subject_type = 'agent_pool' "
                          "ORDER BY id DESC LIMIT 1", (agent,)).fetchone()[0]
    assert action == "agent_reactivated"


def test_offboarded_person_can_be_made_available_again(client_and_conn):
    client, conn = client_and_conn
    _login(client, "manager1", "managerpass")
    hid = client.post("/api/human-pool", json={"name": "복귀 테스트", "role": "분석가"}).json()["id"]
    assert client.post(f"/api/human-pool/{hid}/offboard").status_code == 200
    assert client.patch(f"/api/human-pool/{hid}", json={"availability": "available"}).status_code == 200
    assert conn.execute("SELECT availability FROM human_pool WHERE id = ?", (hid,)).fetchone()[0] == "available"


def test_talent_search_filters_by_department_and_sub_departments(client_and_conn):
    """인력 검색 부서 필터(2026-12-01) — 고른 부서와 아래 부서의 사람만, 에이전트는 뺀다."""
    client, conn = client_and_conn
    _login(client, "admin1", "adminpass")
    for name, dept in (("가", "영업본부/영업1팀"), ("나", "영업본부"), ("다", "재무팀")):
        client.post("/api/human-pool", json={"name": name, "role": "분석가", "department": dept})
    body = client.get("/api/pool/search", params={"department": "영업본부", "limit": 200}).json()
    names = {i["name"] for i in body["items"]}
    assert names == {"가", "나"} and all(i["type"] == "human" for i in body["items"])
    assert {"영업본부", "영업본부/영업1팀", "재무팀"} <= set(body["departments"])
    everyone = client.get("/api/pool/search", params={"limit": 200}).json()
    assert any(i["type"] == "agent" for i in everyone["items"])  # 부서를 안 고르면 에이전트도
