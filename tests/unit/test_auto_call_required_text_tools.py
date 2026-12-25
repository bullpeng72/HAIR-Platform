"""필수 도구 자동 선호출(2026-12-25, 파이프라인 품질 테스트 실측 — 제안 C2) —
`pipeline_runtime.auto_call_single_text_tools`. 계약서 1차 검토·채용 공고 파이프라인 둘 다
"반드시 호출하라"는 지시에도 로컬 모델이 2회 재시도 모두 끝내 호출하지 않는 일이 반복됐다
(required_tools(0.0)). 입력이 'text' 한 필드뿐인 필수 도구는 하니스가 미리 실행해 결과를
프롬프트에 끼워 넣고, 호출 기록도 남겨 `tool_audit.check_required`가 통과로 본다."""

from __future__ import annotations

from hair_platform import llm_usage, pipeline_runtime, tool_audit

CONTRACT_TEXT = ("제1조(목적) 본 계약은 ...\n제5조(대금) 갑은 매월 지급한다.\n제9조(해지) 갑은 일방적으로 해지할 수 있다.\n"
                  "제10조 본 계약은 자동 갱신된다.\n제12조(손해배상) 을은 모든 손해를 제한 없이 배상한다.")


def _stage(conn, template_name, stage_name):
    return conn.execute(
        "SELECT s.* FROM pipeline_stages s JOIN pipeline_templates t ON t.id = s.pipeline_template_id "
        "WHERE t.name = ? AND s.name = ?", (template_name, stage_name)).fetchone()


def _run(conn, stage):
    admin = conn.execute("SELECT id FROM users WHERE username = 'admin1'").fetchone()[0]
    brief = conn.execute("INSERT INTO briefs (submitted_by, raw_text) VALUES (?, '요청')", (admin,)).lastrowid
    task = conn.execute("INSERT INTO tasks (brief_id, role_name) VALUES (?, '역할')", (brief,)).lastrowid
    run = conn.execute("INSERT INTO pipeline_runs (pipeline_template_id, task_id, actor_id, status) VALUES (?, ?, ?, 'running')",
                       (stage["pipeline_template_id"], task, admin)).lastrowid
    conn.commit()
    return run


def test_auto_calls_single_text_required_tool_and_records_it(client_and_conn):
    _client, conn = client_and_conn
    llm_usage.configure(conn)
    stage = _stage(conn, "계약서 1차 검토 파이프라인", "조항 검토")
    run = _run(conn, stage)
    note = pipeline_runtime.auto_call_single_text_tools(conn, run, stage, 1, CONTRACT_TEXT)
    assert "계약 조항 점검기" in note
    assert "다시 부를 필요 없이" in note
    gate = tool_audit.check_required(conn, run, stage, 1, ["계약 조항 점검기"])
    assert gate["passed"] is True and gate["called"] == ["계약 조항 점검기"]


def test_skips_required_tool_with_multi_field_schema(client_and_conn):
    _client, conn = client_and_conn
    stage = _stage(conn, "재무 분석 보고 파이프라인", "재무 분석")
    run = _run(conn, stage)
    note = pipeline_runtime.auto_call_single_text_tools(conn, run, stage, 1, "아무 텍스트")
    assert note == ""  # '재무 지표 계산기'는 입력이 여러 필드라 범위 밖(모델이 직접 불러야 함)
    gate = tool_audit.check_required(conn, run, stage, 1, ["재무 지표 계산기"])
    assert gate["called"] == []  # 자동 호출로 대신 채워지지 않았음


def test_no_required_tools_returns_empty(client_and_conn):
    _client, conn = client_and_conn
    stage = conn.execute("SELECT * FROM pipeline_stages WHERE required_tools IS NULL LIMIT 1").fetchone()
    run = _run(conn, stage)
    assert pipeline_runtime.auto_call_single_text_tools(conn, run, stage, 1, "텍스트") == ""


def test_empty_text_returns_empty(client_and_conn):
    _client, conn = client_and_conn
    stage = _stage(conn, "계약서 1차 검토 파이프라인", "조항 검토")
    run = _run(conn, stage)
    assert pipeline_runtime.auto_call_single_text_tools(conn, run, stage, 1, "   ") == ""
