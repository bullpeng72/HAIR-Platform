"""Crew 메모리(2026-11-29, AI Agent 관점 Phase C) — CrewAI 기본 임베더(OpenAI) 대신 플랫폼 임베딩 설정으로 만든다.

실측: `OPENAI_API_KEY`가 없으면 `Crew(memory=True)`는 실행은 끝나지만 저장이 매번 조용히 실패했다("CHROMA_OPENAI_API_KEY ...
not set") — 그래도 Task마다 기억할 내용을 뽑는 모델 호출은 나갔다. 이제 메모리는 `vectorstore`의 임베딩(admin 설정, 없으면 키
유무로 OpenAI/Ollama)을 쓰고, 저장소는 임베딩 모델별로 나뉘며, 실행 결과에 저장 성공·실패 수가 남는다."""

from __future__ import annotations

from unittest.mock import patch

from hair_platform import crew_runtime, vectorstore


def test_crew_memory_uses_platform_embedding_config(client_and_conn, tmp_path, monkeypatch):
    _, conn = client_and_conn
    monkeypatch.setattr("crewai_core.paths.db_storage_path", lambda: str(tmp_path))
    admin = conn.execute("SELECT id FROM users WHERE username = 'admin1'").fetchone()[0]
    vectorstore.set_embedding_config(conn, admin, "ollama", "mxbai-embed-large:latest")
    calls = []

    def fake_embed(text, provider=None, model=None):
        calls.append((text, provider, model))
        return provider, model, [0.1, 0.2, 0.3]

    with patch("hair_platform.vectorstore.embed_text", side_effect=fake_embed):
        mem, label = crew_runtime.crew_memory(conn, None)
        assert label == "ollama/mxbai-embed-large:latest"
        assert mem._embedder(["가", "나"]) == [[0.1, 0.2, 0.3]] * 2
    assert calls == [("가", "ollama", "mxbai-embed-large:latest"), ("나", "ollama", "mxbai-embed-large:latest")]
    assert (tmp_path / "crew_memory" / "ollama_mxbai-embed-large_latest").is_dir()  # 임베딩 모델별 저장소


def test_storage_separates_embedding_models(client_and_conn, tmp_path, monkeypatch):
    _, conn = client_and_conn
    monkeypatch.setattr("crewai_core.paths.db_storage_path", lambda: str(tmp_path))
    admin = conn.execute("SELECT id FROM users WHERE username = 'admin1'").fetchone()[0]
    crew_runtime.crew_memory(conn, None)  # 설정 없음 — 테스트 환경엔 OPENAI_API_KEY가 있어 openai 기본 모델
    vectorstore.set_embedding_config(conn, admin, "ollama", "nomic-embed-text")
    crew_runtime.crew_memory(conn, None)
    assert sorted(p.name for p in (tmp_path / "crew_memory").iterdir()) == ["ollama_nomic-embed-text", "openai_text-embedding-3-small"]


def test_run_crew_reports_memory_saves_and_failures(client_and_conn, tmp_path, monkeypatch):
    from crewai.events import crewai_event_bus
    from crewai.events.types.memory_events import MemorySaveCompletedEvent, MemorySaveFailedEvent
    from tests.unit.test_phase12_crewai_vectordb_graphdb import _crew_output
    from tests.unit.test_phase24_team_crew_bridge import _make_active_agent

    _, conn = client_and_conn
    monkeypatch.setattr("crewai_core.paths.db_storage_path", lambda: str(tmp_path))
    admin = conn.execute("SELECT id FROM users WHERE username = 'admin1'").fetchone()[0]
    a1 = _make_active_agent(conn, "메모리작가")

    def kickoff(self, *args, **kwargs):
        crewai_event_bus.emit(self, MemorySaveCompletedEvent(value="v", query="q", save_time_ms=1.0))
        crewai_event_bus.emit(self, MemorySaveFailedEvent(value="v", error="embedder down"))
        crewai_event_bus.flush() if hasattr(crewai_event_bus, "flush") else None
        return _crew_output("결과", ["결과"])

    with patch("crewai.Crew.kickoff", new=kickoff):
        result = crew_runtime.run_crew(conn, [a1], ["쓰세요"], admin, provider="openai")
    assert result["memory"]["embedder"] == "openai/text-embedding-3-small"
    assert result["memory"]["saved"] == 1 and result["memory"]["failed"] == 1 and "embedder down" in result["memory"]["error"]

    with patch("crewai.Crew.kickoff", new=kickoff):
        assert crew_runtime.run_crew(conn, [a1], ["쓰세요"], admin, provider="openai", memory=False)["memory"] is None


def test_memory_build_failure_runs_without_memory(client_and_conn, monkeypatch):
    from tests.unit.test_phase12_crewai_vectordb_graphdb import _crew_output
    from tests.unit.test_phase24_team_crew_bridge import _make_active_agent

    _, conn = client_and_conn
    admin = conn.execute("SELECT id FROM users WHERE username = 'admin1'").fetchone()[0]
    a1 = _make_active_agent(conn, "메모리편집자")
    seen = {}

    def kickoff(self, *args, **kwargs):
        seen["memory"] = self.memory
        return _crew_output("결과", ["결과"])

    with patch("hair_platform.crew_runtime.crew_memory", side_effect=OSError("disk full")), patch("crewai.Crew.kickoff", new=kickoff):
        result = crew_runtime.run_crew(conn, [a1], ["쓰세요"], admin, provider="openai")
    assert seen["memory"] is False and result["memory"]["embedder"].startswith("꺼짐 — 메모리를 만들지 못함: disk full")
