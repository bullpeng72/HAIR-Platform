"""감사 로그 해시체인(2026-12-29, 경쟁 제품 벤치마크 — 스키마 버전 41, `audit.py`)."""

from __future__ import annotations

from hair_platform import audit


def test_record_chains_each_row_to_the_previous_hash(client_and_conn):
    _client, conn = client_and_conn
    admin = conn.execute("SELECT id FROM users WHERE username = 'admin1'").fetchone()[0]

    audit.record(conn, admin, "a1", "agent_pool", 1, before={"x": 1}, after={"x": 2})
    audit.record(conn, admin, "a2", "agent_pool", 2, after={"y": 3})
    conn.commit()

    rows = conn.execute("SELECT id, prev_hash, record_hash FROM audit_log ORDER BY id").fetchall()
    assert len(rows) == 2
    assert rows[0]["prev_hash"] == audit.GENESIS_HASH
    assert rows[0]["record_hash"]  # 채워져 있음
    assert rows[1]["prev_hash"] == rows[0]["record_hash"]  # 체인으로 엮임
    assert rows[1]["record_hash"] != rows[0]["record_hash"]


def test_verify_chain_passes_on_untouched_log(client_and_conn):
    _client, conn = client_and_conn
    admin = conn.execute("SELECT id FROM users WHERE username = 'admin1'").fetchone()[0]
    for i in range(5):
        audit.record(conn, admin, f"action{i}", "agent_pool", i)
    conn.commit()

    result = audit.verify_chain(conn)
    assert result == {"ok": True, "checked": 5, "broken_at": None}


def test_verify_chain_detects_a_forged_row(client_and_conn):
    """append-only 트리거가 UPDATE를 막으므로, 조작 상황은 DB를 바꿔치기한 것처럼 직접 INSERT로 흉내 낸다 —
    값이 바뀌면(해시가 안 맞는 채로 끼워 넣으면) 그 뒤 체인이 전부 깨진 것으로 드러나야 한다."""
    _client, conn = client_and_conn
    admin = conn.execute("SELECT id FROM users WHERE username = 'admin1'").fetchone()[0]
    audit.record(conn, admin, "legit1", "agent_pool", 1)
    audit.record(conn, admin, "legit2", "agent_pool", 2)
    conn.commit()

    # 위조: 두 번째 행과 체인은 맞물리지만 실제 해시 계산과는 어긋나는 값을 직접 끼워 넣는다.
    conn.execute(
        "INSERT INTO audit_log (actor_id, action, subject_type, subject_id, created_at, prev_hash, record_hash) "
        "VALUES (?, 'forged', 'agent_pool', 99, '2026-01-01 00:00:00', 'not-the-real-prev-hash', 'forged-hash')",
        (admin,),
    )
    conn.commit()

    result = audit.verify_chain(conn)
    assert result["ok"] is False
    assert result["checked"] == 2  # 앞 두 행까지는 맞음
    forged_id = conn.execute("SELECT id FROM audit_log WHERE action = 'forged'").fetchone()[0]
    assert result["broken_at"] == forged_id


def test_rows_before_the_chain_feature_are_skipped_not_broken(client_and_conn):
    """버전 41 이전 행(마이그레이션 전 가입자 DB를 흉내 — record_hash가 NULL)은 체인 대상이 아니라 건너뛴다."""
    _client, conn = client_and_conn
    admin = conn.execute("SELECT id FROM users WHERE username = 'admin1'").fetchone()[0]
    conn.execute(
        "INSERT INTO audit_log (actor_id, action, subject_type, created_at) VALUES (?, 'legacy', 'system', '2026-01-01 00:00:00')",
        (admin,),
    )
    conn.commit()
    audit.record(conn, admin, "new1", "agent_pool", 1)
    conn.commit()

    result = audit.verify_chain(conn)
    assert result == {"ok": True, "checked": 1, "broken_at": None}  # legacy 행은 세지 않음


def test_verify_audit_log_chain_api_requires_admin(client_and_conn):
    client, conn = client_and_conn
    admin = conn.execute("SELECT id FROM users WHERE username = 'admin1'").fetchone()[0]
    audit.record(conn, admin, "a1", "agent_pool", 1)
    conn.commit()

    assert client.post("/login", json={"username": "manager1", "password": "managerpass"}).status_code == 200
    assert client.get("/api/audit-log/verify").status_code == 403

    assert client.post("/login", json={"username": "admin1", "password": "adminpass"}).status_code == 200
    body = client.get("/api/audit-log/verify").json()
    assert body["ok"] is True and body["checked"] >= 1
