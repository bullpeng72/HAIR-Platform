"""접근성 기본 점검(2026-11-30, 접근성 2차) — 모든 화면에서 이름 없는 입력칸·버튼, alt 없는 그림, 건너뛴 제목 단계를 센다.

axe-core 같은 외부 도구 없이 WCAG 2.1 AA의 자동으로 확인할 수 있는 몇 가지만(1.1.1 대체 텍스트, 1.3.1/4.1.2 이름·역할, 2.4.6 제목).
"""

from __future__ import annotations

import pytest

pytestmark = pytest.mark.e2e

SCAN_JS = r"""
() => {
  const name = el => {
    if (el.getAttribute("aria-label") || el.getAttribute("aria-labelledby") || el.getAttribute("title")) return true;
    if (el.id && document.querySelector('label[for="' + CSS.escape(el.id) + '"]')) return true;
    if (el.closest("label")) return true;
    return false;
  };
  const visible = el => !!(el.offsetWidth || el.offsetHeight || el.getClientRects().length);
  const root = document.getElementById("content");
  const fields = Array.from(root.querySelectorAll("input:not([type=hidden]):not([type=submit]):not([type=button]), select, textarea"))
    .filter(visible).filter(el => !name(el)).map(el => el.outerHTML.slice(0, 120));
  const buttons = Array.from(root.querySelectorAll("button")).filter(visible)
    .filter(b => !(b.textContent || "").trim() && !b.getAttribute("aria-label") && !b.getAttribute("title")).map(b => b.outerHTML.slice(0, 120));
  const imgs = Array.from(root.querySelectorAll("img:not([alt])")).filter(visible).map(i => i.outerHTML.slice(0, 120));
  // 색만으로 알리는 표시(WCAG 1.4.1) — 색이 칠해진 작은 칸에 글자가 없고, 이름도 없고, 화면 읽기에서 숨기지도 않았다
  const meaningful = t => /[A-Za-z0-9가-힣]/.test(t || "");
  const colorOnly = Array.from(root.querySelectorAll("span, i, div")).filter(visible).filter(el => {
    if (el.closest("[aria-hidden=true], [role=img][aria-label]") || el.getAttribute("aria-label") || el.getAttribute("title")) return false;
    const bg = getComputedStyle(el).backgroundColor;
    const colored = bg && bg !== "rgba(0, 0, 0, 0)" && bg !== "rgb(255, 255, 255)" && !/^rgb\((2[3-5]\d), (2[3-5]\d), (2[3-5]\d)\)$/.test(bg);
    return colored && el.offsetWidth < 40 && el.offsetHeight < 40 && !meaningful(el.textContent) && !meaningful(el.parentElement && el.parentElement.textContent);
  }).map(el => el.outerHTML.slice(0, 120));
  // 상태 배지는 기호만이 아니라 말이 있다(✓ 정상, ⚠ 확인)
  const badges = Array.from(root.querySelectorAll(".gate-badge")).filter(visible).filter(b => !meaningful(b.textContent) && !b.getAttribute("aria-label")).map(b => b.outerHTML.slice(0, 120));
  const heads = Array.from(root.querySelectorAll("h1,h2,h3,h4,h5,h6")).filter(visible).map(h => Number(h.tagName[1]));
  const skips = [];
  for (let i = 1; i < heads.length; i++) if (heads[i] > heads[i - 1] + 1) skips.push(heads[i - 1] + "→" + heads[i]);
  return { fields, buttons, imgs, skips, colorOnly, badges };
}
"""


def _tab(page, tab_id):
    page.evaluate("id => selectTab(id)", tab_id)
    page.wait_for_function("id => currentTab === id", arg=tab_id)
    page.wait_for_load_state("networkidle")


@pytest.mark.parametrize("role", ["admin", "member", "viewer"])
def test_every_screen_has_named_controls(login, live_server, role):
    page = login(role)
    ids = page.evaluate("TABS.filter(t => t.roles.includes(ME.role)).map(t => t.id)")
    problems = {}
    for tid in ids:
        _tab(page, tid)
        r = page.evaluate(SCAN_JS)
        bad = {k: v for k, v in r.items() if v}
        if bad:
            problems[tid] = bad
    assert not problems, {k: {kk: [x[:80] for x in vv] for kk, vv in v.items()} for k, v in problems.items()}


def test_screen_change_moves_focus_title_and_announces(login, live_server):
    """화면 읽기 사용자(2026-11-30, 접근성 3차) — 화면을 옮기면 탭 제목·초점이 새 화면으로, 결과 안내는 읽히는 영역에, 본문으로 건너뛰기."""
    page = login("member")
    _tab(page, "inbox")
    _tab(page, "home")
    label = page.evaluate("TABS.find(t => t.id === 'home').label")
    assert page.title() == label + " — HAIR-Platform"
    assert page.evaluate("document.activeElement.tagName") == "H2"
    assert page.evaluate("document.activeElement.closest('#content') !== null")
    # 같은 화면 새로고침(저장 뒤)은 초점을 빼앗지 않는다
    page.evaluate("document.querySelector('#menu-search-btn').focus()")
    page.evaluate("refresh()")
    page.wait_for_load_state("networkidle")
    assert page.evaluate("document.activeElement.id") == "menu-search-btn"
    # 결과 안내 — 보통은 status, 오류는 alert
    page.evaluate("showMsg('global-msg', '저장했습니다', 'ok')")
    assert page.get_attribute("#global-msg", "role") == "status"
    page.evaluate("showMsg('global-msg', '실패했습니다', 'error')")
    assert page.get_attribute("#global-msg", "role") == "alert"
    assert page.get_attribute("#tabs", "aria-label") == "메뉴"
    # 본문으로 건너뛰기 — 맨 처음 Tab에 나타나고, 누르면 화면 제목으로
    page.evaluate("document.activeElement.blur(); window.scrollTo(0, 0)")
    page.focus("#skip-link")
    assert page.evaluate("document.getElementById('skip-link').getBoundingClientRect().top >= 0")
    page.keyboard.press("Enter")
    assert page.evaluate("document.activeElement.tagName") == "H2"
    assert not page.errors  # type: ignore[attr-defined]


DIALOG_SCAN_JS = r"""
(sel) => {
  const box = document.querySelector(sel);
  if (!box) return { missing: true };
  const vis = el => !!(el.offsetWidth || el.offsetHeight || el.getClientRects().length);
  const named = el => !!(el.getAttribute("aria-label") || el.getAttribute("aria-labelledby") || el.getAttribute("title") ||
    el.closest("label") || (el.id && document.querySelector('label[for="' + CSS.escape(el.id) + '"]')));
  const fields = Array.from(box.querySelectorAll("input:not([type=hidden]), select, textarea")).filter(vis).filter(e => !named(e)).map(e => e.outerHTML.slice(0, 100));
  const buttons = Array.from(box.querySelectorAll("button")).filter(vis).filter(b => !(b.textContent || "").trim() && !named(b)).map(b => b.outerHTML.slice(0, 100));
  return { fields, buttons, focusInside: box.contains(document.activeElement) };
}
"""


def test_dialogs_have_named_controls_and_take_focus(login, live_server):
    """창(2026-12-01, 접근성 5차) — 위 화면 점검은 #content만 봐서, body에 붙는 창(에이전트 설정·내 계정·메뉴 찾기)의 이름 없는
    칸을 놓쳤다(에이전트 설정의 모델 회사·연결할 도구)."""
    page = login("admin")
    problems = {}
    _tab(page, "agentpool")
    page.locator("[data-open-agent-settings]").first.click()
    page.wait_for_selector(".confirm-modal-overlay")
    page.wait_for_function("document.querySelector('.confirm-modal-overlay').contains(document.activeElement)")
    r = page.evaluate(DIALOG_SCAN_JS, ".confirm-modal-overlay")
    if r["fields"] or r["buttons"]:
        problems["agent-settings"] = r
    page.keyboard.press("Escape")
    page.evaluate("openMyAccount()")
    page.wait_for_selector(".confirm-modal-overlay")
    r = page.evaluate(DIALOG_SCAN_JS, ".confirm-modal-overlay")
    if r["fields"] or r["buttons"]:
        problems["my-account"] = r
    page.keyboard.press("Escape")
    page.evaluate("openMenuSearch()")
    page.wait_for_selector("#menu-search-input")
    r = page.evaluate(DIALOG_SCAN_JS, "#menu-search")
    if r["fields"] or r["buttons"] or not r["focusInside"]:
        problems["menu-search"] = r
    assert not problems, problems
