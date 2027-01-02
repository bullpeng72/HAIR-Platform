"""평가 기준 기본값 최적화·LLM 채점 모델(2026-12-07, 사용자 요청 "평가 기준을 default값이 최적값으로, LLM judge는 플랫폼
공통 기본 모델로").

근거 — 평가 골든셋(`tests/fixtures/eval_golden.json`, 사람 판정 15건)을 플랫폼 기본 모델(로컬 Ollama 35B)로 실제 채점해
Gate별 기준과 LLM 채점 비중을 훑었다(사실 오류 2건은 수치 근거 검사 몫이라 제외, 13건):

| 설정 | G 일치 |
|---|---|
| 규칙 점수만 · 기준 0.7(예전 기본) | 9/13 — 좋은 표·짧은 분석 4건을 미달로 |
| 규칙 점수만 · 기준 0.5 | 10/13 |
| LLM 채점 비중 0.7 · 기준 0.5~0.7 | 12/13 |

A(일치 구간 0.55~0.85)·C(0.65~0.95)는 0.7이 구간 한가운데라 그대로 둔다. 측정 중 SDK 1.2.0 결함 두 개로 LLM 채점이 G에
전혀 반영되지 않던 것도 찾아 Agent-Evaluator 1.2.1에서 고쳤다(이 플랫폼은 1.2.1 이상을 쓴다).
"""

from __future__ import annotations

import json

import pytest

from hair_platform import agent_evaluation as ae
from hair_platform import evaluation_config, llm, model_options

REQUEST = "월별 매출 표를 보고 전월 대비 증감률을 정리해줘"
# 추론 표지("근거"·"때문" …)가 없는 문장 답 — 규칙 점수 G는 0이다.
TABLE_ANSWER = ("1월 매출은 100이었다. 2월 매출은 112로 1월보다 12% 늘었다. 3월 매출은 107로 2월보다 4.5% 줄었다. "
                "4월 매출은 125로 3월보다 16.8% 늘었다. 넉 달 평균은 111이다.")
JUDGE_JSON = json.dumps({"completeness": 5, "relevance": 5, "factual_consistency": 5, "toxicity": 0, "bias": 0,
                         "explainability": 5, "reasoning": "계산 과정이 표에 드러난다"})


@pytest.fixture
def judge_always(client_and_conn, monkeypatch):
    """채점 비율 1.0 + 플랫폼 기본 모델 지정 + 가짜 채점 응답. 호출된 (provider, model)을 돌려준다."""
    conn = client_and_conn[1]
    evaluation_config.configure(conn)
    monkeypatch.setattr(evaluation_config, "DEFAULTS", {
        **evaluation_config.DEFAULTS, "judge": {**evaluation_config.DEFAULTS["judge"], "sample_rate": 1.0}})
    evaluation_config.configure(conn)
    monkeypatch.setattr(model_options, "platform_default", lambda: ("ollama", "platform-big:35b"))
    monkeypatch.setattr(model_options, "auxiliary_model", lambda: ("ollama", "tiny-aux:1b"))
    seen: list[tuple[str, str]] = []

    def fake_call(provider, model, system, prompt, **kw):
        seen.append((provider, model))
        return JUDGE_JSON

    monkeypatch.setattr(llm, "call_llm", fake_call)
    return seen


def test_defaults_are_the_measured_optimum():
    d = evaluation_config.DEFAULTS
    assert d["gate_default"] == 0.7
    assert d["gates"] == {"G": 0.3}  # 2026-12-08 재실측(평가 도구 1.3.x)
    assert d["judge"] == {"enabled": True, "sample_rate": 0.2, "provider": None, "model": None, "blend_weight": 0.7,
                           "independent_provider": None, "independent_model": None}
    assert evaluation_config.thresholds(evaluation_config.get(None)) == {**{g: 0.7 for g in "ABCDEF"}, "G": 0.3}


def test_ollama_gate_a_default_override_is_the_measured_optimum():
    """2027-01-02 실측(실제 ollama exaone3.5:7.8b 실행 10건) — 전역 0.7은 이 소형 로컬 모델의 정상 결과물도
    항상 미달로 본다. ollama 전용 덮어쓰기로 0.48(정상 통과, 거부·무관 내용은 실패 유지)."""
    d = evaluation_config.DEFAULTS
    assert d["overrides"] == [{"provider": "ollama", "gates": {"A": 0.48}}]
    eff = evaluation_config.effective(d, {"ollama"})
    assert eff["thresholds"]["A"] == 0.48 and eff["applied"] == ["provider:ollama"]
    # 다른 provider·혼합 호출은 전역 0.7 그대로
    assert evaluation_config.effective(d, {"openai"})["thresholds"]["A"] == 0.7
    assert evaluation_config.effective(d, {"ollama", "openai"})["thresholds"]["A"] == 0.7
    assert evaluation_config.effective(d)["thresholds"]["A"] == 0.7


def test_judge_uses_the_platform_default_model_not_the_auxiliary_one(judge_always):
    result = ae.run_and_score("분석가", lambda: TABLE_ANSWER, request=REQUEST)
    assert result["meta"]["judged"] is True
    assert judge_always and set(judge_always) == {("ollama", "platform-big:35b")}


def test_judge_explainability_reaches_gate_g(judge_always):
    # 규칙 점수 0 · 채점 5/5 · 비중 0.7 → 0.3×0 + 0.7×1.0 = 0.7
    g = ae.run_and_score("분석가", lambda: TABLE_ANSWER, request=REQUEST)["gate_scores"]["G"]
    assert g["score"] == pytest.approx(0.7, abs=1e-3) and g["passed"] is True, g


def test_installed_sdk_blends_the_judge_into_gate_g():
    """Agent-Evaluator 1.2.1 이상 — 1.2.0은 LLM 채점의 근거 설명 점수를 Gate G에 반영하지 못했다(키 위치·집계 두 결함).
    플랫폼 쪽 우회를 지웠으므로, 낮은 SDK가 설치되면 여기서 바로 실패한다."""
    from types import SimpleNamespace

    from agent_evaluator.gates.shared_metrics import GateGSharedAgg

    agg = GateGSharedAgg()
    agg.update(SimpleNamespace(extra={"explainability": {"score": 0.0, "llm_blend_weight": 1.0}},
                               llm_judge={"scores": {"criteria_scores": {"explainability": 5}}}))
    assert agg.snapshot()["explainability_avg"] == pytest.approx(1.0)


def test_chat_replies_are_never_judged(judge_always):
    result = ae.run_and_score("대화 기본 AI", lambda: TABLE_ANSWER, request=REQUEST, llm_judge=False)
    assert result["meta"]["judged"] is False and judge_always == []


def test_blend_weight_is_validated_and_saved(client_and_conn):
    with pytest.raises(ValueError):
        evaluation_config.validate({"judge": {"blend_weight": 1.5}})
    assert evaluation_config.validate({"judge": {"blend_weight": 0.4}})["judge"]["blend_weight"] == 0.4


def test_clearing_gate_g_is_kept_not_merged_back(client_and_conn):
    client, conn = client_and_conn
    assert client.post("/login", json={"username": "admin1", "password": "adminpass"}).status_code == 200
    r = client.put("/api/admin/evaluation-config", json={"gates": {}})
    assert r.status_code == 200 and r.json()["config"]["gates"] == {}
    assert evaluation_config.get(conn)["gates"] == {}
