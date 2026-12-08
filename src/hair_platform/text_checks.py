"""결과물 문장 검증 — 인용 근거·용어 일관성(2026-11-24, P0-1 남은 항목 — "go ahead").

`numeric_check`(퍼센트 수치)와 같은 원칙: LLM을 부르지 않는 결정적 검사로, 측정됐을 때만 Gate 기록에
붙는다(`agent_evaluation.attach_quality_checks`). 단계 `gate_ids`에 넣지 않는 한 통과 판정에는
참여하지 않는다(배지·기록만).

1. **인용 근거(`quote_grounding`)** — 결과물이 "…라고 했다", "…에 따르면", "출처" 같은 인용 표지와 함께
   따옴표로 옮긴 문장(15자 이상)이 이번 실행의 근거 자료(요청·조회 결과·도구 결과·앞 단계 산출물)에
   실제로 있는지 본다. 강조용 따옴표는 인용 표지가 없으면 검사하지 않는다(오탐 방지).
2. **용어 일관성(`term_consistency`)** — 근거 자료에 있는 낱말에서 한 음절이 빠지거나 바뀐 낱말이,
   앞뒤 낱말까지 같은 자리에 나오면 표시한다. 원래 분석의 실측 오류("1분기 착수" → "1분 착수",
   "발표 노트" → "발포 노트")가 이 모양이다. 앞뒤 낱말이 같아야 하므로 비슷한 다른 낱말(계획/계약)은
   잡지 않는다.
"""

from __future__ import annotations

# 검사 규칙은 평가 도구 1.3.2 `agent_evaluator.grounding`으로 옮겼다(2026-12-08) — SDK 결과물 점검·리포트와 같은 규칙.
from agent_evaluator.grounding import (  # noqa: F401 — 이 모듈의 공개 이름을 그대로 유지
    MIN_QUOTE_CHARS,
    citation_quotes,
    garbled_terms,
    quote_grounding,
    term_consistency,
    term_suspects,
)
