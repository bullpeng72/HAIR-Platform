"""로컬 모델 전용 자료와 클라우드 전송 전 개인정보 가리기(2026-11-29, AI Agent 관점 2차 Phase A)."""

from __future__ import annotations

import json
from unittest.mock import patch

import httpx
import pytest

from hair_platform import data_policy, knowledge_access, llm, llm_usage, model_registry


def _admin(conn):
    return conn.execute("SELECT id FROM users WHERE username = 'admin1'").fetchone()["id"]


# ------------------------------------------------------------------ 개인정보 가리기
def test_masking_patterns():
    text = ("고객 홍길동(900101-1234567) 연락처 010-1234-5678, 02-345-6789, 메일 hong@example.com, "
            "카드 1234-5678-9012-3456. 매출 120억, 2026-11-29 회의, 주문번호 20261129001")
    masked, n = data_policy.mask(text)
    assert n == 5
    for raw in ("900101-1234567", "010-1234-5678", "02-345-6789", "hong@example.com", "1234-5678-9012-3456"):
        assert raw not in masked
    assert "[주민등록번호]" in masked and "[전화번호]" in masked and "[이메일]" in masked and "[카드번호]" in masked
    for keep in ("120억", "2026-11-29", "20261129001"):  # 숫자·날짜·주문번호는 그대로
        assert keep in masked


def _record_call(provider):
    def call(model, system, prompt, timeout_seconds, **kw):
        llm_usage.record(provider, model, 10, 5)
        return system + " || " + prompt
    return call


def test_cloud_calls_are_masked_and_counted_local_calls_are_not(client_and_conn, monkeypatch):
    _, conn = client_and_conn
    monkeypatch.delenv("HAIR_CLOUD_PII_MASKING", raising=False)
    with patch.object(llm, "_call_openai", side_effect=_record_call("openai")):
        out = llm.call_llm("openai", "gpt-x", "규칙", "010-1234-5678로 연락, kim@example.com")
    assert "010-1234-5678" not in out and "kim@example.com" not in out
    assert conn.execute("SELECT masked FROM llm_usage ORDER BY id DESC LIMIT 1").fetchone()[0] == 2
    with patch.object(llm, "_call_ollama", side_effect=_record_call("ollama")):
        out = llm.call_llm("ollama", "qwen3", "규칙", "010-1234-5678로 연락")
    assert "010-1234-5678" in out
    assert conn.execute("SELECT masked FROM llm_usage ORDER BY id DESC LIMIT 1").fetchone()[0] is None
    monkeypatch.setenv("HAIR_CLOUD_PII_MASKING", "0")
    with patch.object(llm, "_call_openai", side_effect=_record_call("openai")):
        assert "010-1234-5678" in llm.call_llm("openai", "gpt-x", "규칙", "010-1234-5678")


# ------------------------------------------------------------------ 로컬 전용 문서
def _doc(conn, name, local_only):
    admin = _admin(conn)
    doc = conn.execute("INSERT INTO documents (filename, mime_type, uploaded_by, char_count, chunk_count, local_only) "
                       "VALUES (?, 'text/plain', ?, 10, 1, ?)", (name, admin, 1 if local_only else 0)).lastrowid
    conn.commit()
    return {"id": 1, "source_document_id": doc, "text": "x", "source_agent_id": None, "created_at": None}


def test_local_only_documents_withheld_from_cloud_and_marked_when_local(client_and_conn):
    _, conn = client_and_conn
    secret, public = _doc(conn, "인사평가.xlsx", True), _doc(conn, "사내규정.pdf", False)
    rows = [secret, public]
    assert knowledge_access.filter_rows(conn, rows) == rows  # 모델 문맥 밖(화면 목록) — 그대로
    with llm_usage.scope(conversation_id=501), data_policy.model_context("openai"):
        assert knowledge_access.filter_rows(conn, rows) == [public]
        assert data_policy.is_marked() is False  # 클라우드에는 넘기지 않았으니 표시 없음
    with llm_usage.scope(conversation_id=501), data_policy.model_context("ollama"):
        assert knowledge_access.filter_rows(conn, rows) == rows
        assert data_policy.is_marked() is True  # 이제 이 대화는 로컬 전용
    kinds = [tuple(r) for r in conn.execute("SELECT kind, source, model_provider FROM local_only_marks WHERE conversation_id = 501")]
    assert kinds == [("withheld", "지식 문서 '인사평가.xlsx'", "openai"), ("used", "지식 문서 '인사평가.xlsx'", "ollama")]


def test_marked_work_switches_cloud_calls_to_local_model(client_and_conn):
    _, conn = client_and_conn
    model_registry.create_model(conn, _admin(conn), "ollama", "local-7b")
    with llm_usage.scope(conversation_id=502):
        data_policy._record(conn, "used", "메일함 '인사팀'", "ollama")
        with patch.object(llm, "_call_ollama", side_effect=_record_call("ollama")) as local, \
             patch.object(llm, "_call_openai", side_effect=AssertionError("클라우드로 보냈다")):
            llm.call_llm("openai", "gpt-x", "규칙", "요약해 줘")
    assert local.call_args.args[0] == "local-7b"
    row = conn.execute("SELECT provider, model, policy_note FROM llm_usage ORDER BY id DESC LIMIT 1").fetchone()
    assert (row["provider"], row["model"]) == ("ollama", "local-7b") and row["policy_note"].startswith("로컬 전용 자료 — openai/gpt-x")


def test_no_local_model_means_no_cloud_call(client_and_conn):
    _, conn = client_and_conn
    with llm_usage.scope(conversation_id=503), patch.object(data_policy, "local_model", return_value=None):
        data_policy._record(conn, "used", "사내 DB 'hr'", "ollama")
        with patch.object(llm, "_call_openai", side_effect=AssertionError("클라우드로 보냈다")), \
             pytest.raises(data_policy.LocalOnlyError, match="로컬 모델이 없습니다"):
            llm.call_llm("openai", "gpt-x", "규칙", "x")


def test_backup_model_never_moves_local_only_work_to_cloud(client_and_conn):
    _, conn = client_and_conn
    admin = _admin(conn)
    model_registry.create_model(conn, admin, "anthropic", "claude-backup")
    llm.set_fallback_llm(conn, admin, "anthropic", "claude-backup")
    try:
        assert llm.fallback_for("ollama", "big", httpx.ConnectError("down")) == ("anthropic", "claude-backup")
        with llm_usage.scope(conversation_id=504):
            data_policy._record(conn, "used", "지식 문서 'x'", "ollama")
            assert llm.fallback_for("ollama", "big", httpx.ConnectError("down")) is None
    finally:
        llm.set_fallback_llm(conn, admin, None, None)


# ------------------------------------------------------------------ 메일함·DB·캘린더
def test_local_only_mailbox_is_not_given_to_cloud_model(client_and_conn):
    from hair_platform import mail_inbox

    _, conn = client_and_conn
    admin = _admin(conn)
    conn.execute("INSERT INTO mail_inboxes (name, host, username, password_env, visibility, local_only, created_by) "
                 "VALUES ('인사팀', 'imap.example.invalid', 'hr', 'X', 'all', 1, ?)", (admin,))
    conn.commit()
    with knowledge_access.as_viewer(admin), data_policy.model_context("openai"):
        with pytest.raises(mail_inbox.MailError, match="로컬 모델 전용 자료"):
            mail_inbox._accessible(conn, "인사팀", admin)
    with knowledge_access.as_viewer(admin), data_policy.model_context("ollama"), llm_usage.scope(conversation_id=505):
        assert mail_inbox._accessible(conn, "인사팀", admin)["name"] == "인사팀"
        assert data_policy.is_marked() is True


# ------------------------------------------------------------------ Crew
def test_crew_switches_to_local_and_cloud_crew_messages_are_masked(client_and_conn):
    from hair_platform import crew_runtime

    _, conn = client_and_conn
    model_registry.create_model(conn, _admin(conn), "ollama", "local-7b")
    seen = []

    def once(conn_, agent_ids, descs, actor, *a, **kw):
        seen.append((kw.get("provider"), kw.get("model"), data_policy.current_model()))
        return {"final_output": "ok", "agents": [], "gate_scores": {}, "tcr": 0, "delegations": []}

    with llm_usage.scope(conversation_id=506), patch.object(crew_runtime, "_run_crew_once", side_effect=once):
        crew_runtime.run_crew(conn, [1], ["a"], _admin(conn), provider="openai", model="gpt-x")
        data_policy._record(conn, "used", "캘린더 '임원'", "ollama")
        crew_runtime.run_crew(conn, [1], ["a"], _admin(conn), provider="openai", model="gpt-x")
    assert seen == [("openai", "gpt-x", "openai"), ("ollama", "local-7b", "ollama")]

    class _Cloud:
        def __init__(self):
            self.got = None

        def call(self, messages, *a, **k):
            self.got = messages
            return "ok"

    cloud = data_policy.guard_crew_llm(_Cloud(), "anthropic")
    cloud.call([{"role": "user", "content": "주민번호 900101-1234567"}])
    assert cloud.got == [{"role": "user", "content": "주민번호 [주민등록번호]"}]
    local = data_policy.guard_crew_llm(_Cloud(), "ollama")
    local.call("900101-1234567")
    assert local.got == "900101-1234567"


# ------------------------------------------------------------------ 실행 추적·API·자동 시작
def test_run_trace_shows_withheld_data_and_switches(client_and_conn):
    _, conn = client_and_conn
    with llm_usage.scope(pipeline_run_id=7001), data_policy.model_context("openai"):
        data_policy.admit(conn, "mailbox", "인사팀")
    with llm_usage.scope(pipeline_run_id=7001), llm_usage.policy("로컬 전용 자료 — openai/gpt-x 대신 로컬 모델"):
        llm_usage.record("ollama", "local-7b", 5, 5)
    t = llm_usage.run_trace(conn, 7001)
    assert t["total"]["local_only_withheld"] == 1 and t["total"]["local_model_switches"] == 1
    data = [e for e in t["events"] if e["kind"] == "data"]
    assert data[0]["label"] == "메일함 '인사팀'" and data[0]["local_only"] == "withheld"


def test_set_local_only_api_is_admin_only(client_and_conn):
    client, conn = client_and_conn
    doc = _doc(conn, "a.txt", False)["source_document_id"]
    client.post("/login", json={"username": "manager1", "password": "managerpass"})
    assert client.put(f"/api/data-sources/document/{doc}/local-only", json={"local_only": True}).status_code == 403
    client.post("/login", json={"username": "admin1", "password": "adminpass"})
    assert client.put(f"/api/data-sources/nope/{doc}/local-only", json={"local_only": True}).status_code == 400
    assert client.put("/api/data-sources/document/999999/local-only", json={"local_only": True}).status_code == 404
    assert client.put(f"/api/data-sources/document/{doc}/local-only", json={"local_only": True}).json() == {"id": doc, "local_only": True}
    assert conn.execute("SELECT local_only FROM documents WHERE id = ?", (doc,)).fetchone()[0] == 1


def test_inbound_task_from_local_only_mailbox_is_local_only(client_and_conn):
    from hair_platform import inbound

    _, conn = client_and_conn
    admin = _admin(conn)
    conn.execute("INSERT INTO mail_inboxes (name, host, username, password_env, visibility, local_only, created_by) "
                 "VALUES ('고객센터', 'imap.example.invalid', 'cs', 'X', 'all', 1, ?)", (admin,))
    b = conn.execute("INSERT INTO briefs (submitted_by, raw_text) VALUES (?, 'x')", (admin,)).lastrowid
    task = conn.execute("INSERT INTO tasks (brief_id, role_name) VALUES (?, 'r')", (b,)).lastrowid
    trigger = {"source": "mail", "config": json.dumps({"mailbox": "고객센터"})}
    inbound._mark_local_only(conn, task, trigger)  # type: ignore[arg-type]
    conn.commit()
    with llm_usage.scope(task_id=task):
        assert data_policy.is_marked() is True


def test_agent_run_switches_and_records_why(client_and_conn):
    """Agent 실행 경로(`execute_agent`)는 조회 전에 모델을 바꾼다 — 바꾼 사유가 그 실행의 사용 기록에 남아야 한다."""
    from hair_platform import agent_runtime

    _, conn = client_and_conn
    admin = _admin(conn)
    model_registry.create_model(conn, admin, "ollama", "local-7b")
    agent = conn.execute("INSERT INTO agent_pool (role_name, skill_tags, status, llm_provider, llm_model) "
                         "VALUES ('인사 담당', '[]', 'active', 'openai', 'gpt-x')").lastrowid
    conn.commit()
    with llm_usage.scope(conversation_id=508):
        data_policy._record(conn, "used", "메일함 '인사팀'", "ollama")
        with patch.object(llm, "_call_ollama", side_effect=_record_call("ollama")), \
             patch.object(llm, "_call_openai", side_effect=AssertionError("클라우드로 보냈다")):
            agent_runtime.execute_agent(conn, agent, admin, "안내문을 쓰세요")
    row = conn.execute("SELECT provider, model, policy_note FROM llm_usage ORDER BY id DESC LIMIT 1").fetchone()
    assert (row["provider"], row["model"]) == ("ollama", "local-7b") and row["policy_note"].startswith("로컬 전용 자료 — openai/gpt-x")
