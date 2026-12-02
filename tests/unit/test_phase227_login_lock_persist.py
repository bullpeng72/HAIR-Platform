"""로그인 잠금이 서버를 다시 켜도 유지된다(2026-12-01) — 예전엔 프로세스 메모리에만 있어 재시작하면 풀렸다."""

from __future__ import annotations

from hair_platform import login_guard


def test_lock_survives_memory_reset_and_clears_on_unlock(client_and_conn):
    client, conn = client_and_conn
    login_guard.reset_all()
    for _ in range(login_guard.MAX_FAILURES_PER_USER):
        client.post("/login", json={"username": "member1", "password": "wrong"})
    assert client.post("/login", json={"username": "member1", "password": "memberpass"}).status_code == 429
    # 재시작 흉내 — 메모리만 비운다(DB의 잠금은 남음)
    with login_guard._LOCK:
        login_guard._FAILS.clear()
        login_guard._LOCKED_UNTIL.clear()
    assert login_guard.retry_after("member1", None) > 0
    assert client.post("/login", json={"username": "member1", "password": "memberpass"}).status_code == 429
    login_guard.unlock("member1")  # 관리자 재설정과 같은 길
    assert login_guard.retry_after("member1", None) == 0
    assert conn.execute("SELECT COUNT(*) FROM login_locks WHERE key = 'u:member1'").fetchone()[0] == 0
    login_guard.reset_all()
