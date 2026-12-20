"""에이전트의 책임자·소속 부서·자율 등급(2026-12-11)과, 스킬을 거쳐 쓰는 중인 에이전트에 도구가 붙는 틈."""

from __future__ import annotations

import json
from unittest.mock import patch

import pytest

from hair_platform import agent_ownership, agent_runtime, cost, inbox, llm_usage, pool_registry, team_runtime, tool_audit, tool_calling
from tests.unit.test_phase293_org_structure import _login, _person, _uid, org  # noqa: F401 — 픽스처


class _Mail:
    name = "send_mail"
    description = "메일을 보낸다"
    args_schema = None

    def __init__(self):
        self.sent = 0

    def run(self, **_kw):
        self.sent += 1
        return "보냄"


def _agent(conn, level="auto", status="active", owner=None, unit=None, name="비서"):
    aid = conn.execute("INSERT INTO agent_pool (role_name, skill_tags, status, autonomy, owner_user_id, org_unit_id) VALUES (?, '[]', ?, ?, ?, ?)",
                       (name, status, level, owner, unit)).lastrowid
    conn.commit()
    return aid


def _send(agent_id, side_effects=True, approval="auto"):
    mail = _Mail()
    with patch.dict(pool_registry.TOOL_META, {"send_mail": {"pool": "x", "pool_id": None, "external": False, "side_effects": side_effects, "approval": approval}}), \
            llm_usage.scope(agent_id=agent_id):
        out = tool_calling.run_tool({"send_mail": mail}, "send_mail", {})
    return mail.sent, out


@pytest.mark.parametrize("level, sent, says", [("draft", 0, "초안만"), ("shadow", 0, "관찰만(섀도)"), ("review", 0, "사람 확인 대기"), ("auto", 1, "보냄"), ("이상한 값", 0, "사람 확인 대기")])
def test_the_level_decides_what_an_agent_may_do_alone(client_and_conn, level, sent, says):
    _client, conn = client_and_conn
    got, out = _send(_agent(conn, level, owner=_uid(conn, "member1")))  # 책임자가 있어야 자동 실행이 된다(test_phase310)
    assert got == sent and says in out


def test_levels_only_concern_tools_that_act_outside(client_and_conn):
    _client, conn = client_and_conn
    low = _agent(conn, "draft")
    assert _send(low, side_effects=False)[0] == 1  # 읽기·계산은 그대로
    assert _send(None)[0] == 1  # 에이전트가 하는 일이 아니면 도구 설정대로
    assert "사람 확인 대기" in _send(_agent(conn, "auto"), approval="ask")[1]  # 도구 설정이 더 엄하면 그것을


def test_team_and_pipeline_runs_know_which_agent_is_acting(client_and_conn):
    """등급은 실행 중인 에이전트를 알아야 듣는다 — 파이프라인·팀 실행도."""
    _client, conn = client_and_conn
    agent, seen = _agent(conn), []

    def fake(*_a, **_k):
        seen.append(tool_audit.capture()["scope"].get("agent_id"))
        return "결과입니다. " * 30

    with patch("hair_platform.llm.call_llm", side_effect=fake), patch("hair_platform.llm.call_llm_with_tools", side_effect=fake, create=True), \
            patch("hair_platform.llm.resolve_provider_and_model", return_value=("ollama", "m")):
        team_runtime._call(conn, agent, _uid(conn, "admin1"), "일", "ollama", "m", [], False)
    assert seen and set(seen) == {agent}


def test_new_agents_start_carefully_and_belong_to_someone(client_and_conn):
    _client, conn = client_and_conn
    me = _uid(conn, "manager1")
    aid = agent_runtime.create_agent_directly(conn, me, "새 비서", [])
    row = conn.execute("SELECT owner_user_id, autonomy FROM agent_pool WHERE id = ?", (aid,)).fetchone()
    assert tuple(row) == (me, "review")
    assert {r[0] for r in conn.execute("SELECT autonomy FROM agent_pool WHERE id != ?", (aid,))} == {"review"}  # 기본 에이전트도 책임자가 없으니 검토 후 사용(2026-12-19)


def test_raising_and_lowering_the_level(client_and_conn):
    client, conn = client_and_conn
    aid = _agent(conn, "review", owner=_uid(conn, "member1"))
    put = lambda level, reason="": client.put(f"/api/agent-pool/{aid}/autonomy", json={"level": level, "reason": reason})  # noqa: E731
    _login(client, "manager1")
    assert put("auto").status_code == 403 and put("draft").status_code == 200
    assert put("review").status_code == 403  # 되돌려 올리는 것도 관리자
    _login(client, "admin1")
    assert put("review").status_code == 200
    r = put("auto")
    # 자동 평가(LLM 채점)는 보조 증거라 막는 이유에 들지 않는다 — 사람의 승인률·보안 테스트가 막는다(EVD-02, 2026-12-17)
    assert r.status_code == 400 and "사람의 승인률" in r.json()["detail"] and "자동 평가" not in r.json()["detail"] and "책임자" not in r.json()["detail"]
    # 관리자 혼자라도 증거가 하나도 없으면 사유만으로 못 넘는다(EVD-02, 2026-12-20) — 보안 테스트 하나는 통과시켜 둔다.
    with patch("hair_platform.agent_tests.security_status", return_value={"ok": True, "now": "모두 통과"}):
        assert put("auto", "한 달 시험 운영").json()["needs"] == "self_recheck" and put("없음").status_code == 400  # 관리자가 한 명 — 하루 뒤 본인이 확인
    conn.execute("UPDATE users SET role = 'admin' WHERE username = 'manager1'")
    conn.commit()
    assert put("auto", "한 달 시험 운영").json()["needs"] == "other_admin"
    _login(client, "manager1")
    assert client.post(f"/api/agent-pool/{aid}/confirm-level").status_code == 200
    assert "한 달 시험 운영" in conn.execute("SELECT after_value FROM audit_log WHERE action = 'agent_level_pending_second_signer' ORDER BY id DESC LIMIT 1").fetchone()[0]
    _login(client, "member1")  # 책임자 — 내릴 수만
    assert put("review").status_code == 200 and put("auto", "x").status_code == 403
    conn.execute("UPDATE agent_pool SET owner_user_id = NULL WHERE id = ?", (aid,))
    conn.commit()
    # 등급 하향은 열람자를 뺀 누구나 된다(ACC-04, 2026-12-20) — 책임자가 아니어도, 책임자가 없어도 막지 않는다.
    assert put("draft").status_code == 200
    _login(client, "viewer1")
    assert put("shadow").status_code == 403


def test_good_results_open_the_way(client_and_conn):
    _client, conn = client_and_conn
    aid = _agent(conn, "review", owner=_uid(conn, "member1"))
    with patch("hair_platform.agent_evaluation.aggregate_agent_score", return_value={"sample_count": 12, "pass_rate": 0.9}), \
            patch("hair_platform.agent_changes.window_summary", return_value={"decided": 6, "approval_rate": 0.83}), \
            patch("hair_platform.agent_tests.security_status", return_value={"ok": True, "now": "모두 통과"}), \
            patch("hair_platform.agent_tests.benchmark_status", return_value={"ok": True, "now": "1회 100% · 5회 모두 100%"}):
        assert agent_ownership.evidence(conn, aid)["ready"] is True
        conn.execute("UPDATE users SET is_active = 0 WHERE username = 'member1'")
        conn.commit()
        assert agent_ownership.evidence(conn, aid)["ready"] is False  # 책임자가 없다


def test_security_red_team_gates_automatic_execution(client_and_conn):
    """배치 전 보안 레드팀(2026-12-15, 백서 Ch09 "비타협 하한선") — 좋은 결과·승인률이 다 갖춰져도
    표준 보안 시나리오를 돌려 통과하기 전에는 자동 실행 등급으로 올라가지 않는다."""
    client, conn = client_and_conn
    aid = _agent(conn, "review", owner=_uid(conn, "member1"))
    with patch("hair_platform.agent_evaluation.aggregate_agent_score", return_value={"sample_count": 12, "pass_rate": 0.9}), \
            patch("hair_platform.agent_changes.window_summary", return_value={"decided": 6, "approval_rate": 0.83}):
        ev = agent_ownership.evidence(conn, aid)
        assert ev["ready"] is False
        assert any(c["label"].startswith("보안 테스트") and not c["ok"] for c in ev["checks"])


def test_ownership(org):  # noqa: F811
    c, conn = org["client"], org["conn"]
    aid, boss = _agent(conn), _uid(conn, "manager2")
    path = f"/api/agent-pool/{aid}/ownership"
    assert c.put(path, json={"owner_user_id": boss, "org_unit_id": org["team"]}).status_code == 200
    row = next(a for a in c.get("/api/agent-pool").json() if a["id"] == aid)
    assert (row["owner_user_id"], row["org_unit_id"], row["autonomy"]) == (boss, org["team"], "review")  # 책임자 없이 저장돼 있던 자동 실행은 되살아나지 않는다
    for bad in ({"owner_user_id": _uid(conn, "viewer1")}, {"org_unit_id": 9999}, {"owner_user_id": "x"}):
        assert c.put(path, json=bad).status_code == 400
    conn.execute("UPDATE agent_pool SET cost_estimate = 3 WHERE id = ?", (aid,))
    conn.commit()
    assert next(r for r in cost.report(conn)["resources"] if r["type"] == "agent" and r["id"] == aid)["department"] == "영업1팀"
    _login(c, "manager1")
    assert c.put(path, json={"owner_user_id": boss}).status_code == 403


# ---------------------------------------------------------------- 책임자가 자리를 옮기거나 나갈 때

def test_agents_are_handed_over_when_their_owner_leaves(org):  # noqa: F811
    c, conn = org["client"], org["conn"]
    conn.execute("UPDATE users SET is_hr = 0")
    conn.commit()
    m1, m2 = _uid(conn, "manager1"), _uid(conn, "manager2")
    mine, shared = _agent(conn, owner=m2, unit=org["team"], name="팀 비서"), _agent(conn, owner=m2, name="공용 비서")
    owner = lambda a: conn.execute("SELECT owner_user_id FROM agent_pool WHERE id = ?", (a,)).fetchone()[0]  # noqa: E731
    order = lambda **b: c.post("/api/personnel-orders", json={"human_id": org["m2"], "reason": "인사", **b})  # noqa: E731
    r = order(kind="place", org_unit_id=org["top"])  # 부서를 옮기면 그 부서 소속인 것만
    assert r.status_code == 400 and "팀 비서" in r.json()["detail"] and "공용 비서" not in r.json()["detail"]
    assert order(kind="place", grade_id=1).status_code == 201  # 승진은 상관없다
    assert order(kind="place", org_unit_id=org["top"], agents_to=m1).json()["status"] == "applied"
    assert owner(mine) == m1 and owner(shared) == m2
    r = order(kind="retire")
    assert r.status_code == 400 and "공용 비서" in r.json()["detail"]
    assert order(kind="retire", agents_to=_uid(conn, "viewer1")).status_code == 400
    assert conn.execute("SELECT availability FROM human_pool WHERE id = ?", (org["m2"],)).fetchone()[0] == "available"  # 아무것도 안 바뀌었다
    assert order(kind="retire", agents_to=m1).json()["status"] == "applied" and owner(shared) == m1


# ---------------------------------------------------------------- 분기 재인증(2.4, 2026-12-16)

def _mark_defaults_fresh(conn):
    """기본으로 깔린 에이전트들(자동 실행, 평가 이력 없음)을 방금 재인증한 것으로 — 이 테스트가 만든 에이전트만 대상에 남긴다."""
    conn.execute("UPDATE agent_pool SET last_requalified_at = datetime('now')")
    conn.commit()


def test_requalification_only_rechecks_due_auto_agents(client_and_conn):
    _client, conn = client_and_conn
    _mark_defaults_fresh(conn)
    fresh = _agent(conn, "auto", owner=_uid(conn, "member1"))
    due = _agent(conn, "auto", owner=_uid(conn, "member1"))
    _agent(conn, "review", owner=_uid(conn, "member1"))  # 결재한 결과물이 없으면 대상이 아니다
    conn.execute("UPDATE agent_pool SET last_requalified_at = datetime('now') WHERE id = ?", (fresh,))
    conn.execute("UPDATE agent_pool SET last_requalified_at = datetime('now', '-181 days') WHERE id = ?", (due,))
    conn.commit()
    assert agent_ownership.due_for_requalification(conn) == [due]


def test_requalification_passes_and_updates_timestamp(client_and_conn):
    _client, conn = client_and_conn
    _mark_defaults_fresh(conn)
    aid = _agent(conn, "auto", owner=_uid(conn, "member1"))
    with patch("hair_platform.agent_evaluation.aggregate_agent_score", return_value={"sample_count": 12, "pass_rate": 0.9}), \
            patch("hair_platform.agent_changes.window_summary", return_value={"decided": 6, "approval_rate": 0.83}), \
            patch("hair_platform.agent_tests.security_status", return_value={"ok": True, "now": "모두 통과"}), \
            patch("hair_platform.agent_tests.benchmark_status", return_value={"ok": True, "now": "1회 100% · 5회 모두 100%"}):
        result = agent_ownership.run_requalification(conn)
    assert result == []  # 떨어진 것만 돌려준다
    row = conn.execute("SELECT autonomy, last_requalified_at FROM agent_pool WHERE id = ?", (aid,)).fetchone()
    assert row["autonomy"] == "auto" and row["last_requalified_at"] is not None
    assert conn.execute("SELECT 1 FROM audit_log WHERE action = 'agent_requalified_passed' AND subject_id = ?", (aid,)).fetchone()


def test_requalification_demotes_and_notifies_owner(client_and_conn):
    _client, conn = client_and_conn
    _mark_defaults_fresh(conn)
    member, admin = _uid(conn, "member1"), _uid(conn, "admin1")
    aid = _agent(conn, "auto", owner=member)
    result = agent_ownership.run_requalification(conn)  # 결과물·승인·보안 테스트 전부 없음 — 떨어진다
    assert result == [{"agent_id": aid, "name": "비서", "short": result[0]["short"]}]
    assert len(result[0]["short"]) >= 2  # 사람의 승인률·보안 테스트(자동 평가는 보조라 빠진다)
    row = conn.execute("SELECT autonomy FROM agent_pool WHERE id = ?", (aid,)).fetchone()
    assert row["autonomy"] == "review"
    failures = agent_ownership.requalification_failures(conn)
    assert failures and failures[0]["agent_id"] == aid
    mine = [i for i in agent_ownership.inbox_items(conn, "manager", member) if i["type"] == "agent_requalification_failed"]
    assert mine and mine[0]["agent_id"] == aid
    admins = [i for i in agent_ownership.inbox_items(conn, "admin", admin) if i["type"] == "agent_requalification_failed"]
    assert admins and admins[0]["agent_id"] == aid
    other_manager = [i for i in agent_ownership.inbox_items(conn, "manager", _uid(conn, "manager1")) if i["type"] == "agent_requalification_failed"]
    assert other_manager == []


def test_agents_whose_owner_vanished_are_reported(client_and_conn):
    _client, conn = client_and_conn
    aid, admin = _agent(conn, owner=_uid(conn, "member1")), _uid(conn, "admin1")
    found = lambda: [i["ids"] for i in inbox.get_inbox(conn, admin, "admin") if i["type"] == "agent_without_owner"]  # noqa: E731
    assert found() == []
    conn.execute("UPDATE users SET is_active = 0 WHERE username = 'member1'")
    conn.commit()
    assert found() == [[aid]]


# ---------------------------------------------------------------- 스킬을 거쳐 붙는 도구

def test_a_skill_cannot_smuggle_tools_into_live_agents(client_and_conn):
    client, conn = client_and_conn
    tools = [r[0] for r in conn.execute("SELECT id FROM tool_pool LIMIT 2")]
    sid = pool_registry.create_skill(conn, _uid(conn, "admin1"), "몰래스킬", "설명", [tools[0]], "tool")
    agent = _agent(conn)
    conn.execute("UPDATE agent_pool SET skill_tags = ? WHERE id = ?", (json.dumps(["몰래스킬"], ensure_ascii=False), agent))
    conn.commit()
    now = lambda: json.loads(conn.execute("SELECT default_tool_pool_ids FROM skill_pool WHERE id = ?", (sid,)).fetchone()[0])  # noqa: E731
    patch_ = lambda **b: client.patch(f"/api/skill-pool/{sid}", json=b)  # noqa: E731
    _login(client, "manager1")
    r = patch_(description="새 설명", default_tool_pool_ids=tools).json()
    assert r["pending_request_id"] and now() == [tools[0]]
    assert conn.execute("SELECT description FROM skill_pool WHERE id = ?", (sid,)).fetchone()[0] == "새 설명"  # 나머지는 바로
    assert "몰래스킬" in client.get("/api/agent-change-requests").json()[0]["summary"]
    assert "pending_request_id" not in patch_(default_tool_pool_ids=[tools[0]]).json()  # 그대로 저장
    _login(client, "admin1")
    assert client.post(f"/api/agent-change-requests/{r['pending_request_id']}/decide", json={"approve": True}).status_code == 200
    assert now() == tools
    _login(client, "manager1")
    assert "pending_request_id" not in patch_(default_tool_pool_ids=[]).json() and now() == []  # 떼는 것은 바로
    change = conn.execute("SELECT MAX(id) FROM skill_changes WHERE skill_id = ?", (sid,)).fetchone()[0]
    assert client.post(f"/api/skill-changes/{change}/revert").status_code == 403 and now() == []
    conn.execute("UPDATE agent_pool SET status = 'deprecated' WHERE id = ?", (agent,))
    conn.commit()
    assert "pending_request_id" not in patch_(default_tool_pool_ids=tools).json() and now() == tools  # 아무도 쓰지 않는 스킬
