"""스레드별 DB 연결(2026-12-01, P0-1 — SW 아키텍처·QC 점검). 예전엔 프로세스 전체가 연결 하나를 공유해, 한 스레드의
rollback()이 다른 스레드의 끝나지 않은 쓰기를 버리고 commit()이 남의 반쯤 된 작업을 확정했다(오류 없이 데이터 유실)."""

from __future__ import annotations

import sqlite3
import threading

import pytest

from hair_platform import db


@pytest.fixture
def conn(tmp_path):
    c = db.get_connection(str(tmp_path / "t.db"))
    c.execute("CREATE TABLE t (who TEXT)")
    yield c
    c.close()


def test_one_threads_rollback_no_longer_discards_anothers_write(conn):
    """점검에서 재현한 시나리오 — A가 쓰고, B가 쓰고 오류로 rollback(), A가 commit()."""
    a_wrote, b_done = threading.Event(), threading.Event()

    def thread_a():
        conn.execute("INSERT INTO t VALUES ('A')")
        a_wrote.set()
        b_done.wait()
        conn.commit()

    def thread_b():
        a_wrote.wait()
        conn.execute("INSERT INTO t VALUES ('B')")
        conn.rollback()
        b_done.set()

    threads = [threading.Thread(target=thread_a), threading.Thread(target=thread_b)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert sorted(r[0] for r in conn.execute("SELECT who FROM t")) == ["A", "B"]  # 둘 다 문장마다 확정됐다


def test_each_thread_gets_its_own_connection_and_dead_ones_are_closed(conn):
    seen = []

    def work():
        seen.append(conn._conn())
        conn.execute("INSERT INTO t VALUES ('x')")

    for _ in range(3):
        t = threading.Thread(target=work)
        t.start()
        t.join()
    assert len({id(c) for c in seen}) == 3 and conn._conn() not in seen
    conn.execute("SELECT 1")  # 새 스레드가 연결을 열 때 끝난 스레드 연결을 닫는다 — 여기선 주 스레드 것만 남는다
    t = threading.Thread(target=lambda: conn.execute("SELECT 1"))
    t.start()
    t.join()
    assert conn.open_connections() <= 2
    with pytest.raises(sqlite3.ProgrammingError):
        seen[0].execute("SELECT 1")  # 닫혔다


def test_no_thread_can_leave_a_write_lock_open(conn):
    """자동 커밋 — 한 스레드가 쓰고 commit()을 잊어도 다른 스레드의 쓰기가 막히지 않는다(LLM 호출 동안 잠금 보유 방지)."""
    t = threading.Thread(target=lambda: conn.execute("INSERT INTO t VALUES ('forgot-commit')"))
    t.start()
    t.join()
    assert conn.in_transaction is False
    conn.execute("INSERT INTO t VALUES ('main')")
    assert conn.execute("SELECT COUNT(*) FROM t").fetchone()[0] == 2


def test_transaction_commits_together_and_rolls_back_together(conn):
    with db.transaction(conn):
        conn.execute("INSERT INTO t VALUES ('1')")
        conn.execute("INSERT INTO t VALUES ('2')")
    with pytest.raises(RuntimeError), db.transaction(conn):
        conn.execute("INSERT INTO t VALUES ('3')")
        raise RuntimeError("도중 실패")
    assert sorted(r[0] for r in conn.execute("SELECT who FROM t")) == ["1", "2"]


def test_inner_commit_waits_for_the_transaction_and_nesting_joins(conn):
    with pytest.raises(RuntimeError), db.transaction(conn):
        conn.execute("INSERT INTO t VALUES ('a')")
        conn.commit()  # 안에서 부른 함수의 commit() — 묶음 끝까지 미뤄진다
        with db.transaction(conn):  # 중첩은 바깥에 합류
            conn.execute("INSERT INTO t VALUES ('b')")
        raise RuntimeError
    assert conn.execute("SELECT COUNT(*) FROM t").fetchone()[0] == 0


def test_memory_db_is_still_one_plain_connection():
    c = db.get_connection(":memory:")
    assert isinstance(c, sqlite3.Connection) and c.isolation_level is None


# ---------------------------------------------------------------- 엔드포인트: 부분 생성 없음

def _brief(conn, admin):
    bid = conn.execute("INSERT INTO briefs (submitted_by, raw_text) VALUES (?, 'x')", (admin,)).lastrowid
    return bid


def test_task_creation_with_bad_date_leaves_no_partial_tasks(client_and_conn):
    client, conn = client_and_conn
    admin = conn.execute("SELECT id FROM users WHERE username = 'admin1'").fetchone()[0]
    bid = _brief(conn, admin)
    client.post("/login", json={"username": "admin1", "password": "adminpass"})
    r = client.post(f"/api/briefs/{bid}/tasks", json={"tasks": [
        {"role_name": "a", "required_skills": []},
        {"role_name": "b", "required_skills": [], "due_date": "내일"},  # 두 번째 항목에서 실패
    ]})
    assert r.status_code == 400
    assert conn.execute("SELECT COUNT(*) FROM tasks WHERE brief_id = ?", (bid,)).fetchone()[0] == 0


def test_task_dependency_cycle_rolls_back_tasks(client_and_conn):
    client, conn = client_and_conn
    admin = conn.execute("SELECT id FROM users WHERE username = 'admin1'").fetchone()[0]
    bid = _brief(conn, admin)
    client.post("/login", json={"username": "admin1", "password": "adminpass"})
    r = client.post(f"/api/briefs/{bid}/tasks", json={"tasks": [
        {"role_name": "a", "required_skills": [], "depends_on_index": 1},
        {"role_name": "b", "required_skills": [], "depends_on_index": 0},
    ]})
    assert r.status_code == 409
    assert conn.execute("SELECT COUNT(*) FROM tasks WHERE brief_id = ?", (bid,)).fetchone()[0] == 0
