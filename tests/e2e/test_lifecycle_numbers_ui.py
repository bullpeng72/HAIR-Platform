"""백서 부합도 개선 3차 화면(2026-12-19) — 수습 반려 판정을 "에이전트 소속·책임자"에서, 기한 지난 서명 요청을 인박스에서.

2026-12-23 "AI 에이전트 관리·에이전트 소속·책임 통합" B안으로 "에이전트 소속·책임자" 탭은 확인이 필요한
에이전트만 모으는 읽기 전용 큐가 됐고(`renderAgentOwners`), 반려 판정 버튼은 그 탭에서 에이전트 이름을
눌러 여는 설정 창의 "운영" 탭(`governanceFormHtml`)으로 옮겨졌다 — 아래는 그 새 경로를 따른다."""

from __future__ import annotations

from tests.e2e.test_five_blocks_ui import agent  # noqa: F401 — 픽스처


def test_probation_error_is_judged_in_place(login, agent):  # noqa: F811
    from hair_platform import agent_ownership

    conn, aid = agent["conn"], agent["id"]
    uid = lambda name: conn.execute("SELECT id FROM users WHERE username = ?", (name,)).fetchone()[0]  # noqa: E731
    b = conn.execute("INSERT INTO briefs (submitted_by, raw_text) VALUES (?, 'e2e 수습')", (uid("e2e_member"),)).lastrowid
    t = conn.execute("INSERT INTO tasks (brief_id, role_name) VALUES (?, '작성')", (b,)).lastrowid
    conn.execute("UPDATE agent_pool SET owner_user_id = ?, probation_since = datetime('now', '-1 day') WHERE id = ?", (uid("e2e_member"), aid))
    ids = [conn.execute("INSERT INTO deliverables (task_id, author_type, author_id, content, status) VALUES (?, 'agent', ?, '글', ?)", (t, aid, s)).lastrowid
           for s in ("approved", "approved", "rejected")]
    conn.commit()
    try:
        page = login("admin")
        page.evaluate("selectTab('agentowners')")
        page.click(f'[data-agent-overview-open="{aid}"]')
        button = f"[data-probation-error='{aid}'][data-kind='format']"
        page.wait_for_selector(button)
        page.click(button)
        # 2026-12-23 통합 뒤로는 이 판정 창이 이미 열린 에이전트 설정 창 위에 겹쳐 뜬다 — `.confirm-modal-box`가
        # 두 개(설정 창·판정 창)라 그 클래스만으로는 모호하다. 판정 창 전용 속성으로 정확히 집는다.
        page.fill("[data-text-modal-input]", "띄어쓰기")
        page.click("[data-text-ok]")
        page.wait_for_selector(button, state="detached")
        assert agent_ownership.probation(conn, aid)["streak"] == 2 and not page.errors
        # 사흘(영업일) 넘게 기다린 서명 요청
        conn.execute("UPDATE agent_pool SET level_pending = 'auto', level_pending_by = ?, autonomy = 'review' WHERE id = ?", (uid("e2e_manager"), aid))
        conn.execute("INSERT INTO audit_log (actor_id, action, subject_type, subject_id, created_at) VALUES (?, 'agent_level_pending_second_signer', "
                     "'agent_pool', ?, datetime('now', '-9 days'))", (uid("e2e_manager"), aid))
        conn.commit()
        page.evaluate("selectTab('inbox')")
        card = page.locator("[data-agent-group='agents_sign']", has_text="영업일째 기다리는 중")
        card.wait_for()
        assert card.locator(f"[data-ao-confirm-level='{aid}']").count() == 1 and not page.errors
    finally:  # 서버를 나눠 쓰는 다른 테스트를 위해 되돌린다
        conn.execute("UPDATE agent_pool SET level_pending = NULL, level_pending_by = NULL, probation_since = NULL WHERE id = ?", (aid,))
        conn.execute(f"DELETE FROM deliverables WHERE id IN ({','.join('?' * len(ids))})", ids)
        conn.commit()


def test_result_without_a_real_citation_is_marked(login, agent):  # noqa: F811
    conn, aid = agent["conn"], agent["id"]
    admin = conn.execute("SELECT id FROM users WHERE username = 'e2e_admin'").fetchone()[0]
    b = conn.execute("INSERT INTO briefs (submitted_by, raw_text) VALUES (?, 'e2e 인용')", (admin,)).lastrowid
    t = conn.execute("INSERT INTO tasks (brief_id, role_name) VALUES (?, '작성')", (b,)).lastrowid
    ids = []
    for text in ("연차는 15일입니다 [청크#7]", "근거 출처를 찾지 못했습니다"):
        ids.append(conn.execute("INSERT INTO deliverables (task_id, author_type, author_id, content, status) VALUES (?, 'agent', ?, ?, 'approved')",
                                (t, aid, text)).lastrowid)
        conn.execute("INSERT INTO agent_execution_jobs (task_id, requested_by, status, deliverable_id, retrieved_context) VALUES (?, ?, 'succeeded', ?, ?)",
                     (t, admin, ids[-1], "### [청크#7] 출처: 규정 (색인일 2026-12-01)\n연차는 15일"))
    conn.commit()
    page = login("admin")
    page.evaluate(f"openTaskWorkspace({t})")
    page.wait_for_selector(f"[data-no-citation='{ids[1]}']", state="attached")
    assert page.locator("[data-no-citation]").count() == 1 and not page.errors
