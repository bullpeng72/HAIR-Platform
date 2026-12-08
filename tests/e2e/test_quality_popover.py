"""대화 답 품질 배지 펼치기(2026-12-08 사용자 보고 — "확인할 점 4로 표시되지만 상세 내용을 알 수 없음").

배지를 누르면 확인할 점 목록·무엇을 쟀는지·평가 리포트의 그 Gate 절 연결이 보인다. 응답 시간은 Gate D 한 항목이다
(평가 도구 1.2.2 `gate_c_include_sla=False`).
"""

from __future__ import annotations

import gzip
import json

import pytest

pytestmark = [pytest.mark.e2e, pytest.mark.usefixtures("cleanup_seeded_rows")]


def _uid(conn, name):
    return conn.execute("SELECT id FROM users WHERE username = ?", (name,)).fetchone()[0]


def test_chat_quality_badge_opens_findings_with_report_links(login, live_server):
    conn = live_server["conn"]
    member = _uid(conn, "e2e_member")
    cid = conn.execute("INSERT INTO conversations (created_by, title) VALUES (?, '품질 배지 대화')", (member,)).lastrowid
    conn.execute("INSERT INTO conversation_participants (conversation_id, participant_type, participant_id, invited_by) "
                 "VALUES (?, 'human', ?, ?)", (cid, member, member))
    scores = {
        "A": {"score": 0.81, "status": "pass", "passed": True},
        "C": {"score": 1.0, "status": "pass", "passed": True},  # 응답 시간은 D 하나로(평가 도구 1.2.2)
        "D": {"score": 0.0, "status": "fail", "passed": False},
        "G": {"score": None, "status": "not_measured", "passed": False, "not_measured": True,
              "reason": "발표자료(슬라이드)라 문장 속 근거 표현으로 설명가능성을 재지 않음"},
        "slide_count": {"score": 1.0, "status": "pass", "passed": True, "advisory": True, "expected": 10, "actual": 10},
    }
    agent = conn.execute("SELECT id FROM agent_pool ORDER BY id LIMIT 1").fetchone()[0]
    mid = conn.execute("INSERT INTO conversation_messages (conversation_id, author_type, author_id, content, gate_scores) "
                       "VALUES (?, 'agent', ?, '답변입니다.', ?)", (cid, agent, json.dumps(scores, ensure_ascii=False))).lastrowid
    conn.execute("INSERT INTO message_evaluation_reports (message_id, html_gz) VALUES (?, ?)",
                 (mid, gzip.compress(b"<html><body><section id='gate-d'>D</section></body></html>")))
    conn.commit()

    page = login("member")
    page.evaluate("id => selectTab('conversations')", "conversations")
    page.evaluate("id => _openConversationFromNotification(id)", cid)
    pop = page.locator(".quality-pop").first
    pop.wait_for()
    summary = pop.locator("summary")
    assert "확인할 점 1" in summary.inner_text()  # 응답 시간은 D 한 항목
    summary.click()
    body = pop.locator(".quality-pop-body")
    body.wait_for(state="visible")
    items = body.locator("li")
    assert items.count() == 1
    assert "응답이 기준보다 오래 걸렸습니다" in items.first.inner_text()
    assert "로컬 모델 60초" in items.first.inner_text()  # 무엇을 쟀는지
    assert body.locator('a[href$="#gate-d"]').count() == 1
    assert "발표자료(슬라이드)" in body.inner_text()  # 측정 안 한 항목과 이유
    assert not page.errors  # type: ignore[attr-defined]
