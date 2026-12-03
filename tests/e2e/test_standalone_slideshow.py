"""결과물 "새 탭에서 보기" 페이지의 슬라이드 재생(2026-12-03 — 사용자 보고 "화면은 확대되나 슬라이드 재생처럼 되지 않음").

예전엔 결과물 iframe 안에서 전체화면이 거부되면 바깥 페이지 전체를 전체화면으로 돌려, iframe은 원래 크기로 남았다.
이제 iframe 자체가 전체화면이 돼 슬라이드 한 장이 화면을 채운다."""

from __future__ import annotations

import pytest

pytestmark = pytest.mark.e2e

DECK = ("<!doctype html><html><head><style>.slide{min-height:640px;margin:0 auto}</style></head><body>"
        "<section class='slide'><h1>표지</h1></section><section class='slide'><h1>둘째 장</h1></section>"
        "<section class='slide'><h1>셋째 장</h1></section></body></html>")


def test_standalone_view_slideshow_fills_screen(login, live_server):
    conn = live_server["conn"]
    admin = conn.execute("SELECT id FROM users WHERE username = 'e2e_admin'").fetchone()[0]
    brief = conn.execute("INSERT INTO briefs (submitted_by, raw_text) VALUES (?, '슬라이드 재생')", (admin,)).lastrowid
    task = conn.execute("INSERT INTO tasks (brief_id, role_name) VALUES (?, '발표 자료')", (brief,)).lastrowid
    did = conn.execute("INSERT INTO deliverables (task_id, author_type, author_id, content, content_type) "
                       "VALUES (?, 'human', ?, ?, 'html')", (task, admin, DECK)).lastrowid
    conn.commit()

    page = login("admin")
    page.goto(live_server["url"] + f"deliverables/{did}/view")
    frame = page.frame_locator("iframe.html-view")
    frame.locator("#__hair_counter").wait_for()
    assert frame.locator("#__hair_counter").inner_text() == "1 / 3"
    frame.locator("#__hair_next").click()
    assert frame.locator("#__hair_counter").inner_text() == "2 / 3"

    frame.locator("#__hair_fullscreen").click()
    # 결과물 iframe(또는 그 안의 문서)이 전체화면 — 바깥 페이지 전체가 아니다
    page.wait_for_function("""() => {
      const f = document.querySelector('iframe.html-view');
      return document.fullscreenElement === f || (f.contentDocument === null && document.fullscreenElement === f);
    }""", timeout=5000)
    box = page.evaluate("() => { const r = document.querySelector('iframe.html-view').getBoundingClientRect(); "
                        "return [r.width, r.height, window.innerWidth, window.innerHeight]; }")
    assert box[0] >= box[2] - 1 and box[1] >= box[3] - 1  # 화면 전체를 채운다
    assert not page.errors  # type: ignore[attr-defined]
