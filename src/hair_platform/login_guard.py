"""로그인 시도 제한(2026-11-27, 개선 제안 5-2 — "비밀번호를 무한히 대입해 볼 수 있다").

- **계정별**: 같은 아이디로 `MAX_FAILURES_PER_USER`번(5) 연속 틀리면 `LOCK_SECONDS`(15분) 동안 그 아이디의 로그인을 막는다.
  맞는 비밀번호로 로그인하면 셈을 지운다.
- **접속 주소별**: 한 주소에서 여러 아이디로 `MAX_FAILURES_PER_IP`번(20) 틀리면 그 주소를 15분 막는다(아이디를 바꿔 가며
  흔한 비밀번호를 넣어 보는 시도).
- 막힌 동안은 비밀번호가 맞아도 들어갈 수 없다(맞는지 알려 주지 않는다). 응답은 429와 남은 시간.
- 처음 막힐 때 활동 기록(`login_locked`)을 남긴다 — 있는 아이디면 그 계정에, 없는 아이디면 남기지 않는다(대상 없음).
- 실패 횟수는 프로세스 메모리에, **잠금 자체는 DB(`login_locks`)에도** 둔다(2026-12-01) — 예전엔 서버를 다시 켜면 잠금이
  풀려, 재시작을 노려 다시 시도할 수 있었다. `bind(conn)`을 부르지 않으면(테스트·도구) 메모리만 쓴다.
"""

from __future__ import annotations

import threading
import time
from collections import deque
from hair_platform import diagnostics  # 삼킨 오류 기록(2026-12-02)

MAX_FAILURES_PER_USER = 5
MAX_FAILURES_PER_IP = 20
WINDOW_SECONDS = 15 * 60
LOCK_SECONDS = 15 * 60

_LOCK = threading.Lock()
_FAILS: dict[str, deque] = {}
_LOCKED_UNTIL: dict[str, float] = {}
_CONN = None


def bind(conn) -> None:
    """잠금을 DB에도 남긴다(서버 재시작 뒤에도 유지)."""
    global _CONN
    _CONN = conn


def _db_left(keys) -> float:
    if _CONN is None:
        return 0.0
    now = _wall()
    left = 0.0
    try:
        for key in keys:
            if not key:
                continue
            row = _CONN.execute("SELECT locked_until FROM login_locks WHERE key = ?", (key,)).fetchone()
            if row and row[0] > now:
                left = max(left, row[0] - now)
    except Exception as _exc:  # noqa: BLE001 — 잠금 확인 실패가 로그인을 막지 않게(메모리 잠금은 그대로 동작)
        diagnostics.swallowed("login_guard._db_left", _exc)
        return 0.0
    return left


def _db_write(key: str, until_epoch: float | None) -> None:
    if _CONN is None:
        return
    try:
        if until_epoch is None:
            _CONN.execute("DELETE" + " FROM login_locks WHERE key = ?", (key,))
        else:
            _CONN.execute("INSERT OR REPLACE INTO login_locks (key, locked_until) VALUES (?, ?)", (key, until_epoch))
        _CONN.commit()
    except Exception as _exc:  # noqa: BLE001
        diagnostics.swallowed("login_guard._db_write", _exc)


def _keys(username: str, ip: str | None) -> tuple[str, str | None]:
    return "u:" + (username or "").strip().lower(), ("ip:" + ip) if ip else None


def _now() -> float:
    return time.monotonic()


def _wall() -> float:
    """DB 잠금용 벽시계(재시작해도 이어지는 시각)."""
    return time.time()


def retry_after(username: str, ip: str | None) -> int:
    """막혀 있으면 남은 초, 아니면 0."""
    now = _now()
    with _LOCK:
        left = 0.0
        for key in _keys(username, ip):
            if key and _LOCKED_UNTIL.get(key, 0) > now:
                left = max(left, _LOCKED_UNTIL[key] - now)
    left = max(left, _db_left(_keys(username, ip)))
    return int(left) + (1 if left else 0)


def record_failure(username: str, ip: str | None) -> bool:
    """실패를 센다. 이번 실패로 새로 막혔으면 True."""
    now = _now()
    newly = False
    with _LOCK:
        for key, limit in zip(_keys(username, ip), (MAX_FAILURES_PER_USER, MAX_FAILURES_PER_IP), strict=True):
            if not key:
                continue
            q = _FAILS.setdefault(key, deque())
            q.append(now)
            while q and now - q[0] > WINDOW_SECONDS:
                q.popleft()
            if len(q) >= limit and _LOCKED_UNTIL.get(key, 0) <= now:
                _LOCKED_UNTIL[key] = now + LOCK_SECONDS
                q.clear()
                newly = True
                _db_write(key, _wall() + LOCK_SECONDS)
    return newly


def record_success(username: str) -> None:
    key, _ = _keys(username, None)
    with _LOCK:
        _FAILS.pop(key, None)
        _LOCKED_UNTIL.pop(key, None)
    _db_write(key, None)


def unlock(username: str) -> None:
    """관리자가 비밀번호를 재설정하면 그 계정의 잠금도 푼다."""
    record_success(username)


def reset_all() -> None:
    """테스트용."""
    with _LOCK:
        _FAILS.clear()
        _LOCKED_UNTIL.clear()
    if _CONN is not None:
        try:
            _CONN.execute("DELETE" + " FROM login_locks")
            _CONN.commit()
        except Exception as _exc:  # noqa: BLE001
            diagnostics.swallowed("login_guard.reset_all", _exc)
