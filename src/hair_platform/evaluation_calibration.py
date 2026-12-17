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

from agent_evaluator.gate_calibration import GateLabel, calibrate_by_group, recommend_thresholds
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
    """화면의 "확인할 점"에 오른 항목 — 평가 도구 `findings.check_findings`(화면·결재 도우미·리포트와 같은 규칙,
    `quality_texts.findings`). 측정 안 됨은 확인할 점이 아니다."""
    from hair_platform import quality_texts

    return [f["code"] for f in quality_texts.findings(gate_scores)]


# 사람 판정 출처(2026-12-09, 평가 개선 H8) — 결재 하나만 쓰던 것을 넓힌다. 한 결과물에 여럿이면 위의 것이 이긴다:
#   code_outcome — PR이 병합되고 CI가 실패하지 않음(통과) / 병합 없이 닫히거나 CI 실패(미달) — 가장 확실한 실제 결과
#   feedback     — 맡긴 사람의 "그대로 씀"(통과) / "못 씀"(미달). "고쳐 씀"은 애매해 판정에 넣지 않는다
#   edit         — 결재 전에 사람이 AI 원문을 크게 고침(바뀐 줄 비율 EDIT_FAIL_SHARE 이상) — 그대로는 받아들여지지 않았다(미달)
#   approval     — 사람이 결재로 승인(통과)·반려(미달)
SOURCE_ORDER = ("code_outcome", "feedback", "edit", "approval")
SOURCE_LABELS = {"code_outcome": "PR 병합·CI", "feedback": "쓸 만했나", "edit": "사람이 크게 고침", "approval": "결재"}
EDIT_FAIL_SHARE = 0.3


def _changed_share(before: str, after: str) -> float:
    import difflib

    a, b = (before or "").splitlines(), (after or "").splitlines()
    if not a and not b:
        return 0.0
    return 1.0 - difflib.SequenceMatcher(a=a, b=b, autojunk=False).ratio()


def human_labels(conn: sqlite3.Connection, days: int = 180) -> list[dict]:
    """사람 판정 — `{deliverable_id, verdict, source, gate_scores, scoring_version, group}`. 한 결과물에 판정 하나
    (`SOURCE_ORDER` 순). `group`은 파이프라인 이름(없으면 "단독 실행")."""
    since = f"-{max(1, min(int(days), 3650))} days"
    found: dict[int, tuple[str, str]] = {}

    def put(did: int, verdict: str, source: str) -> None:
        cur = found.get(did)
        if cur is None or SOURCE_ORDER.index(source) < SOURCE_ORDER.index(cur[1]):
            found[did] = (verdict, source)

    for r in conn.execute(_HUMAN_DECIDED, (since,)).fetchall():
        put(r["id"], "pass" if r["status"] == "approved" else "fail", "approval")
    try:  # 결재 전에 사람이 AI 원문을 크게 고침 — 첫 판(AI 원문)과 지금 글
        for r in conn.execute(
            "SELECT d.id, d.content, (SELECT rv.content FROM deliverable_revisions rv WHERE rv.deliverable_id = d.id "
            "ORDER BY rv.id LIMIT 1) AS original FROM deliverables d WHERE d.author_type = 'agent' "
            "AND d.created_at >= datetime('now', ?) AND EXISTS (SELECT 1 FROM deliverable_revisions rv "
            "WHERE rv.deliverable_id = d.id)", (since,)):
            if _changed_share(r["original"] or "", r["content"] or "") >= EDIT_FAIL_SHARE:
                put(r["id"], "fail", "edit")
    except sqlite3.Error:
        pass
    try:  # 파이프라인 실행의 "쓸 만했나" — 그 실행의 대표 결과물
        for r in conn.execute(
            "SELECT f.verdict, (SELECT prs.deliverable_id FROM pipeline_run_stages prs JOIN pipeline_stages ps "
            "ON ps.id = prs.stage_id WHERE prs.pipeline_run_id = f.pipeline_run_id AND prs.deliverable_id IS NOT NULL "
            "ORDER BY ps.is_primary_deliverable DESC, ps.seq_order DESC, prs.id DESC LIMIT 1) AS did "
            "FROM run_feedback f WHERE f.updated_at >= datetime('now', ?)", (since,)):
            if r["did"] and r["verdict"] in ("as_is", "unused"):
                put(r["did"], "pass" if r["verdict"] == "as_is" else "fail", "feedback")
    except sqlite3.Error:
        pass
    try:  # 코드 결과물의 실제 결과(H6)
        for r in conn.execute("SELECT deliverable_id, outcome FROM deliverable_repo_commits "
                              "WHERE outcome IN ('accepted', 'rejected') AND created_at >= datetime('now', ?)", (since,)):
            put(r["deliverable_id"], "pass" if r["outcome"] == "accepted" else "fail", "code_outcome")
    except sqlite3.Error:
        pass
    out = []
    for did, (verdict, source) in found.items():
        ev = conn.execute(
            "SELECT gate_scores, scoring_version FROM agent_evaluations WHERE deliverable_id = ? "
            "ORDER BY evaluated_at DESC, id DESC LIMIT 1", (did,)).fetchone()
        if ev is None or not ev["gate_scores"]:
            continue
        grp = conn.execute(
            "SELECT t.name FROM pipeline_run_stages prs JOIN pipeline_runs r ON r.id = prs.pipeline_run_id "
            "JOIN pipeline_templates t ON t.id = r.pipeline_template_id WHERE prs.deliverable_id = ? LIMIT 1",
            (did,)).fetchone()
        out.append({"deliverable_id": did, "verdict": verdict, "source": source, "gate_scores": ev["gate_scores"],
                    "scoring_version": ev["scoring_version"], "group": grp[0] if grp else "단독 실행"})
    return out


def calibration(conn: sqlite3.Connection, days: int = 180) -> dict:
    """최근 `days`일 동안 사람이 결재한 Agent 결과물로 Gate 판정을 사람 판정과 견준다. 채점 규칙 버전이 섞였으면 가장
    최신 규칙으로 채점한 것만 쓴다(규칙이 다르면 같은 결과물도 점수가 다르다)."""
    from hair_platform import evaluation_config

    days = max(1, min(int(days), 3650))
    rows = human_labels(conn, days)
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
        verdict = r["verdict"]
        labels.append(GateLabel(run_id=str(r["deliverable_id"]), harness_groups=_groups(gate_scores),
                                human={**{gid: verdict for gid in GATE_IDS}, "overall": verdict},
                                group=r["group"], source=r["source"]))
        outcomes.append(OutcomeLabel(str(r["deliverable_id"]), human=verdict, findings=finding_codes(gate_scores),
                                     source=r["source"]))
    sliced = calibrate_by_group(labels)
    report = sliced["overall"]
    settings = evaluation_config.get()
    current = {g: float((settings.get("gates") or {}).get(g) or settings.get("gate_default", 0.7)) for g in GATE_IDS}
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
        # "확인할 점"이 사람 판정과 맞는가(평가 도구 `outcomes.finding_accuracy`) — 통과로 판정했는데 확인할 점이 있던 비율(잘못된
        # 경고)·미달로 판정했는데 확인할 점이 없던 비율(놓친 문제)·항목별 적중률
        "findings": finding_accuracy(outcomes),
        # 사람 판정 출처별 건수(H8)와 파이프라인별 기준 추천(평가 도구 1.5 `recommend_thresholds` — 표본이 충분하고 일치가
        # 오를 때만 "바꾸기", 자동 적용 없음)
        "sources": {SOURCE_LABELS.get(k, k): v for k, v in sliced["sources"].items()},
        "recommendations": recommend_thresholds(report, current, min_samples=MIN_SAMPLES),
        "groups": {
            g: {"samples": rep["runs"], "recommendations": recommend_thresholds(rep, current, group=g,
                                                                                  min_samples=MIN_SAMPLES)}
            for g, rep in sliced["groups"].items()
        },
    }


# ---------------------------------------------------------------- 분기 보정 점검(2026-12-17, 운영 표준 EVD-04)
# 자동 채점은 분기마다 사람이 결재한 표본과 일치도(코헨의 카파)를 재고, 기준에 못 미치면 등급 판단의 증거에서 뺀다.
# 표본이 모자라면(`QUARTER_MIN_SAMPLES` 미만) 판단하지 않는다 — 빼지도 믿지도 않고 "표본 부족"으로 둔다.
KAPPA_MIN = 0.6
QUARTER_MIN_SAMPLES = 30
_TRUST_TTL = 300.0
_trust_cache: dict[int, tuple[float, dict]] = {}


def trust(conn: sqlite3.Connection, days: int = 90) -> dict:
    import time

    hit = _trust_cache.get(id(conn))
    if hit and time.monotonic() - hit[0] < _TRUST_TTL:
        return hit[1]
    cal = calibration(conn, days)
    gates = {}
    for g, v in (cal.get("gates") or {}).items():
        n, kappa = v.get("n") or 0, v.get("kappa")
        gates[g] = {"n": n, "kappa": kappa, "ok": None if n < QUARTER_MIN_SAMPLES or kappa is None else kappa >= KAPPA_MIN}
    out = {"days": days, "samples": cal["samples"], "kappa_min": KAPPA_MIN, "min_samples": QUARTER_MIN_SAMPLES, "gates": gates,
           "excluded": sorted(g for g, v in gates.items() if v["ok"] is False),
           "overall_ok": (gates.get("overall") or {}).get("ok")}
    _trust_cache[id(conn)] = (time.monotonic(), out)
    return out
