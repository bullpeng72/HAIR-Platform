"""구현 코드 흔한 결함 정적 점검(2026-12-25, 파이프라인 품질 테스트 실측 — 제안 C3) —
`code_pitfall_checks`. 브라우저 실행으로는 못 잡는 두 패턴(XSS 속성 주입, 가드 없는 브라우저
API)을 기계적으로 뽑아 "코드 검증" 단계에 참고로 준다."""

from __future__ import annotations

from hair_platform import code_pitfall_checks as cpc


def test_attribute_concatenation_is_flagged():
    code = 'checkbox.setAttribute("aria-label", "표시: " + todo.text);'
    found = cpc.find_attribute_injection(code)
    assert found and "setAttribute" in found[0]


def test_literal_attribute_is_not_flagged():
    code = 'el.setAttribute("aria-label", "고정 텍스트");'
    assert cpc.find_attribute_injection(code) == []


def test_inner_html_concatenation_is_flagged():
    code = 'list.innerHTML = "<li>" + item.name + "</li>";'
    assert cpc.find_attribute_injection(code) != []


def test_escaped_concatenation_is_not_flagged():
    code = 'list.innerHTML = "<li>" + escapeHtml(item.name) + "</li>";'
    assert cpc.find_attribute_injection(code) == []


def test_text_content_assignment_is_not_matched():
    code = "el.textContent = item.name;"
    assert cpc.find_attribute_injection(code) == []


def test_unguarded_fragile_api_is_flagged():
    code = "const id = crypto.randomUUID();"
    assert cpc.find_unguarded_fragile_apis(code) == ["crypto.randomUUID"]


def test_guarded_fragile_api_with_typeof_is_not_flagged():
    code = "const id = (typeof crypto !== 'undefined' && crypto.randomUUID) ? crypto.randomUUID() : fallback();"
    assert cpc.find_unguarded_fragile_apis(code) == []


def test_guarded_fragile_api_with_if_is_not_flagged():
    code = "if (crypto.randomUUID) {\n  id = crypto.randomUUID();\n}"
    assert cpc.find_unguarded_fragile_apis(code) == []


def test_check_combines_both_as_notes():
    code = 'el.setAttribute("aria-label", "표시: " + todo.text); const id = crypto.randomUUID();'
    notes = cpc.check(code)
    assert len(notes) == 2
    assert any("XSS" in n for n in notes) and any("브라우저 API" in n for n in notes)


def test_check_returns_empty_for_clean_code():
    assert cpc.check("const id = crypto.randomUUID && crypto.randomUUID();") == []
