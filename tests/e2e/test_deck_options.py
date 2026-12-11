"""발표자료 생성 옵션(2026-12-08) — 실제 브라우저로 본다.

- 테마마다 모든 표면(light·parch·dark·black)에서 글자와 배경 대비 4.5:1 이상(WCAG AA) — 2026-11-16 색 대비 버그 보고 이후
  디자인은 플랫폼이 책임진다. 측정하며 기본 테마의 출처 글자(--ink-3)가 parch에서 4.15라 #6e6e73으로 고쳤다.
- 꼬리말·쪽 번호가 표지를 빼고 그려지고, 글자 크기 옵션이 실제 크기를 바꾼다.
- 워크스페이스에서 "발표자료(HTML)"를 고르면 옵션 상자가 열리고, 실행 직전 할 일에 저장된다. 만든 발표자료는 "테마 바꾸기".
- admin 조직 정책의 발표자료 기본값.
"""

from __future__ import annotations

import json

import pytest

from hair_platform import presentation_deck

pytestmark = [pytest.mark.e2e, pytest.mark.usefixtures("cleanup_seeded_rows")]


SLIDES = "".join(
    f'<section class="slide statement {s}"><p class="eyebrow">장</p><h2>제목 {s}</h2><p class="sub">본문 {s}</p>'
    f'<ul class="points"><li>항목</li></ul><p class="src">출처 {s}</p></section>'
    for s in ("", "parch", "dark", "black"))
DECK = f'<main class="hair-deck"><section class="slide cover black"><h1 class="hero">표지</h1></section>{SLIDES}</main>'

CONTRAST_JS = r"""() => {
  const lum = c => { const m = c.match(/[\d.]+/g).map(Number); const f = v => { v /= 255; return v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4; };
    return 0.2126 * f(m[0]) + 0.7152 * f(m[1]) + 0.0722 * f(m[2]); };
  const ratio = (a, b) => { const x = lum(a), y = lum(b); return (Math.max(x, y) + 0.05) / (Math.min(x, y) + 0.05); };
  const out = [];
  document.querySelectorAll('section.statement').forEach(s => {
    const bg = getComputedStyle(s).backgroundColor;
    for (const sel of ['h2', '.sub', 'li', '.src', '.eyebrow']) {
      out.push([s.className, sel, ratio(getComputedStyle(s.querySelector(sel)).color, bg)]);
    }
  });
  return out;
}"""


def test_every_theme_meets_text_contrast(browser):
    ctx = browser.new_context(viewport={"width": 1400, "height": 900})
    page = ctx.new_page()
    try:
        for theme in presentation_deck.THEMES:
            for accent in presentation_deck.ACCENTS:
                opts = presentation_deck.normalize_options({"theme": theme, "accent": accent})
                page.set_content(presentation_deck.finalize(DECK, opts))
                low = [(theme, accent, cls, sel, round(r, 2)) for cls, sel, r in page.evaluate(CONTRAST_JS) if r < 4.5]
                assert low == [], low
    finally:
        ctx.close()


def test_footer_page_numbers_and_text_size_render(browser):
    ctx = browser.new_context(viewport={"width": 1400, "height": 900})
    page = ctx.new_page()
    try:
        page.set_content(presentation_deck.finalize(DECK, presentation_deck.normalize_options(
            {"footer": "사내 한정", "page_numbers": True})))
        marks = page.evaluate("""() => [...document.querySelectorAll('.slide')].map(s => [
            getComputedStyle(s, '::after').content, getComputedStyle(s, '::before').content,
            parseFloat(getComputedStyle(s, '::after').fontSize)])""")
        assert marks[0][0] in ("none", "normal") and marks[0][1] in ("none", "normal")  # 표지는 빼고
        assert all("사내 한정" in m[0] for m in marks[1:]), marks
        assert all(m[1] not in ("none", "normal") for m in marks[1:]), marks  # 쪽 번호
        # 2026-12-08 보고 "모든 쪽에서 1" — 슬라이드가 크기 컨테이너라 CSS counter가 장마다 갇혔다. 장마다 실제 번호를 적는다.
        assert page.evaluate("[...document.querySelectorAll('.slide')].map(s => s.dataset.page)") == ["1", "2", "3", "4", "5"]
        assert all(8 < m[2] < 30 for m in marks[1:]), marks  # 슬라이드 크기에 맞춘 작은 글자

        sizes = {}
        for density in ("normal", "compact", "large"):
            page.set_content(presentation_deck.finalize(DECK, presentation_deck.normalize_options({"density": density})))
            sizes[density] = page.evaluate("parseFloat(getComputedStyle(document.querySelector('section.statement h2')).fontSize)")
        assert sizes["compact"] < sizes["normal"] < sizes["large"], sizes
    finally:
        ctx.close()


def _uid(conn, name):
    return conn.execute("SELECT id FROM users WHERE username = ?", (name,)).fetchone()[0]


def _tab(page, tab_id):
    page.evaluate("id => selectTab(id)", tab_id)
    page.wait_for_function("id => currentTab === id", arg=tab_id)
    page.wait_for_load_state("networkidle")


def test_workspace_deck_options_then_restyle(login, live_server):
    conn = live_server["conn"]
    member = _uid(conn, "e2e_member")
    bid = conn.execute("INSERT INTO briefs (submitted_by, raw_text) VALUES (?, '발표자료 옵션 확인')", (member,)).lastrowid
    tid = conn.execute("INSERT INTO tasks (brief_id, role_name) VALUES (?, '발표자료 옵션 할 일')", (bid,)).lastrowid
    agent = conn.execute("SELECT id FROM agent_pool WHERE status = 'active' ORDER BY id LIMIT 1").fetchone()[0]
    conn.execute("INSERT INTO assignments (task_id, resource_type, resource_id, requested_by, status) "
                 "VALUES (?, 'agent', ?, ?, 'confirmed')", (tid, agent, member))
    did = conn.execute("INSERT INTO deliverables (task_id, author_type, author_id, content, content_type, status) "
                       "VALUES (?, 'agent', ?, ?, 'html', 'approved')",  # 최종 결과 카드에 보인다
                       (tid, agent, presentation_deck.finalize(DECK))).lastrowid
    conn.commit()

    page = login("member")
    _tab(page, "mywork")
    page.evaluate("t => renderCollabWorkspace(t, 'mywork-detail')", tid)
    page.click(".ws-redo > summary")  # 결과가 나와 접혀 있다(2026-12-11)
    page.click('[data-ws-tab="agent"]')
    page.select_option("#ws-execute-content-type", "deck")
    page.wait_for_selector("#ws-execute-content-type-deck .deck-theme-chip")
    page.check('input[name="ws-execute-content-type-d-theme"][value="dark"]')
    page.select_option("#ws-execute-content-type-d-audience", "executive")
    page.fill("#ws-execute-content-type-d-footer", "전략기획팀")
    # 실행 직전 단계만(실제 AI 호출 없이) — 옵션을 할 일에 저장하고 HTML로 보낸다
    assert page.evaluate("t => contentTypeForRun('ws-execute-content-type', t)", tid) == "html"
    saved = json.loads(conn.execute("SELECT deck_options FROM tasks WHERE id = ?", (tid,)).fetchone()[0])
    assert saved["theme"] == "dark" and saved["audience"] == "executive" and saved["footer"] == "전략기획팀"

    final_card = page.locator(".final-result-card")
    assert final_card.locator("[data-deck-pptx]").count() == 1  # 최종 결과 카드에도 PowerPoint로 받기(2026-12-08 보고)
    final_card.locator(f'[data-deck-retheme^="deliverable:{did}:"]').click()
    page.wait_for_selector("#deck-restyle-title")
    page.check('input[name="deck-restyle-theme"][value="contrast"]')
    page.check("#deck-restyle-pages")
    page.click("[data-restyle-ok]")
    page.wait_for_function("document.getElementById('global-msg').innerText.includes('테마를 바꿨습니다')")
    content = conn.execute("SELECT content FROM deliverables WHERE id = ?", (did,)).fetchone()[0]
    assert 'data-theme="contrast"' in content and 'data-page-numbers="1"' in content
    assert not page.errors  # type: ignore[attr-defined]


def test_admin_sets_company_deck_defaults(login, live_server):
    conn = live_server["conn"]
    page = login("admin")
    _tab(page, "admin")
    page.wait_for_selector("#deck-defaults-form")
    page.check('input[name="deck-def-theme"][value="warm"]')
    page.fill("#deck-def-footer", "ACME 사내 한정")
    page.click("#deck-defaults-form button[type=submit]")
    page.wait_for_function("document.getElementById('global-msg').innerText.includes('발표자료 기본값')")
    stored = json.loads(conn.execute("SELECT deck_defaults FROM org_policy WHERE id = 1").fetchone()[0])
    assert stored["theme"] == "warm" and stored["footer"] == "ACME 사내 한정"
    page.click("#deck-def-reset")
    page.wait_for_function("() => { const r = document.querySelector('input[name=\"deck-def-theme\"][value=\"default\"]'); return r && r.checked; }")
    assert not page.errors  # type: ignore[attr-defined]


def test_gallery_and_chat_show_powerpoint_and_theme_buttons(login, live_server):
    """2026-12-08 사용자 보고 — "HTML 방식인데 PPT로 받기가 없음, 테마 수정 기능이 보이지 않음". 갤러리 카드와 대화 답변에도."""
    conn = live_server["conn"]
    member = _uid(conn, "e2e_member")
    bid = conn.execute("INSERT INTO briefs (submitted_by, raw_text) VALUES (?, '갤러리 발표자료')", (member,)).lastrowid
    tid = conn.execute("INSERT INTO tasks (brief_id, role_name) VALUES (?, '갤러리 발표자료 할 일')", (bid,)).lastrowid
    agent = conn.execute("SELECT id FROM agent_pool WHERE status = 'active' ORDER BY id LIMIT 1").fetchone()[0]
    conn.execute("INSERT INTO assignments (task_id, resource_type, resource_id, requested_by, status) "
                 "VALUES (?, 'agent', ?, ?, 'confirmed')", (tid, agent, member))
    did = conn.execute("INSERT INTO deliverables (task_id, author_type, author_id, content, content_type, status) "
                       "VALUES (?, 'agent', ?, ?, 'html', 'approved')", (tid, agent, presentation_deck.finalize(DECK))).lastrowid
    cid = conn.execute("INSERT INTO conversations (created_by, title) VALUES (?, '발표자료 대화')", (member,)).lastrowid
    conn.execute("INSERT INTO conversation_participants (conversation_id, participant_type, participant_id, invited_by) "
                 "VALUES (?, 'human', ?, ?)", (cid, member, member))
    mid = conn.execute("INSERT INTO conversation_messages (conversation_id, author_type, author_id, content) "
                       "VALUES (?, 'agent', ?, ?)", (cid, agent, presentation_deck.finalize(DECK))).lastrowid
    conn.commit()

    page = login("member")
    _tab(page, "gallery")
    card = page.locator(f'.gallery-card[data-gallery-id="{did}"]')
    card.wait_for()
    assert card.locator("[data-deck-pptx]").count() == 1
    card.locator("[data-deck-retheme]").click()
    page.wait_for_selector("#deck-restyle-title")
    page.check('input[name="deck-restyle-theme"][value="warm"]')
    page.click("[data-restyle-ok]")
    page.wait_for_function("document.getElementById('global-msg').innerText.includes('테마를 바꿨습니다')")
    assert 'data-theme="warm"' in conn.execute("SELECT content FROM deliverables WHERE id = ?", (did,)).fetchone()[0]

    _tab(page, "conversations")
    page.evaluate("id => _openConversationFromNotification(id)", cid)
    msg = page.locator(f'[data-deck-pptx="message:{mid}:{cid}"]')
    msg.wait_for()
    assert page.locator(f'[data-deck-retheme="message:{mid}:{cid}"]').count() == 1
    assert not page.errors  # type: ignore[attr-defined]
