"""`pipeline_runtime._gate_failure_summary()`의 용어·수치 불일치 세부 정보 — 2026-12-25
파이프라인 8개 전수 재검증 실측(제안 E2): 점수만 보여주면("term_consistency(0.8)") 재시도해도
"어느 쪽이 맞는지" 몰라 다른 방식으로 다시 틀렸다(재무 분석: "건건비"↔"인건비" 표기 혼동, 계약서
검토: 이자율 연율 환산이 문서 안에서 계속 바뀜). 찾은 낱말·문장을 그대로 짚어주는지 확인한다."""

from __future__ import annotations

from hair_platform import pipeline_runtime as pr


def test_term_consistency_suspects_are_spelled_out():
    scores = {
        "term_consistency": {
            "score": 0.8,
            "status": "warn",
            "passed": False,
            "not_measured": False,
            "suspects": [{"found": "건건비", "expected": "인건비", "context": "항목 건건비 증가"}],
        }
    }
    summary = pr._gate_failure_summary(scores)
    assert "건건비" in summary and "인건비" in summary
    assert "통일" in summary


def test_numeric_grounding_unsupported_claims_are_spelled_out():
    scores = {
        "numeric_grounding": {
            "score": 0.744,
            "status": "warn",
            "passed": False,
            "not_measured": False,
            "unsupported": [{"text": "연 365%", "sentence": "1일 1% = 월 30% = 연 365%"}],
        }
    }
    summary = pr._gate_failure_summary(scores)
    assert "연 365%" in summary
    assert "1일 1% = 월 30% = 연 365%" in summary


def test_no_suspects_or_unsupported_claims_adds_nothing():
    scores = {
        "term_consistency": {"score": 1.0, "status": "pass", "passed": True, "not_measured": False, "suspects": []},
        "numeric_grounding": {"score": 1.0, "status": "pass", "passed": True, "not_measured": False, "unsupported": []},
    }
    assert pr._gate_failure_summary(scores) == "(세부 사유 없음)"
