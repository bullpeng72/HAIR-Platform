"""회사 전체 AI 활용 현황 — 부서별 채택·일하는 방식·가치(2026-11-29, AI Native 프로세스 혁신 분석 Phase C — 4번).

프로세스 성과(`process_metrics`)는 파이프라인 하나하나의 성과만 보여 줬다 — 경영진은 "일이 얼마나 AI 프로세스로 돌고, 얼마나
그냥 대화로, 얼마나 AI 없이 되는가", "부서별로 시간을 얼마나 아꼈고 비용은 얼마인가", "아직 시작도 안 한 부서는 어디인가"를
볼 수 없었다. 이 스키마에는 부서가 없었다(조직은 상사 체인뿐) — 사람 인력에 **부서**(`human_pool.department`, 선택)를 더하고,
비어 있으면 지어내지 않고 "부서 미지정"으로 묶는다.

- 사람: 쓰는 중인 로그인 계정(열람 전용 제외). 부서는 그 계정과 연결된 사람 인력의 부서. 활동한 사람 = 기간 안에 업무를
  요청했거나 AI와 대화한 사람.
- 일하는 방식(기간 안에 들어온 업무 요청 기준): **파이프라인**(실행이 있음) · **Agent 직접**(Agent 결과물·실행이 있음) ·
  **AI 없이**(둘 다 없음). 따로 **AI 대화**(AI가 답한 대화) 수.
- 가치: 기간 안에 완료된 파이프라인 실행마다 그 프로세스의 **기준 시간**(예전 방식으로 걸리던 시간)을 더한 "AI가 맡은 작업량"
  (기준 시간이 없는 프로세스는 따로 센다). AI 비용: 그 부서 사람이 요청한 모델 호출의 금액(모델 레지스트리 단가가 있는 것만).
- 요청 시각은 `briefs.created_at`(2026-11-29부터 기록) — 그 전 요청은 기간 계산에서 빠진다.

**부서 단계**(2026-11-30, 진행 점검 다음 개선 4) — 부서가 한 단계뿐이라 "영업본부" 아래 팀들을 본부로 합쳐 볼 수 없었다. 부서를
`영업본부/영업1팀`처럼 `/`로 이어 적으면(저장할 때 앞뒤 공백·빈 칸을 정리) `level`로 그 단계까지 합쳐 본다(1 = 맨 위, 비우면 적은
그대로). 따로 조직 표를 두지 않는다 — 인사 자료 가져오기의 `department` 열에도 같은 형식으로 넣는다.
"""

from __future__ import annotations

import sqlite3
from collections import defaultdict
from datetime import datetime, timedelta, timezone

PERIOD_CHOICES = (7, 30, 90)
UNASSIGNED = "부서 미지정"
TREND_WEEKS = 8


def ensure_schema(conn: sqlite3.Connection) -> None:
    cols = {r[1] for r in conn.execute("PRAGMA table_info(human_pool)")}
    if "department" not in cols:
        conn.execute("ALTER TABLE human_pool ADD COLUMN department TEXT")


def normalize_department(value: str | None) -> str | None:
    """`" 영업본부 / / 영업1팀 "` → `"영업본부/영업1팀"`. 비면 None."""
    parts = [p.strip() for p in (value or "").replace("\\", "/").split("/") if p.strip()]
    return "/".join(parts)[:100] or None


def _at_level(dept: str, level: int | None) -> str:
    if not level or dept == UNASSIGNED:
        return dept
    return "/".join(dept.split("/")[:level])


def _since(days: int) -> str:
    return (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%d %H:%M:%S")


def report(conn: sqlite3.Connection, days: int = 30, level: int | None = None) -> dict:
    days = days if days in PERIOD_CHOICES else 30
    since = _since(days)
    people = conn.execute(
        "SELECT u.id AS user_id, COALESCE(NULLIF(TRIM(MAX(h.department)), ''), ?) AS dept FROM users u "
        "LEFT JOIN human_pool h ON h.user_id = u.id WHERE u.is_active = 1 AND u.role != 'viewer' GROUP BY u.id",
        (UNASSIGNED,)).fetchall()
    max_depth = max((len(r["dept"].split("/")) for r in people if r["dept"] != UNASSIGNED), default=1)
    dept_of = {r["user_id"]: _at_level(r["dept"], level) for r in people}
    members = set(dept_of)
    depts: dict[str, dict] = defaultdict(lambda: {"people": 0, "active": set(), "requests": 0, "pipeline": 0, "agent": 0,
                                                  "manual": 0, "chats": 0, "runs_completed": 0, "baseline_hours": 0.0,
                                                  "runs_without_baseline": 0, "cost": 0.0, "tokens": 0, "unpriced_calls": 0})
    for r in people:
        depts[_at_level(r["dept"], level)]["people"] += 1

    def dept(user_id) -> str:
        return dept_of.get(user_id, UNASSIGNED)

    for b in conn.execute(
            "SELECT b.id, b.submitted_by, "
            "EXISTS (SELECT 1 FROM tasks t JOIN pipeline_runs r ON r.task_id = t.id WHERE t.brief_id = b.id) AS via_pipeline, "
            "EXISTS (SELECT 1 FROM tasks t JOIN deliverables d ON d.task_id = t.id WHERE t.brief_id = b.id AND d.author_type = 'agent') "
            "OR EXISTS (SELECT 1 FROM tasks t JOIN agent_execution_jobs j ON j.task_id = t.id WHERE t.brief_id = b.id) AS via_agent "
            "FROM briefs b WHERE b.created_at >= ?", (since,)):
        d = depts[dept(b["submitted_by"])]
        d["requests"] += 1
        d["active"].add(b["submitted_by"])
        d["pipeline" if b["via_pipeline"] else "agent" if b["via_agent"] else "manual"] += 1
    for c in conn.execute(
            "SELECT c.id, c.created_by FROM conversations c WHERE c.created_at >= ? AND EXISTS (SELECT 1 FROM conversation_messages m "
            "WHERE m.conversation_id = c.id AND m.author_type = 'agent')", (since,)):
        d = depts[dept(c["created_by"])]
        d["chats"] += 1
        d["active"].add(c["created_by"])
    for r in conn.execute(
            "SELECT b.submitted_by, t.baseline_minutes FROM pipeline_runs r JOIN tasks k ON k.id = r.task_id JOIN briefs b ON b.id = k.brief_id "
            "JOIN pipeline_templates t ON t.id = r.pipeline_template_id WHERE r.status = 'completed' AND r.finished_at >= ?", (since,)):
        d = depts[dept(r["submitted_by"])]
        d["runs_completed"] += 1
        if r["baseline_minutes"]:
            d["baseline_hours"] += r["baseline_minutes"] / 60
        else:
            d["runs_without_baseline"] += 1
    try:
        usage = conn.execute(
            "SELECT u.user_id, SUM(u.prompt_tokens + u.completion_tokens) AS tokens, "
            "SUM(CASE WHEN m.price_input_per_1m IS NOT NULL AND m.price_output_per_1m IS NOT NULL THEN "
            "u.prompt_tokens / 1000000.0 * m.price_input_per_1m + u.completion_tokens / 1000000.0 * m.price_output_per_1m END) AS cost, "
            "SUM(CASE WHEN m.price_input_per_1m IS NULL OR m.price_output_per_1m IS NULL THEN 1 ELSE 0 END) AS unpriced "
            "FROM llm_usage u LEFT JOIN model_registry m ON m.provider = u.provider AND m.name = u.model "
            "WHERE u.created_at >= ? AND u.user_id IS NOT NULL GROUP BY u.user_id", (since,)).fetchall()
    except sqlite3.OperationalError:
        usage = []
    for u in usage:
        d = depts[dept(u["user_id"])]
        d["tokens"] += u["tokens"] or 0
        d["cost"] += u["cost"] or 0.0
        d["unpriced_calls"] += u["unpriced"] or 0

    rows = []
    for name, d in depts.items():
        work = d["pipeline"] + d["agent"] + d["manual"]
        rows.append({
            "department": name, "people": d["people"], "active_people": len(d["active"] & members),
            "adoption_rate": round(len(d["active"] & members) / d["people"], 3) if d["people"] else None,
            "requests": d["requests"], "pipeline": d["pipeline"], "agent": d["agent"], "manual": d["manual"], "chats": d["chats"],
            "pipeline_share": round(d["pipeline"] / work, 3) if work else None,
            "ai_share": round((d["pipeline"] + d["agent"]) / work, 3) if work else None,
            "runs_completed": d["runs_completed"], "baseline_hours": round(d["baseline_hours"], 1),
            "runs_without_baseline": d["runs_without_baseline"], "cost": round(d["cost"], 4), "tokens": d["tokens"],
            "unpriced_calls": d["unpriced_calls"],
            "not_started": d["people"] > 0 and not d["requests"] and not d["chats"],
        })
    rows.sort(key=lambda r: (r["department"] == UNASSIGNED, -(r["requests"] + r["chats"]), r["department"]))
    total_people = sum(r["people"] for r in rows)
    active_known = len({u for d in depts.values() for u in d["active"]} & members)
    work = sum(r["pipeline"] + r["agent"] + r["manual"] for r in rows)
    total = {
        "people": total_people, "active_people": active_known,
        "adoption_rate": round(active_known / total_people, 3) if total_people else None,
        "requests": sum(r["requests"] for r in rows), "chats": sum(r["chats"] for r in rows),
        "pipeline": sum(r["pipeline"] for r in rows), "agent": sum(r["agent"] for r in rows), "manual": sum(r["manual"] for r in rows),
        "pipeline_share": round(sum(r["pipeline"] for r in rows) / work, 3) if work else None,
        "ai_share": round(sum(r["pipeline"] + r["agent"] for r in rows) / work, 3) if work else None,
        "baseline_hours": round(sum(r["baseline_hours"] for r in rows), 1), "cost": round(sum(r["cost"] for r in rows), 4),
        "runs_completed": sum(r["runs_completed"] for r in rows),
        "departments": sum(1 for r in rows if r["department"] != UNASSIGNED and r["people"]),
        "not_started": [r["department"] for r in rows if r["not_started"]],
        "unassigned_people": next((r["people"] for r in rows if r["department"] == UNASSIGNED), 0),
    }
    return {"period_days": days, "level": level, "max_depth": max_depth, "total": total, "departments": rows,
            "trend": _weekly_active(conn)}


def _weekly_active(conn: sqlite3.Connection) -> list[dict]:
    """최근 8주 — 주마다 업무를 요청했거나 AI와 대화한 사람 수(회사 전체)."""
    now = datetime.now(timezone.utc)
    out = []
    for w in range(TREND_WEEKS - 1, -1, -1):
        start = (now - timedelta(days=7 * (w + 1))).strftime("%Y-%m-%d %H:%M:%S")
        end = (now - timedelta(days=7 * w)).strftime("%Y-%m-%d %H:%M:%S") if w else "9999-12-31"  # 이번 주는 지금 이 순간까지 포함
        users = {r[0] for r in conn.execute("SELECT submitted_by FROM briefs WHERE created_at >= ? AND created_at < ?", (start, end))}
        users |= {r[0] for r in conn.execute(
            "SELECT c.created_by FROM conversations c WHERE c.created_at >= ? AND c.created_at < ? AND EXISTS "
            "(SELECT 1 FROM conversation_messages m WHERE m.conversation_id = c.id AND m.author_type = 'agent')", (start, end))}
        out.append({"week_start": start[:10], "active_people": len(users - {None})})
    return out
