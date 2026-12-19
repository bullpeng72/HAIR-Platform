"""백서 부합도 개선 1차 화면(2026-12-19) — 구성원의 긴급정지(대화 답변·사유 생략), 멈춘 이유 카드, 책임자 일괄 지정, 보존 기간."""

from __future__ import annotations

import pytest

_M = "e2e정지비서"


@pytest.fixture
def agent(live_server):
    conn = live_server["conn"]
    uid = lambda n: conn.execute("SELECT id FROM users WHERE username = ?", (n,)).fetchone()[0]  # noqa: E731
    aid = conn.execute("INSERT INTO agent_pool (role_name, skill_tags, status, autonomy, owner_user_id) VALUES (?, '[]', 'active', 'review', ?)",
                       (_M, uid("e2e_manager"))).lastrowid
    cid = conn.execute("INSERT INTO conversations (title, created_by) VALUES ('e2e 정지 대화', ?)", (uid("e2e_member"),)).lastrowid
    conn.execute("INSERT INTO conversation_participants (conversation_id, participant_type, participant_id, invited_by) VALUES (?, 'human', ?, ?)",
                 (cid, uid("e2e_member"), uid("e2e_member")))
    conn.execute("INSERT INTO conversation_participants (conversation_id, participant_type, participant_id, invited_by) VALUES (?, 'agent', ?, ?)",
                 (cid, aid, uid("e2e_member")))
    conn.execute("INSERT INTO conversation_messages (conversation_id, author_type, author_id, content) VALUES (?, 'agent', ?, '이상한 답')", (cid, aid))
    conn.commit()
    yield {"id": aid, "conversation": cid, "conn": conn}
    for table, col, v in (("conversation_messages", "conversation_id", cid), ("conversation_participants", "conversation_id", cid),
                          ("conversations", "id", cid)):
        conn.execute(f"DELETE FROM {table} WHERE {col} = ?", (v,))  # noqa: S608
    conn.execute("UPDATE agent_pool SET status = 'deprecated' WHERE id = ?", (aid,))
    conn.commit()


def test_member_stops_an_agent_from_a_chat_answer_without_a_reason(login, agent):
    page = login("member")
    page.evaluate("async id => { await selectTab('conversations'); document.getElementById('content').innerHTML = '<div id=\"e2e-conv\"></div>'; "
                  "await renderConversationDetail(id, 'e2e-conv'); }", agent["conversation"])
    page.click(".msg-more summary")
    page.click("[data-halt-chat-agent]")
    page.click("[data-text-cancel]")  # 취소하면 멈추지 않는다
    status = lambda: agent["conn"].execute("SELECT status FROM agent_pool WHERE id = ?", (agent["id"],)).fetchone()[0]  # noqa: E731
    assert status() == "active"
    page.evaluate("document.querySelector('[data-halt-chat-agent]').click()")
    page.click("[data-text-ok]")  # 사유를 비운 채 멈춘다
    page.wait_for_selector("#global-msg:has-text('멈췄습니다')")
    assert status() == "halted" and not page.errors
    # 책임자 인박스가 이유를 묻고, 적으면 카드가 사라진다
    boss = login("manager")
    boss.evaluate("selectTab('inbox')")
    boss.click(f"[data-halt-reason='{agent['id']}']")
    boss.fill("[data-text-modal-input]", "엉뚱한 금액을 되풀이함")
    boss.click("[data-text-ok]")
    boss.wait_for_selector(f"[data-halt-reason='{agent['id']}']", state="detached")
    assert not boss.errors


def test_admin_assigns_one_owner_to_all_unowned_agents(login, live_server):
    conn = live_server["conn"]
    before = [r[0] for r in conn.execute("SELECT id FROM agent_pool WHERE owner_user_id IS NULL AND status = 'active'")]
    assert before
    try:
        page = login("admin")
        page.evaluate("selectTab('inbox')")
        page.wait_for_selector("#unowned-owner option:nth-child(2)", state="attached")
        page.click("[data-assign-unowned]")  # 고르지 않으면 안내만
        page.wait_for_selector("#global-msg:has-text('먼저 고르세요')")
        uid = conn.execute("SELECT id FROM users WHERE username = 'e2e_manager'").fetchone()[0]
        assert page.locator("#unowned-owner option", has_text="e2e_viewer").count() == 0
        page.select_option("#unowned-owner", str(uid))
        page.click("[data-assign-unowned]")
        page.wait_for_selector("#global-msg:has-text('책임자를 정했습니다')")
        page.wait_for_selector("#unowned-owner", state="detached")
        assert conn.execute("SELECT COUNT(*) FROM agent_pool WHERE owner_user_id IS NULL AND status = 'active'").fetchone()[0] == 0
        assert not page.errors
    finally:  # 서버를 나눠 쓰는 다른 테스트를 위해 되돌린다
        conn.executemany("UPDATE agent_pool SET owner_user_id = NULL WHERE id = ?", [(i,) for i in before])
        conn.commit()


def test_shortening_the_retention_period_asks_first(login, live_server):
    page = login("admin")
    page.evaluate("selectTab('admin')")
    page.wait_for_selector("#op-retention")
    assert page.input_value("#op-retention") == "365"
    page.fill("#op-retention", "180")
    page.click("#retention-form button[type=submit]")
    page.wait_for_selector(".confirm-modal-overlay:has-text('되돌릴 수 없습니다')")
    page.keyboard.press("Escape")
    days = lambda: live_server["conn"].execute("SELECT COALESCE((SELECT retention_days FROM org_policy WHERE id = 1), 365)").fetchone()[0]  # noqa: E731
    assert days() == 365
    page.fill("#op-retention", "730")  # 늘리는 것은 묻지 않는다
    page.click("#retention-form button[type=submit]")
    page.wait_for_selector("#global-msg:has-text('보존 기간을 저장했습니다')")
    assert days() == 730 and not page.errors
    live_server["conn"].execute("UPDATE org_policy SET retention_days = NULL")
    live_server["conn"].commit()
