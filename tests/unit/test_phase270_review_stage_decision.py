"""검토 단계는 요구사항 추적성·검토 판정으로 통과를 정한다(2026-12-09, 평가 개선 H2).

실행 #21 코드 검증: 결과물을 실제 요청과 견주자 A가 0.70 → 0.60(미달)이 돼, A를 통과 조건으로 쓰는 검토 단계가 재작업으로
돌 뻔했다. 검토 결과(체크리스트·판정)를 요청 낱말 수로 재는 A는 검토 단계에 맞지 않는다 — 참고로만 남긴다.
"""

from __future__ import annotations

from agent_evaluator.findings import check_status

from hair_platform import pipeline_runtime as pr

REVIEW = {"on_fail_return_stage_id": 4, "instructions": "구현 산출물을 검증하세요.", "min_gate_pass_ratio": 1.0}
WRITE = {"on_fail_return_stage_id": None, "instructions": "설계하세요.", "min_gate_pass_ratio": 1.0}
IDS = ["A", "requirements_traceability"]


def _scores(a=0.6, trace=1.0, trace_nm=False):
    return {"A": {"score": a, "passed": a >= 0.7, "status": "pass" if a >= 0.7 else "fail"},
            "requirements_traceability": {"score": trace, "passed": trace >= 0.7, "not_measured": trace_nm}}


def test_run21_code_review_passes_on_traceability_not_keywords():
    gs = _scores(a=0.6, trace=1.0)
    ids = pr.review_decision_gates(REVIEW, gs, IDS, verdict=None)
    assert ids == ["requirements_traceability"]
    assert pr._gate_pass_ratio(gs, ids) >= REVIEW["min_gate_pass_ratio"]
    assert gs["A"]["advisory"] is True and check_status(gs["A"]) == "ok"  # 확인할 점에도 안 뜬다


def test_review_verdict_counts_and_rework_still_fails():
    rework = {"score": 0.0, "status": "fail", "not_measured": False, "passed": False, "verdict": "보완 요청"}
    gs = _scores(a=0.9, trace=1.0)
    gs["review_verdict"] = rework
    ids = pr.review_decision_gates(REVIEW, gs, IDS, verdict=rework)
    assert ids == ["requirements_traceability", "review_verdict"]
    assert pr._gate_pass_ratio(gs, ids) < 1.0


def test_missing_traceability_falls_back_to_a():
    gs = _scores(a=0.6, trace=0.0, trace_nm=True)
    assert pr.review_decision_gates(REVIEW, gs, IDS, verdict=None) == IDS
    assert "advisory" not in gs["A"]


def test_writing_stages_keep_their_gates():
    gs = _scores(a=0.6)
    assert pr.review_decision_gates(WRITE, gs, IDS, verdict=None) == IDS
    assert pr.review_decision_gates(REVIEW, gs, ["deliverable_runnable"], verdict=None) == ["deliverable_runnable"]


def test_review_stage_is_asked_for_a_verdict_section_once():
    assert "## 판정" in pr.verdict_instruction(REVIEW)
    assert pr.verdict_instruction(WRITE) == ""
    already = dict(REVIEW, instructions="... '## 판정'(승인 / 보완 요청) ...")
    assert pr.verdict_instruction(already) == ""


def test_verdict_written_in_the_requested_form_is_read():
    out = "## 판정\n보완 요청 — 충돌 처리 누락\n\n## 발견\n- ball.py:40 ..."
    assert pr.review_verdict(out)["verdict"] == "보완 요청"
    assert pr.review_verdict("## 판정\n승인 — 요구사항 모두 충족")["passed"] is True


def test_final_verdict_stage_without_return_is_a_review_stage():
    final = {"on_fail_return_stage_id": None, "instructions": "최종 판정(승인/반려)을 내리세요.", "min_gate_pass_ratio": 0.5}
    approve = {"score": 1.0, "status": "pass", "not_measured": False, "passed": True, "verdict": "승인"}
    gs = {"A": {"score": 0.5, "passed": False, "status": "fail"}, "review_verdict": approve}
    assert pr.is_review_stage(final) and not pr.is_review_stage(WRITE)
    ids = pr.review_decision_gates(final, gs, ["A"], verdict=approve)
    assert ids == ["review_verdict"] and pr._gate_pass_ratio(gs, ids) >= 0.5
