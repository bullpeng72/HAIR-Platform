"""Gate C·D·F·G가 내용과 무관한 상수로 나오던 문제(2026-11-24, "Gate C, D, F, G가 항상 같은 값인
원인을 분석해줘" → "1~4 진행해줘").

- C(0.4×TCR + 0.6×(1−SLA 위반율))·D(1 − p95/30초): 여러 LLM 호출로 몇 분씩 걸리는 크루·단계
  실행은 단일 호출 기준 30초 SLA를 늘 넘겨 0.4·0.0 → "측정 안 됨".
- F(크루 구조 점수): Agent 1명이면 늘 0.687 → 1명일 때 "측정 안 됨".
- G(추론 표지 키워드): 한국어 표지가 "왜냐하면"·"따라서"뿐 → "근거"·"므로"·"때문" 등 추가.
"""

from __future__ import annotations

import time


from hair_platform import agent_evaluation as ae

REPORT = (
    "## 결론\n마케팅 예산을 4분기에 재배정할 것을 권고한다.\n\n"
    "## 근거\n마케팅 실적이 520백만 원으로 예산 400백만 원을 30% 초과했으므로 재배정이 필요하다."
)


def test_korean_reasoning_markers_count_for_gate_g():
    markers = ae._current_settings()["explainability"].reasoning_markers  # 채점에 실제로 쓰는 표지
    assert {"근거", "때문", "므로", "원인", "따라"} <= set(markers)
    assert "따라서" in markers  # SDK 기본 표지는 그대로 유지
    result = ae.run_and_score("재무 분석가", lambda: REPORT)
    assert result["gate_scores"]["G"]["score"] == 1.0


def test_single_call_keeps_latency_gates():
    # 단일 LLM 호출은 30초 SLA가 맞는 대상이라 SDK 판정을 그대로 둔다(우리 "측정 안 됨" 표시 없음).
    # 스텁은 즉시 반환해 지연 0이면 SDK가 D를 스스로 못 잴 수 있으니 점수 대신 표시 여부를 본다.
    gates = ae.run_and_score("재무 분석가", lambda: (time.sleep(0.02), REPORT)[1])["gate_scores"]  # 0초면 D 신호 없음
    assert gates["C"]["score"] is not None
    assert "reason" not in gates["C"] and "reason" not in gates["D"]


def test_long_running_single_scoring_uses_the_long_running_latency_target():
    # 2026-12-07(Agent-Evaluator 1.2): 여러 호출로 된 단계의 C·D를 아예 재지 않던 것을, 그 성격에 맞는 응답 시간 등급
    # (`long_running` — p95 10분·p99 30분)으로 잰다. 빠르게 끝난 단계는 응답 시간 미달이 아니다.
    gates = ae.run_and_score("리드", lambda: (time.sleep(0.02), REPORT)[1], long_running=True)["gate_scores"]  # 0초면 D 신호 없음
    for gid in ("C", "D"):
        assert gates[gid]["score"] is not None and not gates[gid].get("not_measured"), gates[gid]


# ---------- 수치 근거 — 도구 결과도 근거로 인정(2026-11-24 실측 오탐: 계산기의 IRR 12.92%) ----------


def test_numeric_check_accepts_tool_result_numbers():
    from hair_platform import numeric_check

    text = "- **4분기 투자안**: NPV +104.18백만 원, IRR **12.92%**, 회수기간 2.94년으로 타당하다."
    brief = "초기 투자 900백만 원, 4년간 순현금흐름 250, 320, 350, 300백만 원, 할인율 8%"
    tool = '[도구 재무 지표 계산기 결과]\n{"투자_타당성": {"NPV": 104.18, "IRR(%)": 12.92}}'
    assert numeric_check.gate_score(text, brief)["status"] != "pass"
    assert numeric_check.gate_score(text, brief + "\n\n" + tool)["status"] == "pass"
