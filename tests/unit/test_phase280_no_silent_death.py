"""조용히 죽지 않기(2026-12-10, 파이프라인 #22) — ChromaDB panic(`BaseException`)이 작업을 죽이고 실행이 '진행 중'으로 남았다.
저장소는 스스로 고치고, 작업은 어떤 오류로 죽어도 실패로 남고, 그래도 남은 죽은 실행은 찾아낸다."""

from __future__ import annotations

import os
import sqlite3

import pytest

from hair_platform import job_queue, system_status, vector_backends
from hair_platform import pipeline_runtime as pr


class Panic(BaseException):
    """pyo3 `PanicException`과 같은 종류 — `Exception`이 아니다."""


class _Conn:
    """파일 DB인 척 — 벡터 폴더 위치만 필요하다."""

    def __init__(self, path):
        self.path = path

    def execute(self, sql):
        rows = [(0, "main", self.path)]

        class _Result:
            def fetchall(self):
                return rows
        return _Result()


@pytest.fixture
def store(tmp_path, monkeypatch):
    pytest.importorskip("chromadb")
    monkeypatch.delenv("HAIR_VECTOR_DIR", raising=False)
    monkeypatch.delenv("HAIR_VECTOR_BACKEND", raising=False)
    monkeypatch.setattr(vector_backends, "_HEALTH", {})
    monkeypatch.setattr(vector_backends, "_CLIENTS", {})
    folder = tmp_path / "h.db-vectors"
    folder.mkdir()
    (folder / "chroma.sqlite3").write_text("옛 저장소")
    return _Conn(str(tmp_path / "h.db")), folder


def _always(error):
    def connect(path):
        raise error
    return connect


def test_unreadable_store_is_kept_aside_and_rebuilt(store, monkeypatch):
    conn, folder = store
    calls = []

    def connect(path):
        calls.append(path)
        if len(calls) == 1:
            raise Panic("range start index 10 out of range")
        return "새 저장소"

    monkeypatch.setattr(vector_backends, "_connect", connect)
    vector_backends.check(conn)  # 서버를 켤 때
    assert vector_backends._CLIENTS == {str(folder): "새 저장소"}
    health = vector_backends.health(conn)
    assert health is not None
    kept = folder.parent / os.path.basename(health["kept"])
    assert (kept / "chroma.sqlite3").read_text() == "옛 저장소"  # 지우지 않는다
    item = str(system_status.vector_store_item(conn)[0])
    assert "새로 만들었습니다" in item and kept.name in item


def test_if_rebuilding_fails_too_search_falls_back(store, monkeypatch):
    conn, folder = store
    monkeypatch.setattr(vector_backends, "_connect", _always(Panic("또")))
    backend = vector_backends.get_backend(conn)
    for _ in range(2):  # 되풀이해도 폴더를 계속 바꾸지 않는다
        with pytest.raises(vector_backends.VectorStoreUnavailable):
            backend.query(conn, "ollama", "m", [0.1], 5)
    assert len([p for p in folder.parent.iterdir() if "unusable" in p.name]) == 1
    assert (vector_backends.health(conn) or {}).get("state") == "unavailable"


def test_an_ordinary_error_does_not_move_the_store(store, monkeypatch):
    conn, folder = store
    monkeypatch.setattr(vector_backends, "_connect", _always(PermissionError("잠김")))
    vector_backends.check(conn)
    assert (folder / "chroma.sqlite3").exists() and vector_backends.health(conn) is None


def test_the_real_library_panic_is_recovered(tmp_path, monkeypatch):
    """#22와 같은 저장소(설치된 ChromaDB보다 새로운 형식)를 만들어 실제로 열어 본다."""
    pytest.importorskip("chromadb")
    monkeypatch.setattr(vector_backends, "_HEALTH", {})
    monkeypatch.setattr(vector_backends, "_CLIENTS", {})
    path = str(tmp_path / "v")
    vector_backends._connect(path)
    vector_backends._forget_half_open()
    future = sqlite3.connect(path + "/chroma.sqlite3")
    last = future.execute("SELECT MAX(version) FROM migrations WHERE dir = 'sysdb'").fetchone()[0]
    future.execute("INSERT INTO migrations (dir, version, filename, sql, hash) SELECT dir, ?, 'future.sql', sql, hash "
                   "FROM migrations WHERE dir = 'sysdb' AND version = ?", (last + 1, last))
    future.commit()
    future.close()
    assert vector_backends._open_or_recover(path).list_collections() == []
    for h in vector_backends._HEALTH.values():  # 이 버전의 ChromaDB가 panic하면 보관본이 남는다
        assert os.path.isdir(h["kept"])


# ---- 작업
def _run(conn, status="running"):
    admin = conn.execute("SELECT id FROM users WHERE username = 'admin1'").fetchone()[0]
    tpl = pr.create_pipeline_template(conn, admin, "보고")
    brief = conn.execute("INSERT INTO briefs (submitted_by, raw_text) VALUES (?, 'x')", (admin,)).lastrowid
    task = conn.execute("INSERT INTO tasks (brief_id, role_name) VALUES (?, '작성')", (brief,)).lastrowid
    return conn.execute("INSERT INTO pipeline_runs (pipeline_template_id, task_id, actor_id, status, current_stage_seq, created_at) "
                        "VALUES (?, ?, ?, ?, 1, datetime('now', '-1 hour'))", (tpl, task, admin, status)).lastrowid


def _job(conn, run, status="queued", worker=None):
    job = conn.execute("INSERT INTO background_jobs (kind, args, status, worker, started_at) VALUES "
                       "('pipeline.stage', ?, ?, ?, datetime('now', '-1 hour'))", (f"[{run}]", status, worker)).lastrowid
    conn.commit()
    return job


def _state(conn, run, job):
    r = conn.execute("SELECT status, interrupted_at, progress FROM pipeline_runs WHERE id = ?", (run,)).fetchone()
    return (r["status"], bool(r["interrupted_at"]), r["progress"],
            conn.execute("SELECT status FROM background_jobs WHERE id = ?", (job,)).fetchone()[0])


@pytest.mark.parametrize("error", [Panic("rust panic"), RuntimeError("보통 오류")])
def test_a_job_that_dies_leaves_a_resumable_failure(client_and_conn, monkeypatch, error):
    _client, conn = client_and_conn
    run = _run(conn)
    job = _job(conn, run)

    def boom(*a, **k):
        raise error

    monkeypatch.setattr(job_queue, "_resolve", lambda kind: boom)
    assert job_queue.run_job(conn, job, "t") == "failed"
    status, resumable, progress, job_status = _state(conn, run, job)
    assert (status, resumable, job_status) == ("failed", True, "failed") and "이어서 실행" in progress
    assert job not in job_queue._ACTIVE
    admin = conn.execute("SELECT id FROM users WHERE username = 'admin1'").fetchone()[0]
    pr.resume_interrupted_run(conn, admin, run)  # 화면의 "이어서 실행"이 통한다
    assert conn.execute("SELECT status FROM pipeline_runs WHERE id = ?", (run,)).fetchone()[0] == "running"


def test_a_late_failure_does_not_kill_the_resumed_run(client_and_conn, monkeypatch):
    _client, conn = client_and_conn
    run = _run(conn)
    old = _job(conn, run)
    _job(conn, run, "running", "worker-new")  # 이미 이어서 실행 중

    def boom(*a, **k):
        raise RuntimeError("옛 시도가 뒤늦게 끝남")

    monkeypatch.setattr(job_queue, "_resolve", lambda kind: boom)
    job_queue.run_job(conn, old, "t")
    assert _state(conn, run, old)[0] == "running"


def test_reconcile_finds_dead_work_but_not_live_work(client_and_conn, monkeypatch):
    _client, conn = client_and_conn
    me = job_queue._server_worker_name()
    dead, alive, elsewhere, no_job, waiting = (_run(conn) for _ in range(5))
    d, a = _job(conn, dead, "running", me), _job(conn, alive, "running", me)
    e = _job(conn, elsewhere, "running", "worker-x-1")
    _job(conn, waiting, "queued")
    paused, fresh = _run(conn, "paused_for_approval"), _run(conn)
    conn.execute("UPDATE pipeline_runs SET progress_at = datetime('now') WHERE id = ?", (fresh,))
    conn.commit()
    monkeypatch.setattr(job_queue, "_ACTIVE", {a})
    assert job_queue.reconcile(conn) == 2
    st = {r[0]: r[1] for r in conn.execute("SELECT id, status FROM pipeline_runs")}
    assert (st[dead], st[no_job]) == ("failed", "failed")
    assert {st[alive], st[elsewhere], st[waiting], st[fresh]} == {"running"} and st[paused] == "paused_for_approval"
    assert _state(conn, dead, d)[3] == "failed" and _state(conn, elsewhere, e)[3] == "running"
    assert job_queue.reconcile(conn) == 0
