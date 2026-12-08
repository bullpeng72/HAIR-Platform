"""HTML 결과물은 보이는 글로 채점(2026-12-03 — 서버 로그 "FrozenInstanceError: cannot assign to field 'response'").

SDK(agent-evaluator 1.1)의 `TaskResult`는 바꿀 수 없는 dataclass라, 응답을 태그를 뺀 글로 바꾸는 대입이 늘 실패해 HTML
결과물이 태그째 채점되고 있었다. 사본을 만들어 넘기는지 실제 SDK 클래스로 확인한다."""

from __future__ import annotations

import dataclasses
from typing import Any

import pytest

from hair_platform import agent_evaluation

base = pytest.importorskip("agent_evaluator.core.trackers.base")


def _frozen_result(response: str) -> Any:
    cls = base.TaskResult
    assert cls.__dataclass_params__.frozen  # 이 테스트가 지키는 전제 — SDK가 바꾸면 다시 볼 것
    values = {}
    for f in dataclasses.fields(cls):
        if f.default is not dataclasses.MISSING or f.default_factory is not dataclasses.MISSING:
            continue
        values[f.name] = {"response": response}.get(f.name, _placeholder(f.type))
    return dataclasses.replace(cls(**values), response=response)


def _placeholder(annotation):
    text = str(annotation)
    if "bool" in text:
        return True
    if "float" in text:
        return 0.0
    if "int" in text:
        return 1  # attempts 등은 1 이상만 받는다
    if "list" in text or "List" in text:
        return []
    if "dict" in text or "Dict" in text:
        return {}
    return "x"


def test_frozen_sdk_result_gets_a_copy_with_visible_text():
    original = _frozen_result("<html><body><h1>3분기 실적</h1><p>매출 12억</p></body></html>")
    # SDK 1.2.2 공식 변환(`task_transforms.with_scoring_text`) — 플랫폼이 frozen 결과를 직접 다시 만들지 않는다
    copied = agent_evaluation.with_scoring_text(original, "3분기 실적 매출 12억")
    assert copied is not original
    assert copied.response == "3분기 실적 매출 12억"
    assert original.response.startswith("<html>")  # 원본(돌려주는 결과물)은 그대로


def test_plain_object_is_updated_in_place():
    class Plain:
        response = "<p>a</p>"

    obj = Plain()
    assert agent_evaluation.with_scoring_text(obj, "a") is obj and obj.response == "a"
