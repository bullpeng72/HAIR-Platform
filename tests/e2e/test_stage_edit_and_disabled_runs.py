"""화면 확인(2026-12-03) — 결재 화면에서 파이프라인 단계 결과물 일부를 직접 고치기, 권한 없는 실행 버튼은 처음부터 꺼짐."""

from __future__ import annotations

import pytest

from hair_platform import approvals
from hair_platform import pipeline_runtime as pr

pytestmark = pytest.mark.e2e

AI_TEXT = "# 요약\n매출이 12% 늘었다.\n\n# 근거\n지역별 표\n\n# 다음 할 일\n확인 필요"


def _tab(page, tab_id: str):
    page.evaluate("id => selectTab(id)", tab_id)
    page.wait_for_function("id => currentTab === id", arg=tab_id)
    page.wait_for_load_state("networkidle")


def _uid(conn, name):
    return conn.execute("SELECT id FROM users WHERE username = ?", (name,)).fetchone()[0]


def _paused_stage(conn, tag: str):
    admin, member = _uid(conn, "e2e_admin"), _uid(conn, "e2e_member")
    conn.execute("INSERT INTO agent_pool (role_name, skill_tags, status) VALUES (?, '[]', 'active')", (f"작성자{tag}",))
    tid = pr.create_pipeline_template(conn, admin, f"보고서 {tag}")
    s1 = pr.add_stage(conn, admin, tid, "초안", "single", [(f"작성자{tag}", "")], max_retry=1,
                      requires_human_approval=True)
    pr.add_stage(conn, admin, tid, "다듬기", "single", [(f"작성자{tag}", "")], max_retry=1)
    bid = conn.execute("INSERT INTO briefs (submitted_by, raw_text) VALUES (?, ?)", (member, f"분기 보고서 {tag}")).lastrowid
    task = conn.execute("INSERT INTO tasks (brief_id, role_name) VALUES (?, '작성')", (bid,)).lastrowid
    run_id = conn.execute("INSERT INTO pipeline_runs (pipeline_template_id, task_id, actor_id, status, current_stage_seq) "
                          "VALUES (?, ?, ?, 'paused_for_approval', 1)", (tid, task, member)).lastrowid
    did = conn.execute("INSERT INTO deliverables (task_id, author_type, author_id, content, status) "
                       "VALUES (?, 'agent', 1, ?, 'pending_review')", (task, AI_TEXT)).lastrowid
    rs = conn.execute("INSERT INTO pipeline_run_stages (pipeline_run_id, stage_id, status, output, deliverable_id) "
                      "VALUES (?, ?, 'passed', ?, ?)", (run_id, s1, AI_TEXT, did)).lastrowid
    approvals.create_approval_chain(conn, member, "pipeline_run_stage", rs)
    conn.commit()
    aid = conn.execute("SELECT id FROM approvals WHERE subject_type = 'pipeline_run_stage' AND subject_id = ?",
                       (rs,)).fetchone()[0]
    return {"approval": aid, "row": rs, "brief": bid, "task": task}


def test_manager_edits_one_section_of_a_stage_result(login, live_server):
    conn = live_server["conn"]
    ids = _paused_stage(conn, "edit")
    page = login("manager")
    _tab(page, "approvals")
    # 결재 판단 카드(2026-12-07) — 카드의 "결과물 보기"를 펼친다
    page.click(f'[data-dc-content="{ids["approval"]}"] summary')
    page.click("[data-stage-edit-open]")
    page.select_option("[data-stage-edit-section]", label="요약")  # 한 부분만
    assert page.input_value("[data-stage-edit-text]").startswith("# 요약")
    page.fill("[data-stage-edit-text]", "# 요약\n매출이 11.8% 늘었다(반올림 전 값).\n")
    page.click("[data-stage-edit-save]")
    page.wait_for_selector(".stage-edit-bar .gate-badge")  # "사람이 고침"
    out = ""
    for _ in range(50):
        out = conn.execute("SELECT output FROM pipeline_run_stages WHERE id = ?", (ids["row"],)).fetchone()[0]
        if "11.8%" in out:
            break
        page.wait_for_timeout(100)
    assert "11.8%" in out and "# 근거\n지역별 표" in out and "12% 늘었다" not in out  # 나머지 부분은 그대로
    page.click("[data-stage-diff]")
    page.wait_for_selector(".stage-edit-slot .diff-block")
    assert not page.errors  # type: ignore[attr-defined]


def test_requester_sees_read_only_progress_button(login, live_server):
    """업무 요청을 낸 사람(맡지 않음)은 읽기 전용으로 연다(2026-12-06) — 행동 단추("승인할 단계 보기") 대신 "진행 보기(읽기 전용)"."""
    conn = live_server["conn"]
    ids = _paused_stage(conn, "perm")
    agent = conn.execute("SELECT id FROM agent_pool WHERE role_name = '작성자perm'").fetchone()[0]
    conn.execute("INSERT INTO assignments (task_id, resource_type, resource_id, requested_by, status) "
                 "VALUES (?, 'agent', ?, ?, 'confirmed')", (ids["task"], agent, _uid(conn, "e2e_manager")))
    conn.commit()
    page = login("member")  # 요청은 했지만 이 할 일을 맡지 않았다
    _tab(page, "briefs")
    page.click(f'button[data-viewtasks="{ids["brief"]}"]')
    page.wait_for_selector("#brief-detail table")
    assert page.locator("#brief-detail button", has_text="승인할 단계 보기").count() == 0
    buttons = page.locator("#brief-detail button", has_text="진행 보기(읽기 전용)")
    assert buttons.count() == 1 and not buttons.first.is_disabled()
    buttons.first.click()
    page.wait_for_selector(".ws-work")
    assert "이 업무를 요청하셨습니다" in page.inner_text(".ws-work")
    assert not page.errors  # type: ignore[attr-defined]


def test_progress_history_updates_when_a_stage_finishes(login, live_server):
    """실행 중에 단계가 끝나면 진행 이력에 새 결과물이 붙는다(2026-12-03, "진행이력에 첫번째 것만 표시됨") — 펼친 채로."""
    conn = live_server["conn"]
    ids = _paused_stage(conn, "live")
    run_id, stage1 = conn.execute("SELECT pipeline_run_id, stage_id FROM pipeline_run_stages WHERE id = ?",
                                  (ids["row"],)).fetchone()
    tpl = conn.execute("SELECT pipeline_template_id FROM pipeline_runs WHERE id = ?", (run_id,)).fetchone()[0]
    stage2 = conn.execute("SELECT id FROM pipeline_stages WHERE pipeline_template_id = ? AND seq_order = 2", (tpl,)).fetchone()[0]
    conn.execute("UPDATE approvals SET status = 'approved' WHERE id = ?", (ids["approval"],))
    conn.execute("UPDATE pipeline_run_stages SET status = 'approved' WHERE id = ?", (ids["row"],))
    conn.execute("UPDATE pipeline_runs SET status = 'running', current_stage_seq = 2 WHERE id = ?", (run_id,))
    conn.commit()
    page = login("manager")
    _tab(page, "mywork")
    page.evaluate("id => renderCollabWorkspace(id, 'mywork-detail')", ids["task"])
    page.wait_for_selector("#workspace-timeline .deliverable-card", state="attached")
    page.evaluate("() => { const d = document.querySelector('.workspace-timeline-section'); d.open = true; "
                  "d.dispatchEvent(new Event('toggle')); }")
    assert page.locator("#workspace-timeline .deliverable-card").count() == 1
    did = conn.execute("INSERT INTO deliverables (task_id, author_type, author_id, content, status) "
                       "VALUES (?, 'agent', 1, '# 다듬기\\n둘째 단계 결과', 'approved')", (ids["task"],)).lastrowid
    conn.execute("INSERT INTO pipeline_run_stages (pipeline_run_id, stage_id, status, output, deliverable_id) "
                 "VALUES (?, ?, 'passed', '# 다듬기\\n둘째 단계 결과', ?)", (run_id, stage2, did))
    conn.commit()
    page.wait_for_function("() => document.querySelectorAll('#workspace-timeline .deliverable-card').length === 2",
                           timeout=20000)
    assert page.evaluate("() => document.querySelector('.workspace-timeline-section').open") is True
    assert not page.errors  # type: ignore[attr-defined]
