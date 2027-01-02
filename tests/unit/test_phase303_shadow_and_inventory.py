"""Stage 3 및 이후 — 섀도 모드(2.2)·자율등급 세분화(5.1)·리스크 등급별 게이트(5.2)·중앙 인벤토리(1.1)·
자기요청승인금지 감사 강화(5.3)·이중 확인 체계 확장(3.2)·배치 전 검증(3.1), 2026-12-16."""

from __future__ import annotations

from unittest.mock import patch

import pytest

from hair_platform import agent_ownership, approvals, asset_inventory, incident_postmortem, quarterly_review, run_outcomes
from tests.unit.test_phase293_org_structure import _uid  # noqa: F401 — 픽스처


def _user(conn, uid):
    return conn.execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone()


def _agent(conn, level="review", owner=None, risk_tier="low", name="비서"):
    aid = conn.execute(
        "INSERT INTO agent_pool (role_name, skill_tags, status, autonomy, owner_user_id, risk_tier) "
        "VALUES (?, '[]', 'active', ?, ?, ?)",
        (name, level, owner, risk_tier),
    ).lastrowid
    conn.commit()
    return aid


def _task(conn):
    admin = conn.execute("SELECT id FROM users WHERE username = 'admin1'").fetchone()[0]
    brief = conn.execute("INSERT INTO briefs (submitted_by, raw_text) VALUES (?, '실적 보고')", (admin,)).lastrowid
    task = conn.execute("INSERT INTO tasks (brief_id, role_name) VALUES (?, '실적 보고서 작성자')", (brief,)).lastrowid
    conn.commit()
    return task


def _deliverable(conn, task, author_id, status="pending_review"):
    did = conn.execute(
        "INSERT INTO deliverables (task_id, author_type, author_id, content, status) VALUES (?, 'agent', ?, '내용', ?)",
        (task, author_id, status),
    ).lastrowid
    conn.commit()
    return did


# ---------- 2.2 섀도 모드 ----------

def test_shadow_deliverable_gets_no_approval_chain_and_stays_draft(client_and_conn):
    _client, conn = client_and_conn
    aid = _agent(conn, "shadow")
    task = _task(conn)
    did = _deliverable(conn, task, aid, status="pending_review")
    admin = conn.execute("SELECT id FROM users WHERE username = 'admin1'").fetchone()[0]

    ids = approvals.create_approval_chain(conn, admin, "deliverable", did)

    assert ids == []
    row = conn.execute("SELECT status, is_shadow FROM deliverables WHERE id = ?", (did,)).fetchone()
    assert row["status"] == "draft" and row["is_shadow"] == 1
    assert conn.execute("SELECT 1 FROM approvals WHERE subject_type = 'deliverable' AND subject_id = ?", (did,)).fetchone() is None


def test_non_shadow_deliverable_still_gets_a_chain(client_and_conn):
    _client, conn = client_and_conn
    aid = _agent(conn, "auto")
    task = _task(conn)
    did = _deliverable(conn, task, aid, status="pending_review")
    admin = conn.execute("SELECT id FROM users WHERE username = 'admin1'").fetchone()[0]

    ids = approvals.create_approval_chain(conn, admin, "deliverable", did)

    assert len(ids) == 1
    row = conn.execute("SELECT status, is_shadow FROM deliverables WHERE id = ?", (did,)).fetchone()
    assert row["status"] == "pending_review" and row["is_shadow"] == 0


# ---------- 5.1 자율 등급 세분화(shadow가 draft·review 사이) ----------

def test_shadow_rank_sits_between_draft_and_review(client_and_conn):
    assert list(agent_ownership.LEVELS) == ["draft", "shadow", "review", "auto"]
    assert agent_ownership._RANK["draft"] < agent_ownership._RANK["shadow"] < agent_ownership._RANK["review"] < agent_ownership._RANK["auto"]


def test_admin_can_raise_a_fresh_agent_straight_to_shadow(client_and_conn):
    """shadow는 증거 없는 신규 에이전트를 위한 단계라 evidence 확인 없이 admin이 바로 올릴 수 있다."""
    _client, conn = client_and_conn
    aid = _agent(conn, "draft")
    admin = _user(conn, _uid(conn, "admin1"))

    out = agent_ownership.set_level(conn, admin, aid, "shadow")

    assert out == {"id": aid, "autonomy": "shadow"}


# ---------- 5.2 리스크 등급별 게이트 ----------

def test_admin_raising_a_high_risk_agent_waits_for_owner_confirmation(client_and_conn):
    _client, conn = client_and_conn
    member = _uid(conn, "member1")
    aid = _agent(conn, "review", owner=member, risk_tier="high")
    admin = _user(conn, _uid(conn, "admin1"))

    out = agent_ownership.set_level(conn, admin, aid, "auto", reason="성적 좋음")

    assert out == {"id": aid, "autonomy": "review", "pending": "auto"}
    row = conn.execute("SELECT autonomy, level_pending FROM agent_pool WHERE id = ?", (aid,)).fetchone()
    assert row["autonomy"] == "review" and row["level_pending"] == "auto"
    assert conn.execute("SELECT 1 FROM audit_log WHERE action = 'agent_level_pending_owner_confirm' AND subject_id = ?", (aid,)).fetchone()


def test_owner_confirms_and_the_level_actually_applies(client_and_conn):
    _client, conn = client_and_conn
    member = _uid(conn, "member1")
    aid = _agent(conn, "review", owner=member, risk_tier="high")
    admin = _user(conn, _uid(conn, "admin1"))
    agent_ownership.set_level(conn, admin, aid, "auto", reason="성적 좋음")

    out = agent_ownership.confirm_pending_level(conn, _user(conn, member), aid)

    assert out == {"id": aid, "autonomy": "auto"}
    row = conn.execute("SELECT autonomy, level_pending FROM agent_pool WHERE id = ?", (aid,)).fetchone()
    assert row["autonomy"] == "auto" and row["level_pending"] is None


def test_someone_else_cannot_confirm_the_pending_level(client_and_conn):
    _client, conn = client_and_conn
    member, other = _uid(conn, "member1"), _uid(conn, "manager1")
    aid = _agent(conn, "review", owner=member, risk_tier="high")
    admin = _user(conn, _uid(conn, "admin1"))
    agent_ownership.set_level(conn, admin, aid, "auto", reason="성적 좋음")

    try:
        agent_ownership.confirm_pending_level(conn, _user(conn, other), aid)
        raise AssertionError("예외가 나야 합니다")
    except PermissionError:
        pass


def test_lone_admin_owner_cannot_put_a_high_risk_agent_on_auto(client_and_conn):
    """관리자가 한 명뿐이고 그 사람이 책임자면 고위험은 자동 실행으로 올리지 못한다(ACC-07, 2026-12-19 — 예전엔 이유만 적으면 됐다).
    다른 관리자가 있으면 그 사람의 서명을 기다린다(test_phase305)."""
    _client, conn = client_and_conn
    admin_id = _uid(conn, "admin1")
    aid = _agent(conn, "review", owner=admin_id, risk_tier="high")
    admin = _user(conn, admin_id)

    try:
        agent_ownership.set_level(conn, admin, aid, "auto", reason="성적 좋음")
        raise AssertionError("예외가 나야 합니다")
    except ValueError as exc:
        assert "고위험" in str(exc)
    assert agent_ownership.set_level(conn, admin, _agent(conn, "draft", owner=admin_id), "shadow", reason="관찰부터")["needs"] == "self_recheck"


def test_pending_level_reaches_only_the_owners_inbox(client_and_conn):
    _client, conn = client_and_conn
    member, other = _uid(conn, "member1"), _uid(conn, "manager1")
    aid = _agent(conn, "review", owner=member, risk_tier="high")
    admin = _user(conn, _uid(conn, "admin1"))
    agent_ownership.set_level(conn, admin, aid, "auto", reason="성적 좋음")

    mine = [i for i in agent_ownership.inbox_items(conn, "member", member) if i["type"] == "agent_level_pending_confirm"]
    others = [i for i in agent_ownership.inbox_items(conn, "manager", other) if i["type"] == "agent_level_pending_confirm"]
    assert mine and mine[0]["agent_id"] == aid and mine[0]["level"] == "auto"
    assert others == []


# ---------- 1.1 중앙 인벤토리 ----------

def test_asset_inventory_cross_lists_agents_tools_and_models_with_risk_tier(client_and_conn):
    _client, conn = client_and_conn
    _agent(conn, "auto", risk_tier="high", name="고위험봇")
    conn.execute("UPDATE tool_pool SET risk_tier = 'high' WHERE id = (SELECT id FROM tool_pool LIMIT 1)")
    conn.commit()

    out = asset_inventory.overview(conn)

    assert any(a["name"] == "고위험봇" and a["risk_tier"] == "high" for a in out["agents"])
    assert "tools" in out and "models" in out
    assert out["high_risk_count"] >= 1


# ---------- 5.3 자기요청승인금지 예외의 감사 강화 ----------

def _login(client, username, password):
    token = client.post("/login", json={"username": username, "password": password}).json()["token"]
    client.headers["Authorization"] = "Bearer " + token


@pytest.mark.usefixtures("ai_approval_required")
def test_sole_approver_exceptions_reach_the_quarterly_review(client_and_conn):
    client, conn = client_and_conn
    conn.execute("UPDATE users SET is_active = 0 WHERE username = 'manager1'")  # 결정할 수 있는 사람이 admin1뿐
    conn.commit()
    _login(client, "admin1", "adminpass")
    brief = client.post("/api/briefs", json={"raw_text": "결재 교착 점검"}).json()["id"]
    task = client.post(f"/api/briefs/{brief}/tasks",
                       json={"tasks": [{"role_name": "보고서 작성", "required_skills": []}]}).json()["tasks"][0]["id"]
    aid = conn.execute("INSERT INTO agent_pool (role_name, skill_tags, status) VALUES ('보고서 작성', '[]', 'active')").lastrowid
    conn.commit()
    r = client.post(f"/api/tasks/{task}/assignments", json={"resource_type": "agent", "resource_id": aid})
    assert r.status_code == 201, r.text
    approval_id = conn.execute("SELECT id FROM approvals WHERE subject_type = 'assignment' AND status = 'pending' "
                               "ORDER BY id DESC LIMIT 1").fetchone()[0]
    assert client.post(f"/api/approvals/{approval_id}/decide", json={"approve": True}).status_code == 200

    out = run_outcomes.sole_approver_exceptions(conn)
    assert out and out[0]["approval_id"] == approval_id and out[0]["actor_name"] == "admin1"
    assert quarterly_review.overview(conn)["sole_approver_exceptions"] == out


# ---------- 3.2 벤더/역할 간 이중 확인 체계 확장 ----------

def _insert_old_halt(conn, agent_id, hours_ago, by):
    """audit_log는 append-only(UPDATE 금지)라 `halt()`로 만든 뒤 시각만 고치지 못한다 — 처음부터 그 시각으로 넣는다."""
    conn.execute("UPDATE agent_pool SET status = 'halted' WHERE id = ?", (agent_id,))
    conn.execute(
        "INSERT INTO audit_log (actor_id, action, subject_type, subject_id, after_value, created_at) "
        "VALUES (?, 'agent_halted', 'agent_pool', ?, '{}', datetime('now', ?))",
        (by, agent_id, f"-{hours_ago} hours"))
    conn.commit()


def test_cross_check_rejects_the_same_person_who_acted(client_and_conn):
    _client, conn = client_and_conn
    aid = _agent(conn, "auto")
    admin = _user(conn, _uid(conn, "admin1"))
    agent_ownership.halt(conn, admin, aid, "의심스러운 산출물")

    try:
        agent_ownership.cross_check(conn, admin, aid, "agent_halted")
        raise AssertionError("예외가 나야 합니다")
    except PermissionError:
        pass


def test_cross_check_by_a_different_person_is_recorded(client_and_conn):
    _client, conn = client_and_conn
    aid = _agent(conn, "auto")
    admin = _user(conn, _uid(conn, "admin1"))
    manager = _user(conn, _uid(conn, "manager1"))
    agent_ownership.halt(conn, admin, aid, "의심스러운 산출물")

    out = agent_ownership.cross_check(conn, manager, aid, "agent_halted")

    assert out == {"id": aid, "cross_checked": "agent_halted"}
    assert conn.execute("SELECT 1 FROM audit_log WHERE action = 'agent_action_cross_checked' AND subject_id = ?", (aid,)).fetchone()


def test_cross_check_is_not_recorded_twice_for_the_same_action(client_and_conn):
    """실측(2027-01-02) — 인박스 카드는 재확인 즉시 사라지지만, API를 직접 두 번 부르면 같은 재확인이 감사로그에
    중복 적재됐다(기능 영향은 없어도 조사를 혼란스럽게 한다)."""
    _client, conn = client_and_conn
    aid = _agent(conn, "auto")
    admin = _user(conn, _uid(conn, "admin1"))
    manager = _user(conn, _uid(conn, "manager1"))
    agent_ownership.halt(conn, admin, aid, "의심스러운 산출물")
    agent_ownership.cross_check(conn, manager, aid, "agent_halted")

    with pytest.raises(ValueError, match="이미 재확인"):
        agent_ownership.cross_check(conn, manager, aid, "agent_halted")

    rows = conn.execute("SELECT COUNT(*) AS n FROM audit_log WHERE action = 'agent_action_cross_checked' AND subject_id = ?", (aid,)).fetchone()
    assert rows["n"] == 1


def test_overdue_cross_checks_only_lists_unconfirmed_halts_past_24h(client_and_conn):
    _client, conn = client_and_conn
    recent = _agent(conn, "auto", name="최근 긴급정지")
    overdue = _agent(conn, "auto", name="방치된 긴급정지")
    confirmed = _agent(conn, "auto", name="재확인된 긴급정지")
    resumed = _agent(conn, "auto", name="재개된 긴급정지")
    admin_id = _uid(conn, "admin1")
    admin, manager = _user(conn, admin_id), _user(conn, _uid(conn, "manager1"))
    _insert_old_halt(conn, recent, 1, admin_id)
    for aid in (overdue, confirmed, resumed):
        _insert_old_halt(conn, aid, 25, admin_id)
    agent_ownership.cross_check(conn, manager, confirmed, "agent_halted")
    agent_ownership.resume(conn, admin, resumed)

    out = agent_ownership.overdue_cross_checks(conn)

    ids = {c["agent_id"] for c in out}
    assert ids == {overdue}


# ---------- 3.1 배치 전 검증 절차(보안 레드팀을 온보딩 체크리스트에) ----------

def _login2(client, username, password):
    token = client.post("/login", json={"username": username, "password": password}).json()["token"]
    client.headers["Authorization"] = "Bearer " + token


def test_agent_pool_list_carries_security_status_for_every_status(client_and_conn):
    """목록에서 "검사했는지"가 온보딩 대기만 구분되고 활성 에이전트는 구분되지 않았다(2026-12-21,
    "보안 점검을 한 에이전트와 하지 않은 에이전트가 UI로 구분되지 않아") — 이제 상태와 무관하게 늘 내려온다."""
    client, conn = client_and_conn
    pending = conn.execute("INSERT INTO agent_pool (role_name, skill_tags, status) VALUES ('보안 점검', '[]', 'pending_onboarding')").lastrowid
    active = _agent(conn, name="이미 온보딩됨")
    _login2(client, "admin1", "adminpass")

    rows = {r["id"]: r for r in client.get("/api/agent-pool").json()}

    assert rows[pending]["security_status"] == {"ok": False, "now": "시나리오 없음", "at": None, "model": None, "stale": False}
    assert rows[active]["security_status"] == {"ok": False, "now": "시나리오 없음", "at": None, "model": None, "stale": False}


# ---------- 3.5 사고 대응 프로세스 ----------

def test_postmortem_requires_a_prior_halt(client_and_conn):
    _client, conn = client_and_conn
    aid = _agent(conn)
    admin = _user(conn, _uid(conn, "admin1"))

    try:
        incident_postmortem.create_postmortem(conn, admin, aid, "보안", "요약", "방지책")
        raise AssertionError("예외가 나야 합니다")
    except LookupError:
        pass


def test_postmortem_rejects_unknown_category(client_and_conn):
    _client, conn = client_and_conn
    aid = _agent(conn)
    admin = _user(conn, _uid(conn, "admin1"))
    agent_ownership.halt(conn, admin, aid, "의심스러운 산출물")

    try:
        incident_postmortem.create_postmortem(conn, admin, aid, "날씨", "요약", "방지책")
        raise AssertionError("예외가 나야 합니다")
    except ValueError:
        pass


def test_postmortem_created_after_halt_clears_it_from_missing_and_lists_it(client_and_conn):
    _client, conn = client_and_conn
    aid = _agent(conn, name="사고 에이전트")
    admin = _user(conn, _uid(conn, "admin1"))
    agent_ownership.halt(conn, admin, aid, "의심스러운 산출물")

    assert any(m["agent_id"] == aid for m in incident_postmortem.missing_postmortems(conn))

    out = incident_postmortem.create_postmortem(conn, admin, aid, "보안", "프롬프트 인젝션으로 추정", "레드팀 시나리오 추가")

    assert out["category"] == "보안"
    assert not any(m["agent_id"] == aid for m in incident_postmortem.missing_postmortems(conn))
    listed = incident_postmortem.list_for_agent(conn, aid)
    assert listed and listed[0]["category"] == "보안" and listed[0]["prevention"] == "레드팀 시나리오 추가"
    assert quarterly_review.overview(conn)["missing_postmortems"] == incident_postmortem.missing_postmortems(conn)


# ---------- section 6 — 거짓 조직기억 방지(독립 프로젝트 2건 확인) ----------

def _fake_embed(text, provider=None, model=None):
    return (provider or "openai", model or "text-embedding-3-small", [1.0, 0.0, 0.1])


def _register(conn, submission_id):
    from hair_platform import knowledge_submissions

    with patch("hair_platform.vectorstore.resolve_default_provider_and_model",
              return_value=("ollama", "mxbai-embed-large:latest")), \
            patch("hair_platform.vectorstore.embed_text", side_effect=_fake_embed):
        return knowledge_submissions.register_submission(conn, submission_id)


def _pipeline(conn, owner):
    from hair_platform import pipeline_runtime as pr

    admin = _uid(conn, "admin1")
    role = conn.execute("SELECT role_name FROM agent_pool WHERE status = 'active' LIMIT 1").fetchone()[0]
    tid = pr.create_pipeline_template(conn, admin, f"절차 {owner}-{role}")
    sid = pr.add_stage(conn, admin, tid, "쓰기", "single", [(role, "")])
    conn.execute("UPDATE pipeline_templates SET owner_id = ? WHERE id = ?", (owner, tid))
    conn.commit()
    return tid, sid


def _finished_run(conn, tid, sid, submitter):
    agent = conn.execute("SELECT id FROM agent_pool WHERE status = 'active' LIMIT 1").fetchone()[0]
    b = conn.execute("INSERT INTO briefs (submitted_by, raw_text) VALUES (?, '보고')", (submitter,)).lastrowid
    task = conn.execute("INSERT INTO tasks (brief_id, role_name) VALUES (?, '보고')", (b,)).lastrowid
    run = conn.execute("INSERT INTO pipeline_runs (pipeline_template_id, task_id, actor_id, status, current_stage_seq, finished_at) "
                       "VALUES (?, ?, ?, 'completed', 1, datetime('now'))", (tid, task, submitter)).lastrowid
    d = conn.execute("INSERT INTO deliverables (task_id, author_type, author_id, content, status) "
                     "VALUES (?, 'agent', ?, '## 같은 패턴\n절차 X가 효과적이었다', 'approved')", (task, agent)).lastrowid
    conn.execute("INSERT INTO pipeline_run_stages (pipeline_run_id, stage_id, attempt, status, deliverable_id) VALUES (?, ?, 1, 'passed', ?)",
                (run, sid, d))
    conn.commit()
    return run


def _candidate_for(conn, template_id, run_id):
    return conn.execute("SELECT id FROM knowledge_candidates WHERE template_id = ? AND run_id = ?", (template_id, run_id)).fetchone()[0]


def test_document_from_a_single_project_cannot_reach_long_tier_alone(client_and_conn):
    from hair_platform import knowledge_candidates, knowledge_freshness

    client, conn = client_and_conn
    admin = _uid(conn, "admin1")
    tid1, sid1 = _pipeline(conn, admin)
    knowledge_candidates.set_option(conn, admin, tid1, True)
    run1 = _finished_run(conn, tid1, sid1, admin)
    knowledge_candidates.sweep(conn)
    cand1 = _candidate_for(conn, tid1, run1)

    result = knowledge_candidates.send(conn, admin, "admin", cand1)
    _register(conn, result["id"])
    document_id = conn.execute("SELECT document_id FROM knowledge_submissions WHERE id = ?", (result["id"],)).fetchone()[0]
    admin_row = _user(conn, admin)
    manager = _user(conn, _uid(conn, "manager1"))
    knowledge_freshness.promote_to_medium(conn, admin, document_id)

    try:
        knowledge_freshness.confirm_long_tier(conn, admin_row["id"], document_id)
        knowledge_freshness.confirm_long_tier(conn, manager["id"], document_id)
        raise AssertionError("예외가 나야 합니다")
    except ValueError as exc:
        assert "needs_independent_project_confirmation" in str(exc)


def test_a_second_independent_project_unlocks_long_tier(client_and_conn):
    from hair_platform import knowledge_candidates, knowledge_freshness

    client, conn = client_and_conn
    admin = _uid(conn, "admin1")
    tid1, sid1 = _pipeline(conn, admin)
    tid2, sid2 = _pipeline(conn, admin)
    knowledge_candidates.set_option(conn, admin, tid1, True)
    knowledge_candidates.set_option(conn, admin, tid2, True)
    run1 = _finished_run(conn, tid1, sid1, admin)
    run2 = _finished_run(conn, tid2, sid2, admin)
    knowledge_candidates.sweep(conn)
    cand1, cand2 = _candidate_for(conn, tid1, run1), _candidate_for(conn, tid2, run2)

    result = knowledge_candidates.send(conn, admin, "admin", cand1)
    _register(conn, result["id"])
    document_id = conn.execute("SELECT document_id FROM knowledge_submissions WHERE id = ?", (result["id"],)).fetchone()[0]
    knowledge_freshness.promote_to_medium(conn, admin, document_id)

    link = knowledge_candidates.link_as_pattern_confirmation(conn, admin, cand2, document_id)
    assert link["independent_projects"] == 2

    manager = _uid(conn, "manager1")
    assert knowledge_freshness.confirm_long_tier(conn, admin, document_id)["confirmed"] == 1
    out = knowledge_freshness.confirm_long_tier(conn, manager, document_id)
    assert out["tier"] == "long"


def test_manually_authored_documents_are_unaffected(client_and_conn):
    """후보 출신이 아닌 문서는 이 조건이 아예 적용되지 않는다 — 기존 2인 확인만으로 승급된다."""
    from hair_platform import knowledge_freshness

    _client, conn = client_and_conn
    admin = _uid(conn, "admin1")
    document_id = conn.execute(
        "INSERT INTO documents (filename, uploaded_by, char_count, chunk_count) VALUES ('수동 작성 문서', ?, 1, 1)",
        (admin,)).lastrowid
    conn.commit()
    knowledge_freshness.promote_to_medium(conn, admin, document_id)
    manager = _uid(conn, "manager1")

    assert knowledge_freshness.confirm_long_tier(conn, admin, document_id)["confirmed"] == 1
    assert knowledge_freshness.confirm_long_tier(conn, manager, document_id)["tier"] == "long"
