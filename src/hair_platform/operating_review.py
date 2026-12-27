"""경영 화면(2026-12-17, 운영 표준 Stage D) — 단계 전환 다섯 지표(GOV-03)·월간 포트폴리오 리뷰(GOV-01)·감독 부하(PPL-08)·
6개 축 대시보드(GOV-02·EVD-08).

`quarterly_review`와 같이 **모으기만** 한다 — 새 알림·새 상태를 만들지 않고, 이미 있는 함수의 결과를 한 화면에 묶는다.
월간 포트폴리오의 '다음 결정' 칸만 사람이 적어 남긴다(`portfolio_decisions`).
"""

from __future__ import annotations

import sqlite3

DEFAULT_WEEKLY_HOURS = 40.0
RECORD_SAMPLE = 200  # 결정 기록률은 최근 승인 결과물 이만큼으로 센다

SCHEMA = """
CREATE TABLE IF NOT EXISTS portfolio_decisions (
    agent_id INTEGER NOT NULL,
    month TEXT NOT NULL,
    decision TEXT NOT NULL,
    decided_by INTEGER,
    decided_at TEXT NOT NULL DEFAULT (datetime('now')),
    PRIMARY KEY (agent_id, month)
);
"""


def ensure_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA)


def _rate(part: int, whole: int) -> float | None:
    return round(part / whole, 3) if whole else None


# ---------------------------------------------------------------- PPL-08 감독 부하

def supervision_load(conn: sqlite3.Connection, days: int = 7) -> dict:
    """감독자별 최근 `days`일 결재 건수 × 건당 검토 시간(`process_metrics.REVIEW_MINUTES`) ÷ 가용 시간(주당 근무시간, 없으면 40).
    상한(조직 설정, 처음 값은 가용 시간의 30%)을 넘으면 '승인 강도를 낮출 증거 쌓기 또는 감독자 추가'를 안내한다."""
    from hair_platform import org_policy, process_metrics

    cap = org_policy.oversight(conn)["supervision_cap_pct"] / 100  # 처음 값 30%(운영 표준 기준값 표, PPL-08)
    rows = conn.execute(
        "SELECT a.actor_id, u.username, COUNT(*) AS n FROM audit_log a JOIN users u ON u.id = a.actor_id "
        "WHERE a.action IN ('approval_approved', 'approval_rejected') AND a.created_at >= datetime('now', ?) "
        "GROUP BY a.actor_id ORDER BY n DESC", (f"-{int(days)} days",)).fetchall()
    out = []
    for r in rows:
        h = conn.execute("SELECT weekly_hours FROM human_pool WHERE user_id = ? AND availability != 'offboarded' LIMIT 1",
                         (r["actor_id"],)).fetchone()
        weekly = (h["weekly_hours"] if h and h["weekly_hours"] else None) or DEFAULT_WEEKLY_HOURS
        available = weekly * days / 7
        hours = r["n"] * process_metrics.REVIEW_MINUTES / 60
        ratio = round(hours / available, 3) if available else None
        over = ratio is not None and ratio > cap
        out.append({"user_id": r["actor_id"], "username": r["username"], "decisions": r["n"], "review_hours": round(hours, 1),
                    "available_hours": round(available, 1), "ratio": ratio, "over_cap": over,
                    "advice": ("감독 부하가 상한을 넘었습니다 — 표본 검토 오류가 낮은 업무는 승인 강도를 낮출 증거(EVD-05·06)를 쌓거나, "
                               "감독자를 늘리세요") if over else None})
    ratios = [x["ratio"] for x in out if x["ratio"] is not None]
    return {"days": days, "cap": cap, "review_minutes": process_metrics.REVIEW_MINUTES, "supervisors": out,
            "max_ratio": max(ratios) if ratios else None, "over_cap": sum(1 for x in out if x["over_cap"])}


# ---------------------------------------------------------------- GOV-03 단계 전환 다섯 지표

def _decision_record_rate(conn: sqlite3.Connection, days: int) -> dict:
    """승인돼 나간 에이전트 결과물 가운데 결정 기록 6필드가 다 채워진 비율 — 근거(자동 평가)·책임 소유자·결재 이력이 있어야
    채워진 것으로 본다(위임된 목표·수행한 행동·예외 플래그는 늘 채워진다)."""
    rows = conn.execute(
        "SELECT d.id, d.author_id, (SELECT owner_user_id FROM agent_pool WHERE id = d.author_id) AS owner, "
        "EXISTS (SELECT 1 FROM agent_evaluations e WHERE e.deliverable_id = d.id) AS has_eval, "
        "(EXISTS (SELECT 1 FROM approvals ap WHERE ap.subject_type = 'deliverable' AND ap.subject_id = d.id) OR EXISTS "
        " (SELECT 1 FROM approvals ap JOIN pipeline_run_stages s ON s.id = ap.subject_id "
        "  WHERE ap.subject_type = 'pipeline_run_stage' AND s.deliverable_id = d.id)) AS has_approval "
        "FROM deliverables d WHERE d.author_type = 'agent' AND d.status = 'approved' AND d.created_at >= datetime('now', ?) "
        "ORDER BY d.id DESC LIMIT ?", (f"-{int(days)} days", RECORD_SAMPLE)).fetchall()
    full = sum(1 for r in rows if r["owner"] and r["has_eval"] and r["has_approval"])
    return {"deliverables": len(rows), "complete": full, "rate": _rate(full, len(rows))}


def _knowledge_citation_rate(conn: sqlite3.Connection, days: int) -> dict:
    """지식 검색 결과를 받은 실행의 결과물 가운데, 받은 `[청크#번호]`를 실제로 인용한 비율(KNW-02 — `knowledge_citation.check`).
    대화·업무 실행(`agent_execution_jobs`)뿐 아니라 파이프라인 단계 산출물(`pipeline_run_stages.retrieved_context`,
    2026-12-20 — 예전엔 팀·계획 분담 엔진이 조회 결과를 버려 이 대조에서 통째로 빠졌다)도 더한다."""
    from hair_platform import knowledge_citation

    rows = conn.execute(
        "SELECT d.content, j.retrieved_context FROM agent_execution_jobs j JOIN deliverables d ON d.id = j.deliverable_id "
        "WHERE j.retrieved_context IS NOT NULL AND j.retrieved_context != '' AND j.created_at >= datetime('now', ?)",
        (f"-{int(days)} days",)).fetchall()
    checks = [c for c in (knowledge_citation.check(r["retrieved_context"], r["content"]) for r in rows) if c is not None]
    if "retrieved_context" in {r[1] for r in conn.execute("PRAGMA table_info(pipeline_run_stages)")}:
        stage_rows = conn.execute(
            "SELECT output, retrieved_context FROM pipeline_run_stages WHERE retrieved_context IS NOT NULL AND "
            "retrieved_context != '' AND created_at >= datetime('now', ?)", (f"-{int(days)} days",)).fetchall()
        checks += [c for c in (knowledge_citation.check(r["retrieved_context"], r["output"]) for r in stage_rows) if c is not None]
    cited = sum(1 for c in checks if c["ok"])
    return {"answers": len(checks), "cited": cited, "rate": _rate(cited, len(checks))}


def stage_gate_metrics(conn: sqlite3.Connection, days: int = 90) -> dict:
    """실행 단계를 넘길 때 함께 보는 다섯 지표(GOV-03)."""
    from hair_platform import agent_ownership

    active = conn.execute("SELECT id, owner_user_id FROM agent_pool WHERE status = 'active'").fetchall()
    owned = sum(1 for a in active if agent_ownership.can_own(conn, a["owner_user_id"]))
    auto = [r[0] for r in conn.execute("SELECT id FROM agent_pool WHERE status = 'active' AND autonomy = 'auto'")]
    strong = 0
    for aid in auto:
        ev = agent_ownership.evidence(conn, aid)
        if all(c["ok"] for c in ev["checks"] if c.get("rank") in (1, 2, 3)):
            strong += 1
    load = supervision_load(conn)
    return {
        "days": days,
        "owner_rate": {"active": len(active), "owned": owned, "rate": _rate(owned, len(active))},
        "decision_record_rate": _decision_record_rate(conn, days),
        "strong_evidence_rate": {"auto": len(auto), "strong": strong, "rate": _rate(strong, len(auto))},
        "knowledge_citation_rate": _knowledge_citation_rate(conn, days),
        "supervision_load": {"max_ratio": load["max_ratio"], "cap": load["cap"], "over_cap": load["over_cap"]},
    }


# ---------------------------------------------------------------- GOV-01 월간 포트폴리오 리뷰

def _month() -> str:
    from datetime import date

    return date.today().strftime("%Y-%m")


def portfolio(conn: sqlite3.Connection, days: int = 30, agent_id: int | None = None) -> dict:
    """운영 중·온보딩 대기 에이전트마다 한 줄 — 가치 카드(이 에이전트가 쓰이는 파이프라인)의 목표, 비용, 결재 결과, 위험 신호,
    재인증·퇴역 후보, 이번 달 '다음 결정'."""
    from hair_platform import agent_changes, agent_ownership, agent_rights, llm_usage, process_metrics, value_hypothesis

    costs = {a["agent_id"]: a for a in llm_usage.work_report(conn, days, limit=10_000)["agents"]}
    retire = {r["agent_id"] for r in agent_changes.retirement_candidates(conn)}
    due = set(agent_ownership.due_for_requalification(conn))
    month = _month()
    decisions = {r["agent_id"]: dict(r) for r in conn.execute(
        "SELECT p.agent_id, p.decision, p.decided_at, u.username AS decided_by_name FROM portfolio_decisions p "
        "LEFT JOIN users u ON u.id = p.decided_by WHERE p.month = ?", (month,))}
    scale = process_metrics.scale_signals(conn)  # 편익이 총비용을 두 달 연속 넘었나(VAL-04, 2026-12-19)
    with_goal = {r[0] for r in conn.execute("SELECT id FROM pipeline_templates WHERE goal_id IS NOT NULL")}
    rows = []
    # agent_id를 주면 그 에이전트 한 줄만(2026-12-18, 에이전트 한 건 개요 — 상태와 무관하게). 포트폴리오와 같은 셈법을 쓴다.
    only = "id = ?" if agent_id is not None else "status IN ('active', 'halted', 'pending_onboarding')"
    for a in conn.execute("SELECT id, COALESCE(name, role_name) AS name, autonomy, status, owner_user_id, "
                          "(SELECT username FROM users WHERE id = owner_user_id) AS owner FROM agent_pool "
                          f"WHERE {only} ORDER BY id", (agent_id,) if agent_id is not None else ()).fetchall():
        # 이 에이전트의 역할 이름으로 배정되는 파이프라인 단계(`pipeline_stage_agents.role_name`)
        tpls = [r[0] for r in conn.execute(
            "SELECT DISTINCT s.pipeline_template_id FROM pipeline_stage_agents sa JOIN pipeline_stages s ON s.id = sa.stage_id "
            "WHERE sa.role_name = (SELECT role_name FROM agent_pool WHERE id = ?)", (a["id"],))] if _has_table(conn, "pipeline_stage_agents") else []
        cards = []
        for t in tpls[:3]:
            c = value_hypothesis.get(conn, t)
            cards.append({"template_id": t, "metric": c.get("metric"), "baseline": c.get("baseline"), "target": c.get("target"),
                          "deadline": c.get("deadline"), "complete": c.get("complete"), "scale": scale.get(t)})
        decided = conn.execute(
            "SELECT status FROM deliverables WHERE author_type = 'agent' AND author_id = ? AND status IN ('approved', 'rejected') "
            "AND created_at >= datetime('now', ?)", (a["id"], f"-{int(days)} days")).fetchall()
        rejected = sum(1 for d in decided if d[0] == "rejected")
        # 각 리스크는 {"kind", "text"}(2026-12-27, 관제 개선 — 예전엔 문장만 있어서 화면이 문구로 종류를
        # 추정했다/`_ctRiskKind`). kind는 "drift"(동작·권한이 바뀐 뒤 재점검 필요)·"security"(민감 자료·반복
        # 테스트 공백)·"quality"(결재 반려)·"other"(정지·책임자·수습·범위 확대 등 운영/거버넌스) 네 가지뿐 —
        # 화면의 필터 버튼과 그대로 맞춘 것이지 완전한 분류 체계가 아니다.
        risks = []
        if a["status"] == "halted":
            risks.append({"kind": "other", "text": "정지됨"})
        if not agent_ownership.can_own(conn, a["owner_user_id"]):
            risks.append({"kind": "other", "text": "책임자 없음"})
        prob = agent_ownership.probation(conn, a["id"])
        if prob["active"]:
            risks.append({"kind": "other", "text": "수습 중"})
        if prob["rethink"]:
            risks.append({"kind": "other", "text": f"수습을 {prob['resets']}번 다시 셈 — 업무 범위·방식 재검토"})
        if agent_ownership.widened_both(conn, a["id"]):  # 막지 않고 알린다(LCY-02, 2026-12-19)
            risks.append({"kind": "other", "text": "등급과 범위를 함께 넓힘"})
        if any(not value_hypothesis.get(conn, t)["complete"] for t in tpls if t in with_goal):
            risks.append({"kind": "other", "text": "목표에 이었는데 가치 카드가 빔"})
        if agent_ownership.drift(conn, a["id"])["needed"]:
            risks.append({"kind": "drift", "text": "바뀐 뒤 재점검 필요"})
        if decided and rejected / len(decided) >= 0.3:
            risks.append({"kind": "quality", "text": f"반려 {rejected}/{len(decided)}"})
        # 실제로 쓰이거나 수습 중인 것만 — 기본으로 깔린 채 쓰지 않는 에이전트까지 표시하면 신호가 묻힌다.
        if (decided or prob["active"]) and agent_ownership.missing_benchmark(conn, a["id"]):
            risks.append({"kind": "security", "text": "위험한 업무인데 반복 테스트 없음"})
        rights = agent_rights.warning(conn, a["id"]) if decided or agent_id is not None else None
        if rights:  # SEC-02(2026-12-19) — 막지 않고 알린다
            risks.append({"kind": "security", "text": rights})
        c = costs.get(a["id"]) or {}
        rows.append({"agent_id": a["id"], "name": a["name"], "owner": a["owner"], "autonomy": a["autonomy"], "status": a["status"],
                     "value_cards": cards, "cost": round(c["cost"], 4) if c.get("cost") is not None else None,
                     "cost_partial": bool(c.get("cost_partial")), "decided": len(decided), "rejected": rejected,
                     "risks": risks, "requalification_due": a["id"] in due, "retirement_candidate": a["id"] in retire,
                     "decision": decisions.get(a["id"])})
    return {"month": month, "days": days, "agents": rows, "concentration": None if agent_id is not None else agent_ownership.concentration(conn)}


def _has_table(conn: sqlite3.Connection, name: str) -> bool:
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (name,)).fetchone() is not None


def record_decision(conn: sqlite3.Connection, actor_id: int, agent_id: int, decision: str) -> dict:
    """이번 달 '다음 결정' 칸(유지·확대·축소·재인증·퇴역 검토 등 자유 문장)."""
    from hair_platform import audit

    text = (decision or "").strip()[:500]
    if not text:
        raise ValueError("portfolio_decision_empty")
    if conn.execute("SELECT 1 FROM agent_pool WHERE id = ?", (agent_id,)).fetchone() is None:
        raise LookupError("agent_not_found")
    month = _month()
    conn.execute("INSERT INTO portfolio_decisions (agent_id, month, decision, decided_by) VALUES (?, ?, ?, ?) "
                 "ON CONFLICT(agent_id, month) DO UPDATE SET decision = excluded.decision, decided_by = excluded.decided_by, "
                 "decided_at = datetime('now')", (agent_id, month, text, actor_id))
    audit.record(conn, actor_id, "portfolio_decision_recorded", "agent_pool", agent_id, after={"month": month, "decision": text})
    conn.commit()
    return {"agent_id": agent_id, "month": month, "decision": text}


# ---------------------------------------------------------------- GOV-02·EVD-08 6개 축 대시보드

def six_axes(conn: sqlite3.Connection, days: int = 90) -> dict:
    """처리량·품질·속도·비용·위험·사기 + 목표별 사업 성과(가치 카드의 지표·목표). 보고자 한 명이 분기마다 이 화면으로 보고한다."""
    from hair_platform import goals, incident_postmortem, process_metrics, resource_insights, value_hypothesis

    ov = process_metrics.overview(conn, days)
    total = ov["total"]
    net_hours = [t["net_hours"] for t in ov["templates"] if t.get("net_hours") is not None]
    halted = conn.execute("SELECT COUNT(*) FROM agent_pool WHERE status = 'halted'").fetchone()[0]
    morale = resource_insights.morale_overview(conn)
    business = []
    for g in goals.report(conn, days).get("goals", []):
        cards = []
        for (tid,) in conn.execute("SELECT id FROM pipeline_templates WHERE goal_id = ?", (g["id"],)):
            c = value_hypothesis.get(conn, tid)
            if c.get("metric"):
                cards.append({"template_id": tid, "metric": c["metric"], "baseline": c.get("baseline"), "target": c.get("target"),
                              "deadline": c.get("deadline")})
        business.append({"goal": g.get("name"), "net_hours": g.get("net_hours"), "net_value": g.get("net_value"), "metrics": cards})
    return {
        "days": days,
        "throughput": {"runs": total.get("runs"), "completed": total.get("completed"), "completion_rate": total.get("completion_rate")},
        "quality": {"first_pass_rate": total.get("first_pass_rate"), "rework_per_run": total.get("rework_per_run")},
        "speed": {"lead_median_seconds": total.get("lead_median_seconds"), "wait_mean_seconds": total.get("wait_mean_seconds")},
        "cost": {"cost_per_run": total.get("cost_per_run"), "net_value": total.get("net_value"), "net_hours": round(sum(net_hours), 1) if net_hours else None},
        "risk": {"halted_agents": halted, "open_incidents": len(incident_postmortem.open_incidents(conn)),
                 "supervision_over_cap": supervision_load(conn)["over_cap"]},
        "morale": {"people": morale["total"], "overdue_checks": morale["overdue"], "burnout_signs": morale["burnout_signs"]},
        "business": business,
    }
