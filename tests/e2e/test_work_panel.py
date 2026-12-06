"""화면 확인(2026-12-06) — 머리글 "⏳ 작업 N", 작업 목록(모델 호출 생성 중·대기 차례, 큐 대기 작업), 중단."""

from __future__ import annotations

import pytest

from hair_platform import work

pytestmark = pytest.mark.e2e


def test_work_indicator_lists_and_cancels(login, live_server):
    conn = live_server["conn"]
    admin = conn.execute("SELECT id FROM users WHERE username = 'e2e_admin'").fetchone()[0]
    job_id = conn.execute("INSERT INTO background_jobs (kind, args, status, requested_by) "
                          "VALUES ('agent.test_run', '[7]', 'queued', ?)", (admin,)).lastrowid
    conn.commit()
    # 테스트 서버는 이 프로세스 안에서 돈다 — 모델 호출 두 개를 목록에 올려 둔다(생성 중 1, 기다림 1)
    with work.context("모델 성능 테스트", user_id=admin, kind="request"):
        running = work.begin_call("ollama", "e2e-35b", 1)
        work.mark_running(running)
    with work.context("파이프라인 실행 #99", user_id=admin, job_id=99_999, kind="job"):
        waiting = work.begin_call("ollama", "e2e-35b", 2)
    try:
        page = login("admin")
        page.wait_for_selector("#work-indicator:not([hidden])", timeout=20000)
        assert int(page.inner_text("#work-count")) >= 3
        page.click("#work-indicator")
        page.wait_for_selector("#work-panel-overlay li")
        body = page.inner_text("#work-panel-overlay")
        assert "모델 성능 테스트" in body and "생성 중" in body
        assert "파이프라인 실행 #99" in body and "모델 대기 1번째" in body
        assert "에이전트 테스트 #7" in body and "큐 대기" in body
        page.click(f'[data-work-job="{job_id}"]')
        page.click("[data-confirm-ok]")
        for _ in range(50):
            if conn.execute("SELECT status FROM background_jobs WHERE id = ?", (job_id,)).fetchone()[0] == "cancelled":
                break
            page.wait_for_timeout(100)
        assert conn.execute("SELECT status FROM background_jobs WHERE id = ?", (job_id,)).fetchone()[0] == "cancelled"
        page.click(f'[data-work-call="{waiting.id}"]')
        page.click("[data-confirm-ok]")
        page.wait_for_function("() => !document.querySelector('[data-work-call=\"%d\"]')" % waiting.id, timeout=10000)
        assert waiting.cancel is True
        assert not page.errors  # type: ignore[attr-defined]
    finally:
        work.end_call(running)
        work.end_call(waiting)
        work.forget_job(99_999)


def test_work_button_is_always_visible_and_findable_from_menu_search(login, live_server):
    """일이 없을 때도 머리글에 보이고(2026-12-06, "작업 리스트를 확인하는 메뉴가 확인되지 않아"), 메뉴 찾기로도 연다."""
    page = login("member")
    page.wait_for_selector("#work-indicator:not([hidden])", timeout=20000)
    page.click("#menu-search-btn")
    page.fill("#menu-search-input", "ollama")
    page.wait_for_selector("#menu-search-results >> text=진행 중인 작업")
    page.keyboard.press("Enter")
    page.wait_for_selector("#work-panel-overlay")
    assert not page.errors  # type: ignore[attr-defined]
