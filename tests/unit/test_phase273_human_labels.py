"""사람 판정 출처 넓히기(2026-12-09, 평가 개선 H8) — 결재에 더해 "쓸 만했나", 결재 전 사람이 크게 고친 결과물, PR 병합·CI 결과.
한 결과물에 판정이 여럿이면 PR 결과 > 쓸 만했나 > 크게 고침 > 결재. 기준 추천은 평가 도구 1.5 `recommend_thresholds`."""

from __future__ import annotations

import json

from hair_platform import evaluation_calibration as ec
from hair_platform import pipeline_runtime as pr

GOOD = {"A": {"score": 0.9, "passed": True}, "C": {"score": 1.0, "passed": True}}


def _uid(conn, name):
    return conn.execute("SELECT id FROM users WHERE username = ?", (name,)).fetchone()[0]


def _deliverable(conn, status="approved", content="본문", gates=GOOD, run=None, stage=None):
    admin = _uid(conn, "admin1")
    bid = conn.execute("INSERT INTO briefs (submitted_by, raw_text) VALUES (?, '보고')", (admin,)).lastrowid
    task = conn.execute("INSERT INTO tasks (brief_id, role_name) VALUES (?, '작성')", (bid,)).lastrowid
    did = conn.execute("INSERT INTO deliverables (task_id, author_type, author_id, content, status) "
                       "VALUES (?, 'agent', 1, ?, ?)", (task, content, status)).lastrowid
    conn.execute("INSERT INTO agent_evaluations (deliverable_id, gate_scores, tcr, scoring_version) VALUES (?, ?, 100, 'v1')",
                 (did, json.dumps(gates)))
    if run is not None:
        conn.execute("INSERT INTO pipeline_run_stages (pipeline_run_id, stage_id, attempt, status, deliverable_id) "
                     "VALUES (?, ?, 1, 'approved', ?)", (run, stage, did))
    conn.commit()
    return did


def _approve(conn, did, status):
    admin = _uid(conn, "admin1")
    conn.execute("INSERT INTO approvals (subject_type, subject_id, requested_by, approver_id, status, step) "
                 "VALUES ('deliverable', ?, ?, ?, ?, 1)", (did, admin, admin, status))
    conn.commit()


def _labels(conn):
    return {lb["deliverable_id"]: (lb["verdict"], lb["source"]) for lb in ec.human_labels(conn)}


def test_approval_still_counts(client_and_conn):
    _client, conn = client_and_conn
    did = _deliverable(conn, status="approved")
    _approve(conn, did, "approved")
    assert _labels(conn)[did] == ("pass", "approval")


def test_heavy_human_edit_beats_approval(client_and_conn):
    _client, conn = client_and_conn
    did = _deliverable(conn, status="approved", content="완전히\n새로\n쓴\n글")
    conn.execute("INSERT INTO deliverable_revisions (deliverable_id, content, edited_by) VALUES (?, ?, 1)",
                 (did, "AI가\n처음\n쓴\n원문"))
    conn.commit()
    _approve(conn, did, "approved")
    assert _labels(conn)[did] == ("fail", "edit")


def test_light_edit_keeps_the_approval(client_and_conn):
    _client, conn = client_and_conn
    original = "\n".join(f"{i}번째 줄입니다" for i in range(20))
    did = _deliverable(conn, status="approved", content=original.replace("3번째", "셋째"))
    conn.execute("INSERT INTO deliverable_revisions (deliverable_id, content, edited_by) VALUES (?, ?, 1)", (did, original))
    conn.commit()
    _approve(conn, did, "approved")
    assert _labels(conn)[did] == ("pass", "approval")


def test_feedback_and_code_outcome_take_precedence(client_and_conn):
    _client, conn = client_and_conn
    admin = _uid(conn, "admin1")
    tpl = pr.create_pipeline_template(conn, admin, "보고서")
    stage = conn.execute("INSERT INTO pipeline_stages (pipeline_template_id, seq_order, name, mode, instructions, gate_ids, "
                         "min_gate_pass_ratio, max_retry, is_primary_deliverable) VALUES (?, 1, '작성', 'single', '', '[]', 0, 1, 1)",
                         (tpl,)).lastrowid
    bid = conn.execute("INSERT INTO briefs (submitted_by, raw_text) VALUES (?, '보고')", (admin,)).lastrowid
    task = conn.execute("INSERT INTO tasks (brief_id, role_name) VALUES (?, '작성')", (bid,)).lastrowid
    run = conn.execute("INSERT INTO pipeline_runs (pipeline_template_id, task_id, actor_id, status, current_stage_seq) "
                       "VALUES (?, ?, ?, 'completed', 1)", (tpl, task, admin)).lastrowid
    did = _deliverable(conn, run=run, stage=stage)
    _approve(conn, did, "approved")
    from hair_platform import run_outcomes

    run_outcomes.ensure_schema(conn)
    conn.execute("INSERT INTO run_feedback (pipeline_run_id, user_id, verdict) VALUES (?, ?, 'unused')", (run, admin))
    conn.commit()
    labels = {lb["deliverable_id"]: lb for lb in ec.human_labels(conn)}
    assert (labels[did]["verdict"], labels[did]["source"], labels[did]["group"]) == ("fail", "feedback", "보고서")

    from hair_platform import code_repos, repo_commit

    code_repos.ensure_schema(conn)
    repo_commit.ensure_schema(conn)
    repo = conn.execute("INSERT INTO code_repositories (name, path) VALUES ('r', '/tmp/r')").lastrowid
    conn.execute("INSERT INTO deliverable_repo_commits (deliverable_id, repository_id, commit_sha, branch, files, outcome) "
                 "VALUES (?, ?, 'abc', 'b', '[]', 'accepted')", (did, repo))
    conn.commit()
    assert _labels(conn)[did] == ("pass", "code_outcome")


def test_edited_feedback_is_not_a_verdict(client_and_conn):
    _client, conn = client_and_conn
    assert ec.SOURCE_ORDER == ("code_outcome", "feedback", "edit", "approval")
    assert "edited" not in json.dumps(ec.SOURCE_LABELS)


def test_calibration_reports_sources_and_advice(client_and_conn):
    _client, conn = client_and_conn
    for _ in range(12):  # 사람은 승인했는데 A가 0.65로 미달 — 기준 0.7은 사람과 어긋난다
        did = _deliverable(conn, gates={"A": {"score": 0.65, "passed": False}})
        _approve(conn, did, "approved")
    cal = ec.calibration(conn)
    assert cal["samples"] == 12 and cal["sources"] == {"결재": 12}
    rec = {r["gate"]: r for r in cal["recommendations"]}
    assert rec["A"]["action"] == "change" and rec["A"]["suggested"] <= 0.65
    assert cal["groups"]["단독 실행"]["samples"] == 12
