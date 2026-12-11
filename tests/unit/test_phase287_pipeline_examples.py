"""파이프라인 품질 5차(2026-12-10) — 예시 업무로 품질 비교, 경험 기억(되풀이된 지적·좋은 예시)."""

from __future__ import annotations

import json
from datetime import datetime
from unittest.mock import patch

import pytest

from hair_platform import (
    db,
    execution_graph,
    job_queue,
    pipeline_example_run,
    pipeline_examples,
    process_learning,
    process_owners,
    review_findings,
)
from hair_platform import pipeline_runtime as pr
from tests.unit.test_phase283_pipeline_quality import BODY, _uid


def _pipeline(conn, human_first=False):
    admin = _uid(conn)
    tid = pr.create_pipeline_template(conn, admin, "비교")
    pr.add_stage(conn, admin, tid, "요구사항", "single", [("업무 요구사항 분석가", "")], instructions="요구사항을 정리하세요.",
                 is_requirements_source=True, requires_human_approval=True)
    w = pr.add_stage(conn, admin, tid, "작성", "single", [("기획서 작성자", "")], instructions="요구사항대로 문서를 완성하세요.",
                     is_primary_deliverable=True)
    pr.add_stage(conn, admin, tid, "검토", "single", [("문서 검토자", "")], instructions="요구사항과 대조해 판정하세요.", gate_ids=["A"],
                 min_gate_pass_ratio=0.5, on_fail_return_stage_id=w, requires_human_approval=True)
    return tid


def _ai(conn, review="## 판정\n승인", body=BODY):
    roles = {r[0]: r[1] for r in conn.execute("SELECT id, role_name FROM agent_pool")}

    def fake(conn_, agent_ids, descriptions, actor_id, **kw):
        out = {"업무 요구사항 분석가": "R1 배경", "기획서 작성자": body, "문서 검토자": review}[roles[agent_ids[-1]]]
        return {"final_output": out, "agents": [{"agent_id": agent_ids[-1], "role_name": roles[agent_ids[-1]], "name": None, "output": out}],
                "gate_scores": {"A": {"score": 0.9, "passed": True}}, "tcr": 90.0, "delegations": []}

    return patch("hair_platform.team_runtime.run", side_effect=fake)


# ---------------------------------------------------------------- 하나를 끝까지 돌린다

def test_an_example_runs_through_human_approvals(client_and_conn):
    _client, conn = client_and_conn
    tid = _pipeline(conn)
    with _ai(conn):
        r = pipeline_example_run.run_one(conn, _uid(conn), tid, "빵집 사업 기획서를 작성해줘")
    assert r["finished"] and r["reworks"] == 0 and r["stopped_at"] is None and r["output"].startswith("# 기획서")
    assert [s["name"] for s in r["stages"]] == ["요구사항", "작성", "검토"]


def test_a_result_that_fails_review_is_not_waved_through(client_and_conn):
    _client, conn = client_and_conn
    tid = _pipeline(conn)
    with _ai(conn, review="## 판정\n보완 요청 — 다시"):
        r = pipeline_example_run.run_one(conn, _uid(conn), tid, "빵집 사업 기획서를 작성해줘")
    assert not r["finished"] and r["stopped_at"] == "검토" and r["reworks"] == 1
    assert r["output"].startswith("# 기획서") and "review_verdict" in r["stages"][-1]["why"] and r["stages"][0]["why"] is None
    with patch.object(execution_graph, "continue_pipeline_graph_job", side_effect=RuntimeError("down")):
        r = pipeline_example_run.run_one(conn, _uid(conn), tid, "빵집 사업 기획서를 작성해줘")
    assert not r["finished"] and "down" in r["error"]


def test_the_separate_process_reads_a_copy_and_writes_results(tmp_path, client_and_conn):
    _client, conn = client_and_conn
    tid = _pipeline(conn)
    copy = db.sqlite3.connect(tmp_path / "copy.db")
    conn.backup(copy)
    copy.close()
    spec = {"db": str(tmp_path / "copy.db"), "results": str(tmp_path / "r.jsonl"), "template_id": tid, "actor_id": _uid(conn),
            "examples": [{"id": 7, "request": "빵집 사업 기획서를 작성해줘"}]}
    (tmp_path / "spec.json").write_text(json.dumps(spec))
    before = conn.execute("SELECT COUNT(*) FROM pipeline_runs").fetchone()[0]
    from hair_platform import llm_usage
    with _ai(conn), patch.object(job_queue, "enqueue", job_queue.enqueue), patch.object(job_queue, "configure_runtime"):
        assert pipeline_example_run.main(str(tmp_path / "spec.json")) == 0
    llm_usage.configure(None)
    line = json.loads((tmp_path / "r.jsonl").read_text())
    assert line["example_id"] == 7 and line["finished"]
    assert conn.execute("SELECT COUNT(*) FROM pipeline_runs").fetchone()[0] == before  # 원래 DB에는 아무것도 남지 않는다


# ---------------------------------------------------------------- 점수

@pytest.mark.parametrize("result, words, expected", [
    ({"finished": True, "output": "매출 1,200 원 **A**", "reworks": 0}, ["1200원", "a"], 100),
    ({"finished": True, "output": "매출", "reworks": 0}, ["없는 말"], 70),
    ({"finished": True, "output": "x", "reworks": 2, "problems": ["빈칸"]}, ["x"], 70),
    ({"finished": False, "output": "x", "reworks": 0}, ["x"], 45),  # 끝까지 못 갔어도 쓴 원고는 본다
    ({"finished": False, "output": "", "reworks": 0}, ["x"], 0),
    ({"finished": True, "output": "x", "reworks": 1}, [], 89),   # 정해 둔 말이 없으면 나머지 70점으로 환산
])
def test_scores(result, words, expected):
    assert pipeline_examples.score(result, words)["score"] == expected


# ---------------------------------------------------------------- 묶음 실행과 비교

class _Done:
    pid = 0

    def poll(self):
        return 0


def _launch(lines, log_text=""):
    def fake(spec, log):
        data = json.loads(spec.read_text())
        open(data["results"], "w").write("".join(json.dumps({"example_id": e["id"], **r}) + "\n" for e, r in zip(data["examples"], lines, strict=False)))
        log.write_text(log_text)
        assert db.sqlite3.connect(data["db"]).execute("SELECT COUNT(*) FROM pipeline_templates").fetchone()[0] > 0  # 사본
        return _Done()
    return patch.object(pipeline_examples, "_launch", side_effect=fake)


def _batch(conn, tid, lines, log_text=""):
    with patch.object(job_queue, "enqueue", return_value=None):
        b = pipeline_examples.start(conn, _uid(conn), tid)
    with _launch(lines, log_text):
        pipeline_examples.run_batch_job(conn, b)
    return b


GOOD = {"finished": True, "output": BODY, "reworks": 0, "problems": [], "minutes": 3.0}


def test_scores_are_compared_and_the_cause_is_named(client_and_conn):
    _client, conn = client_and_conn
    tid = _pipeline(conn)
    pipeline_examples.add(conn, _uid(conn), tid, "빵집 사업 기획서를 작성해줘", ["시장 분석", " 시장 분석", ""])
    s = pipeline_examples.summary(conn, tid)
    assert s["batch"] is None and s["examples"][0]["must_include"] == ["시장 분석"] and "last" not in s["examples"][0]
    _batch(conn, tid, [GOOD])
    s = pipeline_examples.summary(conn, tid)
    assert s["batch"]["status"] == "done" and s["examples"][0]["last"]["score"] == 100 and s["changed_since"] == []

    conn.execute("UPDATE agent_pool SET goal = '새 목표' WHERE role_name = '기획서 작성자'")
    assert pipeline_examples.summary(conn, tid)["changed_since"] == ["에이전트"]
    _batch(conn, tid, [{**GOOD, "finished": False, "stopped_at": "검토"}])
    e = pipeline_examples.summary(conn, tid)["examples"][0]
    assert e["last"]["score"] == 45 and e["last"]["stopped_at"] == "검토"
    assert e["previous"]["verdict"] == "worse" and e["previous"]["changed"] == ["에이전트"] and e["previous"]["score"] == 100
    conn.execute("UPDATE pipeline_templates SET owner_id = ? WHERE id = ?", (_uid(conn), tid))
    conn.commit()
    process_owners.clear_cache()
    assert any("예시 업무 1건의 점수가" in t for i in process_owners.inbox_items(conn, _uid(conn)) for t in i["signals"])


@pytest.mark.parametrize("sql, changed", [
    ("UPDATE pipeline_stages SET instructions = '바꿈' WHERE pipeline_template_id = {t}", "단계 설정"),
    ("UPDATE pipeline_stages SET llm_model = 'x' WHERE pipeline_template_id = {t}", "모델"),
    ("UPDATE agent_pool SET llm_model = 'x' WHERE role_name = '기획서 작성자'", "모델"),
    ("UPDATE pipeline_stage_agents SET role_name = 'PM' WHERE stage_id IN (SELECT id FROM pipeline_stages WHERE pipeline_template_id = {t} AND name = '작성')", "단계 설정"),
    ("INSERT INTO stage_lessons (stage_id, text, source, status) SELECT id, 'x', 'manual', 'active' FROM pipeline_stages WHERE pipeline_template_id = {t} LIMIT 1", "배운 점·예시"),
    ("UPDATE agent_pool SET goal = 'x' WHERE role_name = '채용 담당자'", None),  # 이 파이프라인과 상관없는 에이전트
])
def test_what_changed(client_and_conn, sql, changed):
    _client, conn = client_and_conn
    tid = _pipeline(conn)
    before = pipeline_examples.fingerprint(conn, tid)
    conn.execute(sql.format(t=tid))
    found = pipeline_examples._changed(before, pipeline_examples.fingerprint(conn, tid))
    assert (changed in found) if changed else found == []


def test_the_same_settings_are_neither_better_nor_worse(client_and_conn):
    """실제로 돌려 보니 같은 설정에서도 0점과 92점이 나왔다 — 나아진 것이 아니다."""
    _client, conn = client_and_conn
    tid = _pipeline(conn)
    pipeline_examples.add(conn, _uid(conn), tid, "빵집 사업 기획서를 작성해줘")
    _batch(conn, tid, [GOOD])
    _batch(conn, tid, [{**GOOD, "finished": False}])
    p = pipeline_examples.summary(conn, tid)["examples"][0]["previous"]
    assert p["verdict"] == "varies" and p["changed"] == [] and pipeline_examples.worse_count(conn, tid) == 0


def test_a_crash_is_reported(client_and_conn):
    _client, conn = client_and_conn
    tid = _pipeline(conn)
    pipeline_examples.add(conn, _uid(conn), tid, "빵집 사업 기획서를 작성해줘")
    _batch(conn, tid, [], "Traceback\nRuntimeError: 모델 없음")
    b = pipeline_examples.summary(conn, tid)["batch"]
    assert b["status"] == "failed" and b["error"] == "RuntimeError: 모델 없음"


def test_starting_and_stopping(client_and_conn):
    _client, conn = client_and_conn
    tid, admin = _pipeline(conn), _uid(conn)
    with pytest.raises(ValueError, match="예시 업무가 없습니다"):
        pipeline_examples.start(conn, admin, tid)
    pipeline_examples.add(conn, admin, tid, "빵집 사업 기획서를 작성해줘")
    with pytest.raises(ValueError, match="이미 있습니다"):
        pipeline_examples.add(conn, admin, tid, "빵집 사업 기획서를 작성해줘")
    with patch.object(job_queue, "enqueue", return_value=None):
        b = pipeline_examples.start(conn, admin, tid)
        with pytest.raises(ValueError, match="이미 돌리는 중"):
            pipeline_examples.start(conn, admin, tid)
    assert pipeline_examples.stop(conn, admin, tid) and not pipeline_examples.stop(conn, admin, tid)
    pipeline_examples.run_batch_job(conn, b)  # 멈춘 묶음은 돌리지 않는다
    assert pipeline_examples.summary(conn, tid)["batch"]["status"] == "stopped"


def test_stopping_kills_the_process(client_and_conn):
    _client, conn = client_and_conn
    tid, admin = _pipeline(conn), _uid(conn)
    pipeline_examples.add(conn, admin, tid, "빵집 사업 기획서를 작성해줘")
    with patch.object(job_queue, "enqueue", return_value=None):
        b = pipeline_examples.start(conn, admin, tid)

    class Busy(_Done):
        def poll(self):
            pipeline_examples.stop(conn, admin, tid)

    with patch.object(pipeline_examples, "_launch", return_value=Busy()), patch.object(pipeline_examples, "_kill") as kill:
        pipeline_examples.run_batch_job(conn, b)
    assert kill.called


def test_an_interrupted_batch_does_not_block_the_next(client_and_conn):
    _client, conn = client_and_conn
    tid = _pipeline(conn)
    pipeline_examples.add(conn, _uid(conn), tid, "빵집 사업 기획서를 작성해줘")
    job = conn.execute("INSERT INTO background_jobs (kind, args, kwargs, status) VALUES ('pipeline.examples', '[]', '{}', 'interrupted')").lastrowid
    conn.execute("INSERT INTO pipeline_example_batches (template_id, requested_by, background_job_id, fingerprint) VALUES (?, 1, ?, '{}')", (tid, job))
    assert pipeline_examples.summary(conn, tid)["batch"]["status"] == "interrupted"
    with patch.object(job_queue, "enqueue", return_value=None):
        assert pipeline_examples.start(conn, _uid(conn), tid)


def test_at_night_only_changed_pipelines_run(client_and_conn):
    _client, conn = client_and_conn
    tid = _pipeline(conn)
    pipeline_examples.add(conn, _uid(conn), tid, "빵집 사업 기획서를 작성해줘")
    night, noon = datetime(2026, 12, 11, 2, 0), datetime(2026, 12, 11, 12, 0)
    with patch.object(job_queue, "enqueue", return_value=None):
        assert pipeline_examples.run_due(conn, night) is None  # 기본은 꺼져 있다
        pipeline_examples.set_auto(conn, _uid(conn), tid, True)
        assert pipeline_examples.run_due(conn, noon) is None
        assert pipeline_examples.run_due(conn, night)
        conn.execute("UPDATE pipeline_example_batches SET status = 'done'")
        assert pipeline_examples.run_due(conn, night) is None  # 바뀐 것이 없다
        conn.execute("UPDATE pipeline_stages SET instructions = '바꿨습니다 — 다르게 하세요' WHERE pipeline_template_id = ? AND name = '작성'", (tid,))
        conn.execute("INSERT INTO pipeline_runs (pipeline_template_id, task_id, actor_id, status) SELECT ?, id, ?, 'running' FROM tasks LIMIT 1", (tid, _uid(conn)))
        if conn.execute("SELECT 1 FROM pipeline_runs WHERE status = 'running'").fetchone():
            assert pipeline_examples.run_due(conn, night) is None  # 업무가 도는 중
            conn.execute("UPDATE pipeline_runs SET status = 'failed'")
        assert pipeline_examples.run_due(conn, night)


def test_default_pipelines_come_with_an_example_once(client_and_conn):
    _client, conn = client_and_conn
    names = {r[0] for r in conn.execute("SELECT t.name FROM pipeline_examples e JOIN pipeline_templates t ON t.id = e.template_id")}
    assert names == set(pipeline_examples.DEFAULTS) and len(names) == 8
    conn.execute("DELETE FROM pipeline_examples")
    db.init_schema(conn)
    assert conn.execute("SELECT COUNT(*) FROM pipeline_examples").fetchone()[0] == 0  # 지운 것을 다시 넣지 않는다


def test_screens_and_permissions(client_and_conn):
    client, conn = client_and_conn
    tid = _pipeline(conn)

    def login(name):
        token = client.post("/login", json={"username": name + "1", "password": name + "pass"}).json()["token"]
        client.headers["Authorization"] = "Bearer " + token

    url = f"/api/pipeline-templates/{tid}"
    for name in ("member", "viewer"):
        login(name)
        assert client.post(url + "/examples", json={"request": "x" * 20}).status_code == 403
        assert client.post(url + "/examples/run").status_code == 403 and client.post(url + "/examples/stop").status_code == 403
        assert client.put(url + "/examples/auto", json={"on": True}).status_code == 403
        assert client.delete("/api/pipeline-examples/1").status_code == 403
    login("manager")
    assert client.post(url + "/examples", json={"request": "짧다"}).status_code == 400
    eid = client.post(url + "/examples", json={"request": "빵집 사업 기획서를 작성해줘", "must_include": ["빵집"]}).json()["id"]
    with patch.object(job_queue, "enqueue", return_value=None):
        assert client.post(url + "/examples/run").status_code == 202
    assert client.post(url + "/examples/run").status_code == 409
    got = client.get(url).json()["examples"]
    assert got["examples"][0]["id"] == eid and got["batch"]["status"] == "running"
    assert client.post(url + "/examples/stop").json() == {"stopped": True}
    assert client.put(url + "/examples/auto", json={"on": True}).json() == {"auto": True} and client.get(url).json()["examples"]["auto"]
    assert client.delete(f"/api/pipeline-examples/{eid}").status_code == 200 and client.delete(f"/api/pipeline-examples/{eid}").status_code == 404
    assert client.post("/api/pipeline-templates/999999/examples", json={"request": "x" * 20}).status_code == 404
    pr.delete_pipeline_template(conn, _uid(conn), tid)
    assert conn.execute("SELECT COUNT(*) FROM pipeline_example_batches WHERE template_id = ?", (tid,)).fetchone()[0] == 0


# ---------------------------------------------------------------- 경험 기억

def _reviewed(conn, tid, problem, severity="중요"):
    b = conn.execute("INSERT INTO briefs (submitted_by, raw_text) VALUES (?, 'x')", (_uid(conn),)).lastrowid
    task = conn.execute("INSERT INTO tasks (brief_id, role_name) VALUES (?, 'x')", (b,)).lastrowid
    run = pr.start_pipeline_run(conn, _uid(conn), tid, task)
    ids = {r["name"]: r["id"] for r in conn.execute("SELECT id, name FROM pipeline_stages WHERE pipeline_template_id = ?", (tid,))}
    scores = {"review_findings": review_findings.gate([{"id": "F1", "severity": severity, "where": "재무", "problem": problem, "fix": "식을 적는다", "status": "open"}])}
    conn.execute("INSERT INTO pipeline_run_stages (pipeline_run_id, stage_id, attempt, status, output, gate_scores) VALUES (?, ?, 1, 'failed_retrying', 'x', ?)",
                 (run, ids["검토"], json.dumps(scores)))
    conn.commit()
    return run, ids


def test_findings_that_keep_coming_back_become_lesson_candidates(client_and_conn):
    _client, conn = client_and_conn
    tid = _pipeline(conn)
    _run, ids = _reviewed(conn, tid, "손익 계산식이 빠져 있다")
    _reviewed(conn, tid, "문장이 조금 길다", severity="경미")
    _reviewed(conn, tid, "문장이 조금 길다", severity="경미")
    assert process_learning.list_lessons(conn, tid)["candidates"] == []  # 한 번뿐이거나 경미한 것은 올리지 않는다
    _reviewed(conn, tid, "손익 계산식이 빠져 있어 확인이 안 된다")
    found = process_learning.list_lessons(conn, tid)["candidates"]
    assert len(found) == 1 and found[0]["stage_id"] == ids["작성"]  # 고칠 사람(작성 단계)에게
    assert "손익 계산식이 빠져 있다 → 식을 적는다" in found[0]["text"] and found[0]["evidence"]["runs"] == 2
    process_learning.set_lesson_status(conn, _uid(conn), found[0]["id"], "dismissed")
    assert process_learning.list_lessons(conn, tid)["candidates"] == []  # 무시한 것은 다시 올리지 않는다


def test_accepted_writing_becomes_an_example_candidate(client_and_conn):
    """작성 단계는 사람 승인이 없어 좋은 예시가 하나도 나오지 않았다."""
    _client, conn = client_and_conn
    tid = _pipeline(conn)
    with _ai(conn):
        pipeline_example_run.run_one(conn, _uid(conn), tid, "빵집 사업 기획서를 작성해줘")
    process_learning.refresh_example_candidates(conn, tid)
    names = {r[0] for r in conn.execute("SELECT s.name FROM stage_examples e JOIN pipeline_stages s ON s.id = e.stage_id WHERE s.pipeline_template_id = ?", (tid,))}
    assert "작성" in names
