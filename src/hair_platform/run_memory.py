"""실행 기억 — 파이프라인 단계에 앞 단계들의 자료를 빠짐없이 준다(2026-12-10, 사업 기획서 파이프라인 #22).

예전엔 단계마다 **바로 앞 단계의 글**과 요청문만 받았다. #22는 2단계에서 시장 자료(KPMG·EU AI Act·경쟁사)를 16분 걸려
조사했는데, 4단계 작성은 3단계 계획서만 받아 그 자료가 한 건도 쓰이지 않았고 기획서가 "[확인 필요]"투성이가 됐다.

- 만드는 단계: 요구사항 + 앞의 모든 자료(조사·분석·설계·계획).
- 다듬는 단계(최종 결과물을 고쳐 쓰는 단계): 고칠 원고 전체 + 요구사항 + 바로 앞 검토 의견.
- 검토·판정 단계는 `stage_checks.context`가 준다.

자료는 통째로 준다 — #22 자료로 재 보니 통째로 주면 빠짐이 없는데 벡터 검색은 8개 중 2개, 낱말 검색은 6개만 찾았다. 컨텍스트
창에 다 들어가지 않을 때만 이 단계의 일과 맞는 조각을 낱말로 골라 준다(AI 호출 없음).

DB 연결과 글만 다룬다(다른 플랫폼 모듈은 컨텍스트 창 크기를 물을 때만 부른다)."""

from __future__ import annotations

import math
import re
import sqlite3

from hair_platform import diagnostics, stage_checks

_WINDOW_SHARE = 0.35      # 컨텍스트 창에서 앞 단계 자료에 쓸 몫(나머지는 지시·스킬·생각·답)
_CHARS_PER_TOKEN = 1.6    # 한국어 실측(글 2만 자 ≈ 1만 토큰)에서 여유를 둔 값
MIN_BUDGET_CHARS = 6_000
MAX_BUDGET_CHARS = 60_000
_CHUNK_CHARS = 600
_REVISE_INSTRUCTION = ("위 '고칠 원고'를 고친 **완성본 전체**를 내세요. 있던 섹션·표·수치를 빼지 말고, 검토 의견이나 작업 설명은 쓰지 마세요.")


def budget_chars(conn: sqlite3.Connection, provider: str | None, model: str | None) -> int:
    """앞 단계 자료에 쓸 글자 수 — 그 모델의 컨텍스트 창에 맞춘다."""
    from hair_platform import llm, token_budget

    try:
        provider, model = llm.resolve_provider_and_model(provider, model, conn=conn)
        window = token_budget.resolve_context_window(conn, provider, model)
    except Exception as exc:  # noqa: BLE001 — 모델을 못 정하면 작은 쪽으로
        diagnostics.swallowed("run_memory.budget_chars", exc)
        window = 32_768
    return max(MIN_BUDGET_CHARS, min(MAX_BUDGET_CHARS, int(window * _WINDOW_SHARE * _CHARS_PER_TOKEN)))


def manuscript(conn: sqlite3.Connection, run_id: int, stage) -> sqlite3.Row | None:
    """이 단계가 고쳐 쓸 원고 — 이 단계도 '최종 결과물' 단계이고 앞에도 그런 단계가 있을 때(작성 → 다듬기)."""
    if not stage["is_primary_deliverable"]:
        return None
    return conn.execute(
        "SELECT prs.output, ps.name, ps.seq_order FROM pipeline_run_stages prs JOIN pipeline_stages ps ON ps.id = prs.stage_id "
        "WHERE prs.pipeline_run_id = ? AND ps.is_primary_deliverable = 1 AND ps.seq_order < ? AND prs.status IN ('passed', 'approved') "
        "ORDER BY prs.id DESC LIMIT 1", (run_id, stage["seq_order"])).fetchone()


def _earlier(conn: sqlite3.Connection, run_id: int, stage) -> list[sqlite3.Row]:
    """앞 단계들의 최신 통과 결과(단계 순서대로)."""
    rows = conn.execute(
        "SELECT prs.output, ps.id, ps.name, ps.seq_order FROM pipeline_run_stages prs JOIN pipeline_stages ps ON ps.id = prs.stage_id "
        "WHERE prs.pipeline_run_id = ? AND ps.seq_order < ? AND ps.is_primary_deliverable = 0 AND prs.status IN ('passed', 'approved') "
        "ORDER BY prs.id", (run_id, stage["seq_order"])).fetchall()
    latest = {r["id"]: r for r in rows}
    return sorted(latest.values(), key=lambda r: r["seq_order"])


def _grams(text: str) -> set[str]:
    out: set[str] = set()
    for word in re.findall(r"[가-힣A-Za-z0-9.]{2,}", text.lower()):
        out.add(word)
        if re.search("[가-힣]", word):
            out |= {word[i:i + 2] for i in range(len(word) - 1)}
    return out


def _chunks(text: str) -> list[str]:
    """제목 단위로 나누고, 긴 절은 잘라 제목을 다시 붙인다."""
    out = []
    for section in re.split(r"(?m)^(?=#{1,4} )", text):
        section = section.strip()
        if not section:
            continue
        head = section.split("\n", 1)[0] if section.startswith("#") else ""
        for i in range(0, len(section), _CHUNK_CHARS):
            out.append((head + "\n" if i and head else "") + section[i:i + _CHUNK_CHARS])
    return out


def pick(text: str, query: str, limit: int) -> str:
    """`limit`자 안에서 `query`와 가장 맞는 조각들(원래 순서대로). 다 들어가면 그대로."""
    if len(text) <= limit:
        return text
    chunks = _chunks(text)
    grams = [_grams(c) for c in chunks]
    seen: dict[str, int] = {}
    for g in grams:
        for x in g:
            seen[x] = seen.get(x, 0) + 1
    q = _grams(query)
    score = [sum(math.log(1 + len(chunks) / seen[x]) for x in q & g) / math.sqrt(len(g) or 1) for g in grams]
    used, keep = 0, set()
    for i in sorted(range(len(chunks)), key=lambda i: -score[i]):
        if used + len(chunks[i]) + 2 > limit:
            continue
        keep.add(i)
        used += len(chunks[i]) + 2
    return "\n\n".join(chunks[i] for i in sorted(keep)) + "\n\n(분량 때문에 이 단계와 관련 있는 부분만 실었습니다)"


def context(conn: sqlite3.Connection, run_id: int, stage, base_input: str, limit: int) -> str:
    """이 단계 입력에 덧붙일 앞 단계 자료. 이미 입력에 있는 것은 다시 넣지 않는다. 없으면 빈 글."""
    parts: list[str] = []

    def new(text: str) -> bool:
        return bool(text) and text[:300] not in base_input

    draft = manuscript(conn, run_id, stage)
    if draft is not None:
        parts.append(f"[고칠 원고 — {draft['seq_order']}단계 '{draft['name']}']\n{draft['output'].strip()}\n\n{_REVISE_INSTRUCTION}")
        limit -= len(parts[0])
    requirements = (stage_checks.requirements_output(conn, run_id, stage) or "").strip()
    rest = []
    if new(requirements):
        parts.append("[요구사항 — 이 기준을 모두 채우세요]\n" + pick(requirements, requirements, max(limit, MIN_BUDGET_CHARS)))
        limit -= len(parts[-1])
    if draft is None:
        rest = [r for r in _earlier(conn, run_id, stage)
                if (r["output"] or "").strip() != requirements and new((r["output"] or "").strip())]
    query = f"{stage['name']} {stage['instructions'] or ''} {requirements}"
    total = sum(len(r["output"]) for r in rest)
    for r in rest:
        share = len(r["output"]) if total <= limit else max(1_500, int(max(limit, 0) * len(r["output"]) / total))
        parts.append(f"[앞 단계 자료 — {r['seq_order']}단계 '{r['name']}'. 조사한 사실·수치·출처를 그대로 근거로 쓰세요]\n"
                     + pick(r["output"].strip(), query, share))
    return "\n\n".join(parts)
