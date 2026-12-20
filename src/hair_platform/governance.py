"""거버넌스 장치(2026-12-17, 운영 표준 Stage D).

- 금지선(GOV-04) — 반드시 사람이 승인할 도구(approval='ask'), 에이전트가 건드릴 수 없는 자료(local_only), 고위험 에이전트(risk_tier=
  'high')를 카운슬(admin)이 정한다. 금지선에 오른 대상은 현장 화면의 설정 변경으로 풀 수 없고(`ensure_unlocked`), admin이 사유를 적고
  금지선을 먼저 내려야 한다. 누가 언제 정하고 내렸는지 남는다.
- 도구 출처·검토자(SEC-04) — 외부 도구(MCP·사용자 코드)는 출처와 검토한 사람을 남긴다. 분기 리뷰가 검토되지 않은 도구를 보여 준다.
- 벤더 계약 일곱 항목(GOV-05) — 모델 공급자마다 계약 확인 체크와 '협상할 수 없는 항목'을 남기면 위험 목록이 된다.
"""

from __future__ import annotations

import json
import sqlite3

VENDOR_ITEMS: list[tuple[str, str]] = [
    ("liability", "책임·면책 범위"),
    ("log_access", "기록 접근권"),
    ("change_notice", "변경 통지"),
    ("data_processing", "데이터 처리(개인정보면 처리위탁·국외 이전 포함)"),
    ("incident_notice", "사고 통지·협조"),
    ("exit", "반출과 종료"),
    ("subprocessors", "하위 처리자"),
]
RED_LINE_KINDS = {"tool": "사람 승인 필수 도구", "agent": "고위험 에이전트", "document": "지식 문서", "mailbox": "메일함",
                  "database": "사내 DB", "calendar": "캘린더"}
EXTERNAL_TOOL_KINDS = ("mcp_stdio", "mcp_remote", "custom_python")
# `data_policy.SOURCE_TABLES`와 같은 값 — 그 모듈이 이 모듈의 `ensure_unlocked`를 불러 순환을 피해 여기 둔다
_SOURCE_TABLES = {"document": "documents", "mailbox": "mail_inboxes", "database": "data_connections", "calendar": "calendar_feeds"}

# 결정권 매트릭스·겸임 확인(ACC-05·06)은 백서에서 폐지돼 화면과 기능을 뺐다(2026-12-19). 두 표는 예전에 적은 자료를 보존하려고 남긴다.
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


# 회사마다 처음에 정해 두기를 권하는 금지선(2026-12-19, 운영 표준 "설정은 네 가지"의 처음 값) — 이름에 이 낱말이 든 도구·에이전트·자료를
# 후보로 보인다. 저절로 올리지는 않는다(이름만 보고 고른 것이라 사람이 확인한다).
RED_LINE_STARTERS: list[tuple[str, str, tuple[str, ...]]] = [
    ("payment", "지급", ("지급", "송금", "결제", "정산", "payment", "payout")),
    ("contract", "계약", ("계약", "법무", "contract", "legal")),
    ("hiring", "채용·해고", ("채용", "해고", "인사", "감축", "hiring", "recruit")),
    ("customer", "고객에게 나가는 확정 안내", ("고객", "견적", "환불", "메일 발송", "메일발송", "customer", "refund")),
    ("privacy", "개인정보", ("개인정보", "주민", "급여", "인적사항", "privacy")),
]


def red_line_targets(conn: sqlite3.Connection) -> list[dict]:
    """금지선에 올릴 수 있는 대상의 이름 — 번호(id) 대신 이름으로 고른다. 이미 오른 것은 뺀다."""
    locked = {(r["kind"], r["ref_id"]) for r in red_lines(conn)}
    queries = [("tool", "SELECT id, name FROM tool_pool WHERE is_active = 1 ORDER BY name"),
               ("agent", "SELECT id, COALESCE(name, role_name) AS name FROM agent_pool WHERE status != 'deprecated' ORDER BY name")]
    queries += [(k, f"SELECT id, {'filename' if k == 'document' else 'name'} AS name FROM {t} ORDER BY 2") for k, t in _SOURCE_TABLES.items()]  # noqa: S608
    out = []
    for kind, sql in queries:
        try:
            rows = conn.execute(sql).fetchall()
        except sqlite3.OperationalError:
            continue
        out += [{"kind": kind, "kind_label": RED_LINE_KINDS[kind], "ref_id": r["id"], "name": r["name"] or f"#{r['id']}"}
                for r in rows if (kind, r["id"]) not in locked]
    return out


def red_line_starters(conn: sqlite3.Connection, targets: list[dict] | None = None, limit: int = 5) -> list[dict]:
    """추천 항목마다 — 이미 올린 수와 이름으로 찾은 후보."""
    targets = red_line_targets(conn) if targets is None else targets
    lines = red_lines(conn)

    def hit(x: dict, words: tuple[str, ...]) -> bool:
        return any(w in (x["name"] or "").lower() for w in words)

    out = []
    for key, label, words in RED_LINE_STARTERS:
        found = [t for t in targets if hit(t, words)]
        out.append({"key": key, "label": label, "set": sum(1 for x in lines if hit(x, words)), "candidates": found[:limit], "more": max(0, len(found) - limit)})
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
    # 4차(2026-12-19) — 일이 생길 때마다 다시 적는 것(event)과 분기마다 다시 보는 것(recheck_days). 앞서 적은 메모는 기록으로 남는다.
    {"key": "gov05_privacy", "clause": "GOV-05", "title": "개인정보 처리위탁·국외 이전",
     "how": "개인정보가 들어가면 어느 회사가 어느 나라에서 처리하는지 적고, 위탁 계약·처리방침·국외 이전 근거를 확인합니다. 확인 전에는 넣지 않습니다.",
     "when": "개인정보를 외부에 맡길 때"},
    {"key": "ppl04", "clause": "PPL-04", "title": "해고 고지·협의와 AI 관여 정도", "event": True,
     "how": "사업장이 걸친 법역의 고지·협의 의무를 확인하고(한국의 정리해고는 50일 전 통보와 협의), 감원 결정에 AI가 어디까지 관여했는지 적습니다.",
     "when": "감원을 검토할 때"},
    {"key": "ppl11", "clause": "PPL-11", "title": "사람 대신 에이전트로 채운 자리", "recheck_days": 90,
     "how": "뽑지 않고 에이전트로 채운 자리와 결정한 이유를 적고, 남은 구성원의 업무 범위와 감독 부하를 분기마다 확인합니다.",
     "when": "채용 대신 에이전트를 쓸 때"},
    {"key": "lcy11", "clause": "LCY-11", "title": "다른 부서·사업장으로 옮긴 에이전트", "event": True,
     "how": "받는 쪽에서 새 책임자를 정하고 기준선을 새로 재고 수습을 다시 거쳤는지 적습니다. 자율 등급은 물려받지 않습니다. 법역·고객 채널·사업장이 "
            "바뀌면 그 법역의 의무, AI 고지, 노사협의 대상 여부도 다시 봅니다.", "when": "확산할 때"},
    {"key": "gov06", "clause": "GOV-06", "title": "네 축 다시 판정", "recheck_days": 90,
     "how": "회사의 네 축(백서 5장)을 분기마다 다시 판정하고, 바뀐 축이 있으면 새로 켜야 할 조건을 확인합니다. 무엇이 바뀌었는지 적으세요.",
     "when": "분기마다"},
    # 5차(2026-12-20) — 추천 금지선은 이름만 보고 고른 후보라 저절로 올라가지 않는다(아래 RED_LINE_STARTERS). 후보가 있는데도
    # 아무도 보지 않은 채 비어 있으면 안 된다 — 검토 자체를 이 항목으로 요구한다(GOV-04).
    {"key": "gov04_red_lines", "clause": "GOV-04", "title": "추천 금지선 다섯 가지 검토",
     "how": "설정 화면의 추천 금지선 다섯 가지(지급·계약·채용해고·고객 확정 안내·개인정보)마다 후보를 살펴 올릴지 말지 정합니다. "
            "후보가 없으면 그대로 두어도 됩니다.", "when": "설치 뒤 한 번, 후보가 새로 보일 때마다"},
]


def org_checks(conn: sqlite3.Connection) -> list[dict]:
    stored = {r["key"]: dict(r) for r in conn.execute(
        "SELECT o.*, u.username AS checked_by_name FROM org_checks o LEFT JOIN users u ON u.id = o.checked_by")}
    v = vendors(conn)
    past = _org_check_history(conn)
    out = []
    for item in ORG_CHECKS:
        row = stored.get(item["key"])
        status = row["status"] if row else None
        note = row["note"] if row else None
        auto = False
        if item["key"] == "gov05_privacy" and status is None and not v["vendors"]:
            status, note, auto = "not_applicable", "외부 모델 공급자 없음", True
        if item["key"] == "gov05" and status is None:
            if not v["vendors"]:
                status, note, auto = "not_applicable", "외부 모델 공급자 없음", True
            elif not v["risks"]:
                status, note, auto = "done", "모든 공급자의 일곱 항목 확인", True
        if item["key"] == "gov04_red_lines" and status is None:
            starters = red_line_starters(conn)
            if not any(s["candidates"] for s in starters):
                status, note, auto = "not_applicable", "이름으로 찾을 후보가 없음", True
            elif all(s["set"] or not s["candidates"] for s in starters):
                status, note, auto = "done", "후보가 있던 항목을 모두 검토함", True
        # 분기마다 다시 보는 항목은 마지막 확인에서 90일이 지나면 다시 '확인할 때'가 된다('해당 없음'도 — 상황이 바뀔 수 있다)
        days = item.get("recheck_days")
        stale = bool(row and days and conn.execute("SELECT ? < datetime('now', ?)", (row["checked_at"], f"-{days} days")).fetchone()[0])
        out.append({**item, "stale": stale, "history": past.get(item["key"], [])[1:6], "status": status, "note": note, "checked_by_name": row["checked_by_name"] if row else None,
                    "checked_at": row["checked_at"] if row else None, "auto": auto})
    return out


def _org_check_history(conn: sqlite3.Connection) -> dict[str, list[dict]]:
    """항목마다 지금까지 적은 메모(최근 것부터) — 표에는 마지막 것만 남으므로 활동 기록에서 읽는다(보존 기간이 지나도 지우지 않는다)."""
    out: dict[str, list[dict]] = {}
    for r in conn.execute("SELECT l.after_value, l.created_at, u.username FROM audit_log l LEFT JOIN users u ON u.id = l.actor_id "
                          "WHERE l.action = 'org_check_recorded' ORDER BY l.id DESC"):
        a = json.loads(r["after_value"] or "{}")
        if a.get("status") in ("done", "not_applicable"):
            out.setdefault(a.get("key"), []).append({"status": a["status"], "note": a.get("note") or "", "at": r["created_at"], "by": r["username"]})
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
    audit.record(conn, actor_id, "org_check_recorded", "org_checks", None, after={"key": key, "status": status, "note": (note or "").strip()[:1000]})
    conn.commit()
    return org_checks(conn)
