"""LLM 토큰 사용량 기록 — 하드코딩·스텁 점검(2026-11-22) 3순위.

예전에는 토큰 수를 CrewAI 실행 결과(`crew_runs.token_usage`)에만 남겼고 어느 모델인지도
기록하지 않았다. 직접 호출 경로(`llm.py` — 대화·단일 Agent 실행·판정 LLM 등)는 아예 남기지
않았다. 비용은 사람이 입력한 `cost_estimate × 배정 건수` 추정치뿐이었다.

여기서는 모든 호출의 실제 사용량을 provider·모델별로 남긴다.
- 직접 호출: `llm.py`의 provider별 호출이 응답의 usage(Anthropic `usage.input_tokens/
  output_tokens`, OpenAI `usage.prompt_tokens/completion_tokens`, Ollama `prompt_eval_count/
  eval_count`)를 `record()`로 넘긴다.
(예전 CrewAI·LiteLLM 경로의 성공 콜백은 2026-12-02 실행 엔진 단일화로 없앴다 — 모든 호출이 위 직접 호출이다.)

`llm.py`는 DB 연결 없이 불리므로, 앱 기동 때 `configure(conn)`으로 저장할 연결을 넘긴다.
설정되지 않았으면(CLI·테스트 등) 아무것도 하지 않는다. 기록 실패가 LLM 호출을 깨뜨리면 안 되므로
모든 기록은 예외를 삼킨다.

금액은 지어내지 않는다 — 모델 목록에 admin이 입력한 단가(100만 토큰당 입력/출력)가 있는
모델만 금액을 계산하고, 없으면 토큰 수만 보여 준다(`report`).
"""

from __future__ import annotations

import contextlib
import contextvars
import datetime as _dt
import functools
import inspect
import sqlite3
from typing import Any
from hair_platform import diagnostics  # 삼킨 오류 기록(2026-12-02)
from hair_platform import run_context

_LOCK = run_context.LOCK  # 공유 상태는 `run_context`(2026-12-02 순환 제거) — 같은 객체
_CONN: sqlite3.Connection | None = None

# 업무 맥락(2026-11-23, "P2 진행해줘" — P2-11 업무별 효율·비용). 지금까지는 provider·모델별 합계뿐이라
# "어느 업무·Agent·파이프라인에 얼마가 들었나"를 알 수 없었다. 작업 실행기가 `with_scope`(또는
# `scope`)로 맥락을 정하면 그 안의 모든 호출 기록에 붙는다(바깥 맥락과 합쳐진다).
SCOPE_KEYS = ("task_id", "agent_id", "pipeline_run_id", "conversation_id")
# 실행 추적(2026-11-29) — 파이프라인 단계·시도와 호출 시간. 예전 행·단계 밖 호출은 NULL.
_TRACE_KEYS = ("stage_id", "stage_attempt", "duration_ms")
# 백업 모델(2026-11-29, Phase C) — `fallback()` 문맥 안의 호출 기록에 "원래 모델 — 실패 이유"를 남긴다.
_FALLBACK_NOTE: contextvars.ContextVar[str | None] = contextvars.ContextVar("llm_usage_fallback", default=None)


_POLICY_NOTE: contextvars.ContextVar[str | None] = contextvars.ContextVar("llm_usage_policy", default=None)


def current_policy() -> str | None:
    return _POLICY_NOTE.get()


@contextlib.contextmanager
def policy(note: str | None):
    """로컬 전용 자료 때문에 모델을 바꾼 호출(2026-11-29, `data_policy.enforce`) — 기록에 사유를 남긴다."""
    token = _POLICY_NOTE.set(note[:300] if note else None)
    try:
        yield
    finally:
        _POLICY_NOTE.reset(token)


# 마지막 호출이 길이 제한으로 끊겼나(2026-12-10) — 끊긴 글은 이어 쓰게 하고(`agent_runtime`), 기록에도 남긴다.
_CUT: contextvars.ContextVar[bool] = contextvars.ContextVar("llm_usage_cut", default=False)
_CUT_REASONS = ("length", "max_tokens")


def last_call_cut() -> bool:
    """이 문맥의 마지막 호출이 출력·컨텍스트 한도에 걸려 끝났나."""
    return _CUT.get()


@contextlib.contextmanager
def fallback(note: str):
    token = _FALLBACK_NOTE.set(note[:300])
    try:
        yield
    finally:
        _FALLBACK_NOTE.reset(token)
_SCOPE = run_context.SCOPE  # 읽기 전용(항상 복사해 새 dict로 set) — 같은 객체(`run_context`)


@contextlib.contextmanager
def scope(**values: Any):
    merged = {**_SCOPE.get(), **{k: v for k, v in values.items() if k in SCOPE_KEYS and v is not None}}
    token = _SCOPE.set(merged)
    try:
        yield
    finally:
        _SCOPE.reset(token)


def with_scope(**fields: Any):
    """작업 함수 데코레이터 — 값은 그 함수의 인자 이름(문자열)이거나, 묶인 인자 dict를 받는 함수.
    예: `@with_scope(task_id="task_id")`, `@with_scope(task_id=lambda a: ...)`. 맥락을 못 구해도
    실행은 그대로 한다."""

    def deco(fn):
        sig = inspect.signature(fn)

        @functools.wraps(fn)
        def wrapper(*args, **kwargs):
            values: dict[str, Any] = {}
            try:
                bound = sig.bind_partial(*args, **kwargs).arguments
                for key, how in fields.items():
                    values[key] = bound.get(how) if isinstance(how, str) else how(bound)
            except Exception as _exc:  # noqa: BLE001 — 맥락 계산 실패가 실행을 막으면 안 된다
                diagnostics.swallowed("llm_usage.with_scope.deco.wrapper", _exc)
            with scope(**values):
                return fn(*args, **kwargs)

        return wrapper

    return deco


def task_of_pipeline_run(bound: dict) -> int | None:
    row = bound["conn"].execute("SELECT task_id FROM pipeline_runs WHERE id = ?", (bound["run_id"],)).fetchone()
    return row[0] if row else None

SCHEMA = """
CREATE TABLE IF NOT EXISTS llm_usage (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    provider TEXT NOT NULL,
    model TEXT NOT NULL,
    prompt_tokens INTEGER NOT NULL DEFAULT 0,
    completion_tokens INTEGER NOT NULL DEFAULT 0,
    source TEXT NOT NULL DEFAULT 'direct'
);
CREATE INDEX IF NOT EXISTS idx_llm_usage_created_at ON llm_usage(created_at);
"""


def configure(conn: sqlite3.Connection | None) -> None:
    """사용량을 저장할 연결을 정한다(None이면 기록 끔)."""
    global _CONN
    with _LOCK:
        _CONN = conn
        run_context.set_conn(conn)  # 도구 감사·데이터 정책도 같은 연결(2026-12-02)


# 평가 중 실제 호출 기록(2026-11-25, P1-10) — `track_calls()` 블록 안의 모든 LLM 호출(provider, model)을 모은다.
# 평가 기준을 "이번 실행이 실제로 쓴 모델" 기준으로 고르는 데 쓴다(`agent_evaluation.run_and_score*`).
_CALLS: contextvars.ContextVar[list | None] = contextvars.ContextVar("llm_usage_calls", default=None)


@contextlib.contextmanager
def track_calls():
    calls: list[tuple[str, str]] = []
    token = _CALLS.set(calls)
    try:
        yield calls
    finally:
        _CALLS.reset(token)


def current_pipeline_run_id() -> int | None:
    return _SCOPE.get().get("pipeline_run_id")


def _masked() -> int | None:
    from hair_platform import data_policy

    return data_policy.masked_so_far()


def elapsed_ms(started: float | None) -> int | None:
    import time

    return None if started is None else max(0, round((time.monotonic() - started) * 1000))


def _stage() -> dict:
    """지금 단계·시도(파이프라인 단계 실행 중일 때 — `tool_audit.stage`가 세운다). 실행 추적(2026-11-29)."""
    return dict(run_context.STAGE.get() or {})


def record(provider: str, model: str, prompt_tokens: Any, completion_tokens: Any, source: str = "direct",
           duration_ms: int | None = None, stop_reason: str | None = None) -> None:
    _CUT.set(stop_reason in _CUT_REASONS)
    tracked = _CALLS.get()
    if tracked is not None and provider:
        tracked.append((provider, model))
    conn = _CONN
    if conn is None or not provider or not model:
        return
    try:
        p = int(prompt_tokens or 0)
        c = int(completion_tokens or 0)
        if p == 0 and c == 0:
            return
        ctx = _SCOPE.get()
        from hair_platform import knowledge_access  # 요청자(2026-11-25, P2-14 — 사용자별 AI 비용 한도)

        user_id = knowledge_access.current_viewer()
        st = _stage()
        note = _FALLBACK_NOTE.get()
        values = {"provider": provider, "model": model, "prompt_tokens": p, "completion_tokens": c, "source": source,
                  **{k: ctx.get(k) for k in SCOPE_KEYS}, "user_id": user_id,
                  # 단계·시도·걸린 시간(2026-11-29, 실행 추적 — 어느 단계·시도가 시간과 토큰을 썼나)
                  "stage_id": st.get("stage_id"), "stage_attempt": st.get("attempt"), "duration_ms": duration_ms,
                  # 백업 모델로 다시 부른 호출이면 원래 모델과 실패 이유(2026-11-29, Phase C)
                  "fallback_from": note,
                  # 로컬 전용 자료로 모델을 바꾼 사유·클라우드로 보내기 전에 가린 개인정보 수(2026-11-29, `data_policy`)
                  "policy_note": _POLICY_NOTE.get(), "masked": _masked(),
                  "stop_reason": stop_reason}  # 왜 끝났나 — "length"면 길이 제한에 걸려 끊김(2026-12-10)
        with _LOCK:
            # 예전 스키마(마이그레이션 전 — 추적 열·user_id 열이 없음)면 있는 열만 쓴다.
            policy_cols = ("policy_note", "masked")
            cut_cols = ("stop_reason",)
            policy_cols = (*cut_cols, *policy_cols)
            for drop in ((), cut_cols, policy_cols, (*policy_cols, "fallback_from"), (*policy_cols, "fallback_from", *_TRACE_KEYS),
                         (*policy_cols, "fallback_from", *_TRACE_KEYS, "user_id")):
                cols = [k for k in values if k not in drop]
                try:
                    conn.execute(f"INSERT INTO llm_usage ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",  # noqa: S608 — 열 이름은 내부 고정
                                 tuple(values[k] for k in cols))
                    break
                except sqlite3.OperationalError:
                    if drop and drop[-1] == "user_id":
                        raise
            conn.commit()
    except Exception as _exc:  # noqa: BLE001 — 기록 실패가 LLM 호출을 깨뜨리지 않게
        diagnostics.swallowed("llm_usage.record", _exc)


# 호출별 측정값 수집(2026-11-27, 성능 테스트 정교화 — `model_benchmark.py`). 이 문맥 안의 직접 호출마다 토큰 수와
# (Ollama는) 로드·입력 처리·생성 시간과 생각 글자 수를 목록에 남긴다. 문맥 밖에서는 아무것도 하지 않는다.
_MEASURE: contextvars.ContextVar[list | None] = contextvars.ContextVar("llm_usage_measure", default=None)


@contextlib.contextmanager
def measure():
    items: list[dict] = []
    token = _MEASURE.set(items)
    try:
        yield items
    finally:
        _MEASURE.reset(token)


def _measured(item: dict) -> None:
    items = _MEASURE.get()
    if items is not None:
        items.append(item)


def record_anthropic(model: str, resp: Any, started: float | None = None) -> None:
    usage = getattr(resp, "usage", None)
    _measured({"input_tokens": getattr(usage, "input_tokens", None), "output_tokens": getattr(usage, "output_tokens", None)})
    record("anthropic", model, getattr(usage, "input_tokens", 0), getattr(usage, "output_tokens", 0), duration_ms=elapsed_ms(started),
           stop_reason=getattr(resp, "stop_reason", None))


def _openai_stop(resp: Any) -> str | None:
    choices = getattr(resp, "choices", None) or []
    reason = getattr(choices[0], "finish_reason", None) if choices else None
    return reason if isinstance(reason, str) else None


def record_openai(model: str, resp: Any, started: float | None = None) -> None:
    usage = getattr(resp, "usage", None)
    _measured({"input_tokens": getattr(usage, "prompt_tokens", None), "output_tokens": getattr(usage, "completion_tokens", None)})
    record("openai", model, getattr(usage, "prompt_tokens", 0), getattr(usage, "completion_tokens", 0), duration_ms=elapsed_ms(started),
           stop_reason=_openai_stop(resp))


def record_ollama(model: str, data: Any) -> None:
    if isinstance(data, dict):
        ns = 1e9
        message = data.get("message") or {}
        _measured({
            "input_tokens": data.get("prompt_eval_count"), "output_tokens": data.get("eval_count"),
            "load_s": (data.get("load_duration") or 0) / ns, "prompt_s": (data.get("prompt_eval_duration") or 0) / ns,
            "eval_s": (data.get("eval_duration") or 0) / ns,
            "thinking_chars": len(message.get("thinking") or "") if isinstance(message, dict) else 0,
        })
        total = data.get("total_duration")  # 나노초 — Ollama가 직접 잰 호출 시간
        record("ollama", model, data.get("prompt_eval_count"), data.get("eval_count"),
               duration_ms=round(total / 1e6) if isinstance(total, (int, float)) else None,
               stop_reason=data.get("done_reason") if isinstance(data.get("done_reason"), str) else None)




def report(conn: sqlite3.Connection, days: int | None = 30) -> dict:
    """provider·모델별 사용량과(단가가 있으면) 금액. 단가는 `model_registry`의
    `price_input_per_1m`/`price_output_per_1m`(admin 입력) — 없는 모델은 `cost=None`."""
    where = "WHERE u.created_at >= datetime('now', ?)" if days else ""
    params: tuple = (f"-{int(days)} days",) if days else ()
    rows = conn.execute(
        "SELECT u.provider, u.model, COUNT(*) AS calls, SUM(u.prompt_tokens) AS prompt_tokens, "
        "SUM(u.completion_tokens) AS completion_tokens, m.price_input_per_1m, m.price_output_per_1m "
        "FROM llm_usage u LEFT JOIN model_registry m ON m.provider = u.provider AND m.name = u.model "
        f"{where} GROUP BY u.provider, u.model ORDER BY prompt_tokens + completion_tokens DESC",
        params,
    ).fetchall()
    models = []
    total_cost = 0.0
    unpriced = 0
    for r in rows:
        priced = r["price_input_per_1m"] is not None and r["price_output_per_1m"] is not None
        cost = (
            r["prompt_tokens"] / 1_000_000 * r["price_input_per_1m"]
            + r["completion_tokens"] / 1_000_000 * r["price_output_per_1m"]
            if priced
            else None
        )
        if cost is None:
            unpriced += 1
        else:
            total_cost += cost
        models.append(
            {
                "provider": r["provider"],
                "model": r["model"],
                "calls": r["calls"],
                "prompt_tokens": r["prompt_tokens"],
                "completion_tokens": r["completion_tokens"],
                "cost": cost,
            }
        )
    _attach_cost_per_task(conn, models, days)
    return {"days": days, "models": models, "total_cost": total_cost, "unpriced_models": unpriced}


_ANOMALY_LOOKBACK_DAYS = 7  # "평소"의 기준 — 그 전 이 일수만큼의 평균
_ANOMALY_RATIO = 1.5  # 그 평균의 이 배를 넘으면 이상 표시(2026-12-27, 관제 개선 — 임의 기준, 근거 수치 아님)


def daily_report(conn: sqlite3.Connection, days: int | None = 30) -> dict:
    """하루 단위 토큰·금액 추이(2026-12-27, 통합 관제 화면 — `report()`는 `days` 전체를 한 번에 합쳐
    "최근 N일 얼마나 썼나"는 보여줘도 "어느 날 늘었나"는 못 보여줬다). 날짜는 SQLite `date(created_at)`
    — 이 저장소의 다른 시계열(`process_metrics` 등)과 같이 UTC 그대로 비교하고 타임존 변환은 하지 않는다.
    하루에 단가 있는 모델과 없는 모델 호출이 섞이면 `report()`와 같은 원칙으로 단가 있는 것만 금액에
    더하고 `cost_partial`로 표시한다(지어내지 않는다). 호출이 없는 날은 행 자체가 없다 — 그래프 쪽에서
    빈 날을 0으로 채운다.

    지연시간(2026-12-27, 관제 개선 — `duration_ms`는 `record()`가 이미 남기고 있었는데 어느 리포트도
    안 썼다)은 `duration_ms`가 있는 호출만 평균 내고(옛 스키마 행은 NULL — `AVG`가 알아서 무시), 표본이
    하나도 없는 날은 `avg_latency_ms`를 `None`으로 둔다(0으로 지어내지 않는다).

    이상 탐지(2026-12-27, 관제 개선 — 토큰 추이 그래프가 막대만 보여주고 "어제보다 비정상적으로 늘었다"는
    사람이 눈으로 봐야 알았다)는 그 날 토큰 합계가 "그 전 `_ANOMALY_LOOKBACK_DAYS`일(오늘 제외) 평균"의
    `_ANOMALY_RATIO`배를 넘으면 `anomaly: True`. 평균은 호출이 없던 날도 0으로 셈에 넣는다(조용한 날을
    빼면 평균이 실제보다 높아져 진짜 급증을 놓친다). 그 7일 전체가 실제 데이터 범위보다 앞서면(= 그만큼
    과거 기록이 없으면) 기준 자체가 없는 것이므로 `anomaly: False`로 두고 지어내지 않는다."""
    lookback = (int(days) + _ANOMALY_LOOKBACK_DAYS) if days else None
    where = "WHERE u.created_at >= datetime('now', ?)" if lookback else ""
    params: tuple = (f"-{lookback} days",) if lookback else ()
    rows = conn.execute(
        "SELECT date(u.created_at) AS day, SUM(u.prompt_tokens) AS prompt_tokens, "
        "SUM(u.completion_tokens) AS completion_tokens, "
        "SUM(CASE WHEN m.price_input_per_1m IS NOT NULL AND m.price_output_per_1m IS NOT NULL THEN "
        "u.prompt_tokens / 1000000.0 * m.price_input_per_1m + u.completion_tokens / 1000000.0 * m.price_output_per_1m "
        "ELSE 0 END) AS cost, "
        "SUM(CASE WHEN m.price_input_per_1m IS NULL OR m.price_output_per_1m IS NULL THEN 1 ELSE 0 END) AS unpriced_calls, "
        "AVG(u.duration_ms) AS avg_latency_ms "
        "FROM llm_usage u LEFT JOIN model_registry m ON m.provider = u.provider AND m.name = u.model "
        f"{where} GROUP BY day ORDER BY day",
        params,
    ).fetchall()
    all_daily = [
        {
            "day": r["day"],
            "prompt_tokens": r["prompt_tokens"] or 0,
            "completion_tokens": r["completion_tokens"] or 0,
            "cost": round(r["cost"], 4),
            "cost_partial": bool(r["unpriced_calls"]),
            "avg_latency_ms": round(r["avg_latency_ms"]) if r["avg_latency_ms"] is not None else None,
        }
        for r in rows
    ]
    totals_by_day = {d["day"]: d["prompt_tokens"] + d["completion_tokens"] for d in all_daily}
    # 기준선 바닥 — 실제로 조회한 범위(`lookback`)와 실제 기록이 시작된 날 중 더 늦은 쪽(둘 다 "데이터가 없던" 기간이라
    # 0으로 지어낼 수 없다). 전체 기간(`days=None`)이면 기록이 시작된 날이 곧 조회 범위의 시작이다.
    data_floor = (conn.execute("SELECT MIN(date(created_at)) FROM llm_usage").fetchone()[0]
                  if any(t for t in totals_by_day.values()) or totals_by_day else None)
    fetch_floor = conn.execute("SELECT date(datetime('now', ?))", (f"-{lookback} days",)).fetchone()[0] if lookback else None
    floor = max(fetch_floor, data_floor) if fetch_floor and data_floor else (fetch_floor or data_floor)
    cutoff = conn.execute("SELECT date(datetime('now', ?))", (f"-{int(days)} days",)).fetchone()[0] if days else None

    def _moving_avg(day: str) -> float | None:
        d = _dt.date.fromisoformat(day)
        baseline_start = (d - _dt.timedelta(days=_ANOMALY_LOOKBACK_DAYS)).isoformat()
        if floor is None or baseline_start < floor:
            return None
        window = [totals_by_day.get((d - _dt.timedelta(days=k)).isoformat(), 0) for k in range(1, _ANOMALY_LOOKBACK_DAYS + 1)]
        return sum(window) / _ANOMALY_LOOKBACK_DAYS

    daily = [d for d in all_daily if cutoff is None or d["day"] >= cutoff]
    for d in daily:
        avg = _moving_avg(d["day"])
        total = d["prompt_tokens"] + d["completion_tokens"]
        d["anomaly"] = bool(avg and total > avg * _ANOMALY_RATIO)
    # 지연시간 평균은 요청한 기간(`days`)만 — 위 `where`/`params`는 이상 탐지 기준선 때문에 넓힌 범위(`lookback`)라 그대로 쓰면 안 된다.
    overall_where = "WHERE created_at >= datetime('now', ?)" if days else ""
    overall_params: tuple = (f"-{int(days)} days",) if days else ()
    overall = conn.execute(f"SELECT AVG(duration_ms) AS avg_latency_ms FROM llm_usage {overall_where}", overall_params).fetchone()
    return {"days": days, "daily": daily,
            "avg_latency_ms": round(overall["avg_latency_ms"]) if overall["avg_latency_ms"] is not None else None}


def _attach_cost_per_task(conn: sqlite3.Connection, models: list[dict], days: int | None) -> None:
    """작업당 총비용(2026-12-17, 운영 표준 VAL-05) — 토큰 비용만 보면 싼 모델이 재작업·검토로 더 비쌀 수 있다.
    작업당 총비용 = 작업당 토큰 비용 × (1 + 재작업률) + 검토 시간 × 시급.
    - 작업 = 이 모델 호출이 기록된 업무(`task_id`) 수. 업무 맥락이 없는 호출(대화 등)은 토큰 비용에만 들어 있다.
    - 재작업률 = 이 모델을 쓰는 에이전트가 쓴 결과물 중 사람이 반려한 비율(결정된 것 기준).
    - 검토 시간 = 작업 한 건당 `process_metrics.REVIEW_MINUTES`분, 시급 = 프로세스 성과의 사람 1시간 비용(없으면 시간 항은 뺀다)."""
    from hair_platform import process_metrics

    hourly = process_metrics.hourly_cost(conn)
    where = "AND created_at >= datetime('now', ?)" if days else ""
    params: tuple = (f"-{int(days)} days",) if days else ()
    for m in models:
        try:
            tasks = conn.execute(f"SELECT COUNT(DISTINCT task_id) FROM llm_usage WHERE provider = ? AND model = ? AND task_id IS NOT NULL {where}",
                                 (m["provider"], m["model"], *params)).fetchone()[0]
        except sqlite3.OperationalError:
            tasks = 0
        decided = conn.execute(
            "SELECT d.status FROM deliverables d JOIN agent_pool a ON a.id = d.author_id WHERE d.author_type = 'agent' "
            "AND a.llm_provider = ? AND a.llm_model = ? AND d.status IN ('approved', 'rejected')"
            + (" AND d.created_at >= datetime('now', ?)" if days else ""), (m["provider"], m["model"], *params)).fetchall()
        rework = round(sum(1 for r in decided if r[0] == "rejected") / len(decided), 3) if decided else None
        token_per_task = (m["cost"] / tasks) if (m["cost"] is not None and tasks) else None
        review = process_metrics.REVIEW_MINUTES / 60 * hourly if hourly else 0.0
        m["tasks"] = tasks
        m["rework_rate"] = rework
        m["token_cost_per_task"] = round(token_per_task, 4) if token_per_task is not None else None
        m["total_cost_per_task"] = round(token_per_task * (1 + (rework or 0)) + review, 4) if token_per_task is not None else None


def ensure_scope_columns(conn: sqlite3.Connection) -> None:
    """업무 맥락 컬럼(2026-11-23, P2-11) — 예전 행은 NULL(맥락 없음)로 남는다."""
    existing = {r[1] for r in conn.execute("PRAGMA table_info(llm_usage)")}
    for column in (*SCOPE_KEYS, *_TRACE_KEYS):
        if column not in existing:
            conn.execute(f"ALTER TABLE llm_usage ADD COLUMN {column} INTEGER")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_llm_usage_task_id ON llm_usage(task_id)")
    if "fallback_from" not in existing:
        conn.execute("ALTER TABLE llm_usage ADD COLUMN fallback_from TEXT")
    if "policy_note" not in existing:
        conn.execute("ALTER TABLE llm_usage ADD COLUMN policy_note TEXT")
    if "masked" not in existing:
        conn.execute("ALTER TABLE llm_usage ADD COLUMN masked INTEGER")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_llm_usage_run ON llm_usage(pipeline_run_id, stage_id, stage_attempt)")


def _cost(row) -> float | None:
    if row["price_input_per_1m"] is None or row["price_output_per_1m"] is None:
        return None
    return (row["prompt_tokens"] / 1_000_000 * row["price_input_per_1m"]
            + row["completion_tokens"] / 1_000_000 * row["price_output_per_1m"])


def work_report(conn: sqlite3.Connection, days: int | None = 30, limit: int = 50) -> dict:
    """업무(할 일)별·Agent별 실제 사용량과 효율 지표(2026-11-23, P2-11).

    업무별: LLM 호출 수·토큰·금액(단가가 있는 모델만 — 하나라도 없으면 `cost_partial`), 파이프라인
    실행 수와 평균 소요 시간(분), 사람이 처리한 결재 수(이 업무의 결과물·파이프라인 단계 결재 중
    승인/반려된 것), 결과물 수. Agent별: 호출 수·토큰·금액. 맥락 없이 기록된 사용량(이 기능 이전
    기록, 맥락 밖 호출)은 `unattributed`로 따로 센다 — 지어서 나누지 않는다."""
    where = "WHERE u.created_at >= datetime('now', ?)" if days else "WHERE 1 = 1"
    params: tuple = (f"-{int(days)} days",) if days else ()
    base = (
        "SELECT u.task_id, u.agent_id, u.prompt_tokens, u.completion_tokens, m.price_input_per_1m, "
        "m.price_output_per_1m FROM llm_usage u LEFT JOIN model_registry m "
        f"ON m.provider = u.provider AND m.name = u.model {where}"
    )
    tasks: dict[int, dict] = {}
    agents: dict[int, dict] = {}
    unattributed = {"calls": 0, "tokens": 0}
    for r in conn.execute(base, params).fetchall():
        tokens = r["prompt_tokens"] + r["completion_tokens"]
        cost = _cost(r)
        if r["task_id"] is None and r["agent_id"] is None:
            unattributed["calls"] += 1
            unattributed["tokens"] += tokens
        for key, bucket in ((r["task_id"], tasks), (r["agent_id"], agents)):
            if key is None:
                continue
            b = bucket.setdefault(key, {"calls": 0, "tokens": 0, "cost": 0.0, "cost_partial": False})
            b["calls"] += 1
            b["tokens"] += tokens
            if cost is None:
                b["cost_partial"] = True
            else:
                b["cost"] += cost
    task_rows = []
    for task_id, b in sorted(tasks.items(), key=lambda kv: -kv[1]["tokens"])[:limit]:
        t = conn.execute(
            "SELECT t.role_name, b.raw_text FROM tasks t JOIN briefs b ON b.id = t.brief_id WHERE t.id = ?",
            (task_id,),
        ).fetchone()
        runs = conn.execute(
            "SELECT COUNT(*) AS n, AVG((julianday(finished_at) - julianday(created_at)) * 1440) AS minutes "
            "FROM pipeline_runs WHERE task_id = ? AND finished_at IS NOT NULL", (task_id,),
        ).fetchone()
        approvals = conn.execute(
            "SELECT COUNT(*) FROM approvals a WHERE a.status IN ('approved', 'rejected') AND ("
            "(a.subject_type = 'deliverable' AND a.subject_id IN (SELECT id FROM deliverables WHERE task_id = ?)) OR "
            "(a.subject_type = 'pipeline_run_stage' AND a.subject_id IN (SELECT prs.id FROM pipeline_run_stages prs "
            "JOIN pipeline_runs pr ON pr.id = prs.pipeline_run_id WHERE pr.task_id = ?)))",
            (task_id, task_id),
        ).fetchone()[0]
        deliverable_count = conn.execute("SELECT COUNT(*) FROM deliverables WHERE task_id = ?", (task_id,)).fetchone()[0]
        task_rows.append({
            "task_id": task_id,
            "role_name": t["role_name"] if t else None,
            "brief": (t["raw_text"] or "")[:80] if t else None,
            **b,
            "pipeline_runs": runs["n"],
            "avg_run_minutes": round(runs["minutes"], 1) if runs["minutes"] is not None else None,
            "human_decisions": approvals,
            "deliverables": deliverable_count,
        })
    agent_rows = []
    for agent_id, b in sorted(agents.items(), key=lambda kv: -kv[1]["tokens"])[:limit]:
        a = conn.execute("SELECT role_name, name FROM agent_pool WHERE id = ?", (agent_id,)).fetchone()
        agent_rows.append({"agent_id": agent_id, "name": (a["name"] or a["role_name"]) if a else None, **b})
    return {"days": days, "tasks": task_rows, "agents": agent_rows, "unattributed": unattributed}


# ------------------------------------------------------------------ 실행 추적(2026-11-29, AI Agent 관점 Phase B)
# 파이프라인 실행 한 건에서 어느 단계·시도가 모델을 몇 번 불렀고 토큰·시간을 얼마나 썼는지. 도구 호출은 `tool_calls`에
# 이미 단계·시도·시간이 있다 — 여기서 둘을 시간 순으로 합쳐 보여 준다.
TRACE_LIMIT = 500


def usage_by_stage_attempt(conn: sqlite3.Connection, run_id: int) -> dict[tuple[int, int], dict]:
    """(단계, 시도)별 모델 호출 수·토큰·시간 합계 — 진행 카드가 단계 줄마다 보여 준다(한 번의 묶음 조회)."""
    try:
        # 금액(2026-11-29, AI Agent 2차 Phase C) — 모델 목록 단가가 있는 호출만 더하고, 없는 호출 수를 따로 센다.
        rows = conn.execute(
            "SELECT u.stage_id, u.stage_attempt, COUNT(*) AS calls, SUM(u.prompt_tokens) AS prompt_tokens, "
            "SUM(u.completion_tokens) AS completion_tokens, SUM(u.duration_ms) AS duration_ms, "
            "SUM(CASE WHEN u.duration_ms IS NULL THEN 1 ELSE 0 END) AS untimed, "
            "SUM(CASE WHEN m.price_input_per_1m IS NOT NULL AND m.price_output_per_1m IS NOT NULL THEN "
            "u.prompt_tokens / 1000000.0 * m.price_input_per_1m + u.completion_tokens / 1000000.0 * m.price_output_per_1m END) AS cost, "
            "SUM(CASE WHEN m.price_input_per_1m IS NULL OR m.price_output_per_1m IS NULL THEN 1 ELSE 0 END) AS unpriced "
            "FROM llm_usage u LEFT JOIN model_registry m ON m.provider = u.provider AND m.name = u.model "
            "WHERE u.pipeline_run_id = ? AND u.stage_id IS NOT NULL GROUP BY u.stage_id, u.stage_attempt",
            (run_id,),
        ).fetchall()
    except sqlite3.OperationalError:  # 추적 열이 생기기 전
        return {}
    return {(r["stage_id"], r["stage_attempt"]): {k: r[k] for k in ("calls", "prompt_tokens", "completion_tokens",
                                                                    "duration_ms", "untimed", "cost", "unpriced")} for r in rows}


def run_trace(conn: sqlite3.Connection, run_id: int) -> dict:
    """실행 한 건의 모델·도구 호출을 시간 순으로(최대 `TRACE_LIMIT`건) + 단계 밖 호출(계획 검토·결재 도우미 등) 합계."""
    stages = {r["id"]: (r["seq_order"], r["name"]) for r in conn.execute(
        "SELECT ps.id, ps.seq_order, ps.name FROM pipeline_stages ps JOIN pipeline_runs pr "
        "ON pr.pipeline_template_id = ps.pipeline_template_id WHERE pr.id = ?", (run_id,))}
    events: list[dict] = []
    # 금액(2026-11-29, Phase C) — 모델 목록 단가(100만 토큰당). 단가가 없는 모델은 금액 없이 토큰만.
    try:
        prices = {(r[0], r[1]): (r[2], r[3]) for r in conn.execute(
            "SELECT provider, name, price_input_per_1m, price_output_per_1m FROM model_registry "
            "WHERE price_input_per_1m IS NOT NULL AND price_output_per_1m IS NOT NULL")}
    except sqlite3.OperationalError:
        prices = {}
    try:
        for r in conn.execute(
            "SELECT * FROM llm_usage WHERE pipeline_run_id = ? ORDER BY id LIMIT ?", (run_id, TRACE_LIMIT + 1)):
            price = prices.get((r["provider"], r["model"]))
            events.append({"kind": "model", "created_at": r["created_at"], "label": r["provider"] + "/" + r["model"],
                           "stage_id": r["stage_id"], "attempt": r["stage_attempt"], "duration_ms": r["duration_ms"],
                           "prompt_tokens": r["prompt_tokens"], "completion_tokens": r["completion_tokens"],
                           "via": "직접 호출",
                           "fallback_from": r["fallback_from"] if "fallback_from" in r.keys() else None,
                           "policy_note": r["policy_note"] if "policy_note" in r.keys() else None,
                           "masked": r["masked"] if "masked" in r.keys() else None,
                           "cost": (r["prompt_tokens"] / 1e6 * price[0] + r["completion_tokens"] / 1e6 * price[1]) if price else None,
                           "_order": (r["created_at"], 0, r["id"])})
    except sqlite3.OperationalError:
        pass
    for r in conn.execute(
        "SELECT id, created_at, tool_label, ok, duration_ms, stage_id, stage_attempt, external, blocked FROM tool_calls "
        "WHERE pipeline_run_id = ? ORDER BY id LIMIT ?", (run_id, TRACE_LIMIT + 1)):
        events.append({"kind": "tool", "created_at": r["created_at"], "label": r["tool_label"], "stage_id": r["stage_id"],
                       "attempt": r["stage_attempt"], "duration_ms": r["duration_ms"], "ok": bool(r["ok"]),
                       "external": bool(r["external"]), "blocked": bool(r["blocked"]), "_order": (r["created_at"], 1, r["id"])})
    # 기록 시각은 초 단위라 같은 초 안의 순서는 단계 순서·시도 → 모델 먼저(모델이 도구 호출을 정한다) → 기록 순으로 정한다.
    def _key(e: dict):
        created, kind, row_id = e.pop("_order")
        seq = stages.get(e["stage_id"], (10**9,))[0]
        return (created, seq, e["attempt"] or 0, kind, row_id)

    from hair_platform import data_policy  # 로컬 전용 자료(2026-11-29)

    for m in data_policy.run_marks(conn, run_id):
        events.append({"kind": "data", "created_at": m["created_at"], "label": m["source"], "stage_id": m["stage_id"],
                       "attempt": m["stage_attempt"], "duration_ms": None, "local_only": m["kind"],
                       "model_provider": m["model_provider"], "_order": (m["created_at"], 2, m["id"])})
    events.sort(key=_key)
    truncated = len(events) > TRACE_LIMIT
    events = events[:TRACE_LIMIT]
    for e in events:
        seq_name = stages.get(e["stage_id"])
        e["stage"] = f"{seq_name[0]}. {seq_name[1]}" if seq_name else None
    models = [e for e in events if e["kind"] == "model"]
    total = {"model_calls": len(models), "tool_calls": sum(1 for e in events if e["kind"] == "tool"),
             "prompt_tokens": sum(e["prompt_tokens"] or 0 for e in models),
             "completion_tokens": sum(e["completion_tokens"] or 0 for e in models),
             "model_ms": sum(e["duration_ms"] or 0 for e in models),
             "tool_ms": sum(e["duration_ms"] or 0 for e in events if e["kind"] == "tool"),
             "outside_stage_calls": sum(1 for e in models if e["stage_id"] is None),
             "fallback_calls": sum(1 for e in models if e.get("fallback_from")),
             "masked": sum(e.get("masked") or 0 for e in models),
             "cost": round(sum(e["cost"] for e in models if e.get("cost") is not None), 6),
             "unpriced_calls": sum(1 for e in models if e.get("cost") is None),
             "local_only_withheld": sum(1 for e in events if e.get("local_only") == "withheld"),
             "local_model_switches": sum(1 for e in models if e.get("policy_note"))}
    return {"events": events, "total": total, "truncated": truncated}
