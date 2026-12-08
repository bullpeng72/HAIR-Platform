"""수치 근거 검사 — 결과물의 퍼센트 수치가 근거 자료의 숫자로 재현되는지 기계적으로 확인한다.

사용자 요청(2026-11-23, "P0부터 개선 진행해줘" — P0-1 결과물 신뢰성). 실측(같은 날 Agent 9개
라이브 실행): 도구가 계산한 숫자 자체는 정확했지만, 그 숫자를 설명하는 문장의 퍼센트가 틀렸다
— 실적 보고서의 "영업이익 목표 대비 13.8% 미달"(실제 0.8÷7 = 11.4%), "약 8.2%p 차이"(금액
차이를 성장률 차이로 착각). LLM 자체 검토로 고치게 하자 일부는 고치고 일부는 새로 틀렸고,
한 건은 19분을 쓰고 결과를 버렸다 — 숫자 검증은 LLM이 아니라 계산으로 해야 한다.

판정 규칙(보수적):
- 대상은 결과물의 퍼센트(%·%p·퍼센트) 수치만이다(코드 블록·차트 설정 안은 제외).
- 근거 자료(요청 원문·도구 결과·조회 결과·앞 단계 산출물)에 같은 값이 있으면 근거 있음.
- 근거 자료의 두 숫자로 비율(a÷b×100)·증감률(|a−b|÷b×100)을 계산해 표시된 자릿수까지 맞으면
  근거 있음. %p(퍼센트포인트)만 두 숫자의 차이(|a−b|)도 허용한다("약"이 붙으면 상대 2%까지).
  처음엔 두 숫자의 합·차이도 일반 %의 후보로 썼는데, 실측 결과물에서 "6.2+100=106.2,
  120−106.2=13.8"처럼 우연히 맞는 조합이 틀린 "13.8% 미달"을 통과시켰다 — 후보를 좁혔다.
- 근거 숫자가 너무 많으면(우연히 맞는 조합이 많아져) 검사하지 않는다 — 놓치는 쪽을 택한다.

금액(2026-11-29 추가 — Agent 테스트 실측: "3분기 120억·2분기 100억"을 받아 "2억 원 상승"이라고 썼는데 퍼센트만 보는
이 검사는 지나쳤다): 단위(만·백만·천만·억·조, 뒤에 '원' 선택)가 붙은 금액 중 **변화·비교를 말하는 문장**(증가·감소·상승·
하락·차이·늘·줄·많·적·초과·미달)의 것만 본다. 근거 자료의 단위 금액 그 자체이거나 두 금액의 차이면 근거 있음(합계·총·합쳐가
있는 문장은 두 금액의 합도). 근거 자료에 단위 금액이 2개 미만이면 금액은 검사하지 않는다.

이 검사는 **틀렸다고 단정하지 않는다** — "근거 자료로 재현되지 않는다"만 알린다. 그래서 고칠 때도
"맞으면 계산식을 덧붙이고, 틀렸으면 근거대로 고치라"고만 요청한다(잘못 걸려도 계산식이 붙을 뿐).
"""

from __future__ import annotations

import json
import os
import re
from collections.abc import Callable
from hair_platform import diagnostics  # 삼킨 오류 기록(2026-12-02)

# 검사 규칙(퍼센트·금액이 근거 숫자로 재현되는지)은 평가 도구 1.3.2 `agent_evaluator.grounding`으로 옮겼다(2026-12-08) —
# SDK 결과물 점검·리포트와 이 플랫폼의 교정·배지가 같은 규칙을 쓴다. 여기에는 교정(LLM 호출)과 안내문만 남는다.
from agent_evaluator.grounding import (  # noqa: E402, F401 — 이 모듈의 공개 이름을 그대로 유지
    MAX_EVIDENCE_NUMBERS,
    amount_claims,
    checked_count,
    evidence_amounts,
    evidence_numbers,
    percent_claims,
    unsupported_claims,
)
from agent_evaluator.grounding import figures_check as gate_score  # noqa: E402, F401

_MAX_CLAIMS_TO_REPAIR = 6


def enabled() -> bool:
    return os.environ.get("HAIR_NUMERIC_CHECK", "1") != "0"


REPAIR_SYSTEM = (
    "너는 보고서의 수치 문장 검수자다. 각 문장의 퍼센트 수치와 금액(차이·합계)이 [근거 자료]의 숫자로 계산되는지 "
    "직접 계산해 확인한다. 계산이 맞으면 문장 내용은 그대로 두고 수치 바로 뒤에 괄호로 계산식을 "
    "덧붙인다(예: 「(6.2÷7=88.6%)」, 「(120억−100억=20억)」). 틀렸으면 근거 자료로 다시 계산한 값으로 고친다. 비율(%)과 "
    "비율 차이(%p)를 구분하고, 비교 방향(무엇 대비 무엇)을 확인한다. 근거 자료에 없는 숫자는 새로 "
    "만들지 않는다. 문장 순서대로 고친 문장만 JSON 문자열 배열로 출력한다 — 다른 말은 쓰지 않는다."
)


def repair(text: str, bad: list[dict], evidence: str, call: Callable[[str, str], str]) -> tuple[str, dict]:
    """근거 없는 퍼센트가 든 문장만 한 번에 고친다(원문에서 그 문장만 바꾼다). 고친 뒤 근거 없는
    수치가 늘었거나, 응답을 해석할 수 없거나, 문장 수가 안 맞으면 원문을 그대로 둔다."""
    report = {"found": len(bad), "fixed": 0, "error": None}
    sentences: list[str] = []
    for c in bad:
        if c["sentence"] and c["sentence"] not in sentences and c["sentence"] in text:
            sentences.append(c["sentence"])
    sentences = sentences[:_MAX_CLAIMS_TO_REPAIR]
    if not sentences:
        return text, report
    prompt = (
        f"[근거 자료]\n{evidence[-6000:]}\n\n[고칠 문장]\n"
        + json.dumps(sentences, ensure_ascii=False)
    )
    try:
        raw = call(REPAIR_SYSTEM, prompt)
        m = re.search(r"\[.*\]", raw or "", re.DOTALL)
        fixed = json.loads(m.group(0)) if m else None
    except Exception as exc:  # noqa: BLE001 — 검수 실패가 응답을 막으면 안 된다
        report["error"] = f"call_failed: {exc}"[:200]
        return text, report
    if not isinstance(fixed, list) or len(fixed) != len(sentences):
        report["error"] = "unparseable_response"
        return text, report
    out = text
    rejected = 0
    for original, new in zip(sentences, fixed, strict=True):
        new = str(new).strip()
        # 너무 짧아졌거나(내용을 잘라 먹음) 너무 길어진(설명을 덧붙임) 교정은 받지 않는다.
        if not new or new == original or not (0.6 * len(original) <= len(new) <= 2.0 * len(original) + 40):
            continue
        # 문장 단위로 근거 없는 수치가 **줄었을 때만** 받는다(2026-11-23 실측 — 로컬 모델이 13.8%를
        # 11.4%로 바로 고치면서 같은 문장에 근거 없는 "8.6%p"를 새로 넣었다. 전체 개수만 보던
        # 처음 기준은 이를 통과시켰다).
        before_n = len(unsupported_claims(original, evidence) or [])
        after_n = len(unsupported_claims(new, evidence) or [])
        if after_n < before_n:
            out = out.replace(original, new, 1)
            report["fixed"] += 1
        else:
            rejected += 1
    if rejected and not report["fixed"]:
        report["error"] = "no_improvement"
    return out, report


NOTE_PREFIX = "> ⚠ 수치 확인 필요"


def unresolved_note(text: str, evidence: str) -> str:
    """교정 뒤에도 근거 자료로 재현되지 않는 퍼센트가 남으면 결과물 끝에 붙일 안내(없으면 빈 문자열)
    — 틀렸다고 단정하지 않고 사람이 확인할 위치만 알린다."""
    left = unsupported_claims(text, evidence)
    if not left:
        return ""
    items = list(dict.fromkeys(c["text"] for c in left))[:6]
    return (
        f"\n\n{NOTE_PREFIX}: {', '.join(items)} — 요청·조회·계산 결과의 숫자로 다시 계산되지 않는 "
        "수치입니다. 계산 근거를 확인해 주세요(%p는 두 비율의 차이에만 씁니다. 금액은 단위 — 만·억·조 — 도 확인하세요)."
    )


def repair_output(conn, text: str | None, evidence: str, provider: str | None, model: str | None,
                  actor_id: int, where: str) -> tuple[str | None, dict | None]:
    """응답 경로용 래퍼 — 근거 없는 퍼센트가 있으면 같은 provider/model로 한 번 교정하고 감사로그
    (`numeric_check_repaired`)를 남긴다. 어떤 예외도 밖으로 내보내지 않는다."""
    if not enabled() or not text:
        return text, None
    bad = unsupported_claims(text, evidence)
    if not bad:
        return text, None
    from hair_platform import (  # 지연 import — 순수 검사 함수는 의존성 없이 테스트
        audit,
        language_qa,
        progress,
    )

    provider, model = language_qa.helper_target(provider, model)  # 보조 작업 모델(있으면)
    if not provider or not model:
        return text, None

    progress.report(f"수치 근거 확인·교정 중({len(bad)}건)")

    repaired, report = repair(text, bad, evidence, lambda s, p: language_qa._call(provider, model, s, p))
    # 실측(2026-11-23): 로컬 모델 교정은 5건 중 1건만 바르게 고쳤다 — 남은 건 숨기지 않고 표시한다.
    note = unresolved_note(repaired, evidence)
    if note and NOTE_PREFIX not in repaired:
        repaired = repaired.rstrip() + note
        report["flagged"] = len(unsupported_claims(repaired.split(NOTE_PREFIX)[0], evidence) or [])
    try:
        audit.record(conn, actor_id, "numeric_check_repaired", "numeric_check", None,
                     after={"where": where, **report})
        conn.commit()
    except Exception as _exc:  # noqa: BLE001, S110 — 감사 기록 실패가 응답을 막으면 안 된다
        diagnostics.swallowed("numeric_check.repair_output", _exc)
    return repaired, report
