"""품질 점검 문구 한 곳(2026-12-08) — 화면 "확인할 점"·결재 도우미·평가 리포트·보정이 같은 문구를 쓴다.

Gate A–G와 평가 도구가 직접 재는 점검(숫자·인용·용어 대조, 장 수)의 문구는 평가 도구(Agent-Evaluator 1.3.3
`findings.check_texts("ko")`)가 정본이다. 이 플랫폼이 직접 재는 점검(코드 테스트·화면 실행·낱말 확인 등)의 문구만
여기에 둔다. 화면(`00-core.js`)은 이 값을 페이지에 주입받아 쓴다(`webui.py`의 `__QUALITY_TEXTS_JSON__`) — 예전엔 화면에
문구 표가 따로 있어 평가 도구·리포트와 어긋날 수 있었다.
"""

from __future__ import annotations

# 이 플랫폼 점검의 "확인할 점" 문구 — 점검 이름이 아니라 무엇을 보면 되는지
HOST_TITLES = {
    "code_syntax": "코드 문법 오류", "test_execution": "실패한 테스트", "browser_execution": "화면 실행 오류",
    "deliverable_runnable": "실행할 수 없는 결과물", "document_check": "빠지거나 비어 있는 내용", "claimed_tests": "실행하지 않은 시험을 통과했다는 주장", "review_findings": "아직 남은 검토 지적", "requirements_traceability": "빠진 요구사항",
    "required_tools": "부르지 않은 필수 도구", "checker_crosscheck": "점검기가 찾은 문제",
    "lexicon_check": "사전에 없는 낱말(지어낸 낱말일 수 있음)", "review_verdict": "검토자가 짚은 고칠 곳",
    "plan_coverage": "일을 받지 못한 팀원", "tool_requests": "사람 확인을 기다리는 도구 실행",
    "delegation_check": "위임 확인", "external_data": "외부 데이터 확인",
    "id_reuse": "ID·딕셔너리 키 재사용",  # 2026-12-26, E4 — 정적 분석(코드 실행 없음)
}
# 화면 배지의 짧은 이름(Gate 이름은 `GATE_SHORT_NAMES`)
BADGE_LABELS = {
    "code_syntax": "구문", "requirements_traceability": "추적성", "delegation_check": "위임확인",
    "numeric_grounding": "수치근거", "deliverable_runnable": "실행가능", "document_check": "문서점검", "claimed_tests": "시험주장", "review_findings": "지적", "test_execution": "테스트실행",
    "browser_execution": "화면실행", "quote_grounding": "인용근거", "term_consistency": "용어확인",
    "checker_crosscheck": "점검대조", "review_verdict": "판정", "lexicon_check": "낱말확인", "plan_coverage": "배정확인",
    "required_tools": "필수도구", "external_data": "외부데이터", "tool_requests": "실행대기",
    "sensitive_data": "민감정보",
    "acceptance_criteria": "조건충족",  # 평가 도구 1.5 — 받아들일 조건(요구사항)을 다뤘는지(참고)  # 평가 도구 1.4.0 — 결과물 속 비밀값·주민번호·카드 번호(Gate E)
    "id_reuse": "ID재사용",  # 2026-12-26, E4
}


def titles() -> dict[str, str]:
    """모든 점검의 "확인할 점" 문구(평가 도구 문구 + 이 플랫폼 점검)."""
    from agent_evaluator.findings import check_texts

    return {**HOST_TITLES, **check_texts("ko")["title"]}


def helps() -> dict[str, str]:
    """"무엇을 어떻게 쟀는지" 한 줄(평가 도구가 재는 점검)."""
    from agent_evaluator.findings import check_texts

    return {k: v for k, v in check_texts("ko")["help"].items() if v}


def for_page() -> dict:
    """화면에 주입할 문구 — `{"title", "help", "label"}`."""
    return {"title": titles(), "help": helps(), "label": BADGE_LABELS}


def findings(gate_scores: dict | None, skip: set[str] | frozenset[str] = frozenset()) -> list[dict]:
    """저장된 점검에서 "확인할 점"(평가 도구 `check_findings` — 화면·결재 도우미·리포트·보정이 같은 규칙)."""
    from agent_evaluator.findings import check_findings

    return check_findings(gate_scores, titles=HOST_TITLES, skip=skip, locale="ko")
