"""평가 SDK의 Gate 집계 실패를 드러낸다(2026-12-02, 아키텍처 점검 #7 — 간헐 실패 원인 추적).

SDK(`PerformanceMonitor._generate_report_uncached`)는 7개 Gate 집계 중 예외가 나면 debug 로그 한 줄만 남기고 Gate를 통째로
버린다. HAIR는 빈 결과에 C·D(·F)만 "측정 안 됨"으로 채워 A·G를 읽는 곳이 `KeyError`로 깨졌다 — 전체 테스트에서 가끔
Gate 테스트만 한꺼번에 실패하던 모양 그대로(`{'C','D','F'}`만 남음). 이제 그 실패를 진단 기록에 남기고 7개 Gate를 모두
"측정 안 됨(평가 실패)"로 표시한다."""

from __future__ import annotations

from unittest.mock import patch

from agent_evaluator import PerformanceMonitor

from hair_platform import agent_evaluation, diagnostics


def test_sdk_aggregation_failure_is_recorded_and_all_gates_not_measured():
    diagnostics.reset()
    with patch.object(PerformanceMonitor, "_compute_harness_groups", side_effect=ZeroDivisionError("division by zero")):
        result = agent_evaluation.run_and_score("검토자", lambda: "결과 본문", long_running=True, request="검토자")
    gates = result["gate_scores"]
    assert set(agent_evaluation.GATE_IDS) <= set(gates)  # A·G를 읽어도 깨지지 않는다
    assert all(gates[g].get("not_measured") for g in agent_evaluation.GATE_IDS)
    seen = [d for d in diagnostics.snapshot() if d.get("where") == "agent_evaluation.harness_groups"]
    assert seen and "division by zero" in str(seen[-1])


def test_normal_scoring_is_unchanged():
    result = agent_evaluation.run_and_score("검토자", lambda: "결과 본문입니다.", request="검토자")
    assert not result["gate_scores"]["A"].get("not_measured")
