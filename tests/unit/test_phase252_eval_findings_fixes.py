"""스킬·도구·에이전트·파이프라인 평가(2026-12-06)에서 찾은 문제 수정.

1. temperature를 받지 않는 모델(OpenAI `gpt-6-luna`) — 한 번 거절되면 빼고 다시 부른다.
2. 실행하지 않은 도구의 결과 인용 — 찾아내 한 번 다시 쓰게 하고, 그래도 남으면 밝힌다.
3. 지어낸 낱말 교정이 모든 응답 경로에서 돈다 — Agent 테스트도 실제 실행과 같은 교정을 거친다.
4. Gate G — 근거 표지 정본이 채점에 쓰이고, 코드·HTML·표 위주 결과물은 "측정 안 됨".
"""

from __future__ import annotations

import pytest

from hair_platform import agent_evaluation as ae
from hair_platform import language_qa, llm, model_options, progress, tool_calling


# ---------- 1. temperature 미지원 모델 ----------

class _Unsupported(Exception):
    pass


def test_model_rejecting_temperature_is_retried_without_it(monkeypatch):
    sent = []

    def fake_openai(model, system, prompt, timeout_seconds, **extra):
        options = model_options.request_options("openai", model, extra.get("temperature"))
        sent.append(options.get("temperature"))
        if "temperature" in options:
            raise _Unsupported("Error code: 400 - Unsupported value: 'temperature' does not support 0.4 with this model.")
        return "답"

    monkeypatch.setattr(llm, "_call_openai", fake_openai)
    monkeypatch.setattr(model_options, "_NO_TEMPERATURE", set())
    assert llm.call_llm("openai", "no-temp-model", "s", "p", temperature=0.4) == "답"
    assert sent == [0.4, None]
    # 다음 호출부터는 처음부터 빼고 보낸다
    assert llm.call_llm("openai", "no-temp-model", "s", "p", temperature=0.4) == "답"
    assert sent[-1] is None


def test_other_errors_are_not_retried(monkeypatch):
    calls = []

    def fake_openai(*_a, **_k):
        calls.append(1)
        raise _Unsupported("Error code: 400 - context length exceeded")

    monkeypatch.setattr(llm, "_call_openai", fake_openai)
    with pytest.raises(_Unsupported):
        llm.call_llm("openai", "any-model", "s", "p", temperature=0.4)
    assert calls == [1]


def test_no_retry_once_a_tool_has_run(monkeypatch):
    """도구가 이미 하나라도 실행됐으면 다시 부르지 않는다(쓰기 도구가 두 번 돌지 않게)."""
    executed: list[str] = []
    token = tool_calling._EXECUTED.set(executed)

    def once():
        executed.append("send_mail")
        raise _Unsupported("Unsupported value: 'temperature'")

    monkeypatch.setattr(model_options, "_NO_TEMPERATURE", set())
    try:
        with pytest.raises(_Unsupported):
            llm._retry_without_temperature("openai", "m", once)
    finally:
        tool_calling._EXECUTED.reset(token)
    assert executed == ["send_mail"]


# ---------- 1b. 생각(thinking) 자체를 지원하지 않는 모델(실측 2027-01-02) ----------

def test_model_rejecting_thinking_is_retried_without_it(monkeypatch):
    """"프레젠테이션 자료 작성자"(reasoning=true)가 exaone3.5:7.8b로 실행되면 매번
    "does not support thinking"으로 실패했다 — think 필드를 빼고 한 번 다시 부른다."""
    sent = []

    def fake_ollama(model, system, prompt, timeout_seconds, **extra):
        field = llm._think_field(model)
        sent.append(field.get("think"))
        if field:
            raise _Unsupported('Ollama 요청 실패(HTTP 400): "no-think-model" does not support thinking')
        return "답"

    monkeypatch.setattr(llm, "_call_ollama", fake_ollama)
    monkeypatch.setattr(model_options, "_NO_THINKING", set())
    with llm.reasoning(True):
        assert llm.call_llm("ollama", "no-think-model", "s", "p") == "답"
    assert sent == [True, None]
    # 다음 호출부터는 처음부터 think 필드 자체를 안 보낸다(학습됨)
    with llm.reasoning(True):
        assert llm.call_llm("ollama", "no-think-model", "s", "p") == "답"
    assert sent[-1] is None


def test_thinking_retry_does_not_apply_to_other_providers_or_errors(monkeypatch):
    calls = []

    def fake_anthropic(*_a, **_k):
        calls.append(1)
        raise _Unsupported("does not support thinking")

    monkeypatch.setattr(llm, "_call_anthropic", fake_anthropic)
    with pytest.raises(_Unsupported):
        llm.call_llm("anthropic", "any-model", "s", "p")
    assert calls == [1]  # provider가 ollama가 아니면 재시도하지 않는다


# ---------- 2. 실행하지 않은 도구의 결과 인용 ----------

class _Tool:
    def __init__(self, name: str, label: str):
        self.name = name
        progress.TOOL_LABELS[name] = label


def test_claimed_result_of_uncalled_tool_is_found():
    tools = [_Tool("custom_tool_9001", "채용 공고 점검기"), _Tool("custom_tool_9002", "차트 생성기")]
    out = "본문 전체를 점검기에 넣어 확인합니다.\n\n**점검기 판정:** 차별 소지 문구 없음 / 빠진 필수 항목 없음"
    assert tool_calling.uncalled_tool_claims(out, tools, []) == ["채용 공고 점검기"]
    # 실제로 불렀으면 인용이 맞다
    assert tool_calling.uncalled_tool_claims(out, tools, [("custom_tool_9001", "{}")]) == []


@pytest.mark.parametrize("text", [
    "공고를 올리기 전에 채용 공고 점검기로 확인하세요.",
    "EARS 형식 린터를 실행하기 전에 원본 Spec 전문이 필요합니다.",
    "채용 공고 점검기를 실행해 보세요.",
    "차별 문구가 있는지 사람이 한 번 더 본다.",
])
def test_advice_or_intent_is_not_a_claim(text):
    tools = [_Tool("custom_tool_9003", "채용 공고 점검기"), _Tool("custom_tool_9004", "Spec EARS 린터")]
    assert tool_calling.uncalled_tool_claims(text, tools, []) == []


def test_agent_rewrites_once_then_discloses(client_and_conn, monkeypatch):
    from hair_platform import agent_runtime

    _, conn = client_and_conn
    admin = conn.execute("SELECT id FROM users WHERE username = 'admin1'").fetchone()[0]
    agent_id = conn.execute("SELECT id FROM agent_pool WHERE status = 'active' ORDER BY id LIMIT 1").fetchone()[0]
    tool = _Tool("custom_tool_9005", "계약 조항 점검기")
    monkeypatch.setattr(tool_calling, "resolve_callable_tools", lambda *a, **k: [tool])
    prompts = []

    def fake_with_tools(provider, model, system, prompt, tools, **kwargs):
        prompts.append(prompt)
        return "## 빠진 조항 (점검기 결과 기반)\n해지·손해배상 조항이 없다."

    monkeypatch.setattr(llm, "call_llm_with_tools", fake_with_tools)
    out = agent_runtime.execute_agent(conn, agent_id, admin, "계약서를 검토해 주세요.")
    assert len(prompts) == 2 and "실행하지 않은 도구 '계약 조항 점검기'" in prompts[1]
    assert "실제 도구 실행 기록이 없습니다" in out


# ---------- 3. 지어낸 낱말 교정 — 모든 경로 ----------

def test_word_repair_runs_even_without_foreign_script(client_and_conn, monkeypatch):
    from hair_platform import korean_lexicon

    _, conn = client_and_conn
    admin = conn.execute("SELECT id FROM users WHERE username = 'admin1'").fetchone()[0]
    monkeypatch.setattr(language_qa, "helper_target", lambda p, m: ("ollama", "m"))
    monkeypatch.setattr(language_qa, "_call", lambda p, m, system, prompt: '{"품질검스": "품질검사"}')
    monkeypatch.setattr(korean_lexicon, "odd_words",
                        lambda text, evidence=None: [{"word": "품질검스", "context": "AI 품질검스로 절감"}])
    monkeypatch.setattr(korean_lexicon, "_known", lambda w: w == "품질검사")
    out = language_qa.repair_output(conn, "제목: AI 품질검스로 불량 검수 절감", "ollama", "m", admin, "agent_execute_api")
    assert out == "제목: AI 품질검사로 불량 검수 절감"
    row = conn.execute("SELECT after_value FROM audit_log WHERE action = 'lexicon_repaired' ORDER BY id DESC").fetchone()
    assert row is not None and "agent_execute_api" in row[0]


def test_agent_test_scores_the_cleaned_answer(client_and_conn, monkeypatch):
    """Agent 테스트는 사람이 받는 결과(교정 뒤)를 채점한다 — 예전엔 교정 전 답("甲方")을 채점했다."""
    from hair_platform import agent_runtime, agent_tests

    _, conn = client_and_conn
    admin = conn.execute("SELECT id FROM users WHERE username = 'admin1'").fetchone()[0]
    agent_id = conn.execute("SELECT id FROM agent_pool WHERE status = 'active' ORDER BY id LIMIT 1").fetchone()[0]
    agent_tests.ensure_schema(conn)

    def fake_execute(conn_, aid, actor, prompt, allow_inactive=False, retrieval_sink=None, **_k):
        if retrieval_sink is not None:
            retrieval_sink.update(llm_provider="ollama", llm_model="m")
        return "甲方가 임의 해지하면 대금 정산 근거가 없다."

    seen = {}

    def fake_repair(conn_, text, provider, model, actor, where, evidence=None):
        seen.update(where=where, evidence=evidence, model=(provider, model))
        return text.replace("甲方", "갑")

    monkeypatch.setattr(agent_runtime, "execute_agent", fake_execute)
    monkeypatch.setattr(language_qa, "repair_output", fake_repair)
    agent_tests.add_case(conn, admin, agent_id, "계약", "계약서를 검토해 주세요.", ["갑"])
    run_id = conn.execute("INSERT INTO agent_test_runs (agent_id, requested_by, settings) VALUES (?, ?, '{}')",
                          (agent_id, admin)).lastrowid
    conn.commit()
    agent_tests.run_tests_job(conn, run_id)
    row = conn.execute("SELECT output, missing_words FROM agent_test_results WHERE run_id = ?", (run_id,)).fetchone()
    assert row["output"].startswith("갑가") and row["missing_words"] == "[]"
    assert seen == {"where": "agent_test", "evidence": "계약서를 검토해 주세요.", "model": ("ollama", "m")}


# ---------- 4. Gate G ----------

def test_reasoning_markers_used_for_scoring_come_from_settings():
    markers = ae._current_settings()["explainability"].reasoning_markers
    assert {"원인", "따라", "기준으로", "로 인해"} <= set(markers)
    assert set(ae.KOREAN_REASONING_MARKERS) <= set(markers)


def test_prose_with_korean_cause_expression_passes_gate_g():
    text = ("전체 전환율은 2.5%이다. 상담에서 계약으로 넘어가는 비율이 10%로 가장 낮고, 원인은 견적 단계의 응답 지연으로 "
            "보인다. 견적 회신을 하루 안으로 줄이면 계약 전환이 늘어날 것이다.")
    assert ae.run_and_score("영업 분석가", lambda: text, request="퍼널을 분석해 주세요")["gate_scores"]["G"]["status"] == "pass"


def test_code_heavy_output_is_not_measured_for_gate_g():
    code = "## 구현\n\n```html\n" + "<div><button id='add'>추가</button></div>\n" * 40 + "```\n"
    g = ae.run_and_score("풀스택 개발자", lambda: code, request="할 일 앱을 만들어 주세요")["gate_scores"]["G"]
    assert g["status"] == "not_measured" and "코드" in g["reason"]


def test_markup_heavy_html_leaves_gate_g_out():
    """마크업 위주 HTML의 Gate G "해당 없음" — 평가 도구 1.3.0 프로필 감지(예전 `_mostly_structured`)."""
    html = "<div><table>" + "<tr><td>1</td><td>2</td></tr>" * 20 + "</table></div><p>표</p>"
    g = ae.run_and_score("개발", lambda: html, request="표로 정리", llm_judge=False)["gate_scores"]["G"]
    assert g.get("not_measured") is True, g
