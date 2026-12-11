"""지어낸 기한·담당·출처 찾기(2026-12-11) — 글을 쓴 단계에서 AI 없이 먼저 잡는다.

실측(실적 보고 예시): 요청에 없는 "2026-12-31", "영업본부·재무", "3분기 경영데이터 기준" 같은 기한·담당·출처를 사실처럼 적어, 10분
걸리는 최종 판정에서 두 번 되돌아왔다. 품질 기준이 "기한·담당을 쓴다"와 "자료에 없는 것을 만들지 않는다"를 함께 시킨 탓이다.

규칙: 지난 일·지금의 사실은 자료에 있는 것만 쓴다. 앞으로의 계획은 제안할 수 있지만 **"(제안)"이라고 밝힌다**. 여기서는 확실한 것만
본다 — 표의 담당·기한 칸과 출처 줄에 적힌 것이 근거 자료에 없고 제안·가정·미정이라고도 하지 않았을 때."""

from __future__ import annotations

import re

from hair_platform import md_tables, text_search

_OWNER_RE = re.compile(r"^(?:담당|담당\s*(?:자|부서|팀|조직)|책임자|주관\s*(?:부서|팀))$")  # 설계서의 "책임"(구성 요소가 하는 일)은 사람이 아니다
_DUE_RE = re.compile(r"^(?:기한|마감|마감일|완료일|완료\s*기한|목표\s*일|일정|시점|기간|시작일|종료일)$")
_MARK_RE = re.compile(r"제안|가정|예시|미정|확인|필요|협의|추후|해당\s*없음|TBD|\(안\)", re.IGNORECASE)
_DATE_RE = re.compile(r"\d{2,4}\s*[-./년]\s*\d{1,2}|\d{1,2}\s*월|\d\s*분기|\d+\s*(?:일|주|개월)\s*(?:이내|안에|내)")
_SOURCE_RE = re.compile(r"^[\s>*\-]*(?:\*\*)?(?:출처|자료\s*출처|자료|Source)(?:\*\*)?\s*[:：]\s*(.+)$", re.MULTILINE | re.IGNORECASE)
_EMPTY = {"", "-", "—", "–", "N/A"}
_NEAR_CHARS = 200
MIN_SOURCE_OVERLAP = 0.5


def _flat(text: str) -> str:
    return re.sub(r"[\s,*`]", "", text).lower()


def _head(cell: str) -> str:
    return re.sub(r"\s*[(（〔\[].*$", "", cell).strip()


def find(text: str | None, evidence: str) -> list[str]:
    """지어낸 것으로 보이는 기한·담당·출처 — ["담당 '영업본부'", …]."""
    body = text or ""
    known = _flat(evidence)
    out: list[str] = []
    for head, rows in md_tables.parse(body):
        # 표 바로 앞 글에 "제안"이라고 밝혔으면 그 표는 제안이다
        at = body.find(rows[0][0]) if rows and rows[0][0] else -1
        if at > 0 and re.search(r"제안|가정", body[max(0, at - _NEAR_CHARS - len(" | ".join(head))): at]):
            continue
        for col, title in enumerate(head):
            if _MARK_RE.search(title):
                continue
            owner, due = _OWNER_RE.match(_head(title)), _DUE_RE.match(_head(title))
            if not owner and not due:
                continue
            for r in rows:
                cell = r[col].strip()
                if cell in _EMPTY or _MARK_RE.search(cell) or _flat(cell) in known:
                    continue
                if any(re.search(r"\(\s*(?:제안|가정)\s*\)", c) for c in r):  # 같은 줄에 "(제안)"이라고 밝혔다
                    continue
                if due and not _DATE_RE.search(cell):
                    continue
                if owner and all(_flat(x) in known for x in re.split(r"[,·/+&]|\s및\s", cell) if x.strip()):
                    continue
                out.append(f"{_head(title)} '{cell[:30]}'")
    for m in _SOURCE_RE.finditer(body):
        source = m.group(1).strip()
        if "확인" in source and "필요" in source:
            out.append(f"출처 '{source[:30]}'(모르면 출처 줄을 쓰지 마세요)")
        elif not _MARK_RE.search(source) and text_search.overlap(source, evidence) < MIN_SOURCE_OVERLAP:
            out.append(f"출처 '{source[:30]}'")
    return list(dict.fromkeys(out))


def problem(text: str | None, evidence: str) -> str | None:
    """다시 쓰라고 할 글(없으면 None)."""
    found = find(text, evidence)
    if not found:
        return None
    return ("요청과 앞 자료에 없는 것을 사실처럼 적었습니다: " + ", ".join(found[:8]) + " — 앞으로의 계획이면 '(제안)'이라고 밝히거나 표 머리글을 "
            "'담당(제안)'·'기한(제안)'처럼 바꾸고, 출처를 모르면 출처 줄을 빼세요")
