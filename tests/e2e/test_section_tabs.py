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
    assert plat.is_visible() and not page.locator("#content h2", has_text="모델 추천·최적화 추천").is_visible()
    assert not page.errors  # type: ignore[attr-defined]
