"""내가 AI로 얻은 것(2026-12-01, AI Native Phase P — 5번).

목표별 성과·AI 활용 현황은 admin·manager 화면이라, 팀원은 자기가 AI를 써서 무엇을 얻었는지 볼 곳이 없었다. 홈의 작은 카드에
이번 기간(기본 30일) 내 것만 — AI 활용 현황(`ai_adoption.report`)과 같은 셈법:

- AI가 맡은 내 업무 요청(파이프라인·AI 에이전트가 처리한 것) / 내 업무 요청 전체
- 끝난 파이프라인 실행과 기준 시간으로 본 아낀 시간(기준 시간이 없는 실행은 세지 않고 따로 센다). 검토·재작업에 든 사람 시간을 뺀
  순효과(`net_hours`)를 앞세운다(2026-12-19, EVD-07)
- 내가 쓴 AI 비용(가격을 모르는 호출은 따로 센다)
"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone

PERIOD_CHOICES = (7, 30, 90)


def summary(conn: sqlite3.Connection, user_id: int, days: int = 30) -> dict:
    days = days if days in PERIOD_CHOICES else 30
    since = (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%d %H:%M:%S")
    requests = ai_requests = 0
    for b in conn.execute(
            "SELECT EXISTS (SELECT 1 FROM tasks t JOIN pipeline_runs r ON r.task_id = t.id WHERE t.brief_id = b.id) "
            "OR EXISTS (SELECT 1 FROM tasks t JOIN deliverables d ON d.task_id = t.id WHERE t.brief_id = b.id AND d.author_type = 'agent') "
            "OR EXISTS (SELECT 1 FROM tasks t JOIN agent_execution_jobs j ON j.task_id = t.id WHERE t.brief_id = b.id) AS via_ai "
            "FROM briefs b WHERE b.submitted_by = ? AND b.created_at >= ?", (user_id, since)):
        requests += 1
        ai_requests += 1 if b["via_ai"] else 0
    runs = hours = est_hours = 0.0
    no_baseline = estimated = 0
    suggestion: dict[int, int | None] = {}
    counted: set[int] = set()  # 아낀 시간을 센 실행 — 검토 시간도 이 실행들 것만 뺀다
    for r in conn.execute(
            "SELECT r.id AS run_id, t.id AS template_id, t.baseline_minutes FROM pipeline_runs r JOIN tasks k ON k.id = r.task_id JOIN briefs b ON b.id = k.brief_id "
            "JOIN pipeline_templates t ON t.id = r.pipeline_template_id "
            "WHERE r.status = 'completed' AND r.finished_at >= ? AND b.submitted_by = ?", (since, user_id)):
        runs += 1
        if r["baseline_minutes"]:
            hours += r["baseline_minutes"] / 60
            counted.add(r["run_id"])
            continue
        # 기준 시간이 없으면 비슷한 요청의 실측 작업 시간(중앙값, 3건 이상일 때만)으로 추정한다(2026-12-18, UX 개선 P2-13).
        # 그것도 없으면 세지 않는다 — 근거 없는 숫자를 만들지 않는다.
        if r["template_id"] not in suggestion:
            from hair_platform import run_outcomes

            try:
                suggestion[r["template_id"]] = run_outcomes.baseline_suggestion(conn, r["template_id"])["minutes"]
            except sqlite3.OperationalError:
                suggestion[r["template_id"]] = None
        if suggestion[r["template_id"]]:
            est_hours += suggestion[r["template_id"]] / 60
            estimated += 1
            counted.add(r["run_id"])
        else:
            no_baseline += 1
    from hair_platform import process_metrics

    review = process_metrics.supervision_hours(conn, user_id, counted)
    chats = conn.execute(
        "SELECT COUNT(*) FROM conversations c WHERE c.created_by = ? AND c.created_at >= ? AND EXISTS "
        "(SELECT 1 FROM conversation_messages m WHERE m.conversation_id = c.id AND m.author_type = 'agent')",
        (user_id, since)).fetchone()[0]
    try:
        u = conn.execute(
            "SELECT SUM(CASE WHEN m.price_input_per_1m IS NOT NULL AND m.price_output_per_1m IS NOT NULL THEN "
            "u.prompt_tokens / 1000000.0 * m.price_input_per_1m + u.completion_tokens / 1000000.0 * m.price_output_per_1m END) AS cost, "
            "SUM(CASE WHEN m.price_input_per_1m IS NULL OR m.price_output_per_1m IS NULL THEN 1 ELSE 0 END) AS unpriced "
            "FROM llm_usage u LEFT JOIN model_registry m ON m.provider = u.provider AND m.name = u.model "
            "WHERE u.created_at >= ? AND u.user_id = ?", (since, user_id)).fetchone()
        cost, unpriced = (u["cost"] or 0.0), (u["unpriced"] or 0)
    except sqlite3.OperationalError:
        cost, unpriced = 0.0, 0
    return {"period_days": days, "requests": requests, "ai_requests": ai_requests, "chats": chats,
            "runs_completed": int(runs), "hours_saved": round(hours + est_hours, 1), "hours_estimated": round(est_hours, 1),
            "review_hours": round(review, 1), "net_hours": round(hours + est_hours - review, 1),
            "runs_estimated": estimated, "runs_without_baseline": no_baseline,
            "cost": round(cost, 4), "unpriced_calls": unpriced}
