"""Crew 메모리(2026-11-29, AI Agent 관점 Phase C) — CrewAI 기본 임베더(OpenAI) 대신 플랫폼 임베딩 설정으로 만든다.

실측: `OPENAI_API_KEY`가 없으면 `Crew(memory=True)`는 실행은 끝나지만 저장이 매번 조용히 실패했다("CHROMA_OPENAI_API_KEY ...
not set") — 그래도 Task마다 기억할 내용을 뽑는 모델 호출은 나갔다. 이제 메모리는 `vectorstore`의 임베딩(admin 설정, 없으면 키
유무로 OpenAI/Ollama)을 쓰고, 저장소는 임베딩 모델별로 나뉘며, 실행 결과에 저장 성공·실패 수가 남는다."""

from __future__ import annotations




