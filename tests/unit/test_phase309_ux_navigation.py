"""(2026-12-18, 사용자 요청 "개선 진행해줘" — UX·정보구조 분석 문서의 P0·P1) — 화면이 기대는 서버 모양.

- P0-3 업무 한 건: `GET /api/briefs/{id}`(머리글), `GET /api/tasks/{id}`의 `does_it_myself`(내가 직접 하는 일인지 → 맡은 일/맡긴 일 중 어디서 열지)
- P0-3 맡은 일·맡긴 일 나누기: `list_my_work`의 `delegated_own_request`(내가 내고 AI에게 맡긴 일은 "맡긴 일"에서)
- P1-5 실패 먼저·이유 한 줄: 인박스 순서와 `reason`
- P1-6·P1-9 미리보기: 마크다운 기호·`&nbsp;` 없이, 결과물 카드 제목은 요청 제목
- 화면 이동(주소·뒤로 가기)·홈 배치는 e2e(`tests/e2e`)가 본다.
"""

from __future__ import annotations

from hair_platform import deliverables, inbox


def _login(client, username, password):
    assert client.post("/login", json={"username": username, "password": password}).status_code == 200


def _uid(conn, name: str) -> int:
    return conn.execute("SELECT id FROM users WHERE username = ?", (name,)).fetchone()["id"]


def _brief_task(conn, owner: int, text: str = "다온금융 제안서 초안\n자세한 배경 설명") -> tuple[int, int]:
    b = conn.execute("INSERT INTO briefs (submitted_by, raw_text) VALUES (?, ?)", (owner, text)).lastrowid
    t = conn.execute("INSERT INTO tasks (brief_id, role_name) VALUES (?, '제안서 작성')", (b,)).lastrowid
    conn.commit()
    return b, t


def _template(conn, admin: int) -> int:
    return conn.execute("INSERT INTO pipeline_templates (name) VALUES ('E2E 제안 파이프라인')").lastrowid


def test_brief_detail_endpoint_and_visibility(client_and_conn):
    client, conn = client_and_conn
    member = _uid(conn, "member1")
    b, _ = _brief_task(conn, member)
    _login(client, "member1", "memberpass")
    body = client.get(f"/api/briefs/{b}").json()
    assert body["raw_text"].startswith("다온금융 제안서 초안") and body["is_requester"] is True
    assert body["submitted_by_name"] == "member1" and body["progress"]
    assert client.get("/api/briefs/999999").status_code == 404
    other, _ = _brief_task(conn, _uid(conn, "manager1"), "남의 요청")
    _login(client, "viewer1", "viewerpass")
    assert client.get(f"/api/briefs/{other}").status_code in (200, 403)  # 볼 수 있는지는 can_see_brief가 정한다
    _login(client, "member1", "memberpass")
    assert client.get(f"/api/briefs/{other}").status_code == 403


def test_delegated_own_request_goes_to_requested_list(client_and_conn):
    client, conn = client_and_conn
    admin, member = _uid(conn, "admin1"), _uid(conn, "member1")
    _, t = _brief_task(conn, member)
    tid = _template(conn, admin)
    conn.execute("INSERT INTO pipeline_runs (pipeline_template_id, task_id, actor_id, status) VALUES (?, ?, ?, 'running')", (tid, t, member))
    conn.execute("INSERT INTO assignments (task_id, resource_type, resource_id, requested_by, status) VALUES (?, 'pipeline', ?, ?, 'confirmed')",
                 (t, tid, member))  # 구성원이 자기 요청을 파이프라인에 맡겼다
    conn.commit()
    _login(client, "member1", "memberpass")
    detail = client.get(f"/api/tasks/{t}").json()
    assert detail["is_requester"] is True and detail["does_it_myself"] is False  # → 맡긴 일에서 연다
    rows = [r for r in deliverables.list_my_work(conn, member) if r["task_id"] == t]
    assert rows and all(r["delegated_own_request"] for r in rows)


def test_failed_pipeline_first_with_reason(client_and_conn):
    _, conn = client_and_conn
    admin = _uid(conn, "admin1")
    _, t = _brief_task(conn, admin)
    tid = _template(conn, admin)
    conn.execute("INSERT INTO pipeline_runs (pipeline_template_id, task_id, actor_id, status, current_stage_seq, progress) "
                 "VALUES (?, ?, ?, 'failed', 3, '초안 작성')", (tid, t, admin))
    conn.commit()
    items = inbox.get_inbox(conn, admin, "admin")
    failed = [i for i in items if i["type"] == "pipeline_failed" and i.get("task_id") == t]
    assert failed and "3단계" in failed[0]["reason"] and "이어서 실행" in failed[0]["reason"]
    assert failed[0]["brief_title"].startswith("다온금융")
    assert inbox._ORDER["pipeline_failed"] < inbox._ORDER["result_confirm"]


def test_preview_strips_markdown_and_entities():
    text = "## 1. 요약\n\n| 항목 | 값 |\n|---|---|\n| 매출 | **60억**&nbsp;원 |\n\n- 첫째 `코드`\n> 인용\n---\n본문 _강조_ snake_case 2*3"
    out = deliverables._preview_text(text)
    for gone in ("##", "**", "&nbsp;", "|", "---", "`", "> "):
        assert gone not in out, gone
    assert "60억 원" in out and "snake_case" in out and "2*3" in out
    assert deliverables._preview_text("<p>a&nbsp;b</p>", content_type="html") == "a b"


def test_gallery_card_carries_request_title(client_and_conn):
    _, conn = client_and_conn
    member = _uid(conn, "member1")
    _, t = _brief_task(conn, member)
    conn.execute("INSERT INTO deliverables (task_id, author_type, author_id, content, status) VALUES (?, 'human', ?, '# 제목\n본문', 'approved')",
                 (t, member))
    conn.commit()
    items = deliverables.list_deliverables_gallery(conn, _uid(conn, "admin1"), "admin")["items"]
    mine = [i for i in items if i["task_id"] == t]
    assert mine
    assert mine[0]["brief_title"].startswith("다온금융") and mine[0]["preview"].startswith("제목")


# ---- 2차(2026-12-18, "다음 개선 진행해줘") — P2·화면 중복 점검


def test_conversation_list_summary(client_and_conn):
    from hair_platform import conversations

    _, conn = client_and_conn
    me, other = _uid(conn, "member1"), _uid(conn, "manager1")
    old = conn.execute("INSERT INTO conversations (title, created_by) VALUES ('예전 대화', ?)", (me,)).lastrowid
    new = conn.execute("INSERT INTO conversations (title, created_by) VALUES ('나중 대화', ?)", (me,)).lastrowid
    for c in (old, new):
        conn.execute("INSERT INTO conversation_participants (conversation_id, participant_type, participant_id, invited_by) VALUES (?, 'human', ?, ?)", (c, me, me))
    conn.execute("INSERT INTO conversation_participants (conversation_id, participant_type, participant_id, invited_by) VALUES (?, 'human', ?, ?)", (old, other, me))
    conn.execute("INSERT INTO conversation_messages (conversation_id, author_type, author_id, content) VALUES (?, 'human', ?, '내가 쓴 말')", (new, me))
    conn.execute("INSERT INTO conversation_messages (conversation_id, author_type, author_id, content, created_at) "
                 "VALUES (?, 'human', ?, '## 회의 **안건** 정리&nbsp;부탁', datetime('now', '+1 minute'))", (old, other))
    conn.commit()
    rows = conversations.list_conversations_for_user(conn, me)
    assert [r["id"] for r in rows[:2]] == [old, new]  # 마지막 활동 순 — 예전 대화에 새 메시지가 왔다
    first = rows[0]
    assert first["unread"] == 1 and first["others"] == ["manager1"] and first["last_message"] == "회의 안건 정리 부탁"
    assert rows[1]["unread"] == 0  # 내가 쓴 말은 안 읽음이 아니다


def test_agent_area_from_pipelines_and_skills(client_and_conn):
    from hair_platform.routes_agents import _agent_areas

    _, conn = client_and_conn
    tid = conn.execute("INSERT INTO pipeline_templates (name, domain) VALUES ('E2E 영업', 'sales')").lastrowid
    sid = conn.execute("INSERT INTO pipeline_stages (pipeline_template_id, seq_order, name) VALUES (?, 1, '작성')", (tid,)).lastrowid
    conn.execute("INSERT INTO agent_pool (role_name, skill_tags, status) VALUES ('E2E 영업 작성가', '[]', 'active')")
    conn.execute("INSERT INTO pipeline_stage_agents (stage_id, role_name) VALUES (?, 'E2E 영업 작성가')", (sid,))
    conn.execute("INSERT INTO agent_pool (role_name, skill_tags, status) VALUES ('E2E 외톨이', '[]', 'active')")
    conn.commit()
    areas = _agent_areas(conn)
    assert areas["E2E 영업 작성가"] == "sales" and areas["E2E 외톨이"] == "general"


def test_ai_value_does_not_invent_hours(client_and_conn):
    from hair_platform import my_ai_value

    _, conn = client_and_conn
    me = _uid(conn, "member1")
    _, t = _brief_task(conn, me)
    tid = _template(conn, _uid(conn, "admin1"))
    conn.execute("INSERT INTO pipeline_runs (pipeline_template_id, task_id, actor_id, status, finished_at) VALUES (?, ?, ?, 'completed', datetime('now'))",
                 (tid, t, me))
    conn.commit()
    v = my_ai_value.summary(conn, me, 30)
    # 기준 시간도 비슷한 실측 기록도 없으면 세지 않는다(추정으로 숫자를 만들지 않음)
    assert v["runs_completed"] == 1 and v["hours_saved"] == 0 and v["runs_estimated"] == 0 and v["runs_without_baseline"] == 1


# ─── 3회차(2026-12-18, "다음 개선 진행해줘") — 개선 효과 기록·정의 통일·에이전트 개요 ───

def test_effect_events_keep_only_known_shapes(client_and_conn):
    """개선 효과 기록 — 정해진 종류·값만, 합계만. 화면에서는 '실패 뒤 다시 실행'을 보낼 수 없다(서버가 직접 센다)."""
    from hair_platform import ux_metrics

    client, conn = client_and_conn
    assert ux_metrics.record_event(conn, "menu_search", "agentpool", "member") is True
    assert ux_metrics.record_event(conn, "menu_search", "agentpool", "member") is True
    assert ux_metrics.record_event(conn, "menu_search", "bad name!", "member") is False
    assert ux_metrics.record_event(conn, "no_such_kind", "x", "member") is False
    assert ux_metrics.record_event(conn, "wizard_pick", "first", "nobody") is False
    _login(client, "member1", "memberpass")
    for body in ({"kind": "wizard_shown", "key": "chat"}, {"kind": "wizard_pick", "key": "first"},
                 {"kind": "resume_after_failure", "key": "failed"}, {"kind": "wizard_pick", "key": "<script>"}):
        assert client.post("/api/ux/event", json=body).status_code == 204
    assert conn.execute("SELECT COUNT(*) FROM ui_events WHERE kind = 'resume_after_failure'").fetchone()[0] == 0
    assert ux_metrics.record_event(conn, "resume_after_failure", "interrupted", "admin", 3.0)
    assert ux_metrics.record_event(conn, "resume_after_failure", "failed", "admin", 1.0)
    e = ux_metrics.report(conn, 30)["effect"]
    assert e["menu_search"][0] == {"key": "agentpool", "n": 2, "total": 0.0}
    assert e["wizard"] == {"shown": 1, "picked_first": 1, "picked_other": 0, "accept_rate": 1.0, "quick_chat": 0}
    assert e["resume"] == {"n": 2, "mean_hours": 2.0}
    assert set(e) == {"menu_search", "wizard", "resume", "feedback", "first_request"}
    # 첫 요청까지 — 계정을 만든 감사 기록 시각부터 그 사람의 첫 업무 요청까지
    _login(client, "admin1", "adminpass")
    r = client.post("/api/users", json={"username": "first.req", "password": "FirstReq!2345", "role": "member"})
    assert r.status_code in (200, 201), r.text
    _brief_task(conn, _uid(conn, "first.req"))
    fr = ux_metrics.report(conn, 30)["effect"]["first_request"]
    assert fr["new_users"] == 1 and fr["n"] == 1
    # 사람별 기록이 없다 — 표에 사용자 칸이 없다
    cols = {r[1] for r in conn.execute("PRAGMA table_info(ui_events)")}
    assert cols == {"day", "kind", "key", "role", "n", "total"}


def test_home_quick_chat_event_recorded_and_reported(client_and_conn):
    """바로 대화하기(2027-01-01, 진입 마찰 완화) — 추천 없이 대화로 간 횟수만 센다. 다른 값은 버린다."""
    from hair_platform import ux_metrics

    client, conn = client_and_conn
    assert ux_metrics.record_event(conn, "home_quick_chat", "used", "member") is True
    assert ux_metrics.record_event(conn, "home_quick_chat", "other", "member") is False
    _login(client, "member1", "memberpass")
    assert client.post("/api/ux/event", json={"kind": "home_quick_chat", "key": "used"}).status_code == 204
    e = ux_metrics.report(conn, 30)["effect"]
    assert e["wizard"]["quick_chat"] == 2


def test_calibration_uses_same_window_as_quarterly_review(client_and_conn):
    """'사람 판정과 비교'(평가 기준)와 '자동 채점 보정'(분기 운영 리뷰)은 같은 기간(90일)·같은 계산."""
    import inspect

    from hair_platform import evaluation_calibration

    client, _conn = client_and_conn
    assert inspect.signature(evaluation_calibration.trust).parameters["days"].default == 90
    _login(client, "admin1", "adminpass")
    assert client.get("/api/admin/evaluation-calibration").json()["days"] == 90


def test_cost_categories_have_one_home(client_and_conn):
    """비용 7범주 — 기준 화면(현황 › 비용)이 부르는 엔드포인트. 같은 계산을 분기 리뷰·자원 운용이 한 줄로 쓴다."""
    from hair_platform import resource_lifecycle

    client, conn = client_and_conn
    _login(client, "member1", "memberpass")
    assert client.get("/api/cost-categories").status_code == 403
    _login(client, "manager1", "managerpass")
    cats = client.get("/api/cost-categories").json()
    assert len(cats) == 7 and cats == resource_lifecycle.cost_categories(conn)


def test_agent_overview_matches_portfolio(client_and_conn):
    """에이전트 한 건 개요 — 월간 포트폴리오와 같은 계산으로 한 에이전트만, 상태와 무관하게."""
    from hair_platform import operating_review

    client, conn = client_and_conn
    manager = _uid(conn, "manager1")
    aid = conn.execute("INSERT INTO agent_pool (role_name, name, status, owner_user_id, risk_tier) "
                       "VALUES ('개요 확인', '개요 에이전트', 'retired', ?, 'high')", (manager,)).lastrowid
    conn.commit()
    _login(client, "member1", "memberpass")
    assert client.get(f"/api/agent-pool/{aid}/overview").status_code == 403
    _login(client, "manager1", "managerpass")
    o = client.get(f"/api/agent-pool/{aid}/overview").json()
    assert o["name"] == "개요 에이전트" and o["owner"] == "manager1" and o["risk_tier"] == "high" and o["status"] == "retired"
    assert "quality" in o and "probation" in o and o["decided"] == 0
    assert all(a["agent_id"] != aid for a in operating_review.portfolio(conn)["agents"])  # 포트폴리오는 운영 중인 것만
    assert client.get("/api/agent-pool/999999/overview").status_code == 404
