"""채울 수 없는 요구사항으로 반려하던 것과, 틀린 뺄셈을 놓치던 것(2026-12-11, 실적 보고 예시)."""

from __future__ import annotations

import json
from unittest.mock import patch

import pytest

from hair_platform import requirements_traceability_llm as rtl
from hair_platform import review_findings, stage_checks, table_checks
from tests.unit.test_phase283_pipeline_quality import BODY, _run

REQUEST = "3분기 실적 보고서. 제품별 3분기 매출은 A 70억, B 30억, C 20억 원."
SAID = "제품별 영업이익 자료가 제공되지 않아 산출하지 못했다."


def _judge(conn, answer, request=REQUEST, document=SAID):
    with patch("hair_platform.llm.call_llm", return_value=json.dumps(answer)), \
            patch("hair_platform.llm.resolve_provider_and_model", return_value=("ollama", "m")):
        return rtl.assess_traceability(conn, "R1\nR6", "검토", request=request, document=document)


ANSWER = {"total_requirements": 6, "covered": 5, "missing": [], "unavailable": ["R6 제품별 영업이익"]}


def test_a_requirement_nobody_could_fill_does_not_send_the_work_back(client_and_conn):
    _client, conn = client_and_conn
    out = _judge(conn, ANSWER)
    assert out["passed"] and out["score"] == 1.0 and "R6" in out["note"]


@pytest.mark.parametrize("answer, kw", [
    (ANSWER, {"document": "제품별 매출은 다음과 같다."}),                                         # 없다고 밝히지 않았다
    ({**ANSWER, "missing": ["R2 달성률"], "covered": 4}, {}),                                  # 정말 빠뜨린 것도 있다
    ({**ANSWER, "covered": 2, "unavailable": ["R3", "R4", "R5", "R6"]}, {}),                    # 절반도 못 채웠다
    (ANSWER, {"request": None}),                                                              # 코드 — 예전대로
])
def test_it_is_not_a_way_out(client_and_conn, answer, kw):
    _client, conn = client_and_conn
    assert _judge(conn, answer, **kw)["passed"] is False


def test_the_first_stage_is_told_and_the_judge_sees_the_request(client_and_conn):
    _client, conn = client_and_conn
    seen = {}

    def fake(conn_, requirements, output, **kw):
        seen.update(kw)
        return {"score": 1.0, "status": "pass", "passed": True, "not_measured": False, "missing": []}

    stages = [("요구사항", {"is_requirements_source": True}), ("작성", {"is_primary_deliverable": True}),
              ("검토", {"back": "작성", "gate_ids": ["A"], "min_gate_pass_ratio": 0.5, "checks_requirements_traceability": True})]
    with patch.object(rtl, "assess_traceability", side_effect=fake):
        _r, _t, got = _run(conn, stages, {"요구사항": "R1", "작성": BODY, "검토": "## 판정\n승인"}, brief=REQUEST)
    assert "회사 내부 수치" in got["요구사항"][0] and "회사 내부 수치" not in got["작성"][0]
    assert seen["request"] == REQUEST and seen["document"] == BODY
    only = {"is_primary_deliverable": 1, "is_requirements_source": 0, "seq_order": 1}
    assert stage_checks.requirements_note(only) == ""  # 단계가 하나뿐이면 요구사항 단계가 아니다


@pytest.mark.parametrize("problem, severity", [
    ("R6 미충족. 제품별 영업이익이 원문에 없어 산출 불가임을 명시했을 뿐, 요구사항 R6를 충족하지 못함", "경미"),
    ("수치가 없어 산출 불가하다고 밝혔으나 요청에는 35억 원이 적혀 있음", "치명"),
    ("자료 출처가 없어 명시해야 함", "치명"),
    ("손익 계산이 빠져 있다", "치명"),
])
def test_saying_there_is_no_data_is_not_a_defect(problem, severity):
    found = review_findings.parse(f"| 심각도 | 위치 | 문제 | 고칠 방법 |\n|---|---|---|---|\n| 치명 | 3절 | {problem} | 고친다 |")
    assert found[0]["severity"] == severity


H = "| 지표 | 3분기 실적 | 2분기(전기) | 전기 대비 | 목표 |\n|---|---|---|---|---|\n"


@pytest.mark.parametrize("text, wrong", [
    # 실제로 나간 글
    (H + "| 매출 | 120억 원 | 100억 원 | +2억 원(+20.0%) | 130억 원 |", True),
    ("매출은 120억 vs 목표 130억 — 8억 원 부족, 달성률 92.31%", True),
    ("매출 120억 원으로 목표 130억 원 대비 8억 원 미달", True),
    # 맞는 글
    (H + "| 매출 | 120억 원 | 100억 원 | +20억 원(+20.0%) | 130억 원 |", False),
    (H + "| 영업이익 | 9억 원 | 8억 원 | +1억 원 | 10억 원 |", False),
    (H + "| 매출 | 120억 원 | 100억 원 | +20.0% | 130억 원 |", False),
    (H + "| 매출 | 120억 원 | - | +2억 원 | - |", False),                              # 견줄 금액이 없다
    ("120억 vs 목표 130억 — 10억 원 부족", False),
    ("매출 120억 원(목표 130억 원)이고 영업이익은 1억 원 부족했다", False),               # 다른 이야기
    ("매출이 100억 원에서 120억 원으로 20억 원 증가", False),
    ("1.2조 원에서 1.5조 원으로 3,000억 원 증가", False),
    ("A 70억, B 30억, C 5억 증가", False),                                            # 나열
    ("매출 100.4억 원에서 120.5억 원으로 20억 원 증가", False),                          # 반올림
])
def test_differences_are_recalculated(text, wrong):
    assert bool(table_checks.problems(text)) is wrong, table_checks.problems(text)
