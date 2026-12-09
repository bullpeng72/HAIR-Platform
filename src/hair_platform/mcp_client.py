"""MCP 도구 서버 연결 — 공식 `mcp` SDK로 직접(2026-12-02, 아키텍처 개선 #14 E1 — 에이전트 실행엔진 단일화).

예전엔 CrewAI의 MCP 어댑터(`crewai_tools.MCPServerAdapter`)로만 접속해, MCP 도구를 쓰려면 CrewAI 묶음(약 155개 패키지)을 깔아야
했다. 이제 공식 SDK의 클라이언트로 직접 접속한다. SDK는 비동기라, 연결마다 작업 스레드 하나에서 이벤트 루프를 돌리며 세션을
열어 두고, 도구 호출은 그 루프에 넘겨 끝날 때까지 기다리는 동기 함수로 감싼다. 연결의 수명은 호출한 쪽의 `ExitStack`에 묶는다
(예전 어댑터와 같다 — 한 번의 실행 동안 열어 두고 끝나면 닫는다).

- 접속 방식: `command`가 있으면 stdio(로컬 프로세스), 없으면 `url` + `transport`(`sse` 기본·`streamable-http`).
- 도구: 서버가 알려 주는 이름·설명·입력 형식(JSON Schema)을 그대로 쓴 가벼운 도구(`tool_shim.make_tool`) — 대화·팀·크루·
  파이프라인이 모두 같은 도구를 쓴다.
"""

from __future__ import annotations

import asyncio
import contextlib
import re
import threading
from contextlib import ExitStack
from typing import Any

CONNECT_TIMEOUT_SECONDS = 30.0
CALL_TIMEOUT_SECONDS = 120.0


class McpConnectionError(RuntimeError):
    pass


_PYTHON_NAME = re.compile(r"^python(\d+(\.\d+)?)?(\.exe)?$", re.IGNORECASE)


def stdio_command(command: str, args: list[str]) -> str:
    """`python -m 모듈`로 도는 MCP 서버는 이 서버의 파이썬으로(2026-12-09).

    기본 도구 "Gate 조치 지식 조회"는 처음 시드할 때의 `sys.executable`을 DB에 저장한다 — 그때 `.venv`로 시드했으면
    conda 환경에서 띄운 서버도 그 도구만 `.venv`의 패키지로 돌았다(평가 도구 버전이 어긋날 수 있다). 설정된 명령이 파이썬이고
    그 모듈을 지금 파이썬이 불러올 수 있으면 지금 파이썬을 쓴다. 이 환경에 없는 모듈(다른 환경의 MCP 서버를 일부러 지정한
    경우)이나 파이썬이 아닌 명령은 그대로 둔다."""
    import importlib.util
    import os
    import sys

    if not _PYTHON_NAME.match(os.path.basename(command or "")) or len(args) < 2 or args[0] != "-m":
        return command
    try:
        found = importlib.util.find_spec(args[1]) is not None
    except (ImportError, ValueError):
        found = False
    return sys.executable if found and sys.executable else command


class McpConnection:
    """MCP 서버 하나와의 세션 — 작업 스레드의 이벤트 루프에서 연다."""

    def __init__(self, cfg: dict, connect_timeout: float = CONNECT_TIMEOUT_SECONDS):
        self.cfg = cfg
        self._loop: asyncio.AbstractEventLoop | None = None
        self._session: Any = None
        self._closing: asyncio.Event | None = None
        self._ready = threading.Event()
        self._error: BaseException | None = None
        self.tools: list[Any] = []
        self._thread = threading.Thread(target=self._run, name="hair-mcp", daemon=True)
        self._thread.start()
        if not self._ready.wait(connect_timeout):
            self.close()
            raise McpConnectionError(f"MCP 서버 접속 시간 초과({connect_timeout:.0f}초)")
        if self._error is not None:
            raise McpConnectionError(f"MCP 서버에 접속하지 못했습니다: {self._error}") from self._error

    def _transport(self):
        cfg = self.cfg
        if cfg.get("command"):
            from mcp import StdioServerParameters
            from mcp.client.stdio import stdio_client

            args = list(cfg.get("args") or [])
            params = StdioServerParameters(command=stdio_command(cfg["command"], args), args=args, env=cfg.get("env"))
            return stdio_client(params)
        url = cfg.get("url")
        if not url:
            raise McpConnectionError("MCP 설정에 command(로컬) 또는 url(원격)이 없습니다")
        headers = cfg.get("headers") or None
        if (cfg.get("transport") or "sse") in ("streamable-http", "streamable_http", "http"):
            from mcp.client import streamable_http

            if hasattr(streamable_http, "streamable_http_client") and not headers:
                return streamable_http.streamable_http_client(url)
            return streamable_http.streamablehttp_client(url, headers=headers)
        from mcp.client.sse import sse_client

        return sse_client(url, headers=headers)

    async def _main(self) -> None:
        from mcp import ClientSession

        try:
            async with self._transport() as streams:
                read, write = streams[0], streams[1]
                async with ClientSession(read, write) as session:
                    await session.initialize()
                    listed = await session.list_tools()
                    self._session = session
                    self._loop = asyncio.get_running_loop()
                    self._closing = asyncio.Event()
                    self.tools = list(listed.tools)
                    self._ready.set()
                    await self._closing.wait()
        except BaseException as exc:  # noqa: BLE001 — 접속 실패를 여는 쪽에 알린다
            if not self._ready.is_set():
                self._error = exc
                self._ready.set()

    def _run(self) -> None:
        with contextlib.suppress(BaseException):
            asyncio.run(self._main())

    def call(self, name: str, arguments: dict, timeout: float = CALL_TIMEOUT_SECONDS) -> str:
        if self._loop is None or self._session is None:
            raise McpConnectionError("MCP 세션이 열려 있지 않습니다")
        future = asyncio.run_coroutine_threadsafe(self._session.call_tool(name, arguments or {}), self._loop)
        result = future.result(timeout)
        text = _content_text(getattr(result, "content", None) or [])
        if getattr(result, "isError", False):
            return f"도구 실행 오류: {text or '알 수 없는 오류'}"
        return text

    def close(self) -> None:
        if self._loop is not None and self._closing is not None:
            with contextlib.suppress(RuntimeError):
                self._loop.call_soon_threadsafe(self._closing.set)
        self._thread.join(timeout=10)


def _content_text(content: list) -> str:
    parts = []
    for item in content:
        kind = getattr(item, "type", None)
        if kind == "text":
            parts.append(getattr(item, "text", ""))
        elif kind == "resource":
            res = getattr(item, "resource", None)
            parts.append(getattr(res, "text", None) or f"[자료: {getattr(res, 'uri', '')}]")
        else:
            parts.append(f"[{kind or '알 수 없는'} 형식의 결과]")
    return "\n".join(p for p in parts if p)


def _args_model(name: str, schema: dict):
    """입력 형식(JSON Schema)을 그대로 내보내는 pydantic 모델 — 필드는 검증용, 모델에 보여 줄 형식은 원본 그대로."""
    from pydantic import create_model

    props = (schema or {}).get("properties") or {}
    required = set((schema or {}).get("required") or [])
    fields: dict[str, Any] = {key: (Any, ... if key in required else None) for key in props}
    model = create_model(f"{name}_args", **fields)
    original = {k: v for k, v in (schema or {"type": "object", "properties": {}}).items() if k != "title"}
    model.model_json_schema = classmethod(lambda cls, *a, **k: dict(original))  # type: ignore[method-assign]
    return model


def connect_tools(stack: ExitStack, cfg: dict) -> list:
    """MCP 서버에 접속해 도구 목록을 연다(`tool_names`가 있으면 그 도구만). 연결은 `stack`이 닫힐 때 닫는다."""
    from hair_platform import tool_shim

    conn = McpConnection(cfg)
    stack.callback(conn.close)
    wanted = set(cfg.get("tool_names") or [])
    out = []
    for t in conn.tools:
        if wanted and t.name not in wanted:
            continue

        def run(_name=t.name, **kwargs) -> str:
            clean = {k: v for k, v in kwargs.items() if v is not None}
            return conn.call(_name, clean)

        out.append(tool_shim.make_tool(t.name, (t.description or t.name).strip(), run,
                                       _args_model(t.name, getattr(t, "inputSchema", None) or {})))
    return out
