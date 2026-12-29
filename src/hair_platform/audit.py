"""감사로그. append-only는 DB 트리거(db.py)로 강제한다.

Admin·매니저 role만 조회 가능 — RBAC 검사는 app.py의 라우트에서 수행한다.

**해시체인**(2026-12-29, 경쟁 제품 벤치마크 — 스키마 버전 41): append-only 트리거는 "이 연결로 UPDATE/DELETE를
못 한다"만 막지, DB 파일을 통째로 바꿔치기해 과거 행 값을 고치는 것까지는 못 막는다. 그래서 각 행에 바로 앞 행의
`record_hash`를 `prev_hash`로 넣어 체인으로 엮는다 — 한 행이라도 값이 바뀌면 `record_hash`가 안 맞고, 그 뒤 모든
행의 체인이 끊어져 `verify_chain()`으로 바로 드러난다. 스키마 버전 41 이전에 쌓인 행은 `record_hash`가 NULL이라
체인 밖이다(소급 적용하려면 append-only 트리거를 건드려야 해서 하지 않는다 — 6절 참고).
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from datetime import UTC, datetime

GENESIS_HASH = "0" * 64  # 체인의 첫 행(또는 체인 밖 행 다음 첫 행)이 가리키는 "앞" 해시


def _now() -> str:
    """SQLite `datetime('now')`와 같은 형식(UTC, 'YYYY-MM-DD HH:MM:SS')으로 직접 만든다 — DB 기본값에 맡기면
    INSERT 전에 해시에 넣을 시각을 알 수 없다."""
    return datetime.now(UTC).strftime("%Y-%m-%d %H:%M:%S")


def _chain_hash(prev_hash: str, actor_id: int, action: str, subject_type: str,
                 subject_id: int | None, before_value: str | None, after_value: str | None,
                 created_at: str) -> str:
    canonical = "|".join([
        prev_hash, str(actor_id), action, subject_type,
        "" if subject_id is None else str(subject_id),
        before_value or "", after_value or "", created_at,
    ])
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def record(
    conn: sqlite3.Connection,
    actor_id: int,
    action: str,
    subject_type: str,
    subject_id: int | None = None,
    before: dict | None = None,
    after: dict | None = None,
) -> None:
    before_value = json.dumps(before, ensure_ascii=False) if before is not None else None
    after_value = json.dumps(after, ensure_ascii=False) if after is not None else None
    created_at = _now()
    last = conn.execute("SELECT record_hash FROM audit_log ORDER BY id DESC LIMIT 1").fetchone()
    prev_hash = (last[0] if last and last[0] else None) or GENESIS_HASH
    record_hash = _chain_hash(prev_hash, actor_id, action, subject_type, subject_id,
                               before_value, after_value, created_at)
    conn.execute(
        "INSERT INTO audit_log "
        "(actor_id, action, subject_type, subject_id, before_value, after_value, "
        "created_at, prev_hash, record_hash) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (actor_id, action, subject_type, subject_id, before_value, after_value,
         created_at, prev_hash, record_hash),
    )


def verify_chain(conn: sqlite3.Connection) -> dict:
    """체인 대상 행(`record_hash IS NOT NULL`)을 id 순으로 다시 계산해 저장된 값과 맞는지 본다.

    `{"ok": bool, "checked": int, "broken_at": int | None}`을 돌려준다. `broken_at`은 체인이 처음 어긋난
    행의 id — 그 전까지는 모두 맞았다는 뜻. 버전 41 이전 행(`record_hash IS NULL`)은 체인 대상이 아니라 건너뛴다.
    """
    rows = conn.execute(
        "SELECT id, actor_id, action, subject_type, subject_id, before_value, after_value, "
        "created_at, prev_hash, record_hash FROM audit_log WHERE record_hash IS NOT NULL ORDER BY id ASC"
    ).fetchall()
    expected_prev = GENESIS_HASH
    checked = 0
    for r in rows:
        if r["prev_hash"] != expected_prev:
            return {"ok": False, "checked": checked, "broken_at": r["id"]}
        recomputed = _chain_hash(r["prev_hash"], r["actor_id"], r["action"], r["subject_type"],
                                  r["subject_id"], r["before_value"], r["after_value"], r["created_at"])
        if recomputed != r["record_hash"]:
            return {"ok": False, "checked": checked, "broken_at": r["id"]}
        expected_prev = r["record_hash"]
        checked += 1
    return {"ok": True, "checked": checked, "broken_at": None}
