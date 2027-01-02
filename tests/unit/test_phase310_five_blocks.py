"""백서 부합도 개선 1차(2026-12-19) — 막아야 할 것을 실제로 막는다.

정지 버튼은 누구나(ACC-04) · 책임자 없는 자동 실행 금지(ACC-02) · 책임자 일괄 지정(ACC-01) · 관리자가 한 명일 때 하루 뒤 재확인(ACC-07) ·
고위험·미검토 외부 도구의 쓰기는 사람 확인(EVD-05) · 결정 기록은 자동 삭제에서 제외(LCY-08) · 고객 회신의 AI 고지(PPL-06)."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from unittest.mock import patch

import pytest

from hair_platform import (
    agent_ownership,
    db,
    governance,
    inbound,
    inbox,
    llm_usage,
    org_policy,
    pool_registry,
    retention,
    schema_versions,
    stage_actions,
    tool_calling,
)
from hair_platform import pipeline_runtime as pr

_PW = {"admin1": "adminpass", "manager1": "managerpass", "member1": "memberpass", "viewer1": "viewerpass"}


def _uid(conn, name):
    return conn.execute("SELECT id FROM users WHERE username = ?", (name,)).fetchone()[0]


def _user(conn, name):
    return conn.execute("SELECT * FROM users WHERE username = ?", (name,)).fetchone()


def _login(client, name):
    assert client.post("/login", json={"username": name, "password": _PW[name]}).status_code == 200


def _agent(conn, level="review", owner=None, risk="low", name="비서", status="active"):
    aid = conn.execute("INSERT INTO agent_pool (role_name, skill_tags, status, autonomy, owner_user_id, risk_tier) VALUES (?, '[]', ?, ?, ?, ?)",
                       (name, status, level, owner, risk)).lastrowid
    conn.commit()
    return aid


def _tool(conn, name="메일 발송", kind="native", risk="low"):
    tid = conn.execute("INSERT INTO tool_pool (name, description, kind, config, side_effects, risk_tier) VALUES (?, '', ?, '{}', 1, ?)",
                       (name, kind, risk)).lastrowid
    conn.commit()
    return tid


class _Mail:
    name = "send_mail"
    description = "메일"
    args_schema = None

    def __init__(self):
        self.sent = 0

    def run(self, **_k):
        self.sent += 1
        return "보냄"


def _send(agent_id, pool_id=None, pool="메일 발송", external=False):
    mail = _Mail()
    meta = {"pool": pool, "pool_id": pool_id, "external": external, "side_effects": True, "approval": "auto"}
    with patch.dict(pool_registry.TOOL_META, {"send_mail": meta}), llm_usage.scope(agent_id=agent_id):
        out = tool_calling.run_tool({"send_mail": mail}, "send_mail", {})
    return mail.sent, out


def _types(conn, role, uid):
    return [i["type"] for i in agent_ownership.inbox_items(conn, role, uid)]


# ---------------------------------------------------------------- 1-1 정지는 누구나

def test_any_member_can_stop_an_agent_without_a_reason(client_and_conn):
    client, conn = client_and_conn
    owner = _uid(conn, "manager1")
    aid = _agent(conn, owner=owner)
    _login(client, "viewer1")
    assert client.post(f"/api/agent-pool/{aid}/halt", json={}).status_code == 403
    _login(client, "member1")  # 결과물을 받은 적도, 책임자도 아닌 구성원
    assert client.post(f"/api/agent-pool/{aid}/halt", json={}).status_code == 200
    assert conn.execute("SELECT status FROM agent_pool WHERE id = ?", (aid,)).fetchone()[0] == "halted"
    assert client.post(f"/api/agent-pool/{aid}/resume", json={"reason": "x"}).status_code == 403  # 다시 켜는 것은 관리자만
    # 이유는 책임자에게 묻고, 적으면 카드가 사라진다
    assert "agent_halt_reason_needed" in _types(conn, "manager", owner)
    assert "agent_halt_reason_needed" not in _types(conn, "admin", _uid(conn, "admin1"))
    assert client.post(f"/api/agent-pool/{aid}/halt-reason", json={"reason": " "}).status_code == 400
    assert client.post(f"/api/agent-pool/{aid}/halt-reason", json={"reason": "엉뚱한 답"}).status_code == 200
    assert "agent_halt_reason_needed" not in _types(conn, "manager", owner)
    assert client.post(f"/api/agent-pool/{aid}/halt-reason", json={"reason": "또"}).status_code == 400


def test_halt_reason_goes_to_admins_when_nobody_owns_the_agent(client_and_conn):
    client, conn = client_and_conn
    aid = _agent(conn)
    _login(client, "member1")
    client.post(f"/api/agent-pool/{aid}/halt", json={"reason": ""})
    assert "agent_halt_reason_needed" in _types(conn, "admin", _uid(conn, "admin1"))
    other = _agent(conn, owner=_uid(conn, "manager1"), name="다른 비서")
    client.post(f"/api/agent-pool/{other}/halt", json={"reason": "틀린 금액"})  # 이유를 적고 멈추면 묻지 않는다
    assert "agent_halt_reason_needed" not in _types(conn, "manager", _uid(conn, "manager1"))


def test_people_receiving_results_can_lower_the_level(client_and_conn):
    """등급 하향은 열람자를 뺀 누구나 된다(ACC-04, 2026-12-20) — 결과물을 받은 적 없어도 막지 않는다. 책임자가 아닌 사람이
    내리면 책임자에게 사후 알림이 간다."""
    client, conn = client_and_conn
    member, manager = _uid(conn, "member1"), _uid(conn, "manager1")
    other_aid = _agent(conn, "auto", owner=manager)
    _login(client, "member1")
    other_path = f"/api/agent-pool/{other_aid}/autonomy"
    assert client.put(other_path, json={"level": "review"}).status_code == 200  # 아직 받는 사람이 아니어도 된다
    assert any(i["type"] == "agent_level_lowered_by_other" and i["agent_id"] == other_aid
               for i in agent_ownership.inbox_items(conn, "manager", manager))
    _login(client, "viewer1")
    assert client.put(other_path, json={"level": "shadow"}).status_code == 403  # 열람자만 안 된다
    _login(client, "member1")
    aid = _agent(conn, "auto", owner=manager)
    path = f"/api/agent-pool/{aid}/autonomy"
    bid = conn.execute("INSERT INTO briefs (submitted_by, raw_text) VALUES (?, 'x')", (member,)).lastrowid
    task = conn.execute("INSERT INTO tasks (brief_id, role_name) VALUES (?, 'r')", (bid,)).lastrowid
    conn.execute("INSERT INTO deliverables (task_id, author_type, author_id, content) VALUES (?, 'agent', ?, '답')", (task, aid))
    conn.commit()
    halt = next(d for d in client.get(f"/api/tasks/{task}/deliverables").json() if d["author_type"] == "agent")["author_halt"]
    assert halt["can_halt"] and halt["can_lower"]
    assert client.put(path, json={"level": "shadow"}).status_code == 200
    assert client.put(path, json={"level": "auto"}).status_code == 403


# ---------------------------------------------------------------- 1-2 책임자 없는 자동 실행 금지

def test_a_new_install_has_no_agent_running_on_its_own(client_and_conn):
    _client, conn = client_and_conn
    ids = [r[0] for r in conn.execute("SELECT id FROM agent_pool")]
    assert ids and not [i for i in ids if agent_ownership.level_of(conn, i) == "auto"]
    assert conn.execute("SELECT COUNT(*) FROM agent_pool WHERE autonomy = 'auto'").fetchone()[0] == 0


def test_an_agent_nobody_owns_never_acts_alone(client_and_conn):
    _client, conn = client_and_conn
    aid = _agent(conn, "auto")
    sent, out = _send(aid)
    assert sent == 0 and "사람 확인 대기" in out
    with pytest.raises(ValueError, match="책임자가 없는"):
        agent_ownership.set_level(conn, _user(conn, "admin1"), _agent(conn, "review"), "auto", reason="이유가 있어도")


def test_removing_the_owner_stores_the_lower_level(client_and_conn):
    _client, conn = client_and_conn
    aid, admin = _agent(conn, "auto", owner=_uid(conn, "member1")), _uid(conn, "admin1")
    agent_ownership.set_ownership(conn, admin, aid, None, None)
    agent_ownership.set_ownership(conn, admin, aid, _uid(conn, "member1"), None)  # 다시 정해도 자동 실행이 되살아나지 않는다
    assert agent_ownership.level_of(conn, aid) == "review"


def test_migration_lowers_stored_auto_without_owner(tmp_path):
    conn = db.get_connection(tmp_path / "old.db")
    db.init_schema(conn)
    lone = _agent(conn, "auto")
    uid = conn.execute("INSERT INTO users (username, password_hash, role) VALUES ('kim', 'x', 'member')").lastrowid
    owned = _agent(conn, "auto", owner=uid)
    schema_versions._v33_agent_safe_defaults(conn)
    schema_versions._v33_agent_safe_defaults(conn)  # 두 번 돌아도 같다
    level = lambda a: conn.execute("SELECT autonomy FROM agent_pool WHERE id = ?", (a,)).fetchone()[0]  # noqa: E731
    assert (level(lone), level(owned)) == ("review", "auto")
    conn.close()


# ---------------------------------------------------------------- 1-3 책임자 일괄 지정

def test_one_card_assigns_an_owner_to_every_unowned_agent(client_and_conn):
    client, conn = client_and_conn
    admin, member = _uid(conn, "admin1"), _uid(conn, "member1")
    mine = _agent(conn, owner=_uid(conn, "manager1"), name="이미 있음")
    stored_auto = _agent(conn, "auto", name="예전 자동")
    cards = [i for i in inbox.get_inbox(conn, admin, "admin") if i["type"] == "agent_owner_unassigned"]
    assert len(cards) == 1 and stored_auto in cards[0]["ids"] and mine not in cards[0]["ids"]
    assert cards[0]["security_unchecked"] == len(cards[0]["ids"])
    _login(client, "manager1")
    assert client.post("/api/agent-owners/assign-unowned", json={"owner_user_id": member}).status_code == 403
    _login(client, "admin1")
    for bad in ({"owner_user_id": _uid(conn, "viewer1")}, {"owner_user_id": None}, {"owner_user_id": True}):
        assert client.post("/api/agent-owners/assign-unowned", json=bad).status_code == 400
    assert client.post("/api/agent-owners/assign-unowned", json={"owner_user_id": member}).json()["assigned"] == len(cards[0]["ids"])
    assert conn.execute("SELECT COUNT(*) FROM agent_pool WHERE status = 'active' AND owner_user_id IS NULL").fetchone()[0] == 0
    assert conn.execute("SELECT owner_user_id FROM agent_pool WHERE id = ?", (mine,)).fetchone()[0] == _uid(conn, "manager1")
    assert agent_ownership.level_of(conn, stored_auto) == "review"
    assert "agent_owner_unassigned" not in _types(conn, "admin", admin)


# ---------------------------------------------------------------- 1-4 관리자가 한 명일 때

def _age_request(conn, agent_id, hours):
    """요청 시각을 앞당긴다 — 활동 기록은 고칠 수 없어 같은 내용의 기록을 과거 시각으로 다시 넣는다."""
    r = conn.execute("SELECT * FROM audit_log WHERE action = ? AND subject_id = ? ORDER BY id DESC LIMIT 1",
                     (agent_ownership.SELF_RECHECK, agent_id)).fetchone()
    conn.execute("INSERT INTO audit_log (actor_id, action, subject_type, subject_id, after_value, created_at) "
                 "VALUES (?, ?, 'agent_pool', ?, ?, datetime('now', ?))", (r["actor_id"], r["action"], agent_id, r["after_value"], f"-{hours} hours"))
    conn.commit()


def test_a_lone_admin_raises_one_step_and_confirms_a_day_later(client_and_conn):
    client, conn = client_and_conn
    me = _uid(conn, "admin1")
    aid = _agent(conn, "draft", owner=me)
    _login(client, "admin1")
    path, confirm = f"/api/agent-pool/{aid}/autonomy", f"/api/agent-pool/{aid}/confirm-level"
    r = client.put(path, json={"level": "auto", "reason": "급함"})
    assert r.status_code == 400 and "한 단계" in r.json()["detail"]
    conn.execute("UPDATE agent_pool SET autonomy = 'review' WHERE id = ?", (aid,))
    conn.commit()
    # 관리자 혼자라도 증거가 하나도 없으면 사유만으로 못 넘는다(EVD-02, 2026-12-20) — 보안 테스트 하나는 통과시켜 둔다.
    with patch("hair_platform.agent_tests.security_status", return_value={"ok": True, "now": "모두 통과"}):
        r = client.put(path, json={"level": "auto", "reason": "두 달 문제 없음"})
    assert r.status_code == 200 and r.json()["needs"] == "self_recheck" and r.json()["autonomy"] == "review"
    assert agent_ownership.level_of(conn, aid) == "review"
    r = client.post(confirm)
    assert r.status_code == 400 and "24시간" in r.json()["detail"]
    assert "agent_level_pending_second_sign" not in _types(conn, "admin", me)  # 하루가 지나기 전에는 카드도 없다
    _age_request(conn, aid, 25)
    card = next(i for i in agent_ownership.inbox_items(conn, "admin", me) if i["type"] == "agent_level_pending_second_sign")
    assert card["self_recheck"] and card["reason"] == "두 달 문제 없음"
    assert client.post(confirm).status_code == 200
    assert agent_ownership.level_of(conn, aid) == "auto"
    assert agent_ownership.self_signed_exceptions(conn)[0]["agent_id"] == aid  # 분기 리뷰에서 다시 본다
    # 실측(2027-01-02) — 확인 직후 자동화 루프의 재인증 tick이 같은 증거 부족 사유로 바로 강등시키면 이 예외가
    # 무력화된다. 확인 자체가 재인증 시각을 남겨야 다음 재평가가 정상 주기까지 미뤄진다.
    assert agent_ownership.due_for_requalification(conn) == []
    assert agent_ownership.run_requalification(conn) == []
    assert agent_ownership.level_of(conn, aid) == "auto"


def test_a_lone_admin_never_puts_a_high_risk_agent_on_auto(client_and_conn):
    _client, conn = client_and_conn
    aid = _agent(conn, "review", owner=_uid(conn, "admin1"), risk="high")
    with pytest.raises(ValueError, match="고위험"):
        agent_ownership.set_level(conn, _user(conn, "admin1"), aid, "auto", reason="성적 좋음")


def test_a_second_admin_takes_over_the_waiting_request(client_and_conn):
    _client, conn = client_and_conn
    aid = _agent(conn, "review", owner=_uid(conn, "admin1"))
    with patch("hair_platform.agent_tests.security_status", return_value={"ok": True, "now": "모두 통과"}):
        agent_ownership.set_level(conn, _user(conn, "admin1"), aid, "auto", reason="성적 좋음")
    conn.execute("UPDATE users SET role = 'admin' WHERE username = 'manager1'")
    conn.commit()
    _age_request(conn, aid, 25)
    with pytest.raises(PermissionError, match="다른 관리자"):
        agent_ownership.confirm_pending_level(conn, _user(conn, "admin1"), aid)
    assert "agent_level_pending_second_sign" in _types(conn, "admin", _uid(conn, "manager1"))
    assert agent_ownership.confirm_pending_level(conn, _user(conn, "manager1"), aid)["autonomy"] == "auto"


def test_confirming_checks_the_owner_again(client_and_conn):
    _client, conn = client_and_conn
    aid = _agent(conn, "review", owner=_uid(conn, "member1"))
    with patch("hair_platform.agent_tests.security_status", return_value={"ok": True, "now": "모두 통과"}):
        agent_ownership.set_level(conn, _user(conn, "admin1"), aid, "auto", reason="성적 좋음")
    conn.execute("UPDATE users SET is_active = 0 WHERE username = 'member1'")
    conn.commit()
    _age_request(conn, aid, 25)
    with pytest.raises(ValueError, match="책임자가 없는"):
        agent_ownership.confirm_pending_level(conn, _user(conn, "admin1"), aid)


# ---------------------------------------------------------------- 1-5 건별 승인

def test_high_impact_writes_wait_for_a_person_even_on_auto(client_and_conn):
    _client, conn = client_and_conn
    me = _uid(conn, "member1")
    auto, risky = _agent(conn, "auto", owner=me), _agent(conn, "auto", owner=me, risk="high", name="고위험")
    plain, dangerous, mcp = _tool(conn), _tool(conn, "송금", risk="high"), _tool(conn, "외부 서버", kind="mcp_remote")
    held = lambda *a, **k: _send(*a, **k)[0] == 0  # noqa: E731
    assert not held(auto, plain)  # 저위험 에이전트 + 저위험 도구는 지금처럼
    assert held(risky, plain) and held(auto, dangerous, "송금") and held(auto, mcp, "외부 서버", external=True)
    governance.review_tool(conn, _uid(conn, "admin1"), mcp, "https://example.com/mcp")
    assert not held(auto, mcp, "외부 서버", external=True)  # 출처를 검토하면 저위험 외부 도구는 바로 쓴다
    assert held(auto, None, "붙인 서버", external=True)  # 에이전트에 직접 붙인 MCP는 검토 기록이 없다
    assert conn.execute("SELECT COUNT(*) FROM tool_call_requests WHERE status = 'pending'").fetchone()[0] == 4


# ---------------------------------------------------------------- 1-6 보존

def test_agent_decisions_and_incidents_outlive_the_retention_period(client_and_conn):
    _client, conn = client_and_conn
    admin, aid = _uid(conn, "admin1"), _agent(conn)
    old = (datetime.now(UTC) - timedelta(days=400)).strftime("%Y-%m-%d %H:%M:%S")
    kept = [("agent_halted", "agent_pool"), ("agent_deprecated", "agent_pool"), ("agent_autonomy_changed", "agent_pool"),
            ("incident_roles_set", "incident_roles"), ("incident_step_completed", "agent_pool")]
    gone = [("login_succeeded", "user"), ("agent_executed", "agent_pool"), ("old_action", None)]
    for action, subject in kept + gone:
        conn.execute("INSERT INTO audit_log (actor_id, action, subject_type, subject_id, created_at) VALUES (?, ?, ?, ?, ?)",
                     (admin, action, subject or "", aid, old))
    conn.commit()
    assert retention.purge_expired(conn)["audit_log_deleted"] == len(gone)
    left = {r[0] for r in conn.execute("SELECT action FROM audit_log WHERE created_at = ?", (old,))}
    assert left == {a for a, _s in kept}


def test_the_retention_period_is_a_setting(client_and_conn):
    client, conn = client_and_conn
    _login(client, "manager1")
    assert client.put("/api/org-policy/retention", json={"days": 400}).status_code == 403
    _login(client, "admin1")
    assert client.get("/api/org-policy").json()["retention"]["days"] == 365
    for bad in (0, 89, 3651, "abc", None, True, -1):
        assert client.put("/api/org-policy/retention", json={"days": bad}).status_code == 400
    assert client.put("/api/org-policy/retention", json={"days": 730}).json()["days"] == 730
    assert org_policy.retention_days(conn) == 730
    old = (datetime.now(UTC) - timedelta(days=400)).strftime("%Y-%m-%d %H:%M:%S")
    conn.execute("INSERT INTO audit_log (actor_id, action, subject_type, created_at) VALUES (?, 'old_action', 'system', ?)", (_uid(conn, "admin1"), old))
    conn.commit()
    assert retention.purge_expired(conn)["audit_log_deleted"] == 0


# ---------------------------------------------------------------- 1-7 AI 고지

@pytest.mark.parametrize("author, content, notes", [
    ("agent", "안녕하세요.", 1), ("human", "제가 직접 씁니다.", 0), ("agent", "답변입니다.\n\n" + inbound.AI_DISCLOSURE_NOTE, 1)])
def test_replies_to_customers_say_an_ai_wrote_the_draft(client_and_conn, monkeypatch, author, content, notes):
    _client, conn = client_and_conn
    admin = _uid(conn, "admin1")
    aid = _agent(conn, name="상담원", owner=admin)
    tid = pr.create_pipeline_template(conn, admin, "문의 회신")
    s1 = pr.add_stage(conn, admin, tid, "회신 초안", "single", [("상담원", "")], requires_human_approval=True)
    stage_actions.set_action(conn, admin, s1, "email", {"to_mode": "inbound_sender"})
    bid = conn.execute("INSERT INTO briefs (submitted_by, raw_text) VALUES (?, 'x')", (admin,)).lastrowid
    task = conn.execute("INSERT INTO tasks (brief_id, role_name) VALUES (?, 'r')", (bid,)).lastrowid
    run = conn.execute("INSERT INTO pipeline_runs (pipeline_template_id, task_id, actor_id) VALUES (?, ?, ?)", (tid, task, admin)).lastrowid
    did = conn.execute("INSERT INTO deliverables (task_id, author_type, author_id, content) VALUES (?, ?, ?, ?)",
                       (task, author, aid if author == "agent" else admin, content)).lastrowid
    rs = conn.execute("INSERT INTO pipeline_run_stages (pipeline_run_id, stage_id, status, output, deliverable_id) VALUES (?, ?, 'escalated', ?, ?)",
                      (run, s1, content, did)).lastrowid
    trig = inbound.create(conn, admin, {"name": "w", "source": "webhook", "action_template_id": tid, "role_name": "r", "brief_text": "b"})
    conn.execute("INSERT INTO inbound_events (trigger_id, event_key, payload, status, run_id) VALUES (?, 'k', ?, 'started', ?)",
                 (trig["id"], json.dumps({"from": "kim@example.com", "subject": "배송"}), run))
    conn.commit()
    sent = []
    monkeypatch.setattr("hair_platform.integrations.smtp_settings", lambda: {"host": "smtp"})
    monkeypatch.setattr("hair_platform.integrations.send_email", lambda to, s, b: (sent.append(b), (True, None))[1])
    p = stage_actions.preview(conn, rs)
    assert p["body_excerpt"].count(inbound.AI_DISCLOSURE_NOTE) == notes and bool(p["ai_note"]) == (author == "agent" and "답변입니다" not in content)
    assert stage_actions.execute(conn, rs, admin, True)["status"] == "sent"
    assert sent[0].count(inbound.AI_DISCLOSURE_NOTE) == notes and sent[0].startswith(content)  # 미리 본 그대로 나간다
