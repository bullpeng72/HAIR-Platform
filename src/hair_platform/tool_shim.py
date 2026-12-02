"""도구 만들기 — 직접 호출 엔진이 쓰는 가벼운 도구(2026-12-02, #14 E3: CrewAI 제거로 하나만 남음).

도구(계산기·지식 검색·웹 검색·사내 DB·메일·캘린더·MCP 등)는 `name`·`description`·`func`·`args_schema`(pydantic 모델)·
`run(**kwargs)`만 있으면 된다 — 직접 호출 경로(`tool_calling`)가 이 모양을 읽어 모델에 보낼 형식을 만들고 실행한다.
예전엔 CrewAI가 깔려 있으면 CrewAI 도구로 만들었다(팀·크루 실행이 CrewAI였던 때).
"""

from __future__ import annotations

import inspect
from collections.abc import Callable
from typing import Any

from pydantic import BaseModel, create_model


class SimpleTool:
    """도구 하나 — `tool_calling`이 읽는 속성만 갖춘다."""

    def __init__(self, name: str, func: Callable[..., Any], description: str | None = None,
                 args_schema: type[BaseModel] | None = None):
        self.name = name
        self.func = func
        self.description = (description or func.__doc__ or name).strip()
        if args_schema is None:
            fields: dict[str, Any] = {}
            for param in inspect.signature(func).parameters.values():
                annotation = param.annotation if param.annotation is not inspect.Parameter.empty else str
                if isinstance(annotation, str):  # `from __future__ import annotations` — 문자열 표기
                    annotation = {"str": str, "int": int, "float": float, "bool": bool}.get(annotation, str)
                default = param.default if param.default is not inspect.Parameter.empty else ...
                fields[param.name] = (annotation, default)
            args_schema = create_model(f"{name}_args", **fields)
        self.args_schema: type[BaseModel] = args_schema

    def run(self, *args: Any, **kwargs: Any) -> Any:
        return self.func(*args, **kwargs)

    def __repr__(self) -> str:
        return f"SimpleTool({self.name!r})"


def make_tool(name: str, description: str, func: Callable[..., Any], args_schema: type[BaseModel]) -> SimpleTool:
    """이름·설명·실행 함수·입력 형식으로 도구 하나(MCP 도구처럼 입력 형식이 서버가 알려 준 JSON Schema일 때)."""
    return SimpleTool(name, func, description, args_schema)


def tool(name: str) -> Callable[[Callable[..., Any]], SimpleTool]:
    """`@tool("이름")` — 함수 시그니처로 입력 형식을, 독스트링으로 설명을 만든다."""

    def decorate(func: Callable[..., Any]) -> SimpleTool:
        return SimpleTool(name, func)

    return decorate
