"""거버넌스 장치(2026-12-17, 운영 표준 Stage D).

- 결정권 매트릭스(ACC-05) — 백서 12장 표의 결정마다 R(실행)·A(최종 책임, 1인)·C(협의)·I(통보)를 사람 이름으로 채운다. 빈칸을 경고한다.
- 겸임 확인(ACC-06) — QA(배치 승인·등급 올리기의 R)와 포트폴리오 오너(배치 승인의 A)를 한 사람이 맡으면, 분기마다 다른 사람이
  재인증·퇴역 근거를 확인했다는 기록을 남긴다.
- 금지선(GOV-04) — 반드시 사람이 승인할 도구(approval='ask'), 에이전트가 건드릴 수 없는 자료(local_only), 고위험 에이전트(risk_tier=
  'high')를 카운슬(admin)이 정한다. 금지선에 오른 대상은 현장 화면의 설정 변경으로 풀 수 없고(`ensure_unlocked`), admin이 사유를 적고
  금지선을 먼저 내려야 한다. 누가 언제 정하고 내렸는지 남는다.
- 도구 출처·검토자(SEC-04) — 외부 도구(MCP·사용자 코드)는 출처와 검토한 사람을 남긴다. 분기 리뷰가 검토되지 않은 도구를 보여 준다.
- 벤더 계약 일곱 항목(GOV-05) — 모델 공급자마다 계약 확인 체크와 '협상할 수 없는 항목'을 남기면 위험 목록이 된다.
"""

from __future__ import annotations

import json
import sqlite3

DECISIONS: list[tuple[str, str]] = [
    ("candidate", "업무를 에이전트화 후보로 올리기"),
    ("deploy", "에이전트 배치 승인"),
    ("level_up", "자율성 등급 올리기"),
    ("level_down", "자율성 등급 내리기·긴급 정지"),
    ("resume", "정지 해제·재개"),
    ("retire", "퇴역"),
    ("knowledge_long", "지식을 장기 티어로 승급"),
    ("red_line", "금지선 정책 변경"),
    ("workforce", "인력 재배치·감축"),
]
CELLS = {"R": "실행", "A": "최종 책임(1인)", "C": "협의", "I": "통보"}
OPTIONAL_CELLS = {("level_down", "C")}  # 백서 표에서 '없음(사후 보고)'인 칸

VENDOR_ITEMS: list[tuple[str, str]] = [
    ("liability", "책임·면책 범위"),
    ("log_access", "기록 접근권"),
    ("change_notice", "변경 통지"),
    ("data_processing", "데이터 처리"),
    ("incident_notice", "사고 통지·협조"),
    ("exit", "반출과 종료"),
    ("subprocessors", "하위 처리자"),
]
RED_LINE_KINDS = {"tool": "사람 승인 필수 도구", "agent": "고위험 에이전트", "document": "지식 문서", "mailbox": "메일함",
                  "database": "사내 DB", "calendar": "캘린더"}
EXTERNAL_TOOL_KINDS = ("mcp_stdio", "mcp_remote", "custom_python")
# `data_policy.SOURCE_TABLES`와 같은 값 — 그 모듈이 이 모듈의 `ensure_unlocked`를 불러 순환을 피해 여기 둔다
_SOURCE_TABLES = {"document": "documents", "mailbox": "mail_inboxes", "database": "data_connections", "calendar": "calendar_feeds"}

SCHEMA = """
CREATE TABLE IF NOT EXISTS decision_rights (
    decision TEXT NOT NULL,
    cell TEXT NOT NULL CHECK (cell IN ('R', 'A', 'C', 'I')),
    user_ids TEXT NOT NULL DEFAULT '[]',
    updated_by INTEGER,
    updated_at TEXT NOT NULL DEFAULT (datetime('now')),
    PRIMARY KEY (decision, cell)
);
CREATE TABLE IF NOT EXISTS concurrent_role_confirmations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    quarter TEXT NOT NULL,
    holder_id INTEGER NOT NULL,
    confirmed_by INTEGER NOT NULL,
    note TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS red_lines (
    kind TEXT NOT NULL,
    ref_id INTEGER NOT NULL,
    note TEXT NOT NULL DEFAULT '',
    set_by INTEGER,
    set_at TEXT NOT NULL DEFAULT (datetime('now')),
    PRIMARY KEY (kind, ref_id)
);
CREATE TABLE IF NOT EXISTS tool_provenance (
    tool_id INTEGER PRIMARY KEY,
    source_ref TEXT NOT NULL,
    reviewed_by INTEGER,
    reviewed_at TEXT NOT NULL DEFAULT (datetime('now')),
    note TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS org_checks (
    key TEXT PRIMARY KEY,
    status TEXT NOT NULL CHECK (status IN ('done', 'not_applicable')),
    note TEXT NOT NULL,
    checked_by INTEGER,
    checked_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS vendor_contracts (
    provider TEXT PRIMARY KEY,
    checked TEXT NOT NULL DEFAULT '[]',
    non_negotiable TEXT NOT NULL DEFAULT '[]',
    note TEXT NOT NULL DEFAULT '',
    updated_by INTEGER,
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);
"""


def ensure_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA)


def _names(conn: sqlite3.Connection, ids: list[int]) -> dict[int, str]:
    if not ids:
        return {}
    return {r[0]: r[1] for r in conn.execute(f"SELECT id, username FROM users WHERE id IN ({','.join('?' * len(ids))})", ids)}  # noqa: S608


def _quarter() -> str:
    from datetime import date

    d = date.today()
    return f"{d.year}-Q{(d.month - 1) // 3 + 1}"


# ---------------------------------------------------------------- ACC-05·06 결정권 매트릭스·겸임

def matrix(conn: sqlite3.Connection) -> dict:
    stored = {(r["decision"], r["cell"]): json.loads(r["user_ids"] or "[]") for r in conn.execute("SELECT * FROM decision_rights")}
    active = {r[0] for r in conn.execute("SELECT id FROM users WHERE is_active = 1")}
    names = _names(conn, sorted({u for ids in stored.values() for u in ids}))
    rows, blanks = [], []
    for key, label in DECISIONS:
        cells = {}
        for cell in CELLS:
            ids = [u for u in stored.get((key, cell), []) if u in active]
            cells[cell] = [{"user_id": u, "username": names.get(u)} for u in ids]
            if not ids and (key, cell) not in OPTIONAL_CELLS:
                blanks.append({"decision": key, "label": label, "cell": cell})
        rows.append({"decision": key, "label": label, "cells": cells})
    qa = {u for k in ("deploy", "level_up") for u in stored.get((k, "R"), []) if u in active}
    owner = {u for u in stored.get(("deploy", "A"), []) if u in active}
    holders = sorted(qa & owner)
    quarter = _quarter()
    confirmed = {r["holder_id"]: dict(r) for r in conn.execute(
        "SELECT c.holder_id, c.note, c.created_at, u.username AS confirmed_by_name FROM concurrent_role_confirmations c "
        "LEFT JOIN users u ON u.id = c.confirmed_by WHERE c.quarter = ?", (quarter,))}
    hn = _names(conn, holders)
    concurrent = [{"user_id": h, "username": hn.get(h), "confirmation": confirmed.get(h)} for h in holders]
    return {"rows": rows, "cells": CELLS, "blanks": blanks, "concurrent": concurrent, "quarter": quarter}


def set_cell(conn: sqlite3.Connection, actor_id: int, decision: str, cell: str, user_ids: list) -> dict:
    from hair_platform import audit

    if decision not in dict(DECISIONS) or cell not in CELLS:
        raise ValueError("bad_decision_cell")
    ids = list(dict.fromkeys(int(u) for u in user_ids if isinstance(u, int) and not isinstance(u, bool)))
    if cell == "A" and len(ids) > 1:
        raise ValueError("accountable_must_be_one")
    known = {r[0] for r in conn.execute(f"SELECT id FROM users WHERE is_active = 1 AND id IN ({','.join('?' * len(ids))})", ids)} if ids else set()  # noqa: S608
    if set(ids) - known:
        raise ValueError("unknown_user")
    before = conn.execute("SELECT user_ids FROM decision_rights WHERE decision = ? AND cell = ?", (decision, cell)).fetchone()
    conn.execute("INSERT INTO decision_rights (decision, cell, user_ids, updated_by) VALUES (?, ?, ?, ?) ON CONFLICT(decision, cell) "
                 "DO UPDATE SET user_ids = excluded.user_ids, updated_by = excluded.updated_by, updated_at = datetime('now')",
                 (decision, cell, json.dumps(ids), actor_id))
    audit.record(conn, actor_id, "decision_rights_set", "decision_rights", None,
                 before={"decision": decision, "cell": cell, "user_ids": json.loads(before[0]) if before else []},
                 after={"decision": decision, "cell": cell, "user_ids": ids})
    conn.commit()
    return matrix(conn)


def confirm_concurrent(conn: sqlite3.Connection, actor_id: int, holder_id: int, note: str) -> dict:
    """겸임자의 재인증·퇴역 근거를 다른 사람이 이번 분기에 확인했다는 기록(ACC-06)."""
    from hair_platform import audit

    if holder_id == actor_id:
        raise PermissionError("self_confirm_forbidden")
    text = (note or "").strip()
    if len(text) < 10:
        raise ValueError("confirmation_note_too_short")
    if holder_id not in {c["user_id"] for c in matrix(conn)["concurrent"]}:
        raise ValueError("not_concurrent_holder")
    conn.execute("INSERT INTO concurrent_role_confirmations (quarter, holder_id, confirmed_by, note) VALUES (?, ?, ?, ?)",
                 (_quarter(), holder_id, actor_id, text[:1000]))
    audit.record(conn, actor_id, "concurrent_role_confirmed", "users", holder_id, after={"quarter": _quarter(), "note": text[:200]})
    conn.commit()
    return matrix(conn)


# ---------------------------------------------------------------- GOV-04 금지선

def red_lines(conn: sqlite3.Connection) -> list[dict]:
    try:
        rows = conn.execute("SELECT r.*, u.username AS set_by_name FROM red_lines r LEFT JOIN users u ON u.id = r.set_by "
                            "ORDER BY r.kind, r.ref_id").fetchall()
    except sqlite3.OperationalError:
        return []
    out = []
    for r in rows:
        name = _target_name(conn, r["kind"], r["ref_id"])
        out.append({"kind": r["kind"], "kind_label": RED_LINE_KINDS.get(r["kind"], r["kind"]), "ref_id": r["ref_id"], "name": name,
                    "note": r["note"], "set_by_name": r["set_by_name"], "set_at": r["set_at"]})
    return out


def _target_name(conn: sqlite3.Connection, kind: str, ref_id: int) -> str | None:
    if kind == "tool":
        row = conn.execute("SELECT name FROM tool_pool WHERE id = ?", (ref_id,)).fetchone()
    elif kind == "agent":
        row = conn.execute("SELECT COALESCE(name, role_name) FROM agent_pool WHERE id = ?", (ref_id,)).fetchone()
    elif kind in _SOURCE_TABLES:
        col = "filename" if kind == "document" else "name"
        try:
            row = conn.execute(f"SELECT {col} FROM {_SOURCE_TABLES[kind]} WHERE id = ?", (ref_id,)).fetchone()  # noqa: S608
        except sqlite3.OperationalError:
            row = None
    else:
        row = None
    return row[0] if row else None


def is_locked(conn: sqlite3.Connection, kind: str, ref_id: int) -> bool:
    try:
        return conn.execute("SELECT 1 FROM red_lines WHERE kind = ? AND ref_id = ?", (kind, ref_id)).fetchone() is not None
    except sqlite3.OperationalError:
        return False


def ensure_unlocked(conn: sqlite3.Connection, kind: str, ref_id: int) -> None:
    """금지선에 오른 대상을 푸는 방향의 설정 변경을 막는다 — 금지선을 먼저 내려야 한다(admin, 사유 필수)."""
    if is_locked(conn, kind, ref_id):
        raise ValueError("red_line_locked")


def add_red_line(conn: sqlite3.Connection, actor_id: int, kind: str, ref_id: int, note: str) -> list[dict]:
    """금지선에 올리고 그 상태를 바로 적용한다 — 도구는 사람 승인 필수, 자료는 로컬 모델만, 에이전트는 고위험."""
    from hair_platform import audit

    if kind not in RED_LINE_KINDS:
        raise ValueError("bad_red_line_kind")
    if _target_name(conn, kind, ref_id) is None:
        raise LookupError("red_line_target_not_found")
    text = (note or "").strip()
    if len(text) < 5:
        raise ValueError("red_line_note_required")
    if kind == "tool":
        conn.execute("UPDATE tool_pool SET approval = 'ask' WHERE id = ?", (ref_id,))
    elif kind == "agent":
        conn.execute("UPDATE agent_pool SET risk_tier = 'high' WHERE id = ?", (ref_id,))
    else:
        conn.execute(f"UPDATE {_SOURCE_TABLES[kind]} SET local_only = 1 WHERE id = ?", (ref_id,))  # noqa: S608
    conn.execute("INSERT INTO red_lines (kind, ref_id, note, set_by) VALUES (?, ?, ?, ?) ON CONFLICT(kind, ref_id) DO UPDATE SET "
                 "note = excluded.note, set_by = excluded.set_by, set_at = datetime('now')", (kind, ref_id, text[:500], actor_id))
    audit.record(conn, actor_id, "red_line_added", kind, ref_id, after={"note": text[:500]})
    conn.commit()
    return red_lines(conn)


def remove_red_line(conn: sqlite3.Connection, actor_id: int, kind: str, ref_id: int, reason: str) -> list[dict]:
    from hair_platform import audit

    text = (reason or "").strip()
    if len(text) < 10:
        raise ValueError("red_line_reason_required")
    row = conn.execute("SELECT * FROM red_lines WHERE kind = ? AND ref_id = ?", (kind, ref_id)).fetchone()
    if row is None:
        raise LookupError("red_line_not_found")
    conn.execute("DELETE FROM red_lines WHERE kind = ? AND ref_id = ?", (kind, ref_id))
    audit.record(conn, actor_id, "red_line_removed", kind, ref_id, before={"note": row["note"], "set_by": row["set_by"]},
                 after={"reason": text[:500]})
    conn.commit()
    return red_lines(conn)


# ---------------------------------------------------------------- SEC-04 도구 출처·검토자

def tool_provenance(conn: sqlite3.Connection) -> list[dict]:
    """외부 도구마다 출처·검토자. 검토되지 않은 것은 `reviewed=False`."""
    rows = conn.execute(
        "SELECT t.id, t.name, t.kind, t.is_active, p.source_ref, p.reviewed_at, p.note, u.username AS reviewed_by_name "
        "FROM tool_pool t LEFT JOIN tool_provenance p ON p.tool_id = t.id LEFT JOIN users u ON u.id = p.reviewed_by "
        f"WHERE t.kind IN ({','.join('?' * len(EXTERNAL_TOOL_KINDS))}) ORDER BY t.id", EXTERNAL_TOOL_KINDS).fetchall()  # noqa: S608
    return [{**dict(r), "reviewed": r["source_ref"] is not None} for r in rows]


def review_tool(conn: sqlite3.Connection, actor_id: int, tool_id: int, source_ref: str, note: str = "") -> dict:
    from hair_platform import audit

    if conn.execute("SELECT 1 FROM tool_pool WHERE id = ?", (tool_id,)).fetchone() is None:
        raise LookupError("tool_not_found")
    src = (source_ref or "").strip()
    if len(src) < 3:
        raise ValueError("tool_source_required")
    conn.execute("INSERT INTO tool_provenance (tool_id, source_ref, reviewed_by, note) VALUES (?, ?, ?, ?) ON CONFLICT(tool_id) DO UPDATE SET "
                 "source_ref = excluded.source_ref, reviewed_by = excluded.reviewed_by, note = excluded.note, reviewed_at = datetime('now')",
                 (tool_id, src[:500], actor_id, (note or "").strip()[:500]))
    audit.record(conn, actor_id, "tool_provenance_reviewed", "tool_pool", tool_id, after={"source_ref": src[:500]})
    conn.commit()
    return {"tool_id": tool_id, "source_ref": src[:500], "reviewed": True}


# ---------------------------------------------------------------- GOV-05 벤더 계약 일곱 항목

def vendors(conn: sqlite3.Connection) -> dict:
    """외부(클라우드) 모델 공급자마다 일곱 항목 확인 상태. 확인하지 않았거나 협상할 수 없다고 표시한 항목이 위험 목록이다."""
    providers = [r[0] for r in conn.execute("SELECT DISTINCT provider FROM model_registry WHERE provider != 'ollama' ORDER BY provider")]
    stored = {r["provider"]: r for r in conn.execute("SELECT * FROM vendor_contracts")}
    out, risks = [], []
    for p in sorted(set(providers) | set(stored)):
        r = stored.get(p)
        checked = set(json.loads(r["checked"])) if r else set()
        fixed = set(json.loads(r["non_negotiable"])) if r else set()
        items = [{"key": k, "label": label, "checked": k in checked, "non_negotiable": k in fixed} for k, label in VENDOR_ITEMS]
        for it in items:
            if not it["checked"] or it["non_negotiable"]:
                risks.append({"provider": p, "item": it["label"], "why": "협상할 수 없음" if it["non_negotiable"] else "확인하지 않음"})
        out.append({"provider": p, "items": items, "note": r["note"] if r else "", "updated_at": r["updated_at"] if r else None})
    return {"vendors": out, "risks": risks, "items": [{"key": k, "label": label} for k, label in VENDOR_ITEMS]}


def set_vendor(conn: sqlite3.Connection, actor_id: int, provider: str, checked: list, non_negotiable: list, note: str = "") -> dict:
    from hair_platform import audit

    keys = {k for k, _ in VENDOR_ITEMS}
    p = (provider or "").strip()[:100]
    if not p:
        raise ValueError("vendor_provider_required")
    c = sorted({str(k) for k in checked or []} & keys)
    n = sorted({str(k) for k in non_negotiable or []} & keys)
    conn.execute("INSERT INTO vendor_contracts (provider, checked, non_negotiable, note, updated_by) VALUES (?, ?, ?, ?, ?) "
                 "ON CONFLICT(provider) DO UPDATE SET checked = excluded.checked, non_negotiable = excluded.non_negotiable, "
                 "note = excluded.note, updated_by = excluded.updated_by, updated_at = datetime('now')",
                 (p, json.dumps(c), json.dumps(n), (note or "").strip()[:1000], actor_id))
    audit.record(conn, actor_id, "vendor_contract_checked", "vendor_contracts", None, after={"provider": p, "checked": c, "non_negotiable": n})
    conn.commit()
    return vendors(conn)


# ---------------------------------------------------------------- 조직이 확인할 몫(2026-12-17, 운영 표준 — 소프트웨어가 대신할 수 없는 조항)
# 도구가 자동으로 지키는 조항(본인 승인 금지·수습 중 자동 실행 금지 등)과 달리, 아래는 사람이 확인해야 한다. 확인했거나 해당이
# 없다는 판단을 메모와 함께 남기면 체크된다. GOV-05는 벤더 계약 기록에서 저절로 체크된다.
ORG_CHECKS: list[dict] = [
    {"key": "sec07", "clause": "SEC-07", "title": "망분리·망 보안 규정 확인",
     "how": "금융회사·공공기관이면 에이전트 도입 전에 지금의 망분리·망 보안 규정 안에서 허용되는지 확인합니다.", "when": "금융·공공"},
    {"key": "ppl03", "clause": "PPL-03", "title": "노사협의회 협의 사항 확인",
     "how": "상시 30명 이상 한국 사업장이면 에이전트 도입과 업무 측정 도구 도입이 노사협의회 협의 사항인지 확인합니다.", "when": "한국 사업장"},
    {"key": "ppl02", "clause": "PPL-02", "title": "인력 영향 소통 순서",
     "how": "결정된 것과 안 된 것을 나눠 알림 → 재배치 경로 → 지식 이전 요청 순서로 소통합니다.", "when": "인력 영향이 있을 때"},
    {"key": "ppl10", "clause": "PPL-10", "title": "위임과 검증 교육",
     "how": "모든 구성원이 일을 맡기는 문장 쓰기와 결과를 확인하는 법(①층 역량)을 익히게 합니다.", "when": "기본"},
    {"key": "gov05", "clause": "GOV-05", "title": "벤더 계약 일곱 항목",
     "how": "외부 모델 공급자마다 계약 일곱 항목을 확인하고, 협상할 수 없는 항목은 위험 목록에 올립니다(아래 '벤더 계약').",
     "when": "외부 벤더 사용 시"},
]


def org_checks(conn: sqlite3.Connection) -> list[dict]:
    stored = {r["key"]: dict(r) for r in conn.execute(
        "SELECT o.*, u.username AS checked_by_name FROM org_checks o LEFT JOIN users u ON u.id = o.checked_by")}
    v = vendors(conn)
    out = []
    for item in ORG_CHECKS:
        row = stored.get(item["key"])
        status = row["status"] if row else None
        note = row["note"] if row else None
        auto = False
        if item["key"] == "gov05" and status is None:
            if not v["vendors"]:
                status, note, auto = "not_applicable", "외부 모델 공급자 없음", True
            elif not v["risks"]:
                status, note, auto = "done", "모든 공급자의 일곱 항목 확인", True
        out.append({**item, "status": status, "note": note, "checked_by_name": row["checked_by_name"] if row else None,
                    "checked_at": row["checked_at"] if row else None, "auto": auto})
    return out


def check_org_item(conn: sqlite3.Connection, actor_id: int, key: str, status: str, note: str) -> list[dict]:
    from hair_platform import audit

    if key not in {i["key"] for i in ORG_CHECKS}:
        raise ValueError("bad_org_check")
    if status not in ("done", "not_applicable", "clear"):
        raise ValueError("bad_org_check_status")
    if status == "clear":
        conn.execute("DELETE FROM org_checks WHERE key = ?", (key,))
    else:
        text = (note or "").strip()
        if len(text) < 5:
            raise ValueError("org_check_note_required")
        conn.execute("INSERT INTO org_checks (key, status, note, checked_by) VALUES (?, ?, ?, ?) ON CONFLICT(key) DO UPDATE SET "
                     "status = excluded.status, note = excluded.note, checked_by = excluded.checked_by, checked_at = datetime('now')",
                     (key, status, text[:1000], actor_id))
    audit.record(conn, actor_id, "org_check_recorded", "org_checks", None, after={"key": key, "status": status, "note": (note or "")[:200]})
    conn.commit()
    return org_checks(conn)
