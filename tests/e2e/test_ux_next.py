"""UX 개선 P0 남은 부분(2026-12-07) — 원하는 결과로 맡기기, 위험 낮음 한꺼번에 승인, 제안된 역할 한 번에 할 일로."""

from hair_platform import approvals


def _uid(conn, name):
    return conn.execute("SELECT id FROM users WHERE username = ?", (name,)).fetchone()[0]


def _tab(page, tab):
    page.evaluate("id => selectTab(id)", tab)
    page.wait_for_load_state("networkidle")


def test_bulk_approve_low_risk_results(login, live_server):
    conn = live_server["conn"]
    member = _uid(conn, "e2e_member")
    bid = conn.execute("INSERT INTO briefs (submitted_by, raw_text) VALUES (?, '일괄 승인 확인')", (member,)).lastrowid
    t = conn.execute("INSERT INTO tasks (brief_id, role_name) VALUES (?, '일괄 승인 할 일')", (bid,)).lastrowid
    ids = []
    for text in ("회의록 정리본입니다.", "주간 요약입니다."):
        d = conn.execute("INSERT INTO deliverables (task_id, author_type, author_id, content, status) VALUES (?, 'agent', 1, ?, 'pending_review')",
                         (t, text)).lastrowid
        ids += approvals.create_approval_chain(conn, member, "deliverable", d)
    conn.commit()
    page = login("admin")
    _tab(page, "approvals")
    bar = page.locator("#bulk-approve-bar")
    bar.wait_for(state="visible")
    # 막대는 위험 낮음 카드가 둘 이상이면 바로 뜬다 — CI에서는 앞 테스트가 남긴 결재 카드가 먼저 채워져, 이 테스트의 카드
    # 하나가 아직 결재 도우미를 불러오는 중에 눌러 그 카드가 빠졌다(2026-12-07 CI 실패 3회). 이 테스트의 카드 둘이 모두
    # "한꺼번에 승인 가능"으로 표시될 때까지 기다린다.
    # 결재 도우미는 앞의 6장만 자동으로 불러온다 — CI에서는 앞 테스트의 결재 카드가 많아 이 테스트의 카드가 7번째 뒤로
    # 밀려 도우미가 열리지 않았다(2026-12-08 CI). 그런 카드는 사람이 하듯 "결재 도우미 보기"를 누른다.
    for aid in ids:
        page.wait_for_selector(f'[data-dc-brief="{aid}"]', state="attached")
        load = page.locator(f'[data-dc-load-brief="{aid}"]')
        if load.count():
            load.click()
    for aid in ids:
        page.wait_for_selector(f'.decision-card[data-decision-card="{aid}"][data-bulk-ok="1"]', state="attached")
    assert "위험 낮음" in page.inner_text("#bulk-approve-btn")
    page.click("#bulk-approve-btn")
    page.click("[data-confirm-ok]")
    page.wait_for_function("document.getElementById('global-msg').innerText.includes('승인했습니다')")
    statuses = {r[0] for r in conn.execute(f"SELECT status FROM approvals WHERE id IN ({','.join('?' * len(ids))})", ids)}
    assert statuses == {"approved"}
    assert not page.errors  # type: ignore[attr-defined]


def test_intent_choice_and_one_click_split(login, live_server):
    page = login("manager")
    _tab(page, "home")
    page.check('input[name="wizard-intent"][value="reviewed"]')
    page.fill("#wizard-text", "3분기 영업 실적을 분석해서 경영진 보고서를 써 줘")
    page.click("#wizard-go")
    page.wait_for_selector("[data-wizard-pick]")
    first = page.locator(".home-way").first.inner_text()
    assert "정식 업무로 맡기기" in first
    page.locator("[data-wizard-pick]").first.click()
    page.wait_for_function("currentTab === 'briefs'")
    page.wait_for_selector("[data-brief-back]")  # 고른 뒤 여는 업무 한 건 화면이 끝난 다음에 다시 그린다(networkidle은 이미 지나 있어 기다리지 않았다 — 2026-12-19 CI)
    conn = live_server["conn"]
    brief_id = conn.execute("SELECT MAX(id) FROM briefs").fetchone()[0]
    conn.execute("UPDATE briefs SET stub_roles = ? WHERE id = ?", ('["데이터 분석가", "보고서 작성자"]', brief_id))
    conn.commit()
    _tab(page, "briefs")
    page.click(f'[data-decompose="{brief_id}"]')
    page.click(".assign-split > summary")  # 나누기는 접혀 있다(2026-12-11)
    page.click("#decompose-all-stub")
    page.wait_for_function("document.getElementById('global-msg').innerText.includes('할 일 2개')")
    assert conn.execute("SELECT COUNT(*) FROM tasks WHERE brief_id = ?", (brief_id,)).fetchone()[0] == 2
    assert not page.errors  # type: ignore[attr-defined]


def test_home_quick_chat_skips_recommendation_step(login, live_server):
    """바로 대화하기(2027-01-01, 진입 마찰 완화) — "추천 받기" 왕복 없이 대화를 바로 열고 글을 채운다."""
    conn = live_server["conn"]
    page = login("member")
    _tab(page, "home")
    page.fill("#wizard-text", "유지보수 계약서 손해배상 조항 검토해 줘")
    page.click("#wizard-quick-chat")
    page.wait_for_function("currentTab === 'conversations'")
    assert page.input_value("#conv-message-input") == "유지보수 계약서 손해배상 조항 검토해 줘"
    assert page.locator("[data-wizard-pick]").count() == 0  # 추천 화면은 거치지 않았다
    page.wait_for_function("document.getElementById('global-msg').innerText.includes('확인 후 보내기')")
    assert conn.execute("SELECT SUM(n) FROM ui_events WHERE kind = 'home_quick_chat' AND key = 'used'").fetchone()[0] == 1
    assert not page.errors  # type: ignore[attr-defined]
