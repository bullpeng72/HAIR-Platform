"""실행 문맥 공유 상태(2026-12-02, 계층 정리 #4 2단계 — `llm_usage`·`tool_audit`·`data_policy`가 서로를 부르던 순환 제거).

예전엔 사용량 기록(`llm_usage`)이 DB 연결·잠금·업무 맥락을, 도구 감사(`tool_audit`)가 지금 단계를, 데이터 정책
(`data_policy`)이 지금 모델을 각자 들고 있어, 서로의 내부 값(`_CONN`·`_LOCK`·`_SCOPE`·`_STAGE`·`current_model`)을 읽으려고
세 모듈이 서로를 불렀다. 그 값들만 표준 라이브러리만 쓰는 이 기반 모듈로 옮겼다. 각 모듈의 예전 이름(`llm_usage._LOCK`·
`llm_usage._SCOPE`·`tool_audit._STAGE`·`data_policy._MODEL`)은 같은 객체를 가리켜 그대로 동작한다. DB 연결은 다시 정해지는
값이라 `llm_usage.configure()`가 `llm_usage._CONN`과 여기 `CONN`을 함께 바꾼다.
"""

from __future__ import annotations

import contextvars
import sqlite3
import threading

LOCK = threading.Lock()  # 사용량·도구 감사·로컬 전용 표시 기록을 한 번에 하나씩
CONN: sqlite3.Connection | None = None  # 기록을 남길 연결(`llm_usage.configure`가 정한다)

# 업무 맥락(할 일·Agent·파이프라인 실행·대화·사용자) — `llm_usage.scope()`가 세운다. 읽기 전용(항상 새 dict로 set).
SCOPE: contextvars.ContextVar[dict] = contextvars.ContextVar("llm_usage_scope", default={})  # noqa: B039
# 지금 파이프라인 단계·시도 — `tool_audit.stage()`가 세운다.
STAGE: contextvars.ContextVar[dict | None] = contextvars.ContextVar("tool_audit_stage", default=None)
# 지금 부르는 모델 — `data_policy`가 세운다(로컬 전용 자료 판단).
MODEL: contextvars.ContextVar[str | None] = contextvars.ContextVar("data_policy_model", default=None)
# 에이전트 사이 위임(2026-12-17, 운영 표준 SEC-06) — 팀 실행에서 지금 참여자에게 일·글을 넘긴 에이전트들(`team_runtime`·
# `plan_merge`가 세운다). `tool_requests.guard`가 이들의 등급을 넘지 않게 하고, 다른 에이전트의 글을 받은 참여자의
# 쓰기·실행 도구는 확인 후 실행으로 돌린다(에이전트 사이 메시지 = 신뢰할 수 없는 입력).
DELEGATORS: contextvars.ContextVar[tuple[int, ...]] = contextvars.ContextVar("agent_delegators", default=())
AGENT_INPUT: contextvars.ContextVar[bool] = contextvars.ContextVar("agent_input", default=False)


def delegated(delegators: tuple[int, ...], agent_input: bool):
    """`with run_context.delegated(...)` — 위임 맥락을 세우고 끝나면 되돌린다."""
    import contextlib

    @contextlib.contextmanager
    def _cm():
        t1, t2 = DELEGATORS.set(tuple(delegators)), AGENT_INPUT.set(bool(agent_input))
        try:
            yield
        finally:
            DELEGATORS.reset(t1)
            AGENT_INPUT.reset(t2)
    return _cm()


def set_conn(conn: sqlite3.Connection | None) -> None:
    global CONN
    CONN = conn
