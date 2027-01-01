"""한국어 산출물 언어 품질 검사 + 자동 교정 1회.

사용자 요청(2026-11-20, "1번부터 진행" — 직전 분석의 "저장 직전 언어 품질
검사 + 자동 교정"). 실측: 로컬 모델(Ornith 35B, Qwen 계열)이 한국어 발표자료·
제안서에 중국어("3个月内", "竞争", "组织", "统一的")를 섞었고, 스킬 제약사항에
"중국어·한자 문자를 섞지 않는다"를 넣은 뒤에도 세 번 연속 재발했다 — 프롬프트
규칙만으로는 막히지 않는다. 깨진 글자(U+FFFD, "옮�니다")도 함께 나왔다.

동작:
1. **검사** — 화면에 보이는 텍스트만 본다(HTML은 텍스트 노드, 마크다운은
   코드블록 밖). 한자(CJK 통합 한자)·일본어 가나·깨진 글자(U+FFFD)를 찾는다.
   한국어가 주인 응답일 때만 검사한다(사용자가 중국어 답을 원한 경우 제외).
2. **교정** — 문제가 있는 문장만 모아 같은 모델에 한 번 다시 써 달라고 요청하고,
   원문에서 그 문장만 바꾼다(HTML 구조·나머지 내용은 그대로). 문제없으면 호출
   자체가 없다.
3. **안전** — 교정이 실패하거나 결과가 이상하면(개수 불일치, 교정본에도 문제가
   남음) 그 문장은 원문 그대로 둔다. 응답 자체를 실패시키지 않는다.
"""

from __future__ import annotations

import json
import os
import re
from collections.abc import Callable
from typing import overload
from hair_platform import diagnostics  # 삼킨 오류 기록(2026-12-02)
from hair_platform import work  # 사람이 작업 목록에서 중단했다는 신호는 삼키지 않는다(2026-12-21)

_HAN_RE = re.compile(r"[㐀-䶿一-鿿豈-﫿぀-ヿ]")
_HANGUL_RE = re.compile(r"[가-힣]")
# 베트남어 전용 문자(2026-11-21 실측 — 발표자료에 "tiết약"(절약)이 섞였다). 베트남어 성조
# 확장 블록(U+1EA0–U+1EF9)과 베트남어에만 쓰는 ă·đ·ơ·ư만 잡는다 — é·ü 같은 일반 라틴
# 악센트(café, Müller)는 한국어 문서에도 정상적으로 나올 수 있어 넣지 않는다.
_VIET = "\u1ea0-\u1ef9\u0102\u0103\u0110\u0111\u01a0\u01a1\u01af\u01b0"
_ISSUE_RE = re.compile("[㐀-䶿一-鿿豈-﫿぀-ヿ�" + _VIET + "]")

_SKIP_BLOCKS_RE = re.compile(
    r"<(style|script|code|pre)\b[^>]*>.*?</\1\s*>", re.DOTALL | re.IGNORECASE
)
_HTML_TEXT_NODE_RE = re.compile(r">([^<>]+)<")
_FENCE_RE = re.compile(r"```.*?(?:```|\Z)", re.DOTALL)
_INLINE_CODE_RE = re.compile(r"`[^`\n]+`")

_MAX_SEGMENTS = 40
_MAX_SEGMENT_CHARS = 400

REPAIR_SYSTEM = (
    "당신은 한국어 교정자입니다. 주어진 문장 목록에서 중국어·한자·일본어 문자, 베트남어 문자"
    "(예: tiết약 → 절약), 깨진 문자(�)를 "
    "문맥에 맞는 자연스러운 한국어로 바꿉니다. 그 외의 단어·수치·고유명사·영문·기호·문장 구조는 "
    "그대로 둡니다. 설명 없이 JSON 문자열 배열 하나만, 입력과 같은 개수·같은 순서로 출력합니다."
)


def enabled(conn=None, actor_id: int | None = None) -> bool:
    """한국어 결과물 전용 교정 — 조직 결과물 언어가 한국어일 때만(2026-11-22). 다른 언어로 일하는
    조직에서 켜 두면 일본어·중국어 결과물을 한국어로 바꿔 망가뜨린다.

    부서별 예외(2027-01-01, 사용성 개선 제안) — 개발·연구처럼 영어 전문용어를 자연스럽게 섞어 쓰는
    부서를 admin이 예외로 등록하면(`org_policy.set_language_qa_exempt_departments`) 그 부서 소속
    actor의 결과물은 교정하지 않는다. `conn`·`actor_id`를 둘 다 받았을 때만 부서를 조회한다(둘 중
    하나라도 없으면 기존과 같이 조직 전체 설정만 본다)."""
    from hair_platform import org_policy

    if org_policy.output_language() != org_policy.DEFAULT_OUTPUT_LANGUAGE:
        return False
    if os.environ.get("HAIR_LANGUAGE_QA", "1") == "0":
        return False
    if conn is not None and actor_id is not None and org_policy.language_qa_exempt_departments():
        row = conn.execute(
            "SELECT department FROM human_pool WHERE user_id = ? AND department IS NOT NULL "
            "AND TRIM(department) != '' ORDER BY department DESC LIMIT 1",
            (actor_id,),
        ).fetchone()
        if row and org_policy.is_language_qa_exempt(row[0]):
            return False
    return True


def _is_html(text: str) -> bool:
    head = text.lstrip()[:200].lower()
    return head.startswith(("<!doctype html", "<html")) or "<main" in text[:2000]


def _visible_segments(text: str) -> list[str]:
    """교정 대상 후보 — 화면에 보이는 텍스트 조각(HTML 텍스트 노드 또는 줄). 문제가 코드 안에만
    있는 줄을 거르는 "검사용" 사본이라 인라인 코드를 지운다 — 반환값을 그대로 교체에 쓰면 안 된다
    (`_raw_segments()` 참고)."""
    if _is_html(text):
        visible = _SKIP_BLOCKS_RE.sub("<x>", text)
        return [m.group(1) for m in _HTML_TEXT_NODE_RE.finditer(visible)]
    visible = _INLINE_CODE_RE.sub(" ", _FENCE_RE.sub("\n", text))
    return visible.splitlines()


def _raw_segments(text: str) -> list[str]:
    """`_visible_segments()`와 줄 수·순서가 같은, 인라인 코드를 지우지 않은 원문 줄 — 실제 교체는
    항상 이걸 써야 한다(2026-12-16 실측 — "AI업계동향布里핑 스킬을... 검색 도구(`TAVILY_API_KEY`)를..."
    처럼 인라인 코드가 있는 줄은, 검사용 사본(코드 자리가 빈 칸)을 그대로 교정해 돌려줘도 원문에는
    그 빈 칸이 없어 `text.replace(원문 조각, 교정본)`이 조용히 실패했다 — 그런데도 "고쳤다"고
    보고됐다: `str.replace()`가 못 바꿔도 예외를 안 내고 그대로 돌려주기 때문이다)."""
    if _is_html(text):
        return _visible_segments(text)  # 텍스트 노드는 원문과 같다(코드는 별도 태그로 이미 빠짐)
    return _FENCE_RE.sub("\n", text).splitlines()


def is_mostly_korean(text: str) -> bool:
    body = " ".join(_visible_segments(text))
    hangul = len(_HANGUL_RE.findall(body))
    han = len(_HAN_RE.findall(body))
    return hangul >= 30 and han <= hangul * 0.2


def find_issue_segments(text: str | None) -> list[str]:
    """문제(한자·가나·깨진 글자)가 있는 보이는 텍스트 조각 — 중복 제거, 순서 유지.
    한국어가 주인 텍스트가 아니면 빈 목록."""
    if not text or not _ISSUE_RE.search(text) or not is_mostly_korean(text):
        return []
    seen: list[str] = []
    # 인라인 코드가 없는 줄에서는 두 분할 결과가 글자 그대로 같다 — `_INLINE_CODE_RE`가 줄바꿈을
    # 포함하지 않아(`` `[^`\n]+` ``) 줄 수가 항상 같다(`strict=True`로 어긋나면 바로 드러난다).
    for check, raw in zip(_visible_segments(text), _raw_segments(text), strict=True):
        raw = raw.strip()
        if raw and _ISSUE_RE.search(check) and raw not in seen:
            seen.append(raw)
    return seen


# 작업 독백 제거(2026-11-26, 개선 계획 1-4 — 인사 파이프라인 실측: 한국어 결과물에 "Now I'll run the announcement
# text through the checker."가 그대로 남았다). 로컬 모델이 도구를 부르기 전후의 영어 혼잣말을 결과물에 흘린다.
# 번역하면 "이제 점검기로 확인하겠습니다" 같은 독백이 남을 뿐이라 **줄째 지운다**. 오탐을 막는 조건: 한국어가 주인
# 결과물, 코드 블록·표·인용 밖, 한글이 한 글자도 없는 줄, 전형적인 작업 독백 시작 표현으로 시작, 400자 이하.
# 일반 영어 문장(인용·태그라인·고유명사)은 건드리지 않는다. LLM 호출 없음.
_NARRATION_RE = re.compile(
    r"^(?:now,?\s+(?:i(?:'ll|’ll| will| am going to|'m going to)|let(?:'s| me))|let me\b|let's\b|i'll\b|i’ll\b|"
    r"i will (?:now |first |next )?(?:run|check|use|call|write|create|draft|review|verify|start|begin|look|analy[sz]e|"
    r"go|make|put|pass|apply|fix|update|summari[sz]e|compile|prepare)\b|i(?:'m| am) going to\b|"
    r"(?:first|next|then|finally),? i(?:'ll| will| need to| should)\b|i need to\b|i should\b|"
    r"okay[,.!]|ok,|alright[,.!]|sure[,.!]|here(?:'s| is) (?:my|the) (?:draft|plan|analysis|answer|result)\b)",
    re.IGNORECASE,
)


@overload
def strip_narration(text: str) -> tuple[str, int]: ...
@overload
def strip_narration(text: None) -> tuple[None, int]: ...
def strip_narration(text: str | None) -> tuple[str | None, int]:
    """한국어 결과물에서 영어 작업 독백 줄을 지운다. `(결과, 지운 줄 수)`."""
    if not text or _is_html(text) or not is_mostly_korean(text):
        return text, 0
    out: list[str] = []
    removed = 0
    in_fence = False
    for line in text.split("\n"):
        stripped = line.strip()
        if stripped.startswith("```"):
            in_fence = not in_fence
            out.append(line)
            continue
        if (not in_fence and stripped and len(stripped) <= 400 and not stripped.startswith(("|", ">", "#"))
                and not _HANGUL_RE.search(stripped) and _NARRATION_RE.match(stripped)):
            removed += 1
            continue
        out.append(line)
    if not removed:
        return text, 0
    return re.sub(r"\n{3,}", "\n\n", "\n".join(out)), removed


def _parse_json_list(raw: str, expected: int) -> list[str] | None:
    raw = raw.strip()
    fence = re.search(r"```(?:json)?\s*(.*?)```", raw, re.DOTALL)
    if fence:
        raw = fence.group(1).strip()
    start, end = raw.find("["), raw.rfind("]")
    if start < 0 or end <= start:
        return None
    try:
        data = json.loads(raw[start : end + 1])
    except json.JSONDecodeError:
        return None
    if not isinstance(data, list) or len(data) != expected or not all(isinstance(x, str) for x in data):
        return None
    return data


@overload
def repair(text: str, call: Callable[[str, str], str]) -> tuple[str, dict]: ...
@overload
def repair(text: None, call: Callable[[str, str], str]) -> tuple[None, dict]: ...
def repair(text: str | None, call: Callable[[str, str], str]) -> tuple[str | None, dict]:
    """문제 문장을 `call(system, prompt)`로 한 번 교정한다. `(교정된 텍스트,
    보고)`를 돌려준다 — 보고: found(발견 조각 수)·fixed(교정 반영 수)·
    remaining(교정 후에도 남은 조각 수)·error(호출/해석 실패 사유)."""
    report = {"found": 0, "fixed": 0, "remaining": 0, "error": None}
    segments = find_issue_segments(text)
    if not segments or text is None:
        return text, report
    segments = [s for s in segments if len(s) <= _MAX_SEGMENT_CHARS][:_MAX_SEGMENTS]
    report["found"] = len(segments)
    if not segments:
        return text, report
    # 실측(2026-11-20): 11문장을 한 번에 주면 로컬 모델이 앞의 2문장만 고치고
    # 나머지는 그대로 복사했다 — 3문장씩 나눠 요청한다(사고 과정 끈 Ollama 기준
    # 묶음당 약 1초).
    corrections: dict[str, str] = {}
    errors: list[str] = []
    for start in range(0, len(segments), _BATCH_SIZE):
        batch = segments[start : start + _BATCH_SIZE]
        prompt = "다음 문장들을 교정하세요:\n" + json.dumps(batch, ensure_ascii=False)
        try:
            fixed = _parse_json_list(call(REPAIR_SYSTEM, prompt), len(batch))
        except work.WorkCancelled:  # 사람이 작업 목록에서 중단한 것 — "교정 실패"로 삼키지 않는다(2026-12-21)
            raise
        except Exception as exc:  # noqa: BLE001 — 교정 실패가 응답을 막으면 안 된다
            errors.append(f"call_failed: {exc}"[:200])
            continue
        if fixed is None:
            errors.append("unparseable_response")
            continue
        for original, corrected in zip(batch, fixed, strict=True):
            corrections[original] = corrected.strip()

    def acceptable(original: str, candidate: str) -> bool:
        # 비었거나, 문제가 남았거나, 원문과 너무 다르면(길이 2배 이상 차이 —
        # 문장을 통째로 새로 쓴 경우) 받지 않는다.
        return (
            bool(candidate)
            and not _ISSUE_RE.search(candidate)
            and 0.5 <= len(candidate) / max(len(original), 1) <= 2.0
        )

    chosen: dict[str, str] = {}
    leftover: list[str] = []
    for original in segments:
        # 후보 순서: 모델이 스스로 고친 교정(+사전 보정) → 원문에 사전 보정만 → 아래 조각 교정.
        # 모델 교정에 문제 글자가 그대로 남았으면(= 모델이 못 고침) 그 판본은 쓰지 않는다 — 2026-11-25
        # 실측: 한자는 그대로 두고 다른 곳("가장" → "가 가장")만 망가뜨린 판본이 사전 보정으로 통과했다.
        model_fix = corrections.get(original)
        candidates = [_apply_known_fixes(model_fix)] if model_fix and not _ISSUE_RE.search(model_fix) else []
        candidates.append(_apply_known_fixes(original))
        corrected = next((c for c in candidates if acceptable(original, c)), None)
        if corrected is None:
            leftover.append(original)
        else:
            chosen[original] = corrected
    if leftover:
        chosen.update(_repair_fragments(leftover, call, errors))

    out = text
    for original in segments:
        corrected = chosen.get(original)
        if corrected is None or not acceptable(original, corrected):
            report["remaining"] += 1
            continue
        if original != corrected:
            # `str.replace()`는 못 바꿔도 예외 없이 원문을 그대로 돌려준다 — 실제로 바뀌었는지
            # 확인하지 않으면 "교체 안 됨"을 "고쳤다"고 보고하게 된다(2026-12-16 실측).
            new_out = out.replace(original, corrected)
            if new_out == out:
                report["remaining"] += 1
                continue
            out = new_out
            report["fixed"] += 1
    if errors:
        report["error"] = errors[0]
    return out, report


_BATCH_SIZE = 3

# 조각 교정(2026-11-25 실측 — 계약서·영업 파이프라인 최종 검토): 긴 문장 속에 "全覆盖"·"出具"처럼 짧은
# 한자가 한두 개 섞이면 로컬 모델이 문장 전체를 그대로 복사해 돌려줬다(교정 0건). 문장 교정 뒤에도 남은
# 줄은 문제 글자 덩어리만 앞뒤 문맥과 함께 보내 "그 자리에 넣을 한국어"만 받는다(실측 0.9초, 3/3 교정).
_ISSUE_RUN_RE = re.compile("[\\u3400-\\u4dbf\\u4e00-\\u9fff\\uf900-\\ufaff\\u3040-\\u30ff" + _VIET + "]+")  # 이스케이프로 — 호환 한자(U+F900)가 편집 중 U+8C48로 정규화되면 한글까지 잡는다
_FRAGMENT_BATCH = 12
FRAGMENT_SYSTEM = (
    "당신은 한국어 교정자입니다. 한국어 문장 속에 잘못 섞인 중국어·일본어·한자 표현 목록을 받습니다. "
    '각 항목의 "표현"만 한국어로 바꿀 말을 냅니다 — "앞" + 바꾼 말 + "뒤"를 이어 읽었을 때 자연스러운 '
    '한국어 문장이 되어야 하고, "앞"·"뒤"에 이미 있는 조사·어미를 다시 넣지 않습니다(예: 앞 "요청을 ", '
    '표현 "处理", 뒤 "했다" → "처리"). 설명 없이 JSON 문자열 배열 하나만, 입력과 같은 개수·같은 순서로 '
    "출력합니다."
)


def _repair_fragments(lines: list[str], call: Callable[[str, str], str], errors: list[str]) -> dict[str, str]:
    """문장 교정이 실패한 줄의 문제 글자 덩어리만 바꾼다. `{원래 줄: 바꾼 줄}`(바꾼 것만)."""
    items: list[tuple[str, int, int]] = []  # (줄, 시작, 끝)
    for line in lines:
        items.extend((line, m.start(), m.end()) for m in _ISSUE_RUN_RE.finditer(line))
    replacement: dict[tuple[str, int, int], str] = {}
    for start in range(0, len(items), _FRAGMENT_BATCH):
        batch = items[start : start + _FRAGMENT_BATCH]
        payload = [{"표현": line[a:b], "앞": line[max(0, a - 20):a], "뒤": line[b:b + 12]} for line, a, b in batch]
        try:
            fixed = _parse_json_list(call(FRAGMENT_SYSTEM, "바꿀 표현:\n" + json.dumps(payload, ensure_ascii=False)), len(batch))
        except Exception as exc:  # noqa: BLE001 — 교정 실패가 응답을 막으면 안 된다
            errors.append(f"fragment_call_failed: {exc}"[:200])
            continue
        if fixed is None:
            errors.append("fragment_unparseable_response")
            continue
        for key, new in zip(batch, fixed, strict=True):
            new = new.strip()
            run_len = key[2] - key[1]
            if new and not _ISSUE_RE.search(new) and len(new) <= 3 * run_len + 6:
                replacement[key] = new
    out: dict[str, str] = {}
    for line in lines:
        keys = sorted((k for k in replacement if k[0] == line), key=lambda k: k[1], reverse=True)
        fixed_line = line
        for _, a, b in keys:  # 뒤에서부터 바꿔 앞 위치가 밀리지 않게
            fixed_line = fixed_line[:a] + replacement[(line, a, b)] + fixed_line[b:]
        fixed_line = _apply_known_fixes(fixed_line)
        if fixed_line != line:
            out[line] = fixed_line
    return out

# 모델이 교정하지 못하고 남긴 흔한 중국어 누출어의 결정적 대체(실측 기반, 긴 것부터).
# 모델 교정이 우선이고, 이 사전은 그래도 남은 조각에만 적용된다.
_KNOWN_FIXES: tuple[tuple[str, str], ...] = (
    ("个月内", "개월 내"),
    ("个月", "개월"),
    ("竞争", "경쟁"),
    ("組織", "조직"),
    ("组织", "조직"),
    ("统一的", "통일된"),
    ("统一", "통일"),
    ("个人", "개인"),
    ("自动生成", "자동 생성"),
    ("自动", "자동"),
    ("生成", "생성"),
    # 2026-11-21 보강 — 기획서 5회 반복 A/B(20건)에서 실제로 나온 누출어. 문맥 없이
    # 바꿔도 뜻이 분명한 단어만 넣는다("低"·"正"처럼 한 글자 치환이 문장을 어색하게
    # 만드는 것은 넣지 않고 모델 교정에 맡긴다). 긴 것부터.
    ("总投资", "총투자"),
    ("投资", "투자"),
    ("经济性", "경제성"),
    ("覆盖率", "커버리지"),
    ("运营", "운영"),
    ("運營", "운영"),
    ("节省", "절감"),
    ("節省", "절감"),
    ("资料", "자료"),
    ("資料", "자료"),
    ("语义", "의미"),
    ("語義", "의미"),
    ("向量", "벡터"),
    ("以内", "이내"),
    ("本部", "본부"),
    ("搜索", "검색"),
    ("事项", "사항"),
    ("事項", "사항"),
    ("现有", "기존"),
    ("現有", "기존"),
    ("分级", "등급"),
    ("续费", "갱신 비용"),
    ("变动", "변동"),
    ("變動", "변동"),
    ("回収", "회수"),
    ("回수", "회수"),
    # 2026-11-25 — 계약서·영업 파이프라인 최종 검토 실측.
    ("全覆盖", "모두 반영"),
    ("出具", "산출"),
    ("表述", "표현"),
    ("表", "표"),
    ("库", "저장소"),
    # 베트남어 누출(2026-11-21 발표자료 실측) — "tiết kiệm"(절약)의 앞 음절이 한글과 섞였다.
    ("tiết kiệm", "절약"),
    ("tiết약", "절약"),
    # 2026-12-25·26 — 제안서 파이프라인 품질 테스트 실측, 두 번 서로 다른 재실행에서 "요구사항
    # ... 모두 __한다"의 __ 자리가 베트남어+한자 혼합으로 두 번 다르게 깨졌다(같은 자리,
    # 다른 글자). "답한다"가 아니라 자연스러운 "충족한다"로 바꾼다.
    ("답áp답", "충족"),
    ("đáp应", "충족"),
)


def _apply_known_fixes(text: str) -> str:
    for src, dst in _KNOWN_FIXES:
        # 모델이 한글 첫 음절을 쓰고 이어서 같은 뜻의 한자를 붙인 경우("총总投资",
        # "경竞争사")는 그 음절까지 함께 바꿔 "총총투자"·"경경쟁사" 같은 중복을 막는다.
        text = re.sub(f"{re.escape(dst[0])}?{re.escape(src)}", dst, text)
    # 모델이 한글 첫 음절을 쓰고 이어서 같은 뜻의 한자를 붙인 경우("경竞争사" →
    # "경경쟁사")의 중복 음절을 정리한다.
    return re.sub(r"(경)경쟁", r"경쟁", text).replace("3 개월", "3개월")


_OLLAMA_REPAIR_TIMEOUT_SECONDS = 120.0


def helper_target(provider: str | None, model: str | None) -> tuple[str | None, str | None]:
    """보조 호출(언어·수치 교정)을 보낼 모델 — admin이 보조 작업 모델을 정해 두면 그 모델,
    아니면 본 작업 모델 그대로(2026-11-24, P0-2: 로컬 대형 모델 하나를 모든 호출이 기다리던 문제)."""
    from hair_platform import model_options

    return model_options.auxiliary_model() or (provider, model)


def _call(provider: str, model: str, system: str, prompt: str) -> str:
    """교정 호출. Ollama는 사고 과정(thinking)을 끄고 짧은 타임아웃으로 직접
    호출한다 — 실측(2026-11-20, Ornith 35B 추론형 모델): 공통 `llm.call_llm()`
    (사고 과정 켜짐)로는 11문장 교정에 18분 15초가 걸리고 형식이 깨져 한 문장도
    반영되지 못했다. 같은 요청을 `think: false`로 보내면 1초에 정확한 JSON이
    나왔다. 다른 provider는 공통 호출을 그대로 쓴다."""
    if provider != "ollama":
        from hair_platform import llm

        return llm.call_llm(provider, model, system, prompt)
    import httpx

    # `think: false`는 특정 모델용 설정이 아니라 "기계적 교정에는 추론 단계를
    # 쓰지 않는다"는 작업 정책이다 — 실측(2026-11-21): 추론형 모델(Ornith)은 사고
    # 과정이 꺼지고, 추론 기능이 없는 모델(exaone3.5)은 오류 없이 무시한다(오류는
    # think=true를 지원하지 않는 모델에 보낼 때만 난다). `think` 필드를 모르는
    # 옛 Ollama가 400을 주면 그 필드 없이 한 번 다시 보낸다. 샘플링은 교정 작업에
    # 맞춰 temperature 0만 쓰고, 모델별 옵션은 모델 목록 값을 따른다.
    base_url = os.environ.get("OLLAMA_BASE_URL", "http://localhost:11434")
    from hair_platform import model_options

    body = {
        "model": model,
        "stream": False,
        "think": False,
        "options": {**model_options.for_model("ollama", model), "temperature": 0},
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": prompt},
        ],
    }
    # 모델 자리를 거친다(2026-12-06, 작업 목록 점검) — 이 다듬기 호출만 Ollama를 직접 불러, 같은 모델의 동시 호출 상한을
    # 건너뛰고 "⏳ 작업" 목록에도 안 보였다(본 생성 직후 같은 대형 모델에 한 번 더 생성하는데 아무 표시가 없었다).
    from hair_platform import llm_gate

    with llm_gate.slot("ollama", model):
        resp = httpx.post(f"{base_url}/api/chat", json=body, timeout=_OLLAMA_REPAIR_TIMEOUT_SECONDS)
        if resp.status_code == 400 and "think" in resp.text:
            body.pop("think")
            resp = httpx.post(
                f"{base_url}/api/chat", json=body, timeout=_OLLAMA_REPAIR_TIMEOUT_SECONDS
            )
    resp.raise_for_status()
    return resp.json()["message"]["content"]


@overload
def repair_output(
    conn, text: str, provider: str | None, model: str | None, actor_id: int, where: str, evidence: str | None = None
) -> str: ...


@overload
def repair_output(
    conn, text: None, provider: str | None, model: str | None, actor_id: int, where: str, evidence: str | None = None
) -> None: ...


def repair_output(
    conn,
    text: str | None,
    provider: str | None,
    model: str | None,
    actor_id: int,
    where: str,
    evidence: str | None = None,
) -> str | None:
    """응답 경로용 래퍼 — 같은 provider/model로 한 번 교정하고, 발견이 있었으면
    감사로그(`language_qa_repaired`)를 남긴다. 어떤 예외도 밖으로 내보내지 않는다.
    영어 작업 독백 줄은 LLM 없이 먼저 지운다(2026-11-26, 개선 계획 1-4).

    사전에 없는 낱말 교정(2026-12-06 평가 실측 — 영업 제안 메일의 "품질검스")도 여기서 한다. 지금까지는
    파이프라인 단계만 `korean_lexicon.repair_words`를 거쳐, 대화·단독 실행·결과물·Agent 테스트에는 지어낸
    낱말이 그대로 남았다. `evidence`(요청·근거 자료)에 나온 낱말은 고치지 않는다."""
    if not enabled(conn, actor_id):
        return text
    text, narration_removed = strip_narration(text)
    if narration_removed:
        try:
            from hair_platform import audit

            audit.record(conn, actor_id, "language_qa_narration_removed", "language_qa", None,
                         after={"where": where, "lines": narration_removed})
            conn.commit()
        except Exception as _exc:  # noqa: BLE001, S110
            diagnostics.swallowed("language_qa.repair_output", _exc)
    provider, model = helper_target(provider, model)  # 보조 작업 모델(있으면)
    if not provider or not model or text is None:
        return text
    if find_issue_segments(text):
        text = _repair_scripts(conn, text, provider, model, actor_id, where)
    return _repair_words(conn, text, provider, model, actor_id, where, evidence)


def _repair_scripts(conn, text: str, provider: str, model: str, actor_id: int, where: str) -> str:
    """한자·가나·베트남 문자·깨진 글자 교정 1회."""
    from hair_platform import (  # 지연 import — 순수 검사 함수는 의존성 없이 테스트
        audit,
        progress,
    )

    progress.report("언어 품질 교정 중")

    repaired, report = repair(text, lambda system, prompt: _call(provider, model, system, prompt))
    report = {**report, "model": f"{provider}/{model}"}
    try:
        audit.record(
            conn,
            actor_id,
            "language_qa_repaired",
            "language_qa",
            None,
            after={"where": where, **report},
        )
        conn.commit()
    except Exception as _exc:  # noqa: BLE001, S110 — 감사 기록 실패가 응답을 막으면 안 된다
        diagnostics.swallowed("language_qa.repair_output", _exc)
    return repaired


def _repair_words(conn, text: str, provider: str, model: str, actor_id: int, where: str, evidence: str | None) -> str:
    """사전에 없는 낱말 교정(`korean_lexicon.repair_words`). 걸린 낱말이 없으면 모델을 부르지 않는다. 실패하면 원문."""
    from hair_platform import korean_lexicon, progress

    def _word_call(system: str, prompt: str) -> str:
        progress.report("낱말 교정 중")
        return _call(provider, model, system, prompt)

    try:
        repaired, changes = korean_lexicon.repair_words(text, evidence, _word_call)
    except work.WorkCancelled:  # 사람이 작업 목록에서 중단한 것 — "교정 실패"로 삼키지 않는다(2026-12-21)
        raise
    except Exception as _exc:  # noqa: BLE001 — 교정 실패는 원문 유지
        diagnostics.swallowed("language_qa.repair_words", _exc)
        return text
    if changes:
        try:
            from hair_platform import audit

            audit.record(conn, actor_id, "lexicon_repaired", "language_qa", None,
                         after={"where": where, "changes": changes, "model": f"{provider}/{model}"})
            conn.commit()
        except Exception as _exc:  # noqa: BLE001, S110 — 감사 기록 실패가 응답을 막으면 안 된다
            diagnostics.swallowed("language_qa.repair_words", _exc)
    return repaired
