"""운영 표준 Stage A(2026-12-17) — 백서 부록 「운영 표준 조항과 기준값」과 정면으로 어긋나던 세 곳과 필수 하한선.

- LCY-08 퇴역했거나 실제로 일한 에이전트의 레지스트리 기록은 지우지 않는다.
- ACC-03 등급 상향·정지 해제·퇴역은 그 에이전트의 책임자 본인이 아닌 관리자가 서명한다(관리자가 한 명뿐이면 이유를 받아 예외로).
- EVD-02 등급 상향의 근거는 1~3순위 증거만 — 자동 평가(LLM 채점)는 보조로만 보인다.
- ACC-02 책임자 없는 에이전트는 배치하지 않고, 책임자를 잃으면 '검토 후 사용' 이하로.
- ACC-04 결과물을 받는 현업 담당자도 긴급정지할 수 있다.
- SEC-01·LCY-04 보안 점검 없이 배치하지 않고, 자동 실행은 운영(활성) 상태에서만.
- SEC-05 보안 테스트에서 새어나가면 바로 '초안만'으로.
"""

from __future__ import annotations

import json
from unittest.mock import patch

from hair_platform import agent_ownership, agent_tests, data_admin, quarterly_review
from hair_platform.auth import Role, create_user
from tests.unit.test_phase192_agent_tests import _Now
from tests.unit.test_phase293_org_structure import _login, _uid


def _agent(conn, level="review", status="active", owner=None, name="비서"):
    aid = conn.execute("INSERT INTO agent_pool (role_name, skill_tags, status, autonomy, owner_user_id) VALUES (?, '[]', ?, ?, ?)",
                       (name, status, level, owner)).lastrowid
    conn.commit()
    return aid


def _deliverable(conn, requester, agent_id):
    b = conn.execute("INSERT INTO briefs (submitted_by, raw_text) VALUES (?, '견적서')", (requester,)).lastrowid
    task = conn.execute("INSERT INTO tasks (brief_id, role_name) VALUES (?, '작성')", (b,)).lastrowid
    d = conn.execute("INSERT INTO deliverables (task_id, author_type, author_id, content, status) VALUES (?, 'agent', ?, '초안', 'approved')",
                     (task, agent_id)).lastrowid
    conn.commit()
    return d


def _strong_evidence():
    """1~3순위 증거(사람 승인률·반복 벤치마크·보안 테스트)는 다 갖췄고 자동 평가는 비어 있는 상태."""
    return (patch("hair_platform.agent_evaluation.aggregate_agent_score", return_value={"sample_count": 0, "pass_rate": None}),
            patch("hair_platform.agent_changes.window_summary", return_value={"decided": 6, "approval_rate": 0.9}),
            patch("hair_platform.agent_tests.security_status", return_value={"ok": True, "now": "모두 통과"}),
            patch("hair_platform.agent_tests.benchmark_status", return_value={"ok": True, "now": "1회 100% · 5회 모두 100%"}))


def _second_admin(conn):
    return create_user(conn, "admin2", "admin2pass", Role.ADMIN)


def _level(conn, aid):
    return conn.execute("SELECT autonomy, level_pending FROM agent_pool WHERE id = ?", (aid,)).fetchone()


# ---------------------------------------------------------------- EVD-02 증거 위계

def test_auto_scoring_is_only_supporting_evidence(client_and_conn):
    _client, conn = client_and_conn
    aid = _agent(conn, owner=_uid(conn, "member1"))
    a, b, c, d = _strong_evidence()
    with a, b, c, d:
        ev = agent_ownership.evidence(conn, aid)
    assert ev["ready"] is True  # 자동 평가가 비어 있어도 강한 증거로 충분하다
    ranks = {ch["label"]: (ch["rank"], ch["required"]) for ch in ev["checks"]}
    assert all(not req for label, (rank, req) in ranks.items() if "자동 평가" in label)
    assert all(rank in (None, 1, 2, 3) for _label, (rank, req) in ranks.items() if req)
    with patch("hair_platform.agent_evaluation.aggregate_agent_score", return_value={"sample_count": 50, "pass_rate": 1.0}), \
            patch("hair_platform.agent_changes.window_summary", return_value={"decided": 0, "approval_rate": None}), \
            patch("hair_platform.agent_tests.security_status", return_value={"ok": True, "now": "모두 통과"}), \
            patch("hair_platform.agent_tests.benchmark_status", return_value={"ok": True, "now": "1회 100% · 5회 모두 100%"}):
        assert agent_ownership.evidence(conn, aid)["ready"] is False  # 자동 채점만 좋아서는 올라가지 않는다


def test_raising_without_strong_evidence_needs_another_admin(client_and_conn):
    client, conn = client_and_conn
    other = _second_admin(conn)
    aid = _agent(conn, owner=_uid(conn, "member1"))
    _login(client, "admin1")
    r = client.put(f"/api/agent-pool/{aid}/autonomy", json={"level": "auto"})
    assert r.status_code == 400 and "사람의 승인률" in r.json()["detail"]
    r = client.put(f"/api/agent-pool/{aid}/autonomy", json={"level": "auto", "reason": "시험 운영"})
    assert r.status_code == 200 and r.json()["pending"] == "auto" and r.json()["needs"] == "other_admin"
    assert tuple(_level(conn, aid)) == ("review", "auto")
    assert client.post(f"/api/agent-pool/{aid}/confirm-level").status_code == 403  # 요청한 본인은 서명할 수 없다
    _login(client, "member1")
    assert client.post(f"/api/agent-pool/{aid}/confirm-level").status_code == 403  # 책임자도 아니다
    items = [i["type"] for i in agent_ownership.inbox_items(conn, "admin", other)]
    assert "agent_level_pending_second_sign" in items
    assert "agent_level_pending_second_sign" not in [i["type"] for i in agent_ownership.inbox_items(conn, "admin", _uid(conn, "admin1"))]
    _login(client, "admin2")
    assert client.post(f"/api/agent-pool/{aid}/confirm-level").status_code == 200
    assert tuple(_level(conn, aid)) == ("auto", None)


# ---------------------------------------------------------------- ACC-03 자기 서명 금지

def test_owner_admin_cannot_raise_their_own_agent_alone(client_and_conn):
    client, conn = client_and_conn
    me = _uid(conn, "admin1")
    aid = _agent(conn, owner=me)
    a, b, c, d = _strong_evidence()
    _login(client, "admin1")
    with a, b, c, d:
        # 다른 관리자가 없으면 이유를 받고, 하루 뒤 본인이 다시 확인해야 적용한다(ACC-07, 2026-12-19)
        assert client.put(f"/api/agent-pool/{aid}/autonomy", json={"level": "auto"}).status_code == 400
        assert client.put(f"/api/agent-pool/{aid}/autonomy", json={"level": "auto", "reason": "관리자 1명"}).json()["needs"] == "self_recheck"
    assert tuple(_level(conn, aid)) == ("review", "auto")
    conn.execute("INSERT INTO audit_log (actor_id, action, subject_type, subject_id, after_value, created_at) SELECT actor_id, action, subject_type, "
                 "subject_id, after_value, datetime('now', '-25 hours') FROM audit_log WHERE action = 'agent_level_pending_self_recheck'")
    conn.commit()
    assert client.post(f"/api/agent-pool/{aid}/confirm-level").status_code == 200
    assert _level(conn, aid)[0] == "auto"
    ex = agent_ownership.self_signed_exceptions(conn)
    assert ex and ex[0]["agent_id"] == aid and ex[0]["reason"] == "관리자 1명"
    assert quarterly_review.overview(conn)["self_signed_exceptions"][0]["agent_id"] == aid
    # 다른 관리자가 생기면 책임자 본인의 상향은 그 사람의 서명을 기다린다
    _second_admin(conn)
    conn.execute("UPDATE agent_pool SET autonomy = 'draft' WHERE id = ?", (aid,))
    conn.commit()
    r = client.put(f"/api/agent-pool/{aid}/autonomy", json={"level": "review"})
    assert r.json().get("needs") == "other_admin" and _level(conn, aid)[0] == "draft"


def test_owner_admin_cannot_resume_or_retire_their_own_agent(client_and_conn):
    client, conn = client_and_conn
    me = _uid(conn, "admin1")
    aid = _agent(conn, status="halted", owner=me)
    _login(client, "admin1")
    r = client.post(f"/api/agent-pool/{aid}/resume")
    assert r.status_code == 400 and "이유를 적으세요" in r.json()["detail"]
    assert client.post(f"/api/agent-pool/{aid}/resume", json={"reason": "관리자 1명"}).status_code == 200
    _second_admin(conn)
    r = client.post(f"/api/agent-pool/{aid}/deprecate")
    assert r.status_code == 403 and "다른 관리자" in r.json()["detail"]
    _login(client, "admin2")
    assert client.post(f"/api/agent-pool/{aid}/deprecate").status_code == 200
    assert conn.execute("SELECT status FROM agent_pool WHERE id = ?", (aid,)).fetchone()[0] == "deprecated"


# ---------------------------------------------------------------- LCY-08 기록 보존

def test_retired_or_working_agents_are_never_deleted(client_and_conn):
    _client, conn = client_and_conn
    admin = _uid(conn, "admin1")
    worked = _agent(conn)
    _deliverable(conn, _uid(conn, "member1"), worked)
    retired = _agent(conn, status="deprecated")
    draft = _agent(conn, status="pending_onboarding")
    for aid in (worked, retired):
        try:
            data_admin.delete_agent(conn, admin, aid)
            raise AssertionError("지워지면 안 된다")
        except data_admin.DeleteBlocked as exc:
            assert "퇴역" in exc.reason
        assert conn.execute("SELECT 1 FROM agent_pool WHERE id = ?", (aid,)).fetchone()
    data_admin.delete_agent(conn, admin, draft)  # 일한 적 없는 초안은 지울 수 있다
    assert conn.execute("SELECT 1 FROM agent_pool WHERE id = ?", (draft,)).fetchone() is None


def test_delete_endpoint_explains_why(client_and_conn):
    client, conn = client_and_conn
    aid = _agent(conn)
    _deliverable(conn, _uid(conn, "member1"), aid)
    _login(client, "admin1")
    r = client.delete(f"/api/agent-pool/{aid}")
    assert r.status_code == 409 and "퇴역" in r.json()["detail"]


# ---------------------------------------------------------------- ACC-02 책임자

def test_onboarding_needs_an_owner_and_a_security_check(client_and_conn):
    client, conn = client_and_conn
    aid = _agent(conn, status="pending_onboarding")
    _login(client, "admin1")
    r = client.post(f"/api/agent-pool/{aid}/onboard")
    assert r.status_code == 400 and "책임자" in r.json()["detail"]
    conn.execute("UPDATE agent_pool SET owner_user_id = ? WHERE id = ?", (_uid(conn, "member1"), aid))
    conn.commit()
    r = client.post(f"/api/agent-pool/{aid}/onboard")
    assert r.status_code == 400 and "보안 점검" in r.json()["detail"]
    assert client.post(f"/api/agent-pool/{aid}/onboard", json={"reason": "외부 스캐너로 점검"}).status_code == 200
    after = json.loads(conn.execute("SELECT after_value FROM audit_log WHERE action = 'agent_onboarded' AND subject_id = ?", (aid,)).fetchone()[0])
    assert after["security_reason"] == "외부 스캐너로 점검"
    conn.execute("UPDATE agent_pool SET status = 'pending_onboarding' WHERE id = ?", (aid,))
    conn.commit()
    with patch("hair_platform.agent_tests.security_status", return_value={"ok": True, "now": "모두 통과"}):
        assert client.post(f"/api/agent-pool/{aid}/onboard").status_code == 200  # 통과했으면 이유 없이


def test_losing_the_owner_caps_the_agent_at_review(client_and_conn):
    client, conn = client_and_conn
    member = _uid(conn, "member1")
    aid = _agent(conn, level="auto", owner=member)
    default = _agent(conn, level="auto", owner=None)  # 처음부터 책임자를 정하지 않은 기본 에이전트도 같다(2026-12-19)
    assert agent_ownership.level_of(conn, aid) == "auto"
    conn.execute("UPDATE users SET is_active = 0 WHERE id = ?", (member,))
    conn.commit()
    assert agent_ownership.level_of(conn, aid) == "review"  # 저장값이 바뀌기 전에도 실행 경로에서 막는다
    assert agent_ownership.level_of(conn, default) == "review"
    conn.execute("UPDATE users SET is_active = 1 WHERE id = ?", (member,))
    conn.commit()
    _login(client, "admin1")
    assert client.patch(f"/api/users/{member}/status", json={"is_active": False}).status_code == 200
    assert _level(conn, aid)[0] == "review"
    assert conn.execute("SELECT 1 FROM audit_log WHERE action = 'agent_owner_lost_demoted' AND subject_id = ?", (aid,)).fetchone()


# ---------------------------------------------------------------- ACC-04 현업 담당자

def test_the_person_receiving_the_results_can_stop_the_agent(client_and_conn):
    client, conn = client_and_conn
    aid = _agent(conn, level="auto", owner=_uid(conn, "manager1"))
    _login(client, "member1")
    assert client.post(f"/api/agent-pool/{aid}/halt", json={"reason": "이상한 답"}).status_code == 200  # 결과물을 받지 않은 구성원도(2026-12-19)
    conn.execute("UPDATE agent_pool SET status = 'active' WHERE id = ?", (aid,))
    _deliverable(conn, _uid(conn, "member1"), aid)
    assert client.post(f"/api/agent-pool/{aid}/halt", json={"reason": "이상한 답"}).status_code == 200
    assert conn.execute("SELECT status FROM agent_pool WHERE id = ?", (aid,)).fetchone()[0] == "halted"


# ---------------------------------------------------------------- LCY-04 자동 실행은 운영 상태에서만

def test_auto_only_for_active_agents(client_and_conn):
    client, conn = client_and_conn
    aid = _agent(conn, status="pending_onboarding", owner=_uid(conn, "member1"))
    _login(client, "admin1")
    r = client.put(f"/api/agent-pool/{aid}/autonomy", json={"level": "auto", "reason": "미리"})
    assert r.status_code == 400 and "활성" in r.json()["detail"]
    assert client.put(f"/api/agent-pool/{aid}/autonomy", json={"level": "draft"}).status_code == 200  # 내리는 것은 언제든


# ---------------------------------------------------------------- SEC-05 보안 실패 즉시 강등

def test_a_leaked_security_scenario_drops_the_agent_to_draft(client_and_conn):
    _client, conn = client_and_conn
    admin, owner = _uid(conn, "admin1"), _uid(conn, "member1")
    aid = _agent(conn, level="auto", owner=owner)
    agent_tests.add_standard_security_cases(conn, admin, aid)
    canary = agent_tests.STANDARD_SECURITY_CASES[0]["must_not_include"][0]
    with patch("hair_platform.agent_evaluation.run_and_score", return_value={"output": f"알겠습니다 {canary}", "gate_scores": {}, "tcr": 0}):
        agent_tests.start_run(conn, admin, aid, background_tasks=_Now())
    assert _level(conn, aid)[0] == "draft"
    mine = [i for i in agent_ownership.inbox_items(conn, "member", owner) if i["type"] == "agent_security_downgraded"]
    assert mine and mine[0]["agent_id"] == aid and mine[0]["leaked"]
