"""운영 중 오류 대응(2026-12-09 — 서버 로그 분석 A~D).

B: 도구 상한 뒤 마지막 답 호출의 일시 오류(5xx·연결 끊김)는 한 번 더 — 파이프라인 #21 구현 단계가 이 호출 하나의
   Ollama 500으로 결과를 잃고 "도구 호출을 반복하다 최대 횟수에 도달해 중단했습니다"만 남겼다.
"""

from __future__ import annotations

import httpx
import pytest

from hair_platform import llm


class _Resp:
    def __init__(self, content="최종 답", status=200):
        self.status_code = status
        self._content = content

    def raise_for_status(self):
        if self.status_code >= 400:
            raise httpx.HTTPStatusError("err", request=httpx.Request("POST", "http://x"),
                                        response=httpx.Response(self.status_code))

    def json(self):
        return {"message": {"content": self._content}, "prompt_eval_count": 1, "eval_count": 1}


@pytest.fixture(autouse=True)
def _no_wait(monkeypatch):
    monkeypatch.setattr(llm, "FINAL_ANSWER_RETRY_DELAY_SECONDS", 0)


def _sequence(monkeypatch, *responses):
    calls = []

    def _post(url, json=None, timeout=None):
        r = responses[len(calls)]
        calls.append(json)
        if isinstance(r, BaseException):
            raise r
        return r

    monkeypatch.setattr("httpx.post", _post)
    return calls


def test_final_answer_retries_once_on_server_error(monkeypatch):
    calls = _sequence(monkeypatch, _Resp(status=500), _Resp("구현 코드"))
    assert llm._call_ollama_with_tools("m", "s", "p", [], None, 0) == "구현 코드"
    assert len(calls) == 2


def test_final_answer_retries_once_on_dropped_connection(monkeypatch):
    calls = _sequence(monkeypatch, httpx.RemoteProtocolError("closed"), _Resp("답"))
    assert llm._call_ollama_with_tools("m", "s", "p", [], None, 0) == "답"
    assert len(calls) == 2


def test_timeouts_and_client_errors_are_not_retried(monkeypatch):
    calls = _sequence(monkeypatch, httpx.ReadTimeout("slow"))
    assert llm._call_ollama_with_tools("m", "s", "p", [], None, 0) == llm._TOOL_CALL_LIMIT_EXCEEDED_MESSAGE
    assert len(calls) == 1
    calls = _sequence(monkeypatch, _Resp(status=400))
    assert llm._call_ollama_with_tools("m", "s", "p", [], None, 0) == llm._TOOL_CALL_LIMIT_EXCEEDED_MESSAGE
    assert len(calls) == 1


def test_two_server_errors_fall_back_to_the_notice(monkeypatch):
    calls = _sequence(monkeypatch, _Resp(status=500), _Resp(status=503))
    assert llm._call_ollama_with_tools("m", "s", "p", [], None, 0) == llm._TOOL_CALL_LIMIT_EXCEEDED_MESSAGE
    assert len(calls) == 2


@pytest.mark.parametrize("name, transient", [
    ("APIConnectionError", True), ("InternalServerError", True), ("APITimeoutError", False), ("BadRequestError", False),
])
def test_cloud_sdk_errors_are_classified(name, transient):
    exc = type(name, (Exception,), {})()
    assert llm._transient_error(exc) is transient


# ---- D: python -m MCP 도구는 이 서버의 파이썬으로 -------------------------------------------
import sys  # noqa: E402

from hair_platform.mcp_client import stdio_command  # noqa: E402


def test_python_module_server_uses_this_interpreter():
    stale = "/Users/someone/project/.venv/bin/python"
    assert stdio_command(stale, ["-m", "agent_evaluator.integrations.recommend_fix_mcp"]) == sys.executable
    assert stdio_command("python3.11", ["-m", "json.tool"]) == sys.executable


def test_other_commands_and_foreign_modules_are_kept():
    assert stdio_command("/other/env/bin/python", ["-m", "module_not_installed_here_xyz"]) == "/other/env/bin/python"
    assert stdio_command("npx", ["-y", "@modelcontextprotocol/server-everything"]) == "npx"
    assert stdio_command("/usr/bin/python3", ["server.py"]) == "/usr/bin/python3"


# ---- C: 생각만 하다 끝나는 낭비 줄이기 ----------------------------------------------------
import time  # noqa: E402

LONG = "요구사항 " * 2_500  # 1만 2천여 자 — RECENT_EXHAUSTION_MIN_CHARS 이상


@pytest.fixture()
def _fresh_exhaustion(monkeypatch):
    monkeypatch.setattr(llm, "_THINKING_EXHAUSTED", {})


def _bodies(monkeypatch, *contents):
    sent = []

    def _post(url, json=None, timeout=None):
        sent.append(json)
        return _Resp(contents[min(len(sent) - 1, len(contents) - 1)])

    monkeypatch.setattr("httpx.post", _post)
    return sent


def test_exhausted_model_answers_long_prompts_without_thinking_next_time(monkeypatch, _fresh_exhaustion):
    sent = _bodies(monkeypatch, "", "첫 답", "두 번째 답")
    assert llm.call_llm("ollama", "think-model", "s", LONG) == "첫 답"
    assert [b.get("think") for b in sent] == [None, False]  # 빈 답 → 생각 끄고 다시(기존 동작)
    assert llm.call_llm("ollama", "think-model", "s", LONG) == "두 번째 답"
    assert sent[-1].get("think") is False and len(sent) == 3  # 이번엔 처음부터 생각 없이 — 버리는 호출 없음


def test_short_prompts_and_other_models_keep_the_default(monkeypatch, _fresh_exhaustion):
    llm._THINKING_EXHAUSTED["think-model"] = time.time()
    sent = _bodies(monkeypatch, "답")
    llm.call_llm("ollama", "think-model", "s", "짧은 질문")
    llm.call_llm("ollama", "other-model", "s", LONG)
    assert [b.get("think") for b in sent] == [None, None]


def test_very_long_prompts_skip_thinking_and_explicit_choice_wins(monkeypatch, _fresh_exhaustion):
    sent = _bodies(monkeypatch, "답")
    huge = "가" * (llm.LONG_PROMPT_CHARS + 1)
    llm.call_llm("ollama", "m", "s", huge)
    with llm.reasoning(True):
        llm.call_llm("ollama", "m", "s", huge)
    assert [b.get("think") for b in sent] == [False, True]


def test_old_exhaustion_expires_and_cloud_is_untouched(_fresh_exhaustion):
    llm._THINKING_EXHAUSTED["m"] = time.time() - llm.THINKING_EXHAUSTED_TTL_SECONDS - 1
    assert llm._skip_thinking("ollama", "m", "s", LONG) is None
    assert llm._skip_thinking("openai", "m", "s", "가" * (llm.LONG_PROMPT_CHARS + 1)) is None


def test_tool_calls_follow_the_same_rule(monkeypatch, _fresh_exhaustion):
    llm._THINKING_EXHAUSTED["m"] = time.time()
    sent = _bodies(monkeypatch, "답")

    from pydantic import BaseModel

    class _Args(BaseModel):
        query: str = ""

    class _Tool:
        name = "t"
        description = "도구"
        args_schema = _Args

        def run(self, **kw):
            return "ok"

    llm.call_llm_with_tools("ollama", "m", "s", LONG, [_Tool()])
    assert sent and all(b.get("think") is False for b in sent)


# ---- A: 지우기 전에 정리하기 ----------------------------------------------------------------
from hair_platform import pipeline_runtime as pr  # noqa: E402


def _uid(conn, name):
    return conn.execute("SELECT id FROM users WHERE username = ?", (name,)).fetchone()[0]


def _login(client, username, password):
    token = client.post("/login", json={"username": username, "password": password}).json()["token"]
    client.headers["Authorization"] = "Bearer " + token


def _blocked_brief(conn, run_status):
    admin = _uid(conn, "admin1")
    tid = pr.create_pipeline_template(conn, admin, "보고")
    bid = conn.execute("INSERT INTO briefs (submitted_by, raw_text) VALUES (?, '사업 계획')", (admin,)).lastrowid
    task = conn.execute("INSERT INTO tasks (brief_id, role_name) VALUES (?, '사업/기획 파이프라인')", (bid,)).lastrowid
    conn.execute("INSERT INTO assignments (task_id, resource_type, resource_id, requested_by, status) "
                 "VALUES (?, 'pipeline', ?, ?, 'confirmed')", (task, tid, admin))
    run = conn.execute("INSERT INTO pipeline_runs (pipeline_template_id, task_id, actor_id, status, current_stage_seq) "
                       "VALUES (?, ?, ?, ?, 1)", (tid, task, admin, run_status)).lastrowid
    conn.commit()
    return bid, task, run


def test_409_lists_what_blocks_and_keeps_the_old_detail(client_and_conn):
    client, conn = client_and_conn
    bid, task, run = _blocked_brief(conn, "running")
    _login(client, "admin1", "adminpass")
    r = client.delete(f"/api/briefs/{bid}")
    body = r.json()
    assert r.status_code == 409 and isinstance(body["detail"], str)
    assert [x["run_id"] for x in body["blockers"]["running_pipelines"]] == [run]  # 확정 배정이 먼저 막아도 목록은 전부
    assert body["blockers"]["confirmed_assignments"][0]["task_id"] == task
    conn.execute("UPDATE assignments SET status = 'cancelled' WHERE task_id = ?", (task,))
    conn.commit()
    body = client.delete(f"/api/briefs/{bid}/tasks/{task}").json()
    assert body["blockers"]["running_pipelines"][0]["run_id"] == run


def test_waiting_run_and_assignment_are_cleaned_up_then_delete_succeeds(client_and_conn):
    client, conn = client_and_conn
    bid, task, run = _blocked_brief(conn, "paused_for_approval")
    _login(client, "admin1", "adminpass")
    r = client.post(f"/api/briefs/{bid}/stop-for-delete").json()
    assert r["stopping_runs"] == [] and r["stopped_runs"] == [run] and len(r["cancelled_assignments"]) == 1
    assert client.delete(f"/api/briefs/{bid}").status_code == 200
    assert conn.execute("SELECT COUNT(*) FROM briefs WHERE id = ?", (bid,)).fetchone()[0] == 0


def test_running_run_gets_a_cancel_request_and_is_not_deleted_until_it_stops(client_and_conn):
    client, conn = client_and_conn
    bid, task, run = _blocked_brief(conn, "running")
    _login(client, "admin1", "adminpass")
    r = client.post(f"/api/briefs/{bid}/tasks/{task}/stop-for-delete").json()
    assert r["stopping_runs"] == [run]
    assert conn.execute("SELECT cancel_requested FROM pipeline_runs WHERE id = ?", (run,)).fetchone()[0] == 1
    assert client.delete(f"/api/briefs/{bid}/tasks/{task}").status_code == 409  # 아직 돌고 있다 — 지우지 않는다
    conn.execute("UPDATE pipeline_runs SET status = 'cancelled' WHERE id = ?", (run,))  # 다음 안전 지점에서 멈춤
    conn.commit()
    assert client.delete(f"/api/briefs/{bid}/tasks/{task}").status_code == 200


def test_stop_for_delete_is_admin_only(client_and_conn):
    client, conn = client_and_conn
    bid, task, _run = _blocked_brief(conn, "running")
    _login(client, "manager1", "managerpass")
    assert client.post(f"/api/briefs/{bid}/stop-for-delete").status_code == 403
    assert client.post(f"/api/briefs/{bid}/tasks/{task}/stop-for-delete").status_code == 403
    _login(client, "admin1", "adminpass")
    assert client.post("/api/briefs/99999/stop-for-delete").status_code == 404


def test_screen_offers_cleanup_before_delete():
    from pathlib import Path

    js = (Path(__file__).resolve().parents[2] / "src/hair_platform/webui_assets/js/06-briefs-tasks.js").read_text()
    assert js.count("deleteWithCleanup(") >= 3 and "/stop-for-delete" in js and "정리하고 지우기" in js
