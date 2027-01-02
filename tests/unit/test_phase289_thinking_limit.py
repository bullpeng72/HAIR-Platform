"""생각 한도(2026-12-11) — 생각만 하다 24분을 버리던 호출을 일찍 멈추고 생각 없이 다시 부른다."""

from __future__ import annotations

import contextlib
import json
from unittest.mock import patch

import pytest

from hair_platform import llm, llm_usage, tool_calling


@pytest.fixture
def ollama(monkeypatch):
    """가짜 Ollama — 흘려 받기(stream)는 `state["lines"]`를, 한 번에 받기(post)는 "바로 쓴 답"을 준다."""
    monkeypatch.setenv("HAIR_THINKING_LIMIT", "50")
    llm._THINKING_EXHAUSTED.clear()
    state = {"lines": [], "streams": [], "posts": [], "read": 0, "status": 200, "post": {"content": "바로 쓴 답"}}

    class Stream:
        status_code = 200

        def iter_lines(self):
            for x in state["lines"]:
                state["read"] += 1
                yield json.dumps(x)

    class Post:
        status_code = 200

        def raise_for_status(self):
            pass

        def json(self):
            return {"message": state["post"], "done_reason": "stop", "prompt_eval_count": 3, "eval_count": 4}

    @contextlib.contextmanager
    def stream(method, url, json, timeout):
        state["streams"].append(json)
        state["read"] = 0
        yield Stream()

    def post(url, json, timeout):
        state["posts"].append(json)
        return Post()

    with patch("httpx.stream", side_effect=stream), patch("httpx.post", side_effect=post):
        yield state
    llm._THINKING_EXHAUSTED.clear()


def _think(n, text="음 {i} "):
    return [{"message": {"thinking": text.format(i=i)}} for i in range(n)]


def _say(*parts):
    return [*({"message": {"content": p}} for p in parts), {"message": {"content": ""}, "done": True, "done_reason": "stop", "eval_count": 9, "prompt_eval_count": 2}]


def test_normal_thinking_is_left_alone(ollama):
    ollama["lines"] = _think(50) + _say("답", "입니다")
    assert llm._call_ollama("m", "s", "p") == "답입니다"
    assert ollama["posts"] == [] and ollama["streams"][0]["stream"] is True


def test_runaway_thinking_is_stopped_and_answered_without_thinking(ollama):
    ollama["lines"] = _think(5_000) + _say("못 나올 답")
    with patch.object(llm_usage, "record") as rec:
        assert llm._call_ollama("m", "s", "p") == "바로 쓴 답"
    assert ollama["read"] == 51  # 한도를 넘자마자 멈췄다
    assert len(ollama["posts"]) == 1 and ollama["posts"][0]["think"] is False
    assert [c.kwargs.get("stop_reason") for c in rec.call_args_list] == ["thinking_limit", "stop"]  # 버린 시간도 사용량에 남는다


def test_going_round_in_circles_is_noticed_before_the_limit(ollama, monkeypatch):
    monkeypatch.setenv("HAIR_THINKING_LIMIT", "100000")
    ollama["lines"] = _think(20_000, "다시 생각해 보자. 이 부분이 맞는지 한 번 더 확인해야겠다. 그래서 처음으로 돌아가면 ") + _say("x")
    assert llm._call_ollama("m", "s", "p") == "바로 쓴 답"
    assert ollama["read"] < 1_000
    ollama["lines"] = _think(3_000, "서로 다른 {i}번째 생각을 이어서 적는다. ") + _say("끝까지 생각한 답")
    assert llm._call_ollama("m", "s", "p") == "끝까지 생각한 답"  # 길어도 되풀이가 아니면 둔다


def test_long_answers_are_not_cut(ollama):
    ollama["lines"] = _think(10) + _say(*["글 "] * 500)
    assert len(llm._call_ollama("m", "s", "p")) == 1000 and ollama["posts"] == []


def test_tools_are_not_run_twice(ollama):
    """도구를 쓴 뒤 생각에 빠져도 그 차례만 다시 한다 — 도구를 또 부르지 않는다."""
    class Tool:
        name, description, args_schema = "calc", "계산", None

    first = [{"message": {"tool_calls": [{"function": {"name": "calc", "arguments": {}}}]}}, *_say()]
    scripts = iter([first, _think(500)])
    real = ollama["lines"]

    def lines():
        real.clear()
        real.extend(next(scripts))

    with patch.object(tool_calling, "run_tool", return_value="42") as run, patch.object(tool_calling, "tool_schema_openai", return_value={}), \
            patch.object(llm, "_think_field", side_effect=lambda _model: lines() or {}):
        assert llm._call_ollama_with_tools("m", "s", "p", [Tool()], None, 5) == "바로 쓴 답"
    assert run.call_count == 1 and ollama["posts"][0]["think"] is False
    assert [m["role"] for m in ollama["posts"][0]["messages"]] == ["system", "user", "assistant", "tool"]


def test_streamed_chat_answers_too(ollama):
    shown = []
    script = iter([_think(500), _say("바로", " 답")])
    real = ollama["lines"]

    def options(*a, **k):
        real.clear()
        real.extend(next(script))
        return {}

    with patch.object(llm.model_options, "request_options", side_effect=options):
        assert llm._stream_ollama("m", "s", "p", None, shown.append) == "바로 답"
    assert shown[-1] == "바로 답" and ollama["streams"][1]["think"] is False


@pytest.mark.parametrize("value, expected", [("", 12_000), ("0", 0), ("3000", 3000), ("x", 12_000)])
def test_the_limit_can_be_changed(monkeypatch, value, expected):
    monkeypatch.setenv("HAIR_THINKING_LIMIT", value)
    assert llm._thinking_limit() == expected


def test_without_thinking_nothing_is_streamed(ollama):
    with llm.reasoning(False):
        assert llm._call_ollama("m", "s", "p") == "바로 쓴 답"
    assert ollama["streams"] == []
