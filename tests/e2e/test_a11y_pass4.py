"""접근성 4차·내용으로 찾기(2026-11-30) — 키보드 정렬·aria-sort, 누르는 곳 크기, 양식에 이은 오류, 움직임 줄이기, 메뉴 찾기의 내용 결과."""

from __future__ import annotations

import pytest

pytestmark = pytest.mark.e2e


def _tab(page, tab_id):
    page.evaluate("id => selectTab(id)", tab_id)
    page.wait_for_function("id => currentTab === id", arg=tab_id)
    page.wait_for_load_state("networkidle")


def test_table_sort_by_keyboard_announces_direction(login, live_server):
    page = login("admin")
    _tab(page, "agentpool")
    btn = page.locator("#content th[data-sort-col] .th-sort").first
    th = page.locator("#content th[data-sort-col]").first
    btn.focus()
    page.keyboard.press("Enter")
    assert th.get_attribute("aria-sort") == "ascending"
    page.keyboard.press("Space")
    assert th.get_attribute("aria-sort") == "descending"
    assert page.locator("#content th[aria-sort]").count() == 1  # 정렬 중인 열 하나만
    assert not page.errors  # type: ignore[attr-defined]


@pytest.mark.parametrize("role", ["admin", "member"])
def test_targets_are_at_least_24px_or_spaced(login, live_server, role):
    """WCAG 2.5.8 — 버튼·접는 제목은 24px 이상, 체크박스는 20px + 둘레 여백(24px 원 안에 다른 대상 없음)."""
    page = login(role)
    bad = {}
    for tid in page.evaluate("TABS.filter(t => t.roles.includes(ME.role)).map(t => t.id)"):
        _tab(page, tid)
        # 링크도 본다(2026-12-01, 접근성 5차) — 문장 속 링크(앞뒤에 글이 있는 것)는 WCAG 2.5.8 예외라 뺀다
        small = page.evaluate("""() => Array.from(document.querySelectorAll('#content button, #content summary, #content input[type=checkbox], #content a[href]'))
          .filter(e => e.offsetParent !== null)
          .filter(e => !(e.tagName === 'A' && (e.parentElement.textContent || '').trim().length > (e.textContent || '').trim().length + 1))
          .filter(e => { const r = e.getBoundingClientRect();
            return e.type === 'checkbox' ? (r.width < 20 || r.height < 20) : r.height < 24; })
          .map(e => e.tagName + '[' + (e.innerText || e.getAttribute('aria-label') || '').trim().slice(0, 15) + '] ' + Math.round(e.getBoundingClientRect().height))""")
        if small:
            bad[tid] = small[:5]
    assert not bad, bad


def test_server_error_is_written_into_the_submitted_form(login, live_server):
    page = login("admin")
    _tab(page, "humanpool")
    page.route("**/api/human-pool", lambda route: route.fulfill(status=400, content_type="application/json", body='{"detail": "invalid_human_assignee"}')
               if route.request.method == "POST" else route.continue_())
    if page.locator("#hp-user-id option").count() > 1:
        page.select_option("#hp-user-id", index=1)
    page.fill("#hp-name", "오류 확인")
    page.fill("#hp-role", "분석가")
    page.click("#hp-form button[type=submit]")
    err = page.locator("#hp-form > .form-error")
    err.wait_for()
    assert err.get_attribute("role") == "alert" and "맡길 수 없는 계정" in err.inner_text()
    assert page.get_attribute("#hp-form", "aria-describedby") == err.get_attribute("id")
    # 필수 빈칸은 브라우저가 막고 그 칸을 aria-invalid로
    page.fill("#hp-role", "")
    page.click("#hp-form button[type=submit]")
    assert page.get_attribute("#hp-role", "aria-invalid") == "true"
    page.fill("#hp-role", "다시")
    assert page.get_attribute("#hp-role", "aria-invalid") is None


def test_reduced_motion_is_respected(login, live_server, browser):
    ctx = browser.new_context(reduced_motion="reduce")
    page = ctx.new_page()
    page.goto(live_server["url"])
    page.wait_for_function("typeof scrollMotion === 'function'")
    assert page.evaluate("scrollMotion()") == "auto"
    ctx.close()
    normal = login("member")
    assert normal.evaluate("scrollMotion()") == "smooth"


def test_menu_search_finds_conversation_content(login, live_server):
    from hair_platform import conversations

    conn = live_server["conn"]
    member = conn.execute("SELECT id FROM users WHERE username = 'e2e_member'").fetchone()[0]
    cid = conversations.create_conversation(conn, member, "분기 회의")["id"]
    conn.execute("INSERT INTO conversation_messages (conversation_id, author_type, author_id, content) VALUES (?, 'human', ?, ?)",
                 (cid, member, "체리토마토 계약 조건을 다시 보자"))
    conn.commit()
    try:
        page = login("member")
        page.evaluate("openMenuSearch()")
        page.fill("#menu-search-input", "체리토마토")
        hit = page.locator("#menu-search-results li", has_text="체리토마토")
        hit.wait_for()
        assert hit.locator(".menu-search-kind").inner_text() == "대화"
        hit.click()
        page.wait_for_function("currentTab === 'conversations'")
        page.wait_for_selector("#conv-message-input")
        assert not page.errors  # type: ignore[attr-defined]
    finally:
        conversations.delete_conversation(conn, cid, member)


def test_menu_search_is_an_accessible_combobox(login, live_server):
    """↑↓로 고른 결과를 화면 읽기 프로그램이 따라간다 — 입력칸 combobox + aria-activedescendant, 목록 listbox·option."""
    page = login("admin")
    page.evaluate("openMenuSearch()")
    page.fill("#menu-search-input", "비용")
    page.wait_for_selector("#menu-search-results li[role=option][aria-selected=true]")
    inp = page.locator("#menu-search-input")
    assert inp.get_attribute("role") == "combobox" and inp.get_attribute("aria-expanded") == "true"
    assert page.get_attribute("#menu-search-results", "role") == "listbox"
    first = inp.get_attribute("aria-activedescendant")
    page.keyboard.press("ArrowDown")
    second = inp.get_attribute("aria-activedescendant")
    assert first != second and page.get_attribute("#" + second, "aria-selected") == "true"
    assert page.get_attribute("#" + first, "aria-selected") == "false"


def test_focus_survives_redraw_and_dialog_close(login, live_server):
    """접근성 6차(2026-12-01, WCAG 2.4.3) — 저장 뒤 같은 화면을 다시 그려도, 창을 닫아도 초점이 페이지 맨 처음(body)으로 가지 않는다."""
    page = login("admin")
    _tab(page, "admin")
    btn = page.locator("#content [data-set-role]").first
    key = btn.get_attribute("data-set-role")
    btn.focus()
    page.evaluate("() => selectTab(currentTab, { preserveScroll: true })")  # 저장 뒤의 refresh()와 같다
    assert page.evaluate("document.activeElement.dataset.setRole") == key
    # 창 — 연 버튼으로 돌아간다
    page.click("#whoami")
    page.wait_for_selector("#my-account-overlay")
    page.keyboard.press("Escape")
    page.wait_for_function("document.activeElement && document.activeElement.id === 'whoami'")
    page.click("#menu-search-btn")
    page.wait_for_selector("#menu-search-input")
    page.keyboard.press("Escape")
    page.wait_for_function("document.activeElement && document.activeElement.id === 'menu-search-btn'")
    _tab(page, "agentpool")
    opener = page.locator("[data-open-agent-settings]").first
    aid = opener.get_attribute("data-open-agent-settings")
    opener.click()
    page.wait_for_selector(".confirm-modal-overlay")
    page.keyboard.press("Escape")
    page.wait_for_function("aid => document.activeElement && document.activeElement.dataset.openAgentSettings === aid", arg=aid)
    assert not page.errors  # type: ignore[attr-defined]


def test_wizard_result_is_announced_and_focused(login, live_server):
    """접근성 점검(2026-12-19, UX 개선 15번) — 키보드로 맡기기: 추천을 받으면 결과를 화면 낭독기에 알리고, 첫 추천 버튼으로 옮긴다."""
    page = login("member")
    _tab(page, "home")
    page.focus("#wizard-text")
    page.keyboard.type("다음 주 거래처에 보낼 제안서 초안 써 줘")
    page.keyboard.press("Tab")
    assert page.evaluate("document.activeElement.id") == "wizard-go"
    page.keyboard.press("Enter")
    page.wait_for_function("document.activeElement && document.activeElement.hasAttribute('data-wizard-pick')")
    assert page.inner_text("#wizard-live").startswith("추천 ")
    assert page.get_attribute("#wizard-live", "aria-live") == "polite"
    assert not page.errors  # type: ignore[attr-defined]


def test_markdown_checklist_boxes_have_names(login, live_server):
    """마크다운 체크 목록(- [ ]) 상자는 표시일 뿐 — 이름 없는 체크 상자로 읽히지 않게(2026-12-19)."""
    page = login("member")
    html = page.evaluate("_renderMarkdown('- [ ] 남은 일\\n- [x] 끝난 일')")
    assert 'aria-label="남은 항목"' in html and 'aria-label="완료한 항목"' in html
