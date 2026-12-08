"""평가 골든셋(2026-12-02, SW 아키텍처·QC 점검 #8 1단계 — 평가 신뢰도).

점검 결과: 통과·실패 판정이 평가 SDK의 대략적인 규칙(질문 낱말 겹침·150낱말 길이)에 기대고, 판정이 사람 판단과 맞는지 재는
장치가 없었다(역할 이름과 비교하던 Gate A 버그가 그래서 오래 남았다). 실제 실행 결과물(`tests/fixtures/eval_golden.json` —
2026-12-01~02 로컬 모델 실측, 합성 질문)과 실패 유형별 나쁜 결과물에 사람의 판정을 붙여, 플랫폼의 판정이 그와 맞는지 본다.

검사마다 맡은 일이 다르다 — Gate A는 "질문에 실제로 답했는가"(관련성·완전성·과업 완료), 사실(금액)이 맞는지는 수치 근거
검사(`numeric_check`)가 본다. 처음 측정 때 어긋난 곳(다른 주제 답·반복 루프가 Gate A 0.70 통과, 영어 답은 경고뿐)은
과업 완료 점수로 고쳤다 — 2026-12-08부터 평가 도구 1.3.0 결과물 점검(`output_checks=True`, `agent_evaluator.output_signals`)이
같은 규칙을 맡는다. 새 판정 규칙을 바꿀 때 이 골든셋이 그대로 통과해야 한다.
"""

from __future__ import annotations

import json
import pathlib

import pytest

from hair_platform import agent_evaluation, numeric_check

CASES = json.loads((pathlib.Path(__file__).resolve().parents[1] / "fixtures/eval_golden.json").read_text())


def _verdicts(case: dict) -> tuple[dict, dict]:
    gate_a = agent_evaluation.run_and_score("평가 골든셋", lambda: case["output"], request=case["request"])["gate_scores"]["A"]
    evidence = "\n".join(x for x in (case["request"], case["evidence"]) if x)
    return gate_a, numeric_check.gate_score(case["output"], evidence)


@pytest.mark.parametrize("case", CASES, ids=[c["id"] for c in CASES])
def test_platform_verdict_matches_human_label(case):
    gate_a, numeric = _verdicts(case)
    if case["label"] == "good":
        assert gate_a["passed"] is True, (case["id"], gate_a)
        assert numeric["status"] in ("pass", "not_measured"), (case["id"], numeric)
    elif case["id"] in ("bad_wrong_numbers", "bad_wrong_rate"):
        # Gate A는 사실을 보지 않는다(질문에 답한 형태는 맞다) — 틀린 금액은 수치 근거 검사가 잡는다.
        assert numeric["status"] != "pass", numeric
    else:
        assert gate_a["passed"] is False, (case["id"], gate_a)


def test_golden_set_covers_both_labels_and_each_failure_kind():
    ids = {c["id"] for c in CASES}
    assert sum(c["label"] == "good" for c in CASES) >= 4
    assert {"bad_wrong_numbers", "bad_off_topic", "bad_refusal", "bad_loop", "bad_english", "bad_empty",
            "bad_wrong_rate", "bad_truncated_deck", "bad_work_notes"} <= ids  # 팀 엔진 재작성 사유도(2026-12-02)


def test_output_checks_signals():
    """과업 완료 판단은 평가 도구 1.3.0 `output_signals.failure_reason` — 예전 이 플랫폼의 `completion_score`와 같은 규칙."""
    from agent_evaluator.output_signals import failure_reason

    q = "서울로 1박 2일 국내 출장을 가면 일비 합계와 숙박비 상한은 각각 얼마야?"
    assert failure_reason("일비 합계는 6만 원, 숙박비 상한은 12만 원입니다.", q) is None
    assert failure_reason("", q) == "empty"
    assert failure_reason("회의록은 목적과 결정 사항을 적습니다.", q) == "off_topic"  # 핵심 낱말 0개
    assert failure_reason("짧은 답", "요약") is None  # 질문 낱말이 3개 미만이면 판단하지 않는다
    assert failure_reason("파이프라인 단계 결과물", None) is None  # 질문이 없으면 출력만 본다
