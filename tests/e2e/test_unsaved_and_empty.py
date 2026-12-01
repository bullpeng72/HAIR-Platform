"""저장하지 않은 입력 지키기·빈 화면의 다음 할 일(2026-11-30, 사용성 Phase G)."""

from __future__ import annotations

import pytest

pytestmark = pytest.mark.e2e


def _tab(page, tab_id):
    page.evaluate("id => selectTab(id)", tab_id)
    page.wait_for_function("id => currentTab === id", arg=tab_id)
    page.wait_for_load_state("networkidle")


def test_leaving_with_typed_input_asks_first(login, live_server):
    page = login("admin")
    _tab(page, "humanpool")
    page.fill("#hp-role", "적다 만 역할")
    page.click('#tabs button[data-tab="home"]')
    modal = page.locator(".confirm-modal-box")
    modal.wait_for()
    assert "저장하지 않은 내용" in modal.inner_text()
    page.click("[data-confirm-cancel]")  # 남아서 저장하기
    assert page.evaluate("currentTab") == "humanpool"
    assert page.input_value("#hp-role") == "적다 만 역할"  # 적은 내용이 그대로
    assert page.evaluate("document.activeElement.id") == "hp-role"
    # 같은 화면 새로고침(저장 뒤)은 묻지 않는다 — 다시 그리면 새 칸이 되어 표시도 사라진다
    page.evaluate("() => selectTab(currentTab, { preserveScroll: true })")
    assert page.locator(".confirm-modal-box").count() == 0
    # 다시 적고 이번엔 떠난다
    page.fill("#hp-role", "다시 적음")
    page.click('#tabs button[data-tab="home"]')
    page.locator(".confirm-modal-box").wait_for()
    page.click("[data-confirm-ok]")
    page.wait_for_function("currentTab === 'home'")
    # 화면 코드가 채운 값은 세지 않고, 원래 값으로 되돌린 칸도 세지 않는다
    _tab(page, "humanpool")
    page.evaluate("document.getElementById('hp-role').value = '코드가 채움'")
    page.fill("#hp-department", "x")
    page.fill("#hp-department", "")
    page.click('#tabs button[data-tab="home"]')
    page.wait_for_function("currentTab === 'home'")
    assert page.locator(".confirm-modal-box").count() == 0
    # 검색·필터 양식은 묻지 않는다
    _tab(page, "audit")
    page.select_option("#a-actor", index=1)  # 사용자 목록은 늘 있다
    page.click('#tabs button[data-tab="home"]')
    page.wait_for_function("currentTab === 'home'")
    assert not page.errors  # type: ignore[attr-defined]


GENERIC = ("아직 항목이 없습니다.", "목록이 비어 있습니다.")


@pytest.mark.parametrize("role", ["admin", "member", "viewer"])
def test_empty_lists_say_what_to_do_next(login, live_server, role):
    page = login(role)
    bad = {}
    for tid in page.evaluate("TABS.filter(t => t.roles.includes(ME.role)).map(t => t.id)"):
        _tab(page, tid)
        cells = page.evaluate("Array.from(document.querySelectorAll('#content .table-empty td')).filter(e => e.offsetParent !== null).map(e => e.innerText.trim())")
        generic = [c for c in cells if c in GENERIC]
        if generic:
            bad[tid] = generic
    assert not bad, bad


def test_using_typed_text_with_its_button_does_not_ask(login, live_server):
    """양식 밖 긴 글은 같은 상자의 버튼으로 "쓴" 뒤 앱이 화면을 옮겨도 묻지 않는다(홈 "AI에게 일 맡기기"에서 추천 받기)."""
    page = login("member")
    page.fill("#wizard-text", "회의록을 요약해 주세요")
    page.click('#tabs button[data-tab="mywork"]')  # 쓰지 않고 떠나면 묻는다
    page.locator(".confirm-modal-box").wait_for()
    page.click("[data-confirm-cancel]")
    page.click("#wizard-go")  # 추천 받기 = 적은 글을 썼다
    page.wait_for_selector("#wizard-result")
    page.click('#tabs button[data-tab="mywork"]')
    page.wait_for_function("currentTab === 'mywork'")
    assert page.locator(".confirm-modal-box").count() == 0
    assert not page.errors  # type: ignore[attr-defined]


def test_user_admin_screen_without_typing_does_not_ask(login, live_server):
    """사용자 보고(2026-12-01) — 사용자 관리에서 아무것도 적지 않았는데 "저장하지 않은 내용 2칸" 경고: 브라우저가 관리자 자신의
    로그인을 새 계정 칸에 자동으로 채웠다. 새 계정·비밀번호 재설정 칸은 자동 채우기를 막고, 자동 채운 칸은 세지 않는다."""
    page = login("admin")
    _tab(page, "admin")
    assert page.get_attribute("#u-username", "autocomplete") == "off"
    assert page.get_attribute("#u-password", "autocomplete") == "new-password"
    assert page.evaluate("Array.from(document.querySelectorAll('#content input[id^=pw-]')).every(i => i.autocomplete === 'new-password')")
    page.click('#tabs button[data-tab="home"]')
    page.wait_for_function("currentTab === 'home'")
    assert page.locator(".confirm-modal-box").count() == 0
    # 사람이 직접 적으면 여전히 묻는다
    _tab(page, "admin")
    page.fill("#u-username", "new-person")
    page.click('#tabs button[data-tab="home"]')
    page.locator(".confirm-modal-box").wait_for()
    page.click("[data-confirm-ok]")
    page.wait_for_function("currentTab === 'home'")
