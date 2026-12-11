"""누구에게 맡길까 — 사람·에이전트·파이프라인·팀을 한 목록에서(2026-12-11)."""

from __future__ import annotations

import pytest

pytestmark = pytest.mark.e2e


def _tab(page, tab_id):
    page.evaluate("id => selectTab(id)", tab_id)
    page.wait_for_function("id => currentTab === id", arg=tab_id)
    page.wait_for_load_state("networkidle")


def _uid(conn, name):
    return conn.execute("SELECT id FROM users WHERE username = ?", (name,)).fetchone()[0]


def test_manager_gives_a_whole_request_to_one_person(login, live_server):
    conn = live_server["conn"]
    human = conn.execute("INSERT INTO human_pool (name, role, skill_tags) VALUES ('E2E맡을이', '안내문 담당', '[]')").lastrowid
    b = conn.execute("INSERT INTO briefs (submitted_by, raw_text) VALUES (?, 'E2E 통째로 맡길 안내문')", (_uid(conn, "e2e_member"),)).lastrowid
    conn.commit()
    page = login("manager")
    _tab(page, "match")  # 아직 담당이 없는 업무
    assert page.locator("#content tr", has_text="E2E 통째로 맡길 안내문").count() == 1
    _tab(page, "briefs")
    page.click(f'[data-decompose="{b}"]')
    page.wait_for_selector("#brief-picker .pick-row")
    assert not page.locator("#decompose-form").is_visible()  # 나누기는 접혀 있다
    page.click('[data-pick-kind="human"]')
    page.fill("[data-pick-q]", "E2E맡을이")
    page.wait_for_function("document.querySelectorAll('.pick-row').length === 1")
    page.click(f'[data-pick="human:{human}"]')  # 계정이 없어 한 번 묻는다
    page.click("[data-confirm-ok]")
    page.wait_for_function("document.getElementById('global-msg').innerText.includes('배정')")
    rows = conn.execute("SELECT t.role_name, a.resource_type, a.resource_id FROM tasks t JOIN assignments a ON a.task_id = t.id WHERE t.brief_id = ?", (b,)).fetchall()
    assert [tuple(r) for r in rows] == [("안내문 담당", "human", human)]  # 할 일 하나 + 배정 하나
    page.wait_for_selector("#brief-detail .brief-stepper")
    _tab(page, "match")
    assert page.locator("#content tr", has_text="E2E 통째로 맡길 안내문").count() == 0
    assert not page.errors  # type: ignore[attr-defined]
