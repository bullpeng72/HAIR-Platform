"""구성원의 파이프라인 실행 한도(2026-12-10, 사용자 결정 "구성원도 파이프라인을 바로 실행").

파이프라인 한 번은 AI를 수십 번 부르고 로컬 모델에서는 한 시간을 넘기기도 한다. 구성원이 매니저를 거치지 않고 바로 실행하게 하면서
한 사람이 모델을 독차지하지 않게, 동시에 도는 수와 하루 횟수에 한도를 둔다. admin·manager는 한도가 없다. 한도는 admin이 바꾼다
(`resource_settings`). 로컬 모델은 비용이 0이라 돈이 아니라 횟수로 센다."""

from __future__ import annotations

import sqlite3

from hair_platform import audit

DEFAULTS = {"member_concurrent_runs": 2, "member_daily_runs": 10}  # 0 = 한도 없음
_LIMITED_ROLES = ("member", "viewer")


class RunLimitReached(Exception):
    """한도를 다 썼다 — 문구는 그대로 화면에 보인다."""


def limits(conn: sqlite3.Connection) -> dict[str, int]:
    saved = dict(conn.execute(f"SELECT key, value FROM resource_settings WHERE key IN ({','.join('?' * len(DEFAULTS))})",
                              tuple(DEFAULTS)).fetchall())
    return {k: int(saved[k]) if saved.get(k) not in (None, "") else d for k, d in DEFAULTS.items()}


def set_limits(conn: sqlite3.Connection, actor_id: int, values: dict) -> dict[str, int]:
    new = {}
    for key in DEFAULTS:
        if key in values:
            try:
                new[key] = int(values[key])
            except (TypeError, ValueError):
                raise ValueError("한도는 0(한도 없음)에서 1000 사이 숫자입니다") from None
            if not 0 <= new[key] <= 1000:
                raise ValueError("한도는 0(한도 없음)에서 1000 사이 숫자입니다")
    before = limits(conn)
    for key, n in new.items():
        conn.execute("INSERT INTO resource_settings (key, value, updated_by) VALUES (?, ?, ?) ON CONFLICT(key) DO UPDATE SET "
                     "value = excluded.value, updated_by = excluded.updated_by, updated_at = datetime('now')", (key, str(n), actor_id))
    after = limits(conn)
    audit.record(conn, actor_id, "run_limits_changed", "resource_settings", None, before=before, after=after)
    conn.commit()
    return after


def check(conn: sqlite3.Connection, user_id: int) -> None:
    """이 사람이 파이프라인을 하나 더 실행해도 되나 — 안 되면 `RunLimitReached`."""
    user = conn.execute("SELECT role FROM users WHERE id = ?", (user_id,)).fetchone()
    if user is None or user["role"] not in _LIMITED_ROLES:
        return
    lim = limits(conn)
    running = conn.execute("SELECT COUNT(*) FROM pipeline_runs WHERE actor_id = ? AND status = 'running'", (user_id,)).fetchone()[0]
    if lim["member_concurrent_runs"] and running >= lim["member_concurrent_runs"]:
        raise RunLimitReached(f"지금 도는 파이프라인이 {running}개라 더 시작할 수 없습니다(한 사람 {lim['member_concurrent_runs']}개까지) — "
                              "끝나기를 기다리거나 하나를 중단하세요")
    today = conn.execute("SELECT COUNT(*) FROM pipeline_runs WHERE actor_id = ? AND created_at >= datetime('now', '-1 day')",
                         (user_id,)).fetchone()[0]
    if lim["member_daily_runs"] and today >= lim["member_daily_runs"]:
        raise RunLimitReached(f"최근 24시간에 파이프라인을 {today}번 실행해 더 시작할 수 없습니다(하루 {lim['member_daily_runs']}번까지) — "
                              "급하면 관리자에게 한도를 늘려 달라고 하세요")
