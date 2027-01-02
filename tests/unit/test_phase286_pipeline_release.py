"""파이프라인 품질 4차(2026-12-10) — 틀, 설계 점검, 시운전에 합격해야 켜기(관리자 예외)."""

from __future__ import annotations

import json

import pytest

from hair_platform import db, job_queue, pipeline_design, pipeline_drafting, pipeline_frames, pipeline_release, schema_versions
from hair_platform import pipeline_runtime as pr
from tests.unit.test_phase283_pipeline_quality import BODY, _uid


@pytest.fixture
def web(client_and_conn, monkeypatch):
    client, conn = client_and_conn
    monkeypatch.setattr(job_queue, "enqueue", lambda *a, **k: None)

    def login(name):
        token = client.post("/login", json={"username": name + "1", "password": name + "pass"}).json()["token"]
        client.headers["Authorization"] = "Bearer " + token

    login("admin")
    return client, conn, login


def _codes(conn, tid):
    return {(p["level"], p["code"]) for p in pipeline_design.check(conn, tid)}


def _stage(conn, tid, name, role="기획서 작성자", text="요구사항대로 문서를 완성하세요.", **kw):
    return pr.add_stage(conn, _uid(conn), tid, name, "single", [(role, "")], instructions=text, **kw)


# ---------------------------------------------------------------- 설계 점검

def test_the_built_in_pipelines_have_no_design_problems(client_and_conn):
    _client, conn = client_and_conn
    for (tid, name) in conn.execute("SELECT id, name FROM pipeline_templates").fetchall():
        assert pipeline_design.check(conn, tid) == [], name


def test_problems_are_found_and_fixable_ones_are_fixed(client_and_conn):
    _client, conn = client_and_conn
    tid = pr.create_pipeline_template(conn, _uid(conn), "점검")
    assert _codes(conn, tid) == {("block", "no_stages")}
    _stage(conn, tid, "작성")
    _stage(conn, tid, "검토", role="문서 검토자", text="문서를 검토하고 승인/보완 요청으로 판정하세요.")
    assert _codes(conn, tid) == {("block", "no_final"), ("block", "no_human")}
    done = pipeline_design.fix(conn, _uid(conn), tid)
    assert len(done) == 4 and pipeline_design.check(conn, tid) == []
    rows = conn.execute("SELECT * FROM pipeline_stages WHERE pipeline_template_id = ? ORDER BY seq_order", (tid,)).fetchall()
    assert rows[0]["is_primary_deliverable"] == 1 and rows[1]["on_fail_return_stage_id"] == rows[0]["id"]
    assert rows[1]["checks_requirements_traceability"] == 1 and rows[1]["requires_human_approval"] == 1
    assert pipeline_design.fix(conn, _uid(conn), tid) == []


def test_what_a_person_must_decide_is_not_changed(client_and_conn):
    _client, conn = client_and_conn
    tid = pr.create_pipeline_template(conn, _uid(conn), "점검")
    w = _stage(conn, tid, "작성", role="없는 역할", text="쓰기", is_primary_deliverable=True)
    _stage(conn, tid, "검토", text="고친 최종본을 작성하고 판정하세요.", on_fail_return_stage_id=w, requires_human_approval=True,
           checks_requirements_traceability=True)
    conn.execute("UPDATE pipeline_stages SET required_tools = ? WHERE id = ?", (json.dumps(["없는 도구"]), w))
    assert _codes(conn, tid) == {("block", "unknown_role"), ("block", "no_instructions"), ("block", "unknown_tool"), ("warn", "review_rewrites")}
    pipeline_design.fix(conn, _uid(conn), tid)
    assert conn.execute("SELECT instructions FROM pipeline_stages WHERE id = ?", (w,)).fetchone()[0] == "쓰기"


def test_conflicting_formats_and_self_review_are_warned(client_and_conn):
    _client, conn = client_and_conn
    tid = pr.create_pipeline_template(conn, _uid(conn), "점검")
    conn.execute("UPDATE agent_pool SET expected_output = '완전한 HTML 슬라이드로 작성하세요' WHERE role_name = '기획서 작성자'")
    w = _stage(conn, tid, "작성", is_primary_deliverable=True)
    _stage(conn, tid, "검토", text="요구사항과 대조해 판정하세요.", on_fail_return_stage_id=w, requires_human_approval=True,
           checks_requirements_traceability=True)
    assert _codes(conn, tid) == {("warn", "format_conflict"), ("warn", "self_review")}


# ---------------------------------------------------------------- 틀

@pytest.mark.parametrize("frame", list(pipeline_frames.FRAMES))
def test_frames_make_pipelines_without_problems(client_and_conn, frame):
    _client, conn = client_and_conn
    out = pipeline_drafting.draft(conn, "출장 메모로 출장 보고서를 작성하는 업무", frame=frame)
    assert out["source"] == "frame" and not any(s["missing_roles"] for s in out["draft"]["stages"])
    tid = pipeline_drafting.create_from_draft(conn, _uid(conn), out["draft"])
    assert pipeline_design.check(conn, tid) == []
    rows = conn.execute("SELECT * FROM pipeline_stages WHERE pipeline_template_id = ? ORDER BY seq_order", (tid,)).fetchall()
    assert rows[0]["is_requirements_source"] == 1 and rows[0]["requires_human_approval"] == 1 and rows[-1]["requires_human_approval"] == 1
    review = next(r for r in rows if r["on_fail_return_stage_id"])
    assert json.loads(review["gate_ids"]) == ["A", "requirements_traceability"] and review["min_gate_pass_ratio"] == 1.0
    made = next(r for r in rows if r["id"] == review["on_fail_return_stage_id"])
    assert made["is_primary_deliverable"] == 1
    if frame == "code":
        assert json.loads(made["gate_ids"]) == ["deliverable_runnable"] and made["output_content_type"] == "code"


def test_unknown_frame(client_and_conn):
    _client, conn = client_and_conn
    with pytest.raises(ValueError, match="unknown_frame"):
        pipeline_drafting.draft(conn, "출장 보고서를 작성하는 업무", frame="x")


# ---------------------------------------------------------------- 시운전에 합격해야 켠다

def _new(web):
    client, conn, _login = web
    d = client.post("/api/pipeline-templates/draft", json={"description": "출장 메모로 출장 보고서를 작성하는 업무", "frame": "document"}).json()["draft"]
    return client.post("/api/pipeline-templates/from-draft", json=d).json()["id"]


def _finish(conn, run, content=BODY):
    """시운전이 끝까지 간 것처럼."""
    r = conn.execute("SELECT * FROM pipeline_runs WHERE id = ?", (run,)).fetchone()
    stage = conn.execute("SELECT id FROM pipeline_stages WHERE pipeline_template_id = ? AND is_primary_deliverable = 1 ORDER BY seq_order DESC",
                         (r["pipeline_template_id"],)).fetchone()[0]
    d = conn.execute("INSERT INTO deliverables (task_id, author_type, author_id, content, content_type, status) VALUES (?, 'agent', 1, ?, 'markdown', "
                     "'approved')", (r["task_id"], content)).lastrowid
    conn.execute("INSERT INTO pipeline_run_stages (pipeline_run_id, stage_id, attempt, status, output, deliverable_id) VALUES (?, ?, 1, 'passed', ?, ?)",
                 (run, stage, content, d))
    conn.execute("UPDATE pipeline_runs SET status = 'completed', finished_at = datetime('now') WHERE id = ?", (run,))
    conn.commit()


def test_a_new_pipeline_opens_only_after_a_passing_trial(web):
    client, conn, _login = web
    tid = _new(web)
    url = f"/api/pipeline-templates/{tid}"
    got = client.get(url).json()
    assert got["is_active"] is False and got["release"]["draft"] and got["release"]["trial"]["state"] == "none"
    assert tid not in [t["id"] for t in client.get("/api/pipeline-templates/runnable").json()]
    assert next(t for t in client.get("/api/pipeline-templates").json() if t["id"] == tid)["is_draft"] is True
    r = client.patch(url + "/active", json={"is_active": True})
    assert r.status_code == 409 and "시운전에 합격해야" in r.json()["detail"]

    assert client.post(url + "/trial", json={"request": "짧다"}).status_code == 409
    r = client.post(url + "/trial", json={"request": "부산 출장 메모로 출장 보고서를 써 줘"})
    assert r.status_code == 202 and r.json()["state"] == "running", r.text
    run = r.json()["run_id"]
    assert client.post(url + "/trial", json={"request": "부산 출장 메모로 출장 보고서를 써 줘"}).status_code == 409  # 이미 도는 중
    assert client.patch(url + "/active", json={"is_active": True}).status_code == 409
    _finish(conn, run)
    assert client.get(url).json()["release"]["trial"]["state"] == "passed"
    assert client.patch(url + "/active", json={"is_active": True}).status_code == 200
    got = client.get(url).json()
    assert got["is_active"] and not got["release"]["draft"]
    # 한 번 켠 것은 시운전 없이 껐다 켠다
    assert client.patch(url + "/active", json={"is_active": False}).status_code == 200
    assert client.patch(url + "/active", json={"is_active": True}).status_code == 200
    assert client.post(url + "/trial", json={"request": "부산 출장 메모로 출장 보고서를 써 줘"}).status_code == 409


def test_a_bad_result_or_a_later_change_needs_another_trial(web):
    client, conn, _login = web
    tid = _new(web)
    url = f"/api/pipeline-templates/{tid}"
    run = client.post(url + "/trial", json={"request": "부산 출장 메모로 출장 보고서를 써 줘"}).json()["run_id"]
    _finish(conn, run, "# 보고서\n\n## 배경 — 미작성\n\n내용")
    t = client.get(url).json()["release"]["trial"]
    assert t["state"] == "failed" and "쓰지 않은 부분" in t["problems"][0]
    run = client.post(url + "/trial", json={"request": "부산 출장 메모로 출장 보고서를 써 줘"}).json()["run_id"]
    _finish(conn, run)
    assert client.get(url).json()["release"]["trial"]["state"] == "passed"
    stage = conn.execute("SELECT id FROM pipeline_stages WHERE pipeline_template_id = ?", (tid,)).fetchone()[0]
    pr.update_stage(conn, _uid(conn), stage, instructions="지시를 바꿨습니다 — 다르게 하세요.")
    assert client.get(url).json()["release"]["trial"]["state"] == "stale"
    assert client.patch(url + "/active", json={"is_active": True}).status_code == 409
    conn.execute("UPDATE pipeline_runs SET status = 'failed' WHERE id = ?", (run,))
    assert client.get(url).json()["release"]["trial"]["state"] == "failed"


def test_changing_the_agent_also_needs_another_trial(web):
    client, conn, _login = web
    tid = _new(web)
    run = client.post(f"/api/pipeline-templates/{tid}/trial", json={"request": "부산 출장 메모로 출장 보고서를 써 줘"}).json()["run_id"]
    _finish(conn, run)
    conn.execute("UPDATE pipeline_stage_agents SET role_name = 'PM' WHERE stage_id IN (SELECT id FROM pipeline_stages WHERE "
                 "pipeline_template_id = ? AND seq_order = 3)", (tid,))
    assert pipeline_release.trial(conn, tid)["state"] == "stale"


def test_only_an_admin_may_open_it_without_a_trial(web):
    client, conn, login = web
    login("manager")
    tid = _new(web)
    url = f"/api/pipeline-templates/{tid}/active"
    assert client.patch(url, json={"is_active": True, "exception_reason": "급해서"}).status_code == 403
    login("admin")
    assert client.patch(url, json={"is_active": True, "exception_reason": "  "}).status_code == 409
    assert client.patch(url, json={"is_active": True, "exception_reason": "이미 다른 곳에서 검증함"}).status_code == 200
    row = conn.execute("SELECT * FROM audit_log WHERE action = 'pipeline_released_by_exception'").fetchone()
    assert row["subject_id"] == tid and "이미 다른 곳에서 검증함" in str(dict(row))
    empty = client.post("/api/pipeline-templates", json={"name": "빈 것"}).json()["id"]
    assert client.patch(f"/api/pipeline-templates/{empty}/active", json={"is_active": True, "exception_reason": "그냥"}).status_code == 409


def test_exception_does_not_bypass_blocking_design_problems(web):
    """11장 line 37: "설계 점검에 ⛔ 문제가 남아 있으면 이 예외 버튼도 쓸 수 없습니다" — admin
    예외(exception_reason)는 시운전만 건너뛰어야지, ⛔(block) 설계 문제까지 건너뛰면 안 된다."""
    client, conn, login = web
    tid = client.post("/api/pipeline-templates", json={"name": "점검 예외 테스트"}).json()["id"]
    _stage(conn, tid, "작성")
    assert _codes(conn, tid) == {("block", "no_final"), ("block", "no_human")}
    url = f"/api/pipeline-templates/{tid}/active"
    r = client.patch(url, json={"is_active": True, "exception_reason": "급해서 그냥 켠다"})
    assert r.status_code == 409, r.json()
    assert pipeline_release.is_draft(conn, tid)


def test_design_problems_block_the_trial(web):
    client, conn, login = web
    tid = client.post("/api/pipeline-templates", json={"name": "직접 만든 것"}).json()["id"]
    url = f"/api/pipeline-templates/{tid}"
    r = client.post(url + "/trial", json={"request": "부산 출장 메모로 출장 보고서를 써 줘"})
    assert r.status_code == 409 and "단계가 없습니다" in r.json()["detail"]
    _stage(conn, tid, "작성")
    r = client.post(url + "/design-fix").json()
    assert len(r["fixed"]) == 2 and r["release"]["design"][0]["code"] == "no_review"
    assert client.post(url + "/trial", json={"request": "부산 출장 메모로 출장 보고서를 써 줘"}).status_code == 202
    assert client.post("/api/pipeline-templates/999999/trial", json={"request": "x" * 20}).status_code == 404
    assert client.post("/api/pipeline-templates/999999/design-fix").status_code == 404
    for name in ("member", "viewer"):
        login(name)
        assert client.post(url + "/trial", json={"request": "x" * 20}).status_code == 403
        assert client.post(url + "/design-fix").status_code == 403
        assert client.get("/api/pipeline-templates/frames").status_code == 403


def test_imported_pipelines_start_as_drafts(web):
    client, conn, _login = web
    builtin = conn.execute("SELECT id FROM pipeline_templates WHERE name = '실적 보고 파이프라인'").fetchone()[0]
    data = client.get(f"/api/pipeline-templates/{builtin}/export").json()
    new = client.post("/api/pipeline-templates/import", json=data).json()["template_id"]
    assert pipeline_release.is_draft(conn, new) and not pipeline_release.is_draft(conn, builtin)


def test_pipelines_from_before_stay_usable():
    conn = db.get_connection(":memory:")
    db.init_schema(conn)
    assert schema_versions.latest_version() >= 16
    assert conn.execute("SELECT COUNT(*) FROM pipeline_templates WHERE is_active = 0 OR release_state IS NOT NULL").fetchone()[0] == 0
    schema_versions._v16_pipeline_release(conn)  # 다시 불러도 괜찮다
