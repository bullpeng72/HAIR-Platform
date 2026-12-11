"""권장 설정 점검(2026-12-11) — 실험으로 확인한 값과 다른 곳을 시스템 상태에 알린다. 설정을 바꾸지는 않는다.

근거가 된 실험(모두 이 저장소에서 잰 것, 자세한 수치는 이용 가이드 11절 "권장 설정"):

- 검토 역할의 생각 켜기 — 멀쩡한 글을 반려한 비율 9건 중 6건 → 1건(Ornith 35B, 2026-12-11).
- 임베딩 bge-m3 — 한국어 문서 15문항 중 정답 6 → 10(mxbai → bge-m3, 2026-12-10). 검색 결과 5개 — 정답률 75% → 85%(3개 → 5개).
- 컨텍스트 65,536 — 32,768에서 긴 호출 24건이 잘려 AI 시간의 41%를 버렸다(파이프라인 #22, 2026-12-10).
- 도구를 못 쓰는 모델(exaone3.5)을 도구 쓰는 에이전트에 두면 실행이 모두 오류로 끝났다(2026-12-11).

`fix`는 고쳐야 제대로 도는 것, `tip`은 나아질 수 있는 것."""

from __future__ import annotations

import json
import os
import sqlite3
import urllib.request

from hair_platform import diagnostics

REVIEW_ROLES = ("문서 검토자", "재무 검토자")
EMBEDDING_MODEL = "bge-m3"
CONTEXT_WINDOW = 65_536
TOP_K = 5
_TIMEOUT_SECONDS = 2
_CAPABLE = ("completion",)


def _ollama_models() -> dict[str, set[str]] | None:
    """Ollama에 받아 둔 모델 → 할 수 있는 것(tools·thinking 등). 연결이 안 되면 None."""
    base = os.environ.get("OLLAMA_BASE_URL", "http://localhost:11434").rstrip("/")
    try:
        with urllib.request.urlopen(base + "/api/tags", timeout=_TIMEOUT_SECONDS) as resp:  # noqa: S310 — 관리자가 정한 로컬 주소
            data = json.loads(resp.read().decode() or "{}")
    except (OSError, ValueError):
        return None
    return {str(m.get("name")): set(m.get("capabilities") or []) for m in data.get("models", [])}


def _has(models: dict[str, set[str]], name: str) -> bool:
    return name in models or f"{name}:latest" in models


def check(conn: sqlite3.Connection, installed: dict[str, set[str]] | None = None) -> list[dict]:
    """[{level: "fix"|"tip", text, where}]. `installed` — Ollama에 있는 모델(시험용, 없으면 물어본다)."""
    from hair_platform import llm, vectorstore

    if installed is None:
        installed = _ollama_models()
    out: list[dict] = []

    def add(level: str, text: str, where: str) -> None:
        out.append({"level": level, "text": text, "where": where})

    # 지식 검색
    provider, model = vectorstore.resolve_default_provider_and_model(conn)
    knowledge = "지식·데이터 → 지식 베이스"
    if provider == "ollama":
        if installed is not None and not _has(installed, model):
            add("fix", f"임베딩 모델 '{model}'이(가) Ollama에 없어 지식 문서를 등록할 수 없습니다 — 서버 PC에서 'ollama pull {model}'", knowledge)
        if model.split(":")[0] != EMBEDDING_MODEL:
            add("tip", f"한국어 자료에는 임베딩 모델 {EMBEDDING_MODEL}를 권장합니다(지금 {model})", knowledge)
    top_k, _ = vectorstore.resolve_rag_search_config(conn)
    if top_k < TOP_K:
        add("tip", f"지식 검색 결과 수를 {TOP_K}개로 권장합니다(지금 {top_k}개)", knowledge)
    if conn.execute("SELECT 1 FROM documents LIMIT 1").fetchone() is None:
        add("tip", "지식 베이스에 문서가 없습니다 — 회사·제품 소개와 사업 정보를 등록하면 AI가 덜 묻고 덜 오해합니다", knowledge)

    # 에이전트와 모델
    agents = conn.execute("SELECT id, role_name, llm_provider, llm_model, tuning_config, skill_tags FROM agent_pool WHERE status = 'active'").fetchall()
    used: set[str] = set()
    no_tools: list[str] = []
    for a in agents:
        try:
            p, m = llm.resolve_provider_and_model(a["llm_provider"], a["llm_model"], conn=conn)
        except Exception as exc:  # noqa: BLE001 — 기본 모델을 못 정하면 다른 상태 항목이 알린다
            diagnostics.swallowed("recommended_settings.check", exc)
            continue
        if p != "ollama":
            continue
        used.add(m)
        abilities = (installed or {}).get(m) or (installed or {}).get(f"{m}:latest") or set()
        if set(_CAPABLE) <= abilities and "tools" not in abilities and _uses_tools(conn, a):
            no_tools.append(f"{a['role_name']}({m})")
        if a["role_name"] in REVIEW_ROLES and "thinking" in (abilities or {"thinking"}):
            try:
                off = json.loads(a["tuning_config"] or "{}").get("reasoning") is False
            except ValueError:
                off = False
            if off:
                add("tip", f"'{a['role_name']}'의 추론 모드를 켜기를 권장합니다 — 멀쩡한 글을 되돌리는 일이 크게 줄었습니다(검토 한 번에 약 2분 더)",
                    "리소스 관리 → AI 에이전트 관리 → ⚙ 설정 → 파인튜닝")
    if no_tools:
        add("fix", "도구를 쓰지 못하는 모델을 도구 쓰는 에이전트가 씁니다 — 실행하면 오류가 납니다: " + ", ".join(no_tools[:5]),
            "리소스 관리 → AI 에이전트 관리")
    for r in conn.execute("SELECT name, context_window FROM model_registry WHERE provider = 'ollama' AND is_active = 1"):
        if r["name"] in used and (r["context_window"] or 0) < CONTEXT_WINDOW:
            now = f"{r['context_window']:,}" if r["context_window"] else "정하지 않음"
            add("tip", f"'{r['name']}'의 컨텍스트 한도를 {CONTEXT_WINDOW:,}으로 권장합니다(지금 {now}) — 메모리가 모자라면 '추천값 채우기'를 쓰세요",
                "모델 관리 → 모델 목록 → 설정")
    out.sort(key=lambda x: x["level"] != "fix")
    return out


def _uses_tools(conn: sqlite3.Connection, agent: sqlite3.Row) -> bool:
    from hair_platform import tool_calling

    try:
        return bool(tool_calling.resolve_callable_tools(conn, json.loads(agent["skill_tags"] or "[]"), agent_id=agent["id"]))
    except Exception as exc:  # noqa: BLE001
        diagnostics.swallowed("recommended_settings._uses_tools", exc)
        return False
