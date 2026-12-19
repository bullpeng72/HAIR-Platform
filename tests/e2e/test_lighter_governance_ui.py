"""백서 부합도 개선 2차 화면(2026-12-19) — 설정 네 가지 한 구역, 금지선 이름으로 고르기, 같은 에이전트의 인박스 알림 한 카드."""

from __future__ import annotations

from tests.e2e.test_five_blocks_ui import agent  # noqa: F401 — 픽스처


def test_four_settings_in_one_place(login, live_server):
    conn = live_server["conn"]
    tid = conn.execute("INSERT INTO tool_pool (name, kind) VALUES ('e2e 거래처 송금', 'custom_python')").lastrowid
    conn.commit()
    try:
        page = login("admin")
        page.evaluate("selectTab('admin')")
        page.wait_for_selector("#oversight-form")
        sec = page.locator("#governance-section")
        assert "결정권 매트릭스" not in sec.inner_text() and page.locator("#rl-id").count() == 0
        assert page.locator("#governance-section #retention-form, #governance-section #red-line-form").count() == 2
        locked = lambda: conn.execute("SELECT COUNT(*) FROM red_lines WHERE kind = 'tool' AND ref_id = ?", (tid,)).fetchone()[0]  # noqa: E731
        page.click("#rl-starters > summary")
        page.click(f"[data-rl-pick='tool:{tid}']")  # 추천은 양식만 채운다
        assert locked() == 0
        page.click("#red-line-form button[type=submit]")
        page.wait_for_selector(f"[data-red-line-remove='tool:{tid}']")
        assert locked() == 1
        assert conn.execute("SELECT approval FROM tool_pool WHERE id = ?", (tid,)).fetchone()[0] == "ask"
        page.fill("#ov-cap", "25")
        page.click("#oversight-form button[type=submit]")
        page.wait_for_selector("#global-msg:has-text('표본 검토율을 저장했습니다')")
        assert conn.execute("SELECT supervision_cap_pct FROM org_policy WHERE id = 1").fetchone()[0] == 25
        assert not page.errors
    finally:  # 서버를 나눠 쓰는 다른 테스트를 위해 되돌린다
        conn.execute("UPDATE org_policy SET supervision_cap_pct = NULL, sample_rate_pct = NULL WHERE id = 1")
        conn.execute("DELETE FROM red_lines WHERE kind = 'tool' AND ref_id = ?", (tid,))
        conn.execute("DELETE FROM tool_pool WHERE id = ?", (tid,))
        conn.commit()


def test_alerts_of_one_agent_share_a_card(login, agent):  # noqa: F811
    from hair_platform import agent_ownership

    conn, aid = agent["conn"], agent["id"]
    boss = conn.execute("SELECT * FROM users WHERE username = 'e2e_admin'").fetchone()
    conn.execute("UPDATE agent_pool SET owner_user_id = ? WHERE id = ?", (boss["id"], aid))
    conn.commit()
    agent_ownership.halt(conn, boss, aid, "")
    page = login("admin")
    page.evaluate("selectTab('inbox')")
    card = page.locator(f"[data-agent-group='agents_stopped'] [data-agent-bundle='{aid}']")
    card.wait_for()
    assert card.locator(f"[data-halt-reason='{aid}']").count() == 1 and card.locator("[data-incident-step]").count() == 1
    groups = page.locator("[data-agent-group]").evaluate_all("els => els.map(e => e.dataset.agentGroup)")
    assert groups[0] == "agents_stopped" and groups[-1] == "agents_watch"  # 책임자 카드보다 멈춘 것이 먼저
    page.evaluate("selectTab('home')")
    page.wait_for_selector(".my-turn-list")
    assert page.locator(".my-turn-list li", has_text="멈추거나 내려간 것").count() <= 1 and not page.errors
