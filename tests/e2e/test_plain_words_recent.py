"""구성원 화면의 쉬운 말·메뉴 찾기의 최근 본 화면(2026-11-30, 사용성 Phase H)."""

from __future__ import annotations

import pytest

pytestmark = pytest.mark.e2e

VISIBLE_TEXT = """() => { const out = []; const w = document.createTreeWalker(document.getElementById('content'), NodeFilter.SHOW_TEXT);
  let n; while ((n = w.nextNode())) { const el = n.parentElement; const d = el.closest('details');
    if ((d && !d.open && !el.closest('summary')) || el.offsetParent === null) continue; out.push(n.nodeValue); }
  return out.join(' '); }"""


def _tab(page, tab_id):
    page.evaluate("id => selectTab(id)", tab_id)
    page.wait_for_function("id => currentTab === id", arg=tab_id)
    page.wait_for_load_state("networkidle")


@pytest.mark.parametrize("tab_id", ["home", "conversations", "mywork", "integrations"])
def test_member_screens_say_ai_agent_not_agent(login, live_server, tab_id):
    page = login("member")
    _tab(page, tab_id)
    text = page.evaluate(VISIBLE_TEXT)
    assert "Agent" not in text and "curl" not in text and "Bearer" not in text


def test_api_key_example_is_folded_for_developers(login, live_server):
    page = login("member")
    _tab(page, "integrations")
    assert "다른 프로그램" in page.evaluate(VISIBLE_TEXT)
    page.click(".dev-example summary")
    assert "curl" in page.evaluate(VISIBLE_TEXT)


def test_menu_search_lists_recent_screens_first(login, live_server):
    page = login("admin")
    for tid in ("cost", "humanpool", "pipelines", "approvals"):
        _tab(page, tid)
    page.evaluate("openMenuSearch()")
    page.wait_for_selector("#menu-search-results li")
    first = page.locator("#menu-search-results li").all_inner_texts()[:3]
    labels = page.evaluate("ids => ids.map(id => TABS.find(t => t.id === id).label)", ["pipelines", "humanpool", "cost"])
    for text, label in zip(first, labels, strict=True):
        assert text.startswith("최근") and label in text  # 가장 최근 것부터, 지금 화면(결재)은 빼고
    page.keyboard.press("Escape")
    # 새로고침해도 이 브라우저에는 남는다
    page.reload()
    page.wait_for_function("typeof ME !== 'undefined' && ME && currentTab")
    page.evaluate("openMenuSearch()")
    page.wait_for_selector("#menu-search-results li")
    assert page.locator("#menu-search-results li").first.inner_text().startswith("최근")
    assert not page.errors  # type: ignore[attr-defined]
