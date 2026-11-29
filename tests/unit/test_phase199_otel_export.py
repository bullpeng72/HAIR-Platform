"""실행 추적 내보내기 — OpenTelemetry(2026-11-29, AI Agent 관점 2차 분석 Phase D)."""

from __future__ import annotations

from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from hair_platform import data_policy, llm_usage, otel_export, tool_audit
from hair_platform import pipeline_runtime as pr


def _run(conn, status="completed"):
    admin = conn.execute("SELECT id FROM users WHERE username = 'admin1'").fetchone()[0]
    tid = pr.create_pipeline_template(conn, admin, "추적 내보내기")
    sid = pr.add_stage(conn, admin, tid, "조사", "single", [("x", "")])
    b = conn.execute("INSERT INTO briefs (submitted_by, raw_text) VALUES (?, '비밀 요청 본문')", (admin,)).lastrowid
    task = conn.execute("INSERT INTO tasks (brief_id, role_name) VALUES (?, 'r')", (b,)).lastrowid
    run = conn.execute("INSERT INTO pipeline_runs (pipeline_template_id, task_id, actor_id, status, created_at, finished_at, engine) "
                       "VALUES (?, ?, ?, ?, datetime('now', '-5 minutes'), datetime('now'), 'graph')", (tid, task, admin, status)).lastrowid
    conn.execute("INSERT INTO pipeline_run_stages (pipeline_run_id, stage_id, attempt, status, output, created_at, finished_at) "
                 "VALUES (?, ?, 1, 'passed', '비밀 결과물 본문', datetime('now', '-4 minutes'), datetime('now', '-1 minutes'))", (run, sid))
    conn.commit()
    with llm_usage.scope(pipeline_run_id=run, task_id=task), tool_audit.stage(sid, 1):
        llm_usage.record("ollama", "qwen3", 1200, 300, duration_ms=1500)
        tool_audit.record("웹검색", "웹검색", {"q": "비밀 검색어"}, "비밀 검색 결과", 40, ok=True, external=True)
        with data_policy.model_context("openai"):
            data_policy.admit(conn, "mailbox", "인사팀")
    return run


def _ctx(span):
    c = span.get_span_context()
    assert c is not None
    return c


def test_run_is_exported_as_one_trace_with_genai_attributes(client_and_conn):
    _, conn = client_and_conn
    run = _run(conn)
    mem = InMemorySpanExporter()
    assert otel_export.export_pending(conn, exporter=mem) == 1
    spans = {s.name: s for s in mem.get_finished_spans()}
    root = next(s for s in spans.values() if s.name.startswith("pipeline_run "))
    stage, chat = spans["stage 1. 조사"], spans["chat qwen3"]
    assert stage.parent is not None and chat.parent is not None
    assert stage.parent.span_id == _ctx(root).span_id and chat.parent.span_id == _ctx(stage).span_id
    assert {_ctx(s).trace_id for s in mem.get_finished_spans()} == {_ctx(root).trace_id}  # 한 트레이스
    attrs = {name: dict(s.attributes or {}) for name, s in spans.items()}
    assert attrs["chat qwen3"]["gen_ai.system"] == "ollama" and attrs["chat qwen3"]["gen_ai.usage.input_tokens"] == 1200
    assert dict(root.attributes or {})["hair.pipeline_run.id"] == run and dict(root.attributes or {})["hair.engine"] == "graph"
    assert attrs["tool 웹검색"]["hair.tool.external"] is True
    assert (chat.end_time or 0) - (chat.start_time or 0) == 1_500_000_000  # 걸린 시간 그대로
    assert [e.name for e in stage.events] == ["hair.local_only"]  # 넘기지 않은 로컬 전용 자료
    dumped = repr([dict(s.attributes or {}) for s in mem.get_finished_spans()])
    for secret in ("비밀 요청 본문", "비밀 결과물 본문", "비밀 검색어", "비밀 검색 결과"):
        assert secret not in dumped  # 본문은 보내지 않는다
    assert otel_export.export_pending(conn, exporter=InMemorySpanExporter()) == 0  # 한 번만


def test_failed_run_has_error_status_and_old_runs_are_skipped(client_and_conn):
    from opentelemetry.trace import StatusCode

    _, conn = client_and_conn
    run = _run(conn, status="failed")
    old = _run(conn)
    conn.execute("UPDATE pipeline_runs SET finished_at = datetime('now', '-3 days') WHERE id = ?", (old,))
    conn.commit()
    mem = InMemorySpanExporter()
    assert otel_export.export_pending(conn, exporter=mem) == 1  # 1일보다 오래된 실행은 보내지 않는다
    root = next(s for s in mem.get_finished_spans() if s.name.startswith("pipeline_run "))
    assert root.status.status_code == StatusCode.ERROR and dict(root.attributes or {})["hair.pipeline_run.id"] == run


def test_off_by_default_and_status_is_admin_only(client_and_conn, monkeypatch):
    client, conn = client_and_conn
    monkeypatch.delenv("HAIR_OTEL_ENDPOINT", raising=False)
    _run(conn)
    assert otel_export.enabled() is False and otel_export.export_pending(conn) == 0
    assert otel_export.start_exporter(conn) is False
    client.post("/login", json={"username": "manager1", "password": "managerpass"})
    assert client.get("/api/admin/otel-status").status_code == 403
    client.post("/login", json={"username": "admin1", "password": "adminpass"})
    monkeypatch.setenv("HAIR_OTEL_ENDPOINT", "https://otel.example.invalid:4318/v1/traces")
    monkeypatch.setenv("HAIR_OTEL_HEADERS", "x-api-key=secret-value, x-team = ai")
    assert otel_export._headers() == {"x-api-key": "secret-value", "x-team": "ai"}
    body = client.get("/api/admin/otel-status").json()
    assert body["enabled"] is True and body["endpoint_host"] == "otel.example.invalid:4318" and "secret" not in repr(body)
