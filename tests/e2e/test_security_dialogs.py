"""새 화면 두 개를 실제 브라우저로(2026-12-02) — "내 로그인 기기"(#11 후속)와 "숫자 확인 후 승인"(수치 근거 결재)."""

from __future__ import annotations

import json
import time
from unittest.mock import patch

import httpx
import pytest

pytestmark = pytest.mark.e2e


def _tab(page, tab_id: str):
    page.evaluate("id => selectTab(id)", tab_id)
    page.wait_for_function("id => currentTab === id", arg=tab_id)
    page.wait_for_load_state("networkidle")


def _uid(conn, name):
    return conn.execute("SELECT id FROM users WHERE username = ?", (name,)).fetchone()[0]


def test_my_sessions_dialog_lists_and_ends_another_login(login, live_server):
    conn = live_server["conn"]
    member = _uid(conn, "e2e_member")
    other = login("member")  # 다른 기기(다른 브라우저 문맥)의 로그인
    page = login("member")
    page.click("#whoami")
    page.click("#acct-sessions")
    page.wait_for_selector("#my-sessions-overlay li")
    assert page.locator("#my-sessions-overlay .gate-badge", has_text="지금 이 기기").count() == 1
    before = conn.execute("SELECT COUNT(*) FROM user_sessions WHERE user_id = ? AND revoked_at IS NULL", (member,)).fetchone()[0]
    assert before >= 2
    page.locator("#my-sessions-overlay [data-ses-end]").first.click()
    after = before
    for _ in range(50):
        after = conn.execute("SELECT COUNT(*) FROM user_sessions WHERE user_id = ? AND revoked_at IS NULL", (member,)).fetchone()[0]
        if after == before - 1:
            break
        page.wait_for_timeout(100)
    assert after == before - 1
    assert not page.errors and not other.errors  # type: ignore[attr-defined]


FLAGGED = {"numeric_grounding": {"score": 0.5, "status": "warn", "passed": False, "not_measured": False, "checked": 2,
                                 "unsupported": [{"text": "115%", "sentence": "달성률 115%로 목표를 넘었다."}]}}


def test_numeric_review_dialog_blocks_until_each_number_is_marked(login, live_server):
    conn = live_server["conn"]
    base = live_server["url"].rstrip("/")
    with httpx.Client(base_url=base, timeout=30) as admin:
        token = admin.post("/login", json={"username": "e2e_admin", "password": "e2e-admin-pass"}).json()["token"]
        admin.headers["Authorization"] = "Bearer " + token
        brief = admin.post("/api/briefs", json={"raw_text": "E2E 숫자 확인"}).json()["id"]
        task = admin.post(f"/api/briefs/{brief}/tasks",
                          json={"tasks": [{"role_name": "E2E 실적 보고", "required_skills": []}]}).json()["tasks"][0]["id"]
        agent = conn.execute("INSERT INTO agent_pool (role_name, skill_tags, status) VALUES ('E2E 보고 작성', '[]', 'active')").lastrowid
        conn.commit()
        with patch("hair_platform.agent_runtime.execute_agent", return_value="달성률 115%로 목표를 넘었다."):
            r = admin.post(f"/api/tasks/{task}/execute-adhoc-crew", json={"agent_ids": [agent], "task_descriptions": ["보고하라"]})
            assert r.status_code == 202, r.text
            deadline = time.monotonic() + 20
            row = None
            while time.monotonic() < deadline and row is None:
                # 결재까지 생기기를 기다린다 — 결과물만 보고 넘어가면 느린 CI에서 결재가 아직 없었다(2026-12-12)
                row = conn.execute("SELECT d.id, a.id FROM deliverables d JOIN approvals a ON a.subject_type = 'deliverable' AND a.subject_id = d.id "
                                   "AND a.status = 'pending' WHERE d.task_id = ? AND d.author_type = 'agent'", (task,)).fetchone()
                time.sleep(0.1)
    assert row is not None
    conn.execute("UPDATE agent_evaluations SET gate_scores = ? WHERE deliverable_id = ?", (json.dumps(FLAGGED), row[0]))
    approval_id = row[1]
    conn.commit()

    page = login("manager")
    _tab(page, "approvals")
    page.click(f'button[data-decide="{approval_id}"][data-approve="1"]')
    page.wait_for_selector("#nr-title")
    assert "115%" in page.inner_text(".confirm-modal-box")
    page.click("[data-nr-ok]")  # 표시하지 않고 누르면 안내만 — 승인되지 않는다
    assert page.is_visible("[data-nr-hint]")
    assert conn.execute("SELECT status FROM approvals WHERE id = ?", (approval_id,)).fetchone()[0] == "pending"
    page.check('input[name="nr-0"][value="corrected"]')
    page.click("[data-nr-ok]")
    for _ in range(50):
        if conn.execute("SELECT status FROM approvals WHERE id = ?", (approval_id,)).fetchone()[0] == "approved":
            break
        page.wait_for_timeout(100)
    assert conn.execute("SELECT status FROM approvals WHERE id = ?", (approval_id,)).fetchone()[0] == "approved"
    verdicts = json.loads(conn.execute("SELECT after_value FROM audit_log WHERE action = 'numeric_claims_reviewed' AND subject_id = ?",
                                       (approval_id,)).fetchone()[0])["verdicts"]
    assert verdicts == ["corrected"]
    assert not page.errors  # type: ignore[attr-defined]
