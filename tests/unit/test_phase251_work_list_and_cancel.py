"""작업 목록·작업 중 표시·중단(2026-12-06, 사용자 요청 — "어떤 작업이 진행 중인지(큐에 남아 있는지) 알 수 없다, 작업 목록을
보여 주거나 작업 중단 기능").

- 모델 호출 대기열(`llm_gate`)이 호출마다 이름·작업·시작한 사람·차례를 남기고 `GET /api/work`로 보인다
- 기다리는 호출은 중단하면 바로 빠지고(`WorkCancelled`), 그 작업의 다음 호출도 막힌다
- 큐에 남은 작업은 중단하면 실행되지 않는다(`cancelled`), 실행 중인 파이프라인은 기존 "실행 중단 요청"을 쓴다
- 같은 사람이 모델을 바로 부르는 화면 요청을 겹쳐 보내면 409
- admin·manager는 모두, 그 밖의 사람은 자기 것만 본다·멈춘다
"""

from __future__ import annotations

import threading
import time

import pytest

from hair_platform import job_queue, llm_gate, work


def _login(client, username, password):
    token = client.post("/login", json={"username": username, "password": password}).json()["token"]
    client.headers["Authorization"] = "Bearer " + token


def _uid(conn, name):
    return conn.execute("SELECT id FROM users WHERE username = ?", (name,)).fetchone()[0]


@pytest.fixture
def one_slot(monkeypatch):
    monkeypatch.setitem(llm_gate._LIMITS, ("ollama", "m-work"), 1)
    yield


def _hold_slot(label, user_id=None, job_id=None, started=None, release=None, errors=None):
    def run():
        try:
            with work.context(label, user_id=user_id, job_id=job_id, kind="job"), llm_gate.slot("ollama", "m-work"):
                if started:
                    started.set()
                if release:
                    release.wait(5)
        except work.WorkCancelled as exc:
            if errors is not None:
                errors.append(str(exc))
    t = threading.Thread(target=run, daemon=True)
    t.start()
    return t


def _wait_for(pred, timeout=5.0):
    end = time.time() + timeout
    while time.time() < end:
        if pred():
            return True
        time.sleep(0.02)
    return False


def test_model_calls_are_listed_with_label_state_and_position(one_slot):
    started, release = threading.Event(), threading.Event()
    t1 = _hold_slot("모델 성능 테스트", started=started, release=release)
    assert started.wait(5)
    t2 = _hold_slot("파이프라인 실행 #19", job_id=9019, release=release)
    assert _wait_for(lambda: any(c["label"] == "파이프라인 실행 #19" for c in work.calls()))
    calls = [c for c in work.calls() if c["model"] == "m-work"]
    assert [(c["label"], c["state"], c["position"]) for c in calls] == [
        ("모델 성능 테스트", "running", None), ("파이프라인 실행 #19", "waiting", 1)]
    release.set()
    t1.join(5)
    t2.join(5)
    assert not [c for c in work.calls() if c["model"] == "m-work"]


def test_cancelling_a_waiting_call_frees_it_immediately(one_slot):
    started, release = threading.Event(), threading.Event()
    errors: list[str] = []
    holder = _hold_slot("앞 작업", started=started, release=release)
    assert started.wait(5)
    waiter = _hold_slot("기다리는 작업", job_id=9020, errors=errors)
    assert _wait_for(lambda: any(c["job_id"] == 9020 for c in work.calls()))
    call_id = next(c["id"] for c in work.calls() if c["job_id"] == 9020)
    assert work.cancel_call(call_id)["state"] == "waiting"
    waiter.join(10)
    assert errors == ["작업 목록에서 중단했습니다"]
    assert not any(c["job_id"] == 9020 for c in work.calls())
    with work.context("기다리는 작업", job_id=9020), pytest.raises(work.WorkCancelled):  # 그 작업의 다음 호출도 막힌다
        with llm_gate.slot("ollama", "m-work"):
            pass
    work.forget_job(9020)
    release.set()
    holder.join(5)


def test_work_api_lists_and_cancels_queued_jobs(client_and_conn, monkeypatch):
    client, conn = client_and_conn
    monkeypatch.setenv("HAIR_WORKER_MODE", "external")  # 기록만 — 큐에 남아 있다
    _login(client, "member1", "memberpass")
    mine = job_queue.enqueue(conn, "agent.test_run", 1)
    conn.execute("UPDATE background_jobs SET requested_by = ? WHERE id = ?", (_uid(conn, "member1"), mine))
    other = job_queue.enqueue(conn, "agent.test_run", 2)
    conn.execute("UPDATE background_jobs SET requested_by = ? WHERE id = ?", (_uid(conn, "admin1"), other))
    conn.commit()
    listed = {j["id"]: j for j in client.get("/api/work").json()["jobs"]}
    assert mine in listed and other not in listed  # 구성원은 자기 것만
    assert listed[mine]["label"] == "에이전트 테스트 #1" and listed[mine]["status"] == "queued"
    assert client.post(f"/api/work/jobs/{other}/cancel").status_code == 403
    assert client.post(f"/api/work/jobs/{mine}/cancel").status_code == 200
    assert conn.execute("SELECT status FROM background_jobs WHERE id = ?", (mine,)).fetchone()[0] == "cancelled"
    assert job_queue.run_job(conn, mine, "test-worker") != "done"  # 큐에서 빠져 실행되지 않는다
    _login(client, "manager1", "managerpass")
    assert other in {j["id"] for j in client.get("/api/work").json()["jobs"]}  # 매니저는 모두


def test_agent_test_run_job_shows_the_agent_name(client_and_conn, monkeypatch):
    """사용자 보고(2026-12-23, "모든 에이전트가 '에이전트 테스트 #'으로 표시되어 어떤 에이전트인지 알지 못함")
    — 제목에 에이전트 이름이 붙어야 한다(`label`은 그대로 번호를 보여 주고, 화면은 `title`을 우선한다)."""
    client, conn = client_and_conn
    monkeypatch.setenv("HAIR_WORKER_MODE", "external")
    agent = conn.execute("INSERT INTO agent_pool (role_name, name, skill_tags, status) VALUES ('보안점검관', '보안이', '[]', 'active')").lastrowid
    run_id = conn.execute("INSERT INTO agent_test_runs (agent_id, requested_by) VALUES (?, ?)", (agent, _uid(conn, "admin1"))).lastrowid
    job_id = job_queue.enqueue(conn, "agent.test_run", run_id)
    conn.commit()
    _login(client, "admin1", "adminpass")
    listed = {j["id"]: j for j in client.get("/api/work").json()["jobs"]}
    assert listed[job_id]["title"] == "보안이"
    assert listed[job_id]["label"] == f"에이전트 테스트 #{run_id}"  # 번호는 그대로 보조 정보로 남는다


def test_enqueue_records_who_started_it(client_and_conn, monkeypatch):
    _client, conn = client_and_conn
    monkeypatch.setenv("HAIR_WORKER_MODE", "external")
    with work.context("화면 요청", user_id=_uid(conn, "manager1"), kind="request"):
        job_id = job_queue.enqueue(conn, "agent.test_run", 3)
    assert conn.execute("SELECT requested_by FROM background_jobs WHERE id = ?", (job_id,)).fetchone()[0] == \
        _uid(conn, "manager1")


def test_request_label_adds_the_model_or_agent_name_when_conn_is_given(client_and_conn):
    """같은 보고 — "모델 성능 테스트"·"AI 의견 보기"도 어느 모델·에이전트인지 안 보였다. `conn` 없이는
    이전처럼 이름만(하위 호환), `conn`을 주면(화면 요청 미들웨어가 하듯) 뒤에 실제 이름이 붙는다."""
    _client, conn = client_and_conn
    model_id = conn.execute("INSERT INTO model_registry (provider, name) VALUES ('ollama', 'm-named')").lastrowid
    agent_id = conn.execute("INSERT INTO agent_pool (role_name, name, skill_tags, status) VALUES ('분석가', '분석봇', '[]', 'active')").lastrowid
    conn.commit()
    assert work.request_label(f"/api/model-registry/{model_id}/benchmark") == "모델 성능 테스트"  # 하위 호환
    assert work.request_label(f"/api/model-registry/{model_id}/benchmark", conn) == "모델 성능 테스트 — m-named"
    assert work.request_label(f"/api/agent-pool/{agent_id}/execute", conn) == "AI 에이전트 실행(관리 화면) — 분석봇"
    assert work.request_label("/api/briefs/1/decompose-suggest", conn) == "할 일 나누기 제안"  # 조회 대상 아닌 건 그대로
    assert work.request_label("/api/model-registry/999999/benchmark", conn) == "모델 성능 테스트"  # 못 찾으면 이름만


def test_pipeline_examples_job_shows_the_pipeline_name(client_and_conn, monkeypatch):
    """같은 보고 — "예시 업무로 품질 비교"도 어느 파이프라인인지 안 보였다."""
    client, conn = client_and_conn
    monkeypatch.setenv("HAIR_WORKER_MODE", "external")
    tid = conn.execute("INSERT INTO pipeline_templates (name) VALUES ('품질 비교용 파이프라인')").lastrowid
    batch_id = conn.execute("INSERT INTO pipeline_example_batches (template_id, requested_by) VALUES (?, ?)",
                            (tid, _uid(conn, "admin1"))).lastrowid
    job_id = job_queue.enqueue(conn, "pipeline.examples", batch_id)
    conn.commit()
    _login(client, "admin1", "adminpass")
    listed = {j["id"]: j for j in client.get("/api/work").json()["jobs"]}
    assert listed[job_id]["title"] == "품질 비교용 파이프라인"


def test_duplicate_model_request_is_refused(client_and_conn, monkeypatch):
    client, conn = client_and_conn
    _login(client, "admin1", "adminpass")
    model_id = conn.execute("INSERT INTO model_registry (provider, name) VALUES ('ollama', 'm-dup')").lastrowid
    conn.commit()
    path = f"/api/model-registry/{model_id}/benchmark"
    assert work.try_begin_request(_uid(conn, "admin1"), path)  # 같은 요청이 이미 도는 중
    try:
        r = client.post(path)
        assert r.status_code == 409 and "이미 진행 중" in r.json()["detail"]
    finally:
        work.end_request(_uid(conn, "admin1"), path)


def test_screen_busy_labels_match_server_request_labels():
    """화면의 "AI가 일하는 중" 목록(`00-core.js` AI_REQUEST_LABELS)과 서버 목록(`work.REQUEST_LABELS`)이 같다."""
    import re
    from pathlib import Path

    js = (Path(__file__).resolve().parents[2] / "src/hair_platform/webui_assets/js/00-core.js").read_text()
    block = js.split("const AI_REQUEST_LABELS = [", 1)[1].split("];", 1)[0]
    screen = re.findall(r'\[/\^(.+?)\$/, "([^"]+)"\]', block)
    server = [(rx.pattern.lstrip("^").rstrip("$"), name) for rx, name, _table in work.REQUEST_LABELS]
    norm = [(p.replace("\\/", "/"), n) for p, n in screen]
    assert norm == server


def test_language_cleanup_ollama_call_goes_through_model_slot(monkeypatch):
    """한국어 다듬기의 Ollama 직접 호출도 모델 자리를 거쳐 작업 목록에 보인다(2026-12-06, 작업 목록 점검)."""
    import httpx

    from hair_platform import language_qa

    seen = []

    class _Resp:
        status_code = 200
        text = ""

        def raise_for_status(self):
            return None

        def json(self):
            return {"message": {"content": "다듬은 글"}}

    def fake_post(*_a, **_k):
        seen.extend((c["label"], c["state"], c["model"]) for c in work.calls())
        return _Resp()

    monkeypatch.setattr(httpx, "post", fake_post)
    with work.context("파이프라인 실행 #3", user_id=1, job_id=3, kind="job"):
        assert language_qa._call("ollama", "qa-model", "s", "p") == "다듬은 글"
    assert ("파이프라인 실행 #3", "running", "qa-model") in seen
    assert not [c for c in work.calls() if c["model"] == "qa-model"]
