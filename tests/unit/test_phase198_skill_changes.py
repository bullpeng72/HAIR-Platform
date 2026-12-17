"""스킬 변경 기록·되돌리기와 변경 전후 테스트(2026-11-29, AI Agent 관점 2차 분석 Phase B)."""

from __future__ import annotations

from unittest.mock import patch

from hair_platform import agent_changes, agent_runtime, agent_tests, pool_registry, change_revert


def _admin(conn):
    return conn.execute("SELECT id FROM users WHERE username = 'admin1'").fetchone()[0]


def _skill(conn, name="보고서 작성 규칙"):
    admin = _admin(conn)
    pool_registry.create_skill(conn, admin, name, "보고서를 쓴다", augmentation_mode="none")
    sid = conn.execute("SELECT id FROM skill_pool WHERE name = ?", (name,)).fetchone()[0]
    return admin, sid


def test_skill_update_records_changed_fields_and_reverts(client_and_conn):
    _, conn = client_and_conn
    admin, sid = _skill(conn)
    pool_registry.update_skill(conn, admin, sid, constraints="숫자는 표로", examples="예: 3분기 매출 표")
    pool_registry.update_skill(conn, admin, sid, constraints="숫자는 표로")  # 같은 값 — 기록 안 함
    pool_registry.update_skill(conn, admin, sid, use_attachments=False)
    rows = agent_changes.list_skill_changes(conn, sid)
    assert [r["summary"] for r in rows] == ["스킬 '보고서 작성 규칙' — 첨부 사용", "스킬 '보고서 작성 규칙' — 예시, 제약사항"]
    first = rows[1]
    assert first["after_value"] == {"examples": "예: 3분기 매출 표", "constraints": "숫자는 표로"}
    assert first["verdict"]["label"] == "표본 부족"
    # 최신이 아닌 변경도 그 항목이 그 뒤 바뀌지 않았으면 되돌릴 수 있다
    change_revert.revert_skill_change(conn, admin, first["id"])
    row = conn.execute("SELECT constraints, examples, use_attachments FROM skill_pool WHERE id = ?", (sid,)).fetchone()
    assert (row["constraints"] or "", row["examples"] or "", row["use_attachments"]) == ("", "", 0)  # 다른 변경은 그대로
    latest = agent_changes.list_skill_changes(conn, sid)[0]
    assert latest["kind"] == "revert" and latest["summary"].startswith("되돌리기 — ") and not latest["revertible"]


def test_skill_revert_refused_when_superseded(client_and_conn):
    _, conn = client_and_conn
    admin, sid = _skill(conn)
    pool_registry.update_skill(conn, admin, sid, constraints="A")
    pool_registry.update_skill(conn, admin, sid, constraints="B")
    old = agent_changes.list_skill_changes(conn, sid)[1]
    try:
        change_revert.revert_skill_change(conn, admin, old["id"])
        raise AssertionError("뒤에 같은 항목이 바뀌었는데 되돌렸다")
    except ValueError as exc:
        assert str(exc) == "change_superseded"


def test_skill_quality_window_uses_agents_with_the_skill(client_and_conn):
    _, conn = client_and_conn
    admin, sid = _skill(conn, "고객 응대")
    a1 = conn.execute("INSERT INTO agent_pool (role_name, skill_tags, status) VALUES ('응대1', '[\"고객 응대\"]', 'active')").lastrowid
    conn.execute("INSERT INTO agent_pool (role_name, skill_tags, status) VALUES ('무관', '[\"다른 스킬\"]', 'active')")
    conn.commit()
    assert agent_changes.skill_agent_ids(conn, "고객 응대") == [a1]
    pool_registry.update_skill(conn, admin, sid, constraints="존댓말")
    assert agent_changes.list_skill_changes(conn, sid)[0]["agents"] == 1


def test_agent_change_shows_tests_before_and_after(client_and_conn):
    _, conn = client_and_conn
    admin = _admin(conn)
    agent = conn.execute("INSERT INTO agent_pool (role_name, skill_tags, status) VALUES ('테스트전후', '[]', 'active')").lastrowid
    conn.commit()
    agent_tests.add_case(conn, admin, agent, "요약", "요약해 주세요", [])

    class _Now:
        def add_task(self, fn, *a, **k):
            fn(*a, **k)

    def score(ratio_pass):
        def run_and_score(role, fn, **kw):
            fn()
            return {"output": "x", "gate_scores": {"A": {"passed": ratio_pass}, "B": {"passed": True}}, "tcr": 50.0}
        return run_and_score

    with patch("hair_platform.llm.call_llm", return_value="x"), \
         patch("hair_platform.agent_evaluation.run_and_score", side_effect=score(False)):
        agent_tests.start_run(conn, admin, agent, background_tasks=_Now())
    conn.execute("UPDATE agent_test_runs SET created_at = datetime('now', '-1 minute') WHERE agent_id = ?", (agent,))
    conn.commit()
    agent_runtime.set_tuning_config(conn, agent, admin, {"temperature": 0.2})
    row = agent_changes.list_changes(conn, agent)[0]
    assert row["tests"] == {"before": {"cases": 1, "attempts": 1, "errors": 0, "words_ok": 1, "avg_gate_pass_ratio": 0.5, "avg_tcr": 50.0,
                                       "pass_at_1": 0.0, "pass_all_k": 0.0},
                            "after": None, "after_running": False}
    with patch("hair_platform.llm.call_llm", return_value="x"), \
         patch("hair_platform.agent_evaluation.run_and_score", side_effect=score(True)):
        agent_tests.start_run(conn, admin, agent, background_tasks=_Now())
    assert agent_changes.list_changes(conn, agent)[0]["tests"]["after"]["avg_gate_pass_ratio"] == 1.0
    plain = conn.execute("INSERT INTO agent_pool (role_name, skill_tags, status) VALUES ('테스트없음', '[]', 'active')").lastrowid
    conn.commit()
    agent_runtime.set_tuning_config(conn, plain, admin, {"temperature": 0.3})
    assert agent_changes.list_changes(conn, plain)[0]["tests"] is None  # 테스트 요청이 없으면 칸 자체가 없다


def test_api_skill_changes_revert_and_rerun(client_and_conn):
    client, conn = client_and_conn
    admin, sid = _skill(conn, "API 스킬")
    agent = conn.execute("INSERT INTO agent_pool (role_name, skill_tags, status) VALUES ('API담당', '[\"API 스킬\"]', 'active')").lastrowid
    conn.execute("INSERT INTO agent_pool (role_name, skill_tags, status) VALUES ('API담당2', '[\"API 스킬\"]', 'active')")
    conn.commit()
    agent_tests.add_case(conn, admin, agent, "t", "요청", [])
    pool_registry.update_skill(conn, admin, sid, constraints="간결하게")
    cid = agent_changes.list_skill_changes(conn, sid)[0]["id"]
    client.post("/login", json={"username": "member1", "password": "memberpass"})
    assert client.get(f"/api/skill-pool/{sid}/changes").status_code == 403
    client.post("/login", json={"username": "manager1", "password": "managerpass"})
    assert client.get("/api/skill-pool/999999/changes").status_code == 404
    assert len(client.get(f"/api/skill-pool/{sid}/changes").json()) == 1
    with patch("hair_platform.llm.call_llm", return_value="x"), \
         patch("hair_platform.agent_evaluation.run_and_score",
               side_effect=lambda role, fn, **kw: {"output": fn(), "gate_scores": {}, "tcr": None}):
        body = client.post(f"/api/skill-pool/{sid}/rerun-tests").json()
    assert len(body["started"]) == 1 and body["skipped"][0]["reason"] == "no_cases"
    assert client.post(f"/api/skill-changes/{cid}/revert").status_code == 200
    assert client.post(f"/api/skill-changes/{cid}/revert").status_code == 409


def test_deleting_skill_purges_its_changes(client_and_conn):
    _, conn = client_and_conn
    admin, sid = _skill(conn, "지울 스킬")
    pool_registry.update_skill(conn, admin, sid, constraints="x")
    pool_registry.delete_skill(conn, admin, sid)
    assert conn.execute("SELECT COUNT(*) FROM skill_changes WHERE skill_id = ?", (sid,)).fetchone()[0] == 0
