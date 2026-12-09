"""정기 실행의 품질 흔들림(2026-12-09, 평가 개선 H9) — 마지막 실행의 확인할 점이 지난 실행들(중앙값)보다 눈에 띄게 늘면
만든 사람과 admin의 인박스에 알린다. 지난 실행이 4번보다 적거나 작은 흔들림이면 알리지 않는다."""

from __future__ import annotations

import json

from hair_platform import audit, automation, inbox, schedule_quality
from hair_platform import pipeline_runtime as pr

USUAL = {"A": {"score": 0.9, "passed": True}}
WORSE = {"A": {"score": 0.3, "passed": False}, "C": {"score": 0.2, "passed": False},
         "numeric_grounding": {"score": 0.2, "status": "fail", "passed": False, "not_measured": False, "unsupported": ["35%"]}}


def _uid(conn, name):
    return conn.execute("SELECT id FROM users WHERE username = ?", (name,)).fetchone()[0]


def _schedule(conn, owner):
    automation.ensure_schema(conn)
    tpl = pr.create_pipeline_template(conn, owner, "주간 매출 보고")
    stage = conn.execute("INSERT INTO pipeline_stages (pipeline_template_id, seq_order, name, mode, instructions, gate_ids, "
                         "min_gate_pass_ratio, max_retry) VALUES (?, 1, '작성', 'single', '', '[]', 0, 1)", (tpl,)).lastrowid
    sid = conn.execute("INSERT INTO pipeline_schedules (name, pipeline_template_id, brief_text, role_name, interval, time_hhmm, "
                       "created_by) VALUES ('주간 매출', ?, '매출 보고', '작성', 'weekly', '09:00', ?)", (tpl, owner)).lastrowid
    conn.commit()
    return sid, tpl, stage


def _fire(conn, sid, tpl, stage, owner, scores, status="completed"):
    bid = conn.execute("INSERT INTO briefs (submitted_by, raw_text) VALUES (?, '매출 보고')", (owner,)).lastrowid
    task = conn.execute("INSERT INTO tasks (brief_id, role_name) VALUES (?, '작성')", (bid,)).lastrowid
    run = conn.execute("INSERT INTO pipeline_runs (pipeline_template_id, task_id, actor_id, status, current_stage_seq) "
                       "VALUES (?, ?, ?, ?, 1)", (tpl, task, owner, status)).lastrowid
    conn.execute("INSERT INTO pipeline_run_stages (pipeline_run_id, stage_id, attempt, status, gate_scores) "
                 "VALUES (?, ?, 1, 'passed', ?)", (run, stage, json.dumps(scores)))
    audit.record(conn, owner, "pipeline_schedule_fired", "pipeline_schedules", sid, after={"task_id": task, "run_id": run})
    conn.commit()
    schedule_quality.clear_cache()
    return run


def test_jump_in_findings_reaches_the_owner_inbox(client_and_conn):
    _client, conn = client_and_conn
    owner = _uid(conn, "manager1")
    sid, tpl, stage = _schedule(conn, owner)
    for _ in range(5):
        _fire(conn, sid, tpl, stage, owner, USUAL)
    assert schedule_quality.drift(conn, sid) is None
    run = _fire(conn, sid, tpl, stage, owner, WORSE)
    d = schedule_quality.drift(conn, sid)
    assert d is not None and d["run_id"] == run and d["issues"] >= 2 and d["usual"] == 0 and d["samples"] == 5
    assert d["new_findings"]
    mine = [i for i in inbox.get_inbox(conn, owner, 'manager') if i["type"] == "schedule_quality_drift"]
    assert mine and mine[0]["schedule_id"] == sid
    member = _uid(conn, "member1")
    assert not [i for i in inbox.get_inbox(conn, member, 'member') if i["type"] == "schedule_quality_drift"]


def test_too_little_history_or_small_wobble_is_ignored(client_and_conn):
    _client, conn = client_and_conn
    owner = _uid(conn, "manager1")
    sid, tpl, stage = _schedule(conn, owner)
    for _ in range(3):
        _fire(conn, sid, tpl, stage, owner, USUAL)
    _fire(conn, sid, tpl, stage, owner, WORSE)
    assert schedule_quality.drift(conn, sid) is None  # 지난 실행 3번 — 견줄 기준이 모자람
    for _ in range(4):
        _fire(conn, sid, tpl, stage, owner, WORSE)
    _fire(conn, sid, tpl, stage, owner, WORSE)
    assert schedule_quality.drift(conn, sid) is None  # 평소에도 이만큼 — 흔들림 아님


def test_running_runs_are_not_judged_yet(client_and_conn):
    _client, conn = client_and_conn
    owner = _uid(conn, "manager1")
    sid, tpl, stage = _schedule(conn, owner)
    for _ in range(5):
        _fire(conn, sid, tpl, stage, owner, USUAL)
    _fire(conn, sid, tpl, stage, owner, WORSE, status="running")
    assert schedule_quality.drift(conn, sid) is None
