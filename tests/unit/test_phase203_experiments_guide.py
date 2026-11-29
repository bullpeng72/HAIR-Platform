"""비교 실행·업무 안내서(2026-11-29, AI Native 프로세스 혁신 분석 Phase D) — 두 실행 엔진 모두, 실제 API로."""

from __future__ import annotations

import json
from unittest.mock import patch

import pytest

from hair_platform import process_experiments as px
from hair_platform import process_guide
from hair_platform import pipeline_runtime as pr

OLD = "기존 지시문: 고객 문의에 답하세요"
NEW = "변경안 지시문: 고객 문의에 먼저 요약 한 줄을 쓰고 답하세요"


def _uid(conn, name):
    return conn.execute("SELECT id FROM users WHERE username = ?", (name,)).fetchone()[0]


def _setup(conn):
    admin = _uid(conn, "admin1")
    conn.execute("INSERT OR IGNORE INTO agent_pool (role_name, skill_tags, status) VALUES ('비교답변가', '[]', 'active')")
    tid = pr.create_pipeline_template(conn, admin, "문의 답변")
    sid = pr.add_stage(conn, admin, tid, "답변 작성", "single", [("비교답변가", "")])
    pr.update_stage(conn, admin, sid, instructions=OLD)
    conn.commit()
    return admin, tid, sid


def _crew(prompts):
    def run(conn, agent_ids, task_descriptions, actor_id, *a, **k):
        prompts.append("\n".join(task_descriptions))
        return {"final_output": "답변", "agents": [{"agent_id": x, "role_name": "r", "output": "답변"} for x in agent_ids],
                "gate_scores": {"A": {"score": 0.9, "passed": True}}, "tcr": 90.0, "delegations": []}
    return run


def _run_many(client, conn, tid, admin, n, use_graph):
    prompts: list[str] = []
    run_ids = []
    with patch("hair_platform.crew_runtime.run_crew", side_effect=_crew(prompts)):
        client.post("/login", json={"username": "admin1", "password": "adminpass"})
        for i in range(n):
            b = conn.execute("INSERT INTO briefs (submitted_by, raw_text) VALUES (?, ?)", (admin, f"문의 {i}")).lastrowid
            task = conn.execute("INSERT INTO tasks (brief_id, role_name) VALUES (?, '답변')", (b,)).lastrowid
            conn.commit()
            r = client.post(f"/api/tasks/{task}/execute-pipeline", json={"pipeline_template_id": tid, "use_graph_engine": use_graph})
            assert r.status_code == 202, r.text
            run_ids.append(conn.execute("SELECT id FROM pipeline_runs WHERE task_id = ? ORDER BY id DESC LIMIT 1", (task,)).fetchone()[0])
    return run_ids, prompts


@pytest.mark.parametrize("use_graph", [False, True])
def test_split_run_uses_variant_only_for_assigned_runs(client_and_conn, use_graph):
    client, conn = client_and_conn
    admin, tid, sid = _setup(conn)
    client.post("/login", json={"username": "manager1", "password": "managerpass"})
    r = client.post(f"/api/process-metrics/templates/{tid}/experiments",
                    json={"stage_id": sid, "field": "instructions", "value": NEW, "share": 50, "note": "요약 한 줄 효과"})
    assert r.status_code == 201, r.text
    eid = r.json()["id"]
    run_ids, prompts = _run_many(client, conn, tid, admin, 8, use_graph)
    arms = dict(conn.execute("SELECT pipeline_run_id, arm FROM experiment_runs WHERE experiment_id = ?", (eid,)).fetchall())
    assert set(arms) == set(run_ids)
    exp = {"id": eid, "share": 50}
    for rid, prompt in zip(run_ids, prompts, strict=True):  # 실행마다 모델 호출 한 번
        assert arms[rid] == px._arm_for(exp, rid)  # 실행·비교 번호로 정해진다(다시 돌아도 같은 쪽)
        assert (NEW in prompt) == (arms[rid] == "variant") and (OLD in prompt) == (arms[rid] == "current")
    assert {"current", "variant"} <= set(arms.values())
    got = client.get(f"/api/process-metrics/templates/{tid}/experiments").json()["active"]
    assert got["current"]["runs"] + got["variant"]["runs"] == 8
    assert got["current"]["completed"] + got["variant"]["completed"] == 8
    assert got["verdict"]["state"] in ("too_early", "similar")  # 양쪽 다 5건 이상이 아니면 판정 보류
    # 지금 설정은 그대로다
    assert conn.execute("SELECT instructions FROM pipeline_stages WHERE id = ?", (sid,)).fetchone()[0] == OLD


def test_adopt_writes_variant_into_stage_and_stop_changes_nothing(client_and_conn):
    client, conn = client_and_conn
    admin, tid, sid = _setup(conn)
    client.post("/login", json={"username": "admin1", "password": "adminpass"})
    e1 = client.post(f"/api/process-metrics/templates/{tid}/experiments",
                     json={"stage_id": sid, "field": "instructions", "value": NEW, "share": 20}).json()["id"]
    assert client.post(f"/api/process-metrics/experiments/{e1}/end", json={"adopt": False}).status_code == 200
    assert conn.execute("SELECT instructions FROM pipeline_stages WHERE id = ?", (sid,)).fetchone()[0] == OLD
    assert client.post(f"/api/process-metrics/experiments/{e1}/end", json={"adopt": True}).status_code == 409  # 이미 끝남
    e2 = client.post(f"/api/process-metrics/templates/{tid}/experiments",
                     json={"stage_id": sid, "field": "instructions", "value": NEW, "share": 20}).json()["id"]
    assert client.post(f"/api/process-metrics/experiments/{e2}/end", json={"adopt": True}).status_code == 200
    assert conn.execute("SELECT instructions FROM pipeline_stages WHERE id = ?", (sid,)).fetchone()[0] == NEW
    change = conn.execute("SELECT kind FROM process_changes WHERE template_id = ? AND stage_id = ? ORDER BY id DESC LIMIT 1",
                          (tid, sid)).fetchone()
    assert change is not None and change[0] == "stage_update"  # 변경 기록에 남아 전·후 비교·되돌리기도 된다
    past = client.get(f"/api/process-metrics/templates/{tid}/experiments").json()
    assert past["active"] is None and [p["status"] for p in past["past"]] == ["adopted", "stopped"]
    actions = {r[0] for r in conn.execute("SELECT action FROM audit_log WHERE action LIKE 'process_experiment_%'")}
    assert actions == {"process_experiment_started", "process_experiment_adopted", "process_experiment_stopped"}


def test_model_variant_and_validation(client_and_conn):
    client, conn = client_and_conn
    admin, tid, sid = _setup(conn)
    hs = pr.add_stage(conn, admin, tid, "사람 확인", "human", [])
    conn.commit()
    client.post("/login", json={"username": "member1", "password": "memberpass"})
    url = f"/api/process-metrics/templates/{tid}/experiments"
    assert client.post(url, json={"stage_id": sid, "field": "model", "value": "ollama|small", "share": 20}).status_code == 403
    client.post("/login", json={"username": "admin1", "password": "adminpass"})
    bad = [({"stage_id": hs, "field": "instructions", "value": "x", "share": 20}, 400),
           ({"stage_id": sid, "field": "gate_ids", "value": "x", "share": 20}, 400),
           ({"stage_id": sid, "field": "instructions", "value": "x", "share": 80}, 400),
           ({"stage_id": sid, "field": "instructions", "value": OLD, "share": 20}, 400),
           ({"stage_id": sid, "field": "model", "value": "ollama", "share": 20}, 400),
           ({"stage_id": 999999, "field": "instructions", "value": "x", "share": 20}, 404)]
    for body, code in bad:
        assert client.post(url, json=body).status_code == code, body
    r = client.post(url, json={"stage_id": sid, "field": "model", "value": "ollama|small-model", "share": 10})
    assert r.status_code == 201
    assert client.post(url, json={"stage_id": sid, "field": "instructions", "value": NEW, "share": 20}).status_code == 409  # 하나만
    stage = conn.execute("SELECT * FROM pipeline_stages WHERE id = ?", (sid,)).fetchone()
    exp = px.active(conn, tid)
    assert exp is not None
    b = conn.execute("INSERT INTO briefs (submitted_by, raw_text) VALUES (?, '모델 비교')", (admin,)).lastrowid
    task = conn.execute("INSERT INTO tasks (brief_id, role_name) VALUES (?, '답변')", (b,)).lastrowid
    runs = [conn.execute("INSERT INTO pipeline_runs (pipeline_template_id, task_id, actor_id) VALUES (?, ?, ?)", (tid, task, admin)).lastrowid
            for _ in range(40)]
    conn.commit()
    variant_run = next(i for i in runs if px._arm_for(exp, i) == "variant")
    current_run = next(i for i in runs if px._arm_for(exp, i) == "current")
    v = px.apply(conn, variant_run, stage)
    assert (v["llm_provider"], v["llm_model"]) == ("ollama", "small-model")
    assert tuple(pr._resolve_stage_llm(conn, v))[:2] == ("ollama", "small-model")  # 실행이 실제로 쓰는 모델
    assert px.apply(conn, current_run, stage) is stage


def test_verdict_thresholds():
    base = {"finished": 6, "first_pass_rate": 0.5, "lead_median_seconds": 600}
    assert px._verdict(base, {**base, "finished": 3})["state"] == "too_early"
    assert px._verdict(base, {**base, "first_pass_rate": 0.7})["state"] == "variant_better"
    assert px._verdict(base, {**base, "lead_median_seconds": 900})["state"] == "variant_worse"
    assert px._verdict(base, {**base, "first_pass_rate": 0.7, "lead_median_seconds": 900})["state"] == "mixed"
    assert px._verdict(base, {**base, "first_pass_rate": 0.55})["state"] == "similar"


def test_process_guide_from_settings(client_and_conn):
    client, conn = client_and_conn
    admin, tid, sid = _setup(conn)
    member = _uid(conn, "member1")
    pr.update_stage(conn, admin, sid, requires_human_approval=1, expected_output="고객에게 보낼 답변 메일")
    hs = pr.add_stage(conn, admin, tid, "고객 통화", "human", [])
    pr.update_stage(conn, admin, hs, instructions="고객에게 전화해 답변을 설명하세요", human_assignee_user_id=member, human_due_hours=8)
    conn.execute("INSERT INTO stage_lessons (stage_id, text, source, status) VALUES (?, '첫 줄에 결론을 쓴다', 'manual', 'active')", (sid,))
    conn.execute("INSERT INTO stage_actions (stage_id, kind, config, is_active, created_by) VALUES (?, 'email', ?, 1, ?)",
                 (sid, json.dumps({"to": "secret-customer@example.com"}), admin))
    conn.commit()
    g = process_guide.build(conn, tid, member)
    assert g is not None
    s1, s2 = g["steps"]
    assert s1["who"].startswith("비교답변가") and s1["requires_approval"] and s1["lessons"] == ["첫 줄에 결론을 쓴다"]
    assert s1["actions"] == ["메일 보내기"] and "다시 씁니다" in s1["on_fail"] and s1["expected_output"] == "고객에게 보낼 답변 메일"
    assert s2["mode"] == "human" and s2["who"] == "member1" and s2["due_hours"] == 8
    assert [h["seq"] for h in g["my_part"]["human_steps"]] == [2] and g["my_part"]["approval_steps"] == [1]
    assert g["my_part"]["approvers"] or g["my_part"]["approver_fallback"]
    client.post("/login", json={"username": "viewer1", "password": "viewerpass"})
    r = client.get(f"/api/pipeline-templates/{tid}/guide")
    assert r.status_code == 200 and "secret-customer@example.com" not in r.text  # 받는 주소는 안내서에 없다
    assert client.get("/api/pipeline-templates/999999/guide").status_code == 404
    # 비교 실행 중이면 그 단계에 표시
    px.start(conn, admin, tid, sid, "instructions", NEW, 20)
    assert "비교 실행 중" in (process_guide.build(conn, tid, member) or {})["steps"][0]["experiment"]
