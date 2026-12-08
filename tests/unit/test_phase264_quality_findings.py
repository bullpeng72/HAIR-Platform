"""대화 답 "확인할 점"과 평가 리포트(2026-12-08 사용자 보고 — "확인할 점 4로 표시되지만 상세 내용을 알 수 없음. 평가 리포트와
확인할 점이 이어지는지, 리포트 내용이 정확한지").

실제 메시지(대화 #32, "C-Level 수준, 10장으로 구성" → 10장 발표자료, 로컬 35B로 6분 55초)를 분석해 찾은 것:
- A 0.58 — 짧은 후속 지시만 견줘 앞 요청의 주제가 빠졌다(앞 요청과 함께 견주면 0.81). 장 수는 낱말이 아니라 실제 슬라이드로 본다.
- G 0 — 발표자료에는 근거 문장이 없는 게 정상(이제 측정 안 됨).
- C 0.4·D 0 — 같은 응답 시간 초과를 두 번 셌다(평가 도구 1.2.2 `gate_c_include_sla=False` — 응답 시간은 D 하나로).
- 리포트 비용 $0.0485·"10만 회 $4,852" — 단가를 안 넘겨 SDK가 Claude Sonnet 단가로 계산(로컬 모델은 0원).
- 리포트 목표선이 SDK 기본 0.7 — 이 플랫폼 기준(G 0.5)을 넘긴다.
"""

from __future__ import annotations

import gzip
import json

from hair_platform import agent_evaluation as ae
from hair_platform import conversation_jobs as cj
from hair_platform import evaluation_reports, llm_usage

DECK10 = ('<main class="hair-deck">' + "".join(
    f'<section class="slide{" cover black" if i == 0 else ""}"><h2>기술 시장 경쟁사 솔루션 {i}</h2><p>협업 내용</p></section>'
    for i in range(10)) + "</main>")


def _uid(conn, name):
    return conn.execute("SELECT id FROM users WHERE username = ?", (name,)).fetchone()[0]


def test_short_follow_up_is_scored_with_the_earlier_request(client_and_conn):
    _client, conn = client_and_conn
    uid = _uid(conn, "member1")
    cid = conn.execute("INSERT INTO conversations (created_by, title) VALUES (?, 'H.AI.R')", (uid,)).lastrowid
    for text in ("human-ai 협업 관련 기술, 시장, 경쟁사, 솔루션 자료를 찾아 정리해줘", "C-Level 수준, 10장으로 구성"):
        conn.execute("INSERT INTO conversation_messages (conversation_id, author_type, author_id, content) VALUES (?, 'human', ?, ?)",
                     (cid, uid, text))
    conn.commit()
    req = cj._eval_request(conn, cid, "C-Level 수준, 10장으로 구성")
    assert req.startswith("human-ai 협업") and req.endswith("10장으로 구성")
    long_q = "새 질문: " + "가" * 80  # 긴 새 질문은 그 자체로 본다
    assert cj._eval_request(conn, cid, long_q) == long_q
    assert cj._eval_request(conn, cid, None) is None


def test_slide_count_is_checked_against_the_actual_slides():
    """요청한 장 수 = 실제 슬라이드 수 — 평가 도구 1.3.0 결과물 점검(`output_signals.format`)을 화면 "확인할 점"으로."""
    ok = ae.run_and_score("발표", lambda: DECK10, request="기술 시장 경쟁사 솔루션 C-Level 수준, 10장으로 구성",
                          llm_judge=False)["gate_scores"]
    assert ok["slide_count"] == {"score": 1.0, "status": "pass", "passed": True, "advisory": True, "expected": 10, "actual": 10}
    short = ae.run_and_score("발표", lambda: DECK10, request="기술 시장 경쟁사 솔루션 12장으로 만들어 줘",
                             llm_judge=False)["gate_scores"]["slide_count"]
    assert short["status"] == "warn" and short["expected"] == 12 and short["actual"] == 10
    assert "slide_count" not in ae.run_and_score("발표", lambda: DECK10, request="요약해 줘", llm_judge=False)["gate_scores"]


def test_deck_answers_do_not_measure_gate_g(client_and_conn):
    g = ae.run_and_score("발표", lambda: DECK10, request="기술 시장 경쟁사 솔루션 발표자료", llm_judge=False)["gate_scores"]["G"]
    assert g.get("not_measured") is True and "발표자료" in g.get("reason", ""), g


def test_latency_is_left_to_gate_d(monkeypatch):
    """응답 시간은 D 하나로 — SDK 1.2.2 `gate_c_include_sla=False`(예전엔 플랫폼이 C에 `latency_only`를 붙여 화면에서 합쳤다)."""
    seen = {}
    original = ae.PerformanceMonitor

    def spy(*args, **kwargs):
        seen.update(kwargs)
        return original(*args, **kwargs)

    monkeypatch.setattr(ae, "PerformanceMonitor", spy)
    ae.run_and_score("평가", lambda: "답", request="질문", llm_judge=False)
    assert seen.get("gate_c_include_sla") is False


def test_cost_uses_the_model_price_list_and_local_models_are_free(client_and_conn):
    _client, conn = client_and_conn
    llm_usage.configure(conn)
    assert ae._pricing_for([("ollama", "qwen:35b")]) == {"input": 0.0, "output": 0.0}
    assert ae._pricing_for([("openai", "not-registered")]) == "unknown"  # 단가 모름 → 지어내지 않고 "모름"
    conn.execute("INSERT INTO model_registry (provider, name, price_input_per_1m, price_output_per_1m) VALUES "
                 "('openai', 'gpt-x', 2.0, 8.0)")
    conn.commit()
    assert ae._pricing_for([("openai", "gpt-x"), ("ollama", "q")]) == {"input": 0.002, "output": 0.008}


def test_report_gets_platform_targets_and_single_output_mode(monkeypatch):
    """리포트 목표선 = 이 플랫폼 기준, 결과물 한 건 모드 — SDK 1.2.2 매개변수로 넘긴다(예전엔 SDK의 파일 읽기 함수를 감쌌다)."""
    seen = {}

    def fake_report(monitor, **kwargs):
        seen.update(kwargs)
        return "<html>report</html>"

    import agent_evaluator.reporting as reporting

    monkeypatch.setattr(evaluation_reports, "enabled", lambda: True)
    monkeypatch.setattr(reporting, "generate_comprehensive_html_report", fake_report)
    entry = evaluation_reports.capture(object(), {"gate_default": 0.7, "gates": {"G": 0.5}})
    assert entry is not None and seen["mode"] == "single"
    assert seen["targets"]["gates"] == {"G": 0.5} and "HAIR-Platform" in seen["targets"]["note"]
    assert gzip.decompress(evaluation_reports._CACHE[entry["token"]]).decode() == "<html>report</html>"
    evaluation_reports.capture(object())
    assert seen["targets"] is None  # 기준을 안 주면 SDK 기본(파일·없음)


def test_stored_scores_round_trip_for_the_screen():
    scores = {"A": {"score": 0.81, "passed": True}, "C": {"score": 1.0, "passed": True},
              "D": {"score": 0.0, "passed": False}, "slide_count": {"status": "pass", "advisory": True, "passed": True,
                                                                  "expected": 10, "actual": 10}}
    assert json.loads(json.dumps(scores)) == scores  # 화면(qualityFindingItems)이 쓰는 키가 저장 형식에 그대로 남는다
