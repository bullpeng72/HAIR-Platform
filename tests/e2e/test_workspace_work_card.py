"""화면 확인(2026-12-06, 협업 워크스페이스 점검 → 1·2·3 권장안) — "이 업무 처리하기" 탭 카드(배정에 맞는 추천 탭, 실행 중 잠금),
서버와 같은 기준의 노출(대리 작성 금지 안내, 참가자의 여러 에이전트 실행), 업무 요청을 낸 사람의 읽기 전용 보기."""

from __future__ import annotations

import pytest

pytestmark = pytest.mark.e2e


def _tab(page, tab_id: str):
    page.evaluate("id => selectTab(id)", tab_id)
    page.wait_for_function("id => currentTab === id", arg=tab_id)
    page.wait_for_load_state("networkidle")


def _uid(conn, name):
    return conn.execute("SELECT id FROM users WHERE username = ?", (name,)).fetchone()[0]


def _task(conn, tag: str, submitted_by: int, assignee: int | None):
    manager = _uid(conn, "e2e_manager")
    agent = conn.execute("INSERT INTO agent_pool (role_name, skill_tags, status) VALUES (?, '[]', 'active')",
                         (f"보고서 작성자{tag}",)).lastrowid
    bid = conn.execute("INSERT INTO briefs (submitted_by, raw_text) VALUES (?, ?)", (submitted_by, f"분기 보고서 {tag}")).lastrowid
    tid = conn.execute("INSERT INTO tasks (brief_id, role_name) VALUES (?, '작성')", (bid,)).lastrowid
    if assignee is not None:
        hp = conn.execute("INSERT INTO human_pool (name, role, user_id) VALUES ('담당', '작성', ?)", (assignee,)).lastrowid
        conn.execute("INSERT INTO assignments (task_id, resource_type, resource_id, requested_by, status) "
                     "VALUES (?, 'human', ?, ?, 'confirmed')", (tid, hp, manager))
    conn.execute("INSERT INTO assignments (task_id, resource_type, resource_id, requested_by, status) "
                 "VALUES (?, 'agent', ?, ?, 'confirmed')", (tid, agent, manager))
    conn.commit()
    return tid


def _open(page, tid):
    _tab(page, "mywork")
    page.evaluate("t => renderCollabWorkspace(t, 'mywork-detail')", tid)
    page.wait_for_selector("#mywork-detail .ws-work")


def test_assignee_sees_one_work_card_with_recommended_tab(login, live_server):
    conn = live_server["conn"]
    member = _uid(conn, "e2e_member")
    tid = _task(conn, "a", _uid(conn, "e2e_manager"), member)
    page = login("member")
    _open(page, tid)
    tabs = page.locator("[data-ws-tab]")
    assert tabs.count() >= 4
    assert "추천" in page.inner_text('[data-ws-tab="agent"]')  # 확정된 AI 에이전트 배정
    assert page.get_attribute('[data-ws-tab="agent"]', "aria-selected") == "true"
    assert not page.is_disabled("#ws-execute-agent-btn")  # 맡은 사람도 단일 실행
    assert page.locator("#ws-provider").count() == 0  # 도와줘 모델 고르기는 없다
    page.click('[data-ws-tab="write"]')
    page.wait_for_selector("#ws-submit-form", state="visible")
    page.click('[data-ws-tab="crew"]')
    page.click("#ws-adhoc-open")
    page.wait_for_selector("#crewbuilder-adhoc-form")  # 참가자도 여기서 바로(공개 Agent 목록)
    assert page.locator("#crewbuilder-adhoc-form .crew-row-agent option").count() >= 2
    assert not page.errors  # type: ignore[attr-defined]


def test_requester_sees_read_only_workspace(login, live_server):
    conn = live_server["conn"]
    tid = _task(conn, "b", _uid(conn, "e2e_member"), None)  # 요청만 했고 맡지 않았다
    page = login("member")
    _open(page, tid)
    body = page.inner_text("#mywork-detail .ws-work")
    assert "이 업무를 요청하셨습니다" in body
    assert page.locator("[data-ws-tab]").count() == 0
    assert page.locator("#ws-notes-form").count() == 0
    assert page.is_disabled("#ws-status-select")
    assert not page.errors  # type: ignore[attr-defined]


def test_supervisor_sees_write_notice_and_running_lock(login, live_server):
    conn = live_server["conn"]
    tid = _task(conn, "c", _uid(conn, "e2e_manager"), _uid(conn, "e2e_member"))
    conn.execute("INSERT INTO agent_execution_jobs (task_id, requested_by, status) VALUES (?, ?, 'running')",
                 (tid, _uid(conn, "e2e_admin")))
    conn.commit()
    page = login("admin")
    _open(page, tid)
    assert "실행 중" in page.inner_text("#mywork-detail .ws-busy")
    assert page.is_disabled("#ws-execute-agent-btn")
    page.click('[data-ws-tab="write"]')
    assert "대리 작성 금지" in page.inner_text('[data-ws-panel="write"]')
    assert page.locator("#ws-submit-form").count() == 0
    page.click('[data-ws-tab="pipeline"]')
    assert page.is_disabled("#ws-execute-pipeline-btn")
    conn.execute("UPDATE agent_execution_jobs SET status = 'failed' WHERE task_id = ?", (tid,))
    conn.commit()
    assert not page.errors  # type: ignore[attr-defined]
