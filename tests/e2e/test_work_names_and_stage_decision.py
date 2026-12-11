"""화면 확인(2026-12-10) — 작업 목록에서 어떤 업무인지 알아보고 바로 열며, 진행 화면 안에서 단계 결재를 한다."""

from __future__ import annotations

import pytest

from hair_platform import pipeline_runtime as pr

pytestmark = pytest.mark.e2e


def test_open_the_work_from_the_panel_and_decide_there(login, live_server):
    conn = live_server["conn"]
    admin = conn.execute("SELECT id FROM users WHERE username = 'e2e_admin'").fetchone()[0]
    manager = conn.execute("SELECT id FROM users WHERE username = 'e2e_manager'").fetchone()[0]
    tpl = pr.create_pipeline_template(conn, admin, "e2e 개발 파이프라인")
    stage = conn.execute("INSERT INTO pipeline_stages (pipeline_template_id, seq_order, name, mode, instructions, gate_ids, "
                         "min_gate_pass_ratio, max_retry, requires_human_approval) VALUES (?, 1, '요구분석', 'single', '', '[]', 0, 1, 1)",
                         (tpl,)).lastrowid
    brief = conn.execute("INSERT INTO briefs (submitted_by, raw_text) VALUES (?, '알아볼 수 있는 업무 제목')", (admin,)).lastrowid
    task = conn.execute("INSERT INTO tasks (brief_id, role_name) VALUES (?, 'e2e 개발 파이프라인')", (brief,)).lastrowid
    run = pr.start_pipeline_run(conn, manager, tpl, task)
    rs = conn.execute("INSERT INTO pipeline_run_stages (pipeline_run_id, stage_id, attempt, status, output) "
                      "VALUES (?, ?, 1, 'passed', '계획 본문')", (run, stage)).lastrowid
    conn.execute("UPDATE pipeline_runs SET status = 'paused_for_approval' WHERE id = ?", (run,))
    conn.execute("INSERT INTO approvals (requested_by, subject_type, subject_id, status) VALUES (?, 'pipeline_run_stage', ?, 'pending')",
                 (manager, rs))
    conn.commit()
    page = login("admin")
    page.wait_for_selector("#work-indicator:not([hidden])", timeout=20000)
    page.click("#work-indicator")
    page.wait_for_selector(f'[data-work-task="{task}"]')
    body = page.inner_text("#work-panel-overlay")
    assert "알아볼 수 있는 업무 제목" in body and f"업무 요청 #{brief}" in body and f"실행 #{run}" in body
    assert "1/1단계(요구분석)" in body
    page.click(f'[data-work-task="{task}"]')
    page.wait_for_selector("#ws-decision-slot .decision-card", timeout=20000)
    assert "1단계 결과 승인 — 요구분석" in page.inner_text("#ws-decision-slot")
    assert "알아볼 수 있는 업무 제목" in page.inner_text("#content")
    assert not page.errors  # type: ignore[attr-defined]
