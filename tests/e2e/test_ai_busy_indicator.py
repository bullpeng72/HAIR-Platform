"""화면 확인(2026-12-06, 사용자 보고 "AI로 분해 제안 받기 등 클릭 시 LLM이 동작 중인데 작업 중임을 알려 주는 UI가 없음") —
모델을 바로 부르는 버튼은 누르는 동안 꺼지고, 화면 아래에 "⏳ AI가 '…'을(를) 만드는 중"이 떴다가 끝나면 사라진다."""

from __future__ import annotations

import time

import pytest

pytestmark = pytest.mark.e2e


def _tab(page, tab_id: str):
    page.evaluate("id => selectTab(id)", tab_id)
    page.wait_for_function("id => currentTab === id", arg=tab_id)
    page.wait_for_load_state("networkidle")


def test_decompose_suggest_shows_busy_state(login, live_server, monkeypatch):
    from hair_platform import brief_decompose_llm

    conn = live_server["conn"]
    admin = conn.execute("SELECT id FROM users WHERE username = 'e2e_admin'").fetchone()[0]
    bid = conn.execute("INSERT INTO briefs (submitted_by, raw_text) VALUES (?, '분기 실적 보고서와 발표자료')",
                       (admin,)).lastrowid
    conn.commit()

    def slow(_conn, _brief_id):
        # 로컬 모델처럼 느린 응답 — 2.5초였을 때 단위 테스트 직후처럼 PC가 바쁘면 표시를 확인하기 전에 응답이 끝나
        # 단추가 다시 켜져 가끔 실패했다(2026-12-09, 전체 실행 4번 중 3번) — 확인할 시간을 넉넉히 둔다
        time.sleep(6)
        return {"tasks": [{"role_name": "자료 조사", "required_skills": []}]}

    monkeypatch.setattr(brief_decompose_llm, "suggest_decomposition", slow)
    page = login("admin")
    _tab(page, "briefs")
    page.click(f'button[data-decompose="{bid}"]')
    page.click(".assign-split > summary")  # 나누기는 접혀 있다(2026-12-11)
    page.wait_for_selector("#decompose-suggest-btn")
    page.click("#decompose-suggest-btn")
    page.wait_for_selector("#ai-busy-bar", timeout=5000)
    assert "할 일 나누기 제안" in page.inner_text("#ai-busy-bar")
    assert page.is_disabled("#decompose-suggest-btn")
    page.wait_for_selector("#ai-busy-bar", state="detached", timeout=15000)
    assert not page.is_disabled("#decompose-suggest-btn")
    assert not page.errors  # type: ignore[attr-defined]
