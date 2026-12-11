"""화면 제목 초점 테두리(2026-12-08 사용자 보고 — "홈으로 이동 시 선택 영역이 아닌데 홈이 선택된 것처럼 보인다").

화면이 바뀌면 화면 읽기 프로그램이 새 화면을 읽도록 제목(h2)에 초점을 둔다(`_focusScreenTitle`). Enter로 로그인하거나 키보드로
메뉴를 고르면 브라우저가 그 초점을 :focus-visible로 보고 "홈" 제목에 파란 테두리를 그려, 누를 수도 없는 제목이 선택된 것처럼
보였다. 화면이 알아서 옮긴 초점에는 테두리를 그리지 않고, "본문으로 건너뛰기"로 사용자가 직접 옮겼을 때만 보인다.
"""

from __future__ import annotations

from tests.e2e.conftest import USERS

TITLE_STATE = """() => {
  const a = document.activeElement;
  const cs = getComputedStyle(a);
  return { tag: a.tagName, text: a.textContent.trim(), focusVisible: a.matches(':focus-visible'), outline: cs.outlineStyle };
}"""


def test_auto_focused_title_has_no_ring_but_skip_link_does(browser, live_server):
    ctx = browser.new_context(viewport={"width": 1400, "height": 900}, locale="ko-KR")
    page = ctx.new_page()
    try:
        page.goto(live_server["url"])
        name, pw = USERS["admin"]
        page.fill("#login-username", name)
        page.fill("#login-password", pw)
        page.press("#login-password", "Enter")  # 키보드로 로그인 — 브라우저가 이후 초점을 :focus-visible로 본다
        page.wait_for_selector("#app-view", state="visible")
        page.wait_for_function("document.activeElement && document.activeElement.tagName === 'H2'")
        auto = page.evaluate(TITLE_STATE)
        assert auto["text"] == "홈" and auto["focusVisible"] is True
        assert auto["outline"] == "none", auto  # 화면 읽기용 초점 — 선택된 것처럼 보이면 안 된다

        # 키보드로 메뉴를 골라 화면을 바꿔도 제목에는 테두리가 없다
        page.locator("#tabs button", has_text="결과물").first.focus()  # 결재는 홈 위 탭으로 옮겼다(2026-12-11)
        page.keyboard.press("Enter")
        page.wait_for_function("document.querySelector('#content h2') && document.querySelector('#content h2').textContent.trim() === '결과물'")
        page.locator("#tabs button", has_text="홈").first.focus()
        page.keyboard.press("Enter")
        page.wait_for_function("document.querySelector('#content h2') && document.querySelector('#content h2').textContent.trim() === '홈'")
        for h in page.locator("#content h2[tabindex='-1']").all():
            assert h.evaluate("el => getComputedStyle(el).outlineStyle") == "none"

        # 본문으로 건너뛰기 — 사용자가 직접 옮긴 초점이라 테두리가 보인다
        page.focus("#skip-link")
        page.keyboard.press("Enter")
        skipped = page.evaluate(TITLE_STATE)
        assert skipped["tag"] == "H2" and skipped["outline"] == "solid", skipped
        # 다른 곳으로 옮기면 테두리 표시를 거둔다
        page.keyboard.press("Tab")
        assert page.evaluate("document.activeElement.tagName") != "H2"
        assert page.evaluate("document.querySelector('#content h2.focus-ring')") is None
    finally:
        ctx.close()
