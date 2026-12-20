"""가치 가설 카드(2026-12-17, 운영 표준 VAL-01·03).

파이프라인(자동화 후보)마다 가치 가설 한 장 — 가치 원천, 지표, 기준선, 목표와 기한, 손절 기준, 되돌리는 방법. 카드 없이도
실행은 된다(탐색은 막지 않는다). 회사 목표에 이을 때 빈칸이 있으면 알리고(2026-12-19 전에는 막았다), 낮은 위험 자동 승인은 카드가
다 채워져 있어야 켤 수 있다(`require_complete`). 손절 기준은 검증 전에 문서로 남기는 것이 핵심이라, 바꿀 때마다 전·후 값이 감사
기록에 남는다(나중에 기준을 슬쩍 낮췄는지 확인할 수 있게).
"""

from __future__ import annotations

import sqlite3

from hair_platform import audit

FIELDS: dict[str, str] = {
    "value_source": "가치 원천",
    "metric": "지표",
    "baseline": "기준선",
    "target": "목표",
    "deadline": "기한",
    "stop_rule": "손절 기준",
    "rollback": "되돌리는 방법",
}

# 비어 있어도 카드는 다 채운 것으로 본다(2026-12-19, 권장 조항) — 시작 조건 세 가지(VAL-09)와 후보를 견준 점수(VAL-02).
OPTIONAL: dict[str, str] = {"start_check": "시작 조건", "candidate_note": "후보 비교"}
_ALL = (*FIELDS, *OPTIONAL)
EMPTY_AT_FIRST_RUN = "value_card_empty_first_run"
NOTICE_DAYS = 30

SCHEMA = """
CREATE TABLE IF NOT EXISTS value_hypotheses (
    template_id INTEGER PRIMARY KEY,
    value_source TEXT NOT NULL DEFAULT '',
    metric TEXT NOT NULL DEFAULT '',
    baseline TEXT NOT NULL DEFAULT '',
    target TEXT NOT NULL DEFAULT '',
    deadline TEXT NOT NULL DEFAULT '',
    stop_rule TEXT NOT NULL DEFAULT '',
    rollback TEXT NOT NULL DEFAULT '',
    updated_by INTEGER,
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);
"""


def ensure_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA)


def get(conn: sqlite3.Connection, template_id: int) -> dict:
    ensure_schema(conn)
    row = conn.execute("SELECT * FROM value_hypotheses WHERE template_id = ?", (template_id,)).fetchone()
    card = {k: (row[k] if row else "") for k in FIELDS}
    missing = [FIELDS[k] for k, v in card.items() if not str(v).strip()]
    extra = {k: (row[k] if row else "") for k in OPTIONAL}
    return {"template_id": template_id, **card, **extra, "complete": not missing, "missing": missing,
            "updated_at": row["updated_at"] if row else None, "stop_rule_history": _stop_rule_history(conn, template_id)}


def _stop_rule_history(conn: sqlite3.Connection, template_id: int) -> list[dict]:
    import json

    out = []
    for r in conn.execute("SELECT l.before_value, l.after_value, l.created_at, u.username FROM audit_log l "
                          "LEFT JOIN users u ON u.id = l.actor_id WHERE l.action = 'value_hypothesis_saved' "
                          "AND l.subject_type = 'pipeline_template' AND l.subject_id = ? ORDER BY l.id", (template_id,)):
        b, a = json.loads(r["before_value"] or "{}"), json.loads(r["after_value"] or "{}")
        if "stop_rule" in a and b.get("stop_rule") != a.get("stop_rule"):
            out.append({"before": b.get("stop_rule") or "", "after": a["stop_rule"], "at": r["created_at"], "by": r["username"]})
    return out


def save(conn: sqlite3.Connection, actor_id: int, template_id: int, values: dict) -> dict:
    """바뀐 칸만 갱신한다(커밋 포함). 각 칸은 1000자까지."""
    if conn.execute("SELECT 1 FROM pipeline_templates WHERE id = ?", (template_id,)).fetchone() is None:
        raise LookupError("pipeline_template_not_found")
    ensure_schema(conn)
    before = {k: v for k, v in get(conn, template_id).items() if k in _ALL}
    after = {**before, **{k: str(values[k] or "").strip()[:1000] for k in _ALL if k in values}}
    changed = {k for k in _ALL if before[k] != after[k]}
    if not changed:
        return get(conn, template_id)
    conn.execute(
        "INSERT INTO value_hypotheses (template_id, " + ", ".join(_ALL) + ", updated_by) VALUES (?, " + ", ".join("?" * len(_ALL)) +
        ", ?) ON CONFLICT(template_id) DO UPDATE SET " + ", ".join(f"{k} = excluded.{k}" for k in _ALL) +
        ", updated_by = excluded.updated_by, updated_at = datetime('now')",
        (template_id, *(after[k] for k in _ALL), actor_id))
    audit.record(conn, actor_id, "value_hypothesis_saved", "pipeline_template", template_id,
                 before={k: before[k] for k in changed}, after={k: after[k] for k in changed})
    conn.commit()
    return get(conn, template_id)


def require_complete(conn: sqlite3.Connection, template_id: int, what: str) -> None:
    """베팅 단계로 넘어가기 전 — 카드가 비었으면 ValueError(사람이 읽을 글)."""
    card = get(conn, template_id)
    if not card["complete"]:
        raise ValueError(f"{what} 전에 이 파이프라인의 가치 가설 카드를 채우세요 — 빠진 칸: {', '.join(card['missing'])}")


# ---------------------------------------------------------------- 첫 실행 때 한 번 알림(VAL-01, 2026-12-19)

def note_first_run(conn: sqlite3.Connection, actor_id: int, template_id: int) -> None:
    """이 파이프라인의 첫 실행인데 카드가 비었으면 그 사실을 한 번 남긴다(커밋하지 않는다) — 인박스 카드의 근거. 실행은 막지 않는다."""
    if conn.execute("SELECT COUNT(*) FROM (SELECT 1 FROM pipeline_runs WHERE pipeline_template_id = ? LIMIT 2)", (template_id,)).fetchone()[0] == 1 \
            and not get(conn, template_id)["complete"]:
        audit.record(conn, actor_id, EMPTY_AT_FIRST_RUN, "pipeline_template", template_id)


def inbox_items(conn: sqlite3.Connection, user_id: int, role: str) -> list[dict]:
    """처음 쓴 파이프라인의 카드가 아직 비었다 — 파이프라인 담당자(카드를 고칠 수 있는 관리자·매니저일 때)에게, 아니면 관리자에게."""
    if role not in ("admin", "manager"):
        return []
    out = []
    for r in conn.execute("SELECT t.id, t.name, t.owner_id, u.role, u.is_active FROM audit_log l JOIN pipeline_templates t ON t.id = l.subject_id "
                          "LEFT JOIN users u ON u.id = t.owner_id WHERE l.action = ? AND t.is_active = 1 AND l.created_at >= datetime('now', ?) "
                          "GROUP BY t.id ORDER BY t.id", (EMPTY_AT_FIRST_RUN, f"-{NOTICE_DAYS} days")).fetchall():
        owner_can = bool(r["is_active"]) and r["role"] in ("admin", "manager")
        if (r["owner_id"] == user_id) if owner_can else role == "admin":
            missing = get(conn, r["id"])["missing"]
            if missing:
                out.append({"type": "value_card_empty", "template_id": r["id"], "template_name": r["name"], "missing": missing})
    return out
