"""결재 도우미·위험 기반 결재(2026-11-27, AI Native 분석 3단계 — 9번 "결재 도우미", 4번 "위험 기반 결재").

결재 도우미 — 결재자가 품질 점검 결과·이전 판과의 차이·검토자/점검기 지적·사람 판단이 필요한 부분을 직접 찾아 모아야
했다. 결재 한 건을 한 화면으로 요약한다. LLM을 부르지 않는다(즉시·무료, 결과가 늘 같다).

위험 기반 결재 — 모든 최종 결재가 똑같이 사람을 거쳐, 일이 늘면 사람이 병목이 된다(사람 대기가 리드타임 대부분).
1) 결재마다 위험도(낮음·보통·높음)와 추천을 계산해 도우미에 보여 주고, 사람이 실제로 어떻게 결정했는지 함께 남긴다
   (`approval_recommendations`) — 추천이 사람 판단과 얼마나 맞는지 먼저 검증한다.
2) 검증이 끝난 파이프라인만(낮음 추천 사람 결정 20건 이상·그중 95% 이상 승인, 최근 90일) admin이 **낮은 위험 자동 승인**을
   켤 수 있다. 켜도 다음은 항상 사람에게 간다: 사람 판단 필수 업무, 자동 재시도 실패로 넘어온 단계, 외부 데이터로 쓰기 도구가
   막혔거나 점검기와 검토 판정이 다른 경우(`needs_human_for_gates`), 위험 보통·높음, 그리고 낮음 5건마다 1건(표본 검토).
   검증 조건이 나중에 깨지면(표본에서 반려가 늘면) 켜 둔 상태여도 자동 승인을 멈추고 사람에게 돌린다.
"""

from __future__ import annotations

import difflib
import json
import re
import sqlite3

from agent_evaluator.findings import check_status

from hair_platform import audit, stage_checks

# 위험 기반 차등 HITL(2026-12-26, D1 — 사용자 결정: "도메인별 차등 가중치 + 자동승인 자격 기준도 도메인별로
# 강화, 금액 기반 위험 가산점 추가"). 예전엔 세 도메인 모두 위험 점수 +2, 자동 승인 자격 기준도 20건·95%로
# 똑같았다 — 법무·재무가 인사보다 되돌리기 어려운 결과가 많다는 게 실측(계약서·지급 오류 사고)으로 드러나,
# 가중치와 자격 기준 모두 도메인별로 나눈다.
DOMAIN_RISK_WEIGHTS = {"legal": 3, "finance": 3, "hr": 2}
HIGH_RISK_DOMAINS = frozenset(DOMAIN_RISK_WEIGHTS)  # 기존 이름 유지(`_irreversible()` 등에서 계속 씀)
AUTO_MIN_DECISIONS = 20
AUTO_MIN_APPROVAL_RATE = 0.95
# 고위험 도메인은 자동 승인을 켜기 전에 더 많이, 더 깨끗하게 검증해야 한다(법무·재무가 인사보다 더 엄격).
DOMAIN_ELIGIBILITY = {"legal": (50, 0.98), "finance": (50, 0.98), "hr": (30, 0.97)}
AUTO_LOOKBACK_DAYS = 90
SAMPLE_EVERY = 10  # 자동 승인 대상 10건마다 1건은 사람이 본다(조직 설정 "표본 검토율"의 처음 값 10%와 같다)
SAMPLE_MIN_PER_WEEK = 5  # 업무량이 적어도 회사 전체에서 한 주에 이만큼은 본다(운영 표준 EVD-06, 2026-12-19)

# 금액 기반 위험 가산(2026-12-26, D1) — 결과물 본문에 적힌 금액이 도메인별 기준을 넘으면 위험을 올려,
# 사실상 자동 승인 대상에서 뺀다(위험도가 '낮음'이 아니면 `auto_approval_check()`가 통과시키지 않는다).
DOMAIN_AMOUNT_THRESHOLDS = {"legal": 1_000_000_000, "finance": 1_000_000_000, "hr": 50_000_000}
_AMOUNT_UNITS = {"조": 1e12, "억": 1e8, "천만": 1e7, "백만": 1e6, "만": 1e4}
_AMOUNT_RE = re.compile(
    r"(?<![\w.])(\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)\s*(천만|백만|조|억|만)(?:\s*원)?"
)


def _max_amount(text: str | None) -> float:
    """본문에 적힌 금액(단위 포함) 중 가장 큰 값 — 원 단위. 단위가 없는 맨 숫자는 금액인지 알 수 없어 뺀다."""
    best = 0.0
    for m in _AMOUNT_RE.finditer(text or ""):
        try:
            value = float(m.group(1).replace(",", "")) * _AMOUNT_UNITS[m.group(2)]
        except (ValueError, KeyError):
            continue
        best = max(best, value)
    return best

CHECK_LABELS = {
    "A": "목표 달성", "B": "행동 무결성", "C": "신뢰성", "D": "응답 시간", "E": "보안", "F": "협업", "G": "근거 제시",
    "numeric_grounding": "숫자 근거", "quote_grounding": "인용 근거", "term_consistency": "용어 일관성",
    "lexicon_check": "용어집", "code_syntax": "코드 문법", "test_execution": "테스트 실행",
    "browser_execution": "화면 실행", "deliverable_runnable": "실행 가능", "document_check": "문서 점검", "claimed_tests": "시험 주장", "review_findings": "검토 지적", "requirements_traceability": "요구사항 추적",
    "plan_coverage": "계획 대비 누락", "review_verdict": "검토자 판정", "required_tools": "필수 도구",
    "external_data": "외부 데이터", "checker_crosscheck": "점검기 대조", "delegation_check": "위임",
    "id_reuse": "ID 재사용",  # 2026-12-26, E4 — 코드 로직 결함(정적 분석)
}
# 이 항목이 미달이면 내용이 사실과 다를 수 있어 위험도를 더 올린다.
_FACT_CHECKS = {"numeric_grounding", "quote_grounding", "term_consistency", "C", "G"}
_NOTE_KEYS = ("note", "summary", "detail", "reason", "message")

SCHEMA = """
CREATE TABLE IF NOT EXISTS approval_recommendations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_stage_id INTEGER NOT NULL UNIQUE,
    template_id INTEGER NOT NULL,
    stage_id INTEGER NOT NULL,
    risk_level TEXT NOT NULL,
    risk_score INTEGER NOT NULL,
    recommended TEXT NOT NULL,
    decided TEXT,
    auto INTEGER NOT NULL DEFAULT 0,
    sampled INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    decided_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_approval_recs_template ON approval_recommendations(template_id, created_at);
"""


def ensure_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA)


# ---------------------------------------------------------------- 점검 결과 요약

def _note_of(v: dict) -> str:
    for k in _NOTE_KEYS:
        if isinstance(v.get(k), str) and v[k].strip():
            return v[k].strip()[:200]
    for k in ("issues", "suspects", "missing", "sources", "blocked_tools"):
        items = v.get(k)
        if isinstance(items, list) and items:
            parts = [i if isinstance(i, str) else json.dumps(i, ensure_ascii=False) for i in items[:3]]
            return (", ".join(parts))[:200]
    return ""


def summarize_checks(gate_scores: dict | None) -> list[dict]:
    """점검 항목마다 {key, label, status(ok·warn·fail·not_measured), note}."""
    out = []
    for key, v in (gate_scores or {}).items():
        if key.startswith("_") or not isinstance(v, dict):
            continue
        # 상태 규칙은 평가 도구 `findings.check_status`(화면 "확인할 점"·리포트·보정과 같은 규칙, 2026-12-08). 이 플랫폼의
        # 참고 점검이 쓰기 막힘(`blocked`)·판정 불일치(`disagree`)를 알리면 경고로 올린다.
        status = check_status(v) or "ok"
        if status == "ok" and v.get("advisory") and (v.get("blocked") or v.get("disagree")):
            status = "warn"
        if key == "checker_crosscheck" and v.get("disagree"):
            status = "warn"
        out.append({"key": key, "label": CHECK_LABELS.get(key, key), "status": status, "note": _note_of(v)})
    order = {"fail": 0, "warn": 1, "ok": 2, "not_measured": 3}
    out.sort(key=lambda c: (order[c["status"]], c["label"]))
    return out


def _diff(prev: str | None, cur: str | None) -> dict | None:
    if prev is None or cur is None:
        return None
    a, b = prev.splitlines(), cur.splitlines()
    added = removed = 0
    sample: list[str] = []
    for line in difflib.unified_diff(a, b, lineterm="", n=0):
        if line.startswith(("+++", "---", "@@")):
            continue
        if line.startswith("+"):
            added += 1
        elif line.startswith("-"):
            removed += 1
        if len(sample) < 12 and line[:1] in "+-" and line[1:].strip():
            sample.append(line[:160])
    return {"added": added, "removed": removed, "sample": sample,
            "similarity": round(difflib.SequenceMatcher(None, prev[:20000], cur[:20000]).ratio(), 2)}


# ---------------------------------------------------------------- 위험도

def _stage_history(conn: sqlite3.Connection, stage_id: int) -> dict:
    """이 단계의 최근 90일 사람 결정 — 반려율."""
    try:
        r = conn.execute(
            "SELECT COUNT(*) AS n, SUM(CASE WHEN decided = 'rejected' THEN 1 ELSE 0 END) AS rej "
            "FROM approval_recommendations WHERE stage_id = ? AND auto = 0 AND decided IS NOT NULL "
            "AND created_at >= datetime('now', ?)", (stage_id, f"-{AUTO_LOOKBACK_DAYS} days")).fetchone()
    except sqlite3.OperationalError:
        return {"decisions": 0, "rejections": 0}
    return {"decisions": r["n"] or 0, "rejections": r["rej"] or 0}


def assess(conn: sqlite3.Connection, *, domain: str | None, stage_id: int | None, gate_scores: dict | None,
           escalated: bool, requires_judgment: bool, after_human_rejection: bool, text: str | None = None) -> dict:
    """위험도 점수와 근거. 0~1 낮음, 2~4 보통, 5 이상 높음. `text`(결과물 본문, 2026-12-26 D1) —
    도메인별 금액 기준을 넘는 금액이 있으면 위험을 올린다(도메인이 없거나 기준이 없으면 보지 않음)."""
    score = 0
    factors: list[str] = []
    checks = summarize_checks(gate_scores)
    fails = [c for c in checks if c["status"] == "fail"]
    warns = [c for c in checks if c["status"] == "warn"]
    if requires_judgment:
        score += 5
        factors.append("사람 판단 필수로 지정된 업무")
    if escalated:
        score += 3
        factors.append("자동 재시도로 기준을 맞추지 못해 넘어온 결과")
    if fails:
        score += min(4, 2 * len(fails))
        factors.append("미달 점검: " + ", ".join(c["label"] for c in fails[:4]))
        if any(c["key"] in _FACT_CHECKS for c in fails):
            score += 1
            factors.append("숫자·인용·사실 근거가 확인되지 않은 부분")
    gs = gate_scores or {}
    if (gs.get("external_data") or {}).get("blocked"):
        score += 3
        factors.append("외부 데이터를 읽은 뒤 쓰기 도구가 막힘")
    elif isinstance(gs.get("external_data"), dict) and not gs["external_data"].get("not_measured"):
        score += 1
        factors.append("외부 데이터(사내 DB·메일 등)를 읽어 작성")
    if (gs.get("checker_crosscheck") or {}).get("disagree"):
        score += 3
        factors.append("점검기와 검토자 판정이 다름")
    elif warns:
        score += 1
        factors.append("확인할 점: " + ", ".join(c["label"] for c in warns[:3]))
    if domain in DOMAIN_RISK_WEIGHTS:
        score += DOMAIN_RISK_WEIGHTS[domain]
        factors.append({"legal": "법무", "hr": "인사", "finance": "재무"}[domain] + " 업무")
    threshold = DOMAIN_AMOUNT_THRESHOLDS.get(domain) if domain else None
    if threshold:
        amount = _max_amount(text)
        if amount > threshold:
            score += 3
            factors.append(f"금액 {amount:,.0f}원이 기준({threshold:,.0f}원)을 넘음")
    if after_human_rejection:
        score += 1
        factors.append("사람이 한 번 반려한 뒤 다시 쓴 결과")
    if stage_id is not None:
        h = _stage_history(conn, stage_id)
        if h["decisions"] >= 5 and h["rejections"] / h["decisions"] >= 0.2:
            score += 2
            factors.append(f"이 단계는 최근 사람 결정 {h['decisions']}건 중 {h['rejections']}건 반려")
        elif h["decisions"] >= 10 and h["rejections"] == 0:
            score = max(0, score - 1)
            factors.append(f"이 단계는 최근 사람 결정 {h['decisions']}건 모두 승인")
    level = "low" if score <= 1 else ("medium" if score <= 4 else "high")
    advice = {"low": "승인 권장 — 지적된 문제가 없습니다. 내용을 훑어보고 결정하세요.",
              "medium": "내용 확인 후 결정 — 아래 확인할 점을 먼저 보세요.",
              "high": "신중 검토 — 아래 근거를 하나씩 확인하세요."}[level]
    return {"level": level, "score": score, "factors": factors or ["지적된 문제 없음"],
            "recommended": "approve" if level == "low" else "review", "advice": advice}


# ---------------------------------------------------------------- 결재 한 건 요약

def _template_of_stage(conn: sqlite3.Connection, stage_id: int):
    return conn.execute(
        "SELECT t.id, t.name, t.domain FROM pipeline_stages s JOIN pipeline_templates t ON t.id = s.pipeline_template_id "
        "WHERE s.id = ?", (stage_id,)).fetchone()


def _past_rejections(conn: sqlite3.Connection, stage_id: int, exclude_run_stage: int, limit: int = 3) -> list[str]:
    rows = conn.execute(
        "SELECT decision_reason FROM pipeline_run_stages WHERE stage_id = ? AND status = 'rejected' "
        "AND decision_reason IS NOT NULL AND TRIM(decision_reason) != '' AND id != ? ORDER BY id DESC LIMIT ?",
        (stage_id, exclude_run_stage, limit)).fetchall()
    return [r[0][:200] for r in rows]


def _active_lessons(conn: sqlite3.Connection, stage_id: int) -> list[str]:
    try:
        return [r[0] for r in conn.execute(
            "SELECT text FROM stage_lessons WHERE stage_id = ? AND status = 'active' ORDER BY id", (stage_id,))]
    except sqlite3.OperationalError:
        return []


def brief_for_run_stage(conn: sqlite3.Connection, run_stage_id: int) -> dict:
    rs = conn.execute("SELECT * FROM pipeline_run_stages WHERE id = ?", (run_stage_id,)).fetchone()
    if rs is None:
        raise LookupError("pipeline_run_stage_not_found")
    run = conn.execute("SELECT * FROM pipeline_runs WHERE id = ?", (rs["pipeline_run_id"],)).fetchone()
    stage = conn.execute("SELECT * FROM pipeline_stages WHERE id = ?", (rs["stage_id"],)).fetchone()
    tpl = _template_of_stage(conn, rs["stage_id"])
    task = conn.execute("SELECT requires_human_judgment FROM tasks WHERE id = ?", (run["task_id"],)).fetchone()
    total = conn.execute("SELECT COUNT(*) FROM pipeline_stages WHERE pipeline_template_id = ?",
                         (stage["pipeline_template_id"],)).fetchone()[0]
    try:
        gate_scores = json.loads(rs["gate_scores"]) if rs["gate_scores"] else {}
    except ValueError:
        gate_scores = {}
    prev = conn.execute(
        "SELECT output, status, decision_reason, attempt FROM pipeline_run_stages WHERE pipeline_run_id = ? "
        "AND stage_id = ? AND id < ? AND output IS NOT NULL ORDER BY id DESC LIMIT 1",
        (rs["pipeline_run_id"], rs["stage_id"], rs["id"])).fetchone()
    after_rejection = prev is not None and prev["status"] == "rejected"
    requires_judgment = bool(task and task["requires_human_judgment"])
    risk = assess(conn, domain=tpl["domain"] if tpl else None, stage_id=rs["stage_id"], gate_scores=gate_scores,
                  escalated=rs["status"] == "escalated", requires_judgment=requires_judgment,
                  after_human_rejection=after_rejection, text=rs["output"])
    checks = summarize_checks(gate_scores)
    attention = []
    if rs["status"] == "escalated":
        attention.append(f"자동 재시도 {rs['attempt']}번으로 기준을 맞추지 못해 사람에게 넘어왔습니다 — 승인하면 이대로 다음 단계로, 반려하면 다시 작성합니다.")
    if requires_judgment:
        attention.append("이 업무는 '사람 판단 필수'로 지정돼 있습니다.")
    for c in checks:
        if c["status"] in ("fail", "warn"):
            attention.append(f"{c['label']}: " + (c["note"] or ("미달" if c["status"] == "fail" else "확인 필요")))
    for item in (gate_scores.get("review_findings") or {}).get("items") or []:  # 남은 지적을 하나씩(2026-12-10)
        if item.get("status") != "resolved" and item.get("severity") != "경미":
            attention.append(f"검토 지적 {item['id']}({item['severity']}): {item['problem']}")
    verdict = gate_scores.get("review_verdict") or {}
    if isinstance(verdict, dict) and verdict.get("note") and not any(a.startswith("검토자 판정") for a in attention):
        attention.append("검토자 의견: " + str(verdict["note"])[:200])
    return {
        "supported": True,
        "kind": "pipeline_run_stage",
        "title": f"{tpl['name'] if tpl else ''} — {stage['seq_order']}/{total}단계 {stage['name']}",
        "context": {
            "template_id": tpl["id"] if tpl else None, "template_name": tpl["name"] if tpl else None,
            "stage_name": stage["name"], "seq_order": stage["seq_order"], "stage_count": total,
            "attempt": rs["attempt"], "max_retry": stage["max_retry"], "status": rs["status"],
            "waiting_since": rs["created_at"], "run_id": run["id"], "task_id": run["task_id"],
            "requires_human_approval": bool(stage["requires_human_approval"]),
        },
        "risk": risk,
        "checks": checks,
        "checks_summary": _checks_summary(checks),
        "attention": attention,
        "changes": ({**(_diff(prev["output"], rs["output"]) or {}), "against": f"{prev['attempt']}차 시도",
                     "previous_rejection_reason": prev["decision_reason"] if after_rejection else None}
                    if prev is not None else None),
        "past_rejections": _past_rejections(conn, rs["stage_id"], rs["id"]),
        "active_lessons": _active_lessons(conn, rs["stage_id"]),
        # 1단계에서 AI가 확인을 요청한 것(2026-12-10) — 답을 적고 승인하면 다음 단계가 그 답을 받는다
        "open_questions": stage_checks.open_questions(rs["output"]) if stage["is_requirements_source"] or stage["seq_order"] == 1 else [],
        "action": _action_preview(conn, rs["id"]),
        # 사람 확인 도구의 실행 요청(2026-11-29) — "승인하고 실행"을 누르면 실행된다.
        "tool_requests": _tool_requests_preview(conn, rs["id"]),
        "numeric_review": numeric_flags(gate_scores),
    }


def _tool_requests_preview(conn: sqlite3.Connection, run_stage_id: int) -> list[dict]:
    from hair_platform import tool_requests

    return [{"id": r["id"], "tool": r["tool_label"], "arguments": r["arguments"], "status": r["status"],
             "status_label": r["status_label"], "result": (r["result"] or "")[:300]} for r in tool_requests.for_run_stage(conn, run_stage_id)]


def _action_preview(conn: sqlite3.Connection, run_stage_id: int) -> dict | None:
    from hair_platform import stage_actions

    try:
        return stage_actions.preview(conn, run_stage_id)
    except sqlite3.OperationalError:
        return None


def brief_for_deliverable(conn: sqlite3.Connection, deliverable_id: int) -> dict:
    d = conn.execute("SELECT * FROM deliverables WHERE id = ?", (deliverable_id,)).fetchone()
    if d is None:
        raise LookupError("deliverable_not_found")
    ev = conn.execute("SELECT gate_scores FROM agent_evaluations WHERE deliverable_id = ? ORDER BY id DESC LIMIT 1",
                      (deliverable_id,)).fetchone()
    try:
        gate_scores = json.loads(ev["gate_scores"]) if ev else {}
    except ValueError:
        gate_scores = {}
    task = conn.execute("SELECT role_name, requires_human_judgment FROM tasks WHERE id = ?", (d["task_id"],)).fetchone()
    prev = conn.execute("SELECT content FROM deliverables WHERE id = ?", (d["revises_id"],)).fetchone() if d["revises_id"] else None
    requires_judgment = bool(task and task["requires_human_judgment"])
    risk = assess(conn, domain=None, stage_id=None, gate_scores=gate_scores, escalated=False,
                  requires_judgment=requires_judgment, after_human_rejection=prev is not None)
    checks = summarize_checks(gate_scores)
    attention = [f"{c['label']}: " + (c["note"] or ("미달" if c["status"] == "fail" else "확인 필요"))
                 for c in checks if c["status"] in ("fail", "warn")]
    if requires_judgment:
        attention.insert(0, "이 업무는 '사람 판단 필수'로 지정돼 있습니다.")
    if not gate_scores:
        attention.append("자동 품질 점검 기록이 없는 결과물입니다(사람이 작성했거나 점검 전) — 내용을 직접 확인하세요.")
    return {
        "supported": True, "kind": "deliverable",
        "title": f"결과물 #{d['id']} — {task['role_name'] if task else ''}",
        "context": {"task_id": d["task_id"], "author_type": d["author_type"], "created_at": d["created_at"],
                    "status": d["status"], "revises_id": d["revises_id"]},
        "risk": risk, "checks": checks, "checks_summary": _checks_summary(checks), "attention": attention,
        "changes": ({**(_diff(prev["content"], d["content"]) or {}), "against": f"이전 판 #{d['revises_id']}",
                     "previous_rejection_reason": None} if prev is not None else None),
        "past_rejections": [], "active_lessons": [], "action": None, "tool_requests": [],
        "numeric_review": numeric_flags(gate_scores),
    }


def _checks_summary(checks: list[dict]) -> dict:
    measured = [c for c in checks if c["status"] != "not_measured"]
    return {"measured": len(measured), "ok": sum(1 for c in measured if c["status"] == "ok"),
            "warn": sum(1 for c in measured if c["status"] == "warn"),
            "fail": sum(1 for c in measured if c["status"] == "fail")}


def _has_summary(conn: sqlite3.Connection, deliverable_id: int) -> bool:
    try:
        row = conn.execute(
            "SELECT 1 FROM evaluation_reports r JOIN agent_evaluations e ON e.id = r.evaluation_id "
            "WHERE e.deliverable_id = ? AND r.data_json IS NOT NULL LIMIT 1", (deliverable_id,)).fetchone()
    except sqlite3.OperationalError:
        return False
    return row is not None


def brief_for_approval(conn: sqlite3.Connection, approval_id: int) -> dict:
    a = conn.execute("SELECT * FROM approvals WHERE id = ?", (approval_id,)).fetchone()
    if a is None:
        raise LookupError("approval_not_found")
    if a["subject_type"] == "pipeline_run_stage":
        out = brief_for_run_stage(conn, a["subject_id"])
        rs = conn.execute("SELECT deliverable_id FROM pipeline_run_stages WHERE id = ?", (a["subject_id"],)).fetchone()
        out["deliverable_id"] = rs["deliverable_id"] if rs else None
    elif a["subject_type"] == "deliverable":
        out = brief_for_deliverable(conn, a["subject_id"])
        out["deliverable_id"] = a["subject_id"]
    else:
        return {"supported": False, "kind": a["subject_type"], "approval_id": approval_id}
    out["approval_id"] = approval_id
    # 평가 요약(2026-12-09, 평가 개선 H12) — 결재 화면 안에서 펼쳐 본다(`/api/deliverables/{id}/evaluation-summary`)
    out["has_evaluation_summary"] = bool(out["deliverable_id"]) and _has_summary(conn, out["deliverable_id"])
    return out


# ---------------------------------------------------------------- 추천 대 실제 결정

def record_decision(conn: sqlite3.Connection, run_stage_id: int, approved: bool) -> None:
    """파이프라인 단계 결재의 최종 결정을 그 시점 추천과 함께 남긴다(커밋은 호출자). 같은 단계 기록은 한 줄."""
    try:
        b = brief_for_run_stage(conn, run_stage_id)
        rs = conn.execute("SELECT stage_id FROM pipeline_run_stages WHERE id = ?", (run_stage_id,)).fetchone()
        conn.execute(
            "INSERT INTO approval_recommendations (run_stage_id, template_id, stage_id, risk_level, risk_score, "
            "recommended, decided, decided_at) VALUES (?, ?, ?, ?, ?, ?, ?, datetime('now')) "
            "ON CONFLICT(run_stage_id) DO UPDATE SET decided = excluded.decided, decided_at = excluded.decided_at",
            (run_stage_id, b["context"]["template_id"], rs["stage_id"], b["risk"]["level"], b["risk"]["score"],
             b["risk"]["recommended"], "approved" if approved else "rejected"),
        )
    except (sqlite3.OperationalError, LookupError):
        pass


def _domain_of_template(conn: sqlite3.Connection, template_id: int) -> str | None:
    r = conn.execute("SELECT domain FROM pipeline_templates WHERE id = ?", (template_id,)).fetchone()
    return r["domain"] if r else None


def _eligibility_requirement(domain: str | None) -> tuple[int, float]:
    if domain is None:
        return (AUTO_MIN_DECISIONS, AUTO_MIN_APPROVAL_RATE)
    return DOMAIN_ELIGIBILITY.get(domain, (AUTO_MIN_DECISIONS, AUTO_MIN_APPROVAL_RATE))


def agreement(conn: sqlite3.Connection, template_id: int) -> dict:
    """최근 90일 추천 대 사람 결정 — 위험도별 건수·승인율, 자동 승인 수, 자동 승인을 켤 수 있는지.
    자격 기준(건수·승인율)은 도메인별로 다르다(2026-12-26, D1 — `DOMAIN_ELIGIBILITY`)."""
    try:
        rows = conn.execute(
            "SELECT risk_level, decided, auto, sampled FROM approval_recommendations WHERE template_id = ? "
            "AND created_at >= datetime('now', ?)", (template_id, f"-{AUTO_LOOKBACK_DAYS} days")).fetchall()
    except sqlite3.OperationalError:
        rows = []
    by = {}
    for lvl in ("low", "medium", "high"):
        human = [r for r in rows if r["risk_level"] == lvl and not r["auto"] and r["decided"]]
        appr = sum(1 for r in human if r["decided"] == "approved")
        by[lvl] = {"decisions": len(human), "approved": appr, "approval_rate": (appr / len(human)) if human else None}
    low = by["low"]
    min_decisions, min_approval_rate = _eligibility_requirement(_domain_of_template(conn, template_id))
    eligible = low["decisions"] >= min_decisions and (low["approval_rate"] or 0) >= min_approval_rate
    enabled = bool(_policy_on(conn, template_id))
    # 표본 간격은 반려율에 따라 바뀐다(2026-12-17, EVD-06) — 화면이 지금 간격과 그 이유를 보여 준다.
    try:
        sample = sample_every(conn, template_id)
    except sqlite3.OperationalError:
        sample = {"every": SAMPLE_EVERY, "why": "기본"}
    return {
        "by_level": by, "auto_approved": sum(1 for r in rows if r["auto"]),
        "eligible": eligible, "enabled": enabled, "active": enabled and eligible,
        "requirement": {"min_decisions": min_decisions, "min_approval_rate": min_approval_rate,
                        "lookback_days": AUTO_LOOKBACK_DAYS, "sample_every": sample["every"], "sample_why": sample["why"]},
        # 수치 근거 검사의 헛걸림 비율(결재자 확인 기준, 전체 — 2026-12-02)
        "numeric_review": numeric_review_stats(conn, AUTO_LOOKBACK_DAYS),
    }


# ---------------------------------------------------------------- 낮은 위험 자동 승인

def _policy_on(conn: sqlite3.Connection, template_id: int) -> int:
    try:
        r = conn.execute("SELECT auto_approve_low_risk FROM pipeline_templates WHERE id = ?", (template_id,)).fetchone()
    except sqlite3.OperationalError:
        return 0
    return int(r[0] or 0) if r else 0


def set_policy(conn: sqlite3.Connection, actor_id: int, template_id: int, enabled: bool) -> dict:
    from hair_platform import process_learning

    if conn.execute("SELECT 1 FROM pipeline_templates WHERE id = ?", (template_id,)).fetchone() is None:
        raise LookupError("pipeline_template_not_found")
    before = bool(_policy_on(conn, template_id))
    if enabled and not agreement(conn, template_id)["eligible"]:
        raise ValueError("auto_approval_not_eligible")
    if enabled:  # 베팅 단계 — 가치 가설 카드가 있어야 한다(2026-12-17, VAL-01·03)
        from hair_platform import value_hypothesis

        value_hypothesis.require_complete(conn, template_id, "낮은 위험 자동 승인 켜기")
    if before == enabled:
        return agreement(conn, template_id)
    conn.execute("UPDATE pipeline_templates SET auto_approve_low_risk = ? WHERE id = ?", (1 if enabled else 0, template_id))
    process_learning.record_change(conn, actor_id, template_id, None, "approval_policy",
                                   "결재 정책 — 낮은 위험 자동 승인 " + ("켬" if enabled else "끔"),
                                   {"auto_approve_low_risk": before}, {"auto_approve_low_risk": enabled})
    audit.record(conn, actor_id, "approval_policy_changed", "pipeline_template", template_id,
                 before={"auto_approve_low_risk": before}, after={"auto_approve_low_risk": enabled})
    conn.commit()
    return agreement(conn, template_id)


# 수치 근거 확인(2026-12-02, 사용자 결정 "require review") — 숫자 근거 검사(`numeric_check`)는 "근거 자료로 재현되지 않는다"만
# 알리고 틀렸다고 단정하지 않는다(여러 단계 계산·반올림·사람이 준 맥락의 숫자도 걸릴 수 있다). 그래서 결재를 막지 않고:
# (1) 사람이 없는 자동 승인은 하지 않는다 (2) 사람 결재자는 걸린 숫자마다 "맞음"·"고침"을 표시해야 승인할 수 있다
# (3) 그 표시를 모아 검사가 헛걸린 비율을 보여 준다(검사 규칙 조정 근거).
NUMERIC_VERDICTS = ("correct", "corrected")


def numeric_flags(gate_scores: dict | None) -> list[dict]:
    """수치 근거 검사에서 근거로 재현되지 않은 숫자 — 결재자가 하나씩 확인한다."""
    n = (gate_scores or {}).get("numeric_grounding")
    if not isinstance(n, dict) or n.get("not_measured") or n.get("passed") is not False:
        return []
    return [{"index": i, "text": c.get("text"), "sentence": c.get("sentence")}
            for i, c in enumerate(n.get("unsupported") or [])]


def gate_scores_for_approval(conn: sqlite3.Connection, approval) -> dict:
    """결재 대상(파이프라인 단계 결과·결과물)의 최신 Gate 기록."""
    if approval["subject_type"] == "pipeline_run_stage":
        row = conn.execute("SELECT gate_scores FROM pipeline_run_stages WHERE id = ?", (approval["subject_id"],)).fetchone()
    elif approval["subject_type"] == "deliverable":
        row = conn.execute("SELECT gate_scores FROM agent_evaluations WHERE deliverable_id = ? ORDER BY id DESC LIMIT 1",
                           (approval["subject_id"],)).fetchone()
    else:
        return {}
    try:
        return json.loads(row["gate_scores"]) if row and row["gate_scores"] else {}
    except ValueError:
        return {}


def check_numeric_confirmations(flags: list[dict], confirmations: list[str] | None) -> None:
    """승인하려면 걸린 숫자마다 판정이 있어야 한다 — 없거나 모자라면 `numeric_review_required`."""
    if not flags:
        return
    if not confirmations or len(confirmations) != len(flags) or any(v not in NUMERIC_VERDICTS for v in confirmations):
        raise ValueError("numeric_review_required")


def numeric_review_stats(conn: sqlite3.Connection, days: int = 90) -> dict:
    """결재자의 수치 확인 결과 — 검사가 헛걸린 비율(맞음) 대 실제로 고친 비율(고침)."""
    rows = conn.execute(
        "SELECT after_value FROM audit_log WHERE action = 'numeric_claims_reviewed' "
        "AND created_at >= datetime('now', ?)", (f"-{int(days)} days",)).fetchall()
    correct = corrected = 0
    for r in rows:
        try:
            verdicts = (json.loads(r["after_value"]) or {}).get("verdicts") or []
        except ValueError:
            continue
        correct += sum(1 for v in verdicts if v == "correct")
        corrected += sum(1 for v in verdicts if v == "corrected")
    total = correct + corrected
    return {"reviews": len(rows), "flagged": total, "confirmed_correct": correct, "corrected": corrected,
            "false_alarm_rate": round(correct / total, 3) if total else None}


def _irreversible(conn: sqlite3.Connection, stage) -> bool:
    """영향이 크거나 되돌리기 어려운 결과(EVD-05) — 자동 승인·표본 검토 대상에서 늘 뺀다.
    - 개인에게 중대한 결정을 확정하는 파이프라인('자동화된 결정', PPL-05)
    - 고위험(risk_tier='high')으로 매긴 에이전트가 맡는 단계(금지선의 고위험 에이전트 포함)
    - 법무·인사·재무 업무(`HIGH_RISK_DOMAINS`) — 위험 점수는 '최근 모두 승인'이면 1점 깎여 낮음이 될 수 있어(실제로 돌려 확인,
      2026-12-17) 점수와 상관없이 뺀다
    밖으로 나가는 실행 동작(메일·웹훅·커밋)은 위의 실행 동작 검사에서 이미 걸린다."""
    from hair_platform import automated_decisions

    if stage["pipeline_template_id"] in automated_decisions.flagged_templates(conn):
        return True
    tpl = conn.execute("SELECT domain FROM pipeline_templates WHERE id = ?", (stage["pipeline_template_id"],)).fetchone()
    if tpl is not None and tpl["domain"] in HIGH_RISK_DOMAINS:
        return True
    roles = [stage["lead_role_name"]] if "lead_role_name" in stage.keys() and stage["lead_role_name"] else []
    roles += [r[0] for r in conn.execute("SELECT role_name FROM pipeline_stage_agents WHERE stage_id = ?", (stage["id"],))]
    if not roles:
        return False
    marks = ",".join("?" * len(roles))
    return conn.execute(f"SELECT 1 FROM agent_pool WHERE risk_tier = 'high' AND status != 'deprecated' AND role_name IN ({marks}) LIMIT 1",  # noqa: S608
                        roles).fetchone() is not None


def auto_approval_check(conn: sqlite3.Connection, stage, task_requires_judgment: bool, gate_scores: dict,
                        needs_human_for_gates: bool, stage_output: str | None = None) -> dict | None:
    """사람 승인 단계를 통과한 결과를 자동 승인해도 되면 위험도 결과를, 아니면 None.
    사람 승인이 '단계 설정' 때문일 때만 대상이다(업무의 사람 판단 필수·Gate 사유는 항상 사람).
    `stage_output`(2026-12-26, D1) — 도메인별 금액 기준 확인용(`assess()`에 그대로 전달)."""
    if not stage["requires_human_approval"] or task_requires_judgment or needs_human_for_gates:
        return None
    if numeric_flags(gate_scores):
        return None  # 근거로 재현되지 않은 숫자가 있으면 사람이 확인한다(2026-12-02)
    from hair_platform import stage_actions

    if stage_actions.get_for_stage(conn, stage["id"], active_only=True) is not None:
        return None  # 밖으로 나가는 실행 동작이 붙은 단계는 항상 사람이 승인(2026-11-27, 4단계)
    template_id = stage["pipeline_template_id"]
    if _irreversible(conn, stage):
        return None  # 되돌리기 어려운 결과는 건별 승인(2026-12-17, 운영 표준 EVD-05)
    if not _policy_on(conn, template_id):
        return None
    if not agreement(conn, template_id)["eligible"]:
        return None
    tpl = conn.execute("SELECT domain FROM pipeline_templates WHERE id = ?", (template_id,)).fetchone()
    risk = assess(conn, domain=tpl["domain"] if tpl else None, stage_id=stage["id"], gate_scores=gate_scores,
                  escalated=False, requires_judgment=False, after_human_rejection=False, text=stage_output)
    if risk["level"] != "low":
        return None
    seen = conn.execute(
        "SELECT COUNT(*) FROM approval_recommendations WHERE template_id = ? AND risk_level = 'low' AND (auto = 1 OR sampled = 1)",
        (template_id,)).fetchone()[0]
    if sampled_this_week(conn) < SAMPLE_MIN_PER_WEEK or (seen + 1) % sample_every(conn, template_id)["every"] == 0:
        return {**risk, "sample": True}
    return risk


SAMPLE_EVERY_MIN = 3
SAMPLE_CLEAN_DAYS = 180  # 두 분기 동안 표본에서 오류가 없으면 절반으로 줄인다(10% → 5%)
SAMPLE_RATE_MIN_DECIDED = 10


def sampled_this_week(conn: sqlite3.Connection) -> int:
    """최근 7일 동안 사람에게 보낸 표본 수 — 파이프라인마다가 아니라 회사 전체로 센다(작은 업무마다 5건씩 보면 자동 승인이 뜻을 잃는다)."""
    return conn.execute("SELECT COUNT(*) FROM approval_recommendations WHERE sampled = 1 AND created_at >= datetime('now', '-7 days')").fetchone()[0]


def sample_every(conn: sqlite3.Connection, template_id: int, days: int = 90) -> dict:
    """표본 사후 검토 간격 — 조직 설정(`org_policy.oversight`의 표본 검토율, 처음 값 10%)에서 시작해, 오류가 잦으면(10% 이상) 3건마다
    1건으로 늘리고, 두 분기 동안 오류가 없으면 절반으로 줄인다. 오류가 다시 나오면 설정값으로 돌아간다(EVD-06)."""
    from hair_platform import org_policy

    base = max(1, round(100 / org_policy.oversight(conn)["sample_rate_pct"]))
    rows = conn.execute("SELECT decided, created_at >= datetime('now', ?) AS recent, created_at <= datetime('now', ?) AS old "
                        "FROM approval_recommendations WHERE template_id = ? AND sampled = 1 AND decided IS NOT NULL",
                        (f"-{int(days)} days", f"-{SAMPLE_CLEAN_DAYS} days", template_id)).fetchall()
    recent = [r for r in rows if r["recent"]]
    n = len(recent)
    rejected = sum(1 for r in recent if r["decided"] != "approved")
    rate = rejected / n if n else None
    half_year = [r for r in rows if not r["old"]]
    clean = len(half_year) >= 2 * SAMPLE_RATE_MIN_DECIDED and any(r["old"] for r in rows) and all(r["decided"] == "approved" for r in half_year)
    if n >= SAMPLE_RATE_MIN_DECIDED and rate >= 0.1:
        every, why = min(base, SAMPLE_EVERY_MIN), "표본 반려 10% 이상 — 더 자주 본다"
    elif clean and base > 1:
        every, why = base * 2, "두 분기 동안 표본 반려 없음 — 절반만 본다"
    else:
        every, why = base, f"기본(표본 {n}건 · 반려 {rejected}건)"
    return {"template_id": template_id, "every": every, "decided": n, "rejected": rejected,
            "error_rate": round(rate, 3) if rate is not None else None, "why": why}


def mark_sampled(conn: sqlite3.Connection, stage, run_stage_id: int, risk: dict) -> None:
    """표본 검토로 사람에게 보낸 낮은 위험 건(커밋은 호출자) — 결정은 결재 때 채워진다."""
    conn.execute(
        "INSERT OR IGNORE INTO approval_recommendations (run_stage_id, template_id, stage_id, risk_level, risk_score, "
        "recommended, sampled) VALUES (?, ?, ?, 'low', ?, 'approve', 1)",
        (run_stage_id, stage["pipeline_template_id"], stage["id"], risk["score"]))


def record_auto_approval(conn: sqlite3.Connection, actor_id: int, stage, run_stage_id: int, risk: dict) -> None:
    """자동 승인 기록(커밋은 호출자) — 감사 기록과 추천 대 결정 표에 남는다."""
    conn.execute(
        "INSERT OR IGNORE INTO approval_recommendations (run_stage_id, template_id, stage_id, risk_level, risk_score, "
        "recommended, decided, auto, decided_at) VALUES (?, ?, ?, 'low', ?, 'approve', 'approved', 1, datetime('now'))",
        (run_stage_id, stage["pipeline_template_id"], stage["id"], risk["score"]))
    audit.record(conn, actor_id, "pipeline_stage_auto_approved", "pipeline_run_stage", run_stage_id,
                 after={"risk_score": risk["score"], "factors": risk["factors"]})
