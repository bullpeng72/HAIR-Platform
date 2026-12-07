"""(2026-12-07, 사용자 요청) 1. 파이프라인 배정도 "내 업무"에. 2. 파이프라인 진행 중 중간 결과물이 갤러리에 자동으로 뜨던 문제 —
갤러리·"최종 결과 나옴" 판정은 끝난 실행의 최종본(핵심 단계의 마지막 시도, 없으면 마지막 결과물)만 본다."""

from __future__ import annotations

import pytest

from hair_platform import deliverables as dv
from hair_platform import pipeline_runtime as pr


def _uid(conn, name):
    return conn.execute("SELECT id FROM users WHERE username = ?", (name,)).fetchone()[0]


@pytest.fixture
def run(client_and_conn):
    _client, conn = client_and_conn
    admin, member = _uid(conn, "admin1"), _uid(conn, "member1")
    tid = pr.create_pipeline_template(conn, admin, "갤러리 점검")
    s1 = pr.add_stage(conn, admin, tid, "계획", "single", [("작성자", "")], max_retry=1)
    s2 = pr.add_stage(conn, admin, tid, "작성", "single", [("작성자", "")], max_retry=1, is_primary_deliverable=True)
    s3 = pr.add_stage(conn, admin, tid, "검토", "single", [("작성자", "")], max_retry=1)
    bid = conn.execute("INSERT INTO briefs (submitted_by, raw_text) VALUES (?, '보고서')", (member,)).lastrowid
    task = conn.execute("INSERT INTO tasks (brief_id, role_name) VALUES (?, '보고서 작성')", (bid,)).lastrowid
    conn.execute("INSERT INTO assignments (task_id, resource_type, resource_id, requested_by, status) "
                 "VALUES (?, 'pipeline', ?, ?, 'confirmed')", (task, tid, member))
    run_id = conn.execute("INSERT INTO pipeline_runs (pipeline_template_id, task_id, actor_id, status, current_stage_seq) "
                          "VALUES (?, ?, ?, 'running', 3)", (tid, task, member)).lastrowid
    ids = {}
    for name, stage, attempt in (("계획", s1, 1), ("작성1", s2, 1), ("작성2", s2, 2), ("검토", s3, 1)):
        d = conn.execute("INSERT INTO deliverables (task_id, author_type, author_id, content, status) "
                         "VALUES (?, 'agent', 1, ?, 'approved')", (task, name)).lastrowid
        conn.execute("INSERT INTO pipeline_run_stages (pipeline_run_id, stage_id, attempt, status, output, deliverable_id) "
                     "VALUES (?, ?, ?, 'passed', ?, ?)", (run_id, stage, attempt, name, d))
        ids[name] = d
    other = conn.execute("INSERT INTO deliverables (task_id, author_type, author_id, content, status) "
                         "VALUES (?, 'human', ?, '사람이 쓴 메모', 'draft')", (task, member)).lastrowid
    conn.commit()
    return conn, {"task": task, "run": run_id, "member": member, "admin": admin, "other": other, **ids}


def _gallery_ids(conn, user, role):
    return {i["id"] for i in dv.list_deliverables_gallery(conn, user, role)["items"]}


def test_pipeline_assignment_shows_in_my_work(run):
    conn, ids = run
    rows = [r for r in dv.list_my_work(conn, ids["member"]) if r["task_id"] == ids["task"]]
    assert len(rows) == 1 and rows[0]["my_relationship"] == "pipeline_requester" and rows[0]["resource_type"] == "pipeline"


def test_running_pipeline_outputs_stay_out_of_gallery(run):
    conn, ids = run
    got = _gallery_ids(conn, ids["admin"], "admin")
    assert ids["계획"] not in got and ids["작성1"] not in got and ids["작성2"] not in got and ids["검토"] not in got
    assert ids["other"] in got  # 파이프라인이 아닌 결과물은 그대로
    assert dv.task_completion_summary(conn, ids["task"])["has_final_result"] is False  # 중간 단계 승인은 최종 결과가 아니다


def test_completed_run_shows_only_primary_latest_attempt(run):
    conn, ids = run
    conn.execute("UPDATE pipeline_runs SET status = 'completed' WHERE id = ?", (ids["run"],))
    conn.commit()
    got = _gallery_ids(conn, ids["admin"], "admin")
    assert ids["작성2"] in got
    assert not {ids["계획"], ids["작성1"], ids["검토"]} & got
    assert dv.task_completion_summary(conn, ids["task"])["has_final_result"] is True
    # 파이프라인을 맡긴 구성원도 자기 갤러리에서 본다
    assert ids["작성2"] in _gallery_ids(conn, ids["member"], "member")


def test_completed_run_without_primary_stage_shows_last_output(run):
    conn, ids = run
    conn.execute("UPDATE pipeline_stages SET is_primary_deliverable = 0")
    conn.execute("UPDATE pipeline_runs SET status = 'completed' WHERE id = ?", (ids["run"],))
    conn.commit()
    got = _gallery_ids(conn, ids["admin"], "admin")
    assert ids["검토"] in got and not {ids["계획"], ids["작성1"], ids["작성2"]} & got
