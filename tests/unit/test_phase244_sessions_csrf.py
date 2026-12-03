"""세션·CSRF 강화(2026-12-02, 아키텍처 점검 #11 — `user_sessions`·`csrf`).

로그아웃하면 서버에서 그 로그인이 끊기고(토큰을 복사해 둔 사람도 못 쓴다), 오래 쓰지 않으면 끊기며, 쿠키로 인증하는 바꾸기
요청은 같은 출처에서만 받는다(Bearer 토큰 요청은 다른 사이트가 만들 수 없어 대상이 아니다)."""

from __future__ import annotations

import time


def _login(client, username="member1", password="memberpass") -> str:
    r = client.post("/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    return r.json()["token"]


def _bearer(token):
    return {"Authorization": "Bearer " + token}


def test_logout_ends_the_session_on_the_server(client_and_conn):
    client, _conn = client_and_conn
    token = _login(client)
    assert client.get("/api/me", headers=_bearer(token)).status_code == 200
    assert client.post("/logout", headers=_bearer(token)).status_code == 200
    r = client.get("/api/me", headers=_bearer(token))  # 복사해 둔 토큰도 더는 못 쓴다
    assert r.status_code == 401 and "로그아웃" in r.json()["detail"]


def test_idle_session_expires(client_and_conn, monkeypatch):
    client, conn = client_and_conn
    token = _login(client)
    conn.execute("UPDATE user_sessions SET last_seen_at = ?", (time.time() - 13 * 3600,))  # 13시간 전 마지막 활동
    conn.commit()
    r = client.get("/api/me", headers=_bearer(token))
    assert r.status_code == 401 and "오래 사용하지 않아" in r.json()["detail"]
    token2 = _login(client)
    monkeypatch.setenv("HAIR_SESSION_IDLE_HOURS", "0")  # 0이면 끔
    conn.execute("UPDATE user_sessions SET last_seen_at = ? WHERE revoked_at IS NULL", (time.time() - 99 * 3600,))
    conn.commit()
    assert client.get("/api/me", headers=_bearer(token2)).status_code == 200


def test_deactivating_a_user_ends_their_sessions(client_and_conn):
    client, conn = client_and_conn
    member_token = _login(client)
    _login(client, "admin1", "adminpass")
    member_id = conn.execute("SELECT id FROM users WHERE username = 'member1'").fetchone()[0]
    assert client.patch(f"/api/users/{member_id}/status", json={"is_active": False}).status_code == 200
    assert conn.execute("SELECT COUNT(*) FROM user_sessions WHERE user_id = ? AND revoked_at IS NULL",
                        (member_id,)).fetchone()[0] == 0
    assert client.get("/api/me", headers=_bearer(member_token)).status_code == 401


def test_cookie_requests_from_another_site_are_blocked(client_and_conn):
    client, _conn = client_and_conn
    _login(client)  # 쿠키 세션
    evil = {"Origin": "https://evil.example"}
    r = client.post("/api/conversations", json={"title": "x"}, headers=evil)
    assert r.status_code == 403 and "CSRF" in r.json()["detail"]
    same = {"Origin": "http://testserver"}
    assert client.post("/api/conversations", json={"title": "x"}, headers=same).status_code in (200, 201)
    assert client.post("/api/conversations", json={"title": "x"}).status_code in (200, 201)  # 출처 헤더 없음(브라우저 밖)
    assert client.get("/api/me", headers=evil).status_code == 200  # 읽기 요청은 대상이 아니다


def test_bearer_requests_are_not_subject_to_the_origin_check(client_and_conn):
    client, _conn = client_and_conn
    token = _login(client)
    r = client.post("/api/conversations", json={"title": "x"}, headers={**_bearer(token), "Origin": "https://evil.example"})
    assert r.status_code in (200, 201)


def test_trusted_origins_allow_a_reverse_proxy_address(client_and_conn, monkeypatch):
    client, _conn = client_and_conn
    _login(client)
    monkeypatch.setenv("HAIR_TRUSTED_ORIGINS", "https://hair.example.com, https://other.example.com")
    r = client.post("/api/conversations", json={"title": "x"}, headers={"Origin": "https://hair.example.com"})
    assert r.status_code in (200, 201)


def test_old_sessions_are_purged(client_and_conn, monkeypatch):
    """로그인마다 늘어나는 세션 행 정리(2026-12-02, #11 후속) — 최대 수명이 지난 것·끊긴 지 7일 지난 것만 지운다."""
    from hair_platform import user_sessions

    client, conn = client_and_conn
    live = _login(client)
    uid = conn.execute("SELECT id FROM users WHERE username = 'member1'").fetchone()[0]
    now = time.time()
    rows = [("old", now - 15 * 24 * 3600, None), ("revoked-old", now - 3600, now - 8 * 24 * 3600),
            ("revoked-new", now - 3600, now - 3600)]
    for sid, created, revoked in rows:
        conn.execute("INSERT INTO user_sessions (id, user_id, created_at, last_seen_at, revoked_at) VALUES (?, ?, ?, ?, ?)",
                     (sid, uid, created, created, revoked))
    conn.commit()
    monkeypatch.setattr(user_sessions, "_last_purge", 0.0)
    assert user_sessions.purge_expired(conn, now) == 2
    left = {r[0] for r in conn.execute("SELECT id FROM user_sessions")}
    assert "revoked-new" in left and "old" not in left and "revoked-old" not in left
    assert client.get("/api/me", headers=_bearer(live)).status_code == 200  # 쓰는 중인 세션은 그대로
    assert user_sessions.purge_expired(conn, now + 10) == 0  # 1시간에 한 번까지만


def test_my_sessions_list_and_end(client_and_conn):
    """내 로그인 기기(2026-12-02, #11 후속) — 본인 세션만 보고 끊는다. 다른 사람 세션은 키를 알아도 못 끊는다."""
    client, _conn = client_and_conn
    assert client.get("/api/me/sessions").status_code == 401  # 로그인 필요
    phone = _login(client)
    laptop = _login(client)
    mine = client.get("/api/me/sessions", headers=_bearer(laptop)).json()
    assert len(mine) == 2 and sum(1 for s in mine if s["current"]) == 1
    assert all("id" not in s for s in mine)  # 세션 ID 자체는 내보내지 않는다

    admin = _login(client, "admin1", "adminpass")
    admin_key = next(s["key"] for s in client.get("/api/me/sessions", headers=_bearer(admin)).json() if s["current"])
    assert client.delete(f"/api/me/sessions/{admin_key}", headers=_bearer(laptop)).status_code == 404  # 남의 세션
    assert client.get("/api/me", headers=_bearer(admin)).status_code == 200

    phone_key = next(s["key"] for s in mine if not s["current"])
    assert client.delete(f"/api/me/sessions/{phone_key}", headers=_bearer(laptop)).status_code == 200
    r = client.get("/api/me", headers=_bearer(phone))
    assert r.status_code == 401 and "다른 기기에서" in r.json()["detail"]

    third = _login(client)
    assert client.post("/api/me/sessions/end-others", headers=_bearer(laptop)).json()["ended"] >= 1
    assert client.get("/api/me", headers=_bearer(third)).status_code == 401
    assert client.get("/api/me", headers=_bearer(laptop)).status_code == 200  # 지금 이 기기는 남는다


def test_viewer_can_manage_own_sessions(client_and_conn):
    client, _conn = client_and_conn
    token = _login(client, "viewer1", "viewerpass")
    assert client.get("/api/me/sessions", headers=_bearer(token)).status_code == 200
    assert client.post("/api/me/sessions/end-others", headers=_bearer(token)).status_code == 200
