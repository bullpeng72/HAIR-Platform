"""사실·수치 확인 공통 지시(`pipeline_runtime.GROUNDING_NOTE`) 내용 점검 — 2026-12-25
파이프라인 8개 전수 재검증 실측(제안 E1): 사업/기획 파이프라인이 "표현 검토" 단계에서
담당자·기한 칸을 전부 "(미정)"·"확인 필요"로 채워 빈칸 검사(`doc_checks.MAX_BLANKS`)에
반려됐다 — 근거 없는 단정을 막으려다 반대로 "모르면 비워 두자"는 회피로 흐른 것. 빈칸 대신
합리적인 가정으로 채우라는 문구가 들어있는지 확인한다."""

from __future__ import annotations

from hair_platform import pipeline_runtime as pr


def test_grounding_note_discourages_blank_placeholders():
    note = pr.grounding_note()
    assert "(미정)" in note and "확인 필요" in note
    assert "가정" in note and "빈칸" in note


def test_grounding_note_self_check_has_four_items():
    note = pr.grounding_note()
    for marker in ("1)", "2)", "3)", "4)"):
        assert marker in note
