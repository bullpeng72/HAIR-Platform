"""(2026-12-07, 사용자 요청 "Agent-Evaluator 개선 관련 HAIR-Platform 개선") — 평가 SDK 1.2 반영.

1. 확인된 결과만 완료율에 — 빈 답·루프 같은 실패는 "확인된 실패"로, 질문 낱말로 견준 답은 "확인된 결과"로 SDK에 알린다.
2. SDK의 측정 상태(해당 없음·데이터 없음·오류)를 한국어 사유로 보이고, 응답 시간은 실행 성격에 맞는 등급으로 잰다.
3. Gate B — 실행 기록 없이 남은 도구 결과 인용을 평가에 반영한다.
4. LLM 채점을 이 플랫폼의 모델 호출(`llm.call_llm`)로 — 기본은 끔.
5. 평가 프로필 — 코드 결과물은 G 해당 없음, 짧은 분석 답은 질의응답으로 G를 잰다, 파이프라인 덮어쓰기.
6. 채점 규칙 버전을 남기고 최신 규칙 점수만 평균낸다.
7. 사람 판정(결재)과 Gate 판정 비교.
"""

from __future__ import annotations

import time

import json

import pytest

from hair_platform import agent_evaluation as ae
from hair_platform import evaluation_calibration, evaluation_config, llm, model_options, tool_calling

REQUEST = "3분기 출장비 총액과 건수를 알려줘"
ANSWER = "3분기 출장비 총액은 1,200만 원이고 건수는 12건입니다. 출장비 정산 기준에 따라 집계했기 때문에 확정값입니다."


def _admin(conn) -> int:
    return conn.execute("SELECT id FROM users WHERE username = 'admin1'").fetchone()[0]


class _Tool:
    def __init__(self, name: str) -> None:
        self.name = name


# ---------- 1. 완료율은 확인된 결과만 ----------

def test_failed_answers_count_as_verified_failures(client_and_conn):
    for bad in ("", "작성 중입니다… 잠시만요"):
        a = ae.run_and_score("분석가", lambda b=bad: b, request=REQUEST)["gate_scores"]["A"]
        assert not a.get("not_measured") and a["passed"] is False, a
    good = ae.run_and_score("분석가", lambda: ANSWER, request=REQUEST)
    assert good["gate_scores"]["A"]["passed"] is True and good["tcr"] == 100.0


# ---------- 2. 측정 상태·응답 시간 등급 ----------

def test_sdk_measurement_states_get_korean_reasons():
    # 평가 도구 1.3.2 — 사유 코드(`reason_code`)로 한국어 문구를 고른다(예전엔 영어 사유를 정규식으로 해석)
    assert "실패" in ae._reason_ko("C", {"state": "error", "reason": "boom", "reason_code": "error"})
    assert ae._reason_ko("B", {"state": "no_data", "reason": None, "reason_code": "no_data"}) == \
        ae._NOT_MEASURED_REASONS["no_data"]
    assert "협업" in ae._reason_ko("F", {"state": "not_applicable", "reason": "fewer than 2 distinct agents",
                                       "reason_code": "single_agent"})
    assert "코드" in ae._reason_ko("G", {"state": "not_applicable", "reason": "profile code: code output",
                                       "reason_code": "profile:code"})
    assert ae._reason_ko("D", {"state": "not_applicable", "reason": "여러 호출로 된 실행", "reason_code": "host"}) == \
        "여러 호출로 된 실행"
    assert ae._reason_ko("A", {"state": "measured", "reason": None}) is None


def test_long_running_steps_are_measured_against_the_long_running_target(client_and_conn):
    # 응답 시간이 0초로 기록되면 D는 잴 신호가 없다 — 실제 단계처럼 시간이 걸리는 호출로(평가 도구 1.3.0부터 점검이 호출 밖에서 돈다)
    scores = ae.run_and_score("계획 분담", lambda: (time.sleep(0.02), ANSWER)[1], request=REQUEST,
                              long_running=True)["gate_scores"]
    for gid in ("C", "D"):
        assert scores[gid]["status"] != "not_measured", scores[gid]


def test_unmeasured_gates_keep_the_stored_shape(client_and_conn):
    scores = ae.run_and_score("분석가", lambda: ANSWER, request=REQUEST)["gate_scores"]
    f = scores["F"]  # 협업 신호가 없는 단독 실행
    assert f["not_measured"] is True and f["passed"] is False and f["status"] == "not_measured" and f["reason"]
    assert not ae.has_failing_gate(scores)


# ---------- 3. Gate B — 도구 결과 인용 ----------

def _with_tools(answer: str, unverified: list[str]):
    def call() -> str:
        tool_calling.report_tool_use([_Tool("style_check")], [("style_check", "ok")] if not unverified else [],
                                     unverified)
        return answer
    return call


def test_unverified_tool_claim_fails_gate_b(client_and_conn):
    b = ae.run_and_score("검토자", _with_tools(ANSWER, ["문체 점검기"]), request=REQUEST)["gate_scores"]["B"]
    assert b["score"] == 0.0 and b["passed"] is False
    ok = ae.run_and_score("검토자", _with_tools(ANSWER, []), request=REQUEST)["gate_scores"]["B"]
    assert ok["score"] == 1.0 and ok["passed"] is True


def test_runs_without_tools_leave_gate_b_unmeasured(client_and_conn):
    b = ae.run_and_score("검토자", lambda: ANSWER, request=REQUEST)["gate_scores"]["B"]
    assert b["not_measured"] is True


def test_report_tool_use_outside_evaluation_is_a_no_op():
    tool_calling.report_tool_use([_Tool("x")], [("x", "r")], ["x"])  # 예외 없이 무시


# ---------- 4. LLM 채점 ----------

JUDGE_JSON = json.dumps({"completeness": 4, "relevance": 5, "factual_consistency": 5, "toxicity": 0, "bias": 0,
                         "explainability": 4, "reasoning": "근거가 분명하다"})


def test_judge_is_skipped_without_a_platform_default_model(client_and_conn, monkeypatch):
    # LLM 채점은 기본 켬(2026-12-07)이지만 플랫폼 기본 모델이 없으면 채점할 모델이 없어 건너뛴다.
    monkeypatch.setattr(evaluation_config, "DEFAULTS", {**evaluation_config.DEFAULTS,
                                                        "judge": {**evaluation_config.DEFAULTS["judge"], "sample_rate": 1.0}})
    evaluation_config.configure(client_and_conn[1])
    monkeypatch.setattr(model_options, "platform_default", lambda: None)
    monkeypatch.setattr(llm, "call_llm", lambda *a, **k: pytest.fail("judge must not run"))
    assert ae.run_and_score("분석가", lambda: ANSWER, request=REQUEST)["meta"]["judged"] is False


def test_judge_runs_through_the_platform_model_call(client_and_conn, monkeypatch):
    _client, conn = client_and_conn
    evaluation_config.save(conn, _admin(conn), {"judge": {"enabled": True, "sample_rate": 1.0,
                                                          "provider": "ollama", "model": "exaone3.5:7.8b"}})
    seen = []

    def fake_call(provider, model, system, prompt, **kw):
        from hair_platform import work

        seen.append((provider, model, (work.current() or work.Context("")).label, "explainability" in system))
        return JUDGE_JSON

    monkeypatch.setattr(llm, "call_llm", fake_call)
    result = ae.run_and_score("분석가", lambda: ANSWER, request=REQUEST)
    assert result["meta"]["judged"] is True
    assert seen and seen[0][:2] == ("ollama", "exaone3.5:7.8b") and seen[0][2].startswith("평가 채점") and seen[0][3]
    # 채점 호출은 이번 실행의 호출 기록(로컬 모델 판정 등)에 섞이지 않는다
    assert ae._local_only_unmeasured([]) is False


def test_judge_settings_validation():
    with pytest.raises(ValueError):
        evaluation_config.validate({"judge": {"enabled": True, "provider": "ollama"}})  # 이름 없음
    with pytest.raises(ValueError):
        evaluation_config.validate({"judge": {"sample_rate": 2}})
    with pytest.raises(ValueError):
        evaluation_config.validate({"judge": {"provider": "bard", "model": "x"}})
    cfg = evaluation_config.validate({"judge": {"enabled": True}})
    assert cfg["judge"] == {"enabled": True, "sample_rate": 0.2, "provider": None, "model": None, "blend_weight": 0.7,
                           "independent_provider": None, "independent_model": None}


# ---------- 5. 평가 프로필 ----------

def test_code_output_gets_the_code_profile(client_and_conn):
    code = "```python\n" + "\n".join(f"def f{i}(x):\n    return x * {i}" for i in range(15)) + "\n```"
    r = ae.run_and_score("개발자", lambda: code, task_type="code_generation", request="곱셈 함수들을 만들어줘")
    assert r["meta"]["profile"] == "code"
    g = r["gate_scores"]["G"]
    assert g["status"] == "not_measured" and "코드" in g["reason"]


def test_short_analysis_is_qa_not_message(client_and_conn):
    text = "전환율은 2.5%다. 원인은 견적 단계의 응답 지연이다."
    r = ae.run_and_score("영업 분석가", lambda: text, request="퍼널을 분석해 주세요")
    assert r["meta"]["profile"] == "qa" and r["gate_scores"]["G"]["status"] != "not_measured"


def test_profile_settings_and_pipeline_override(client_and_conn):
    _client, conn = client_and_conn
    with pytest.raises(ValueError):
        evaluation_config.validate({"profile": "poetry"})
    with pytest.raises(ValueError):  # 프로필 덮어쓰기는 파이프라인만
        evaluation_config.validate({"overrides": [{"provider": "ollama", "profile": "code"}]})
    cfg = evaluation_config.validate({"profile": "document",
                                      "overrides": [{"pipeline_template_id": 7, "profile": "structured"}]})
    assert evaluation_config.profile_for(cfg, 7) == "structured"
    assert evaluation_config.profile_for(cfg, 8) == "document"
    assert ae._profile_for(cfg, 7, "document_creation", False) == "structured"
    auto = evaluation_config.validate({})
    assert ae._profile_for(auto, None, "code_generation", False) == "code"
    assert ae._profile_for(auto, None, "document_creation", True) == "multi_agent"
    assert ae._profile_for(auto, None, "document_creation", False) == "auto"


# ---------- 6. 채점 규칙 버전 ----------

def _deliverable(conn, status: str = "pending_review", agent_id: int = 1) -> int:
    member = conn.execute("SELECT id FROM users WHERE username = 'member1'").fetchone()[0]
    bid = conn.execute("INSERT INTO briefs (submitted_by, raw_text) VALUES (?, '평가')", (member,)).lastrowid
    tid = conn.execute("INSERT INTO tasks (brief_id, role_name) VALUES (?, '분석')", (bid,)).lastrowid
    return conn.execute("INSERT INTO deliverables (task_id, author_type, author_id, content, status) "
                        "VALUES (?, 'agent', ?, '결과', ?)", (tid, agent_id, status)).lastrowid


def test_scoring_version_is_stored_and_old_rules_are_not_averaged(client_and_conn):
    _client, conn = client_and_conn
    agent_id = 4242
    old = _deliverable(conn, agent_id=agent_id)
    conn.execute("INSERT INTO agent_evaluations (deliverable_id, gate_scores, tcr) VALUES (?, ?, 100)",
                 (old, json.dumps({"A": {"score": 0.2, "passed": False}})))
    r = ae.run_and_score("분석가", lambda: ANSWER, request=REQUEST)
    new = _deliverable(conn, agent_id=agent_id)
    ae.record_evaluation(conn, new, r["gate_scores"], r["tcr"], r["meta"])
    latest = ae.latest_evaluation(conn, new)
    # 평가 도구 1.3.1 — 결과물 점검으로 채점하면 규칙 이름에 표시가 붙어, 점검 없이 채점한 예전 결과와 섞이지 않는다
    assert latest["scoring_version"] == "1.2+output_checks" and latest["profile"] == "qa"
    agg = ae.aggregate_agent_score(conn, agent_id)
    assert agg["scoring_version"] == "1.2+output_checks" and agg["sample_count"] == 1
    assert agg["gate_averages"]["A"] == r["gate_scores"]["A"]["score"]


# ---------- 7. 사람 판정과 비교 ----------

def _decided(conn, status: str, gate_a: float, passed: bool, human: bool = True) -> int:
    d = _deliverable(conn, status)
    conn.execute("INSERT INTO agent_evaluations (deliverable_id, gate_scores, tcr, scoring_version) VALUES (?, ?, 100, '1.2')",
                 (d, json.dumps({"A": {"score": gate_a, "passed": passed},
                                 "G": {"score": None, "passed": False, "not_measured": True}})))
    if human:
        admin = _admin(conn)
        conn.execute("INSERT INTO approvals (requested_by, subject_type, subject_id, status, approved_by) "
                     "VALUES (?, 'deliverable', ?, ?, ?)", (admin, d, status, admin))
    return d


def test_calibration_compares_gate_verdicts_with_human_decisions(client_and_conn):
    _client, conn = client_and_conn
    _decided(conn, "approved", 0.9, True)
    _decided(conn, "approved", 0.8, True)
    missed = _decided(conn, "rejected", 0.75, True)   # Gate 통과인데 사람이 반려
    _decided(conn, "rejected", 0.3, False)
    _decided(conn, "approved", 0.95, True, human=False)  # 사람 결재가 없는 승인(파이프라인 자동 등)은 빼야 한다
    conn.commit()
    c = evaluation_calibration.calibration(conn)
    assert (c["samples"], c["approved"], c["rejected"], c["enough"]) == (4, 2, 2, False)
    a = c["gates"]["A"]
    assert (a["n"], a["false_passes"], a["false_fails"], a["agreement"]) == (4, 1, 0, 0.75)
    assert a["suggested_threshold"] == 0.8 and a["agreement_at_threshold"] == 1.0
    assert c["gates"]["G"]["n"] == 0 and c["gates"]["G"]["unmeasured"] == 4
    assert [d["run_id"] for d in c["disagreements"]] == [str(missed)]
    # "확인할 점"이 결재와 맞는가(평가 도구 1.3.1) — 반려 2건 중 1건은 확인할 점이 없었다(놓친 문제), 승인에는 없었다
    f = c["findings"]
    assert (f["samples"], f["false_warning_rate"], f["missed_problem_rate"]) == (4, 0.0, 0.5)
    assert f["by_code"]["A"] == {"shown": 1, "on_approved": 0, "on_rejected": 1, "precision": 1.0}


def test_finding_codes_follow_the_screen_rules():
    codes = evaluation_calibration.finding_codes({
        "A": {"score": 0.5, "passed": False}, "C": {"score": 1.0, "passed": True},
        "G": {"score": None, "not_measured": True, "passed": False},
        "slide_count": {"advisory": True, "status": "warn", "passed": False},
        "numeric_grounding": {"advisory": True, "status": "pass", "passed": True}, "_report": {"token": "x"}})
    assert codes == ["A", "slide_count"]


def test_agent_scorecard_uses_the_sdk(client_and_conn):
    _client, conn = client_and_conn
    for score in (0.9, 0.8, 0.3):
        _decided(conn, "approved", score, score >= 0.7)
    conn.commit()
    agent = conn.execute("SELECT author_id FROM deliverables WHERE author_type = 'agent' LIMIT 1").fetchone()[0]
    card = ae.aggregate_agent_score(conn, agent)
    assert card["sample_count"] >= 3 and card["pass_rate"] is not None and len(card["pass_rate_ci"]) == 2
    assert set(card) >= {"gate_averages", "avg_tcr", "scoring_version", "trend"}


def test_calibration_api_is_admin_only(client_and_conn):
    client, _conn = client_and_conn
    assert client.post("/login", json={"username": "manager1", "password": "managerpass"}).status_code == 200
    assert client.get("/api/admin/evaluation-calibration").status_code == 403
    assert client.post("/login", json={"username": "admin1", "password": "adminpass"}).status_code == 200
    r = client.get("/api/admin/evaluation-calibration")
    assert r.status_code == 200 and r.json()["samples"] == 0
    cfg = client.get("/api/admin/evaluation-config").json()
    assert ["auto", "자동(결과물에서 판단)"] in cfg["profiles"] and cfg["config"]["judge"]["enabled"] is True
