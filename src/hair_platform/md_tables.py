"""마크다운 표 읽기(2026-12-10) — 검토 지적 목록(`review_findings`)과 표 계산 점검(`table_checks`)이 함께 쓴다. 글만 다룬다."""

from __future__ import annotations

import re

_FENCE_RE = re.compile(r"^[ \t]*```.*?^[ \t]*```[ \t]*$", re.MULTILINE | re.DOTALL)


def _cells(line: str) -> list[str]:
    parts = re.split(r"(?<!\\)\|", line.strip().strip("|"))
    return [re.sub(r"\s+", " ", re.sub(r"[*`]+|<br\s*/?>", " ", c)).strip() for c in parts]


def parse(text: str | None, overflow: str | None = None) -> list[tuple[list[str], list[list[str]]]]:
    """[(머리글 칸, 본문 줄들)]. 코드 블록 안의 표는 빼고, 칸 수가 모자라면 빈 칸으로 채운다.
    `overflow` — 글에 '|'가 섞여 칸이 남으면 이 정규식에 맞는 머리글의 칸에 이어 붙인다(없으면 뒤를 버린다)."""
    out: list[tuple[list[str], list[list[str]]]] = []
    lines = _FENCE_RE.sub("", text or "").splitlines()
    i = 0
    while i < len(lines) - 1:
        if "|" in lines[i] and re.match(r"^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)+\|?\s*$", lines[i + 1]):
            head = _cells(lines[i])
            rows = []
            i += 2
            while i < len(lines) and lines[i].lstrip().startswith("|"):
                row = _cells(lines[i])
                extra = len(row) - len(head)
                at = next((n for n, h in enumerate(head) if overflow and re.search(overflow, h)), None)
                if extra > 0 and at is not None:
                    row[at:at + extra + 1] = [" ".join(row[at:at + extra + 1])]
                rows.append((row + [""] * len(head))[:len(head)])
                i += 1
            out.append((head, rows))
        else:
            i += 1
    return out
