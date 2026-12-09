"""실행 품질 판정·에이전트 성적표 화면(2026-12-09) — 평가 도구 `evaluate_run`·`scorecard`를 화면에 보인다."""

import json
from pathlib import Path

from hair_platform.pipeline_runtime import run_quality

JS = Path(__file__).resolve().parents[2] / "src" / "hair_platform" / "webui_assets" / "js"


def _row(name, attempt, gates, gate_ids=None, ratio=1.0):
    return {"stage_name": name, "attempt": attempt, "gate_scores": json.dumps(gates) if gates is not None else None,
            "stage_gate_ids": json.dumps(gate_ids) if gate_ids is not None else None, "stage_min_ratio": ratio}


OK = {"A": {"score": 0.9, "passed": True}}
BAD = {"A": {"score": 0.2, "passed": False}}


def test_rework_fixed_the_first_failing_stage():
    q = run_quality([_row("요구사항", 1, OK), _row("구현", 1, BAD), _row("구현", 2, OK), _row("검토", 1, OK)])
    assert q == {"passed": True, "first_failing_stage": "구현", "still_failing": [], "reworks": 1}


def test_still_failing_and_stage_gate_ids_follow_the_platform_rule():
    # 단계가 A만 센다면 B가 미달이어도 통과 — 플랫폼 `_gate_pass_ratio`와 같은 규칙
    q = run_quality([_row("작성", 1, {**OK, "B": {"score": 0.1, "passed": False}}, gate_ids=["A"]),
                     _row("검토", 1, BAD)])
    assert q["passed"] is False and q["still_failing"] == ["검토"] and q["first_failing_stage"] == "검토"


def test_ratio_threshold_and_unscored_attempts():
    two = {"A": {"score": 0.9, "passed": True}, "B": {"score": 0.1, "passed": False}}
    assert run_quality([_row("작성", 1, two, ratio=0.5)])["passed"] is True
    assert run_quality([_row("사람 확인", 1, None)]) is None


def test_screens_show_the_verdict_and_the_scorecard():
    mywork = (JS / "05-mywork.js").read_text()
    agents = (JS / "11-agents.js").read_text()
    assert "_runQualityHtml(run)" in mywork and "문제가 처음 생긴 단계" in mywork
    assert "_agentScorecardHtml(a.auto_evaluation)" in agents and "95% 구간" in agents


# ---- 독립 채점 모델(2026-12-09, 평가 도구 1.4.0) ----------------------------------------------
import pytest  # noqa: E402

from hair_platform import agent_evaluation, evaluation_config  # noqa: E402


def _cfg(**judge):
    base = {"enabled": True, "sample_rate": 1.0, "provider": "ollama", "model": "qwen:35b", "blend_weight": 0.7,
            "independent_provider": None, "independent_model": None}
    return {"judge": {**base, **judge}}


def test_independent_judge_is_off_by_default():
    assert evaluation_config.DEFAULTS["judge"]["independent_model"] is None
    kw = agent_evaluation._judge_kwargs(_cfg(), "작성자")
    assert kw["judge_model"] == "qwen:35b" and kw["judge_independent_model"] is None


def test_independent_judge_routes_its_calls_to_its_own_provider(monkeypatch):
    from hair_platform import llm

    seen = []
    monkeypatch.setattr(llm, "call_llm", lambda p, m, *a, **k: seen.append((p, m)) or "{}")
    kw = agent_evaluation._judge_kwargs(_cfg(independent_provider="openai", independent_model="gpt-4o-mini"), "작성자")
    assert kw["judge_independent_model"] == "gpt-4o-mini"
    kw["judge_call_fn"]("s", "u", "gpt-4o-mini")
    kw["judge_call_fn"]("s", "u", "qwen:35b")
    assert seen == [("openai", "gpt-4o-mini"), ("ollama", "qwen:35b")]


def test_independent_judge_same_as_judge_is_ignored():
    kw = agent_evaluation._judge_kwargs(_cfg(independent_provider="ollama", independent_model="qwen:35b"), "작성자")
    assert kw["judge_independent_model"] is None


@pytest.mark.parametrize("judge, ok", [
    ({"independent_provider": "ollama", "independent_model": "exaone3.5:7.8b"}, True),
    ({"independent_provider": "ollama", "independent_model": ""}, False),
    ({"independent_provider": "bard", "independent_model": "x"}, False),
])
def test_independent_judge_validation(judge, ok):
    payload = {**evaluation_config.DEFAULTS, "judge": {**evaluation_config.DEFAULTS["judge"], **judge}}
    if ok:
        assert evaluation_config.validate(payload)["judge"]["independent_model"] == "exaone3.5:7.8b"
    else:
        with pytest.raises(ValueError):
            evaluation_config.validate(payload)
