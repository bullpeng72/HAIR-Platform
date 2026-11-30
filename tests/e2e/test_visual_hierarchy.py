"""화면마다 "지금 누를 것"이 하나로 보인다(2026-11-30, 사용성 Phase E).

새 분석에서 AI 에이전트 관리에 파란 주 버튼이 39개(줄마다 "실행"), 지식 베이스에선 고른 필터("승인 대기 0")가 주 버튼이었다.
규칙: 표의 줄 안에는 주 버튼이 없고, 한 양식·카드(구역)에 주 버튼은 하나까지. 고른 상태는 aria-pressed로.
"""

from __future__ import annotations

import pytest

pytestmark = pytest.mark.e2e

SCAN_JS = r"""
() => {
  const root = document.getElementById("content");
  const vis = el => !!(el.offsetWidth || el.offsetHeight);
  const prim = Array.from(root.querySelectorAll("button.primary")).filter(vis);
  const inRows = prim.filter(b => b.closest("tr")).map(b => b.innerText.trim());
  const groups = new Map();
  prim.forEach(b => {
    const box = b.closest("form, fieldset, details, .card, section") || root;
    groups.set(box, (groups.get(box) || []).concat([b.innerText.trim()]));
  });
  const crowded = Array.from(groups.values()).filter(v => v.length > 1);
  return { inRows: Array.from(new Set(inRows)), crowded };
}
"""


def _tab(page, tab_id):
    page.evaluate("id => selectTab(id)", tab_id)
    page.wait_for_function("id => currentTab === id", arg=tab_id)
    page.wait_for_load_state("networkidle")


@pytest.mark.parametrize("role", ["admin", "member"])
def test_one_main_button_per_section(login, live_server, role):
    page = login(role)
    problems = {}
    for tid in page.evaluate("TABS.filter(t => t.roles.includes(ME.role)).map(t => t.id)"):
        _tab(page, tid)
        r = page.evaluate(SCAN_JS)
        if r["inRows"] or r["crowded"]:
            problems[tid] = r
    assert not problems, problems


def test_selected_filter_is_pressed_not_primary(login, live_server):
    page = login("admin")
    _tab(page, "knowledgebase")
    sel = page.locator('[data-kb-sub-filter="pending"]')
    assert sel.get_attribute("aria-pressed") == "true"
    assert "primary" not in (sel.get_attribute("class") or "")
    page.click('[data-kb-sub-filter=""]')
    page.wait_for_function("document.querySelector('[data-kb-sub-filter=\"\"]').getAttribute('aria-pressed') === 'true'")
    assert page.get_attribute('[data-kb-sub-filter=""]', "aria-pressed") == "true"
    assert page.get_attribute('[data-kb-sub-filter="pending"]', "aria-pressed") == "false"


DEV_WORDS = ["backstory", "Backstory", "expected_output", "Expected Output", "simple_llm", "pending_onboarding",
             "provider 자동", "Provider/Model", "tuning 변경", "mcp_stdio", "mcp_remote", "custom_python", "augmentation_mode"]


@pytest.mark.parametrize("tab_id", ["jobs", "agentpool", "poolregistry", "agentoptimize"])
def test_operator_screens_speak_plain_korean(login, live_server, tab_id):
    """운영자 화면에 개발자 내부 이름이 그대로 보이지 않는다(2026-11-30, 사용성 Phase E) — 기술 이름은 접힌 도움말·마우스 올림(title)에만."""
    page = login("admin")
    _tab(page, tab_id)
    # 화면 글자만 — 접힌 도움말과, 사람이 등록한 설명(도구·스킬 설명 칸 .clamp-2)은 빼고 본다
    text = page.evaluate("""() => { const out = []; const w = document.createTreeWalker(document.getElementById('content'), NodeFilter.SHOW_TEXT);
      let n; while ((n = w.nextNode())) { const el = n.parentElement; const d = el.closest('details');
        if ((d && !d.open && !el.closest('summary')) || el.closest('.clamp-2') || el.offsetParent === null) continue; out.push(n.nodeValue); }
      return out.join(' '); }""")
    found = [w for w in DEV_WORDS if w in text]
    assert not found, found
