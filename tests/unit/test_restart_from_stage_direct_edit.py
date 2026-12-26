"""몇 단계 전으로 가서 직접 수정(2026-12-26, 사용자 요청 "몇 단계 전으로 가서 직접 수정하는 기능도 추가해줘" +
"그 부분까지 지금 추가해줘").

- 실패·중단·완료된 실행: `pipeline_runtime.restart_from_stage_with_edit()` — 고른 단계의 결과물을 사람이 쓴 글로
  바로 바꾸고(AI 재작성 없음) 그 다음 단계부터 잇는다. 깨끗이 자동 통과해 결재 대기를 거친 적 없는 단계도 포함한다.
- 진행 중인 실행: 반려하며 `return_to_stage_id` + `return_to_stage_content`를 함께 주면 같은 일이 멈추지 않은 채
  일어난다(`execution_graph._node_human_approval`).
"""

from __future__ import annotations

from unittest.mock import patch

import pytest
from langgraph.checkpoint.sqlite import SqliteSaver

from hair_platform import execution_graph
from hair_platform import pipeline_runtime as pr
from tests.unit.test_execution_graph import _admin_id, _make_agent, _make_task
from tests.unit.test_phase17_collab_workspace import _login
from tests.unit.test_phase253_return_to_stage import _Crew, _stage_rows, _three_stage_template


@pytest.fixture
def run3(client_and_conn):
    client, conn = client_and_conn
    admin_id = _admin_id(conn)
    _make_agent(conn, "역할1")
    task_id = _make_task(conn)
    template_id = _three_stage_template(conn, admin_id)
    run_id = pr.start_pipeline_run(conn, admin_id, template_id, task_id)
    stages = {r["name"]: r for r in conn.execute(
        "SELECT * FROM pipeline_stages WHERE pipeline_template_id = ?", (template_id,))}
    return client, conn, admin_id, task_id, run_id, stages


def _run_all_clean(conn, run_id, admin_id):
    """세 단계 모두 깨끗이 통과(결재 대기 없음) — Gate 미달 없이 끝까지."""
    with SqliteSaver.from_conn_string(":memory:") as saver, \
            patch("hair_platform.team_runtime.run", side_effect=_Crew(review_fails=0)):
        execution_graph.run_pipeline_graph(conn, run_id, admin_id, saver)


def test_edit_middle_stage_of_completed_run_skips_ai_and_advances(run3):
    _client, conn, admin_id, _task, run_id, stages = run3
    _run_all_clean(conn, run_id, admin_id)
    assert conn.execute("SELECT status FROM pipeline_runs WHERE id = ?", (run_id,)).fetchone()[0] == "completed"
    before_rows = _stage_rows(conn, run_id)
    assert before_rows == [("설계", 1, "passed"), ("구현", 1, "passed"), ("코드 리뷰", 1, "passed")]

    result = pr.restart_from_stage_with_edit(
        conn, admin_id, run_id, stages["구현"]["id"], "사람이 직접 고친 구현 코드", "직접 고침"
    )
    assert result["status"] == "running" and result["stage"] == "구현" and result["changed_lines"] >= 1
    run = conn.execute("SELECT * FROM pipeline_runs WHERE id = ?", (run_id,)).fetchone()
    assert run["current_stage_seq"] == stages["코드 리뷰"]["seq_order"] and run["return_note"]
    assert "구현" in run["return_note"] and "직접 고침" in run["return_note"]
    impl_row = conn.execute(
        "SELECT output, status FROM pipeline_run_stages WHERE pipeline_run_id = ? AND stage_id = ? ORDER BY id DESC LIMIT 1",
        (run_id, stages["구현"]["id"])).fetchone()
    assert impl_row["output"] == "사람이 직접 고친 구현 코드" and impl_row["status"] == "approved"
    # "구현" 단계가 다시 실행된 적 없다(여전히 1차 시도 한 줄뿐) — AI가 안 불렸다.
    assert len([r for r in _stage_rows(conn, run_id) if r[0] == "구현"]) == 1

    crew = _Crew(review_fails=0)
    with SqliteSaver.from_conn_string(":memory:") as saver, patch("hair_platform.team_runtime.run", side_effect=crew):
        execution_graph.continue_pipeline_graph(conn, run_id, admin_id, saver)
    run = conn.execute("SELECT * FROM pipeline_runs WHERE id = ?", (run_id,)).fetchone()
    assert run["status"] == "completed" and run["return_note"] is None
    assert "사람이 직접 고친 구현 코드" in crew.calls[0]  # 코드 리뷰가 고친 글을 입력으로 받았다
    assert _stage_rows(conn, run_id)[-1] == ("코드 리뷰", 2, "passed")


def test_edit_last_stage_completes_without_further_run(run3):
    _client, conn, admin_id, _task, run_id, stages = run3
    _run_all_clean(conn, run_id, admin_id)
    result = pr.restart_from_stage_with_edit(
        conn, admin_id, run_id, stages["코드 리뷰"]["id"], "사람이 직접 쓴 최종 검토 결과", None
    )
    assert result["status"] == "completed"
    run = conn.execute("SELECT * FROM pipeline_runs WHERE id = ?", (run_id,)).fetchone()
    assert run["status"] == "completed" and run["return_note"] is None
    review_row = conn.execute(
        "SELECT output FROM pipeline_run_stages WHERE pipeline_run_id = ? AND stage_id = ? ORDER BY id DESC LIMIT 1",
        (run_id, stages["코드 리뷰"]["id"])).fetchone()
    assert review_row["output"] == "사람이 직접 쓴 최종 검토 결과"


def test_edit_validates_content_and_run_state(run3):
    _client, conn, admin_id, _task, run_id, stages = run3
    with pytest.raises(ValueError, match="실패·중단·완료"):
        pr.restart_from_stage_with_edit(conn, admin_id, run_id, stages["설계"]["id"], "글", None)  # 아직 running
    _run_all_clean(conn, run_id, admin_id)
    with pytest.raises(ValueError, match="empty"):
        pr.restart_from_stage_with_edit(conn, admin_id, run_id, stages["구현"]["id"], "   ", None)


def test_unchanged_content_still_advances_without_revision(run3):
    """바뀐 내용이 없어도(사람이 그냥 그대로 승인) 다음 단계로는 넘어간다 — revision만 안 남는다."""
    _client, conn, admin_id, _task, run_id, stages = run3
    _run_all_clean(conn, run_id, admin_id)
    impl_row = conn.execute(
        "SELECT output, deliverable_id FROM pipeline_run_stages WHERE pipeline_run_id = ? AND stage_id = ? "
        "ORDER BY id DESC LIMIT 1", (run_id, stages["구현"]["id"])).fetchone()
    before_revisions = conn.execute(
        "SELECT COUNT(*) FROM deliverable_revisions WHERE deliverable_id = ?", (impl_row["deliverable_id"],)
    ).fetchone()[0]
    result = pr.restart_from_stage_with_edit(conn, admin_id, run_id, stages["구현"]["id"], impl_row["output"], None)
    assert result["status"] == "running" and result["changed_lines"] == 0
    after_revisions = conn.execute(
        "SELECT COUNT(*) FROM deliverable_revisions WHERE deliverable_id = ?", (impl_row["deliverable_id"],)
    ).fetchone()[0]
    assert after_revisions == before_revisions


def test_api_restart_from_stage_with_content(run3):
    client, conn, admin_id, _task, run_id, stages = run3
    _run_all_clean(conn, run_id, admin_id)
    _login(client, "admin1", "adminpass")
    with patch("hair_platform.job_queue.enqueue") as enq:
        r = client.post(f"/api/pipeline-runs/{run_id}/restart-from-stage",
                         json={"stage_id": stages["구현"]["id"], "content": "API로 고친 글", "reason": "오타"})
    assert r.status_code == 202, r.text
    body = r.json()
    assert body["status"] == "running" and body["stage"] == "구현"
    enq.assert_called_once()
    assert enq.call_args.args[1] == "pipeline.stage"

    r = client.post(f"/api/pipeline-runs/{run_id}/restart-from-stage",
                     json={"stage_id": stages["설계"]["id"], "content": "   "})
    assert r.status_code == 400


def test_api_restart_with_content_on_last_stage_skips_job_enqueue(run3):
    client, conn, admin_id, _task, run_id, stages = run3
    _run_all_clean(conn, run_id, admin_id)
    _login(client, "admin1", "adminpass")
    with patch("hair_platform.job_queue.enqueue") as enq:
        r = client.post(f"/api/pipeline-runs/{run_id}/restart-from-stage",
                         json={"stage_id": stages["코드 리뷰"]["id"], "content": "API로 고친 최종 결과"})
    assert r.status_code == 202, r.text
    assert r.json()["status"] == "completed"
    enq.assert_not_called()


# ---------------------------------------------------------------- 진행 중인 실행: 반려 + 되돌리기 + 직접 수정

def test_reject_with_return_target_and_content_skips_ai_and_advances(run3):
    _client, conn, admin_id, _task, run_id, stages = run3
    crew = _Crew()  # 코드 리뷰 1차는 Gate 미달
    with SqliteSaver.from_conn_string(":memory:") as saver, patch("hair_platform.team_runtime.run", side_effect=crew):
        execution_graph.run_pipeline_graph(conn, run_id, admin_id, saver)
        assert conn.execute("SELECT status FROM pipeline_runs WHERE id = ?", (run_id,)).fetchone()[0] == "paused_for_approval"
        execution_graph.resume_pipeline_graph(conn, run_id, saver, decision={
            "decision": "reject", "reason": "직접 고쳤습니다", "return_to_stage_id": stages["구현"]["id"],
            "content": "반려하며 바로 고친 구현 코드",
        })
    run = conn.execute("SELECT * FROM pipeline_runs WHERE id = ?", (run_id,)).fetchone()
    assert run["status"] == "completed"
    assert _stage_rows(conn, run_id) == [
        ("설계", 1, "passed"), ("구현", 1, "approved"), ("코드 리뷰", 1, "rejected"),
        ("코드 리뷰", 2, "passed"),
    ]  # "구현"이 다시 실행되지 않았다(2차 시도 없음) — 직접 고쳐 바로 "코드 리뷰"로 넘어갔다
    impl_row = conn.execute(
        "SELECT output, status FROM pipeline_run_stages WHERE pipeline_run_id = ? AND stage_id = ? ORDER BY id DESC LIMIT 1",
        (run_id, stages["구현"]["id"])).fetchone()
    assert impl_row["output"] == "반려하며 바로 고친 구현 코드" and impl_row["status"] == "approved"
    assert "반려하며 바로 고친 구현 코드" in crew.calls[-1]  # 코드 리뷰 2차가 고친 글을 입력으로 받았다
    assert conn.execute(
        "SELECT COUNT(*) FROM audit_log WHERE action = 'pipeline_run_stage_edited_and_restarted'"
    ).fetchone()[0] == 1


def test_reject_with_return_target_without_content_still_reruns_with_ai(run3):
    """`content` 없이 `return_to_stage_id`만 주면 기존 동작(AI가 사유 받아 다시 씀) 그대로다."""
    _client, conn, admin_id, _task, run_id, stages = run3
    crew = _Crew()
    with SqliteSaver.from_conn_string(":memory:") as saver, patch("hair_platform.team_runtime.run", side_effect=crew):
        execution_graph.run_pipeline_graph(conn, run_id, admin_id, saver)
        execution_graph.resume_pipeline_graph(conn, run_id, saver, decision={
            "decision": "reject", "reason": "다시 써 주세요", "return_to_stage_id": stages["구현"]["id"]})
    assert _stage_rows(conn, run_id) == [
        ("설계", 1, "passed"), ("구현", 1, "passed"), ("코드 리뷰", 1, "rejected"),
        ("구현", 2, "passed"), ("코드 리뷰", 2, "passed"),
    ]


def test_api_decide_approval_forwards_content_to_job(run3):
    client, conn, admin_id, _task, run_id, stages = run3
    with SqliteSaver.from_conn_string(":memory:") as saver, patch("hair_platform.team_runtime.run", side_effect=_Crew()):
        execution_graph.run_pipeline_graph(conn, run_id, admin_id, saver)
    approval = conn.execute(
        "SELECT * FROM approvals WHERE subject_type = 'pipeline_run_stage' AND status = 'pending' "
        "ORDER BY id DESC LIMIT 1").fetchone()
    conn.execute("UPDATE approvals SET approver_id = NULL WHERE id = ?", (approval["id"],))
    conn.commit()
    _login(client, "admin1", "adminpass")
    with patch("hair_platform.job_queue.enqueue") as enq:
        r = client.post(f"/api/approvals/{approval['id']}/decide",
                         json={"approve": False, "reason": "직접 고침", "return_to_stage_id": stages["구현"]["id"],
                               "return_to_stage_content": "결재 화면에서 고친 글"})
    assert r.status_code == 200, r.text
    decision = enq.call_args.args[3]
    assert decision == {"decision": "reject", "reason": "직접 고침", "return_to_stage_id": stages["구현"]["id"],
                         "content": "결재 화면에서 고친 글"}


def test_api_decide_approval_rejects_empty_content(run3):
    client, conn, admin_id, _task, run_id, stages = run3
    with SqliteSaver.from_conn_string(":memory:") as saver, patch("hair_platform.team_runtime.run", side_effect=_Crew()):
        execution_graph.run_pipeline_graph(conn, run_id, admin_id, saver)
    approval = conn.execute(
        "SELECT * FROM approvals WHERE subject_type = 'pipeline_run_stage' AND status = 'pending' "
        "ORDER BY id DESC LIMIT 1").fetchone()
    conn.execute("UPDATE approvals SET approver_id = NULL WHERE id = ?", (approval["id"],))
    conn.commit()
    _login(client, "admin1", "adminpass")
    r = client.post(f"/api/approvals/{approval['id']}/decide",
                     json={"approve": False, "reason": "직접 고침", "return_to_stage_id": stages["구현"]["id"],
                           "return_to_stage_content": "   "})
    assert r.status_code == 400
    r = client.post(f"/api/approvals/{approval['id']}/decide",
                     json={"approve": False, "reason": "직접 고침", "return_to_stage_content": "되돌릴 단계 없이"})
    assert r.status_code == 400
