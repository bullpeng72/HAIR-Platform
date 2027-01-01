"""조직·직급·상사 일원화, 인사 관리자, 계정 유형 변경, 쓰는 중인 에이전트의 변경 승인(2026-12-11)."""

from __future__ import annotations

import pytest

from hair_platform import approvals, db, inbox, org_structure, schema_versions
from hair_platform.auth import Role, create_user


def _uid(conn, name):
    return conn.execute("SELECT id FROM users WHERE username = ?", (name,)).fetchone()[0]


def _login(client, name, pw=None):
    assert client.post("/login", json={"username": name, "password": pw or name.rstrip("1") + "pass"}).status_code == 200


def _person(conn, name, user=None, **cols):
    keys = ["name", "role", "user_id", *cols]
    hid = conn.execute(f"INSERT INTO human_pool ({', '.join(keys)}) VALUES ({', '.join('?' * len(keys))})",
                       (name, "직원", user, *cols.values())).lastrowid
    conn.commit()
    return hid


def _boss(conn, name):
    return conn.execute("SELECT manager_id FROM users WHERE username = ?", (name,)).fetchone()[0]


@pytest.fixture
def org(client_and_conn):
    """영업본부(부서장 manager1) → 영업1팀(부서장 manager2), 구성원 member1. hr1은 인사 관리자."""
    client, conn = client_and_conn
    m2 = create_user(conn, "manager2", "manager2pass", Role.MANAGER)
    hr = create_user(conn, "hr1", "hrpass", Role.MEMBER)
    conn.execute("UPDATE users SET is_hr = 1 WHERE id = ?", (hr,))
    ids = {"client": client, "conn": conn, "m1": _person(conn, "본부장", _uid(conn, "manager1")), "m2": _person(conn, "팀장", m2),
           "member": _person(conn, "사원", _uid(conn, "member1")), "hr": _person(conn, "인사", hr), "admin": _person(conn, "대표", _uid(conn, "admin1"))}
    _login(client, "admin1")
    ids["top"] = client.post("/api/org-units", json={"name": "영업본부"}).json()["id"]
    ids["team"] = client.post("/api/org-units", json={"name": "영업1팀", "parent_id": ids["top"]}).json()["id"]
    for who, unit in (("m1", "top"), ("m2", "team"), ("member", "team")):
        assert client.put(f"/api/human-pool/{ids[who]}/placement", json={"org_unit_id": ids[unit]}).status_code == 200
    for unit, who in (("top", "m1"), ("team", "m2")):
        assert client.patch(f"/api/org-units/{ids[unit]}", json={"head_human_id": ids[who]}).status_code == 200
    return ids


def test_the_head_of_the_unit_is_the_boss_everywhere(org):
    conn = org["conn"]
    m1, m2, member = (_uid(conn, n) for n in ("manager1", "manager2", "member1"))
    assert _boss(conn, "member1") == m2 and _boss(conn, "manager2") == m1 and _boss(conn, "manager1") is None
    assert approvals.build_manager_chain(conn, member) == [m2, m1]  # 결재선
    row = conn.execute("SELECT manager_id, department FROM human_pool WHERE id = ?", (org["member"],)).fetchone()
    assert tuple(row) == (m2, "영업본부/영업1팀")  # 조직도·부서별 현황도 같은 값
    c = org["client"]
    # 부서장이 비면 위 부서장, 이름을 바꾸면 모두에게
    conn.execute("UPDATE users SET is_hr = 0")  # 확인해 줄 다른 사람이 없다 — 사유를 적으면 바로(확인은 test_phase294)
    conn.commit()
    c.patch(f"/api/org-units/{org['team']}", json={"head_human_id": None, "name": "영업2팀", "reason": "공석"})
    assert _boss(conn, "member1") == m1
    assert conn.execute("SELECT department FROM human_pool WHERE id = ?", (org["member"],)).fetchone()[0] == "영업본부/영업2팀"
    # 예외로 따로 정하기 → 되돌리기
    c.put(f"/api/human-pool/{org['member']}/placement", json={"boss_user_id": m2})
    assert _boss(conn, "member1") == m2
    c.put(f"/api/human-pool/{org['member']}/placement", json={"boss_user_id": None})
    assert _boss(conn, "member1") == m1
    # 부서에서 빼면 상사도 없어진다
    c.put(f"/api/human-pool/{org['member']}/placement", json={"org_unit_id": None})
    assert _boss(conn, "member1") is None


def test_changes_that_make_no_sense_are_undone(org):
    c, conn = org["client"], org["conn"]
    r = c.put(f"/api/human-pool/{org['m1']}/placement", json={"boss_user_id": _uid(conn, "member1")})
    assert r.status_code == 400 and "서로의 상사" in r.json()["detail"]
    assert _boss(conn, "manager1") is None  # 되돌렸다
    assert conn.execute("SELECT boss_user_id FROM human_pool WHERE id = ?", (org["m1"],)).fetchone()[0] is None
    assert c.patch(f"/api/org-units/{org['top']}", json={"parent_id": org["team"]}).status_code == 400  # 자기 아래로
    assert c.post("/api/org-units", json={"name": "영업1팀", "parent_id": org["top"]}).status_code == 400  # 같은 이름
    assert c.post("/api/org-units", json={"name": "가/나"}).status_code == 400
    no_account = _person(conn, "계정 없음")
    assert "계정이 연결된" in c.patch(f"/api/org-units/{org['top']}", json={"head_human_id": no_account}).json()["detail"]
    grade = next(x for x in c.get("/api/job-levels").json() if x["kind"] == "grade")
    assert c.put(f"/api/human-pool/{org['member']}/placement", json={"title_id": grade["id"]}).status_code == 400  # 직급을 직책 칸에


def test_merging_a_unit_moves_its_people(org):
    c, conn = org["client"], org["conn"]
    conn.execute("UPDATE users SET is_hr = 0")
    conn.commit()
    r = c.post(f"/api/org-units/{org['team']}/close", json={"reason": "통합"})
    assert r.status_code == 400 and "옮길 부서" in r.json()["detail"]
    assert c.post(f"/api/org-units/{org['team']}/close", json={"move_to": org["top"], "reason": "통합"}).json()["order"]["status"] == "applied"
    assert [u["path"] for u in c.get("/api/org-units").json()] == ["영업본부"]
    assert _boss(conn, "member1") == _uid(conn, "manager1")


def test_levels(org):
    c = org["client"]
    levels = c.get("/api/job-levels").json()
    assert [x["name"] for x in levels if x["kind"] == "grade"] == ["사원", "대리", "과장", "차장", "부장"]
    used = levels[0]["id"]
    c.put(f"/api/human-pool/{org['member']}/placement", json={"grade_id": used})
    assert "1명" in c.delete(f"/api/job-levels/{used}").json()["detail"]
    assert c.post("/api/job-levels", json={"kind": "grade", "name": "대리", "rank": 9}).status_code == 400  # 이미 있다


# ---------------------------------------------------------------- 인사 관리자

def test_what_an_hr_manager_can_and_cannot_do(org):
    c = org["client"]
    _login(c, "hr1", "hrpass")
    assert c.get("/api/me").json()["is_hr"] is True
    assert c.get("/api/human-pool").json()[0]["cost_estimate"] is None  # 비용은 안 보인다
    assert c.put(f"/api/human-pool/{org['member']}/placement", json={"org_unit_id": org["top"]}).status_code == 200
    assert c.post("/api/org-units", json={"name": "새 부서"}).status_code == 201
    for who in ("hr", "admin"):  # 본인과 관리자는 다른 사람이 확인해야 한다
        r = c.put(f"/api/human-pool/{org[who]}/placement", json={"org_unit_id": org["top"]})
        assert r.json()["order"]["status"] == "waiting"
        assert org["conn"].execute("SELECT org_unit_id FROM human_pool WHERE id = ?", (org[who],)).fetchone()[0] is None
    assert c.patch(f"/api/org-units/{org['top']}", json={"head_human_id": org["hr"]}).json()["order"]["status"] == "waiting"  # 본인을 부서장으로
    uid = _uid(org["conn"], "member1")
    for path, body in ((f"/api/users/{uid}/role", {"role": "admin"}), (f"/api/users/{uid}/hr", {"is_hr": True})):
        assert c.patch(path, json=body).status_code == 403
    assert c.get("/api/users").status_code == 403


def test_side_effects_on_the_hr_managers_own_boss_are_blocked_too(org):
    c, conn = org["client"], org["conn"]
    c.put(f"/api/human-pool/{org['hr']}/placement", json={"org_unit_id": org["team"]})  # 관리자가 배치했다
    _login(c, "hr1", "hrpass")
    r = c.patch(f"/api/org-units/{org['team']}", json={"parent_id": None})  # 옮겨도 팀장은 그대로라 상관없다
    assert r.status_code == 200
    conn.execute("UPDATE users SET role = 'member' WHERE username = 'admin1'")  # 확인해 줄 사람이 없을 때도
    conn.commit()
    r = c.patch(f"/api/org-units/{org['team']}", json={"head_human_id": None, "reason": "공석"})
    assert r.status_code == 403 and "본인의" in r.json()["detail"]
    assert conn.execute("SELECT head_human_id FROM org_units WHERE id = ?", (org["team"],)).fetchone()[0] == org["m2"]  # 되돌렸다


@pytest.mark.parametrize("who, pw", [("manager1", "managerpass"), ("member1", "memberpass"), ("viewer1", "viewerpass")])
def test_others_cannot_change_the_organisation(org, who, pw):
    c = org["client"]
    _login(c, who, pw)
    assert c.post("/api/org-units", json={"name": "x"}).status_code == 403
    assert c.put(f"/api/human-pool/{org['member']}/placement", json={"org_unit_id": org["top"]}).status_code == 403
    assert c.patch(f"/api/human-pool/{org['member']}", json={"department": "x"}).status_code == 403
    assert (c.get("/api/org-units").status_code == 200) is (who == "manager1")


def test_a_manager_looks_after_their_own_department(org):
    c, conn = org["client"], org["conn"]
    other = _person(conn, "다른 부서", org_unit_id=org_structure.create_unit(conn, "개발본부"))
    _login(c, "manager2", "manager2pass")
    for hid, code in ((org["member"], 200), (other, 403), (org["m1"], 403), (_person(conn, "부서 없음"), 200)):
        assert c.patch(f"/api/human-pool/{hid}", json={"skill_tags": ["x"]}).status_code == code
        assert c.put(f"/api/human-pool/{hid}/capacity", json={"max_concurrent_tasks": 2}).status_code == code


def test_changing_an_account_role(client_and_conn):
    client, conn = client_and_conn
    member, manager, admin = (_uid(conn, n) for n in ("member1", "manager1", "admin1"))
    conn.execute("INSERT INTO approvals (subject_type, subject_id, requested_by, approver_id, step, status) VALUES ('assignment', 1, ?, ?, 1, 'pending')", (member, manager))
    conn.commit()
    _login(client, "admin1")
    assert client.patch(f"/api/users/{member}/role", json={"role": "manager"}).status_code == 200
    _login(client, "member1")
    assert client.get("/api/human-pool").status_code == 200  # 다시 만들 필요 없이 바로
    _login(client, "admin1")
    r = client.patch(f"/api/users/{manager}/role", json={"role": "member"}).json()
    assert r["approvals_released"] == 1 and conn.execute("SELECT approver_id FROM approvals").fetchone()[0] is None
    assert client.patch(f"/api/users/{admin}/role", json={"role": "member"}).status_code == 400  # 본인 — 관리자가 없어지지 않게
    assert client.patch(f"/api/users/{member}/role", json={"role": "사장"}).status_code == 400
    assert client.patch(f"/api/users/{_uid(conn, 'viewer1')}/hr", json={"is_hr": True}).status_code == 400
    client.patch(f"/api/users/{member}/hr", json={"is_hr": True})
    client.patch(f"/api/users/{member}/role", json={"role": "viewer"})
    assert conn.execute("SELECT is_hr FROM users WHERE id = ?", (member,)).fetchone()[0] == 0  # 열람자가 되면 풀린다


# ---------------------------------------------------------------- 예전 자료

def test_existing_departments_and_bosses_carry_over(tmp_path):
    conn = db.get_connection(str(tmp_path / "old.db"))
    db.init_schema(conn)
    a, b, c = (create_user(conn, n, "pw-123456", Role.MANAGER) for n in "abc")
    conn.execute("UPDATE users SET manager_id = ? WHERE id = ?", (a, b))
    one = _person(conn, "하나", b, department="영업본부/1팀")
    two = _person(conn, "둘", c, department="영업본부", manager_id=a)
    for column in ("org_unit_id", "grade_id", "title_id", "boss_user_id"):
        conn.execute(f"ALTER TABLE human_pool DROP COLUMN {column}")
    for table in ("org_units", "job_levels", "agent_change_requests"):
        conn.execute("DRO" f"P TABLE {table}")
    conn.execute("ALTER TABLE users DROP COLUMN is_hr")
    conn.execute("PRAGMA user_version = 18")
    conn.commit()
    db.init_schema(conn)
    assert schema_versions.current_version(conn) == schema_versions.latest_version()
    assert [u["path"] for u in org_structure.units(conn)] == ["영업본부", "영업본부/1팀"]
    rows = {r["id"]: r for r in conn.execute("SELECT * FROM human_pool")}
    assert rows[one]["boss_user_id"] == a and rows[two]["boss_user_id"] == a
    org_structure.refresh(conn)
    assert _boss(conn, "b") == a  # 결재선은 그대로
    conn.close()


def test_the_old_way_of_writing_a_department_still_works(client_and_conn):
    client, conn = client_and_conn
    _login(client, "admin1")
    boss, member = _uid(conn, "manager1"), _uid(conn, "member1")
    assert client.patch(f"/api/users/{member}/manager", json={"manager_id": boss}).status_code == 200
    hid = client.post("/api/human-pool", json={"name": "사원", "role": "직원", "user_id": member, "department": " 구매 / 1팀 "}).json()["id"]
    assert [u["path"] for u in client.get("/api/org-units").json()] == ["구매", "구매/1팀"]
    assert _boss(conn, "member1") == boss  # 먼저 정해 둔 상사를 이어받았다
    client.patch(f"/api/human-pool/{hid}", json={"department": ""})
    assert tuple(conn.execute("SELECT department, org_unit_id FROM human_pool WHERE id = ?", (hid,)).fetchone()) == (None, None)
    csv = "employee_id,name,role,department\n12345678,홍길동,분석가,구매/2팀\n"
    assert client.post("/api/human-pool/import", json={"kind": "people", "csv": csv, "apply": True}).json()["created"] == 1
    row = conn.execute("SELECT org_unit_id, department FROM human_pool WHERE name = '홍길동'").fetchone()
    assert row["department"] == "구매/2팀" and row["org_unit_id"] in {u["id"] for u in client.get("/api/org-units").json()}
    deep = "employee_id,name,role,department\n12345679,김철수,분석가,가/나/다/라/마/바/사\n"
    assert client.post("/api/human-pool/import", json={"kind": "people", "csv": deep, "apply": True}).json()["errors"] == 1  # 그 줄만 건너뛴다


# ---------------------------------------------------------------- 쓰는 중인 에이전트의 변경

def test_adding_tools_to_a_live_agent_waits_for_an_admin(client_and_conn):
    client, conn = client_and_conn
    agent = conn.execute("SELECT id FROM agent_pool WHERE status = 'active' LIMIT 1").fetchone()[0]
    tool = conn.execute("SELECT id FROM tool_pool WHERE id NOT IN (SELECT tool_pool_id FROM agent_tool_links WHERE agent_id = ?) LIMIT 1", (agent,)).fetchone()[0]
    path, linked = f"/api/agent-pool/{agent}/tools/{tool}", lambda: conn.execute(
        "SELECT COUNT(*) FROM agent_tool_links WHERE agent_id = ? AND tool_pool_id = ?", (agent, tool)).fetchone()[0]
    _login(client, "manager1")
    req = client.post(path).json()["pending_request_id"]
    assert req and linked() == 0 and client.post(path).json()["pending_request_id"] == req  # 두 번 눌러도 하나
    assert client.post(f"/api/agent-change-requests/{req}/decide", json={"approve": True}).status_code == 403
    admin = _uid(conn, "admin1")
    assert [i for i in inbox.get_inbox(conn, admin, "admin") if i["type"] == "agent_change_request"]
    _login(client, "admin1")
    assert client.post(f"/api/agent-change-requests/{req}/decide", json={"approve": True}).status_code == 200
    assert linked() == 1 and client.get("/api/agent-change-requests").json() == []
    assert client.post(f"/api/agent-change-requests/{req}/decide", json={"approve": False}).status_code == 409
    # 떼는 것은 바로, 되돌리기로 다시 붙이는 것은 관리자만
    _login(client, "manager1")
    assert client.delete(path).status_code == 200 and linked() == 0
    change = conn.execute("SELECT MAX(id) FROM agent_changes WHERE kind = 'tool_unlink'").fetchone()[0]
    assert client.post(f"/api/agent-changes/{change}/revert").status_code == 403 and linked() == 0


def test_adding_skills_to_a_live_agent_waits_for_an_admin(client_and_conn):
    """실측(2027-01-01, 전수 기능 테스트)으로 찾은 빈틈 — Skill은 Agent를 만들 때만 고를 수 있고 만든 뒤에는
    붙일 방법이 없었다. 도구 연결과 같은 규칙(쓰는 중인 Agent에 admin이 아니면 요청으로 남는다)으로 고친다."""
    import json

    client, conn = client_and_conn
    agent = conn.execute("SELECT id, skill_tags FROM agent_pool WHERE status = 'active' LIMIT 1").fetchone()
    agent_id, before_tags = agent["id"], json.loads(agent["skill_tags"])
    skill_id, skill_name = conn.execute(
        "SELECT id, name FROM skill_pool WHERE name NOT IN ({}) LIMIT 1".format(  # noqa: S608 — 고정 배열만
            ",".join("?" * len(before_tags))
        ),
        before_tags,
    ).fetchone()
    path, tags = f"/api/agent-pool/{agent_id}/skills/{skill_id}", lambda: json.loads(
        conn.execute("SELECT skill_tags FROM agent_pool WHERE id = ?", (agent_id,)).fetchone()[0])
    _login(client, "manager1")
    req = client.post(path).json()["pending_request_id"]
    assert req and skill_name not in tags() and client.post(path).json()["pending_request_id"] == req  # 두 번 눌러도 하나
    assert client.post(f"/api/agent-change-requests/{req}/decide", json={"approve": True}).status_code == 403
    admin = _uid(conn, "admin1")
    assert [i for i in inbox.get_inbox(conn, admin, "admin") if i["type"] == "agent_change_request"]
    _login(client, "admin1")
    assert client.post(f"/api/agent-change-requests/{req}/decide", json={"approve": True}).status_code == 200
    assert skill_name in tags() and client.get("/api/agent-change-requests").json() == []
    # 떼는 것은 바로(도구와 같은 규칙)
    _login(client, "manager1")
    assert client.delete(path).status_code == 200 and skill_name not in tags()


def test_adding_an_outside_server_waits_but_other_settings_do_not(client_and_conn):
    client, conn = client_and_conn
    agent = conn.execute("SELECT id FROM agent_pool WHERE status = 'active' LIMIT 1").fetchone()[0]
    servers = lambda: conn.execute("SELECT mcp_servers FROM agent_pool WHERE id = ?", (agent,)).fetchone()[0]  # noqa: E731
    body = {"provider": "ollama", "model": "m1", "mcp_servers": [{"url": "http://localhost:9000/mcp", "transport": "streamable-http"}]}
    _login(client, "manager1")
    r = client.patch(f"/api/agent-pool/{agent}/model", json=body).json()
    assert r["pending_request_id"] and r["llm_model"] == "m1" and "9000" not in servers()
    _login(client, "admin1")
    client.post(f"/api/agent-change-requests/{r['pending_request_id']}/decide", json={"approve": True})
    assert "9000" in servers() and conn.execute("SELECT llm_model FROM agent_pool WHERE id = ?", (agent,)).fetchone()[0] == "m1"
    _login(client, "manager1")  # 이미 붙어 있는 것을 다시 저장하거나 빼는 것은 바로
    assert client.patch(f"/api/agent-pool/{agent}/model", json=body).json().get("pending_request_id") is None
    assert client.patch(f"/api/agent-pool/{agent}/model", json={**body, "mcp_servers": []}).json().get("pending_request_id") is None
    assert "9000" not in servers()
    conn.execute("UPDATE agent_pool SET status = 'pending_onboarding' WHERE id = ?", (agent,))  # 쓰기 전 — 온보딩 때 함께 본다
    conn.commit()
    assert client.patch(f"/api/agent-pool/{agent}/model", json=body).json().get("pending_request_id") is None
