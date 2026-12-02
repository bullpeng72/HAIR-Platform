"""실행 추적 내보내기 — OpenTelemetry(OTLP/HTTP)(2026-11-29, AI Agent 관점 2차 분석 Phase D).

자체 모니터링(Grafana Tempo·Jaeger·Honeycomb·Datadog 등 OTLP를 받는 곳)을 쓰는 조직이 Agent 실행을 거기서 보게 한다.
`HAIR_OTEL_ENDPOINT`(예: `http://collector:4318/v1/traces`)를 정했을 때만 켜진다 — 기본은 꺼짐.

- 끝난 파이프라인 실행(완료·실패·취소)을 한 번씩 트레이스 하나로 보낸다: 실행 → 단계·시도 → 모델·도구 호출 span.
  속성은 OpenTelemetry GenAI 관례(`gen_ai.system`·`gen_ai.request.model`·`gen_ai.usage.input_tokens`/`output_tokens`)와
  `hair.*`(단계·시도·금액·외부 데이터·막힘·로컬 전용 자료 기록). **요청·결과물 본문은 보내지 않는다**(자료 유출 방지).
- 다른 라이브러리의 OpenTelemetry 설정과 섞이지 않게 전역 TracerProvider를 건드리지 않고 이 모듈 전용 provider를 만든다.
- 웹 서버(또는 `hair worker`) 프로세스에서 1분마다 보낼 실행을 찾는다(`start_exporter`). 보낸 실행은 `otel_exports`에 남겨 다시
  보내지 않는다. 켠 직후 예전 실행이 한꺼번에 몰리지 않게 최근 1일 안에 끝난 실행만 보낸다.
- `HAIR_OTEL_HEADERS`: 수집기 인증 헤더(`이름=값`을 쉼표로, 예: `x-api-key=...`).
"""

from __future__ import annotations

import logging
import os
import sqlite3
import threading
from datetime import datetime, timezone
from typing import Any

log = logging.getLogger(__name__)
SERVICE_NAME = "hair-platform"
INTERVAL_SECONDS = 60
BATCH = 20

SCHEMA = """
CREATE TABLE IF NOT EXISTS otel_exports (
    run_id INTEGER PRIMARY KEY,
    exported_at TEXT NOT NULL DEFAULT (datetime('now')),
    spans INTEGER NOT NULL DEFAULT 0,
    error TEXT
);
"""

_started = False
_lock = threading.Lock()


def ensure_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA)


def endpoint() -> str:
    return (os.environ.get("HAIR_OTEL_ENDPOINT") or "").strip()


def enabled() -> bool:
    return bool(endpoint())


def _headers() -> dict[str, str]:
    out: dict[str, str] = {}
    for part in (os.environ.get("HAIR_OTEL_HEADERS") or "").split(","):
        if "=" in part:
            k, v = part.split("=", 1)
            if k.strip():
                out[k.strip()] = v.strip()
    return out


def _ns(ts: str | None) -> int | None:
    """SQLite `datetime('now')` 문자열(UTC) → 나노초."""
    if not ts:
        return None
    try:
        return int(datetime.strptime(ts, "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc).timestamp() * 1e9)
    except ValueError:
        return None


def pending_runs(conn: sqlite3.Connection, limit: int = BATCH) -> list[int]:
    try:
        return [r[0] for r in conn.execute(
            "SELECT r.id FROM pipeline_runs r LEFT JOIN otel_exports e ON e.run_id = r.id WHERE e.run_id IS NULL "
            "AND r.status IN ('completed', 'failed', 'cancelled') AND r.finished_at IS NOT NULL "
            "AND r.finished_at >= datetime('now', '-1 day') ORDER BY r.id LIMIT ?", (limit,))]
    except sqlite3.OperationalError:
        return []


def _provider(exporter: Any):
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import BatchSpanProcessor

    provider = TracerProvider(resource=Resource.create({"service.name": SERVICE_NAME}))
    # 실행 하나의 span을 모아 한 번에 보낸다(`force_flush` — span마다 요청을 보내지 않게).
    provider.add_span_processor(BatchSpanProcessor(exporter, max_export_batch_size=512, schedule_delay_millis=60_000))
    return provider


def _otlp_exporter():
    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter

    return OTLPSpanExporter(endpoint=endpoint(), headers=_headers(), timeout=10)


def build_run_spans(conn: sqlite3.Connection, run_id: int, provider: Any) -> int:
    """실행 하나를 span들로 만든다(끝낸 span은 provider의 처리기가 보낸다). 만든 span 수."""
    from opentelemetry import trace
    from opentelemetry.trace import Status, StatusCode

    from hair_platform import llm_usage

    run = conn.execute("SELECT r.*, t.name AS template_name FROM pipeline_runs r LEFT JOIN pipeline_templates t "
                       "ON t.id = r.pipeline_template_id WHERE r.id = ?", (run_id,)).fetchone()
    if run is None:
        return 0
    tracer = provider.get_tracer("hair_platform.pipeline")
    trace_data = llm_usage.run_trace(conn, run_id)
    run_start = _ns(run["created_at"]) or 0
    run_end = _ns(run["finished_at"]) or run_start
    tot = trace_data["total"]
    root = tracer.start_span(
        f"pipeline_run {run['template_name'] or run['pipeline_template_id']}", start_time=run_start,
        attributes={"hair.pipeline_run.id": run_id, "hair.pipeline_template.id": run["pipeline_template_id"],
                    "hair.task.id": run["task_id"] or 0, "hair.pipeline_run.status": run["status"],
                    "hair.engine": run["engine"] if "engine" in run.keys() else "",
                    "gen_ai.usage.input_tokens": tot["prompt_tokens"], "gen_ai.usage.output_tokens": tot["completion_tokens"],
                    "hair.cost": tot.get("cost") or 0.0, "hair.model_calls": tot["model_calls"],
                    "hair.tool_calls": tot["tool_calls"], "hair.local_only_withheld": tot.get("local_only_withheld", 0)})
    if run["status"] == "failed":
        root.set_status(Status(StatusCode.ERROR, "pipeline run failed"))
    count = 1
    root_ctx = trace.set_span_in_context(root)

    # 단계·시도 span
    cols = {r[1] for r in conn.execute("PRAGMA table_info(pipeline_run_stages)")}
    start_col = "COALESCE(prs.started_at, prs.created_at)" if "started_at" in cols else "prs.created_at"
    end_col = "prs.finished_at" if "finished_at" in cols else "prs.created_at"
    stage_ctx: dict[tuple[int, int], Any] = {}
    for s in conn.execute(
            f"SELECT prs.stage_id, prs.attempt, prs.status, prs.tcr, {start_col} AS started, {end_col} AS ended, "  # noqa: S608
            "ps.name, ps.seq_order FROM pipeline_run_stages prs JOIN pipeline_stages ps ON ps.id = prs.stage_id "
            "WHERE prs.pipeline_run_id = ? ORDER BY ps.seq_order, prs.attempt", (run_id,)):
        start = _ns(s["started"]) or run_start
        span = tracer.start_span(f"stage {s['seq_order']}. {s['name']}", context=root_ctx, start_time=start,
                                 attributes={"hair.stage.id": s["stage_id"], "hair.stage.attempt": s["attempt"],
                                             "hair.stage.status": s["status"], "hair.stage.tcr": s["tcr"] or 0.0})
        if s["status"] in ("failed_retrying", "escalated", "rejected"):
            span.set_status(Status(StatusCode.ERROR, s["status"]))
        stage_ctx[(s["stage_id"], s["attempt"])] = (span, max(start, _ns(s["ended"]) or start))
        count += 1

    # 모델·도구 호출·로컬 전용 자료 기록
    for e in trace_data["events"]:
        parent = stage_ctx.get((e.get("stage_id"), e.get("attempt")))
        ctx = trace.set_span_in_context(parent[0]) if parent else root_ctx
        end = _ns(e.get("created_at")) or run_start
        start = end - int((e.get("duration_ms") or 0) * 1e6)
        if e["kind"] == "data":
            target = parent[0] if parent else root
            target.add_event("hair.local_only", {"hair.local_only.kind": e.get("local_only") or "",
                                                 "hair.local_only.source": e.get("label") or ""}, timestamp=end)
            continue
        if e["kind"] == "model":
            provider_name, _, model = (e.get("label") or "").partition("/")
            attrs: dict[str, Any] = {"gen_ai.operation.name": "chat", "gen_ai.system": provider_name,
                                     "gen_ai.request.model": model, "gen_ai.usage.input_tokens": e.get("prompt_tokens") or 0,
                                     "gen_ai.usage.output_tokens": e.get("completion_tokens") or 0, "hair.via": e.get("via") or ""}
            if e.get("cost") is not None:
                attrs["hair.cost"] = e["cost"]
            if e.get("fallback_from"):
                attrs["hair.fallback_from"] = e["fallback_from"]
            if e.get("policy_note"):
                attrs["hair.policy_note"] = e["policy_note"]
            if e.get("masked"):
                attrs["hair.pii_masked"] = e["masked"]
            span = tracer.start_span(f"chat {model}", context=ctx, start_time=start, attributes=attrs)
        else:
            span = tracer.start_span(f"tool {e.get('label')}", context=ctx, start_time=start,
                                     attributes={"gen_ai.operation.name": "execute_tool", "gen_ai.tool.name": e.get("label") or "",
                                                 "hair.tool.external": bool(e.get("external")),
                                                 "hair.tool.blocked": bool(e.get("blocked"))})
            if not e.get("ok", True):
                span.set_status(Status(StatusCode.ERROR, "tool failed or blocked"))
        span.end(end_time=max(end, start))
        count += 1

    for span, end in stage_ctx.values():
        span.end(end_time=end)
    root.end(end_time=max(run_end, run_start))
    return count


def export_pending(conn: sqlite3.Connection, exporter: Any = None) -> int:
    """보낼 실행을 보낸다. 보낸 실행 수. `exporter`는 시험용(없으면 OTLP/HTTP)."""
    if exporter is None and not enabled():
        return 0
    runs = pending_runs(conn)
    if not runs:
        return 0
    provider = _provider(exporter or _otlp_exporter())
    sent = 0
    try:
        for run_id in runs:
            try:
                spans = build_run_spans(conn, run_id, provider)
                provider.force_flush()
                conn.execute("INSERT OR REPLACE INTO otel_exports (run_id, spans) VALUES (?, ?)", (run_id, spans))
                sent += 1
            except Exception as exc:  # noqa: BLE001 — 한 실행의 실패가 다음 실행을 막지 않는다(다시 보내지 않고 이유를 남긴다)
                conn.execute("INSERT OR REPLACE INTO otel_exports (run_id, spans, error) VALUES (?, 0, ?)",
                             (run_id, f"{type(exc).__name__}: {exc}"[:300]))
                log.warning("OpenTelemetry 내보내기 실패(run %s): %s", run_id, exc)
            conn.commit()
    finally:
        provider.shutdown()
    return sent


def start_exporter(conn: sqlite3.Connection) -> bool:
    """`HAIR_OTEL_ENDPOINT`가 있으면 데몬 스레드로 1분마다 내보낸다(프로세스당 한 번)."""
    global _started
    if not enabled():
        return False
    with _lock:
        if _started:
            return False
        _started = True
    stop = threading.Event()

    def _run() -> None:
        while not stop.wait(INTERVAL_SECONDS):
            try:
                export_pending(conn)
            except Exception:  # noqa: BLE001
                log.exception("OpenTelemetry 내보내기 루프 오류")

    threading.Thread(target=_run, name="hair-otel-export", daemon=True).start()
    return True


def status(conn: sqlite3.Connection) -> dict:
    """관리 점검용 — 켜졌는지, 최근 보낸 수와 실패."""
    try:
        sent = conn.execute("SELECT COUNT(*) FROM otel_exports WHERE error IS NULL AND exported_at >= datetime('now', '-1 day')").fetchone()[0]
        failed = conn.execute("SELECT run_id, error, exported_at FROM otel_exports WHERE error IS NOT NULL ORDER BY exported_at DESC "
                              "LIMIT 5").fetchall()
    except sqlite3.OperationalError:
        sent, failed = 0, []
    return {"enabled": enabled(), "endpoint_host": endpoint().split("/")[2] if "://" in endpoint() else endpoint(),
            "sent_last_day": sent, "recent_failures": [dict(r) for r in failed]}
