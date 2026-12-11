"""문서 결과물의 합격 기준(2026-12-10, 사업 기획서 파이프라인 #22) — AI를 부르지 않고 글만 보고 판단한다.

#22의 '작성' 단계는 기획서 대신 "7개 섹션 중 5개 완성, 2개 미작성"이라는 점검표를 냈는데 통과했다. 만드는 단계에 합격 기준이
없었고(통과 기준 0%), 있더라도 A~G 점수는 이런 것을 보지 않는다. 확실한 것만 본다:

1. 쓰지 않은 부분이 있다고 스스로 밝힌다("미작성", "작성 예정").
2. 빈칸이 너무 많다("[확인 필요]", "[필요]").
3. 문서가 아니라 문서에 대한 검토·점검 결과다(요청이 검토가 아닌데).
4. 계획·요구사항이 정한 섹션이 없다.
5. 다시 쓴 원고에서 있던 섹션이 사라지거나 분량이 크게 줄었다(코드도).
6. 제목만 있고 내용이 없는 섹션이 있다(2차).
7. 표의 합계·달성률·증감률을 다시 계산하면 다르다(2차, `table_checks`).
8. 조사 자료의 이름·출처를 거의 쓰지 않았다(2차)."""

from __future__ import annotations

import re

from hair_platform import table_checks

MAX_BLANKS = 8                 # 빈칸이 이보다 많고
MAX_BLANKS_PER_1000 = 2.0      # 글 1,000자에 이보다 잦으면 불합격
MIN_KEEP_RATIO = 0.6           # 다시 쓴 원고가 앞 원고의 이만큼은 돼야 한다
MAX_LOST_HEADINGS = 0.4        # 있던 제목이 이보다 많이 사라지면 불합격
_MIN_TEXT = 400                # 이보다 짧은 글(메일 등)은 빈칸·퇴보를 보지 않는다

_BLANK_RE = re.compile(r"[\[〔(]\s*(?:확인\s*필요|필요|미정|TBD|입력\s*필요|작성\s*필요)\s*[\])〕]|\bTBD\b", re.IGNORECASE)
_UNWRITTEN_RE = re.compile(r"미작성|작성\s*예정|추후\s*작성|구조\s*템플릿|아직\s*작성(?:하지|되지)\s*않")
_REPORT_TITLE_RE = re.compile(r"(?:검토|점검|검증|평가|완성도)\s*(?:결과|보고서|보고|현황)|완성도\s*검토")
_REVIEW_WORDS_RE = re.compile(r"검토|점검|검증|평가|감사|리뷰")
_DECK_WORDS_RE = re.compile(r"발표|슬라이드|프레젠테이션|프리젠테이션|PPT|덱\b", re.IGNORECASE)
_HEADING_RE = re.compile(r"^#{1,4}\s+(.+?)\s*$", re.MULTILINE)
_HTML_HEADING_RE = re.compile(r"<h[1-4][^>]*>(.*?)</h[1-4]>", re.IGNORECASE | re.DOTALL)
_REQUIRED_RE = re.compile(r"([가-힣A-Za-z/·]+(?:\s[가-힣A-Za-z/·]+)?)\s*섹션을?\s*(?:반드시\s*)?포함")
_PLAN_ROW_RE = re.compile(r"^\|\s*S\d{1,2}\s*\|\s*([^|]+?)\s*\|", re.MULTILINE)


def wants_deck(request: str | None) -> bool:
    """요청이 발표자료를 원하나."""
    return bool(_DECK_WORDS_RE.search(request or ""))


def _plain(text: str) -> str:
    text = re.sub(r"(?is)<(style|script).*?</\1>", " ", text)
    return re.sub(r"<[^>]+>", " ", text)


def headings(text: str) -> list[str]:
    found = [*_HEADING_RE.findall(re.sub(r"(?ms)^```.*?^```", "", text)),
             *(_plain(h) for h in _HTML_HEADING_RE.findall(text))]
    return [re.sub(r"[*_`#]|^\s*(?:\d+[.)]|[A-Z]\d+[ ·:.-]+)\s*", "", h).strip() for h in found if h.strip()]


def _words(text: str) -> set[str]:
    return {w for w in re.findall(r"[가-힣A-Za-z]{2,}", text.lower()) if w not in {"섹션", "사업", "기획", "보고서", "관련", "the", "and"}}


def _overlap(a: set[str], b: set[str]) -> bool:
    """겹치는 낱말이 있나 — 조사가 붙어도("리스크"·"리스크와") 같은 말로 본다."""
    return any(x.startswith(y) or y.startswith(x) for x in a for y in b)


def required_sections(*sources: str | None) -> list[str]:
    """요구사항·계획 글이 정한 섹션 이름 — 셋이 넘을 때만(우연히 걸린 한두 개로 판단하지 않는다)."""
    for text in reversed([s for s in sources if s]):  # 계획이 요구사항보다 구체적이다
        found = list(dict.fromkeys(m.strip() for m in _PLAN_ROW_RE.findall(text)))
        if len(found) >= 3:
            return found
    for text in [s for s in sources if s]:
        found = list(dict.fromkeys(m.strip() for m in _REQUIRED_RE.findall(text)))
        if len(found) >= 3:
            return found
    return []


def missing_sections(text: str, required: list[str]) -> list[str]:
    titles = [_words(h) for h in headings(text)]
    out = []
    for name in required:
        need = _words(name)
        if need and not any(_overlap(need, t) for t in titles):
            out.append(name)
    return out


MIN_NAMES = 8            # 조사 자료에 고유한 이름이 이만큼은 있어야 본다
MIN_NAMES_USED = 0.25    # 그중 이만큼은 최종 문서에 나와야 한다
_MIN_REPORT = 3000       # 이보다 짧은 글(메일·공고)은 조사 자료 반영을 보지 않는다
_MIN_SECTION = 2         # "서울"·"정규직"처럼 짧은 답도 내용이다


def empty_sections(text: str) -> list[str]:
    """제목만 있고 내용이 없는 섹션(하위 제목이 있으면 내용이 있는 것으로 본다)."""
    text = re.sub(r"(?ms)^(```|~~~).*?^\1", "x" * 40, text or "")  # 코드·차트 블록도 내용이다
    marks = list(re.finditer(r"^(#{2,4})\s+(.+?)\s*$", text, re.MULTILINE))
    out = []
    for m, nxt in zip(marks, [*marks[1:], None][:len(marks)], strict=True):
        if nxt is not None and len(nxt.group(1)) != len(m.group(1)):
            continue  # 하위 제목이 있거나, 여러 사람 글을 이어 붙인 이름표('### AA' 뒤에 '# 설계')다
        body = re.sub(r"[\s|:*_>-]+", "", _BLANK_RE.sub("", text[m.end(): nxt.start() if nxt else len(text)]))
        if len(body) < _MIN_SECTION:
            out.append(re.sub(r"[*_`]", "", m.group(2)).strip())
    return out


def _names(text: str) -> set[str]:
    return {w.lower() for w in re.findall(r"(?<![A-Za-z])[A-Z][A-Za-z0-9&]{3,}", re.sub(r"https?://\S+", " ", text or ""))}


def unused_materials(text: str, request: str, requirements: str | None, materials: list[str]) -> bool:
    """조사 자료에만 나오는 고유한 이름(기관·제품·제도)을 거의 쓰지 않았나."""
    names = _names("\n".join(materials)) - _names(request) - _names(requirements or "")
    if len(names) < MIN_NAMES or len(text) < _MIN_REPORT:
        return False
    return len(names & _names(text)) / len(names) < MIN_NAMES_USED


def problems(text: str, request: str = "", sources: tuple[str | None, ...] = (), previous: str | None = None,
             materials: list[str] | None = None) -> list[str]:
    """이 문서를 통과시키면 안 되는 이유들(없으면 빈 목록)."""
    body = _plain(text or "")
    size = len(re.sub(r"\s+", "", body))
    out: list[str] = []
    titles = headings(text or "")
    if titles and _REPORT_TITLE_RE.search(titles[0]) and not _REVIEW_WORDS_RE.search(request):
        out.append(f"요청한 문서가 아니라 문서에 대한 검토 결과입니다(\"{titles[0][:40]}\") — 검토 의견·완성도 현황은 쓰지 말고 문서 자체를 쓰세요")
    unwritten = _UNWRITTEN_RE.findall(body)
    if len(unwritten) >= 2 or any(_UNWRITTEN_RE.search(h) for h in titles):
        out.append(f"쓰지 않은 부분이 있습니다(\"{unwritten[0] if unwritten else '미작성'}\" {len(unwritten)}곳) — 모든 섹션을 실제 내용으로 채우세요")
    blanks = len(_BLANK_RE.findall(body))
    if size >= _MIN_TEXT and blanks > MAX_BLANKS and blanks / size * 1000 > MAX_BLANKS_PER_1000:
        out.append(f"빈칸이 너무 많습니다(\"[확인 필요]\" 등 {blanks}곳) — 앞 단계 자료에 있는 사실로 채우고, 없으면 합리적으로 가정해 "
                   "\"(가정)\"이라고 밝히세요. 꼭 사람이 확인할 것만 문서 끝에 한 번 모아 적으세요")
    missing = missing_sections(text or "", required_sections(*sources))
    if missing:
        out.append("있어야 할 섹션이 없습니다(" + ", ".join(missing[:6]) + ")")
    empty = empty_sections(text or "")
    if len(empty) >= 3 or any(missing_sections(f"## {h}", [r]) == [] for h in empty for r in required_sections(*sources)):
        out.append("제목만 있고 내용이 없는 섹션이 있습니다(" + ", ".join(empty[:5]) + ")")
    out.extend(table_checks.problems(text))
    if unused_materials(body, request, sources[0] if sources else None, materials or []):
        out.append("앞 단계에서 조사한 자료(기관·제품·제도 이름과 수치)를 거의 쓰지 않았습니다 — 조사 자료의 사실과 출처를 근거로 쓰세요")
    out.extend(regressions(text or "", previous))
    return out


def regressions(text: str, previous: str | None) -> list[str]:
    """다시 쓰면서 나빠진 것 — 분량이 크게 줄거나 있던 제목이 사라짐."""
    if not previous:
        return []
    before, after = len(_plain(previous).strip()), len(_plain(text).strip())
    if before < _MIN_TEXT * 2:
        return []
    out = []
    if after < before * MIN_KEEP_RATIO:
        out.append(f"다시 쓰면서 분량이 크게 줄었습니다({before:,}자 → {after:,}자) — 앞 원고의 내용을 빼지 말고 고칠 곳만 고치세요")
    old = [h for h in dict.fromkeys(headings(previous)) if _words(h)]
    now = [_words(h) for h in headings(text)]
    lost = [h for h in old if not any(_overlap(_words(h), t) for t in now)]
    if len(old) >= 4 and len(lost) / len(old) > MAX_LOST_HEADINGS:
        out.append("앞 원고에 있던 섹션이 사라졌습니다(" + ", ".join(lost[:5]) + ")")
    return out


def check(text: str, request: str = "", sources: tuple[str | None, ...] = (), previous: str | None = None, code: bool = False,
          materials: list[str] | None = None) -> dict:
    """Gate 형식 결과. 코드는 퇴보만 본다."""
    found = regressions(text, previous) if code else problems(text, request, sources, previous, materials)
    return {"score": 0.0 if found else 1.0, "status": "fail" if found else "pass", "passed": not found, "not_measured": False,
            "problems": found, "reason": " / ".join(found)}
