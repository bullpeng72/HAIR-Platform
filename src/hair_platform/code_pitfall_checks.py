"""구현 코드의 흔한 결함을 기계적으로 뽑는 정적 점검(2026-12-25, 파이프라인 품질 테스트 실측 —
제안 C3, 구현 단계 자가 실행/shift-left).

`reference_pipeline_seeds.IMPLEMENTATION_INSTRUCTION`이 두 가지 흔한 실수를 피하라고 지시해도
(① 사용자 입력을 HTML 속성·innerHTML에 그대로 이어붙이기 — XSS, ② crypto.randomUUID()처럼 모든
환경에 있다고 보장 못 하는 브라우저 API를 가드 없이 쓰기) 실측에서 모델이 글 몸통엔 지켰지만
속성값에는 놓치는 식으로 계속 재현됐다. 브라우저에서 실제로 실행해 봐서는 둘 다 못 잡는다 —
①은 화면이 깨지지 않고 조용히 취약점만 남고, ②는 테스트 환경(최신 헤드리스 Chromium)엔 그
API가 있어서 재현되지 않는다(`browser_check.py`).

정규식 기반이라 오탐·누락이 있을 수 있어 차단 Gate로 쓰지 않는다 — "코드 검증" 단계(구현 단계로
되돌아가는 검토 단계)에 참고 정보로만 준다(`stage_checks.context()`), `stage_checks.unverified_
figures()`와 같은 자리에 같은 원칙으로."""

from __future__ import annotations

import re

_ATTR_INJECTION_RE = re.compile(
    r"\.setAttribute\s*\(\s*[\"'][\w-]+[\"']\s*,\s*([^)]+)\)"
    r"|\.(?:innerHTML|outerHTML)\s*=\s*([^;\n]+)"
)
_SAFE_CALL_RE = re.compile(r"\b(?:escapeHtml|escape_html|encodeURIComponent|sanitize|DOMPurify)\s*\(")
_CONCAT_RE = re.compile(r"[\"']\s*\+\s*\w|\w\s*\+\s*[\"']|\$\{[^}]+\}")


def find_attribute_injection(code: str) -> list[str]:
    """사용자 입력을 HTML 속성·innerHTML/outerHTML에 그대로 이어붙이는(XSS) 후보 — 문자열 리터럴만
    쓰거나 이스케이프 함수를 거친 것은 뺀다."""
    out: list[str] = []
    for m in _ATTR_INJECTION_RE.finditer(code or ""):
        value = m.group(1) or m.group(2) or ""
        if _CONCAT_RE.search(value) and not _SAFE_CALL_RE.search(value):
            snippet = m.group(0).strip()[:120]
            if snippet not in out:
                out.append(snippet)
    return out[:5]


# 모든 환경에 있다고 보장 못 하는 브라우저 API. 필요해지면 늘린다.
FRAGILE_APIS = ["crypto.randomUUID", "navigator.clipboard", "structuredClone"]
_GUARD_WINDOW = 200  # 호출 앞 이만큼 안에 가드(typeof·조건문·try)가 있으면 안전하다고 본다


def find_unguarded_fragile_apis(code: str) -> list[str]:
    """존재가 보장되지 않는 브라우저 API를 가드(typeof·if·try) 없이 쓰는 후보."""
    text = code or ""
    out: list[str] = []
    for api in FRAGILE_APIS:
        base = api.split(".")[0]
        call_re = re.compile(re.escape(api) + r"\s*\(")
        guard_re = re.compile(r"typeof\s+" + re.escape(base) + r"|try\s*\{|if\s*\([^)]*" + re.escape(api) + r"|" + re.escape(api) + r"\s*&&")
        for m in call_re.finditer(text):
            window = text[max(0, m.start() - _GUARD_WINDOW):m.start()]
            if guard_re.search(window):
                continue
            if api not in out:
                out.append(api)
    return out


def check(code: str) -> list[str]:
    """두 점검을 합쳐 검토 단계에 바로 붙일 수 있는 안내 문장으로."""
    notes = []
    injections = find_attribute_injection(code)
    if injections:
        notes.append("- 사용자 입력을 HTML 속성/innerHTML에 그대로 이어붙인 코드(XSS 가능, 자동 추출): "
                     + "; ".join(injections))
    apis = find_unguarded_fragile_apis(code)
    if apis:
        notes.append("- 존재가 보장되지 않는 브라우저 API를 가드 없이 쓴 코드: " + ", ".join(apis))
    return notes
