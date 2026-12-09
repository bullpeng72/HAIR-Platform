"""결재 화면 안의 평가 요약(2026-12-09, 평가 개선 H12) — 평가 도구 `report_data`·`render_fragment`로 판정·확인할 점·
문제 구간을 표시한 미리보기를 저장하고, 결재 도우미가 펼쳐 볼 수 있다고 알려 준다. 권한은 결과물 조회와 같다."""

from __future__ import annotations

from hair_platform import agent_evaluation, approval_assist


def _login(client, username, password):
    token = client.post("/login", json={"username": username, "password": password}).json()["token"]
    client.headers["Authorization"] = "Bearer " + token


def _pending(conn, text):
    admin = conn.execute("SELECT id FROM users WHERE username = 'admin1'").fetchone()[0]
    brief = conn.execute("INSERT INTO briefs (submitted_by, raw_text, stub_roles) VALUES (?, '매출 보고', '[]')", (admin,)).lastrowid
    task = conn.execute("INSERT INTO tasks (brief_id, role_name, required_skills) VALUES (?, '분석', '[]')", (brief,)).lastrowid
    did = conn.execute("INSERT INTO deliverables (task_id, author_type, author_id, content, content_type, status) "
                       "VALUES (?, 'agent', 1, ?, 'markdown', 'pending_review')", (task, text)).lastrowid
    scored = agent_evaluation.run_and_score("재무 분석가", lambda: text, request="매출 보고")
    agent_evaluation.record_evaluation(conn, did, scored["gate_scores"], scored["tcr"], scored.get("meta"))
    approval = conn.execute("INSERT INTO approvals (subject_type, subject_id, requested_by, approver_id, status, step) "
                            "VALUES ('deliverable', ?, ?, ?, 'pending', 1)", (did, admin, admin)).lastrowid
    conn.commit()
    return did, approval


def test_summary_is_stored_and_offered_in_the_brief(client_and_conn):
    client, conn = client_and_conn
    did, approval = _pending(conn, "3분기 매출은 55억 원입니다. 담당자 주민등록번호 900101-1523419.")
    brief = approval_assist.brief_for_approval(conn, approval)
    assert brief["deliverable_id"] == did and brief["has_evaluation_summary"] is True
    _login(client, "admin1", "adminpass")
    r = client.get(f"/api/deliverables/{did}/evaluation-summary")
    assert r.status_code == 200
    body = r.json()
    assert body["data"]["locale"] == "ko" and body["data"]["verdict"]
    frag = body["fragment"]
    assert 'class="aer"' in frag and "<script" not in frag.lower()
    assert any(f.get("code") == "sensitive_data" for f in body["data"]["findings"])  # 민감 정보가 확인할 점으로


def test_summary_follows_deliverable_permissions(client_and_conn):
    client, conn = client_and_conn
    did, _approval = _pending(conn, "보고서 본문입니다.")
    _login(client, "member1", "memberpass")
    assert client.get(f"/api/deliverables/{did}/evaluation-summary").status_code == 403
    _login(client, "admin1", "adminpass")
    assert client.get("/api/deliverables/99999/evaluation-summary").status_code == 404


def test_full_report_is_korean_down_to_the_advice(client_and_conn):
    """평가 도구 1.5 — Gate별 상세의 제목·표·요약과 "다음 조치" 조언도 한국어(계산식·설정 이름은 원문)."""
    client, conn = client_and_conn
    did, _approval = _pending(conn, "매출은 35% 늘었습니다.")
    _login(client, "admin1", "adminpass")
    page = client.get(f"/api/deliverables/{did}/evaluation-report").text
    assert "요약</h2>" in page and "Executive Summary" not in page
    assert "다음 조치(우선순위 순)" in page and "The reasoning process is not exposed" not in page
