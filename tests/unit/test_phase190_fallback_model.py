"""백업 모델(2026-11-29, AI Agent 관점 Phase C) — 모델 호출이 접속 실패·서버 오류로 실패하면 admin이 정한 백업 모델로 한 번
다시 부른다. 품질 실패·잘못된 요청·인증 오류에는 쓰지 않고, 도구가 이미 실행된 뒤면 다시 부르지 않는다(쓰기 도구 중복 방지).
다시 부른 호출은 사용량 기록과 실행 추적에 원래 모델·실패 이유와 함께 남는다."""

from __future__ import annotations

from unittest.mock import patch

import httpx
import pytest

from hair_platform import llm, llm_usage, model_registry, stage_runner, tool_calling


def _admin(conn):
    return conn.execute("SELECT id FROM users WHERE username = 'admin1'").fetchone()["id"]


@pytest.fixture
def backup(client_and_conn):
    """본 모델 ollama/big-35b, 백업 모델 anthropic/claude-backup."""
    client, conn = client_and_conn
    admin = _admin(conn)
    model_registry.create_model(conn, admin, "ollama", "big-35b")
    model_registry.create_model(conn, admin, "anthropic", "claude-backup")
    llm.set_fallback_llm(conn, admin, "anthropic", "claude-backup")
    yield client, conn
    llm.set_fallback_llm(conn, admin, None, None)


class _Status(Exception):
    def __init__(self, code):
        super().__init__(f"HTTP {code}")
        self.status_code = code


class OverloadedError(Exception):  # Anthropic 과부하(529)와 같은 이름
    pass


@pytest.mark.parametrize("exc, expected", [
    (httpx.ConnectError("refused"), True),
    (httpx.ReadTimeout("slow"), True),
    (TimeoutError(), True),
    (OverloadedError("busy"), True),
    (_Status(503), True),
    (_Status(429), True),
    (_Status(400), False),
    (_Status(401), False),
    (_Status(404), False),  # 없는 모델 — 설정 문제
    (ValueError("bad"), False),
    (RuntimeError("API 키가 필요합니다"), False),
])
def test_infra_error_classification(exc, expected):
    assert llm.is_infra_error(exc) is expected


def test_wrapped_infra_error_is_found_through_cause_chain():
    try:
        try:
            raise httpx.ConnectError("refused")
        except httpx.ConnectError as inner:
            raise RuntimeError("Crew 실행 실패") from inner
    except RuntimeError as outer:
        assert llm.is_infra_error(outer) is True


def _fake_backup_call(model, system, prompt, timeout_seconds, **kw):
    llm_usage.record("anthropic", model, 10, 5, duration_ms=100)  # 실제 호출이 남기는 기록과 같게
    return "백업 답변"


def test_call_llm_retries_once_on_backup_and_records_why(backup):
    _, conn = backup
    with patch.object(llm, "_call_ollama", side_effect=httpx.ConnectError("connection refused")), \
         patch.object(llm, "_call_anthropic", side_effect=_fake_backup_call) as anth:
        assert llm.call_llm("ollama", "big-35b", "s", "p") == "백업 답변"
    assert anth.call_args.args[0] == "claude-backup"
    row = conn.execute("SELECT model, fallback_from FROM llm_usage ORDER BY id DESC LIMIT 1").fetchone()
    assert row["model"] == "claude-backup" and row["fallback_from"].startswith("ollama/big-35b — ConnectError: connection refused")


def test_no_backup_for_non_infra_errors_or_when_unset(backup):
    _, conn = backup
    with patch.object(llm, "_call_ollama", side_effect=ValueError("bad request")), \
         patch.object(llm, "_call_anthropic", side_effect=_fake_backup_call) as anth, pytest.raises(ValueError):
        llm.call_llm("ollama", "big-35b", "s", "p")
    assert not anth.called
    # 백업 모델 자체가 실패하면 그 실패를 올린다(두 번째 백업은 없다)
    with patch.object(llm, "_call_anthropic", side_effect=httpx.ConnectError("also down")), pytest.raises(httpx.ConnectError):
        llm.call_llm("anthropic", "claude-backup", "s", "p")
    llm.set_fallback_llm(conn, _admin(conn), None, None)
    with patch.object(llm, "_call_ollama", side_effect=httpx.ConnectError("x")), pytest.raises(httpx.ConnectError):
        llm.call_llm("ollama", "big-35b", "s", "p")


def test_tool_loop_retries_only_if_no_tool_ran(backup):
    class _Tool:
        name = "메일발송"

        def __init__(self):
            self.runs = 0

        def run(self, **kw):
            self.runs += 1
            return "보냄"

    tool = _Tool()

    def fail_before_tools(model, system, prompt, tools, timeout, max_iter, **kw):
        raise httpx.ConnectError("down")

    def fail_after_tool(model, system, prompt, tools, timeout, max_iter, **kw):
        tool_calling.run_tool({"메일발송": tool}, "메일발송", {})
        raise httpx.ReadTimeout("down mid-loop")

    with patch.object(llm, "_call_ollama_with_tools", side_effect=fail_before_tools), \
         patch.object(llm, "_call_anthropic_with_tools", return_value="백업 결과") as anth:
        assert llm.call_llm_with_tools("ollama", "big-35b", "s", "p", [tool]) == "백업 결과"
    assert anth.call_args.args[0] == "claude-backup"

    with patch.object(llm, "_call_ollama_with_tools", side_effect=fail_after_tool), \
         patch.object(llm, "_call_anthropic_with_tools", return_value="백업 결과") as anth, pytest.raises(httpx.ReadTimeout):
        llm.call_llm_with_tools("ollama", "big-35b", "s", "p", [tool])
    assert not anth.called and tool.runs == 1  # 메일은 한 번만


def test_crew_stage_reruns_on_backup_unless_a_tool_ran(backup, monkeypatch):
    """파이프라인 Crew 단계 — 백업 모델은 `crew_runtime.run_crew`가 맡는다(팀·즉석 Crew와 같은 규칙)."""
    from hair_platform import crew_runtime

    _, conn = backup
    monkeypatch.setenv("HAIR_STAGE_RUNTIME", "crewai")
    stage = {"id": 7, "mode": "single", "expected_output": "", "name": "분석"}
    calls = []

    def crew(conn_, agent_ids, descs, actor, *args, **kw):
        calls.append((kw.get("provider"), kw.get("model")))
        if len(calls) == 1:
            raise RuntimeError("Crew 실패") from httpx.ConnectError("refused")
        return {"final_output": "ok", "agents": [], "gate_scores": {}, "tcr": 0, "delegations": []}

    with patch.object(crew_runtime, "_run_crew_once", side_effect=crew):
        assert stage_runner.run_stage_agents(conn, stage, [1], ["x"], _admin(conn))["final_output"] == "ok"
    assert calls == [(None, None), ("anthropic", "claude-backup")]

    calls.clear()

    def crew_tool_then_fail(conn_, agent_ids, descs, actor, *args, **kw):
        calls.append(kw.get("provider"))
        crew_runtime._CREW_TOOLS_STARTED.get().append("send_mail")  # 도구 시작 이벤트가 쌓는 것과 같다
        raise RuntimeError("Crew 실패") from httpx.ConnectError("refused")

    with patch.object(crew_runtime, "_run_crew_once", side_effect=crew_tool_then_fail), pytest.raises(RuntimeError):
        stage_runner.run_stage_agents(conn, stage, [1], ["x"], _admin(conn))
    assert calls == [None]


def test_team_crew_runs_on_backup_once(backup):
    """팀·즉석 Crew(`run_crew` 직접 호출) — 예전엔 백업 모델이 없었다. 백업 모델도 실패하면 그 실패를 올린다."""
    from hair_platform import crew_runtime

    _, conn = backup
    calls = []

    def crew(conn_, agent_ids, descs, actor, *args, **kw):
        calls.append(kw.get("model"))
        if kw.get("model") != "claude-backup":
            raise httpx.ReadTimeout("slow")
        return {"final_output": "팀 결과", "agents": [], "gate_scores": {}, "tcr": 0, "delegations": []}

    with patch.object(crew_runtime, "_run_crew_once", side_effect=crew):
        out = crew_runtime.run_crew(conn, [1, 2], ["a", "b"], _admin(conn), process="sequential", provider="ollama", model="big-35b")
    assert out["final_output"] == "팀 결과" and calls == ["big-35b", "claude-backup"]

    with patch.object(crew_runtime, "_run_crew_once", side_effect=httpx.ConnectError("all down")), pytest.raises(httpx.ConnectError):
        crew_runtime.run_crew(conn, [1], ["a"], _admin(conn))
    with patch.object(crew_runtime, "_run_crew_once", side_effect=ValueError("bad config")) as once, pytest.raises(ValueError):
        crew_runtime.run_crew(conn, [1], ["a"], _admin(conn))
    assert once.call_count == 1  # 인프라 오류가 아니면 다시 돌리지 않는다


def test_trace_counts_backup_calls(backup):
    _, conn = backup
    with llm_usage.scope(pipeline_run_id=4242), llm_usage.fallback("ollama/big-35b — ConnectError: refused"):
        llm_usage.record("anthropic", "claude-backup", 3, 4, duration_ms=50)
    t = llm_usage.run_trace(conn, 4242)
    assert t["total"]["fallback_calls"] == 1 and t["events"][0]["fallback_from"].startswith("ollama/big-35b")


def test_fallback_config_api_is_admin_only_and_registry_checked(client_and_conn):
    client, conn = client_and_conn
    model_registry.create_model(conn, _admin(conn), "anthropic", "claude-backup")
    client.post("/login", json={"username": "manager1", "password": "managerpass"})
    assert client.get("/api/fallback-llm-config").status_code == 403
    client.post("/login", json={"username": "admin1", "password": "adminpass"})
    assert client.get("/api/fallback-llm-config").json() == {"provider": None, "model": None, "in_use": False}
    assert client.put("/api/fallback-llm-config", json={"provider": "anthropic", "model": "nope"}).status_code == 400
    assert client.put("/api/fallback-llm-config", json={"provider": "anthropic", "model": "claude-backup"}).status_code == 200
    assert client.get("/api/fallback-llm-config").json() == {"provider": "anthropic", "model": "claude-backup", "in_use": True}
    assert client.put("/api/fallback-llm-config", json={"provider": None, "model": None}).status_code == 200
    assert client.get("/api/fallback-llm-config").json()["provider"] is None
