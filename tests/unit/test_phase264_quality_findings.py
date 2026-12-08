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


def test_report_gets_platform_targets_single_mode_and_host_findings(monkeypatch):
    """리포트 목표선 = 이 플랫폼 기준, 결과물 한 건 모드, 그리고 저장 시점의 이 플랫폼 점검(코드 테스트 등)이 "What to check"에
    — 화면의 "확인할 점"과 리포트가 같은 목록(평가 도구 1.3.2 `extra_findings`)."""
    seen = {}

    def fake_report(monitor, **kwargs):
        seen.update(kwargs)
        return "<html>report</html>"

    import agent_evaluator.reporting as reporting

    monkeypatch.setattr(evaluation_reports, "enabled", lambda: True)
    monkeypatch.setattr(reporting, "generate_comprehensive_html_report", fake_report)
    entry = evaluation_reports.capture(object(), {"gate_default": 0.7, "gates": {"G": 0.5}})
    scores = {"A": {"score": 0.9, "passed": True}, "test_execution": {"score": 0.5, "passed": False, "failures": [1]},
              "lexicon_check": {"advisory": True, "status": "warn", "passed": True},
              "numeric_grounding": {"status": "warn", "passed": False}}
    blob = evaluation_reports.render(entry["token"], scores)
    assert gzip.decompress(blob).decode() == "<html>report</html>" and seen["mode"] == "single"
    assert seen["targets"]["gates"] == {"G": 0.5} and "HAIR-Platform" in seen["targets"]["note"]
    # 근거를 평가 도구에 넘기지 않은 실행(파이프라인 단계 등)은 이 플랫폼이 잰 숫자 대조를 그대로 넣는다
    assert [(f["code"], f["severity"], f["title"]) for f in seen["extra_findings"]] == [
        ("test_execution", "fail", "실패한 테스트"), ("lexicon_check", "warn", "사전에 없는 낱말(지어낸 낱말일 수 있음)"),
        ("numeric_grounding", "fail", "근거 자료로 확인되지 않는 숫자")]
    # 평가 도구가 직접 쟀으면(리포트에 이미 있음) 빼서 두 번 나오지 않게
    assert evaluation_reports.host_findings(scores, {"numeric_grounding"})[-1]["code"] == "lexicon_check"
    evaluation_reports.render(evaluation_reports.capture(object())["token"])
    assert seen["targets"] is None and seen["extra_findings"] == []
    assert evaluation_reports.render("missing") is None


def test_evidence_reaches_the_sdk_and_shows_as_the_same_check_items():
    """근거 자료를 평가 도구에 넘긴다(1.3.2) — 숫자 대조가 SDK에서 돌고 화면 항목(`numeric_grounding`)으로 붙는다."""
    evidence = "목표 12억 원 대비 실적 13.2억 원. 차이 1.2억 원, 달성률 110%."
    bad = "달성률 115% — 목표 12억 원 대비 실적 13.2억 원으로 1.8억 원 초과 달성했다."
    scores = ae.run_and_score("분석", lambda: bad, request="달성률을 계산해줘", llm_judge=False, evidence=evidence)["gate_scores"]
    assert scores["numeric_grounding"]["passed"] is False
    assert {u["text"] for u in scores["numeric_grounding"]["unsupported"]} >= {"115%"}
    scores2 = ae.run_and_score("분석", lambda: bad, request="달성률을 계산해줘", llm_judge=False,
                               evidence=lambda: evidence)["gate_scores"]  # 실행 뒤에 정해지는 근거
    assert scores2["numeric_grounding"]["passed"] is False
    kept = ae.attach_quality_checks(dict(scores), bad, evidence)
    assert kept["numeric_grounding"] == scores["numeric_grounding"]  # 이미 잰 것은 다시 재지 않는다


def test_not_measured_reasons_come_from_sdk_reason_codes():
    assert ae._reason_ko("G", {"state": "not_applicable", "reason": "x", "reason_code": "profile:deck"}).startswith("발표자료")
    assert ae._reason_ko("F", {"state": "not_applicable", "reason": "참여 1명", "reason_code": "host"}) == "참여 1명"
    assert ae._reason_ko("F", {"state": "not_applicable", "reason": "fewer", "reason_code": "single_agent"}).startswith("참여")
    assert ae._reason_ko("B", {"state": "no_data", "reason": None, "reason_code": "no_data"})
    assert ae._reason_ko("A", {"state": "measured"}) is None


def test_stored_scores_round_trip_for_the_screen():
    scores = {"A": {"score": 0.81, "passed": True}, "C": {"score": 1.0, "passed": True},
              "D": {"score": 0.0, "passed": False}, "slide_count": {"status": "pass", "advisory": True, "passed": True,
                                                                  "expected": 10, "actual": 10}}
    assert json.loads(json.dumps(scores)) == scores  # 화면(qualityFindingItems)이 쓰는 키가 저장 형식에 그대로 남는다


def test_team_average_uses_the_newest_scoring_rules_only(client_and_conn):
    """팀 평균이 채점 규칙이 다른 평가를 섞지 않는다(평가 도구 1.3.2 `scorecard`, 2026-12-08 점검)."""
    from hair_platform import dashboard

    _client, conn = client_and_conn
    uid = _uid(conn, "member1")
    bid = conn.execute("INSERT INTO briefs (submitted_by, raw_text) VALUES (?, '평균')", (uid,)).lastrowid
    tid = conn.execute("INSERT INTO tasks (brief_id, role_name) VALUES (?, '평균 할 일')", (bid,)).lastrowid
    for score, version in ((0.1, "1.2"), (0.9, "1.2+output_checks"), (0.7, "1.2+output_checks")):
        did = conn.execute("INSERT INTO deliverables (task_id, author_type, author_id, content, status) "
                           "VALUES (?, 'agent', 1, 'x', 'approved')", (tid,)).lastrowid
        conn.execute("INSERT INTO agent_evaluations (deliverable_id, gate_scores, tcr, scoring_version) VALUES (?, ?, 100, ?)",
                     (did, json.dumps({"A": {"score": score, "passed": score >= 0.7}}), version))
    conn.commit()
    avg = dashboard.team_average_gate_scores(conn)
    assert avg["sample_count"] == 2 and avg["scoring_version"] == "1.2+output_checks"
    assert abs(avg["gate_averages"]["A"] - 0.8) < 1e-9 and avg["avg_tcr"] == 100
