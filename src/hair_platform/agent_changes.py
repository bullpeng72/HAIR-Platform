"""Agent 설정 변경 기록·전후 품질·되돌리기(2026-11-29, AI Agent 관점 Phase D).

지금까지 Agent의 역할/인격·모델·파인튜닝·도구 연결을 바꾸면 활동 기록에 바뀌기 전·후 값만 남았다 — 그 변경 뒤 결과가
좋아졌는지 알 수 없었고, 되돌리려면 예전 값을 찾아 손으로 다시 입력해야 했다. 파이프라인 단계의 "변경 기록"
(`process_learning.list_changes`)과 같은 방식으로:

- 변경 한 건마다 바뀐 항목의 전·후 값을 남긴다(값이 실제로 바뀐 경우만).
- 변경 전 30일과 변경 후(다음 변경까지, 최대 30일) 그 Agent가 쓴 결과물의 지표를 비교한다 — 결재 승인률(승인/(승인+반려))과
  자동 평가 TCR 평균. 양쪽 모두 결과물이 3건 이상일 때만 "좋아짐/나빠짐/비슷함"으로 판정한다.
- 되돌리기: 그 변경 뒤 같은 항목이 다시 바뀌지 않았을 때만 바꾸기 전 값으로 되돌린다(되돌리기도 한 건의 변경으로 남는다).
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta, timezone

EFFECT_WINDOW_DAYS = 30
MIN_EFFECT_SAMPLE = 3
KINDS = {"persona": "역할/인격", "model": "모델", "tuning": "파인튜닝", "tool_link": "도구 연결", "tool_unlink": "도구 해제",
         "agent_skill_link": "스킬 연결", "agent_skill_unlink": "스킬 해제", "revert": "되돌리기"}
FIELD_LABELS = {"goal": "목표", "backstory": "배경", "expected_output": "기대 산출물", "llm_provider": "모델 제공자",
                "llm_model": "모델", "mcp_servers": "MCP 서버", "tuning_config": "파인튜닝", "tool_pool_id": "도구"}

SCHEMA = """
CREATE TABLE IF NOT EXISTS agent_changes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    agent_id INTEGER NOT NULL,
    kind TEXT NOT NULL,
    summary TEXT NOT NULL,
    before_value TEXT,
    after_value TEXT,
    actor_id INTEGER NOT NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    reverted_by INTEGER
);
CREATE INDEX IF NOT EXISTS idx_agent_changes_agent ON agent_changes(agent_id, id);
"""


def ensure_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA)


def record(conn: sqlite3.Connection, actor_id: int, agent_id: int, kind: str, before: dict, after: dict) -> int | None:
    """바뀐 항목만 남긴다(커밋은 호출자). 바뀐 게 없거나 표가 아직 없으면 None."""
    changed = [k for k in after if before.get(k) != after.get(k)]
    if not changed:
        return None
    if kind in ("tool_link", "tool_unlink"):
        tool = conn.execute("SELECT name FROM tool_pool WHERE id = ?", (after.get("tool_pool_id") or before.get("tool_pool_id"),)).fetchone()
        summary = f"{KINDS[kind]} — {tool[0] if tool else '삭제된 도구'}"
    elif kind in ("agent_skill_link", "agent_skill_unlink"):
        diff = (set(after.get("skill_tags") or []) - set(before.get("skill_tags") or [])) | \
               (set(before.get("skill_tags") or []) - set(after.get("skill_tags") or []))
        summary = f"{KINDS[kind]} — " + ", ".join(sorted(diff))
    else:
        summary = f"{KINDS.get(kind, kind)} — " + ", ".join(str(FIELD_LABELS.get(k) or k) for k in changed)
    try:
        cur = conn.execute(
            "INSERT INTO agent_changes (agent_id, kind, summary, before_value, after_value, actor_id) VALUES (?, ?, ?, ?, ?, ?)",
            (agent_id, kind, summary, json.dumps({k: before.get(k) for k in changed}, ensure_ascii=False),
             json.dumps({k: after.get(k) for k in changed}, ensure_ascii=False), actor_id),
        )
    except sqlite3.OperationalError:
        return None
    _worse_cache.clear()  # 새 변경 — 나빠짐 판정을 다시 센다
    return cur.lastrowid


def _ts(v: str | None) -> datetime | None:
    try:
        return datetime.strptime(v, "%Y-%m-%d %H:%M:%S") if v else None
    except ValueError:
        return None


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)  # SQLite datetime('now')와 같은 UTC 기준


def _fmt(d: datetime) -> str:
    return d.strftime("%Y-%m-%d %H:%M:%S")


def window_summary(conn: sqlite3.Connection, agent_id: int, start: str, end: str) -> dict:
    """이 기간에 이 Agent가 쓴 결과물 — 수, 결재 승인률, 자동 평가 TCR 평균."""
    rows = conn.execute(
        "SELECT d.id, d.status, (SELECT e.tcr FROM agent_evaluations e WHERE e.deliverable_id = d.id ORDER BY e.id DESC LIMIT 1) AS tcr "
        "FROM deliverables d WHERE d.author_type = 'agent' AND d.author_id = ? AND d.created_at >= ? AND d.created_at < ?",
        (agent_id, start, end),
    ).fetchall()
    decided = [r for r in rows if r["status"] in ("approved", "rejected")]
    tcrs = [r["tcr"] for r in rows if r["tcr"] is not None]
    return {
        "results": len(rows),
        "decided": len(decided),
        "approval_rate": round(sum(1 for r in decided if r["status"] == "approved") / len(decided), 3) if decided else None,
        "avg_tcr": round(sum(tcrs) / len(tcrs), 1) if tcrs else None,
    }


def verdict(before: dict, after: dict) -> dict:
    nb, na = before["results"], after["results"]
    if nb < MIN_EFFECT_SAMPLE or na < MIN_EFFECT_SAMPLE:
        return {"label": "표본 부족", "level": "muted", "note": f"결과물 전 {nb}건 · 후 {na}건(각 {MIN_EFFECT_SAMPLE}건 이상 필요)"}
    score, parts = 0.0, []
    if before["approval_rate"] is not None and after["approval_rate"] is not None:
        score += after["approval_rate"] - before["approval_rate"]
        parts.append(f"승인률 {round(before['approval_rate'] * 100)}% → {round(after['approval_rate'] * 100)}%")
    if before["avg_tcr"] is not None and after["avg_tcr"] is not None:
        score += (after["avg_tcr"] - before["avg_tcr"]) / 100
        parts.append(f"자동 평가(TCR) {before['avg_tcr']} → {after['avg_tcr']}")
    if not parts:
        return {"label": "비교할 지표 없음", "level": "muted", "note": "결재·자동 평가 기록이 없습니다"}
    if score >= 0.1:
        return {"label": "좋아짐", "level": "ok", "note": " · ".join(parts)}
    if score <= -0.1:
        return {"label": "나빠짐", "level": "warn", "note": " · ".join(parts)}
    return {"label": "비슷함", "level": "muted", "note": " · ".join(parts)}


def list_changes(conn: sqlite3.Connection, agent_id: int, limit: int = 30) -> list[dict]:
    """최신순 — 변경마다 그 전 30일과 그 뒤(다음 변경까지, 최대 30일) 결과물 지표와 판정."""
    try:
        rows = conn.execute(
            "SELECT c.*, u.username AS actor_name FROM agent_changes c LEFT JOIN users u ON u.id = c.actor_id "
            "WHERE c.agent_id = ? ORDER BY c.id DESC LIMIT ?", (agent_id, limit)).fetchall()
    except sqlite3.OperationalError:
        return []
    now = _now()
    ordered = sorted(rows, key=lambda r: r["id"])
    next_at = {r["id"]: _ts(ordered[i + 1]["created_at"]) for i, r in enumerate(ordered) if i + 1 < len(ordered)}
    out = []
    for r in rows:
        at = _ts(r["created_at"]) or now
        end = min(next_at.get(r["id"]) or now, at + timedelta(days=EFFECT_WINDOW_DAYS), now)
        before = window_summary(conn, agent_id, _fmt(at - timedelta(days=EFFECT_WINDOW_DAYS)), _fmt(at))
        after = window_summary(conn, agent_id, _fmt(at), _fmt(max(end, at)))
        out.append({
            "id": r["id"], "kind": r["kind"], "kind_label": KINDS.get(r["kind"], r["kind"]), "summary": r["summary"],
            "actor_name": r["actor_name"], "created_at": r["created_at"],
            "before_value": json.loads(r["before_value"]) if r["before_value"] else None,
            "after_value": json.loads(r["after_value"]) if r["after_value"] else None,
            "reverted_by": r["reverted_by"],
            "revertible": r["reverted_by"] is None and r["kind"] != "revert",
            "before": before, "after": after, "verdict": verdict(before, after),
            # 변경 전후 테스트(2026-11-29, Phase B) — 저장한 테스트 요청이 있으면 직전·직후 테스트 요약.
            "tests": _tests_around(conn, agent_id, r["created_at"], next_at.get(r["id"])),
        })
    return out


def _tests_around(conn: sqlite3.Connection, agent_id: int, at: str, until: datetime | None) -> dict | None:
    from hair_platform import agent_tests

    return agent_tests.around(conn, agent_id, at, _fmt(until) if until else None)


def _current(conn: sqlite3.Connection, agent_id: int) -> dict:
    a = conn.execute("SELECT * FROM agent_pool WHERE id = ?", (agent_id,)).fetchone()
    if a is None:
        raise LookupError("agent_not_found")
    return {"goal": a["goal"], "backstory": a["backstory"], "expected_output": a["expected_output"],
            "llm_provider": a["llm_provider"], "llm_model": a["llm_model"],
            "mcp_servers": json.loads(a["mcp_servers"]) if a["mcp_servers"] else [],
            "tuning_config": json.loads(a["tuning_config"]) if a["tuning_config"] else {}}


def purge_agent(conn: sqlite3.Connection, agent_id: int) -> None:
    try:
        conn.execute("DE" "LETE FROM agent_changes WHERE agent_id = ?", (agent_id,))
    except sqlite3.OperationalError:
        pass


# ------------------------------------------------------------------ 스킬 변경 기록(2026-11-29, AI Agent 2차 분석 Phase B)
# 스킬의 설명·출력 형식·예시·제약사항·포함 스킬은 그 스킬을 가진 **모든** Agent의 지시문에 들어간다. 예전엔 바꾸면 활동 기록에
# 이름·설명만 남아, 무엇이 바뀌었는지·그 뒤 결과가 나아졌는지·되돌리기가 없었다. Agent 변경 기록과 같은 방식 — 지표는 그 스킬을
# 가진 Agent들이 쓴 결과물.
SKILL_FIELD_LABELS = {"description": "설명", "default_tool_pool_ids": "기본 도구", "show_in_conversation": "대화 노출",
                      "category": "분류", "output_format": "출력 형식", "examples": "예시", "constraints": "제약사항",
                      "history_mode": "이전 대화 사용", "use_attachments": "첨부 사용", "includes": "포함 스킬"}
_SKILL_JSON_FIELDS = ("default_tool_pool_ids", "includes")

SKILL_SCHEMA = """
CREATE TABLE IF NOT EXISTS skill_changes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    skill_id INTEGER NOT NULL,
    summary TEXT NOT NULL,
    before_value TEXT,
    after_value TEXT,
    actor_id INTEGER NOT NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    reverted_by INTEGER
);
CREATE INDEX IF NOT EXISTS idx_skill_changes_skill ON skill_changes(skill_id, id);
"""


def ensure_skill_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(SKILL_SCHEMA)


def _skill_value(key: str, raw):
    """저장값 → 비교·화면·되돌리기용 값(JSON 열은 목록, 첨부 사용은 참/거짓)."""
    if key in _SKILL_JSON_FIELDS:
        try:
            return json.loads(raw) if raw else []
        except ValueError:
            return raw
    if key in ("use_attachments", "show_in_conversation") and raw is not None:
        return bool(raw)
    return raw


def record_skill(conn: sqlite3.Connection, actor_id: int, before_row, after_row) -> int | None:
    """스킬 저장 직후(커밋은 호출자) — 실제로 바뀐 항목만."""
    keys = [k for k in SKILL_FIELD_LABELS if k in before_row.keys()]
    before = {k: _skill_value(k, before_row[k]) for k in keys}
    after = {k: _skill_value(k, after_row[k]) for k in keys}
    changed = [k for k in keys if before[k] != after[k]]
    if not changed:
        return None
    summary = f"스킬 '{after_row['name']}' — " + ", ".join(SKILL_FIELD_LABELS[k] for k in changed)
    try:
        cur = conn.execute(
            "INSERT INTO skill_changes (skill_id, summary, before_value, after_value, actor_id) VALUES (?, ?, ?, ?, ?)",
            (after_row["id"], summary, json.dumps({k: before[k] for k in changed}, ensure_ascii=False),
             json.dumps({k: after[k] for k in changed}, ensure_ascii=False), actor_id))
    except sqlite3.OperationalError:
        return None
    return cur.lastrowid


def skill_agent_ids(conn: sqlite3.Connection, skill_name: str) -> list[int]:
    out = []
    for r in conn.execute("SELECT id, skill_tags FROM agent_pool"):
        try:
            if skill_name in json.loads(r["skill_tags"] or "[]"):
                out.append(r["id"])
        except ValueError:
            continue
    return out


def _skill_window(conn: sqlite3.Connection, agent_ids: list[int], start: str, end: str) -> dict:
    if not agent_ids:
        return {"results": 0, "decided": 0, "approval_rate": None, "avg_tcr": None}
    totals = {"results": 0, "decided": 0, "approved": 0, "tcr_sum": 0.0, "tcr_n": 0}
    for aid in agent_ids:
        w = window_summary(conn, aid, start, end)
        totals["results"] += w["results"]
        totals["decided"] += w["decided"]
        if w["approval_rate"] is not None:
            totals["approved"] += round(w["approval_rate"] * w["decided"])
        if w["avg_tcr"] is not None:
            n = w["results"]
            totals["tcr_sum"] += w["avg_tcr"] * n
            totals["tcr_n"] += n
    return {"results": totals["results"], "decided": totals["decided"],
            "approval_rate": round(totals["approved"] / totals["decided"], 3) if totals["decided"] else None,
            "avg_tcr": round(totals["tcr_sum"] / totals["tcr_n"], 1) if totals["tcr_n"] else None}


def list_skill_changes(conn: sqlite3.Connection, skill_id: int, limit: int = 30) -> list[dict]:
    try:
        rows = conn.execute(
            "SELECT c.*, u.username AS actor_name FROM skill_changes c LEFT JOIN users u ON u.id = c.actor_id "
            "WHERE c.skill_id = ? ORDER BY c.id DESC LIMIT ?", (skill_id, limit)).fetchall()
    except sqlite3.OperationalError:
        return []
    skill = conn.execute("SELECT name FROM skill_pool WHERE id = ?", (skill_id,)).fetchone()
    agents = skill_agent_ids(conn, skill["name"]) if skill else []
    now = _now()
    ordered = sorted(rows, key=lambda r: r["id"])
    next_at = {r["id"]: _ts(ordered[i + 1]["created_at"]) for i, r in enumerate(ordered) if i + 1 < len(ordered)}
    out = []
    for r in rows:
        at = _ts(r["created_at"]) or now
        end = min(next_at.get(r["id"]) or now, at + timedelta(days=EFFECT_WINDOW_DAYS), now)
        before = _skill_window(conn, agents, _fmt(at - timedelta(days=EFFECT_WINDOW_DAYS)), _fmt(at))
        after = _skill_window(conn, agents, _fmt(at), _fmt(max(end, at)))
        is_revert = r["summary"].startswith("되돌리기 — ")
        out.append({
            "id": r["id"], "kind": "revert" if is_revert else "skill", "kind_label": "되돌리기" if is_revert else "스킬",
            "summary": r["summary"], "actor_name": r["actor_name"], "created_at": r["created_at"],
            "before_value": json.loads(r["before_value"]) if r["before_value"] else None,
            "after_value": json.loads(r["after_value"]) if r["after_value"] else None,
            "reverted_by": r["reverted_by"], "revertible": r["reverted_by"] is None and not is_revert,
            "agents": len(agents), "before": before, "after": after, "verdict": verdict(before, after),
        })
    return out


# ================================================================== 품질 추이·나빠진 변경 알림(2026-12-01, AI Native Phase M — 3번)
# 변경 한 건의 전후 판정은 있었지만, 주별로 어떻게 움직이는지 보이지 않았고 "나빠짐"이 나와도 그 Agent의 변경 기록을 열어 봐야만
# 알았다. 같은 지표(`window_summary` — 결재 승인률·자동 평가 TCR·결과물 수)를 주별로 잇고, 최근 30일 안의 변경이 "나빠짐"이면
# 바꾼 사람과 admin의 인박스에 되돌리기와 함께 띄운다.
TREND_WEEKS = 8


def weekly_trend(conn: sqlite3.Connection, agent_id: int, weeks: int = TREND_WEEKS) -> list[dict]:
    """오래된 주부터 — 각 주(월~일이 아니라 오늘부터 7일씩 거슬러)의 결과물 수·승인률·TCR."""
    now = _now()
    out = []
    for k in range(weeks, 0, -1):
        start, end = now - timedelta(days=7 * k), now - timedelta(days=7 * (k - 1))
        s = window_summary(conn, agent_id, _fmt(start), _fmt(end))
        out.append({"week_start": _fmt(start)[:10], **s, **_chat_week(conn, agent_id, _fmt(start), _fmt(end))})
    return out


def _chat_week(conn: sqlite3.Connection, agent_id: int, start: str, end: str) -> dict:
    """대화 답의 품질(2026-12-09, 평가 개선 H7) — 그 주의 답 수와 "확인할 점 없음" 비율. 대화 답은 응답이 늦지 않게 LLM 채점을
    하지 않으므로 규칙 점검(화면·결재 도우미와 같은 `quality_texts.findings`)으로 본다 — 모델·스킬을 바꾼 뒤의 변화를 본다."""
    import json

    from hair_platform import quality_texts

    try:
        rows = conn.execute(
            "SELECT gate_scores FROM conversation_messages WHERE author_type = 'agent' AND author_id = ? "
            "AND gate_scores IS NOT NULL AND created_at >= ? AND created_at <= ?", (agent_id, start, end)).fetchall()
    except sqlite3.OperationalError:
        return {"chat_answers": 0, "chat_clean_rate": None}
    clean = 0
    counted = 0
    for (raw,) in rows:
        try:
            scores = json.loads(raw)
        except (TypeError, ValueError):
            continue
        if not isinstance(scores, dict):
            continue
        counted += 1
        clean += not quality_texts.findings(scores)
    return {"chat_answers": counted, "chat_clean_rate": round(clean / counted, 4) if counted else None}


# 인박스는 20초마다 불린다 — 변경마다 전후 지표를 다시 세지 않도록 2분 동안 재사용(기록·되돌리기 때 비움).
_WORSE_TTL = 120.0
_worse_cache: dict[int, tuple[float, list[dict]]] = {}


def worse_changes(conn: sqlite3.Connection, days: int = EFFECT_WINDOW_DAYS) -> list[dict]:
    """최근 `days`일 안의 변경 중 "나빠짐"으로 판정됐고 아직 되돌리지 않은 것(되돌리기 자체는 빼고)."""
    import time

    hit = _worse_cache.get(days)
    if hit and time.monotonic() - hit[0] < _WORSE_TTL:
        return hit[1]
    result = _worse_changes(conn, days)
    _worse_cache[days] = (time.monotonic(), result)
    return result


def _worse_changes(conn: sqlite3.Connection, days: int) -> list[dict]:
    since = _fmt(_now() - timedelta(days=days))
    try:
        rows = conn.execute(
            "SELECT c.id, c.agent_id, c.kind, c.summary, c.actor_id, c.created_at, a.role_name, a.name AS agent_name "
            "FROM agent_changes c JOIN agent_pool a ON a.id = c.agent_id "
            "WHERE c.created_at >= ? AND c.reverted_by IS NULL AND c.kind != 'revert' ORDER BY c.id DESC LIMIT 200", (since,)
        ).fetchall()
    except sqlite3.OperationalError:
        return []
    out = []
    for r in rows:
        ch = next((c for c in list_changes(conn, r["agent_id"]) if c["id"] == r["id"]), None)
        if ch and ch["verdict"]["label"] == "나빠짐":
            out.append({"change_id": r["id"], "agent_id": r["agent_id"], "actor_id": r["actor_id"],
                        "role_name": r["agent_name"] or r["role_name"], "kind_label": KINDS.get(r["kind"], r["kind"]),
                        "summary": r["summary"], "created_at": r["created_at"], "note": ch["verdict"]["note"]})
    return out


def inbox_items(conn: sqlite3.Connection, user_id: int, role: str) -> list[dict]:
    """나빠진 변경 — 바꾼 사람(admin·manager일 때)과 admin에게. 되돌리기는 Agent 설정 창의 변경 기록에서."""
    if role not in ("admin", "manager"):
        return []
    items = [{"type": "agent_change_worse", **c} for c in worse_changes(conn) if role == "admin" or c["actor_id"] == user_id]
    items += [{"type": "agent_retirement_review", **c} for c in retirement_candidates(conn)
              if role == "admin" or c["owner_user_id"] == user_id]
    return items


# ================================================================== 재작업률 기반 퇴역 룰(2.5, 2026-12-16, 백서 Ch09)
# "나빠짐"(위)은 설정을 바꾼 **직후**만 비교한다 — 아무것도 안 바꿨는데 서서히 나빠지는 에이전트는 걸러지지 않는다.
# 여기서는 변경과 무관하게 분기(90일)마다 재작업률(결재로 반려된 비율)을 보고, 2분기 연속 임계를 넘으면 퇴역 심사
# 알림을 띄운다 — `inbox_items`(위)의 `agent_without_owner`와 같은 "조건을 만족하면 즉석에서 보여주는" 방식이라
# 새 테이블이 필요 없다.
REWORK_QUARTER_DAYS = 90
REWORK_RATE_THRESHOLD = 0.2  # 넘으면(초과) — 운영 표준 LCY-07 기준값(2026-12-19, 예전 40%)
REWORK_MIN_DECIDED = 5
_RETIRE_TTL = 120.0
_retire_cache: tuple[float, list[dict]] | None = None


def rework(conn: sqlite3.Connection, agent_id: int, days: int = REWORK_QUARTER_DAYS, ago: int = 0) -> dict:
    """`ago`번째 전 `days`일 동안 결정된 결과물 중 반려된 비율(결정이 `REWORK_MIN_DECIDED`건 미만이면 None)."""
    now = _now()
    start, end = now - timedelta(days=days * (ago + 1)), now - timedelta(days=days * ago)
    w = window_summary(conn, agent_id, _fmt(start), _fmt(end))
    rate = round(1 - w["approval_rate"], 3) if w["decided"] >= REWORK_MIN_DECIDED and w["approval_rate"] is not None else None
    return {"quarter_start": _fmt(start)[:10], "decided": w["decided"], "rework_rate": rate}


def too_much_rework(r: dict) -> bool:
    return r["rework_rate"] is not None and r["rework_rate"] > REWORK_RATE_THRESHOLD


def _retirement_candidates(conn: sqlite3.Connection) -> list[dict]:
    try:
        agents = conn.execute("SELECT id, COALESCE(name, role_name) AS name, owner_user_id FROM agent_pool "
                              "WHERE status = 'active'").fetchall()
    except sqlite3.OperationalError:
        return []
    out = []
    for a in agents:
        quarters = [rework(conn, a["id"], ago=1), rework(conn, a["id"])]  # 지난 분기 → 이번 분기
        if not all(too_much_rework(q) for q in quarters):
            continue
        third = rework(conn, a["id"], ago=2)
        decide = too_much_rework(third)  # 3분기 연속이면 심사가 아니라 퇴역 여부를 정한다
        out.append({"agent_id": a["id"], "name": a["name"], "owner_user_id": a["owner_user_id"],
                    "quarters": [third, *quarters] if decide else quarters, "decide": decide})
    return out


def retirement_candidates(conn: sqlite3.Connection) -> list[dict]:
    """2분기 연속 재작업률(20% 초과)인 에이전트 — 인박스는 20초마다 불리니 2분 동안 재사용."""
    import time

    global _retire_cache
    if _retire_cache and time.monotonic() - _retire_cache[0] < _RETIRE_TTL:
        return _retire_cache[1]
    result = _retirement_candidates(conn)
    _retire_cache = (time.monotonic(), result)
    return result
