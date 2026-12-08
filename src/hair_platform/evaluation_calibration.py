"""평가 판정 보정(2026-12-07, Agent-Evaluator 1.2 `gate_calibration`) — 자동 평가(Gate A-G)의 통과·미달이 사람의 결재
(결과물 승인·반려)와 얼마나 맞는지 잰다.

사람 판정은 **사람이 결재한** 결과물만 쓴다 — 결재(`approvals`)로 승인·반려된 결과물, 또는 사람이 결재한 파이프라인
단계의 결과물(`agent_evaluation.auto_fit_detail()`과 같은 기준). 파이프라인이 자동으로 승인 상태로 만든 중간 결과물은
사람 판정이 아니므로 뺀다.

Gate마다 "그 Gate의 통과·미달 = 사람의 승인·반려"로 견준다. Gate는 각자 다른 면(목표 달성·근거 설명…)을 재므로 모든
Gate가 사람 판정과 맞을 필요는 없다 — 이 표는 어느 Gate가 사람의 판단을 잘 대변하는지, 기준값을 어디에 두면 사람과 가장
잘 맞는지(권장 기준)를 보여 준다. "종합"은 이 플랫폼의 종합 판정(측정한 Gate 중 미달이 하나도 없으면 통과)이다.
"""

from __future__ import annotations

import json
import sqlite3

from agent_evaluator.gate_calibration import GateLabel, calibrate_gates
from agent_evaluator.outcomes import OutcomeLabel, finding_accuracy

from hair_platform.agent_evaluation import GATE_IDS, has_failing_gate

# 이보다 적으면 수치가 우연에 크게 흔들린다 — 화면에 "표본 부족"으로 표시한다.
MIN_SAMPLES = 10

_HUMAN_DECIDED = (
    "SELECT d.id, d.status, "
    " (SELECT ae.gate_scores FROM agent_evaluations ae WHERE ae.deliverable_id = d.id "
    "  ORDER BY ae.evaluated_at DESC, ae.id DESC LIMIT 1) AS gate_scores, "
    " (SELECT ae.scoring_version FROM agent_evaluations ae WHERE ae.deliverable_id = d.id "
    "  ORDER BY ae.evaluated_at DESC, ae.id DESC LIMIT 1) AS scoring_version "
    "FROM deliverables d "
    "WHERE d.author_type = 'agent' AND d.status IN ('approved', 'rejected') "
    "AND d.created_at >= datetime('now', ?) AND ("
    " EXISTS (SELECT 1 FROM approvals a WHERE a.subject_type = 'deliverable' AND a.subject_id = d.id "
    "         AND a.status IN ('approved', 'rejected'))"
    " OR EXISTS (SELECT 1 FROM pipeline_run_stages rs JOIN approvals a ON a.subject_type = 'pipeline_run_stage' "
    "         AND a.subject_id = rs.id AND a.status IN ('approved', 'rejected') WHERE rs.deliverable_id = d.id))"
)


def _groups(gate_scores: dict) -> dict:
    """이 플랫폼의 저장 형식(Gate별 `{score, passed, not_measured}`)을 SDK 보정 입력(`{score, status}`)으로."""
    groups: dict = {}
    measured: list[float] = []
    for gid in GATE_IDS:
        g = gate_scores.get(gid)
        if not isinstance(g, dict) or g.get("not_measured") or g.get("score") is None:
            groups[gid] = {"score": None, "status": "n/a"}
            continue
        groups[gid] = {"score": float(g["score"]), "status": "pass" if g.get("passed") else "fail"}
        measured.append(float(g["score"]))
    groups["overall"] = {
        "score": (sum(measured) / len(measured)) if measured else None,
        "status": "fail" if has_failing_gate(gate_scores) else "pass",
    }
    if not measured:
        groups["overall"]["score"] = None
    return groups


def finding_codes(gate_scores: dict) -> list[str]:
    """화면의 "확인할 점"에 오른 항목(`qualityFindingItems`와 같은 규칙) — 미달인 Gate, 경고인 참고 항목(장 수·수치 근거 등).
    측정 안 됨은 확인할 점이 아니다."""
    codes = []
    for key, g in (gate_scores or {}).items():
        if key.startswith("_") or not isinstance(g, dict) or g.get("not_measured"):
            continue
        flagged = g.get("status") == "warn" if g.get("advisory") else (g.get("conditional") or g.get("passed") is False)
        if flagged:
            codes.append(key)
    return codes


def calibration(conn: sqlite3.Connection, days: int = 180) -> dict:
    """최근 `days`일 동안 사람이 결재한 Agent 결과물로 Gate 판정을 사람 판정과 견준다. 채점 규칙 버전이 섞였으면 가장
    최신 규칙으로 채점한 것만 쓴다(규칙이 다르면 같은 결과물도 점수가 다르다)."""
    days = max(1, min(int(days), 3650))
    rows = conn.execute(_HUMAN_DECIDED, (f"-{days} days",)).fetchall()
    rows = [r for r in rows if r["gate_scores"]]
    versions = sorted({r["scoring_version"] for r in rows if r["scoring_version"]})
    scoring_version = versions[-1] if versions else None
    if scoring_version:
        rows = [r for r in rows if r["scoring_version"] == scoring_version]
    labels = []
    outcomes = []
    for r in rows:
        try:
            gate_scores = json.loads(r["gate_scores"])
        except (TypeError, ValueError):
            continue
        verdict = "pass" if r["status"] == "approved" else "fail"
        labels.append(GateLabel(run_id=str(r["id"]), harness_groups=_groups(gate_scores),
                                human={**{gid: verdict for gid in GATE_IDS}, "overall": verdict}))
        outcomes.append(OutcomeLabel(str(r["id"]), human=verdict, findings=finding_codes(gate_scores)))
    report = calibrate_gates(labels)
    approved = sum(1 for lb in labels if lb.human["overall"] == "pass")
    return {
        "days": days,
        "samples": len(labels),
        "approved": approved,
        "rejected": len(labels) - approved,
        "scoring_version": scoring_version,
        "enough": len(labels) >= MIN_SAMPLES,
        "min_samples": MIN_SAMPLES,
        "gates": report["gates"],
        # 어긋난 결과물(최근 20건) — 결과물 id로 열어 볼 수 있게.
        "disagreements": [d for d in report["disagreements"] if d["gate"] == "overall"][-20:],
        # "확인할 점"이 결재와 맞는가(평가 도구 1.3.1 `outcomes.finding_accuracy`) — 승인했는데 확인할 점이 있던 비율(잘못된
        # 경고)·반려했는데 확인할 점이 없던 비율(놓친 문제)·항목별 적중률
        "findings": finding_accuracy(outcomes),
    }
