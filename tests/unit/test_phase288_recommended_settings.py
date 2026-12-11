"""실험으로 찾은 설정값을 기본값·안내로(2026-12-11) — 검토 역할 추론 켬, bge-m3, 검색 5개, 시스템 상태의 "권장 설정"."""

from __future__ import annotations

import json
from unittest.mock import patch

import pytest

from hair_platform import db, llm, recommended_settings, schema_versions, system_status, vectorstore
from tests.unit.test_phase283_pipeline_quality import _uid

ALL = {"completion", "tools", "thinking"}


def _tuning(conn, role):
    return json.loads(conn.execute("SELECT tuning_config FROM agent_pool WHERE role_name = ?", (role,)).fetchone()[0])


@pytest.mark.parametrize("role", recommended_settings.REVIEW_ROLES)
def test_reviewers_think_by_default_and_after_an_upgrade(role):
    conn = db.get_connection(":memory:")
    db.init_schema(conn)
    assert _tuning(conn, role)["reasoning"] is True
    for before, after in (({"temperature": 0.2, "reasoning": False}, True), ({"temperature": 0.7, "reasoning": False}, False)):  # 둘째는 관리자가 바꾼 것
        conn.execute("UPDATE agent_pool SET tuning_config = ? WHERE role_name = ?", (json.dumps(before), role))
        conn.execute("PRAGMA user_version = 17")
        conn.commit()
        db.init_schema(conn)
        assert _tuning(conn, role)["reasoning"] is after
    assert schema_versions.latest_version() >= 18


def test_the_default_embedding_model_keeps_finding_old_documents(client_and_conn, monkeypatch):
    _client, conn = client_and_conn
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    assert vectorstore.resolve_default_provider_and_model(conn) == ("ollama", "bge-m3:latest")
    assert vectorstore.resolve_rag_search_config(conn)[0] == 5
    conn.execute("INSERT INTO knowledge_chunks (text, embedding, embedding_provider, embedding_model) VALUES ('x', '[1]', 'ollama', 'mxbai-embed-large:latest')")
    assert vectorstore.resolve_default_provider_and_model(conn)[1] == "mxbai-embed-large:latest"
    vectorstore.set_embedding_config(conn, _uid(conn), "ollama", "bge-m3:latest")  # 정했으면 그것
    assert vectorstore.resolve_default_provider_and_model(conn)[1] == "bge-m3:latest"


def _texts(conn, installed, level=None):
    return " | ".join(x["text"] for x in recommended_settings.check(conn, installed) if level in (None, x["level"]))


def _local(conn, model="big"):
    conn.execute("UPDATE agent_pool SET llm_provider = 'ollama', llm_model = ?", (model,))
    conn.execute("INSERT INTO model_registry (provider, name, is_active, context_window) VALUES ('ollama', ?, 1, 65536)", (model,))
    conn.execute("INSERT INTO documents (filename, uploaded_by, char_count, chunk_count) VALUES ('소개', ?, 1, 1)", (_uid(conn),))
    vectorstore.set_embedding_config(conn, _uid(conn), "ollama", "bge-m3:latest")
    conn.commit()


def test_nothing_to_say_when_everything_matches(client_and_conn):
    _client, conn = client_and_conn
    _local(conn)
    assert recommended_settings.check(conn, {"big": ALL, "bge-m3:latest": {"embedding"}}) == []


def test_differences_are_explained(client_and_conn):
    _client, conn = client_and_conn
    _local(conn)
    models = {"big": ALL, "bge-m3:latest": {"embedding"}}
    conn.execute("UPDATE agent_pool SET tuning_config = ? WHERE role_name = '문서 검토자'", (json.dumps({"reasoning": False}),))
    conn.execute("UPDATE model_registry SET context_window = 32768 WHERE name = 'big'")
    vectorstore.set_rag_search_config(conn, _uid(conn), 3, 0.2)
    conn.execute("DELETE FROM documents")
    tips = _texts(conn, models, "tip")
    for part in ("'문서 검토자'의 추론 모드", "65,536으로 권장합니다(지금 32,768)", "5개로 권장합니다(지금 3개)", "지식 베이스에 문서가 없습니다"):
        assert part in tips, part
    assert "재무 검토자" not in tips and _texts(conn, models, "fix") == ""
    vectorstore.set_embedding_config(conn, _uid(conn), "ollama", "mxbai-embed-large:latest")
    assert "mxbai-embed-large:latest'이(가) Ollama에 없어" in _texts(conn, models, "fix") and "bge-m3를 권장" in _texts(conn, models, "tip")


def test_models_without_tools_are_flagged_only_where_tools_are_used(client_and_conn):
    _client, conn = client_and_conn
    _local(conn, "small")
    found = _texts(conn, {"small": {"completion"}, "bge-m3:latest": {"embedding"}}, "fix")
    assert "도구를 쓰지 못하는 모델" in found and "(small)" in found
    conn.execute("UPDATE agent_pool SET skill_tags = '[]'")
    with patch("hair_platform.tool_calling.resolve_callable_tools", return_value=[]):
        assert _texts(conn, {"small": {"completion"}, "bge-m3:latest": {"embedding"}}, "fix") == ""
    assert "도구를 쓰지 못하는" not in _texts(conn, {"small": set(), "bge-m3:latest": set()})  # 능력을 모르면 단정하지 않는다


def test_system_status_shows_it_without_crying_wolf(client_and_conn):
    _client, conn = client_and_conn
    _local(conn)
    with patch.object(recommended_settings, "_ollama_models", return_value={"big": ALL, "bge-m3:latest": set()}):
        assert system_status.recommended_item(conn)["detail"] == "권장 설정과 같습니다"
        conn.execute("DELETE FROM documents")
        item = system_status.recommended_item(conn)
        assert item["status"] == "ok" and "💡 지식 베이스에 문서가 없습니다" in item["detail"] and "설정 → 지식·데이터" in item["detail"]  # 권고는 경고가 아니다
    with patch.object(recommended_settings, "_ollama_models", return_value={"big": ALL}):
        assert system_status.recommended_item(conn)["status"] == "warn"
    with patch.object(recommended_settings, "check", side_effect=RuntimeError("x")):
        assert "점검하지 못함" in system_status.recommended_item(conn)["detail"]


def test_no_ollama_is_not_a_problem(client_and_conn):
    _client, conn = client_and_conn
    _local(conn)
    with patch.object(recommended_settings, "_ollama_models", return_value=None):
        assert recommended_settings.check(conn) == []


def test_the_tool_error_says_what_to_do():
    class R:
        status_code = 400

        def json(self):
            return {"error": "exaone3.5:7.8b does not support tools"}

    with pytest.raises(RuntimeError, match="도구를 쓸 수 있는 모델로"):
        llm._raise_ollama_error_with_detail(R(), RuntimeError("x"))
