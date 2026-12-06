"""화면 확인(2026-12-06, 사용자 보고 "반려 후 이전 특정 단계로 가 수정 후 다시 진행하는 기능 부재") —
결재에서 반려할 때 되돌아갈 단계를 고르고, 실패한 실행은 협업 워크스페이스에서 단계를 골라 다시 진행한다."""

from __future__ import annotations

import json

import pytest

from hair_platform import approvals
from hair_platform import pipeline_runtime as pr

pytestmark = pytest.mark.e2e


def _tab(page, tab_id: str):
    page.evaluate("id => selectTab(id)", tab_id)
    page.wait_for_function("id => currentTab === id", arg=tab_id)
    page.wait_for_load_state("networkidle")


def _uid(conn, name):
    return conn.execute("SELECT id FROM users WHERE username = ?", (name,)).fetchone()[0]


def _run(conn, tag: str, status: str):
    admin, member = _uid(conn, "e2e_admin"), _uid(conn, "e2e_member")
    conn.execute("INSERT INTO agent_pool (role_name, skill_tags, status) VALUES (?, '[]', 'active')", (f"개발자{tag}",))
    tid = pr.create_pipeline_template(conn, admin, f"개발 {tag}")
    s1 = pr.add_stage(conn, admin, tid, "구현", "single", [(f"개발자{tag}", "")], max_retry=1)
    s2 = pr.add_stage(conn, admin, tid, "코드 리뷰", "single", [(f"개발자{tag}", "")], max_retry=1)
    bid = conn.execute("INSERT INTO briefs (submitted_by, raw_text) VALUES (?, ?)", (member, f"기능 {tag}")).lastrowid
    task = conn.execute("INSERT INTO tasks (brief_id, role_name) VALUES (?, '개발')", (bid,)).lastrowid
    run_id = conn.execute("INSERT INTO pipeline_runs (pipeline_template_id, task_id, actor_id, status, current_stage_seq, engine) "
                          "VALUES (?, ?, ?, ?, 2, 'graph')", (tid, task, member, status)).lastrowid
    conn.execute("INSERT INTO pipeline_run_stages (pipeline_run_id, stage_id, status, output) VALUES (?, ?, 'passed', '코드 v1')",
                 (run_id, s1))
    rs = conn.execute("INSERT INTO pipeline_run_stages (pipeline_run_id, stage_id, status, output) "
                      "VALUES (?, ?, 'escalated', '## 판정\n보완 요청 — 예외 처리 없음')", (run_id, s2)).lastrowid
    conn.commit()
    return {"run": run_id, "task": task, "s1": s1, "s2": s2, "row": rs, "requester": member}


def test_reject_lets_approver_pick_an_earlier_stage(login, live_server):
    conn = live_server["conn"]
    ids = _run(conn, "rej", "paused_for_approval")
    approvals.create_approval_chain(conn, ids["requester"], "pipeline_run_stage", ids["row"])
    conn.commit()
    aid = conn.execute("SELECT id FROM approvals WHERE subject_type = 'pipeline_run_stage' AND subject_id = ?",
                       (ids["row"],)).fetchone()[0]
    page = login("admin")
    _tab(page, "approvals")
    page.fill(f'[data-decide-reason-for="{aid}"]', "예외 처리를 넣어 주세요")
    page.click(f'button[data-decide="{aid}"][data-approve="0"]')
    page.wait_for_selector("#rs-title")
    body = page.inner_text(".confirm-modal-box")
    assert "1. 구현" in body and "2. 코드 리뷰" in body and "지금 단계" in body
    page.check(f'input[name="rs-stage"][value="{ids["s1"]}"]')
    page.click("[data-rs-ok]")
    page.wait_for_selector("#rs-title", state="detached")
    job = None
    for _ in range(50):  # 이 실행의 재개 작업만 — 앞선 테스트가 남긴 작업과 섞이지 않게
        job = next((row for row in conn.execute(
            "SELECT args FROM background_jobs WHERE kind = 'conversation.resume_graph_from_approval' ORDER BY id DESC")
            if json.loads(row[0])[0] == ids["run"]), None)
        if job:
            break
        page.wait_for_timeout(100)
    assert job is not None
    decision = json.loads(job[0])[1]
    assert decision["return_to_stage_id"] == ids["s1"] and decision["reason"] == "예외 처리를 넣어 주세요"
    assert conn.execute("SELECT status FROM approvals WHERE id = ?", (aid,)).fetchone()[0] == "rejected"
    assert not page.errors  # type: ignore[attr-defined]


def test_failed_run_restarts_from_picked_stage_in_workspace(login, live_server):
    conn = live_server["conn"]
    ids = _run(conn, "rst", "failed")
    page = login("admin")
    _tab(page, "mywork")
    page.evaluate("t => renderCollabWorkspace(t, 'mywork-detail')", ids["task"])
    page.click(f'button[data-restart-pipeline-run="{ids["run"]}"]')
    page.wait_for_selector("#rs-title")
    page.check(f'input[name="rs-stage"][value="{ids["s1"]}"]')
    page.fill("[data-rs-reason]", "0으로 나누기 예외 처리")
    page.click("[data-rs-ok]")
    row = None
    for _ in range(50):
        row = conn.execute("SELECT after_value FROM audit_log WHERE action = 'pipeline_run_returned_to_stage' "
                           "AND subject_id = ? ORDER BY id DESC LIMIT 1", (ids["run"],)).fetchone()
        if row:
            break
        page.wait_for_timeout(100)
    assert row is not None and "구현" in row[0] and "0으로 나누기" in row[0]
    assert not page.errors  # type: ignore[attr-defined]
