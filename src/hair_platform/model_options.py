"""모델별 생성 옵션(샘플링) — 모델 목록 값을 provider 호출 인자로 바꾼다.

사용자 요청(2026-11-21, "모델 목록에서 ollama, openai, anthropic 등 다양한
provider의 모델을 상황에 따라 바꿔 사용하도록 되어 있어. 특정 모델만을 위한
하드코딩은 없도록 해줘") — 직전 개선에서 Qwen 계열 권장값(top_k=20,
top_p=0.8)을 **모든 Ollama 모델**에 기본으로 걸었던 것을 걷어 내고, 모델마다
admin이 모델 목록(`model_registry.sampling_options`)에 적는 값으로 바꾼다.
비어 있으면 아무것도 보내지 않는다(각 모델의 기본값).

provider별 변환:
- ollama: `options`(top_k, top_p, num_predict ← max_output_tokens, 미등록 시 기본 한도)
- anthropic: Messages API 인자(top_k, top_p)
- openai: Chat Completions 인자(top_p, max_completion_tokens — top_k는 지원하지 않는다)

`llm.py`(호출 지점)는 DB 연결 없이 불리므로, 값은 기동 시(`db.init_schema`)와
변경 시(`model_registry.set_sampling_options`)에 이 모듈의 캐시로 올린다.
의존성이 없는 모듈이라 `llm`·`language_qa`·`model_registry` 어디서 import해도
순환이 생기지 않는다.
"""

from __future__ import annotations

import json
import os
import sqlite3

# 키 → (타입, 하한, 상한)
ALLOWED_KEYS: dict[str, tuple[type, float, float]] = {
    "top_k": (int, 1, 1000),
    "top_p": (float, 0.0, 1.0),
    # 한 번 응답의 최대 출력 토큰(2026-11-21, "모든 파이프라인 점검") — 로컬 모델이 반복
    # 루프에 빠지면 Ollama는 기본값(-1, 무제한)이라 호출 시간 제한(90분)까지 생성을 멈추지
    # 않았다(실측: 사업/기획 파이프라인 2단계가 25분 넘게 한 응답을 생성하며 멈춤).
    # 사고 토큰도 이 한도에 포함된다.
    "max_output_tokens": (int, 256, 1_000_000),
}
_PROVIDER_KEYS = {
    "ollama": ("top_k", "top_p", "max_output_tokens"),
    # Anthropic은 `llm._ANTHROPIC_MAX_OUTPUT_TOKENS`(API 필수 인자)가 따로 있다.
    "anthropic": ("top_k", "top_p"),
    "openai": ("top_p", "max_output_tokens"),
}
# 레지스트리에 값이 없을 때의 provider 기본 출력 한도 — Ollama만 둔다(기본이 무제한이라).
# 모델과 무관한 안전장치이고, 모델별 값은 레지스트리 생성 옵션으로 덮는다.
# 환경변수 HAIR_OLLAMA_MAX_OUTPUT_TOKENS로 바꿀 수 있다.
# 16384 → 32768(2026-11-22 실측): 사고(thinking) 토큰도 이 한도에 들어가, 사고를 길게 하는 모델은
# 사업/기획 덱이 4천 자에서 표 칸 중간에 잘렸다(한도 없던 첫 실행은 5만 자). 32768이면 폭주해도
# 로컬 생성 15분 안팎에서 멈추고, 긴 산출물(덱·단일 파일 앱)은 끝까지 쓸 수 있다.
DEFAULT_OLLAMA_MAX_OUTPUT_TOKENS = 32768
# provider별 출력 한도 인자 이름(직접 호출 `llm.py`).
_OUTPUT_CAP_ARG = {"ollama": "num_predict", "openai": "max_completion_tokens"}

_CACHE: dict[tuple[str, str], dict] = {}


def validate(options: dict | None) -> dict:
    """허용 키·범위 검사 후 정규화한 dict(빈 값·None인 키는 뺀다)."""
    cleaned: dict = {}
    for key, value in (options or {}).items():
        if value is None or value == "":
            continue
        if key not in ALLOWED_KEYS:
            raise ValueError(f"unsupported_sampling_option:{key}")
        typ, low, high = ALLOWED_KEYS[key]
        try:
            value = typ(value)
        except (TypeError, ValueError):
            raise ValueError(f"invalid_sampling_option:{key}") from None
        if key == "top_p" and not (low < value <= high):
            raise ValueError("top_p_out_of_range")
        if key == "top_k" and not (low <= value <= high):
            raise ValueError("top_k_out_of_range")
        if key == "max_output_tokens" and not (low <= value <= high):
            raise ValueError("max_output_tokens_out_of_range")
        cleaned[key] = value
    return cleaned


# 모델명이 비었을 때 쓸 기본 모델(2026-11-21, 하드코딩 점검 1번) — 예전엔
# `llm.DEFAULT_MODELS`(ollama='llama3.1' 등) 고정값이 들어가, 그 모델이 설치·등록돼
# 있지 않으면 실행 시 404가 났다. 이제 플랫폼 기본 LLM → 레지스트리 활성 모델 순으로
# 고르고, 레지스트리에 그 provider 모델이 하나도 없을 때만 고정값으로 떨어진다.
# `llm.resolve_provider_and_model()`은 DB 연결 없이 불리는 곳이 많아 캐시로 둔다.
_ACTIVE_MODELS: dict[str, list[str]] = {}
_PLATFORM_DEFAULT: dict[str, str] = {}
_AUXILIARY: dict[str, str] = {}  # 보조 작업 모델(`auxiliary_llm_config`, 2026-11-24 P0-2)
_FALLBACK: dict[str, str] = {}  # 백업 모델(`fallback_llm_config`, 2026-11-29 Phase C)
# 모델명 → admin이 등록한 컨텍스트 한도(토큰). 임베딩 글자수 한도 계산에 쓴다
# (`vectorstore.max_embed_chars`, 하드코딩 점검 3번).
_CONTEXT_WINDOWS: dict[str, int] = {}


def refresh(conn: sqlite3.Connection) -> None:
    """레지스트리·플랫폼 기본 LLM을 캐시로 다시 읽는다(기동 시, 레지스트리 변경 시)."""
    _CACHE.clear()
    _ACTIVE_MODELS.clear()
    _PLATFORM_DEFAULT.clear()
    _AUXILIARY.clear()
    _FALLBACK.clear()
    _CONTEXT_WINDOWS.clear()
    try:
        rows = conn.execute(
            "SELECT provider, name, sampling_options, is_active, optimization_tiers, "
            "context_window FROM model_registry"
        ).fetchall()
    except sqlite3.OperationalError:  # 컬럼이 생기기 전(마이그레이션 도중)
        return
    ranked: list[tuple[int, str, str]] = []
    for provider, name, raw, is_active, tiers_raw, context_window in rows:
        options = json.loads(raw or "{}")
        if options:
            _CACHE[(provider, name)] = options
        if context_window:
            _CONTEXT_WINDOWS[name] = int(context_window)
        if is_active:
            # "표준" tier에 매핑된 모델을 먼저(일반 업무 기본값으로 가장 알맞다).
            ranked.append((0 if "standard" in json.loads(tiers_raw or "[]") else 1, name, provider))
    for _, name, provider in sorted(ranked):
        _ACTIVE_MODELS.setdefault(provider, []).append(name)
    # 모델별 동시 실행 상한(2026-11-27, 개선 계획 3-1 — `llm_gate`)
    from hair_platform import llm_gate

    try:
        limits = {(p, n): int(v) for p, n, v in conn.execute(
            "SELECT provider, name, max_concurrent FROM model_registry WHERE max_concurrent IS NOT NULL")}
    except sqlite3.OperationalError:  # 열이 생기기 전
        limits = {}
    llm_gate.set_limits(limits)
    try:
        row = conn.execute(
            "SELECT provider, model FROM platform_llm_config WHERE id = 1"
        ).fetchone()
    except sqlite3.OperationalError:
        row = None
    if row is not None and row[0] and row[1]:
        _PLATFORM_DEFAULT.update(provider=row[0], model=row[1])
    try:
        aux = conn.execute("SELECT provider, model FROM auxiliary_llm_config WHERE id = 1").fetchone()
    except sqlite3.OperationalError:
        aux = None
    # 레지스트리에서 비활성화·삭제된 모델이면 쓰지 않는다(본 작업 모델로 돌아간다).
    if aux is not None and aux[0] and aux[1] and aux[1] in _ACTIVE_MODELS.get(aux[0], []):
        _AUXILIARY.update(provider=aux[0], model=aux[1])
    try:
        fb = conn.execute("SELECT provider, model FROM fallback_llm_config WHERE id = 1").fetchone()
    except sqlite3.OperationalError:
        fb = None
    if fb is not None and fb[0] and fb[1] and fb[1] in _ACTIVE_MODELS.get(fb[0], []):  # 비활성화된 모델이면 쓰지 않는다
        _FALLBACK.update(provider=fb[0], model=fb[1])


def fallback_model() -> tuple[str, str] | None:
    """admin이 정한 백업 모델(접속 실패·서버 오류 때 한 번 다시 부를 모델) — 없으면 None."""
    if _FALLBACK.get("provider") and _FALLBACK.get("model"):
        return _FALLBACK["provider"], _FALLBACK["model"]
    return None


def auxiliary_model() -> tuple[str, str] | None:
    """admin이 정한 보조 작업 모델(언어·수치 교정용) — 없으면 None(본 작업 모델을 그대로 쓴다)."""
    if _AUXILIARY.get("provider") and _AUXILIARY.get("model"):
        return _AUXILIARY["provider"], _AUXILIARY["model"]
    return None


def platform_default() -> tuple[str, str] | None:
    """admin이 정한 플랫폼 기본 LLM(provider, model) — 없으면 None."""
    if _PLATFORM_DEFAULT.get("provider") and _PLATFORM_DEFAULT.get("model"):
        return _PLATFORM_DEFAULT["provider"], _PLATFORM_DEFAULT["model"]
    return None


def first_active_model() -> tuple[str, str] | None:
    """레지스트리 활성 모델 중 첫 번째('표준' tier 매핑 우선) — 없으면 None."""
    for provider, models in _ACTIVE_MODELS.items():
        if models:
            return provider, models[0]
    return None


def context_window_for(model: str) -> int | None:
    """admin이 모델 목록에 등록한 컨텍스트 한도(토큰). 없으면 None."""
    return _CONTEXT_WINDOWS.get(model)


def default_model_for(provider: str) -> str | None:
    """모델명이 비었을 때의 기본 모델 — 플랫폼 기본 LLM(같은 provider일 때) →
    레지스트리 활성 모델. 둘 다 없으면 None(호출부가 마지막 고정값으로 폴백)."""
    if _PLATFORM_DEFAULT.get("provider") == provider:
        return _PLATFORM_DEFAULT["model"]
    models = _ACTIVE_MODELS.get(provider)
    return models[0] if models else None


def set_cached(provider: str, name: str, options: dict) -> None:
    if options:
        _CACHE[(provider, name)] = dict(options)
    else:
        _CACHE.pop((provider, name), None)


def _registered(provider: str, model: str) -> dict:
    """그 provider가 받는 키만 남긴 레지스트리 값(없으면 빈 dict)."""
    options = _CACHE.get((provider, model)) or {}
    return {k: v for k, v in options.items() if k in _PROVIDER_KEYS.get(provider, ())}


def max_output_tokens(provider: str, model: str) -> int | None:
    """이 모델 호출의 출력 한도 — 레지스트리 값 > provider 기본값(Ollama만) > None."""
    registered = _registered(provider, model).get("max_output_tokens")
    if registered is not None:
        return int(registered)
    if provider == "ollama":
        env = os.environ.get("HAIR_OLLAMA_MAX_OUTPUT_TOKENS")
        if env and env.strip().lstrip("-").isdigit():
            value = int(env)
            return value if value > 0 else None  # 0·음수 = 한도 없음(예전 동작)
        return DEFAULT_OLLAMA_MAX_OUTPUT_TOKENS
    return None


_PS_CACHE: dict[str, tuple[float, int | None]] = {}
_PS_TTL_SECONDS = 60.0


def ollama_running_context(model: str) -> int | None:
    """Ollama가 이 모델을 지금 띄워 둔 컨텍스트 창(`/api/ps`의 `context_length`). 모델이 안 떠 있거나 Ollama에 닿지
    않으면 None. 60초 동안 기억한다.

    등록값이 없을 때만 쓴다(`ollama_effective_context`) — 그때 플랫폼은 `num_ctx`를 보내지 않아 Ollama 기본값
    (`OLLAMA_CONTEXT_LENGTH`, 이 PC 32,768)으로 돈다. 실측(2026-12-02): 등록값을 `num_ctx`로 보내면 Ollama는 서버 기본값과
    달라도 그 크기로 다시 띄운다(65,536 요청 → 6.4초 만에 65,536으로 적재) — 그래서 등록값이 있으면 그 값이 실제 창이다."""
    import time

    now = time.monotonic()
    hit = _PS_CACHE.get(model)
    if hit and now - hit[0] < _PS_TTL_SECONDS:
        return hit[1]
    value: int | None = None
    try:
        import httpx

        base_url = os.environ.get("OLLAMA_BASE_URL", "http://localhost:11434")
        for m in httpx.get(f"{base_url}/api/ps", timeout=1.0).json().get("models", []):
            if m.get("name") == model or m.get("model") == model:
                value = int(m["context_length"]) if m.get("context_length") else None
                break
    except Exception as exc:  # noqa: BLE001 — 모르면 등록값을 쓴다
        from hair_platform import diagnostics

        diagnostics.swallowed("model_options.ollama_running_context", exc)
    _PS_CACHE[model] = (now, value)
    return value


def ollama_effective_context(model: str) -> int | None:
    """예산 계산에 쓸 창 — 등록값이 있으면 그 값(요청마다 `num_ctx`로 보내 Ollama가 그 크기로 띄운다), 없으면 지금 떠 있는
    창(`num_ctx`를 안 보내 Ollama 기본값으로 돈다). 둘 다 모르면 None."""
    return context_window_for(model) or ollama_running_context(model)


def ollama_context_length(provider: str, model: str) -> int | None:
    """Ollama 컨텍스트 창(`num_ctx`) — admin이 모델 목록에 적은 컨텍스트 한도(2026-11-22,
    컨텍스트 창 A안). 예전엔 이 값을 프롬프트 자르기에만 쓰고 Ollama에는 보내지 않아, Ollama가
    자기 기본값(이 환경 32,768)으로 돌았다 — 모델은 262,144까지 지원하는데 릴레이 마지막 Agent가
    앞 산출물 + 사고로 창을 다 채워 덱이 잘렸다(사업/기획 실측). 등록값이 없으면 보내지 않는다."""
    if provider != "ollama":
        return None
    return context_window_for(model)


def for_model(provider: str, model: str) -> dict:
    """모델 옵션(직접 호출) — 샘플링 값 + 출력 한도(provider의 인자 이름, 예: Ollama `num_predict`) + Ollama `num_ctx`.
    예전엔 CrewAI(litellm)용 `max_tokens`를 냈는데, Ollama에 직접 보내는 언어 점검(`language_qa`)에선 무시되는 이름이었다."""
    options = {k: v for k, v in _registered(provider, model).items() if k != "max_output_tokens"}
    cap = max_output_tokens(provider, model)
    if cap is not None:
        options[_OUTPUT_CAP_ARG.get(provider, "max_tokens")] = cap
    num_ctx = ollama_context_length(provider, model)
    if num_ctx:
        options["num_ctx"] = num_ctx
    return options


# provider별 temperature 허용 상한 — Anthropic Messages API는 0~1만 받는다(초과 시
# 400). 에이전트 튜닝 UI는 0~2를 허용하므로(OpenAI·Ollama 기준) 여기서 맞춘다.
_TEMPERATURE_MAX = {"anthropic": 1.0, "openai": 2.0, "ollama": 2.0}

# temperature를 받지 않는 모델(2026-12-06 평가 실측 — OpenAI `gpt-6-luna`가 "Unsupported value: 'temperature'"로
# 모든 호출을 400으로 거절해, 튜닝에 temperature가 있는 Agent(품질 관리자)가 한 번도 실행되지 못했다). 거절을 한 번
# 받으면 그 모델은 이 프로세스가 끝날 때까지 temperature를 빼고 보낸다(`llm`이 같은 호출을 한 번 다시 보낸다).
_NO_TEMPERATURE: set[tuple[str, str]] = set()


def rejects_temperature(exc: BaseException) -> bool:
    """이 오류가 "temperature를 지원하지 않음" 거절인지."""
    text = str(exc).lower()
    return "temperature" in text and any(w in text for w in ("unsupported", "not supported", "does not support"))


def disable_temperature(provider: str, model: str) -> bool:
    """이 모델에 temperature를 더는 보내지 않는다. 이미 꺼져 있었으면 False(다시 보내도 소용없음)."""
    key = (provider or "", model or "")
    if key in _NO_TEMPERATURE:
        return False
    _NO_TEMPERATURE.add(key)
    return True


# 생각(thinking) 자체를 지원하지 않는 Ollama 모델(실측 2027-01-02 — 기본 에이전트 "프레젠테이션 자료 작성자"의
# `tuning_config.reasoning=true`가 `exaone3.5:7.8b`를 만나면 "does not support thinking"으로 매번 실패·중단했다,
# 빈 답이 아니라 요청 자체가 거절돼 `_retry_empty_without_thinking`이 못 잡는다). temperature와 같은 방식 —
# 한 번 거절당하면 이 프로세스가 끝날 때까지 그 모델에는 `think` 필드 자체를 아예 보내지 않는다(`true`→`false`로
# 바꿔 다시 보내는 게 아니라 필드를 완전히 뺀다 — 생각 능력이 아예 없는 모델은 `think:false`조차 거절할 수 있어서).
_NO_THINKING: set[tuple[str, str]] = set()


def rejects_thinking(exc: BaseException) -> bool:
    """이 오류가 "생각(thinking)을 지원하지 않음" 거절인지."""
    text = str(exc).lower()
    return "think" in text and any(w in text for w in ("unsupported", "not supported", "does not support"))


def disable_thinking(provider: str, model: str) -> bool:
    """이 모델에 `think` 필드를 더는 보내지 않는다. 이미 꺼져 있었으면 False(다시 보내도 소용없음)."""
    key = (provider or "", model or "")
    if key in _NO_THINKING:
        return False
    _NO_THINKING.add(key)
    return True


def thinking_disabled(provider: str, model: str) -> bool:
    return (provider or "", model or "") in _NO_THINKING


def request_options(provider: str, model: str, temperature: float | None = None,
                    max_output_tokens: int | None = None) -> dict:
    """실제 호출에 실을 생성 옵션 — 모델 목록 값(모델 공통) 위에 에이전트
    튜닝 값(에이전트별, 현재 temperature)을 덮는다. 우선순위: 에이전트 > 모델 >
    provider 기본값(아무것도 안 보냄)."""
    options = {k: v for k, v in _registered(provider, model).items() if k != "max_output_tokens"}
    cap = _model_output_cap(provider, model)
    # 호출별 상한(2026-11-25) — JSON 한 줄짜리 채점 호출(요구사항 추적성 등)은 모델 한도(Ollama 32,768)까지
    # 생성할 이유가 없다. 실측: 계약서 파이프라인에서 이 채점 1회가 32,768토큰 반복 생성으로 19분 걸리고
    # JSON 파싱도 실패(not_measured). 모델 한도보다 작을 때만 줄인다.
    if max_output_tokens is not None and max_output_tokens > 0:
        cap = min(cap, max_output_tokens) if cap is not None else max_output_tokens
    if cap is not None and provider in _OUTPUT_CAP_ARG:
        options[_OUTPUT_CAP_ARG[provider]] = cap
    num_ctx = ollama_context_length(provider, model)
    if num_ctx:
        options["num_ctx"] = num_ctx
    if (provider or "", model or "") in _NO_TEMPERATURE:
        options.pop("temperature", None)  # 모델 목록 값에 있어도 뺀다
    elif temperature is not None:
        options["temperature"] = max(0.0, min(float(temperature), _TEMPERATURE_MAX.get(provider, 2.0)))
    return options


# request_options()의 `max_output_tokens` 인자가 같은 이름의 모듈 함수를 가리므로 별칭으로 부른다.
_model_output_cap = max_output_tokens
