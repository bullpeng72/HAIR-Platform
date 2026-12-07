"""UX 개선 P1(2026-12-07) — 결과 품질 판정 하나(역할별 상세), 업무 "지금" 한 줄·상태 다섯 묶음, 현황 질문 셋, 긴 설명 접기."""

import json


def _uid(conn, name):
    return conn.execute("SELECT id FROM users WHERE username = ?", (name,)).fetchone()[0]


def _seed(conn):
    member = _uid(conn, "e2e_member")
    hp = conn.execute("SELECT id FROM human_pool WHERE user_id = ?", (member,)).fetchone()
    hp = hp[0] if hp else conn.execute("INSERT INTO human_pool (name, role, user_id) VALUES ('E2E구성원', '작성자', ?)", (member,)).lastrowid
    bid = conn.execute("INSERT INTO briefs (submitted_by, raw_text) VALUES (?, 'P1 출장비 보고서')", (member,)).lastrowid
    t = conn.execute("INSERT INTO tasks (brief_id, role_name) VALUES (?, 'P1 출장비 보고서')", (bid,)).lastrowid
    conn.execute("INSERT INTO assignments (task_id, resource_type, resource_id, requested_by, status) VALUES (?, 'human', ?, ?, 'confirmed')",
                 (t, hp, member))
    d = conn.execute("INSERT INTO deliverables (task_id, author_type, author_id, content, status) "
                     "VALUES (?, 'agent', 1, '3분기 출장비는 총 3,500만 원입니다.', 'pending_review')", (t,)).lastrowid
    gates = {"A": {"score": 0.8, "passed": True}, "G": {"score": 0.2, "passed": False},
             "numeric_grounding": {"passed": False, "unsupported": [{"text": "3,500만 원"}]}}
    conn.execute("INSERT INTO agent_evaluations (deliverable_id, gate_scores, tcr) VALUES (?, ?, 100)", (d, json.dumps(gates)))
    conn.commit()
    return t


def _open_task(page, t):
    page.evaluate("id => selectTab(id)", "mywork")
    page.wait_for_load_state("networkidle")
    page.evaluate("id => renderCollabWorkspace(id)", t)
    page.wait_for_selector(".work-now")
    page.click("summary:has-text('진행 이력')")
    page.wait_for_selector(".quality-findings")


def test_member_sees_one_verdict_and_what_to_check(login, live_server):
    t = _seed(live_server["conn"])
    page = login("member")
    _open_task(page, t)
    assert "검토 대기" in page.inner_text(".work-now")  # 지금 한 줄
    assert page.locator(".state-badge.state-review").count() >= 1  # 상태 다섯 묶음
    verdict = page.locator(".gate-badge", has_text="확인할 점 2").first
    assert verdict.is_visible()
    findings = page.inner_text(".quality-findings")
    assert "3,500만 원" in findings and "근거" in findings
    assert not page.locator(".quality-detail .gate-badge").first.is_visible()  # 항목별 배지는 "자세히" 안에
    assert not page.errors  # type: ignore[attr-defined]


def test_admin_sees_detail_and_status_menu_has_three_questions(login, live_server):
    t = _seed(live_server["conn"])
    page = login("admin")
    _open_task(page, t)
    assert page.locator(".gate-badge", has_text="품질 점검 ").first.is_visible()  # 통과 수·완료율은 운영자에게 바로
    page.click(".nav-dropdown-trigger:has-text('현황')")
    items = page.locator(".nav-dropdown-menu:not([hidden]) button").all_inner_texts()
    names = [i.split("\n")[0] for i in items]
    assert names[:3] == ["일 흐름", "AI 가치", "사람·자원"] and "대시보드" not in names
    page.click(".nav-dropdown-menu:not([hidden]) button:has-text('AI 가치')")
    page.wait_for_selector(".sub-tabs")
    assert "비용" in page.inner_text(".sub-tabs")
    assert not page.errors  # type: ignore[attr-defined]


def test_long_notes_are_clamped_with_more_button(login, live_server):
    page = login("admin")
    page.evaluate("id => selectTab(id)", "evalconfig")
    page.wait_for_selector(".note-more")
    more = page.locator(".note-more").first
    assert more.get_attribute("aria-expanded") == "false"
    more.click()
    assert more.get_attribute("aria-expanded") == "true" and more.inner_text() == "접기"
