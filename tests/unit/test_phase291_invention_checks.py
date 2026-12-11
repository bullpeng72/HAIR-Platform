"""지어낸 기한·담당·출처(2026-12-11) — 10분 걸리는 최종 판정까지 가기 전에, 글을 쓴 단계에서 잡는다."""

from __future__ import annotations

import pytest

from hair_platform import invention_checks, review_findings, skill_prompting
from tests.unit.test_phase283_pipeline_quality import BODY, _run

EVIDENCE = "3분기 실적 보고서. 매출 120억 원. 마케팅팀 김하나가 12월 1일까지 정리한다. KPMG 2026 조사 보고서를 참고."


def _table(head, *rows):
    return f"| {head} |\n|" + "---|" * len(head.split("|")) + "\n" + "\n".join(f"| {r} |" for r in rows)


@pytest.mark.parametrize("text, expected", [
    # 실제로 반려된 글(실적 보고 예시)
    (_table("과제 | 기한 | 담당", "매출 회복 | 2026-12-31 | 영업본부", "원가 절감 | 2027-01-15 | 재무·기획"),
     ["기한 '2026-12-31'", "기한 '2027-01-15'", "담당 '영업본부'", "담당 '재무·기획'"]),
    ("> 출처: 확인 필요 (3분기 경영데이터 기준)", ["출처 '확인 필요 (3분기 경영데이터 기준)'(모르면 출처 줄을 쓰지 마세요)"]),
    ("출처: 사내 경영정보시스템 결산 원장", ["출처 '사내 경영정보시스템 결산 원장'"]),
    # 괜찮은 것
    (_table("과제 | 기한(제안) | 담당(제안)", "매출 회복 | 2026-12-31 | 영업본부"), []),
    (_table("과제 | 기한 | 담당", "매출 회복 | 2026-12-31(제안) | 영업본부(제안)"), []),
    (_table("과제 | 기한 | 담당", "매출 회복 | 12월 18일까지 | (제안)"), []),       # 같은 줄에 밝혔다
    (_table("과제 | 기한 | 담당", "매출 회복 | 12월 18일까지 | 확인 필요"), ["기한 '12월 18일까지'"]),
    (_table("과제 | 기한 | 담당", "매출 회복 | 미정(확인 필요) | 담당 확정 필요"), []),
    ("아래 계획은 제안입니다.\n\n" + _table("과제 | 기한 | 담당", "매출 회복 | 2026-12-31 | 영업본부"), []),
    (_table("과제 | 기한 | 담당", "정리 | 12월 1일 | 마케팅팀"), []),        # 자료에 있다
    (_table("과제 | 담당", "정리 | 마케팅팀 김하나"), []),
    (_table("과제 | 기한", "정리 | 원인 확인 후"), []),                        # 날짜가 아니다
    (_table("단계 | 기간", "준비 | 충분히"), []),
    (_table("담당 업무 | 자격", "개발 | 3년"), []),                             # '담당 업무'는 담당자가 아니다
    ("출처: KPMG 2026 조사 보고서", []),
    ("참고 자료가 없다.", []),
])
def test_invented_owners_dates_and_sources(text, expected):
    assert sorted(invention_checks.find(text, EVIDENCE)) == sorted(expected)


def test_the_writer_is_told_before_the_long_review(client_and_conn):
    _client, conn = client_and_conn
    bad = BODY + "\n\n" + _table("과제 | 기한 | 담당", "확장 | 2027-03-31 | 영업본부")
    good = bad.replace("| 기한 | 담당", "| 기한(제안) | 담당(제안)")
    stages = [("요구사항", {"is_requirements_source": True}), ("작성", {"is_primary_deliverable": True}),
              ("검토", {"back": "작성", "gate_ids": ["A"], "min_gate_pass_ratio": 0.5})]
    run, _task, seen = _run(conn, stages, {"요구사항": "R1", "작성": [bad, good], "검토": "## 판정\n승인"})
    assert len(seen["작성"]) == 2 and len(seen["검토"]) == 1  # 검토는 고친 글 한 번만
    assert "담당 '영업본부'" in seen["작성"][1] and "직전 시도의 결과물" in seen["작성"][1]
    assert conn.execute("SELECT status FROM pipeline_runs WHERE id = ?", (run,)).fetchone()[0] == "completed"


def test_a_writer_who_insists_is_left_to_the_reviewer(client_and_conn):
    """규칙이 틀릴 수도 있다 — 두 번째 글은 막지 않고 검토에 맡긴다."""
    _client, conn = client_and_conn
    bad = BODY + "\n\n" + _table("과제 | 담당", "확장 | 영업본부")
    run, _task, seen = _run(conn, [("요구사항", {}), ("작성", {"is_primary_deliverable": True})], {"요구사항": "R1", "작성": bad})
    assert len(seen["작성"]) == 2 and conn.execute("SELECT status FROM pipeline_runs WHERE id = ?", (run,)).fetchone()[0] == "completed"


def test_the_rules_no_longer_contradict_each_other():
    bar = skill_prompting.QUALITY_BAR
    assert "기한·담당을 쓴다" not in bar and "(제안)" in bar and "출처 줄을 쓰지 않는다" in bar
    assert "'(제안)'·'(가정)'이라고 밝힌 것은" in review_findings.instruction([])  # 검토하는 쪽도 같은 규칙으로
