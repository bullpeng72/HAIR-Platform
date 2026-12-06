"""앞 단계로 되돌려 다시 진행(2026-12-06, 사용자 보고 "파이프라인 중간에 반려한 경우, 이전 특정 단계로 가 수정 후 다시
프로세스를 진행하는 기능이 부재 — 코드 리뷰 실패 후 이후 절차 진행 불가로 처음부터 다시 하거나 더 진행할 수 없음").

- 결재에서 반려하며 되돌아갈 앞 단계를 고르면 그 단계부터 고쳐 쓰고, 뒤 단계가 다시 돈다.
- 실패·중단·완료된 실행은 고른 단계부터 다시 진행한다.
"""

from __future__ import annotations

from unittest.mock import patch

import pytest
from langgraph.checkpoint.sqlite import SqliteSaver

from hair_platform import execution_graph
from hair_platform import pipeline_runtime as pr
from tests.unit.test_execution_graph import _admin_id, _make_agent, _make_task
from tests.unit.test_phase17_collab_workspace import _login

GOOD = {"A": {"score": 0.9, "passed": True}}
BAD = {"A": {"score": 0.1, "passed": False}}


def _three_stage_template(conn, actor_id):
    tid = pr.create_pipeline_template(conn, actor_id, "개발 되돌림 테스트")
    pr.add_stage(conn, actor_id, tid, "설계", "single", [("역할1", "")], max_retry=1, min_gate_pass_ratio=0.5)
    pr.add_stage(conn, actor_id, tid, "구현", "single", [("역할1", "")], max_retry=1, min_gate_pass_ratio=0.5)
    pr.add_stage(conn, actor_id, tid, "코드 리뷰", "single", [("역할1", "")], max_retry=1, min_gate_pass_ratio=0.5)
    return tid


class _Crew:
    """단계마다 다른 결과 — 코드 리뷰 첫 시도만 Gate 미달. 받은 지시문을 모아 둔다."""

    def __init__(self, review_fails: int = 1):
        self.calls: list[str] = []
        self.review_fails = review_fails
        self.n = 0

    def __call__(self, conn, agent_ids, task_descriptions, actor_id, **kwargs):
        text = "\n".join(task_descriptions) if isinstance(task_descriptions, list) else str(task_descriptions)
        self.calls.append(text)
        self.n += 1
        review = "코드 리뷰" in text or "리뷰" in text.split("\n", 1)[0]
        is_review = self._stage_name(conn) == "코드 리뷰"
        bad = is_review and self.review_fails > 0
        if bad:
            self.review_fails -= 1
        out = {"설계": "설계서 v1", "구현": f"구현 코드 v{self.n}", "코드 리뷰": "## 판정\n보완 요청 — 0으로 나누기 처리 없음"}
        del review
        return {"final_output": out.get(self._stage_name(conn), "x"), "agents": [], "gate_scores": BAD if bad else GOOD,
                "tcr": 90.0, "delegations": []}

    @staticmethod
    def _stage_name(conn):
        row = conn.execute(
            "SELECT s.name FROM pipeline_runs r JOIN pipeline_stages s ON s.pipeline_template_id = r.pipeline_template_id "
            "AND s.seq_order = r.current_stage_seq ORDER BY r.id DESC LIMIT 1").fetchone()
        return row["name"] if row else ""


@pytest.fixture
def run3(client_and_conn):
    client, conn = client_and_conn
    admin_id = _admin_id(conn)
    _make_agent(conn, "역할1")
    task_id = _make_task(conn)
    template_id = _three_stage_template(conn, admin_id)
    run_id = pr.start_pipeline_run(conn, admin_id, template_id, task_id)
    stages = {r["name"]: r for r in conn.execute("SELECT * FROM pipeline_stages WHERE pipeline_template_id = ?", (template_id,))}
    return client, conn, admin_id, task_id, run_id, stages


def _stage_rows(conn, run_id):
    return [(r["name"], r["attempt"], r["status"]) for r in conn.execute(
        "SELECT s.name, rs.attempt, rs.status FROM pipeline_run_stages rs JOIN pipeline_stages s ON s.id = rs.stage_id "
        "WHERE rs.pipeline_run_id = ? ORDER BY rs.id", (run_id,))]


def test_reject_at_review_returns_to_implementation_and_continues(run3):
    _client, conn, admin_id, _task, run_id, stages = run3
    crew = _Crew()
    with SqliteSaver.from_conn_string(":memory:") as saver, patch("hair_platform.team_runtime.run", side_effect=crew):
        execution_graph.run_pipeline_graph(conn, run_id, admin_id, saver)
        assert conn.execute("SELECT status FROM pipeline_runs WHERE id = ?", (run_id,)).fetchone()[0] == "paused_for_approval"
        # 코드 리뷰가 한도를 다 써 사람에게 왔다 — 반려하며 "구현"으로 되돌린다
        execution_graph.resume_pipeline_graph(conn, run_id, saver, decision={
            "decision": "reject", "reason": "0으로 나누기 예외를 처리하세요", "return_to_stage_id": stages["구현"]["id"]})
    assert conn.execute("SELECT status FROM pipeline_runs WHERE id = ?", (run_id,)).fetchone()[0] == "completed"
    assert _stage_rows(conn, run_id) == [
        ("설계", 1, "passed"), ("구현", 1, "passed"), ("코드 리뷰", 1, "rejected"),
        ("구현", 2, "passed"), ("코드 리뷰", 2, "passed"),
    ]
    rework = crew.calls[3]  # 되돌아간 "구현" 2차 지시
    assert "0으로 나누기 예외를 처리하세요" in rework
    assert "보완 요청 — 0으로 나누기 처리 없음" in rework  # 리뷰 지적이 함께 간다
    assert "구현 코드 v2" in rework  # 자기 직전 결과물을 고쳐 쓴다
    assert "설계서 v1" in rework  # 입력은 처음 받았던 설계
    assert conn.execute("SELECT COUNT(*) FROM audit_log WHERE action = 'pipeline_run_returned_to_stage'").fetchone()[0] == 1


def test_reject_without_return_target_keeps_old_behaviour(run3):
    """고르지 않으면 예전과 같다 — 시도 한도를 다 쓴 단계를 반려하면 실행이 실패로 끝난다."""
    _client, conn, admin_id, _task, run_id, _stages = run3
    with SqliteSaver.from_conn_string(":memory:") as saver, patch("hair_platform.team_runtime.run", side_effect=_Crew()):
        execution_graph.run_pipeline_graph(conn, run_id, admin_id, saver)
        execution_graph.resume_pipeline_graph(conn, run_id, saver, decision={"decision": "reject", "reason": "별로"})
    assert conn.execute("SELECT status FROM pipeline_runs WHERE id = ?", (run_id,)).fetchone()[0] == "failed"


def test_failed_run_restarts_from_chosen_stage(run3):
    _client, conn, admin_id, _task, run_id, stages = run3
    crew = _Crew()
    with SqliteSaver.from_conn_string(":memory:") as saver, patch("hair_platform.team_runtime.run", side_effect=crew):
        execution_graph.run_pipeline_graph(conn, run_id, admin_id, saver)
        execution_graph.resume_pipeline_graph(conn, run_id, saver, decision={"decision": "reject", "reason": "별로"})
        assert conn.execute("SELECT status FROM pipeline_runs WHERE id = ?", (run_id,)).fetchone()[0] == "failed"
        # 처음부터가 아니라 "구현"부터 다시
        result = pr.restart_from_stage(conn, admin_id, run_id, stages["구현"]["id"], "예외 처리를 넣어 다시")
        assert result["stage"] == "구현"
        run = conn.execute("SELECT * FROM pipeline_runs WHERE id = ?", (run_id,)).fetchone()
        assert run["status"] == "running" and run["current_stage_seq"] == stages["구현"]["seq_order"] and run["return_note"]
        execution_graph.continue_pipeline_graph(conn, run_id, admin_id, saver)
    run = conn.execute("SELECT * FROM pipeline_runs WHERE id = ?", (run_id,)).fetchone()
    assert run["status"] == "completed" and run["return_note"] is None
    assert _stage_rows(conn, run_id)[-2:] == [("구현", 2, "passed"), ("코드 리뷰", 2, "passed")]
    assert "예외 처리를 넣어 다시" in crew.calls[3] and "설계서 v1" in crew.calls[3]
    assert [r for r in _stage_rows(conn, run_id) if r[0] == "설계"] == [("설계", 1, "passed")]  # 설계는 다시 하지 않는다


def test_restart_rules(run3):
    _client, conn, admin_id, _task, run_id, stages = run3
    with pytest.raises(ValueError, match="실패·중단·완료"):
        pr.restart_from_stage(conn, admin_id, run_id, stages["설계"]["id"], None)  # 아직 running
    conn.execute("UPDATE pipeline_runs SET status = 'failed', current_stage_seq = 2 WHERE id = ?", (run_id,))
    conn.commit()
    with pytest.raises(ValueError, match="뒤 단계"):
        pr.restart_from_stage(conn, admin_id, run_id, stages["코드 리뷰"]["id"], None)
    run = conn.execute("SELECT * FROM pipeline_runs WHERE id = ?", (run_id,)).fetchone()
    assert [s["name"] for s in pr.returnable_stages(conn, run)] == ["설계", "구현"]
    conn.execute("UPDATE pipeline_runs SET status = 'completed' WHERE id = ?", (run_id,))
    run = conn.execute("SELECT * FROM pipeline_runs WHERE id = ?", (run_id,)).fetchone()
    assert [s["name"] for s in pr.returnable_stages(conn, run)] == ["설계", "구현", "코드 리뷰"]


def test_api_restart_and_options(run3):
    client, conn, admin_id, _task, run_id, stages = run3
    _login(client, "admin1", "adminpass")
    conn.execute("UPDATE pipeline_runs SET status = 'cancelled', current_stage_seq = 3 WHERE id = ?", (run_id,))
    conn.commit()
    opts = client.get(f"/api/pipeline-runs/{run_id}/return-options").json()
    assert opts["allowed"] and [s["name"] for s in opts["stages"]] == ["설계", "구현", "코드 리뷰"]
    with patch("hair_platform.job_queue.enqueue") as enq:
        r = client.post(f"/api/pipeline-runs/{run_id}/restart-from-stage", json={"stage_id": stages["구현"]["id"], "reason": "다시"})
    assert r.status_code == 202 and r.json()["stage"] == "구현"
    assert enq.call_args.args[1] == "pipeline.stage"
    r = client.post(f"/api/pipeline-runs/{run_id}/restart-from-stage", json={"stage_id": stages["구현"]["id"]})
    assert r.status_code == 409  # 이미 다시 진행 중
    assert client.post(f"/api/pipeline-runs/{run_id}/restart-from-stage", json={}).status_code == 400


def test_api_restart_needs_participant(run3):
    client, conn, _admin, _task, run_id, stages = run3
    conn.execute("UPDATE pipeline_runs SET status = 'failed' WHERE id = ?", (run_id,))
    conn.commit()
    _login(client, "member1", "memberpass")
    r = client.post(f"/api/pipeline-runs/{run_id}/restart-from-stage", json={"stage_id": stages["설계"]["id"]})
    assert r.status_code == 403


def test_approval_reject_with_return_target_is_validated_and_forwarded(run3):
    client, conn, admin_id, _task, run_id, stages = run3
    with SqliteSaver.from_conn_string(":memory:") as saver, patch("hair_platform.team_runtime.run", side_effect=_Crew()):
        execution_graph.run_pipeline_graph(conn, run_id, admin_id, saver)
    approval = conn.execute("SELECT * FROM approvals WHERE subject_type = 'pipeline_run_stage' AND status = 'pending' "
                            "ORDER BY id DESC LIMIT 1").fetchone()
    assert approval is not None
    conn.execute("UPDATE approvals SET approver_id = NULL WHERE id = ?", (approval["id"],))
    conn.commit()
    _login(client, "admin1", "adminpass")
    opts = client.get(f"/api/approvals/{approval['id']}/return-options").json()
    assert [s["name"] for s in opts["stages"]] == ["설계", "구현", "코드 리뷰"]
    assert opts["current_stage_id"] == stages["코드 리뷰"]["id"]
    # 승인하면서 되돌릴 수는 없다
    r = client.post(f"/api/approvals/{approval['id']}/decide", json={"approve": True, "return_to_stage_id": stages["구현"]["id"]})
    assert r.status_code == 400
    with patch("hair_platform.job_queue.enqueue") as enq:
        r = client.post(f"/api/approvals/{approval['id']}/decide",
                        json={"approve": False, "reason": "구현 다시", "return_to_stage_id": stages["구현"]["id"]})
    assert r.status_code == 200, r.text
    decision = enq.call_args.args[3]
    assert decision == {"decision": "reject", "reason": "구현 다시", "return_to_stage_id": stages["구현"]["id"]}
