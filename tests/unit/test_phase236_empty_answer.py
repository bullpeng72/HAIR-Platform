"""빈 AI 답(2026-12-02, 사용자 보고 — 첨부 자료와 "데이터분석" 스킬로 다시 물었더니 아무 결과가 없었다).

재현으로 확인한 원인: 추론형 로컬 모델(Ornith 35B)이 "이전 대화: 전체"로 들어간 약 2만5천 토큰(앞선 리서치 보고서·
10장짜리 덱 HTML 통째) 뒤에 남은 창(32,768)을 사고 과정으로 다 쓰고 `done_reason: length`로 끝나 답이 0자였다.
그 빈 문자열이 그대로 저장돼 화면엔 아무것도 없었다.

1) Ollama 답이 비면 생각을 끄고 한 번 더 부른다(도구가 이미 돌았으면 다시 부르지 않는다).
2) 그래도 비면 빈 메시지를 저장하지 않고 작업을 실패로 남겨 이유를 보여 준다.
3) 대화 맥락에서 큰 HTML 문서(덱·화면 결과물)는 코드처럼 생략 표시로 바꾼다.
"""

from __future__ import annotations

import pytest

from hair_platform import conversation_jobs, conversations, llm


def test_empty_ollama_answer_is_retried_with_thinking_off(monkeypatch):
    seen = []

    def once(provider, model, system, prompt, **kw):
        seen.append(llm._THINK.get())
        return "" if len(seen) == 1 else "답"

    monkeypatch.setattr(llm, "_call_llm_once", once)
    assert llm.call_llm("ollama", "m", "s", "p") == "답"
    assert seen == [None, False]  # 두 번째는 생각을 끄고


def test_no_retry_when_thinking_was_already_off_or_not_ollama(monkeypatch):
    calls = []
    monkeypatch.setattr(llm, "_call_llm_once", lambda *a, **k: calls.append(1) or "")
    with llm.reasoning(False):
        assert llm.call_llm("ollama", "m", "s", "p") == ""
    assert llm.call_llm("openai", "m", "s", "p") == ""
    assert len(calls) == 2


def test_tool_loop_does_not_retry_after_a_tool_ran(monkeypatch):
    calls = []

    def once(provider, model, system, prompt, tools, timeout, iters, extra):
        calls.append(1)
        executed = llm.tool_calling._EXECUTED.get()
        assert executed is not None
        executed.append("쓰기 도구")
        return ""

    monkeypatch.setattr(llm, "_call_with_tools_once", once)
    monkeypatch.setattr("hair_platform.ai_budget.check", lambda **k: None)
    assert llm.call_llm_with_tools("ollama", "m", "s", "p", [object()]) == ""
    assert calls == [1]  # 쓰기 도구가 두 번 실행되지 않게


def test_tool_loop_retries_when_no_tool_ran(monkeypatch):
    calls = []

    def once(provider, model, system, prompt, tools, timeout, iters, extra):
        calls.append(llm._THINK.get())
        return "" if len(calls) == 1 else "답"

    monkeypatch.setattr(llm, "_call_with_tools_once", once)
    monkeypatch.setattr("hair_platform.ai_budget.check", lambda **k: None)
    assert llm.call_llm_with_tools("ollama", "m", "s", "p", [object()]) == "답"
    assert calls == [None, False]


def test_empty_reply_is_not_saved(client_and_conn):
    _, conn = client_and_conn
    admin = conn.execute("SELECT id FROM users WHERE username = 'admin1'").fetchone()[0]
    cid = conn.execute("INSERT INTO conversations (title, created_by) VALUES ('t', ?)", (admin,)).lastrowid
    job = conn.execute("INSERT INTO conversation_jobs (conversation_id, trigger_type, status) "
                       "VALUES (?, 'skill', 'running')", (cid,)).lastrowid
    with pytest.raises(RuntimeError, match="답을 쓰지 못했습니다"):
        conversation_jobs._finish_job_with_message(conn, job, cid, conversation_jobs.DEFAULT_AI_AUTHOR_ID, "  \n", admin)
    assert conn.execute("SELECT COUNT(*) FROM conversation_messages WHERE conversation_id = ?", (cid,)).fetchone()[0] == 0
    assert "이전 대화" in conversation_jobs.EMPTY_ANSWER_MESSAGE


def test_large_html_document_is_left_out_of_the_context():
    deck = "<!DOCTYPE html><html><head><style>" + "x{}" * 2000 + "</style></head><body>덱</body></html>"
    out = conversations._strip_large_code_fences("앞 설명\n" + deck + "\n뒤 설명")
    assert "앞 설명" in out and "뒤 설명" in out and "HTML 문서" in out and "<style>" not in out
    small = "<html><body>짧은 예시</body></html>"
    assert conversations._strip_large_code_fences(small) == small  # 짧은 예시는 그대로
    cut = "<!DOCTYPE html><html>" + "y" * 5000  # 끊겨 닫는 태그가 없어도
    assert "HTML 문서" in conversations._strip_large_code_fences(cut)


# ---------------------------------------------------------------- 실제 창과 생각 끄기

def test_registered_window_wins_because_it_is_sent_as_num_ctx(monkeypatch):
    """실측(2026-12-02): Ollama는 요청의 num_ctx(65,536)대로 다시 띄운다 — 서버 기본값(32,768)과 달라도. 그래서 등록값이
    있으면 그 값이 실제 창이고, 없을 때만 지금 떠 있는 창(Ollama 기본값)을 쓴다."""
    from hair_platform import model_options

    monkeypatch.setattr(model_options, "context_window_for", lambda m: 65536)
    monkeypatch.setattr(model_options, "ollama_running_context", lambda m: 32768)
    assert model_options.ollama_effective_context("m") == 65536
    monkeypatch.setattr(model_options, "context_window_for", lambda m: None)
    assert model_options.ollama_effective_context("m") == 32768


def test_budget_uses_running_window_only_when_nothing_is_registered(client_and_conn, monkeypatch):
    from hair_platform import model_options, token_budget

    _, conn = client_and_conn
    conn.execute("INSERT INTO model_registry (provider, name, context_window) VALUES ('ollama', 'big', 65536)")
    conn.execute("INSERT INTO model_registry (provider, name) VALUES ('ollama', 'plain')")
    monkeypatch.setattr(model_options, "ollama_running_context", lambda m: 32768)
    assert token_budget.resolve_context_window(conn, "ollama", "big") == 65536
    assert token_budget.resolve_context_window(conn, "ollama", "plain") == 32768


def test_recommendation_explains_server_default_does_not_apply():
    from hair_platform import model_recommend

    show = {"model_info": {"general.architecture": "x", "x.context_length": 262144}, "capabilities": ["thinking"]}
    r = model_recommend.recommend_ollama("m", show=show, memory=32 * 2**30, size=21 * 2**30)
    assert any("OLLAMA_CONTEXT_LENGTH" in x for x in r["reasons"])


def test_repetition_loop_reply_is_collapsed_or_refused(client_and_conn):
    """재현(2026-12-02): 생각을 끈 로컬 모델이 한 줄을 2만 토큰 동안 되풀이해 4만7천 자가 답으로 저장됐다."""
    _, conn = client_and_conn
    admin = conn.execute("SELECT id FROM users WHERE username = 'admin1'").fetchone()[0]
    cid = conn.execute("INSERT INTO conversations (title, created_by) VALUES ('t', ?)", (admin,)).lastrowid

    def job():
        return conn.execute("INSERT INTO conversation_jobs (conversation_id, trigger_type, status) "
                            "VALUES (?, 'skill', 'running')", (cid,)).lastrowid

    loop = "\n\n".join(["주어진 자산을 정리해 분석하겠습니다. 몇 가지 수치는 도구로 계산하겠습니다."] * 40)
    with pytest.raises(RuntimeError, match="되풀이"):
        conversation_jobs._finish_job_with_message(conn, job(), cid, conversation_jobs.DEFAULT_AI_AUTHOR_ID, loop, admin)
    # 반복 뒤에 실제 답이 있으면 반복만 걷어 내고 저장한다
    body = "\n".join(f"- {i}번째 분석 결과 줄입니다. 자산이 전월 대비 {i}% 늘었습니다." for i in range(12))
    conversation_jobs._finish_job_with_message(conn, job(), cid, conversation_jobs.DEFAULT_AI_AUTHOR_ID,
                                               loop + "\n\n# 자산 변동 분석\n" + body, admin)
    saved = conn.execute("SELECT content FROM conversation_messages WHERE conversation_id = ?", (cid,)).fetchone()[0]
    assert saved.count("주어진 자산을 정리해") == 1 and "# 자산 변동 분석" in saved and "11번째" in saved
