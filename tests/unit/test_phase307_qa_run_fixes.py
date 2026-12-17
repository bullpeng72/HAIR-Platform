"""skill·agent·파이프라인 품질 점검 실측(2026-12-17)에서 나온 결함 수정.

1) 조직배정관계조회 — 프롬프트에 보고 관계(`users.manager_id`)가 없어 "부하 직원은?"에 "없음"이라 답했다.
2) gpt-6 계열 OpenAI 모델 — 도구를 붙인 chat/completions 호출이 reasoning_effort 400으로 거절돼 파이프라인이 실패했다.
3) 실행 품질 요약 — 검토 단계가 두 번째 시도에서 승인됐는데도 `still_failing`에 남았다.
"""

from __future__ import annotations

import json
from unittest.mock import MagicMock, patch

from hair_platform import graphquery, llm
from hair_platform.pipeline_runtime import run_quality


# ---------- 1) 조직배정관계조회 ----------


def _uid(conn, name):
    return conn.execute("SELECT id FROM users WHERE username = ?", (name,)).fetchone()["id"]


def test_context_includes_reporting_lines_with_names(client_and_conn):
    _client, conn = client_and_conn
    manager_id = _uid(conn, "manager1")
    member_id = _uid(conn, "member1")
    conn.execute("UPDATE users SET manager_id = ? WHERE id = ?", (manager_id, member_id))
    conn.commit()

    context = graphquery.context_for_prompt(conn)
    assert "보고 관계" in context
    assert f"manager1(user#{manager_id}) → member1(user#{member_id})" in context
    assert graphquery.reporting_lines(conn) == [
        {"manager_id": manager_id, "manager_username": "manager1",
         "report_id": member_id, "report_username": "member1"}
    ]


def test_assignment_line_separates_owner_from_requester(client_and_conn):
    _client, conn = client_and_conn
    member_id = _uid(conn, "member1")
    brief_id = conn.execute(
        "INSERT INTO briefs (raw_text, submitted_by) VALUES ('브리프', ?)", (member_id,)
    ).lastrowid
    task_id = conn.execute(
        "INSERT INTO tasks (brief_id, role_name, status) VALUES (?, '개발 업무', 'in_progress')", (brief_id,)
    ).lastrowid
    tpl_id = conn.execute("INSERT INTO pipeline_templates (name) VALUES ('소프트웨어 개발 파이프라인')").lastrowid
    conn.execute(
        "INSERT INTO assignments (task_id, resource_type, resource_id, requested_by, status) "
        "VALUES (?, 'pipeline', ?, ?, 'confirmed')",
        (task_id, tpl_id, member_id),
    )
    conn.commit()

    context = graphquery.context_for_prompt(conn)
    assert f"task#{task_id}(개발 업무, 상태 in_progress)" in context
    assert f"담당 파이프라인 '소프트웨어 개발 파이프라인'(pipeline#{tpl_id})" in context
    assert f"요청자 member1(user#{member_id})" in context
    assert "요청자는 업무를 맡긴 사람이지 담당자가 아님" in context
    assert "보고 관계: 상사가 지정된 사용자가 없습니다" in context


def test_graphquery_still_never_selects_performance_columns():
    import inspect

    code = "\n".join(
        line for line in inspect.getsource(graphquery).splitlines() if '"' in line and "SELECT" in line.upper()
    )
    assert "performance" not in code


# ---------- 2) gpt-6 계열 도구 호출 ----------


class _ToolsWithReasoning(Exception):
    status_code = 400

    def __str__(self):
        return ("Error code: 400 - Function tools with reasoning_effort are not supported for gpt-6-luna in "
                "/v1/chat/completions. To use function tools, use /v1/responses or set reasoning_effort to 'none'.")


def _answer(text):
    msg = MagicMock()
    msg.tool_calls = None
    msg.content = text
    resp = MagicMock()
    resp.choices = [MagicMock(message=msg)]
    return resp


def _tool():
    tool = MagicMock()
    tool.name = "custom_tool_1"
    tool.description = "Tool Name: custom_tool_1\nTool Description: 테스트 도구"
    tool.func.__doc__ = "테스트 도구"
    tool.args_schema.model_json_schema.return_value = {"type": "object", "properties": {}}
    return tool


def test_openai_tools_retry_with_reasoning_off_and_remember_model(monkeypatch):
    monkeypatch.setattr(llm, "_OPENAI_TOOLS_WITHOUT_REASONING", set())
    client = MagicMock()
    client.chat.completions.create.side_effect = [_ToolsWithReasoning(), _answer("판정: 통과"), _answer("두 번째")]
    with patch("openai.OpenAI", return_value=client), patch.object(llm.llm_usage, "record_openai"):
        assert llm._call_openai_with_tools("gpt-6-luna", "s", "p", [_tool()], None, 3) == "판정: 통과"
        assert llm._call_openai_with_tools("gpt-6-luna", "s", "p", [_tool()], None, 3) == "두 번째"
    calls = client.chat.completions.create.call_args_list
    assert "reasoning_effort" not in calls[0].kwargs
    assert calls[1].kwargs["reasoning_effort"] == "none"
    assert calls[2].kwargs["reasoning_effort"] == "none"  # 이 모델은 다음부터 처음부터 끈다


def test_openai_other_errors_and_other_models_are_untouched(monkeypatch):
    monkeypatch.setattr(llm, "_OPENAI_TOOLS_WITHOUT_REASONING", set())
    client = MagicMock()
    client.chat.completions.create.side_effect = [RuntimeError("boom")]
    with patch("openai.OpenAI", return_value=client), patch.object(llm.llm_usage, "record_openai"):
        try:
            llm._call_openai_with_tools("gpt-4o-mini", "s", "p", [_tool()], None, 3)
        except RuntimeError:
            pass
        else:  # pragma: no cover
            raise AssertionError("다른 오류는 그대로 올라가야 한다")
    assert client.chat.completions.create.call_count == 1
    assert llm._OPENAI_TOOLS_WITHOUT_REASONING == set()


# ---------- 3) 실행 품질 요약 ----------


def _row(name, attempt, gates, status):
    return {"stage_name": name, "attempt": attempt, "gate_scores": json.dumps(gates), "stage_gate_ids": None,
            "stage_min_ratio": 1.0, "status": status}


OK = {"A": {"score": 0.9, "passed": True}}
REVIEW = {"A": {"score": 0.75, "passed": True}, "review_findings": {"score": 0.67, "passed": False}}


def test_stage_approved_on_retry_is_not_still_failing():
    q = run_quality([_row("작성", 1, OK, "passed"), _row("내용 검증", 1, REVIEW, "failed_retrying"),
                     _row("내용 검증", 2, REVIEW, "approved")])
    assert q is not None
    assert q["still_failing"] == [] and q["passed"] is True


def test_stage_whose_last_attempt_failed_stays_failing():
    q = run_quality([_row("작성", 1, OK, "passed"), _row("내용 검증", 1, REVIEW, "failed")])
    assert q is not None
    assert q["still_failing"] == ["내용 검증"] and q["passed"] is False


# ---------- 4) Gate D — 이전 기록과 비교(사용자 결정 2026-12-17) ----------

import time  # noqa: E402

from hair_platform import agent_evaluation  # noqa: E402
from tests.unit.test_phase230_eval_and_lexicon_fixes import KB_ANSWER, KB_REQUEST  # noqa: E402


def _slow_answer():
    time.sleep(0.02)
    return KB_ANSWER


def test_reply_without_enough_history_leaves_d_unmeasured_and_records_seconds():
    scores = agent_evaluation.run_and_score("r", _slow_answer, request=KB_REQUEST, llm_judge=False,
                                            latency_history=lambda: [5.0, 6.0])["gate_scores"]
    assert scores["D"]["status"] == "not_measured", scores["D"]
    assert scores["D"]["seconds"] > 0  # 다음 실행의 이력


def test_reply_is_measured_against_its_own_history():
    # 지난 답이 모두 수 분 걸렸으면 이번(0.02초) 답은 기준 안 — 고정 60초 기준과 달리 측정·통과
    scores = agent_evaluation.run_and_score("r", _slow_answer, request=KB_REQUEST, llm_judge=False,
                                            latency_history=lambda: [300.0, 320.0, 280.0])["gate_scores"]
    assert scores["D"]["status"] != "not_measured", scores["D"]
    assert scores["D"]["score"] and scores["D"]["score"] > 0


def test_history_failure_does_not_break_scoring():
    def boom():
        raise RuntimeError("db gone")

    scores = agent_evaluation.run_and_score("r", _slow_answer, request=KB_REQUEST, llm_judge=False,
                                            latency_history=boom)["gate_scores"]
    assert scores["D"]["status"] == "not_measured"


def test_reply_durations_reads_same_author_skill_and_model(client_and_conn):
    _client, conn = client_and_conn
    uid = _uid(conn, "member1")
    cid = conn.execute("INSERT INTO conversations (title, created_by) VALUES ('t', ?)", (uid,)).lastrowid

    def reply(author_id, skill, model, seconds):
        conn.execute(
            "INSERT INTO conversation_messages (conversation_id, author_type, author_id, content, used_skill, llm_model, "
            "gate_scores) VALUES (?, 'agent', ?, 'a', ?, ?, ?)",
            (cid, author_id, skill, model, json.dumps({"D": {"score": 0.5, "seconds": seconds}})))

    reply(0, "데이터분석", "m1", 100.0)
    reply(0, "데이터분석", "m1", 120.0)
    reply(0, "데이터분석", "m2", 9.0)  # 다른 모델
    reply(0, "문서작성", "m1", 7.0)  # 다른 스킬
    reply(41, None, "m1", 8.0)  # 에이전트 답
    conn.execute("INSERT INTO conversation_messages (conversation_id, author_type, author_id, content, gate_scores) "
                 "VALUES (?, 'agent', 0, 'a', 'not json')", (cid,))
    conn.commit()
    assert agent_evaluation.reply_durations(conn, 0, "데이터분석", "m1") == [120.0, 100.0]
    assert agent_evaluation.reply_durations(conn, 41, None, None) == [8.0]
    assert agent_evaluation.reply_durations(conn, 41, None, "other") == []


def test_conversation_and_deliverable_paths_pass_history():
    from pathlib import Path

    src = Path(__file__).resolve().parents[2] / "src" / "hair_platform"
    jobs = (src / "conversation_jobs.py").read_text()
    assert "reply_durations(conn, agent_id, None, sink.get(\"llm_model\"))" in jobs
    assert "reply_durations(conn, DEFAULT_AI_AUTHOR_ID, skill, model)" in jobs
    assert "deliverable_durations(conn, agent_id)" in (src / "deliverable_execution.py").read_text()
