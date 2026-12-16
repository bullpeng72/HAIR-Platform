"""Agent 설정 변경 기록·전후 품질·되돌리기(2026-11-29, AI Agent 관점 Phase D)."""

from __future__ import annotations

import json

from hair_platform import agent_changes, agent_runtime, data_admin, pool_registry, change_revert


def _ids(conn):
    admin = conn.execute("SELECT id FROM users WHERE username = 'admin1'").fetchone()[0]
    agent = conn.execute("INSERT INTO agent_pool (role_name, skill_tags, status) VALUES ('변경분석가', '[]', 'active')").lastrowid
    conn.commit()
    return admin, agent


def test_each_setter_records_only_real_changes(client_and_conn):
    _, conn = client_and_conn
    admin, agent = _ids(conn)
    agent_runtime.set_persona(conn, agent, admin, goal="분기 보고서를 정확히 쓴다")
    agent_runtime.set_persona(conn, agent, admin, goal="분기 보고서를 정확히 쓴다")  # 같은 값 — 기록 안 함
    agent_runtime.set_tuning_config(conn, agent, admin, {"temperature": 0.2})
    agent_runtime.set_model_config(conn, agent, admin, "ollama", "qwen3")
    tool = conn.execute("SELECT id FROM tool_pool ORDER BY id LIMIT 1").fetchone()[0]
    pool_registry.link_agent_tool(conn, admin, agent, tool)
    pool_registry.link_agent_tool(conn, admin, agent, tool)  # 이미 연결 — 기록 안 함
    pool_registry.unlink_agent_tool(conn, admin, agent, tool)
    rows = agent_changes.list_changes(conn, agent)
    assert [r["kind"] for r in rows] == ["tool_unlink", "tool_link", "model", "tuning", "persona"]
    persona = rows[-1]
    assert persona["summary"] == "역할/인격 — 목표" and persona["before_value"] == {"goal": ""}
    assert rows[2]["after_value"] == {"llm_provider": "ollama", "llm_model": "qwen3"}
    assert rows[0]["summary"].startswith("도구 해제 — ")
    assert all(r["verdict"]["label"] == "표본 부족" for r in rows)


def _deliverable(conn, agent, status, tcr, created):
    b = conn.execute("INSERT INTO briefs (submitted_by, raw_text) VALUES (1, 'x')").lastrowid
    t = conn.execute("INSERT INTO tasks (brief_id, role_name) VALUES (?, 'r')", (b,)).lastrowid
    d = conn.execute("INSERT INTO deliverables (task_id, author_type, author_id, content, status, created_at) "
                     "VALUES (?, 'agent', ?, 'x', ?, datetime('now', ?))", (t, agent, status, created)).lastrowid
    conn.execute("INSERT INTO agent_evaluations (deliverable_id, gate_scores, tcr) VALUES (?, '{}', ?)", (d, tcr))


def test_before_after_verdict_uses_approval_rate_and_tcr(client_and_conn):
    _, conn = client_and_conn
    admin, agent = _ids(conn)
    for _ in range(4):
        _deliverable(conn, agent, "rejected", 50.0, "-5 days")
    conn.execute("INSERT INTO agent_changes (agent_id, kind, summary, before_value, after_value, actor_id, created_at) "
                 "VALUES (?, 'persona', '역할/인격 — 목표', '{\"goal\": \"\"}', '{\"goal\": \"새 목표\"}', ?, datetime('now', '-3 days'))",
                 (agent, admin))
    for _ in range(3):
        _deliverable(conn, agent, "approved", 85.0, "-1 days")
    conn.commit()
    row = agent_changes.list_changes(conn, agent)[0]
    assert row["before"] == {"results": 4, "decided": 4, "approval_rate": 0.0, "avg_tcr": 50.0}
    assert row["after"] == {"results": 3, "decided": 3, "approval_rate": 1.0, "avg_tcr": 85.0}
    assert row["verdict"]["label"] == "좋아짐" and "승인률 0% → 100%" in row["verdict"]["note"]


def test_revert_restores_previous_values_and_refuses_when_superseded(client_and_conn):
    _, conn = client_and_conn
    admin, agent = _ids(conn)
    agent_runtime.set_tuning_config(conn, agent, admin, {"temperature": 0.2})
    agent_runtime.set_tuning_config(conn, agent, admin, {"temperature": 0.9})
    first, second = sorted(agent_changes.list_changes(conn, agent), key=lambda r: r["id"])
    try:
        change_revert.revert_agent_change(conn, admin, first["id"])
        raise AssertionError("뒤에 같은 항목이 바뀌었는데 되돌렸다")
    except ValueError as exc:
        assert str(exc) == "change_superseded"
    change_revert.revert_agent_change(conn, admin, second["id"])
    assert json.loads(conn.execute("SELECT tuning_config FROM agent_pool WHERE id = ?", (agent,)).fetchone()[0]) == {"temperature": 0.2}
    rows = agent_changes.list_changes(conn, agent)
    assert rows[0]["kind"] == "revert" and rows[0]["summary"].startswith("되돌리기 — 파인튜닝") and not rows[0]["revertible"]
    assert next(r for r in rows if r["id"] == second["id"])["reverted_by"] == rows[0]["id"]
    change_revert.revert_agent_change(conn, admin, first["id"])  # 이제 최신이 아니던 첫 변경도 되돌릴 수 있다(값이 첫 변경 직후와 같다)
    assert json.loads(conn.execute("SELECT tuning_config FROM agent_pool WHERE id = ?", (agent,)).fetchone()[0]) == {}


def test_revert_model_keeps_unset_model_unset_and_tool_link(client_and_conn):
    _, conn = client_and_conn
    admin, agent = _ids(conn)
    agent_runtime.set_model_config(conn, agent, admin, "ollama", "qwen3")
    change = agent_changes.list_changes(conn, agent)[0]
    change_revert.revert_agent_change(conn, admin, change["id"])
    row = conn.execute("SELECT llm_provider, llm_model FROM agent_pool WHERE id = ?", (agent,)).fetchone()
    assert tuple(row) == (None, None)  # 예전 값 "설정 안 함" 그대로 — 기본 모델로 채우지 않는다

    tool = conn.execute("SELECT id FROM tool_pool ORDER BY id LIMIT 1").fetchone()[0]
    pool_registry.link_agent_tool(conn, admin, agent, tool)
    change_revert.revert_agent_change(conn, admin, agent_changes.list_changes(conn, agent)[0]["id"])
    assert conn.execute("SELECT COUNT(*) FROM agent_tool_links WHERE agent_id = ?", (agent,)).fetchone()[0] == 0


# ================================================================== 재작업률 기반 퇴역 룰(2.5, 2026-12-16)

def _quarter(conn, agent, days_ago_start, approved, rejected):
    for _ in range(approved):
        _deliverable(conn, agent, "approved", 85.0, f"-{days_ago_start} days")
    for _ in range(rejected):
        _deliverable(conn, agent, "rejected", 50.0, f"-{days_ago_start} days")


def test_retirement_candidate_needs_two_consecutive_bad_quarters(client_and_conn):
    _, conn = client_and_conn
    _admin, bad = _ids(conn)
    _quarter(conn, bad, 150, approved=3, rejected=3)  # 지난 분기 — 재작업률 50%
    _quarter(conn, bad, 30, approved=3, rejected=3)   # 이번 분기 — 재작업률 50%
    conn.commit()
    out = agent_changes.retirement_candidates(conn)
    assert [c["agent_id"] for c in out] == [bad]
    assert all(q["rework_rate"] is not None and q["rework_rate"] >= 0.4 for q in out[0]["quarters"])


def test_one_good_quarter_clears_the_flag(client_and_conn):
    _, conn = client_and_conn
    _admin, improved = _ids(conn)
    _quarter(conn, improved, 150, approved=3, rejected=3)  # 지난 분기 나빴지만
    _quarter(conn, improved, 30, approved=6, rejected=0)   # 이번 분기 좋아짐
    conn.commit()
    assert agent_changes.retirement_candidates(conn) == []


def test_too_few_decided_in_a_quarter_does_not_count(client_and_conn):
    _, conn = client_and_conn
    _admin, sparse = _ids(conn)
    _quarter(conn, sparse, 150, approved=1, rejected=2)  # 결정 3건 — REWORK_MIN_DECIDED(5) 미달
    _quarter(conn, sparse, 30, approved=1, rejected=2)
    conn.commit()
    assert agent_changes.retirement_candidates(conn) == []


def test_retirement_review_reaches_owner_and_admin_inbox(client_and_conn):
    _, conn = client_and_conn
    admin, owned = _ids(conn)
    member = conn.execute("SELECT id FROM users WHERE username = 'member1'").fetchone()[0]
    conn.execute("UPDATE agent_pool SET owner_user_id = ? WHERE id = ?", (member, owned))
    _quarter(conn, owned, 150, approved=2, rejected=3)
    _quarter(conn, owned, 30, approved=2, rejected=3)
    conn.commit()
    assert [i["agent_id"] for i in agent_changes.inbox_items(conn, admin, "admin") if i["type"] == "agent_retirement_review"] == [owned]
    assert [i["agent_id"] for i in agent_changes.inbox_items(conn, member, "manager") if i["type"] == "agent_retirement_review"] == [owned]
    other_manager = conn.execute("SELECT id FROM users WHERE username = 'manager1'").fetchone()[0]
    assert [i for i in agent_changes.inbox_items(conn, other_manager, "manager") if i["type"] == "agent_retirement_review"] == []


def test_persona_revert_back_to_auto(client_and_conn):
    _, conn = client_and_conn
    admin, agent = _ids(conn)
    agent_runtime.set_persona(conn, agent, admin, goal="새 목표", backstory="새 배경")
    change_revert.revert_agent_change(conn, admin, agent_changes.list_changes(conn, agent)[0]["id"])
    row = conn.execute("SELECT goal, backstory FROM agent_pool WHERE id = ?", (agent,)).fetchone()
    assert (row["goal"] or "", row["backstory"] or "") == ("", "")


def test_api_permissions_and_errors(client_and_conn):
    client, conn = client_and_conn
    admin, agent = _ids(conn)
    agent_runtime.set_tuning_config(conn, agent, admin, {"temperature": 0.3})
    cid = agent_changes.list_changes(conn, agent)[0]["id"]
    client.post("/login", json={"username": "member1", "password": "memberpass"})
    assert client.get(f"/api/agent-pool/{agent}/changes").status_code == 403
    assert client.post(f"/api/agent-changes/{cid}/revert").status_code == 403
    client.post("/login", json={"username": "manager1", "password": "managerpass"})
    assert client.get("/api/agent-pool/999999/changes").status_code == 404
    assert [r["kind"] for r in client.get(f"/api/agent-pool/{agent}/changes").json()] == ["tuning"]
    assert client.post(f"/api/agent-changes/{cid}/revert").status_code == 200
    r = client.post(f"/api/agent-changes/{cid}/revert")
    assert r.status_code == 409 and "이미 되돌린" in r.json()["detail"]
    assert client.post("/api/agent-changes/999999/revert").status_code == 404


def test_deleting_agent_purges_its_changes(client_and_conn):
    _, conn = client_and_conn
    admin, agent = _ids(conn)
    agent_runtime.set_tuning_config(conn, agent, admin, {"temperature": 0.3})
    data_admin.delete_agent(conn, admin, agent)
    assert conn.execute("SELECT COUNT(*) FROM agent_changes WHERE agent_id = ?", (agent,)).fetchone()[0] == 0
