"""지식 인용 확인(2026-12-19, 운영 표준 KNW-02·GOV-03) — 답에 적힌 `[청크#번호]`가 실제로 받은 검색 결과에 있는 것인지 본다.

예전엔 글에 "출처"라는 낱말만 있어도 인용으로 세어, "근거 출처를 찾지 못했습니다"라는 답까지 인용률에 들어갔다. LLM을 부르지 않는다.
"""

from __future__ import annotations

import re

_GIVEN = re.compile(r"^### \[청크#(\d+)\]", re.MULTILINE)  # `vectorstore.format_hits_with_sources`가 청크마다 붙이는 머리
_CITED = re.compile(r"청크#(\d+)")
NOTE = "> ⚠ 이 답에는 근거로 받은 지식의 출처 표시가 없습니다 — 쓰기 전에 원문을 확인하세요.\n\n"


def check(retrieved: str | None, text: str | None) -> dict | None:
    """{'given': 받은 청크 수, 'cited': 그 가운데 인용한 수, 'unknown': 받지 않은 번호, 'ok'}. 지식 검색 결과를 받지 않았으면 None."""
    given = set(_GIVEN.findall(retrieved or ""))
    if not given:
        return None
    cited = set(_CITED.findall(text or ""))
    return {"given": len(given), "cited": len(cited & given), "unknown": sorted(int(n) for n in cited - given)[:5],
            "ok": bool(cited & given)}


def with_note(retrieved: str | None, text: str) -> str:
    """지식을 받고도 인용이 하나도 없는 대화 답 앞에 표시를 붙인다."""
    c = check(retrieved, text)
    return text if c is None or c["ok"] else NOTE + text
