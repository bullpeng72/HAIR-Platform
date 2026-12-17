"""목표별 성과·내 도우미 화면(2026-12-01, AI Native Phase N)."""

from __future__ import annotations

import pytest

pytestmark = pytest.mark.e2e


def _tab(page, tab_id):
    page.evaluate("id => selectTab(id)", tab_id)
    page.wait_for_function("id => currentTab === id", arg=tab_id)
    page.wait_for_load_state("networkidle")


def test_goal_created_and_linked_from_screens(login, live_server):
    conn = live_server["conn"]
    page = login("admin")
    _tab(page, "goals")
    page.fill("#goal-name", "E2E 응대 시간 단축")
    page.fill("#goal-target", "30% 단축")
    page.click("#goal-form button[type=submit]")
    page.wait_for_function("document.getElementById('content').innerText.includes('E2E 응대 시간 단축')")
    gid = conn.execute("SELECT id FROM goals WHERE name = 'E2E 응대 시간 단축'").fetchone()[0]
    sel = page.locator("[data-tpl-goal]").first
    # 목표에 잇기 전에 가치 가설 카드를 다 채워야 한다(2026-12-17, 운영 표준 VAL-01) — 카드 입력 자체는 단위 테스트가 본다.
    from hair_platform import value_hypothesis

    tid = int(sel.get_attribute("data-tpl-goal"))
    admin_id = conn.execute("SELECT id FROM users WHERE username = 'e2e_admin'").fetchone()[0]
    value_hypothesis.save(conn, admin_id, tid, {k: "E2E " + k for k in value_hypothesis.FIELDS})
    sel.select_option(str(gid))
    page.wait_for_function("document.getElementById('global-msg').innerText.includes('목표를 바꿨습니다')")
    admin = conn.execute("SELECT id FROM users WHERE username = 'e2e_admin'").fetchone()[0]
    b = conn.execute("INSERT INTO briefs (submitted_by, raw_text) VALUES (?, 'E2E 목표 요청')", (admin,)).lastrowid
    conn.commit()
    try:
        _tab(page, "briefs")
        page.select_option(f'[data-brief-goal="{b}"]', str(gid))
        page.wait_for_function("document.getElementById('global-msg').innerText.includes('목표')")
        assert conn.execute("SELECT goal_id FROM briefs WHERE id = ?", (b,)).fetchone()[0] == gid
        assert not page.errors  # type: ignore[attr-defined]
    finally:
        conn.execute("UPDATE briefs SET goal_id = NULL WHERE id = ?", (b,))
        conn.execute("UPDATE pipeline_templates SET goal_id = NULL WHERE goal_id = ?", (gid,))
        conn.execute("DELETE FROM value_hypotheses WHERE template_id = ?", (tid,))
        conn.execute("UPDATE goals SET is_active = 0 WHERE id = ?", (gid,))
        conn.commit()


def test_member_makes_a_helper_and_picks_it_in_a_conversation(login, live_server):
    from hair_platform import conversations

    conn = live_server["conn"]
    member = conn.execute("SELECT id FROM users WHERE username = 'e2e_member'").fetchone()[0]
    cid = conversations.create_conversation(conn, member, "도우미 대화")["id"]
    try:
        page = login("member")
        page.evaluate("openMyAccount()")
        page.click("#acct-helpers")
        page.wait_for_selector("#hlp-form")
        page.fill("#hlp-name", "E2E 회의록 도우미")
        page.fill("#hlp-instr", "결정과 할 일로 나눠 정리한다")
        page.click("#hlp-save")
        page.wait_for_selector(".hlp-list li")
        page.keyboard.press("Escape")
        page.evaluate("id => _openConversationFromNotification(id)", cid)
        page.wait_for_selector("#conv-helper-select")
        assert "E2E 회의록 도우미" in page.locator("#conv-helper-select").inner_text()
        assert page.get_attribute("#conv-helper-select", "aria-label") == "내 도우미"
        assert not page.errors  # type: ignore[attr-defined]
    finally:
        conversations.delete_conversation(conn, cid, member)
        conn.execute("UPDATE conversation_messages SET helper_id = NULL WHERE helper_id IN (SELECT id FROM personal_helpers WHERE user_id = ?)", (member,))
        from hair_platform import helpers

        for h in helpers.list_mine(conn, member):
            helpers.delete(conn, member, h["id"])
