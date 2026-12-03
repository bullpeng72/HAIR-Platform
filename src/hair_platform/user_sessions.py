"""서버 쪽 로그인 세션(2026-12-02, 아키텍처 점검 #11 — 세션·CSRF 강화).

예전 로그인은 서명된 토큰·쿠키뿐이라 (1) 로그아웃해도 그 토큰을 복사해 둔 사람은 14일 동안 계속 쓸 수 있었고 (2) 오래 쓰지
않아도 끊기지 않았다(비밀번호 변경·계정 비활성화만 끊었다). 이제 로그인마다 무작위 세션 ID를 이 표에 남기고 토큰·쿠키에
그 ID를 넣는다. 요청마다:
- 세션이 없거나 취소됐으면(로그아웃·관리자 정리) 거절
- 마지막 활동에서 `HAIR_SESSION_IDLE_HOURS`(기본 12시간, 0이면 끔)가 지났으면 거절(쉬는 시간 만료)
- 통과하면 마지막 활동 시각을 갱신(1분에 한 번만 — 쓰기를 줄인다)
최대 수명(14일)은 토큰 서명의 만료가 그대로 맡는다.
"""

from __future__ import annotations

import os
import secrets
import sqlite3
import time

from hair_platform import diagnostics  # 삼킨 오류 기록
from hair_platform import run_context

DEFAULT_IDLE_HOURS = 12.0
MAX_AGE_SECONDS = 14 * 24 * 60 * 60  # 로그인 최대 수명 — `auth.TOKEN_MAX_AGE_SECONDS`가 이 값을 쓴다(한 방향 의존)
TOUCH_EVERY_SECONDS = 60

SCHEMA = """
CREATE TABLE IF NOT EXISTS user_sessions (
    id TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id),
    created_at REAL NOT NULL,
    last_seen_at REAL NOT NULL,
    revoked_at REAL,
    revoked_reason TEXT,
    ip TEXT,
    user_agent TEXT
);
CREATE INDEX IF NOT EXISTS idx_user_sessions_user ON user_sessions(user_id, revoked_at);
"""


# 끊긴 이유별 안내 — 사용자가 왜 다시 로그인해야 하는지 알게.
_REVOKED_MESSAGES = {
    "password_changed": "비밀번호가 바뀌어 다시 로그인해야 합니다",
    "password_reset": "비밀번호가 바뀌어 다시 로그인해야 합니다",
    "idle": "오래 사용하지 않아 로그아웃됐습니다 — 다시 로그인하세요",
    "deactivated": "계정이 비활성화됐습니다 — 관리자에게 문의하세요",
    "user_ended": "다른 기기에서 이 로그인을 끊었습니다 — 다시 로그인하세요",
}


class SessionInvalid(Exception):
    """세션을 쓸 수 없다 — 메시지는 사용자에게 그대로 보여 줄 한국어."""


def ensure_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA)


def idle_seconds() -> float | None:
    """쉬는 시간 만료(초) — `HAIR_SESSION_IDLE_HOURS`(기본 12, 0 이하면 끔)."""
    raw = (os.environ.get("HAIR_SESSION_IDLE_HOURS") or "").strip()
    try:
        hours = float(raw) if raw else DEFAULT_IDLE_HOURS
    except ValueError:
        hours = DEFAULT_IDLE_HOURS
    return hours * 3600 if hours > 0 else None


def start(conn: sqlite3.Connection, user_id: int, ip: str | None = None, user_agent: str | None = None) -> str:
    sid = secrets.token_urlsafe(24)
    now = time.time()
    with run_context.LOCK:
        conn.execute(
            "INSERT INTO user_sessions (id, user_id, created_at, last_seen_at, ip, user_agent) VALUES (?, ?, ?, ?, ?, ?)",
            (sid, user_id, now, now, ip, (user_agent or "")[:200]))
        conn.commit()
    return sid


def check(conn: sqlite3.Connection, sid: str | None, user_id: int) -> None:
    """요청마다 — 쓸 수 없으면 `SessionInvalid`."""
    if not sid:
        raise SessionInvalid("로그인 방식이 바뀌어 다시 로그인해야 합니다")
    row = conn.execute("SELECT user_id, last_seen_at, revoked_at, revoked_reason FROM user_sessions WHERE id = ?",
                       (sid,)).fetchone()
    if row is None or row["user_id"] != user_id:
        raise SessionInvalid("세션이 유효하지 않습니다")
    if row["revoked_at"] is not None:
        raise SessionInvalid(_REVOKED_MESSAGES.get(row["revoked_reason"] or "", "로그아웃된 세션입니다 — 다시 로그인하세요"))
    now = time.time()
    idle = idle_seconds()
    if idle is not None and now - row["last_seen_at"] > idle:
        revoke(conn, sid, "idle")
        raise SessionInvalid("오래 사용하지 않아 로그아웃됐습니다 — 다시 로그인하세요")
    if now - row["last_seen_at"] >= TOUCH_EVERY_SECONDS:
        try:
            with run_context.LOCK:
                conn.execute("UPDATE user_sessions SET last_seen_at = ? WHERE id = ?", (now, sid))
                conn.commit()
        except sqlite3.Error as exc:  # 활동 시각 갱신 실패가 요청을 막으면 안 된다
            diagnostics.swallowed("user_sessions.check.touch", exc)


def revoke(conn: sqlite3.Connection, sid: str | None, reason: str = "logout") -> None:
    if not sid:
        return
    with run_context.LOCK:
        conn.execute("UPDATE user_sessions SET revoked_at = ?, revoked_reason = ? WHERE id = ? AND revoked_at IS NULL",
                     (time.time(), reason, sid))
        conn.commit()


def revoke_all(conn: sqlite3.Connection, user_id: int, reason: str, keep: str | None = None) -> int:
    """그 사용자의 다른 세션을 모두 끊는다(비밀번호 변경·재설정, 계정 비활성화)."""
    with run_context.LOCK:
        cur = conn.execute(
            "UPDATE user_sessions SET revoked_at = ?, revoked_reason = ? WHERE user_id = ? AND revoked_at IS NULL "
            "AND id IS NOT ?", (time.time(), reason, user_id, keep))
        conn.commit()
    return cur.rowcount


def list_active(conn: sqlite3.Connection, user_id: int, current: str | None) -> list[dict]:
    """내 로그인 기기(2026-12-02, #11 후속) — 끊기지 않은 세션. 세션 ID 자체는 내보내지 않는다(짧은 표시 키만)."""
    idle = idle_seconds()
    now = time.time()
    out = []
    for r in conn.execute("SELECT id, created_at, last_seen_at, ip, user_agent FROM user_sessions "
                          "WHERE user_id = ? AND revoked_at IS NULL ORDER BY last_seen_at DESC", (user_id,)):
        if idle is not None and now - r["last_seen_at"] > idle:
            continue  # 쉬는 시간이 지나 다음 요청에서 끊길 세션
        out.append({"key": public_key(r["id"]), "created_at": r["created_at"], "last_seen_at": r["last_seen_at"],
                    "ip": r["ip"], "user_agent": r["user_agent"], "current": r["id"] == current})
    return out


def public_key(sid: str) -> str:
    """화면에 보여 줄 세션 표시 키 — 세션 ID를 그대로 내보내면 토큰을 아는 것과 비슷해진다(조회에만 쓰는 해시 앞 12자)."""
    import hashlib

    return hashlib.sha256(sid.encode()).hexdigest()[:12]


def revoke_by_key(conn: sqlite3.Connection, user_id: int, key: str) -> bool:
    """내 세션 하나 끊기 — 다른 사람의 세션은 키가 맞아도 못 끊는다(user_id로 거른다)."""
    for r in conn.execute("SELECT id FROM user_sessions WHERE user_id = ? AND revoked_at IS NULL", (user_id,)).fetchall():
        if public_key(r["id"]) == key:
            revoke(conn, r["id"], "user_ended")
            return True
    return False


# 오래된 세션 정리(2026-12-02, #11 후속) — 로그인마다 한 줄씩 늘어 지우지 않으면 표가 끝없이 커진다. 최대 수명(14일)이 지난
# 세션은 토큰이 이미 만료돼 쓸모가 없고, 끊긴 세션은 7일 동안만 기록으로 남긴다. 자동화 루프(`automation.tick`)가 1시간에
# 한 번까지만 지운다.
REVOKED_KEEP_SECONDS = 7 * 24 * 3600
_PURGE_EVERY_SECONDS = 3600
_last_purge = 0.0


def purge_expired(conn: sqlite3.Connection, now: float | None = None) -> int:
    global _last_purge
    now = time.time() if now is None else now
    if now - _last_purge < _PURGE_EVERY_SECONDS:
        return 0
    _last_purge = now
    with run_context.LOCK:
        cur = conn.execute(
            "DELETE FROM user_sessions WHERE created_at < ? OR (revoked_at IS NOT NULL AND revoked_at < ?)",
            (now - MAX_AGE_SECONDS, now - REVOKED_KEEP_SECONDS))
        conn.commit()
    return cur.rowcount
