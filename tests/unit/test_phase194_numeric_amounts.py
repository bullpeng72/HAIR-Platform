"""수치 근거 검사의 금액 확장(2026-11-29) — Agent 테스트 실측: "3분기 120억·2분기 100억"을 받아 "2억 원 상승"이라고 썼는데
퍼센트만 보던 검사는 지나쳤다. 변화·비교 문장의 단위 금액이 근거 금액 자체이거나 두 금액의 차이(합계 문장은 합)인지 본다."""

from __future__ import annotations

from hair_platform import numeric_check as n

EV = "3분기 매출이 120억, 2분기가 100억이었습니다. 두 분기를 비교해 세 문장으로 요약하세요."


def _bad(text, ev=EV):
    res = n.unsupported_claims(text, ev)
    return None if res is None else [c["text"] for c in res]


def test_live_miss_is_now_caught_and_correct_amount_passes():
    live = "3분기 매출은 20% 증가하여 120억 원을 기록했으며, 2분기의 100억 원 대비 2억 원 상승한 수치입니다."
    assert _bad(live) == ["2억 원"]
    assert _bad(live.replace("2억 원 상승", "20억 원 상승")) == []
    assert n.gate_score(live, EV)["status"] == "warn"


def test_approx_and_units_and_commas():
    assert _bad("약 19.8억 원 늘었다.") == []  # "약"은 2%까지
    assert _bad("2,000백만 원 증가했다.") == []  # 2,000백만 = 20억
    assert _bad("20억 원보다 많이 늘었다.") == []


def test_compound_amounts_are_one_value():
    ev = "예산 1억 2천만 원, 실적 9천만 원"
    assert _bad("실적은 예산보다 3천만 원 적다.", ev) == []
    assert _bad("실적은 예산보다 5천만 원 적다.", ev) == ["5천만 원"]


def test_sum_only_in_total_sentences():
    assert _bad("두 분기 합계 220억 원으로 늘었다.") == []
    assert _bad("220억 원 증가했다.") == ["220억 원"]


def test_conservative_scope():
    assert _bad("이번 분기 목표는 50억 원이다.") == []  # 변화·비교 문장이 아니면 보지 않는다
    assert _bad("```\n2억 원 상승\n```") == []  # 코드 블록 밖만
    assert _bad("2억 원 상승했다.", "매출 120억") is None  # 근거 금액이 2개 미만이면 검사하지 않는다
    # 퍼센트는 검사할 수 있고 금액은 못 하면 퍼센트 결과만
    assert _bad("20% 늘어 2억 원 상승했다.", "120과 100, 그리고 매출 120억") == []
