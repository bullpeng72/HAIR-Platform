"""과밀 화면 나누기(2026-11-30, 사용성 Phase F) — 연동 설정은 구역 탭으로 한 번에 한 구역, 모델 최적화는 바꿀 것만 먼저."""

from __future__ import annotations

import pytest

pytestmark = pytest.mark.e2e


def _tab(page, tab_id):
    page.evaluate("id => selectTab(id)", tab_id)
    page.wait_for_function("id => currentTab === id", arg=tab_id)
    page.wait_for_load_state("networkidle")


def _visible_inputs(page):
    return page.evaluate("Array.from(document.querySelectorAll('#content input:not([type=hidden]), #content select, #content textarea')).filter(e => e.offsetParent !== null).length")


def test_integrations_split_into_section_tabs(login, live_server):
    page = login("admin")
    _tab(page, "integrations")
    tabs = page.locator("[data-section-tab]")
    assert tabs.count() == 4
    assert page.get_attribute('[data-section-tab="keys"]', "aria-selected") == "true"
    assert page.is_visible("#apikey-form") and not page.is_visible("#schedule-form")
    assert _visible_inputs(page) < 15  # 예전엔 한 화면에 60개
    page.click('[data-section-tab="auto"]')
    assert page.is_visible("#schedule-form") and not page.is_visible("#apikey-form")
    page.wait_for_selector("#ext-flow-slot h3", state="attached")
    assert page.is_visible("#ext-flow-slot")  # 외부 입력 트리거도 "자동 실행"에
    # 저장 뒤 다시 그려도 고른 탭이 그대로
    page.evaluate("() => selectTab(currentTab, { preserveScroll: true })")  # refresh()와 같고, 다 그릴 때까지 기다린다
    assert page.get_attribute('[data-section-tab="auto"]', "aria-selected") == "true"
    assert page.is_visible("#schedule-form")
    # 키보드 — 탭 목록에서 →로 다음 구역
    page.focus('[data-section-tab="auto"]')
    page.keyboard.press("ArrowRight")
    assert page.get_attribute('[data-section-tab="notify"]', "aria-selected") == "true"
    assert page.evaluate("document.activeElement.dataset.sectionTab") == "notify"
    # 구역이 하나뿐인 구성원은 탭 없이
    member = login("member")
    _tab(member, "integrations")
    assert member.locator("[data-section-tab]").count() == 0
    assert member.is_visible("#apikey-form")
    assert not page.errors and not member.errors  # type: ignore[attr-defined]


def test_optimize_shows_changed_first_and_splits_platform_settings(login, live_server):
    page = login("admin")
    _tab(page, "agentoptimize")
    assert page.get_attribute('[data-section-tab="agents"]', "aria-selected") == "true"
    rows = page.locator(".optimize-apply-check")
    changed = page.locator('.optimize-apply-check[data-changed="1"]')
    total = page.evaluate("Number((document.querySelector('#optimize-show-all') || {textContent: '(0)'}).textContent.match(/\\((\\d+)\\)/)?.[1] || 0)")
    if page.locator("#optimize-show-all").count():
        assert rows.count() == changed.count() < total  # 바꿀 것만 먼저
        page.click("#optimize-show-all")
        page.wait_for_function("n => document.querySelectorAll('.optimize-apply-check').length === n", arg=total)
        assert page.get_attribute("#optimize-show-all", "aria-pressed") == "true"
    plat = page.locator("#content h2", has_text="플랫폼 공통 기본 LLM")
    assert not plat.is_visible()
    page.click('[data-section-tab="platform"]')
    assert plat.is_visible() and not page.locator("#content h2", has_text="에이전트별 모델 일괄 적용").is_visible()
    assert not page.errors  # type: ignore[attr-defined]


def test_optimize_apply_all_and_capped_agent_table(login, live_server):
    """긴 화면 줄이기(2026-11-30, Phase J) — 최적화는 한 줄 요약 + 추천대로 모두 적용, 에이전트 표는 20줄 + 더 보기(할 일 걸린 줄은 늘)."""
    page = login("admin")
    _tab(page, "agentoptimize")
    if page.locator("#apply-all-changed-optimize").count():
        assert page.locator("details.opt-tier").count() >= 1
        page.click("#apply-all-changed-optimize")
        box = page.locator(".confirm-modal-box")
        box.wait_for()
        assert "에이전트에 추천 설정을 적용합니다" in box.inner_text()
        page.click("[data-confirm-cancel]")  # 실제로 바꾸지는 않는다
    # 에이전트 표는 업무 영역별로 묶인다(2026-12-18, UX 개선 P2-12) — 한 영역이 20줄을 넘을 때만 줄인다. 파이프라인에 없는 에이전트는 "공통·기타".
    conn = live_server["conn"]
    for i in range(22):
        conn.execute("INSERT OR IGNORE INTO agent_pool (role_name, skill_tags, status) VALUES (?, '[]', 'active')", (f"E2E 캡 {i:02d}",))
    conn.commit()
    try:
        _tab(page, "agentpool")
        assert page.locator("#content details.agent-group").count() >= 1
        rows = page.locator("#content table.capped > tbody > tr")
        assert rows.count() > 20
        visible = page.evaluate("Array.from(document.querySelectorAll('#content table.capped > tbody > tr')).filter(r => r.offsetParent !== null).length")
        assert visible == 20
        page.click("[data-table-more]")
        assert page.evaluate("Array.from(document.querySelectorAll('#content table.capped > tbody > tr')).every(r => r.offsetParent !== null)")
        assert page.get_attribute("[data-table-more]", "aria-expanded") == "true"
        # 표 검색은 20줄 밖도 찾는다 — 묶음마다 검색 칸이 있으므로 줄인 표의 것
        page.click("[data-table-more]")
        last = page.evaluate("document.querySelector('#content table.capped > tbody > tr:last-child td b').textContent")
        page.fill("#content .table-wrap:has(table.capped) .table-filter", last)
        assert page.locator("#content table.capped > tbody > tr", has_text=last).first.is_visible()
        assert not page.errors  # type: ignore[attr-defined]
    finally:  # 같은 서버를 쓰는 뒤 테스트의 에이전트가 20줄 밖으로 밀리지 않게
        conn.execute("DELETE FROM agent_pool WHERE role_name LIKE 'E2E 캡 %'")
        conn.commit()
