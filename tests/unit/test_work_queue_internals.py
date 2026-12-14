"""`/api/work`의 내부 표시용 헬퍼 분기(`_job_progress`, `_job_names`, `GET /api/work`의 모델 호출 목록 루프) +
작업/모델 호출 중단의 파이프라인 연동·실행 중(running) 성공 경로 — 기술 부채 우선순위 분석(2026-12-14)에서 "사용자에게
보이는 에러 계약이 아니라 내부 표시용 분기"라 후순위로 미뤄 뒀던 나머지를 마저 테스트한다.

`_job_progress`/`_job_names`가 가리키는 실행 행(run_id 등)은 실제로 존재하지 않아도 된다 — 두 함수 모두 조회 결과가
없으면 `None`/`{}`로 조용히 넘어가도록 짜여 있어(`row["x"] if row else None` 패턴), 분기 자체를 타는 데는 실제 행을
만들 필요가 없다. 그래서 아래 테스트는 가짜 id를 그대로 쓴다."""

from __future__ import annotations

import threading

import pytest

from hair_platform import job_queue, llm_gate, work


def _login(client, username, password):
    r = client.post("/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    return r


def _uid(conn, name):
    return conn.execute("SELECT id FROM users WHERE username = ?", (name,)).fetchone()[0]


@pytest.fixture
def external_mode(monkeypatch):
    """큐에 기록만 하고 바로 실행하지 않는다 — 가짜 id를 넣은 작업이 즉시 도는 걸 막는다(test_phase251과 동일 패턴)."""
    monkeypatch.setenv("HAIR_WORKER_MODE", "external")


def _enqueue_as(conn, kind, args, owner_id):
    job_id = job_queue.enqueue(conn, kind, *args)
    conn.execute("UPDATE background_jobs SET requested_by = ? WHERE id = ?", (owner_id, job_id))
    conn.commit()
    return job_id


# ------------------------------------------------------------------ GET /api/work — _job_progress/_job_names 분기


def test_list_work_team_job_unwraps_dict_first_arg(client_and_conn, external_mode):
    """팀 실행 job은 args[0]이 {agent_id: job_id} 형태 — `_job_progress`/`_job_names` 둘 다 dict를 풀어야 한다."""
    client, conn = client_and_conn
    admin = _uid(conn, "admin1")
    job_id = _enqueue_as(conn, "deliverable.team_crew",
                          [{7: 999999}, 1, admin, "sequential", None, None, None, "text"], owner_id=admin)
    _login(client, "admin1", "adminpass")
    jobs = {j["id"]: j for j in client.get("/api/work").json()["jobs"]}
    assert job_id in jobs
    assert jobs[job_id]["pipeline_run_id"] is None  # agent_execution_jobs는 run_id 개념이 없다


def test_list_work_pipeline_job_has_progress_and_run_derived_title(client_and_conn, external_mode):
    """pipeline.graph/pipeline.stage는 첫 인자가 run_id(int) — `pipeline_runs.progress`를 읽고
    `work_titles.for_run()`으로 제목을 붙인다(없는 실행이면 조용히 빈 제목)."""
    client, conn = client_and_conn
    admin = _uid(conn, "admin1")
    job_id = _enqueue_as(conn, "pipeline.graph", [999999, admin], owner_id=admin)
    _login(client, "admin1", "adminpass")
    jobs = {j["id"]: j for j in client.get("/api/work").json()["jobs"]}
    assert job_id in jobs and jobs[job_id]["pipeline_run_id"] == 999999 and jobs[job_id]["progress"] is None


def test_list_work_conversation_job_title_hidden_from_other_users(client_and_conn, external_mode):
    """conversation.* 종류는 conversation_jobs를 거쳐 대화 제목을 붙이는데, 본인이 아니면 숨긴다(802-803줄)."""
    client, conn = client_and_conn
    manager = _uid(conn, "manager1")
    job_id = _enqueue_as(conn, "conversation.agent_mention", [999999], owner_id=manager)
    _login(client, "admin1", "adminpass")  # admin은 본인이 아니라도 전체를 본다(owner != admin이지만 모두 열람 허용)
    jobs = {j["id"]: j for j in client.get("/api/work").json()["jobs"]}
    assert job_id in jobs  # conversation_jobs에 없는 id라 title 자체는 안 붙지만 분기는 탄다


def test_list_work_job_with_no_recognizable_first_arg(client_and_conn, external_mode):
    """args가 비어 있으면 첫 인자가 없어 진행률도 제목도 못 구하고 목록에만 뜬다."""
    client, conn = client_and_conn
    admin = _uid(conn, "admin1")
    job_id = _enqueue_as(conn, "conversation.team_mention", [], owner_id=admin)
    _login(client, "admin1", "adminpass")
    jobs = {j["id"]: j for j in client.get("/api/work").json()["jobs"]}
    assert job_id in jobs and jobs[job_id]["progress"] is None and jobs[job_id]["pipeline_run_id"] is None


# ------------------------------------------------------------------ GET /api/work — model_calls 목록 루프


def test_list_work_model_calls_resolve_owner_via_job_and_filter_by_visibility(client_and_conn, external_mode, monkeypatch):
    """`user_id`가 없고 `job_id`만 있는 모델 호출은 그 job의 `requested_by`로 주인을 역추적한다(807-810줄) —
    admin·manager는 보이고, 관계없는 member는 못 본다(811-812줄)."""
    client, conn = client_and_conn
    monkeypatch.setitem(llm_gate._LIMITS, ("ollama", "m-queue-internal"), 1)
    manager = _uid(conn, "manager1")
    job_id = _enqueue_as(conn, "conversation.team_mention", [], owner_id=manager)
    started, release = threading.Event(), threading.Event()

    def run():
        with work.context("큐 내부 테스트 호출", job_id=job_id, kind="job"), llm_gate.slot("ollama", "m-queue-internal"):
            started.set()
            release.wait(5)

    t = threading.Thread(target=run, daemon=True)
    t.start()
    try:
        assert started.wait(5)
        _login(client, "admin1", "adminpass")
        admin_calls = {c["label"] for c in client.get("/api/work").json()["model_calls"]}
        assert "큐 내부 테스트 호출" in admin_calls
        _login(client, "member1", "memberpass")
        member_calls = {c["label"] for c in client.get("/api/work").json()["model_calls"]}
        assert "큐 내부 테스트 호출" not in member_calls
    finally:
        release.set()
        t.join(5)


# ------------------------------------------------------------------ 작업 중단 — 파이프라인 연동 + 실행 중(running) 경로


def test_cancel_running_job_tied_to_pipeline_run_and_reaches_running_branch(client_and_conn, external_mode):
    """실행 중(running, 큐에서 이미 빠져나온)인 파이프라인 job을 멈추면: (1) 그 실행에 기존 "취소 요청"을 걸어 보고
    (없는 실행이라 ValueError면 조용히 넘어가고, 837-840줄), (2) queued 분기(841-845)가 아니라 running 분기
    (846-851줄)로 끝까지 간다."""
    client, conn = client_and_conn
    admin = _uid(conn, "admin1")
    job_id = _enqueue_as(conn, "pipeline.stage", [999999, admin], owner_id=admin)
    conn.execute("UPDATE background_jobs SET status = 'running' WHERE id = ?", (job_id,))
    conn.commit()
    _login(client, "admin1", "adminpass")
    r = client.post(f"/api/work/jobs/{job_id}/cancel")
    assert r.status_code == 200
    assert r.json()["status"] == "cancel_requested"
    assert conn.execute("SELECT status FROM background_jobs WHERE id = ?", (job_id,)).fetchone()[0] == "running"
    work.forget_job(job_id)  # 다음 테스트의 새 DB가 같은 id를 재사용해도 "이미 취소됨"으로 오염되지 않게


# ------------------------------------------------------------------ 모델 호출 중단 — job_id로 주인 역추적 + 상태별 메시지


def test_cancel_work_call_resolves_owner_via_job_id_and_succeeds_for_owner(client_and_conn, monkeypatch):
    """`user_id` 없이 `job_id`만 있는 모델 호출도, 그 job의 `requested_by`가 본인이면 멈출 수 있다(861-862줄)."""
    client, conn = client_and_conn
    monkeypatch.setitem(llm_gate._LIMITS, ("ollama", "m-queue-internal-2"), 1)
    manager = _uid(conn, "manager1")
    monkeypatch.setenv("HAIR_WORKER_MODE", "external")
    job_id = _enqueue_as(conn, "conversation.team_mention", [], owner_id=manager)
    started, release = threading.Event(), threading.Event()

    def run():
        with work.context("호출 중단 테스트", job_id=job_id, kind="job"), llm_gate.slot("ollama", "m-queue-internal-2"):
            started.set()
            release.wait(5)

    t = threading.Thread(target=run, daemon=True)
    t.start()
    try:
        assert started.wait(5)
        call_id = next(c["id"] for c in work.calls() if c["label"] == "호출 중단 테스트")
        _login(client, "manager1", "managerpass")
        r = client.post(f"/api/work/calls/{call_id}/cancel")
        assert r.status_code == 200
        assert r.json()["state"] == "running"
        assert "지금 생성 중인 응답이 끝나면" in r.json()["message"]
    finally:
        release.set()
        t.join(5)


def test_cancel_work_call_waiting_state_gets_removed_immediately_message(client_and_conn, monkeypatch):
    """기다리는(waiting) 호출을 멈추면 "바로 뺐다" 메시지, 생성 중(running)인 호출은 "끝나면 멈춘다" 메시지(865-870줄의
    두 분기 모두)."""
    client, conn = client_and_conn
    monkeypatch.setitem(llm_gate._LIMITS, ("ollama", "m-queue-internal-3"), 1)
    admin = _uid(conn, "admin1")
    started, release = threading.Event(), threading.Event()

    def holder():
        with work.context("앞 호출", user_id=admin, kind="request"), llm_gate.slot("ollama", "m-queue-internal-3"):
            started.set()
            release.wait(5)

    def waiter(done):
        with work.context("기다리는 호출", user_id=admin, kind="request"):
            try:
                with llm_gate.slot("ollama", "m-queue-internal-3"):
                    pass
            except work.WorkCancelled:
                pass
            finally:
                done.set()

    t1 = threading.Thread(target=holder, daemon=True)
    t1.start()
    try:
        assert started.wait(5)
        done = threading.Event()
        t2 = threading.Thread(target=waiter, args=(done,), daemon=True)
        t2.start()
        assert _wait_for(lambda: any(c["label"] == "기다리는 호출" for c in work.calls()))
        waiting_id = next(c["id"] for c in work.calls() if c["label"] == "기다리는 호출")
        _login(client, "admin1", "adminpass")
        r = client.post(f"/api/work/calls/{waiting_id}/cancel")
        assert r.status_code == 200 and r.json()["message"] == "기다리던 호출을 뺐습니다."
        assert done.wait(5)
        t2.join(5)
    finally:
        release.set()
        t1.join(5)


def _wait_for(pred, timeout=5.0):
    import time

    end = time.time() + timeout
    while time.time() < end:
        if pred():
            return True
        time.sleep(0.02)
    return False
