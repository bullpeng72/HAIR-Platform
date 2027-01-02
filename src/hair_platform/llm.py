"""실제 LLM 연동 — Anthropic·OpenAI·Ollama 중 선택 가능(사용자 요청, 2026-09-26,
Ollama는 2차 요청으로 추가).

이전까지 Agent 생성은 `jobs.default_stub_generator`(역할명·스킬을 그대로
되돌려주는 규칙 기반 함수)만 썼다 — `grep -rniE "anthropic|openai|llm"
src/`로 확인한 결과 실행 코드에 LLM 호출이 전무했다("결정론적,
LLM 미사용"으로 의도적 설계). 이 모듈은 그 한계를 실제로 메운다.

**비용 발생 지점**: `call_llm()`을 호출하면 실제 API가 호출된다(Anthropic/
OpenAI는 과금, Ollama는 로컬 실행이라 API 비용은 없지만 로컬 컴퓨팅 자원을
쓴다) — 이 모듈을 import/정의하는 것 자체는 비용이 없다(지연 import + 함수
호출 시점에만 SDK를 가져온다). 항상 `use_llm=True`를 명시적으로 요청했을
때만 호출 경로를 타도록 상위(`app.py`)에서 게이팅한다(Gate A-G 배선 때와
같은 원칙 — 기본값은 무료 스텁 유지).

프로바이더/모델은 요청 파라미터로 명시하거나, 없으면 환경변수
(`HAIR_PLATFORM_LLM_PROVIDER`, `HAIR_PLATFORM_LLM_MODEL`)로, 그것도 없으면
설정된 API 키로 자동 판별한다(Anthropic 우선). Ollama는 API 키 개념이 없어
자동 판별 대상이 아니다 — 명시적으로 지정해야 한다(요청 파라미터, 환경변수,
또는 Agent별로 저장된 모델 설정을 통해 — `agent_runtime.py` 참고).
"""

from __future__ import annotations

import contextlib
import contextvars

from typing import Any
import json
import os
import sqlite3
import time

from hair_platform import diagnostics  # 삼킨 오류 기록(2026-12-02)
from hair_platform import audit, llm_gate, llm_usage, model_options, tool_calling

DEFAULT_MODELS = {
    "anthropic": "claude-sonnet-5",
    "openai": "gpt-4o-mini",
    "ollama": "llama3.1",
}


def get_platform_default_llm(conn: sqlite3.Connection) -> dict | None:
    """admin이 설정해둔 플랫폼 공통 기본 provider/모델 — 한 번도 설정한
    적 없으면(행이 없으면) `None`(호출부가 환경변수/자동판별로 폴백한다).
    `vectorstore.get_embedding_config()`와 같은 패턴."""
    row = conn.execute(
        "SELECT provider, model FROM platform_llm_config WHERE id = 1"
    ).fetchone()
    if row is None:
        return None
    return {"provider": row["provider"], "model": row["model"]}


def set_platform_default_llm(
    conn: sqlite3.Connection, actor_id: int, provider: str, model: str
) -> None:
    """사용자 요청(2026-11-02, "LLM 설정에 HAIR-Platform 공통/기본
    동작을 위한 LLM을 지정할 수 있게") — `vectorstore.set_embedding_
    config()`와 같은 `id=1` 싱글턴 upsert + 감사로그 패턴.

    사용자 요청(2026-11-02, "모델 목록에 등록된 모델에 한해
    선택할 수 있도록 개선") — 자유 텍스트 모델명을 더는 안 받는다.
    `model_registry`에 등록+활성화된 (provider, model) 조합만 허용한다
    (`agent_optimizer.refine_with_llm()`이 LLM 응답을 활성 레지스트리와
    대조 검증하는 것과 같은 원칙 — 여긴 LLM 환각 대신 사람의 직접
    오타/무효 입력을 막는다). `model_registry` 테이블을 직접 SELECT
    할 뿐 `model_registry.py`를 import하진 않는다(순환 import 방지
    목적은 아니고 — 그 모듈 함수들은 전부 `audit.record()`까지 겸하는
    무거운 API라, 여기선 단순 존재 확인만 필요하기 때문)."""
    if provider not in DEFAULT_MODELS:
        raise ValueError(f"unsupported_provider:{provider!r}")
    model = (model or "").strip()
    if not model:
        raise ValueError("empty_model")
    registered = conn.execute(
        "SELECT 1 FROM model_registry WHERE provider = ? AND name = ? AND is_active = 1",
        (provider, model),
    ).fetchone()
    if registered is None:
        raise ValueError(f"model_not_registered:{provider}:{model}")
    before = get_platform_default_llm(conn)
    conn.execute(
        "INSERT INTO platform_llm_config (id, provider, model) VALUES (1, ?, ?) "
        "ON CONFLICT(id) DO UPDATE SET provider = excluded.provider, "
        "model = excluded.model",
        (provider, model),
    )
    audit.record(
        conn,
        actor_id,
        "platform_llm_config_updated",
        "platform_llm_config",
        1,
        before=before,
        after={"provider": provider, "model": model},
    )
    conn.commit()
    model_options.refresh(conn)  # 모델명 없는 호출의 기본 모델이 바로 따라오게


def get_fallback_llm(conn: sqlite3.Connection) -> dict | None:
    """백업 모델(2026-11-29, AI Agent 관점 Phase C) — 설정한 적 없으면 None."""
    try:
        row = conn.execute("SELECT provider, model FROM fallback_llm_config WHERE id = 1").fetchone()
    except sqlite3.OperationalError:
        return None
    return None if row is None else {"provider": row["provider"], "model": row["model"]}


def set_fallback_llm(conn: sqlite3.Connection, actor_id: int, provider: str | None, model: str | None) -> None:
    """백업 모델 지정 — 비우면 해제. 보조 작업 모델과 같은 조건(레지스트리에 등록·활성화된 모델만)."""
    before = get_fallback_llm(conn)
    model = (model or "").strip()
    if not provider or not model:
        conn.execute("DE" "LETE FROM fallback_llm_config WHERE id = 1")
        after = None
    else:
        if provider not in DEFAULT_MODELS:
            raise ValueError(f"unsupported_provider:{provider!r}")
        if conn.execute("SELECT 1 FROM model_registry WHERE provider = ? AND name = ? AND is_active = 1",
                        (provider, model)).fetchone() is None:
            raise ValueError(f"model_not_registered:{provider}:{model}")
        conn.execute("INSERT INTO fallback_llm_config (id, provider, model) VALUES (1, ?, ?) ON CONFLICT(id) DO UPDATE SET "
                     "provider = excluded.provider, model = excluded.model", (provider, model))
        after = {"provider": provider, "model": model}
    audit.record(conn, actor_id, "fallback_llm_config_updated", "fallback_llm_config", 1, before=before, after=after)
    conn.commit()
    model_options.refresh(conn)


# 인프라 오류(2026-11-29, Phase C) — 모델 서버에 닿지 못했거나(접속·시간 초과) 서버 쪽이 실패한(5xx·과부하·요청 한도) 경우만.
# 잘못된 요청·인증·없는 모델·AI 사용 한도·품질 실패는 백업 모델로 바꿔도 같은 결과이거나 바꾸면 안 되는 것이라 넣지 않는다.
_INFRA_ERROR_NAMES = frozenset({
    "APIConnectionError", "APITimeoutError", "Timeout", "InternalServerError", "ServiceUnavailableError",
    "RateLimitError", "OverloadedError", "ConnectError", "ConnectTimeout", "ReadTimeout", "WriteTimeout", "PoolTimeout",
    "RemoteProtocolError", "ReadError", "ConnectionError", "ConnectionRefusedError", "ConnectionResetError", "TimeoutError",
})


def is_infra_error(exc: BaseException) -> bool:
    """예외(그 원인 사슬 포함)가 모델 서버 접속·서버 쪽 실패인가 — CrewAI·litellm이 감싼 예외도 본다."""
    seen = 0
    cur: BaseException | None = exc
    while cur is not None and seen < 8:
        if any(c.__name__ in _INFRA_ERROR_NAMES for c in type(cur).__mro__):
            return True
        status = getattr(cur, "status_code", None)
        response = getattr(cur, "response", None)
        if status is None and response is not None:
            status = getattr(response, "status_code", None)
        if isinstance(status, int) and (status >= 500 or status == 429):
            return True
        cur = cur.__cause__ or cur.__context__
        seen += 1
    return False


_IN_FALLBACK: contextvars.ContextVar[bool] = contextvars.ContextVar("llm_in_fallback", default=False)


def fallback_for(provider: str | None, model: str | None, exc: BaseException) -> tuple[str, str] | None:
    """이 실패를 백업 모델로 다시 부를 수 있으면 그 모델 — 인프라 오류이고, 백업 모델이 설정돼 있고, 다른 모델이며,
    이미 백업 모델로 다시 부르는 중이 아닐 때만."""
    target = model_options.fallback_model()
    if target is None or target == (provider, model) or _IN_FALLBACK.get() or not is_infra_error(exc):
        return None
    from hair_platform import data_policy  # 로컬 전용 자료가 들어간 일은 백업으로도 클라우드에 보내지 않는다(2026-11-29)

    if data_policy.is_cloud(target[0]) and data_policy.is_marked():
        return None
    return target


@contextlib.contextmanager
def using_fallback(provider: str | None, model: str | None, exc: BaseException):
    """백업 모델로 다시 부르는 동안 — 사용량 기록에 원래 모델·실패 이유를 남기고, 진행 표시와 로그로 알린다."""
    import logging

    from hair_platform import progress

    reason = f"{provider or '기본'}/{model or '기본'} — {type(exc).__name__}: {str(exc)[:160]}"
    logging.getLogger(__name__).warning("모델 호출 실패 — 백업 모델로 다시 부릅니다: %s", reason)
    progress.report(f"모델 '{model or provider or '기본'}' 응답 실패 — 백업 모델로 다시 시도 중")
    token = _IN_FALLBACK.set(True)
    try:
        with llm_usage.fallback(reason):
            yield
    finally:
        _IN_FALLBACK.reset(token)


def get_auxiliary_llm(conn: sqlite3.Connection) -> dict | None:
    """보조 작업 모델(2026-11-24, P0-2) — 언어 교정·수치 문장 교정 같은 짧은 보조 호출 전용.
    설정한 적 없으면 None(보조 호출도 본 작업 모델을 그대로 쓴다)."""
    row = conn.execute("SELECT provider, model FROM auxiliary_llm_config WHERE id = 1").fetchone()
    if row is None:
        return None
    return {"provider": row["provider"], "model": row["model"]}


def set_auxiliary_llm(
    conn: sqlite3.Connection, actor_id: int, provider: str | None, model: str | None
) -> None:
    """보조 작업 모델 지정 — provider·model이 비면 해제(본 작업 모델로 돌아감). 플랫폼 기본 LLM과
    같은 조건으로 모델 목록에 등록·활성화된 모델만 받는다."""
    before = get_auxiliary_llm(conn)
    model = (model or "").strip()
    if not provider or not model:
        conn.execute("DELETE FROM auxiliary_llm_config WHERE id = 1")
        after = None
    else:
        if provider not in DEFAULT_MODELS:
            raise ValueError(f"unsupported_provider:{provider!r}")
        registered = conn.execute(
            "SELECT 1 FROM model_registry WHERE provider = ? AND name = ? AND is_active = 1",
            (provider, model),
        ).fetchone()
        if registered is None:
            raise ValueError(f"model_not_registered:{provider}:{model}")
        conn.execute(
            "INSERT INTO auxiliary_llm_config (id, provider, model) VALUES (1, ?, ?) "
            "ON CONFLICT(id) DO UPDATE SET provider = excluded.provider, model = excluded.model",
            (provider, model),
        )
        after = {"provider": provider, "model": model}
    audit.record(
        conn, actor_id, "auxiliary_llm_config_updated", "auxiliary_llm_config", 1,
        before=before, after=after,
    )
    conn.commit()
    model_options.refresh(conn)


def resolve_provider_and_model(
    provider: str | None,
    model: str | None,
    *,
    conn: sqlite3.Connection | None = None,
) -> tuple[str, str]:
    """provider/model이 명시되지 않으면 (conn이 주어졌을 때) admin이
    설정해둔 플랫폼 공통 기본값 → 환경변수 → API 키 존재 여부 순으로
    판별한다.

    사용자 요청(2026-11-02, "LLM 설정에 HAIR-Platform 공통/기본 동작을
    위한 LLM을 지정할 수 있게") — `conn`은 키워드 전용 선택 인자라
    기존 호출부(전부 위치 인자 2개만 씀)는 전혀 안 바뀐다. "공통/기본
    동작"에 해당하는 호출부(`agent_optimizer.refine_with_llm()`,
    `conversations.py`의 "기본 AI"/요약)만 의도적으로 `conn=conn`을
    넘겨 이 폴백을 받는다 — Agent 실행(crew_runtime/agent_runtime/
    deliverables/jobs)은 Agent별 설정 우선순위를 그대로 지키기 위해
    건드리지 않는다."""
    if provider is None and conn is not None:
        configured = get_platform_default_llm(conn)
        if configured is not None:
            provider = configured["provider"]
            model = model or configured["model"]
    # provider를 아무도 안 정했을 때(2026-11-21, 파이프라인 실측 — 모델 설정이 없는 새 Agent가
    # 단계 실행에서 "API 키 필요"로 즉시 실패했다): DB 연결이 없는 호출부(Agent 실행·Crew·
    # 파이프라인)도 admin이 정한 플랫폼 기본 LLM을 쓰고, 그다음 환경변수 → API 키 자동판별 →
    # 레지스트리 첫 활성 모델 순으로 고른다. Agent에 provider가 설정돼 있으면 여기 오지 않는다.
    if provider is None:
        default = model_options.platform_default()
        if default is not None:
            provider = default[0]
            model = model or default[1]
    if provider is None:
        provider = os.environ.get("HAIR_PLATFORM_LLM_PROVIDER")
    if provider is None:
        try:
            provider = _auto_detect()
        except RuntimeError:
            fallback = model_options.first_active_model()
            if fallback is None:
                raise
            provider, model = fallback[0], model or fallback[1]
    if provider not in DEFAULT_MODELS:
        raise ValueError(
            f"지원하지 않는 provider입니다: {provider!r} "
            f"({', '.join(DEFAULT_MODELS)} 중 하나만 가능)"
        )
    # 모델명이 비었을 때(2026-11-21, 하드코딩 점검 1번): 환경변수 → 플랫폼 기본 LLM
    # (같은 provider) → 모델 목록 활성 모델 → 마지막으로 `DEFAULT_MODELS` 고정값
    # (그 provider 모델이 레지스트리에 하나도 없을 때만 — 예: 레지스트리를 아직 안 채운
    # 새 설치). 예전엔 바로 고정값이 들어가 설치되지 않은 'llama3.1'로 404가 났다.
    model = (
        model
        or os.environ.get("HAIR_PLATFORM_LLM_MODEL")
        or model_options.default_model_for(provider)
        or DEFAULT_MODELS[provider]
    )
    return provider, model


def _auto_detect() -> str:
    if os.environ.get("ANTHROPIC_API_KEY"):
        return "anthropic"
    if os.environ.get("OPENAI_API_KEY"):
        return "openai"
    raise RuntimeError(
        "LLM 연동을 쓰려면 provider를 명시하거나 ANTHROPIC_API_KEY 또는 "
        "OPENAI_API_KEY 환경변수가 필요합니다(Ollama는 API 키가 없어 자동 "
        "판별 대상이 아닙니다 — provider='ollama'를 직접 지정하세요)."
    )


def call_llm(
    provider: str,
    model: str,
    system: str,
    prompt: str,
    *,
    timeout_seconds: float | None = None,
    temperature: float | None = None,
    on_partial=None,
    max_output_tokens: int | None = None,
) -> str:
    """모델 호출 — 접속 실패·서버 오류면 admin이 정한 백업 모델로 한 번 다시 부른다(2026-11-29, Phase C `fallback_for`).
    백업 모델이 없거나 다른 종류의 실패면 예외를 그대로 올린다."""
    kwargs: dict[str, Any] = {"timeout_seconds": timeout_seconds, "temperature": temperature, "on_partial": on_partial,
                              "max_output_tokens": max_output_tokens}
    with _auto_reasoning(provider, model, system, prompt):
        return _call_llm_with_fallback(provider, model, system, prompt, kwargs)


def _call_llm_with_fallback(provider: str, model: str, system: str, prompt: str, kwargs: dict[str, Any]) -> str:
    try:
        result = _call_llm_once(provider, model, system, prompt, **kwargs)
    except Exception as exc:
        target = fallback_for(provider, model, exc)
        if target is None:
            raise
        with using_fallback(provider, model, exc):
            return _call_llm_once(target[0], target[1], system, prompt, **kwargs)
    return _retry_empty_without_thinking(
        provider, model, result, lambda: _call_llm_once(provider, model, system, prompt, **kwargs))


def _call_llm_once(provider: str, model: str, system: str, prompt: str, **kwargs: Any) -> str:
    """로컬 모델 전용·개인정보(2026-11-29, `data_policy`) — 로컬 전용 자료가 들어간 일이면 클라우드 대신 로컬 모델로, 클라우드로
    보내는 글은 개인정보를 가린다. 이 호출의 모델을 데이터 판단 문맥으로 둔다."""
    from hair_platform import data_policy

    provider, model, note = data_policy.enforce(provider, model)
    with data_policy.model_context(provider), data_policy.count_masked(), llm_usage.policy(note or llm_usage.current_policy()):
        return _call_llm_raw(provider, model, data_policy.mask_for(provider, system), data_policy.mask_for(provider, prompt),
                             **kwargs)


def _call_llm_raw(
    provider: str,
    model: str,
    system: str,
    prompt: str,
    *,
    timeout_seconds: float | None = None,
    temperature: float | None = None,
    on_partial=None,
    max_output_tokens: int | None = None,
) -> str:
    """실제 API 호출 지점 — 여기서만 비용/로컬 연산이 발생한다.

    `on_partial`(2026-11-24, P0-2 응답 스트리밍) — 함수를 넘기면 provider의 스트리밍 API로 받으며
    지금까지 받은 전체 글을 그 함수에 계속 넘긴다(`progress.partial_sink()`가 작업 행에 미리보기로
    남긴다). 반환값·사용량 기록은 스트리밍이 아닐 때와 같다. 생략하면 기존 동작 그대로다.

    `timeout_seconds`를 생략하면(기존 모든 호출부가 그렇다) provider별
    기본값(클라우드 900초/Ollama 1800초 — Ollama가 더 길다)이 그대로
    적용된다 — 하위 호환.
    `agent_runtime.execute_agent()`가 deep_reasoning tier Agent에는 더 긴
    값을 넘겨 쓴다(아래 `_call_anthropic`/`_call_openai` 참고)."""
    # `temperature`(2026-11-21) — 에이전트 파인튜닝 값. 지정됐을 때만 넘겨
    # 기존 호출 모양(테스트 대역 포함)을 그대로 둔다.
    # AI 사용 한도(2026-11-25, P2-14) — 넘었으면 호출하지 않고 사유를 올린다(설정이 없으면 아무것도 안 함).
    from hair_platform import ai_budget

    ai_budget.check(provider=provider, model=model)
    # `dict[str, Any]` — 값 타입을 float로 좁혀 추론하면 `max_output_tokens`(int) 자리와 충돌한다(타입 검사).
    extra: dict[str, Any] = {"temperature": temperature} if temperature is not None else {}
    # `max_output_tokens`(2026-11-25) — 짧은 JSON 채점 호출용 출력 상한(모델 한도보다 작을 때만 적용).
    # 지정됐을 때만 넘겨 기존 호출 모양(테스트 대역 포함)을 그대로 둔다. 스트리밍 경로는 쓰지 않는다.
    if max_output_tokens is not None:
        extra["max_output_tokens"] = max_output_tokens
    def _once() -> str:
        if on_partial is not None and provider in ("anthropic", "openai", "ollama"):
            with llm_gate.slot(provider, model):  # 모델별 동시 호출 상한·우선순위(2026-11-27, 3-1)
                return _STREAMERS[provider](model, system, prompt, timeout_seconds, on_partial, temperature)
        with llm_gate.slot(provider, model), _waiting_heartbeat(model):  # 스트리밍이 아닌 호출 — 끝날 때까지 경과 시간 표시(2026-11-26, 1-5)
            if provider == "anthropic":
                return _call_anthropic(model, system, prompt, timeout_seconds, **extra)
            if provider == "openai":
                return _call_openai(model, system, prompt, timeout_seconds, **extra)
            if provider == "ollama":
                return _call_ollama(model, system, prompt, timeout_seconds, **extra)
        raise ValueError(f"지원하지 않는 provider입니다: {provider!r}")

    return _retry_without_temperature(provider, model, lambda: _retry_without_thinking_if_unsupported(provider, model, _once))


def _retry_without_temperature(provider: str, model: str, once):
    """temperature를 받지 않는 모델(2026-12-06 — `model_options.rejects_temperature`)이면 빼고 한 번 다시 부른다.
    도구가 이미 하나라도 실행됐으면 다시 부르지 않는다(쓰기 도구가 두 번 돌지 않게)."""
    executed = tool_calling._EXECUTED.get()
    ran_before = len(executed) if executed is not None else 0
    try:
        return once()
    except Exception as exc:
        ran_now = (len(executed) if executed is not None else 0) > ran_before
        if ran_now or not (model_options.rejects_temperature(exc) and model_options.disable_temperature(provider, model)):
            raise
        audit_note = f"{provider}/{model}: temperature 미지원 — 빼고 다시 호출"
        diagnostics.swallowed("llm.temperature_unsupported", exc)
        from hair_platform import progress

        progress.report(audit_note)
        return once()


def _retry_without_thinking_if_unsupported(provider: str, model: str, once):
    """실측(2027-01-02, 사용자 보고와 무관하게 직접 테스트 중 재현 — 기본 에이전트 "프레젠테이션 자료 작성자"의
    `tuning_config.reasoning=true`가 `exaone3.5:7.8b`처럼 생각 자체를 지원하지 않는 모델을 만나면 매번
    "does not support thinking" 400으로 그 자리에서 실패했다. `_retry_empty_without_thinking`은 **빈 답**에만
    반응해 이 경우(요청 자체가 거절됨)는 못 잡는다 — 별도로 잡아 `think` 필드를 빼고 한 번 다시 부른다.
    temperature 재시도와 같은 규칙(2026-12-06) — 도구가 이미 하나라도 실행됐으면 다시 부르지 않는다."""
    if provider != "ollama":
        return once()
    executed = tool_calling._EXECUTED.get()
    ran_before = len(executed) if executed is not None else 0
    try:
        return once()
    except Exception as exc:
        ran_now = (len(executed) if executed is not None else 0) > ran_before
        if ran_now or not (model_options.rejects_thinking(exc) and model_options.disable_thinking(provider, model)):
            raise
        diagnostics.swallowed("llm.thinking_unsupported", exc)
        from hair_platform import progress

        progress.report(f"{provider}/{model}: 생각(thinking) 미지원 — 빼고 다시 호출")
        return once()


# 추론(생각) 켜고 끄기(2026-11-26, 개선 계획 3-2 실측) — 지금까지 Ollama 호출에 `think`를 넘기지 않아, 추론형 모델
# (Ornith 35B 등)이 **모든 호출에서** 긴 사고 과정을 먼저 만들었다(실측: 같은 요구사항 정리가 생각을 끄면 15초,
# 파이프라인 검토 단계 한 번이 34분). 이 문맥 안의 Ollama 호출에만 `think`를 붙인다. None이면 지금처럼 모델 기본값.
_THINK: contextvars.ContextVar[bool | None] = contextvars.ContextVar("llm_think", default=None)


@contextlib.contextmanager
def reasoning(enabled: bool | None):
    """이 안의 Ollama 호출에 추론을 켜거나(True) 끈다(False). None은 모델 기본값(바깥 설정을 그대로 둠)."""
    if enabled is None:
        yield
        return
    token = _THINK.set(bool(enabled))
    try:
        yield
    finally:
        _THINK.reset(token)


def _think_field(model: str) -> dict:
    if model_options.thinking_disabled("ollama", model):  # 이 모델은 think 필드 자체를 거절했다 — 아예 안 보낸다
        return {}
    value = _THINK.get()
    return {} if value is None else {"think": value}


# 생각만 하다 끝나는 낭비 줄이기(2026-12-09 서버 로그 — 파이프라인 #21에서 같은 모델이 "빈 답(생각만 하다 끝남)"을 네 번
# 냈고, 그때마다 생각에 쓴 호출 시간(수 분~십수 분)을 통째로 버린 뒤 생각을 끄고 다시 불렀다). 호출하는 쪽이 생각을 정하지
# 않았을 때(`reasoning` 밖)만, 이런 호출은 처음부터 생각을 끈다:
#  - 같은 모델이 최근 THINKING_EXHAUSTED_TTL_SECONDS 안에 생각만 하다 끝난 적이 있고 프롬프트가 RECENT_EXHAUSTION_MIN_CHARS 이상,
#  - 또는 프롬프트가 LONG_PROMPT_CHARS 이상(사고 과정이 컨텍스트 창에 들어갈 자리가 거의 없다).
THINKING_EXHAUSTED_TTL_SECONDS = 6 * 3600
RECENT_EXHAUSTION_MIN_CHARS = 8_000
LONG_PROMPT_CHARS = 40_000
_THINKING_EXHAUSTED: dict[str, float] = {}


def _skip_thinking(provider: str, model: str, system: str, prompt: str) -> str | None:
    """처음부터 생각을 끌 이유(없으면 None)."""
    if provider != "ollama" or _THINK.get() is not None:
        return None
    size = len(system or "") + len(prompt or "")
    if size >= LONG_PROMPT_CHARS:
        return f"프롬프트가 길어({size:,}자) 생각 없이 바로 답을 씁니다"
    last = _THINKING_EXHAUSTED.get(model)
    if last is not None and time.time() - last < THINKING_EXHAUSTED_TTL_SECONDS and size >= RECENT_EXHAUSTION_MIN_CHARS:
        return "이 모델이 최근 생각만 하다 답을 쓰지 못해, 긴 요청은 생각 없이 바로 답을 씁니다"
    return None


@contextlib.contextmanager
def _auto_reasoning(provider: str, model: str, system: str, prompt: str):
    why = _skip_thinking(provider, model, system, prompt)
    if why is None:
        yield
        return
    from hair_platform import progress

    diagnostics.log.info("생각 끄고 호출 — %s: %s", model, why)
    progress.report(why)
    with reasoning(False):
        yield


def _retry_empty_without_thinking(provider: str, model: str, result: str, again) -> str:
    """빈 답이면 생각을 끄고 한 번 더(2026-12-02, 사용자 보고 — "데이터분석" 스킬 답이 비어 있었다).

    실측(같은 요청 재현): 추론형 로컬 모델(Ornith 35B)이 남은 컨텍스트(프롬프트 약 2만5천 토큰 + 생각 7,740토큰 =
    창 32,768)를 사고 과정(`message.thinking`)으로 다 쓰고 `done_reason: length`로 끝나, 답(`content`)이 0자였다.
    그 빈 문자열이 그대로 저장돼 화면에 아무것도 안 나왔다. 생각을 끄면 같은 모델이 바로 답을 쓴다(`language_qa`
    교정 호출 실측과 같다). 이미 생각을 끈 호출·다른 provider는 그대로 돌려준다."""
    if provider != "ollama" or (result or "").strip() or _THINK.get() is False:
        return result
    from hair_platform import diagnostics, progress

    diagnostics.log.warning("빈 답(생각만 하다 끝남) — 생각을 끄고 다시 부른다: %s", model)
    _THINKING_EXHAUSTED[model] = time.time()
    progress.report("생각만 하다 답을 쓰지 못해 생각을 끄고 다시 쓰는 중")
    with reasoning(False):
        return again()


HEARTBEAT_SECONDS = 30.0


@contextlib.contextmanager
def _waiting_heartbeat(model: str):
    """스트리밍이 아닌 LLM 호출을 기다리는 동안 작업 행 진행 문구에 경과 시간을 남긴다(2026-11-26, 개선 계획 1-5).
    작업 밖(진행 표시가 없는 호출)이면 아무것도 하지 않는다. 이 표시는 멈춤 감시(`StageWatchdog`)에도 활동으로
    보인다 — 모델이 실제로 응답을 만드는 중이므로 맞다(호출 자체는 HTTP 시간 상한으로 끝난다)."""
    import threading
    import time

    from hair_platform import progress

    reporter = progress._REPORTER.get()
    if reporter is None or HEARTBEAT_SECONDS <= 0:
        yield
        return
    stop = threading.Event()
    started = time.monotonic()

    def beat() -> None:
        while not stop.wait(HEARTBEAT_SECONDS):
            elapsed = int(time.monotonic() - started)
            try:
                reporter(f"응답 생성 중 — {model} · {elapsed // 60}분 {elapsed % 60:02d}초 경과"
                         "(도구를 쓰는 응답은 끝날 때 한꺼번에 받습니다)")
            except Exception as _exc:  # noqa: BLE001, S110 — 표시 실패가 호출을 막으면 안 된다
                diagnostics.swallowed("llm._waiting_heartbeat.beat", _exc)

    thread = threading.Thread(target=beat, name="hair-llm-heartbeat", daemon=True)
    thread.start()
    try:
        yield
    finally:
        stop.set()


def call_llm_with_tools(
    provider: str,
    model: str,
    system: str,
    prompt: str,
    tools: list,
    *,
    timeout_seconds: float | None = None,
    max_iterations: int = tool_calling.MAX_TOOL_CALL_ITERATIONS,
    temperature: float | None = None,
) -> str:
    """사용자 요청(2026-11-18, "...Skill, tool 사용 제약을 없애고...
    엔터프라이즈 환경 적용이 가능한 수준의 확실한 개선 방안을 도출해줘"
    개선축 A, 적용 범위 사용자 확인 "Ollama 포함 전체 provider 적용") —
    CrewAI의 Agent/Task/Tool 루프 없이, provider 3종이 각자 지원하는
    네이티브 함수 호출(tool-calling) API로 같은 역량을 준다. `tools`는
    `tool_calling.resolve_callable_tools()`가 돌려준 CrewAI Tool
    객체 목록(실행은 `.run(**kwargs)`를 그대로 재사용 — 중복 구현 없음).

    `tools`가 비어 있으면 도구 호출 라운드트립 자체를 돌지 않고 바로
    `call_llm()`과 동일하게 1턴만 호출한다(불필요한 복잡도 없음,
    호출부가 매번 "도구가 있는지" 분기할 필요가 없도록 이 함수 안에서
    처리)."""
    # AI 사용 한도(2026-11-25, P2-14) — 넘었으면 호출하지 않고 사유를 올린다(설정이 없으면 아무것도 안 함).
    from hair_platform import ai_budget

    ai_budget.check(provider=provider, model=model)
    # `dict[str, Any]` — 값 타입을 float로 좁혀 추론하면 `max_output_tokens`(int) 자리와 충돌한다(타입 검사).
    extra: dict[str, Any] = {"temperature": temperature} if temperature is not None else {}
    if not tools:
        return call_llm(provider, model, system, prompt, timeout_seconds=timeout_seconds, **extra)
    # 백업 모델(2026-11-29, Phase C) — 도구가 하나도 실행되기 전에 실패했을 때만 다시 부른다(쓰기 도구가 두 번 실행되지 않게).
    with _auto_reasoning(provider, model, system, prompt):
        return _call_tools_with_fallback(provider, model, system, prompt, tools, timeout_seconds, max_iterations, extra)


def _call_tools_with_fallback(provider, model, system, prompt, tools, timeout_seconds, max_iterations, extra) -> str:
    executed: list[str] = []
    token = tool_calling._EXECUTED.set(executed)
    try:
        result = _call_with_tools_once(provider, model, system, prompt, tools, timeout_seconds, max_iterations, extra)
        if executed:  # 도구가 이미 돌았으면 다시 부르지 않는다(쓰기 도구가 두 번 실행되지 않게) — 빈 답은 호출부가 막는다
            return result
        return _retry_empty_without_thinking(
            provider, model, result,
            lambda: _call_with_tools_once(provider, model, system, prompt, tools, timeout_seconds, max_iterations, extra))
    except Exception as exc:
        target = None if executed else fallback_for(provider, model, exc)
        if target is None:
            raise
        with using_fallback(provider, model, exc):
            return _call_with_tools_once(target[0], target[1], system, prompt, tools, timeout_seconds, max_iterations, extra)
    finally:
        tool_calling._EXECUTED.reset(token)


def _call_with_tools_once(provider: str, model: str, system: str, prompt: str, tools: list,
                          timeout_seconds: float | None, max_iterations: int, extra: dict[str, Any]) -> str:
    """도구 루프도 같은 규칙(2026-11-29) — 도구 결과의 개인정보는 `tool_calling.run_tool`이 이 문맥을 보고 가린다."""
    from hair_platform import data_policy

    provider, model, note = data_policy.enforce(provider, model)
    with data_policy.model_context(provider), data_policy.count_masked(), llm_usage.policy(note or llm_usage.current_policy()):
        return _call_with_tools_raw(provider, model, data_policy.mask_for(provider, system),
                                    data_policy.mask_for(provider, prompt), tools, timeout_seconds, max_iterations, extra)


def _call_with_tools_raw(provider: str, model: str, system: str, prompt: str, tools: list,
                          timeout_seconds: float | None, max_iterations: int, extra: dict[str, Any]) -> str:
    # 도구 호출 루프는 스트리밍이 아니다 — 끝날 때까지 경과 시간 표시(2026-11-26, 1-5 — 인사 실측: 도구가 붙은 검토
    # 단계가 34분 동안 진행 표시 없이 "응답 생성 중"에 멈춰 보였다).
    # 모델별 동시 호출 상한·우선순위(2026-11-27, 개선 계획 3-1 — `llm_gate`). 도구 루프 전체가 한 자리를 쓴다.
    def _once() -> str:
        with llm_gate.slot(provider, model), _waiting_heartbeat(model):
            if provider == "anthropic":
                return _call_anthropic_with_tools(
                    model, system, prompt, tools, timeout_seconds, max_iterations, **extra
                )
            if provider == "openai":
                return _call_openai_with_tools(
                    model, system, prompt, tools, timeout_seconds, max_iterations, **extra
                )
            if provider == "ollama":
                return _call_ollama_with_tools(
                    model, system, prompt, tools, timeout_seconds, max_iterations, **extra
                )
        raise ValueError(f"지원하지 않는 provider입니다: {provider!r}")

    return _retry_without_temperature(provider, model, lambda: _retry_without_thinking_if_unsupported(provider, model, _once))


_TOOL_CALL_LIMIT_EXCEEDED_MESSAGE = (
    "도구 호출을 반복하다 최대 횟수에 도달해 중단했습니다 — 지금까지의 "
    "도구 호출 결과를 참고해 이어서 직접 답변해주세요."
)

# 반복 상한에 걸렸을 때의 마무리(2026-11-21) — 예전엔 위 안내문을 **결과물로 그대로**
# 돌려줬다(실측: 프레젠테이션 Agent가 차트 도구를 13번 부르다 상한에 걸려, 발표자료
# 대신 이 한 줄이 저장됐다). 이제 도구를 끈 채 한 번 더 불러 지금까지의 도구 결과로
# 최종 답을 받는다. 그 호출마저 실패·빈 응답일 때만 안내문을 돌려준다.
_FINAL_ANSWER_INSTRUCTION = (
    "도구 호출을 더 하지 마세요. 지금까지의 도구 결과와 대화 내용만으로 처음 요청에 대한 "
    "최종 결과물을 완성해 출력하세요."
)


def _call_anthropic_with_tools(
    model: str,
    system: str,
    prompt: str,
    tools: list,
    timeout_seconds: float | None,
    max_iterations: int,
    temperature: float | None = None,
) -> str:
    import anthropic

    client = anthropic.Anthropic(timeout=timeout_seconds or _CLOUD_LLM_TIMEOUT_SECONDS)
    # SDK의 tools 인자는 provider별 TypedDict(`ToolUnionParam` 등)로 선언돼 있어, 우리가 만드는
    # 일반 dict 목록은 타입 검사에서 안 맞는다 — 아래 `messages`처럼 `list`로 둔다(2026-11-23).
    tool_schemas: list = [tool_calling.tool_schema_anthropic(t) for t in tools]
    tools_by_name = {t.name: t for t in tools}
    messages: list = [{"role": "user", "content": prompt}]
    interim: list[str] = []  # 도구 호출 턴의 본문(`tool_calling.merge_interim_text()`)
    for _ in range(max_iterations):
        t0 = time.monotonic()  # 호출 시간(2026-11-29, 실행 추적)
        resp = client.messages.create(
            model=model,
            max_tokens=_ANTHROPIC_MAX_OUTPUT_TOKENS,
            system=system,
            messages=messages,
            tools=tool_schemas,
            **model_options.request_options("anthropic", model, temperature),
        )
        llm_usage.record_anthropic(model, resp, started=t0)
        text = "".join(b.text for b in resp.content if b.type == "text")
        if resp.stop_reason != "tool_use":
            return tool_calling.merge_interim_text(interim, text)
        interim.append(text)
        messages.append({"role": "assistant", "content": resp.content})
        tool_results = []
        for block in resp.content:
            if block.type == "tool_use":
                result = tool_calling.run_tool(tools_by_name, block.name, block.input)
                tool_results.append(
                    {
                        "type": "tool_result",
                        "tool_use_id": block.id,
                        "content": result,
                    }
                )
        messages.append({"role": "user", "content": tool_results})
    # 상한 도달 — 도구를 끄고(tool_choice none) 최종 답을 받는다.
    messages[-1]["content"].append({"type": "text", "text": _FINAL_ANSWER_INSTRUCTION})

    def _final() -> str:
        t0 = time.monotonic()  # 호출 시간(2026-11-29, 실행 추적)
        resp = client.messages.create(
            model=model,
            max_tokens=_ANTHROPIC_MAX_OUTPUT_TOKENS,
            system=system,
            messages=messages,
            tools=tool_schemas,
            tool_choice={"type": "none"},
            **model_options.request_options("anthropic", model, temperature),
        )
        llm_usage.record_anthropic(model, resp, started=t0)
        return "".join(b.text for b in resp.content if b.type == "text")

    final = _final_answer(_final, "llm._call_anthropic_with_tools")
    return tool_calling.merge_interim_text(interim, final) or _TOOL_CALL_LIMIT_EXCEEDED_MESSAGE


# 추론형 OpenAI 모델의 도구 호출(2026-12-17, QA 실측) — gpt-6 계열은 서버 기본 `reasoning_effort`가 켜진 채
# chat/completions에 function tools를 받으면 400("Function tools with reasoning_effort are not supported ...
# set reasoning_effort to 'none'")을 돌려준다. 소프트웨어 개발 파이프라인이 6단계를 다 통과하고 마지막 단계
# (품질 관리자, gpt-6-luna) 한 번에 run 전체가 실패했다. 그 400이면 `reasoning_effort="none"`으로 한 번 더 부르고,
# 이 모델은 이후 처음부터 그렇게 부른다. 다른 모델(gpt-4o-mini 등)은 이 인자를 모르므로 미리 붙이지 않는다.
_OPENAI_TOOLS_WITHOUT_REASONING: set[str] = set()


def _rejects_tools_with_reasoning(exc: BaseException) -> bool:
    status = getattr(exc, "status_code", None) or getattr(getattr(exc, "response", None), "status_code", None)
    text = str(exc)
    return status == 400 and "reasoning_effort" in text and "tools" in text.lower()


def _openai_tool_completion(client, *, model: str, **kwargs):
    if model in _OPENAI_TOOLS_WITHOUT_REASONING:
        kwargs.setdefault("reasoning_effort", "none")
    try:
        return client.chat.completions.create(model=model, **kwargs)
    except Exception as exc:
        if "reasoning_effort" in kwargs or not _rejects_tools_with_reasoning(exc):
            raise
        _OPENAI_TOOLS_WITHOUT_REASONING.add(model)
        import logging

        logging.getLogger(__name__).info("추론 끄고 도구 호출 — openai/%s: 도구와 reasoning_effort를 함께 받지 않는 모델", model)
        return client.chat.completions.create(model=model, reasoning_effort="none", **kwargs)


def _call_openai_with_tools(
    model: str,
    system: str,
    prompt: str,
    tools: list,
    timeout_seconds: float | None,
    max_iterations: int,
    temperature: float | None = None,
) -> str:
    import json

    import openai

    client = openai.OpenAI(timeout=timeout_seconds or _CLOUD_LLM_TIMEOUT_SECONDS)
    # SDK의 tools 인자는 provider별 TypedDict(`ToolUnionParam` 등)로 선언돼 있어, 우리가 만드는
    # 일반 dict 목록은 타입 검사에서 안 맞는다 — 아래 `messages`처럼 `list`로 둔다(2026-11-23).
    tool_schemas: list = [tool_calling.tool_schema_openai(t) for t in tools]
    tools_by_name = {t.name: t for t in tools}
    messages: list = [
        {"role": "system", "content": system},
        {"role": "user", "content": prompt},
    ]
    interim: list[str] = []  # 도구 호출 턴의 본문(`tool_calling.merge_interim_text()`)
    for _ in range(max_iterations):
        t0 = time.monotonic()  # 호출 시간(2026-11-29, 실행 추적)
        resp = _openai_tool_completion(
            client,
            model=model,
            messages=messages,
            tools=tool_schemas,
            **model_options.request_options("openai", model, temperature),
        )
        llm_usage.record_openai(model, resp, started=t0)
        msg = resp.choices[0].message
        if not msg.tool_calls:
            return tool_calling.merge_interim_text(interim, msg.content or "")
        interim.append(msg.content or "")
        messages.append(msg.model_dump(exclude_unset=True))
        for tc in msg.tool_calls:
            try:
                args = json.loads(tc.function.arguments)
            except (json.JSONDecodeError, TypeError):
                # 모델이 인자를 유효한 JSON으로 못 만든 경우 — 도구
                # 실행을 아예 건너뛰지 않고, 그 사실을 결과로 돌려줘
                # 모델이 다음 턴에 스스로 고쳐 재시도할 기회를 준다.
                args = None
            result = (
                tool_calling.run_tool(tools_by_name, tc.function.name, args)
                if args is not None
                else "도구 호출 인자가 올바른 JSON이 아닙니다 — 다시 시도하세요."
            )
            messages.append(
                {"role": "tool", "tool_call_id": tc.id, "content": result}
            )
    # 상한 도달 — 도구를 끄고(tool_choice none) 최종 답을 받는다.
    messages.append({"role": "user", "content": _FINAL_ANSWER_INSTRUCTION})

    def _final() -> str:
        t0 = time.monotonic()  # 호출 시간(2026-11-29, 실행 추적)
        resp = _openai_tool_completion(
            client,
            model=model,
            messages=messages,
            tools=tool_schemas,
            tool_choice="none",
            **model_options.request_options("openai", model, temperature),
        )
        llm_usage.record_openai(model, resp, started=t0)
        return resp.choices[0].message.content or ""

    final = _final_answer(_final, "llm._call_openai_with_tools")
    return tool_calling.merge_interim_text(interim, final) or _TOOL_CALL_LIMIT_EXCEEDED_MESSAGE


# 도구 상한 뒤 마지막 답 호출의 일시 오류 재시도(2026-12-09) — 파이프라인 #21 구현 단계가 이 호출 하나의 Ollama 500(러너가
# 재시작되던 순간)으로 결과 전체를 잃고 안내문만 남겼다. 서버 오류(5xx)·연결 끊김이면 잠시 뒤 한 번 더 부른다. 시간 초과는
# 다시 불러도 같은 시간을 또 쓰므로 재시도하지 않는다.
FINAL_ANSWER_RETRY_DELAY_SECONDS = 5.0


def _transient_error(exc: BaseException) -> bool:
    name = type(exc).__name__
    if "Timeout" in name:
        return False
    if name in ("ConnectError", "RemoteProtocolError", "ReadError", "WriteError", "APIConnectionError",
                "InternalServerError", "ServiceUnavailableError", "OverloadedError"):
        return True
    status = getattr(exc, "status_code", None) or getattr(getattr(exc, "response", None), "status_code", None)
    return isinstance(status, int) and status >= 500


def _final_answer(call, label: str) -> str:
    """도구 상한 뒤 최종 답 — `call()`이 일시 오류면 한 번 더, 그래도 실패하면 ""(호출자가 안내문으로 바꾼다)."""
    for attempt in (1, 2):
        try:
            return call()
        except Exception as _exc:  # noqa: BLE001 — 마무리 실패 시 기존 안내문으로
            if attempt == 1 and _transient_error(_exc):
                diagnostics.log.warning("최종 답 호출 일시 오류 — %s초 뒤 다시: %s(%s)", FINAL_ANSWER_RETRY_DELAY_SECONDS,
                                        label, type(_exc).__name__)
                time.sleep(FINAL_ANSWER_RETRY_DELAY_SECONDS)
                continue
            diagnostics.swallowed(label, _exc)
            return ""
    return ""


def _call_ollama_with_tools(
    model: str,
    system: str,
    prompt: str,
    tools: list,
    timeout_seconds: float | None,
    max_iterations: int,
    temperature: float | None = None,
) -> str:
    """Ollama는 OpenAI 호환 `tools` 스키마를 `/api/chat`이 받는다(설치된
    모델이 함수 호출을 지원해야 함 — 지원 안 하면 `tool_calls` 없이
    그냥 일반 답변만 오므로, 아래 로직이 자연스럽게 1턴 응답으로
    끝난다 — 별도 감지 코드가 필요 없다)."""
    # SDK의 tools 인자는 provider별 TypedDict(`ToolUnionParam` 등)로 선언돼 있어, 우리가 만드는
    # 일반 dict 목록은 타입 검사에서 안 맞는다 — 아래 `messages`처럼 `list`로 둔다(2026-11-23).
    tool_schemas: list = [tool_calling.tool_schema_openai(t) for t in tools]
    tools_by_name = {t.name: t for t in tools}
    messages: list = [
        {"role": "system", "content": system},
        {"role": "user", "content": prompt},
    ]
    interim: list[str] = []  # 도구 호출 턴의 본문(`tool_calling.merge_interim_text()`)
    for _ in range(max_iterations):
        data = _ollama_chat(
            {
                "model": model,
                "messages": messages,
                "tools": tool_schemas,
                "stream": False,
                **_think_field(model), "options": model_options.request_options("ollama", model, temperature),
            },
            timeout_seconds or OLLAMA_LLM_TIMEOUT_SECONDS,
        )
        msg = data["message"]
        tool_calls = msg.get("tool_calls")
        if not tool_calls:
            return tool_calling.merge_interim_text(interim, msg.get("content", ""))
        interim.append(msg.get("content", ""))
        messages.append(msg)
        for tc in tool_calls:
            fn = tc.get("function", {})
            raw_args = fn.get("arguments")
            # 문자열 인자(2026-11-22 점검) — 일부 모델은 arguments를 JSON 문자열로 준다.
            # 예전엔 dict가 아니면 조용히 `{}`로 바꿔 "query 누락" 오류만 돌아갔다. OpenAI
            # 경로처럼 JSON으로 읽고, 읽을 수 없으면 그 사실을 모델에 알려 다시 시도하게 한다.
            if isinstance(raw_args, str):
                try:
                    raw_args = json.loads(raw_args) if raw_args.strip() else {}
                except ValueError:
                    raw_args = None
            if isinstance(raw_args, dict):
                result = tool_calling.run_tool(tools_by_name, fn.get("name", ""), raw_args)
            elif raw_args is None and fn.get("arguments") is None:
                result = tool_calling.run_tool(tools_by_name, fn.get("name", ""), {})
            else:
                result = "도구 호출 인자가 올바른 JSON이 아닙니다 — 다시 시도하세요."
            messages.append({"role": "tool", "content": result})
    # 상한 도달 — tools 없이 한 번 더 불러 최종 답을 받는다.
    messages.append({"role": "user", "content": _FINAL_ANSWER_INSTRUCTION})

    def _final() -> str:
        final_data = _ollama_chat(
            {
                "model": model,
                "messages": messages,
                "stream": False,
                **_think_field(model), "options": model_options.request_options("ollama", model, temperature),
            },
            timeout_seconds or OLLAMA_LLM_TIMEOUT_SECONDS,
        )
        return (final_data.get("message") or {}).get("content", "")

    final = _final_answer(_final, "llm._call_ollama_with_tools")
    return tool_calling.merge_interim_text(interim, final) or _TOOL_CALL_LIMIT_EXCEEDED_MESSAGE


# 사용자 보고(2026-10-18, "@자율 개발 크루" 품질 분석 중 실측) — QA
# 기능테스터/품질 관리자처럼 긴 대화 맥락을 받아 표가 많은 긴 응답을
# 만드는 Agent가 OpenAI SDK **기본** 타임아웃(600초)에 걸려 "timed out"
# 으로 조용히 실패했다. 이 파일엔 Ollama용 `timeout=600`만 명시돼 있고
# OpenAI/Anthropic 호출에는 타임아웃을 전혀 지정하지 않아 SDK 기본값에
# 그대로 노출돼 있었다 — 아래처럼 명시적으로 넉넉하게(900초) 잡아
# 같은 급으로 느린 정상 응답을 더 받아줄 여지를 둔다(Ollama 타임아웃을
# 120→300→600초로 올린 것과 같은 원칙 — "멈춘 게 아니라 느린 것"일
# 때까지는 끊지 않는다).
_CLOUD_LLM_TIMEOUT_SECONDS = 900.0

# 사용자 결정(2026-11-12, "전체적으로 타임아웃을 클라우드보다 Ollama가
# 더 길게, 작업 성격에 따라 차등하되 대화 및 업무에 같은 기준이
# 적용되도록") — 지금까지 Ollama는 단발 호출 기본값이 600초로,
# 클라우드(900초)보다 오히려 더 짧았다(원칙과 반대). 로컬 연산이라
# API 비용 걱정이 없고(README에 이미 기록된 실측 — 27B급 모델도
# 대화가 길어지면 600초를 넘기는 사례), 더 기다려도 손해볼 게 없으므로
# 클라우드보다 더 넉넉하게 잡는다. 다른 모듈의 "작업 성격별" 상위
# 타임아웃(`agent_runtime._DEEP_REASONING_LLM_TIMEOUT_SECONDS[_OLLAMA]`,
# `crew_runtime.CREWAI_LLM_TIMEOUT_SECONDS[_OLLAMA]`)도 전부 이
# "Ollama > 클라우드" 원칙을 따르도록 같이 맞췄다 — 이 상수는 그중
# "표준"(단발 호출, 별도 override 없음) 등급의 Ollama 값이다. 공개
# 이름으로 둬 `conversations.py`가 타임아웃 실패 메시지에 분을
# 정확히 표시할 때도 같은 값을 참조한다(이름을 아는 모듈이 둘로
# 늘어도 값의 정본은 여기 하나뿐).
OLLAMA_LLM_TIMEOUT_SECONDS = 1800.0


_ANTHROPIC_MAX_OUTPUT_TOKENS = 8192

def _call_anthropic(
    model: str,
    system: str,
    prompt: str,
    timeout_seconds: float | None = None,
    temperature: float | None = None,
    max_output_tokens: int | None = None,
) -> str:
    import anthropic  # 지연 import — 이 경로를 안 쓰면 의존성 설치가 필요 없다.

    client = anthropic.Anthropic(
        timeout=timeout_seconds or _CLOUD_LLM_TIMEOUT_SECONDS
    )  # ANTHROPIC_API_KEY 환경변수를 사용한다.
    # 버그 수정(2026-11-13, 사용자 보고 — "결과물이 끝까지 생성되지
    # 않고 잘리는 문제" 조사 중 발견) — Anthropic SDK는 `max_tokens`가
    # 필수 인자라 반드시 어떤 값을 줘야 하는데, 지금까지 1024(약
    # 700~800 한글 단어 분량)로 고정돼 있었다 — "20장짜리 발표자료"
    # 같은 긴 산출물은 provider·모델 선택과 무관하게 이 값 하나 때문에
    # 항상 잘렸을 것이다(Ollama 쪽과 달리 이쪽은 재현 없이도 코드만
    # 봐도 확정적인 버그). Claude 최신 모델이 공통으로 지원하는
    # 8192토큰으로 올린다.
    t0 = time.monotonic()  # 호출 시간(2026-11-29, 실행 추적)
    resp = client.messages.create(
        model=model,
        max_tokens=min(_ANTHROPIC_MAX_OUTPUT_TOKENS, max_output_tokens or _ANTHROPIC_MAX_OUTPUT_TOKENS),
        system=system,
        messages=[{"role": "user", "content": prompt}],
        **model_options.request_options("anthropic", model, temperature),
    )
    llm_usage.record_anthropic(model, resp, started=t0)
    return "".join(block.text for block in resp.content if block.type == "text")


def _call_openai(
    model: str,
    system: str,
    prompt: str,
    timeout_seconds: float | None = None,
    temperature: float | None = None,
    max_output_tokens: int | None = None,
) -> str:
    import openai  # 지연 import — 이 경로를 안 쓰면 의존성 설치가 필요 없다.

    client = openai.OpenAI(
        timeout=timeout_seconds or _CLOUD_LLM_TIMEOUT_SECONDS
    )  # OPENAI_API_KEY 환경변수를 사용한다.
    t0 = time.monotonic()  # 호출 시간(2026-11-29, 실행 추적)
    resp = client.chat.completions.create(
        model=model,
        messages=[
            {"role": "system", "content": system},
            {"role": "user", "content": prompt},
        ],
        **model_options.request_options("openai", model, temperature, max_output_tokens),
    )
    llm_usage.record_openai(model, resp, started=t0)
    return resp.choices[0].message.content or ""


def _call_ollama(
    model: str,
    system: str,
    prompt: str,
    timeout_seconds: float | None = None,
    temperature: float | None = None,
    max_output_tokens: int | None = None,
) -> str:
    data = _ollama_chat(
        {
            "model": model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": prompt},
            ],
            "stream": False,
            **_think_field(model), "options": model_options.request_options("ollama", model, temperature, max_output_tokens),
        },
        # 사용자 보고(2026-10-14, "@개발자... -> 일부 응답이 실패했습니다:
        # timed out") — 실측으로 원인 확인: `conversation_jobs`에 정확히
        # 120.0초만에 "timed out"으로 기록돼 있었다(이전 값과 정확히
        # 일치). 로컬 대형 모델(실측 사례: 35B)은 120초를 넘기기 쉽고,
        # `reasoning=True` 튜닝을 쓰면 답변 전 계획 수립용 LLM 호출이
        # 하나 더 끼어 더 오래 걸린다 — 클라우드 provider(Anthropic/
        # OpenAI)는 SDK 기본 타임아웃이 이미 넉넉해(수백 초) 이 문제가
        # 없다. 1차로 300초로 늘렸는데, 재발 보고 후 타임아웃 없이 직접
        # 측정해보니(2026-10-14, 2차) 같은 Agent(ornith-1.5:35b, 입력
        # 7,959토큰·출력 7,729토큰짜리 긴 보고서)가 실제로는 337.7초
        # 만에 **정상 완료**됐다 — 멈춘 게 아니라 초당 ~23토큰의 순수
        # 생성 속도가 느린 것뿐이다(`total_duration`의 99.96%가
        # `eval_duration`). 사용자 결정으로 600초로 다시 늘렸었고,
        # 그 뒤로도 재발(대화가 길어진 상태에서 27B급 모델이 600초를
        # 또 넘김)해 "클라우드보다 Ollama가 더 길어야 한다"는 원칙으로
        # `OLLAMA_LLM_TIMEOUT_SECONDS`(1800초)로 다시 올렸다 — 프런트
        # 폴링 포기 시한도 그보다 여유 있게 길게 유지한다(`webui.py`의
        # `pollConversationJob()`/`pollExecutionJob()` 참고).
        timeout_seconds or OLLAMA_LLM_TIMEOUT_SECONDS,
    )
    return data["message"]["content"]


# ---------- 생각 한도(2026-12-11) ----------
# 실측(예시 업무 실적 보고): 최종 판정 한 번이 23분 50초 걸렸는데, 그 호출은 출력 한도 32,768토큰을 생각에 다 쓰고 답을 한 글자도
# 못 낸 뒤 버려졌다(생각 없이 다시 부르자 44초에 답이 나왔다). 같은 실행을 두 번 해도 두 번 다 그랬다. 그래서 생각을 받아 보다가
# 한도를 넘거나 같은 말을 되풀이하면 멈추고 곧바로 생각 없이 다시 부른다. 제대로 끝난 생각은 길어야 1만 1천 토큰쯤이었다.
THINKING_LIMIT_TOKENS = 12_000
_LOOP_CHECK_EVERY = 100        # 토큰
_LOOP_MIN_CHARS = 4_000
_LOOP_TAIL_CHARS = 200
_LOOP_REPEATS = 4


def _thinking_limit() -> int:
    """생각에 쓸 수 있는 토큰 수(0이면 한도 없음)."""
    try:
        return int(os.environ.get("HAIR_THINKING_LIMIT") or THINKING_LIMIT_TOKENS) if os.environ.get("HAIR_THINKING_LIMIT") != "0" else 0
    except ValueError:
        return THINKING_LIMIT_TOKENS


class _ThinkingWatch:
    """생각이 끝나지 않나 — 한도를 넘었거나 같은 말을 되풀이한다."""

    def __init__(self, limit: int):
        self.limit, self.tokens, self._text = limit, 0, ""

    def runaway(self, piece: str) -> str | None:
        self.tokens += 1  # Ollama는 한 조각에 토큰 하나씩 보낸다
        self._text += piece
        if self.limit and self.tokens > self.limit:
            return f"생각이 {self.limit:,}토큰을 넘어"
        if self.limit and self.tokens % _LOOP_CHECK_EVERY == 0 and len(self._text) > _LOOP_MIN_CHARS \
                and self._text.count(self._text[-_LOOP_TAIL_CHARS:]) >= _LOOP_REPEATS:
            return "같은 생각을 되풀이해"
        return None


def _note_runaway(model: str, why: str, tokens: int, started: float) -> None:
    from hair_platform import diagnostics, progress

    _THINKING_EXHAUSTED[model] = time.time()
    diagnostics.log.warning("%s 멈추고 생각 없이 다시 부른다: %s", why, model)
    progress.report(f"{why} 생각을 끄고 다시 쓰는 중")
    llm_usage.record("ollama", model, 0, tokens, duration_ms=round((time.monotonic() - started) * 1000), stop_reason="thinking_limit")


def _ollama_chat(body: dict, timeout: float) -> dict:
    """Ollama 대화 한 번 → 응답(dict). 사용량을 적고, 생각이 끝나지 않으면 멈추고 생각 없이 한 번 더 부른다."""
    import httpx

    url = os.environ.get("OLLAMA_BASE_URL", "http://localhost:11434") + "/api/chat"
    limit = _thinking_limit()
    if not limit or body.get("think") is False:
        resp = httpx.post(url, json=body, timeout=timeout)
        try:
            resp.raise_for_status()
        except httpx.HTTPStatusError as exc:
            _raise_ollama_error_with_detail(resp, exc)
        data = resp.json()
        llm_usage.record_ollama(body["model"], data)
        return data
    started, watch, why = time.monotonic(), _ThinkingWatch(limit), None
    content, thinking, tool_calls, last = [], [], [], {}
    with httpx.stream("POST", url, json={**body, "stream": True}, timeout=timeout) as resp:
        if resp.status_code >= 400:
            resp.read()
            try:
                resp.raise_for_status()
            except httpx.HTTPStatusError as exc:
                _raise_ollama_error_with_detail(resp, exc)
        for line in resp.iter_lines():
            if not line.strip():
                continue
            last = json.loads(line)
            if last.get("error"):
                raise RuntimeError(f"Ollama 오류: {last['error']}")
            msg = last.get("message") or {}
            if msg.get("thinking"):
                thinking.append(msg["thinking"])
                if not content and not tool_calls:
                    why = watch.runaway(msg["thinking"])
                    if why:
                        break  # 연결을 닫으면 Ollama가 생성을 멈춘다
            if msg.get("content"):
                content.append(msg["content"])
            tool_calls.extend(msg.get("tool_calls") or [])
            if time.monotonic() - started > timeout:
                raise httpx.ReadTimeout("timed out")
    if why:
        _note_runaway(body["model"], why, watch.tokens, started)
        return _ollama_chat({**body, "think": False}, timeout)
    message = {"role": "assistant", "content": "".join(content)}
    if thinking:
        message["thinking"] = "".join(thinking)
    if tool_calls:
        message["tool_calls"] = tool_calls  # type: ignore[assignment]
    data = {**last, "message": message}
    llm_usage.record_ollama(body["model"], data)
    return data


# ---------- 스트리밍 호출(2026-11-24, P0-2) ----------
# 실측: 로컬 35B 모델의 단일 응답이 3~19분 걸리는 동안 화면에는 "실행 중"만 보였다. 생성되는 글을
# 그대로 보여 주면 사람이 기다리는 동안 방향을 확인하고, 틀렸으면 일찍 멈출 수 있다.


def _report(text: str) -> None:
    from hair_platform import progress as _progress

    _progress.report(text)


def _stream_anthropic(model, system, prompt, timeout_seconds, on_partial, temperature=None) -> str:
    import anthropic  # 지연 import

    client = anthropic.Anthropic(timeout=timeout_seconds or _CLOUD_LLM_TIMEOUT_SECONDS)
    text = ""
    t0 = time.monotonic()  # 호출 시간(2026-11-29, 실행 추적)
    with client.messages.stream(
        model=model,
        max_tokens=_ANTHROPIC_MAX_OUTPUT_TOKENS,
        system=system,
        messages=[{"role": "user", "content": prompt}],
        **model_options.request_options("anthropic", model, temperature),
    ) as stream:
        for piece in stream.text_stream:
            if not text:
                _report("답변 작성 중")
            text += piece
            on_partial(text)
        final = stream.get_final_message()
    llm_usage.record_anthropic(model, final, started=t0)
    return "".join(block.text for block in final.content if block.type == "text") or text


def _stream_openai(model, system, prompt, timeout_seconds, on_partial, temperature=None) -> str:
    import openai  # 지연 import

    client = openai.OpenAI(timeout=timeout_seconds or _CLOUD_LLM_TIMEOUT_SECONDS)
    text = ""
    usage_chunk = None
    t0 = time.monotonic()  # 호출 시간(2026-11-29, 실행 추적)
    for chunk in client.chat.completions.create(
        model=model,
        messages=[{"role": "system", "content": system}, {"role": "user", "content": prompt}],
        stream=True,
        stream_options={"include_usage": True},
        **model_options.request_options("openai", model, temperature),
    ):
        if getattr(chunk, "usage", None):
            usage_chunk = chunk
        if chunk.choices and chunk.choices[0].delta and chunk.choices[0].delta.content:
            if not text:
                _report("답변 작성 중")
            text += chunk.choices[0].delta.content
            on_partial(text)
    if usage_chunk is not None:
        llm_usage.record_openai(model, usage_chunk, started=t0)
    return text


def _stream_ollama(model, system, prompt, timeout_seconds, on_partial, temperature=None) -> str:
    import json as _json
    import time as _time

    import httpx  # 지연 import

    from hair_platform import progress as _progress

    base_url = os.environ.get("OLLAMA_BASE_URL", "http://localhost:11434")
    text = ""
    thinking_chars = 0
    last_thinking_report = 0.0
    started, why = _time.monotonic(), None
    watch = _ThinkingWatch(0 if _THINK.get() is False else _thinking_limit())
    with httpx.stream(
        "POST",
        f"{base_url}/api/chat",
        json={
            "model": model,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": prompt}],
            "stream": True,
            **_think_field(model), "options": model_options.request_options("ollama", model, temperature),
        },
        timeout=timeout_seconds or OLLAMA_LLM_TIMEOUT_SECONDS,
    ) as resp:
        if resp.status_code >= 400:
            resp.read()
            try:
                resp.raise_for_status()
            except httpx.HTTPStatusError as exc:
                _raise_ollama_error_with_detail(resp, exc)
        for line in resp.iter_lines():
            if not line.strip():
                continue
            data = _json.loads(line)
            if data.get("error"):
                raise RuntimeError(f"Ollama 오류: {data['error']}")
            # 추론형 모델의 사고 과정은 message.thinking으로 따로 오므로 content만 모은다. 답이 나오기 전
            # 생각하는 동안(실측: 35B 모델은 수십 초~수 분)은 진행 표시에 "생각 중 — N자"만 남긴다.
            thinking = (data.get("message") or {}).get("thinking") or ""
            if thinking and not text:
                thinking_chars += len(thinking)
                why = watch.runaway(thinking)
                if why:
                    break
                now = _time.monotonic()
                if now - last_thinking_report >= 3:
                    last_thinking_report = now
                    _progress.report(f"생각 중 — {thinking_chars:,}자")
            piece = (data.get("message") or {}).get("content") or ""
            if piece:
                if not text:
                    _progress.report("답변 작성 중")  # 생각이 끝나고 본문이 나오기 시작
                text += piece
                on_partial(text)
            if data.get("done"):
                llm_usage.record_ollama(model, data)
    if why:
        _note_runaway(model, why, watch.tokens, started)
        with reasoning(False):
            return _stream_ollama(model, system, prompt, timeout_seconds, on_partial, temperature)
    return text


_STREAMERS = {"anthropic": _stream_anthropic, "openai": _stream_openai, "ollama": _stream_ollama}


def _raise_ollama_error_with_detail(resp, exc: Exception) -> None:
    """사용자 보고(2026-11-18, "데이터분석가이드 스킬 사용시 '400
    Bad Request' 오류") — 실측 재현 결과 스킬 자체와는 무관했다
    (Ollama 서버 로그: "request (33806 tokens) exceeds the available
    context size (32768 tokens)") — 대화가 길어져 로드된 모델의
    컨텍스트 한도(llama-server `-c` 옵션)를 넘기면 어떤 스킬/멘션을
    썼든 똑같이 터진다. 그런데 `raise_for_status()`가 올리는 예외는
    "Client error '400 Bad Request' for url '...'" 뿐이고, Ollama가
    응답 바디에 실어 보낸 진짜 원인(`error` 필드)은 읽지도 않고
    버려지고 있었다 — 사용자에게는 원인을 전혀 알 수 없는 메시지만
    남았다. 이 필드를 읽어 예외 메시지에 포함시킨다(호출부 전부
    `except Exception`으로 받아 `str(exc)`를 그대로 사용자에게
    보여주므로, 여기서 고치면 전부 혜택을 본다).

    버그 수정(2026-11-19, 사용자 보고 — 같은 바닥 메시지 재발) — 이
    함수는 원래 `_call_ollama()` 안에 인라인으로만 있었다. 그 뒤
    추가된 `_call_ollama_with_tools()`(개선축 A, Tool 호출 루프)는
    자기만의 `resp.raise_for_status()`를 별도로 호출하면서 이 보강을
    안 가져가, 같은 컨텍스트 초과 상황에서 다시 맨 "Client error '400
    Bad Request'"만 떴다 — 도구를 쓰는 스킬("데이터분석가이드" 등)
    일수록 요청 토큰 수가 더 커 더 쉽게 재현된다. 공용 함수로 빼서
    두 호출부가 똑같은 보강을 받게 한다."""
    detail = None
    try:
        detail = resp.json().get("error")
    except Exception as _exc:  # noqa: BLE001 — 응답 바디가 JSON이 아닐 수도 있음
        diagnostics.swallowed("llm._raise_ollama_error_with_detail", _exc)
    if detail:
        hint = (
            " — 대화가 길어져 이 모델의 컨텍스트 한도를 넘었습니다. "
            "대화를 요약해 새로 시작하거나, 첨부 자료를 줄이거나, "
            "더 넓은 컨텍스트를 지원하는 모델로 바꿔보세요."
            if "context size" in detail
            # 2026-12-11 — exaone3.5처럼 도구를 못 쓰는 모델을 도구 쓰는 에이전트에 두면 실행이 모두 이 오류로 끝났다
            else " — 이 모델은 도구를 쓸 수 없습니다. 에이전트 설정에서 도구를 쓸 수 있는 모델로 바꾸거나, 도구가 붙은 스킬을 빼세요."
            if "does not support tools" in detail
            # 2027-01-02 — 보통은 위의 재시도(think 빼고 다시 호출)가 바로 잡아 이 메시지는 화면에 거의 안 보이지만,
            # 재시도 자체가 실패했을 때(예: 도구가 이미 실행된 뒤)를 위한 안전망.
            else " — 이 모델은 생각(thinking)을 지원하지 않습니다. 잠시 뒤 같은 요청이 자동으로 생각 없이 다시 시도됩니다."
            if "does not support thinking" in detail
            else ""
        )
        raise RuntimeError(
            f"Ollama 요청 실패(HTTP {resp.status_code}): {detail}{hint}"
        ) from exc
    raise exc


def system_prompt_for_role(
    conn: sqlite3.Connection,
    role_name: str,
    skills: list[str],
    *,
    request: str | None = None,
    callable_tools: list | None = None,
    has_retrieval: bool = False,
) -> str:
    """`conn`(2026-10-13, "Harness Methodology 기준 개발 단계별 에이전트
    생성... skill을 적극 활용") — 전까지는 `skills`의 스킬 "이름"만
    나열해 전달했다. `skill_pool.description`(예: "코드를 짜기 전에
    Spec·실패 모드 카탈로그·최소 골든셋을 만든다")은 어디에도 전달되지
    않아, 절차형 스킬을 Agent에 달아둬도 실행에 아무 영향이 없었다
    (`pool_registry.skill_knowledge_text()`가 이제 그 설명을 실제로
    끌어와 붙인다 — `deliverables.skill_grounded_system_prompt()`가
    쓰던 것과 같은 조회)."""
    # 스킬 활용·품질 개선(2026-11-21, `skill_prompting.py`) — 역할 소개에서
    # "소프트웨어 개발팀"을 뺐고(전략·보고·카피 Agent에도 똑같이 붙었다), 도구 안내는
    # 실제 실행 조건(`callable_tools`/`has_retrieval`)에 맞춰 고른다. `request`를
    # 주면 요청과 관련 있는 스킬을 앞에 두고 상위 몇 개만 상세 지침을 싣는다.
    from hair_platform import skill_prompting

    skill_text = ", ".join(skills) if skills else "특별히 명시된 스킬 없음"
    base = (
        f"당신은 '{role_name}' 역할을 맡은 AI 에이전트입니다. "
        f"보유 역량: {skill_text}. 이 역할의 숙련자 관점에서 실무에 바로 쓸 수 있는 "
        "구체적이고 실질적인 산출물을 작성하세요. 불필요한 설명 없이 산출물 자체에 집중하세요."
    )
    return skill_prompting.compose(
        base,
        conn,
        skills,
        request=request,
        callable_tools=callable_tools,
        has_retrieval=has_retrieval,
    )


def system_prompt_for_human_assist(role_name: str, skills: list[str]) -> str:
    """협업 워크스페이스 "LLM으로 도와줘"(사용자 요청, 2026-09-28) 전용 —
    `system_prompt_for_role()`과 달리 LLM이 Agent 역할을 연기하는 게 아니라
    그 역할을 맡은 **사람**의 초안 작성을 돕는다는 걸 명시한다(그대로
    재사용하면 "당신은 AI 에이전트입니다"라는 문장이 사람의 업무 보조
    맥락과 안 맞는다)."""
    skill_text = ", ".join(skills) if skills else "특별히 명시된 스킬 없음"
    return (
        f"당신은 '{role_name}' 역할을 맡은 사람의 업무를 돕는 보조자입니다. "
        f"관련 역량: {skill_text}. 사람이 검토·수정할 초안을 작성하세요 — "
        "최종 결정과 책임은 사람에게 있습니다. 불필요한 설명 없이 산출물 자체에 집중하세요."
    )
