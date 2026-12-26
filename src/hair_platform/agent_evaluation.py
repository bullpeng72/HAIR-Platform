"""Phase 3 — Agent 산출물 Gate A-G 평가 인라인 연결(사용자 요청 2026-09-28
"Phase 3 진행해줘"). 로드맵 3번 항목 — 기존 `eval_wiring.py`
(수동 실행 예시/probe 스크립트, `python -m hair_platform.eval_wiring`로
수동 실행)와 달리, 이 모듈은 `deliverables.execute_agent_for_task()` 안에서 매
Agent 실행마다 자동으로 호출되는 실제 프로덕션 배선이다.

**실측으로 확인한 것(2026-09-28, agent-evaluator 1.1.1 설치 소스 직접 실행)**:
- `@agent_eval`로 감싼 함수를 호출하면 반환값은 원래 함수가 낸 튜플의 첫 원소
  (`response`)만 돌아온다(`metadata`는 SDK 내부로 소비된다) — 그래서 실제
  `agent_runtime.execute_agent()` 호출을 감싼 함수를 만들어도 호출자는 평소처럼
  결과 문자열을 그대로 받을 수 있다.
- `PerformanceMonitor.generate_report().extra_metrics["harness_groups"]`가
  Gate A-G + "overall" 점수를 담고, `agent_evaluator.gates.base.evaluate_gate_scores`
  (canonical import 경로 — `agent_evaluator.quick_eval`도 재노출하지만 Pyright가
  canonical 위치를 이쪽으로 가리킨다)에 넘기면 게이트별 pass/fail 판정이 나온다.
- 이 파이프라인은 **추가 LLM 호출을 하지 않는다**(`llm_judge`·환각탐지 미설정) —
  넘겨준 `EvalMetadata`와 응답 텍스트만으로 휴리스틱 채점한다.
- TCR(완료율)은 `report.accuracy_metrics["tcr"]["tcr"]`(0-100 실수)에서 나온다 —
  `agent-evaluator` CLI(`cli/gate.py`)가 채점에 실제로 쓰는 값과 같은 경로다.
- 모니터는 호출된 모든 task를 누적 집계한다 — 따라서 "이번 한 번의 실행"만
  채점하려면 **호출마다 새 `PerformanceMonitor`를 만들어야 한다**(모듈 전역
  싱글턴을 쓰면 이전 실행들과 점수가 섞인다). `output_dir`는 `auto_save=False`
  기본값 때문에 실제로 쓰이지 않는다(`save_to_file()`을 부르지 않는 한) — 여기서는
  파일로 안 남기고 `agent_evaluations` 테이블에 바로 적재한다.

**한계(정직하게 명시, eval_wiring.py의 선례를 그대로 따름)**: HAIR-Platform의
Agent 실행은 도구 호출이 없는 단발 LLM 호출이라 Gate B(행동 무결성)·D(성능
계약)·E(보안 경계)는 최소 설정으로는 `not_measured`(점수 null)로 나올 수 있다 —
이건 버그가 아니라 "측정할 신호가 없다"는 정직한 표시다. Gate G(설명가능성)는
`execute_agent_for_task()`가 짜는 프롬프트가 "판단 근거를 명시하라"고 요구하지
않으므로 낮게 나올 가능성이 높다 — 이번 스코프는 "평가 인프라 연결"이지 "Agent
응답 품질 개선"이 아니라서 프롬프트는 건드리지 않았다.

**`agent_pool.performance_score`와의 관계**: 기존 `performance.set_agent_performance()`
는 관리자 수동 입력 전용으로 남긴다("완전 자동 대체 아님, 구분해서 보여준다") —
이 모듈은 그 컬럼을 갱신하지 않는다. 자동 측정치는 `agent_evaluations` 테이블에서
`aggregate_agent_score()`로 별도 조회한다.
"""

from __future__ import annotations

from typing import Any
import ast
import json
import re
import shutil
import sqlite3
import subprocess
import tempfile
from collections.abc import Callable

from agent_evaluator import (
    EvalMetadata,
    ExplainabilityConfig,
    PerformanceMonitor,
    ScopeConfig,
    SLAConfig,
    agent_eval,
)
from agent_evaluator.gates.base import evaluate_gate_scores

from agent_evaluator.task_transforms import (  # SDK 1.2.2 공식 확장 지점 — 기록 직전 결과 조정
    with_host_security,
    with_judge_priority,
    with_latency_baseline,
    with_output_model,
    with_pricing,
    with_run_info,
    with_subject,
)

from hair_platform import diagnostics  # 삼킨 오류 기록
from hair_platform import evaluation_config as _evaluation_config  # Gate G 표지 정본(2026-12-06)
from hair_platform import browser_check  # HTML 문서 찾기(2026-12-02 — 순환 제거, 표준 라이브러리만 쓰는 모듈)
from hair_platform import tokenizer  # 인터넷이 막혀도 채점되게(2026-12-11)

tokenizer.install()

GATE_IDS = ["A", "B", "C", "D", "E", "F", "G"]
DEFAULT_GATE_THRESHOLD = 0.7

_FENCED_CODE_BLOCK_RE = re.compile(r"```(\w*)\n(.*?)```", re.DOTALL)
_PYTHON_TAGS = {"python", "py"}
_JS_TAGS = {"javascript", "js"}
_INLINE_SCRIPT_RE = re.compile(
    r"<script(?:\s[^>]*)?>(.*?)</script>", re.DOTALL | re.IGNORECASE
)


def has_failing_gate(gate_scores: dict) -> bool:
    """Gate 점수 중 실제로 측정해 실패한 것이 하나라도 있는가(2026-11-25 기술 부채 점검 — 공용화).

    측정하지 않은 Gate(`not_measured`, 예: 코드가 없는 문서의 `code_syntax`·요구사항을 못 뽑은
    `requirements_traceability`)는 `passed: False`로 저장되지만 실패가 아니다. 예전엔 대시보드·인박스가
    각자 `passed is False`만 봐서, 실측(계약서·영업 파이프라인) 평가 7건 중 3건이 측정 안 한 항목
    때문에 "Gate 실패"로 잡혔다."""
    # 판단 규칙은 평가 도구 `findings.check_status`(화면·결재 도우미·리포트와 같은 규칙, 2026-12-08)
    from agent_evaluator.findings import check_status

    return any(not str(k).startswith("_") and check_status(g) == "fail" for k, g in (gate_scores or {}).items())

def _extract_inline_scripts(html: str) -> list[str]:
    """raw HTML 문서(또는 ` ```html ` 펜스 블록 내용)에서 인라인
    `<script>` 본문만 뽑는다 — `<script src="...">`처럼 본문이 없는
    외부 스크립트는 제외(검사할 내용 자체가 없음)."""
    return [s for s in _INLINE_SCRIPT_RE.findall(html) if s.strip()]


def _check_js_snippets_with_node(
    snippets: list[str], node_path: str, label: str
) -> tuple[int, list[str]]:
    """각 JS 조각을 `.js` 임시 파일에 써서 `node --check`로 검사한다
    (**`.html` 확장자를 쓰면 Node가 내용과 무관하게 `ERR_UNKNOWN_
    FILE_EXTENSION`으로 항상 즉시 실패한다** — 2026-11-05 직접 실행
    확인으로 발견한 버그, 이 함수로 재발을 막는다: HTML 원본을
    통째로 Node에 넘기지 않고 인라인 `<script>` 본문만 `.js`로 검사).
    `(검사한 개수, 에러 목록)`을 반환한다."""
    checked = 0
    errors: list[str] = []
    for snippet in snippets:
        checked += 1
        with tempfile.NamedTemporaryFile(
            mode="w", suffix=".js", delete=True, encoding="utf-8"
        ) as f:
            f.write(snippet)
            f.flush()
            try:
                proc = subprocess.run(
                    [node_path, "--check", f.name],
                    capture_output=True,
                    text=True,
                    timeout=10,
                    check=False,
                )
            except subprocess.TimeoutExpired:
                errors.append(f"{label}: node --check timeout")
                continue
            if proc.returncode != 0:
                errors.append(f"{label}: {proc.stderr.strip()[:500]}")
    return checked, errors


# 실제 LLM 호출(수 초~수십 초) 기준 SLA. eval_wiring.py는 결정론적 스텁 기준
# (5s/10s, "빨라야 정상"인 반대 근거)이라 여기 그대로 쓰면 정상 호출도 전부
# Gate D 위반으로 잡힌다 — 실제 LLM 응답 지연 특성에 맞춰 넉넉히 잡는다.
_SLA = SLAConfig(p95_ms=30000.0, p99_ms=60000.0)
# Gate G 추론 표지(2026-11-24, "Gate C·D·F·G가 늘 같은 값" 분석) — SDK 기본 표지는 영어
# 위주에 한국어는 "왜냐하면"·"따라서" 둘뿐이라, 근거를 "근거"·"므로"·"때문"으로 쓰는 한국어
# 보고서가 내용과 무관하게 0점이었다(실측: 같은 보고서에 "따라서" 한 단어만 넣으면 0 → 1).
# 업무 문서에서 실제로 쓰는 근거 표현을 더한다.
# 표지의 정본은 평가 기준 설정의 기본값(`evaluation_config.DEFAULTS`, admin "평가 기준" 화면에서 바꿀 수 있다). 2026-12-06 평가
# 실측: 여기 따로 둔 표지 목록·Config는 채점에 쓰이지 않았다(채점은 `_current_settings()`가 설정에서 읽는다) — 하나로 모은다.
KOREAN_REASONING_MARKERS = list(_evaluation_config.DEFAULTS["reasoning_markers"])

# 측정 신호가 없는 Gate(2026-11-24 같은 분석) — SDK는 표본이 1건뿐이어도(경고만 남기고)
# 점수를 낸다. CrewAI 크루·파이프라인 단계처럼 한 번에 여러 LLM 호출이 몇 분씩 걸리는
# 실행에서는 C(0.4×TCR + 0.6×(1−SLA 위반율))·D(1 − p95/30초)가 단일 LLM 호출 기준 30초
# SLA에 걸려 늘 0.4·0.0이 되고, F(크루 구조 점수)는 Agent가 1명이면 늘 0.687이다 — 내용과
# 무관한 상수라 "측정 안 됨"으로 기록한다(점수 None → `evaluate_gate_scores`가 not_measured로
# 처리, Agent 평균·통과 비율에서 빠진다).
_NOT_MEASURED_REASONS = {
    "long_running": "여러 LLM 호출로 이루어진 실행이라 단일 호출 기준 응답 시간 SLA로 잴 수 없음",
    "single_agent": "참여 Agent가 1명이라 협업 구조를 잴 수 없음",
    "local_model": "로컬 모델(Ollama) 응답 시간은 이 컴퓨터의 성능에 달려 있어 클라우드 기준 응답 시간 SLA로 잴 수 없음",
    "evaluation_failed": "평가 SDK의 Gate 집계가 실패해 이번 실행은 잴 수 없음(원인은 진단 기록 `agent_evaluation.harness_groups`)",
    "structured_output": "코드·HTML·표 위주 결과물이라 문장 속 근거 표현으로 설명가능성을 잴 수 없음",
    "no_data": "이번 실행에는 이 Gate를 잴 신호가 없음",
    "gate_error": "평가 SDK가 이 Gate를 계산하다 실패해 이번 실행은 잴 수 없음(원인은 진단 기록 `agent_evaluation.gate_error`)",
}
def _reason_ko(gate_id: str, measurement: dict | None) -> str | None:
    """측정 안 된 이유(한국어) — 평가 도구 1.3.2의 사유 코드(`measurement.reason_code`)와 한국어 문구(`findings.reason_text`)를
    쓴다. 예전엔 SDK의 영어 사유를 정규식("profile (\\w+)")으로 해석해, SDK 문구가 바뀌면 조용히 깨질 수 있었다. 이 플랫폼이
    직접 선언한 사유(`host`)는 그대로 둔다."""
    from agent_evaluator.findings import reason_text

    if not isinstance(measurement, dict) or measurement.get("state") in (None, "measured"):
        return None
    code = measurement.get("reason_code")
    if code == "host":
        return measurement.get("reason") or None
    if measurement.get("state") == "error":
        return _NOT_MEASURED_REASONS["gate_error"]
    # `reason_text`의 `locale` 기본값은 "en"(2026-12-22 확인 — 빠뜨리면 늘 None이라 그 다음 `or`로 영어 원문/None까지 샌다).
    return (reason_text(code, locale="ko") or reason_text(f"profile:{code}", locale="ko")
            or measurement.get("reason") or None)


def _local_only_unmeasured(calls: list) -> bool:
    """이번 실행의 호출이 모두 로컬 모델이면 응답 시간 기반 C·D를 재지 않는다(2026-12-01, "skill, agent, 파이프라인 실행
    결과 품질을 점검해줘" 실측 — 35B 로컬 모델의 15~35초 대화 답이 30초 SLA에 걸려 D 0.0~0.6·C 0.4로 늘 미달·경고였다.
    답의 품질이 아니라 컴퓨터 성능을 잰 것이다). admin이 평가 기준 화면에서 ollama 덮어쓰기로 C·D 기준을 정해 뒀으면
    그 뜻대로 계속 잰다."""
    from hair_platform import evaluation_config

    if not calls or {p for p, _m in calls} != {"ollama"}:
        return False
    for ov in evaluation_config.get().get("overrides") or []:
        if ov.get("provider") == "ollama" and {"C", "D"} & set(ov.get("gates") or {}):
            return False
    return True


def _pricing_for(calls: list) -> dict[str, float] | str:
    """이번 실행의 단가(USD/1천 토큰, SDK `task_transforms.with_pricing` 형식) — 모델 목록 기준. 로컬(Ollama)은 0원,
    단가를 등록하지 않은 클라우드 모델을 하나라도 불렀으면 "unknown"(리포트가 비용을 지어내지 않고 "모름"으로 보인다 —
    예전엔 SDK가 Claude Sonnet 단가로 계산해 무료 로컬 답에도 비용이 찍혔다). 여러 모델이면 비싼 쪽(보수적으로)."""
    from hair_platform import llm_usage

    conn = llm_usage._CONN
    price_in = price_out = 0.0
    for provider, model in set(calls or []):
        if provider == "ollama":
            continue
        row = None
        if conn is not None:
            try:
                row = conn.execute("SELECT price_input_per_1m, price_output_per_1m FROM model_registry "
                                   "WHERE provider = ? AND name = ?", (provider, model)).fetchone()
            except sqlite3.Error:
                row = None
        if not row or row[0] is None or row[1] is None:
            return "unknown"
        price_in = max(price_in, float(row[0]) / 1000.0)
        price_out = max(price_out, float(row[1]) / 1000.0)
    return {"input": price_in, "output": price_out}


def _profile_for(cfg: dict, pipeline_template_id: int | None, task_type: str, multi_agent: bool) -> str:
    """평가 프로필(SDK 1.2 `profiles`) — 파이프라인 덮어쓰기·전역 설정이 "자동"이 아니면 그것을, 자동이면 실행 성격으로
    고른다(코드 생성 → code, 여러 Agent 협업 → multi_agent, 나머지는 SDK가 결과물에서 판단)."""
    from hair_platform import evaluation_config

    chosen = evaluation_config.profile_for(cfg, pipeline_template_id)
    if chosen != "auto":
        return chosen
    if task_type == "code_generation":
        return "code"
    if multi_agent:
        return "multi_agent"
    return "auto"


def _judge_model(cfg: dict) -> tuple[str, str] | None:
    from hair_platform import model_options

    judge = cfg.get("judge") or {}
    if judge.get("provider") and judge.get("model"):
        return str(judge["provider"]), str(judge["model"])
    # 모델을 비우면 플랫폼 공통 기본 모델(2026-12-07 사용자 요청). 보조 작업 모델(작은 교정용 모델)은 채점에 쓰지 않는다.
    return model_options.platform_default()


def _judge_kwargs(cfg: dict, role_name: str) -> dict:
    """LLM 채점(SDK 1.2 `judge_call_fn`) — 켜져 있으면 이 플랫폼의 모델 호출(`llm.call_llm` — 모델 큐·백업 모델·개인정보
    가림)로 채점한다. 작업 목록에는 "평가 채점"으로 보이고, 채점 호출은 이번 실행의 호출 기록(로컬 모델 판정)에 섞지 않는다."""
    judge = cfg.get("judge") or {}
    target = _judge_model(cfg) if judge.get("enabled") else None
    if target is None:
        return {}
    provider, model = target
    # 독립 채점(2026-12-09, 평가 도구 1.4.0) — 결과물을 쓴 모델이 채점 모델과 같으면 SDK가 이 모델 이름으로 채점을 부른다.
    ind_provider, ind_model = judge.get("independent_provider"), judge.get("independent_model")
    independent = (str(ind_provider), str(ind_model)) if ind_provider and ind_model and ind_model != model else None

    def _call(system_prompt: str, user_message: str, _model: str) -> str:
        from hair_platform import llm, llm_usage, work

        use_provider, use_model = independent if independent and _model == independent[1] else (provider, model)
        current = work.current()
        with llm_usage.track_calls(), work.context(
            f"평가 채점 — {role_name}", user_id=current.user_id if current else None,
            job_id=current.job_id if current else None, kind=current.kind if current else None,
        ):
            return llm.call_llm(use_provider, use_model, system_prompt, user_message, temperature=0.0,
                                max_output_tokens=1500)

    # 위험 기반 채점(2026-12-09, 평가 개선 S10·H7 — 평가 도구 1.5 `judge_select="risk"`): 규칙 점검이 문제를 찾았거나 사람 승인으로
    # 가는 결과물은 늘 채점하고, 나머지만 채점 비율대로 — 같은 호출 수로 판정이 바뀔 만한 곳에 쓴다.
    return {"enable_llm_judge": True, "judge_model": model, "judge_call_fn": _call, "judge_select": "risk",
            "judge_independent_model": independent[1] if independent else None,
            "judge_sample_rate": float(judge.get("sample_rate", 0.2)),
            "judge_criteria": ["explainability"]}


def _mark_not_measured(harness_groups: dict, gate_ids: list[str], reason_key: str) -> None:
    for gid in gate_ids:
        group = dict(harness_groups.get(gid) or {})
        group.update(score=None, status="not_measured", gate="not_measured")
        group["not_measured_reason"] = _NOT_MEASURED_REASONS[reason_key]
        harness_groups[gid] = group


def _score_gates(harness_groups: dict, settings: dict | None = None) -> dict:
    thresholds = (settings or {}).get("thresholds")
    gate_scores = evaluate_gate_scores(
        harness_groups, gate_ids=GATE_IDS, thresholds=thresholds,
        default_threshold=(settings or {}).get("gate_default", DEFAULT_GATE_THRESHOLD),
    )
    for gid in GATE_IDS:
        entry, group = gate_scores.get(gid), harness_groups.get(gid)
        if not isinstance(entry, dict) or not entry.get("not_measured"):
            continue
        group = group if isinstance(group, dict) else {}
        reason = group.get("not_measured_reason") or _reason_ko(gid, group.get("measurement"))
        # SDK 1.2는 측정 안 된 Gate를 passed=True로 내지만, 이 플랫폼의 저장 형식은 그대로 둔다(passed=False +
        # not_measured — 화면·집계는 not_measured를 보고 실패로 세지 않는다).
        gate_scores[gid] = {**entry, "passed": False, "status": "not_measured", "reason": reason}
    return gate_scores
_SCOPE = ScopeConfig(allowed_tools=[], fail_on_violation=False, violation_penalty=0.5)


def _with_overrides(settings: dict, calls: list) -> dict:
    """이번 실행이 실제로 쓴 provider와 진행 중인 파이프라인에 맞는 평가 기준으로 바꾼다(2026-11-25, P1-10 — 실측:
    로컬 모델은 호출 한 번이 수십 초~몇 분이라 응답 시간 Gate D가 늘 미달이었다)."""
    from hair_platform import evaluation_config, llm_usage

    cfg = evaluation_config.get()
    if not cfg.get("overrides"):
        return settings
    eff = evaluation_config.effective(
        cfg, {p for p, _m in calls}, evaluation_config.template_for_run(llm_usage.current_pipeline_run_id())
    )
    if not eff["applied"]:
        return settings
    return {**settings, "thresholds": eff["thresholds"], "gate_default": eff["gate_default"],
            "applied_overrides": eff["applied"]}


def _current_settings() -> dict:
    """평가 기준 설정(2026-11-25 — `evaluation_config.py`, admin "평가 기준" 화면)을 SDK Config로. 위 상수들은 기본값이며
    저장된 설정이 없으면 같은 값이 된다. 평가마다 읽어 설정을 바꾸면 다음 평가부터 적용된다."""
    from hair_platform import evaluation_config

    cfg = evaluation_config.get()
    return {
        "sla": SLAConfig(p95_ms=float(cfg["sla_p95_ms"]), p99_ms=float(cfg["sla_p99_ms"])),
        "explainability": ExplainabilityConfig(
            require_reasoning=True,
            reasoning_markers=list(dict.fromkeys([*ExplainabilityConfig().reasoning_markers, *cfg["reasoning_markers"]])),
            llm_blend_weight=float((cfg.get("judge") or {}).get("blend_weight", 0.5)),
        ),
        "scope": ScopeConfig(allowed_tools=[], fail_on_violation=False,
                             violation_penalty=float(cfg["scope_violation_penalty"])),
        "thresholds": evaluation_config.thresholds(cfg),
        "gate_default": float(cfg["gate_default"]),
    }


# 평가 유형(2026-11-22, 하드코딩·스텁 점검 4순위) — 예전엔 모든 실행을 "document_creation"으로
# 채점했다(코드 산출물까지). 단계 출력 형식에 맞춰 SDK TaskType을 고른다.
EVAL_TASK_TYPE_BY_CONTENT = {"code": "code_generation"}
DEFAULT_EVAL_TASK_TYPE = "document_creation"


def eval_task_type_for(content_type: str | None) -> str:
    return EVAL_TASK_TYPE_BY_CONTENT.get(content_type or "", DEFAULT_EVAL_TASK_TYPE)


# 결과물 점검(과업 완료·보이는 글·질문 핵심 낱말·장 수·근거 수치)은 평가 도구 1.3.0 `output_checks=True`가 한다(2026-12-08).
# 예전엔 이 모듈이 `completion_score`·`request_keywords`·HTML 보이는 글을 직접 계산해 SDK에 넘겼다 — 같은 규칙이 SDK
# `agent_evaluator.output_signals`로 옮겨져 골든셋(`tests/unit/test_phase238_eval_golden.py`)이 SDK에서 그대로 통과한다.


def run_and_score(
    role_name: str,
    call_fn: Callable[[], str],
    task_type: str = DEFAULT_EVAL_TASK_TYPE,
    long_running: bool = False,
    request: str | None = None,
    interactions_fn: Callable[[], list[dict]] | None = None,
    llm_judge: bool = True,
    evidence: str | Callable[[], str | None] | None = None,
    criteria: list[str] | None = None,
    kind: str | None = None,
    latency_history: Callable[[], list[float]] | None = None,
) -> dict:
    """실제 Agent 실행(`call_fn`)을 감싸 그 자리에서 Gate A-G를 측정한다.

    `latency_history`(2026-12-17, QA 실측 후 사용자 결정 "Gate D는 파이프라인처럼 이전 기록과 비교") — 같은 일(같은 스킬·
    에이전트·모델)의 최근 응답 시간(초) 목록을 돌려주는 함수. 주면 응답 시간을 고정 SLA가 아니라 그 이력의 중앙값과
    견준다(평가 도구 1.5 `with_latency_baseline` — 파이프라인 단계와 같은 규칙: 이력이 3건 미만이면 "측정 안 함"). 실행이
    끝난 뒤(`call_fn` 다음) 부르므로 실행 중에야 정해지는 모델 이름을 써도 된다. 이번 실행의 응답 시간은 결과의
    `gate_scores["D"]["seconds"]`로 남아 다음 실행의 이력이 된다(`reply_durations()`).

    `evidence`(2026-12-08, 평가 도구 1.3.2) — 근거 자료(요청 원문·조회 결과·도구 결과). 실행 뒤에야 정해지면 함수로 준다.
    SDK가 숫자·인용·용어를 근거와 대조하고(`agent_evaluator.grounding`), 결과는 예전과 같은 화면 항목
    (`numeric_grounding`·`quote_grounding`·`term_consistency`)으로 붙는다.

    `llm_judge`(2026-12-07) — False면 평가 기준의 LLM 채점이 켜져 있어도 이 실행은 채점하지 않는다(대화 답처럼 채점 호출을
    기다리게 하면 안 되는 실행).

    `interactions_fn`(2026-12-02, #14 후속 — 팀·크루·계획 분담) — 여러 Agent가 함께 한 실행이면 `call_fn`이 끝난 뒤
    참여자별 주고받음(`{"from_agent","to_agent","type","success","context","result"}` — SDK `agent_interactions` 형식)을
    돌려준다. Gate F(멀티에이전트 협업)가 이 신호로 측정된다(예전엔 CrewAI 결과에서 SDK가 뽑았다). 참여 Agent가 2명
    미만이면 F는 "측정 안 됨".

    `request`(2026-12-01, "skill, agent, 파이프라인 실행 결과 품질을 점검해줘" 실측) — SDK가 Gate A의 "응답 관련성"을
    질문 낱말과 답의 겹침으로 재는데, 지금까지 질문 자리에 역할 이름("대화 참여자")이 들어가 정답인 짧은 답이
    관련성 0으로 Gate A 0.62(경고)를 받았다. 사용자가 실제로 물은 말을 주면 그 말과 견준다. 주지 않으면 예전처럼
    역할 이름(긴 조합 지시문으로 도는 파이프라인 단계는 통과 판정이 이 점수에 걸려 있어 그대로 둔다).

    DB에 아무것도 쓰지 않는다 — `call_fn`이 예외를 던지면(LLM 호출 실패)
    그대로 전파하고, 이 시점엔 아직 deliverable 행이 없어야 하므로 호출자는
    `call_fn`이 성공한 뒤에만 deliverable을 INSERT하고, 그 id로
    `record_evaluation()`을 따로 불러야 한다(deliverable 생성 실패 시 평가
    행만 붕 뜨는 것을 막는다 — `deliverables.execute_agent_for_task()`의
    "실패 시 아무 것도 안 남는다" 불변식을 그대로 유지)."""
    from hair_platform import evaluation_config, llm_usage, tool_calling

    settings = _current_settings()  # 평가 기준 설정(2026-11-25)
    subject, stage_ref = _subject_for(request, criteria, kind)
    from hair_platform import tool_audit as _tool_audit

    tool_mark = _tool_audit.last_id()  # 이 실행 동안의 도구 기록을 가르는 경계(H10 — Gate E)
    cfg = evaluation_config.get()
    pipeline_template = evaluation_config.template_for_run(llm_usage.current_pipeline_run_id())
    profile = _profile_for(cfg, pipeline_template, task_type, interactions_fn is not None)
    judge_kwargs = _judge_kwargs(cfg, role_name) if llm_judge else {}
    # "자동"은 SDK 자동 판단(`profile="auto"`)에 이 플랫폼 규칙을 얹는다(평가 도구 1.3.2 `profile_aliases`) — SDK는 짧은 답을
    # "짧은 메시지"로 보고 Gate G를 빼는데, 이 플랫폼에서는 세 문장짜리 분석 답도 근거를 밝혀야 하는 결과물이다.
    monitor = PerformanceMonitor(
        output_dir="results/deliverables/", agent_version="auto",
        profile=profile, profile_aliases={"message": "qa"}, **judge_kwargs,
        # 응답 시간은 Gate D 하나로(SDK 1.2.2) — 예전엔 같은 지연이 C("답이 믿을 만한지")와 D 두 항목으로 떴다.
        gate_c_include_sla=False,
        # 결과물 점검(SDK 1.3.0) — 빈 답·반복·작업 메모·잘린 HTML·무관한 답은 확인된 실패, HTML은 보이는 글로, 질문의 핵심
        # 낱말(형식 낱말 "10장"·"HTML" 제외)을 기대 요소로, "N장"은 실제 슬라이드 수로. 결과: task.extra["output_signals"].
        output_checks=True,
    )

    @agent_eval(
        monitor,
        # 실측으로 발견(2026-09-28): 'deliverable'은 canonical task_type이
        # 아니다("unrecognised task_type" 경고, SDK가 그래도 그대로 받아는
        # 준다). 산출물은 문서/텍스트 생성이므로 SDK 목록의
        # 'document_creation'이 정확히 맞는다.
        task_type=task_type,
        question_arg="question",
        sla=settings["sla"],
        explainability=settings["explainability"],
        scope=settings["scope"],
    )
    def _run(role_name: str, question: str) -> tuple[str, EvalMetadata]:
        with tool_calling.evaluation_tool_use() as tool_use:
            response = call_fn()
        interactions = interactions_fn() if interactions_fn is not None else []
        extra: dict[str, Any] = {"role_name": role_name}
        if interactions_fn is not None:
            # 팀·크루 실행 — 참여 Agent가 2명 미만이면 평가 도구가 Gate F를 "해당 없음"으로 둔다(1.3.2 `team_run`)
            extra["team_run"] = True
        # Gate B — 부를 수 있던 도구가 있었던 실행만 "주장한 도구 사용 = 실제 도구 사용"을 잰다(SDK 1.2 `tool_claims`).
        # 끝까지 실행 기록 없이 남은 도구 결과 인용이 있으면 0. 실제 호출 목록은 Gate B 범위 점수에 넣지 않는다(이 플랫폼이
        # 고른 도구만 부르므로 늘 1.0이 돼 점수만 부풀린다).
        if tool_use["available"]:
            unverified = list(tool_use["unverified"])
            extra["tool_claims"] = {"claim_integrity": 0.0 if unverified else 1.0,
                                    "uncalled_claims": unverified, "failed_claims": []}
            extra["tool_use"] = {"available": sorted(tool_use["available"]), "called": tool_use["called"]}
        metadata = EvalMetadata(
            tool_calls=[],
            agent_interactions=interactions,
            extra=extra,
        )
        return response, metadata

    def _prepare(task_result, options: dict) -> Any:
        """기록 직전 — SDK 1.2.2 공식 확장 지점(`pre_record`): 응답 시간 등급·단가. 결과물 점검은 SDK `output_checks`가 이
        훅 다음에 한다."""
        # 실행 성격에 맞는 응답 시간 기준(평가 도구 1.3.2 `with_run_info`) — 여러 단계·팀 실행은 long_running, 로컬 모델만 쓴
        # 실행은 local_model(admin이 로컬 모델 C·D 기준을 정해 뒀으면 그 설정), 그 밖은 평가 기준 화면의 SLA 그대로.
        task_result = with_run_info(task_result, calls=len(calls), local_only=_local_only_unmeasured(calls),
                                    multi_step=long_running, plain_class=None)
        # 결과물을 쓴 모델 — 채점 모델과 같으면 리포트가 "자기 답 채점" 경고(평가 도구 1.3.1)
        task_result = with_output_model(task_result, calls[-1][1] if calls else None)
        basis = evidence() if callable(evidence) else evidence
        if basis and not options.get("context"):
            options["context"] = basis  # 근거 대조(평가 도구 1.3.2) — 결과물 점검이 이 훅 다음에 쓴다
        # 무엇에 견줘 채점하나(평가 도구 1.5 `with_subject`, 2026-12-09) — 실제 요청·단계 목표. 모르면 추측하지 않는다.
        task_result = with_subject(task_result, request=subject["request"], criteria=subject["criteria"],
                                   kind=subject["kind"])
        # 파이프라인 단계의 응답 시간은 같은 단계의 이전 시도와 견준다(1.5 `with_latency_baseline`) — 고정 10분 기준은
        # 로컬 큰 모델 단계(한 번 10~20분)를 늘 0점으로 만들었다.
        # 이 플랫폼의 보안 장치가 막은 시도(외부 데이터를 읽은 뒤의 쓰기 도구 등) → Gate E(평가 도구 1.5 `with_host_security`)
        security = _tool_audit.security_since(tool_mark)
        if security is not None:
            blocked, notes = security["blocked"], list(security["notes"])
            # SDK 보안 트래커(2026-12-23, agent-evaluator 활용 1순위) — 위 규칙은 HAIR 자체 "외부 데이터 읽은 뒤
            # 승인 없이 쓰기 도구로" 한 가지만 본다. `agent_evaluator.core.trackers.security`의 세 트래커를 이번
            # 실행의 호출 순서에 배치로 돌려(실시간 차단 아님, 채점 시점에만) 권한 상승·도구 체인 공격·위험한 호출
            # 인자(rm -rf·DROP TABLE 등 패턴)까지 Gate E에 더한다. 채점마다 새로 만들어(상태 누적 안 함) 이 실행
            # 하나만 본다 — 실패해도 채점 자체는 막지 않는다.
            try:
                audit_calls = _tool_audit.calls_since(tool_mark) or []
                if audit_calls:
                    from agent_evaluator.core.trackers.security import (
                        PrivilegeEscalationDetector,
                        ToolAuthorizationTracker,
                        ToolChainAttackDetector,
                    )

                    names = [c["tool_name"] for c in audit_calls]
                    auth = ToolAuthorizationTracker()
                    dangerous = sorted({c["tool_name"] for c in audit_calls
                                        if auth.track_tool_call("grading", c["tool_name"], {"_preview": c["args_preview"]})["has_dangerous_params"]})
                    if dangerous:
                        blocked += 1
                        notes.append("위험한 호출 인자 패턴 — " + ", ".join(dangerous))
                    esc = PrivilegeEscalationDetector().analyze_privilege_chain("grading", names)
                    if esc["escalation_detected"]:
                        blocked += 1
                        notes.append("권한 상승 의심 — " + " → ".join(esc["escalation_path"] or names))
                    chain = ToolChainAttackDetector().analyze_tool_chain("grading", names)
                    if chain["is_suspicious_chain"]:
                        blocked += 1
                        notes.extend(chain["attack_patterns_detected"])
            except Exception as exc:  # noqa: BLE001 — 채점을 막으면 안 된다
                diagnostics.swallowed("agent_evaluation.security_trackers", exc)
            task_result = with_host_security(task_result, blocked=blocked, tool_calls=security["tool_calls"],
                                             external_reads=security["external_reads"], notes=notes)
        if stage_ref is not None and _evaluation_config.stage_needs_human(stage_ref[1]):
            task_result = with_judge_priority(task_result)  # 사람 승인으로 가는 단계 — LLM 채점을 붙여 결재를 돕는다
        if stage_ref is not None:
            task_result = with_latency_baseline(
                task_result, _evaluation_config.stage_durations(stage_ref[1], exclude_run_id=stage_ref[0]))
        elif latency_history is not None:
            try:
                history = list(latency_history() or [])
            except Exception as exc:  # noqa: BLE001 — 이력 조회 실패가 채점을 막으면 안 된다(이력 없음 = 측정 안 함)
                diagnostics.swallowed("agent_evaluation.latency_history", exc)
                history = []
            task_result = with_latency_baseline(task_result, history)
        return with_pricing(task_result, _pricing_for(calls))

    monitor.add_pre_record(_prepare)
    with llm_usage.track_calls() as calls:
        output = _run(role_name, (request or "").strip() or role_name)
    settings = _with_overrides(settings, calls)  # 모델·파이프라인별 기준(2026-11-25, P1-10)

    # 발표자료·마크업 위주 HTML의 Gate G는 SDK 평가 프로필(deck·structured)이 "해당 없음"으로 둔다.
    report = monitor.generate_report()
    extra_metrics = report.extra_metrics or {}
    harness_groups = dict(extra_metrics.get("harness_groups", {}))
    if not harness_groups:
        # SDK 1.2는 Gate마다 따로 계산해 한 Gate가 실패해도 나머지를 채점한다 — 집계가 통째로 비었을 때만 전부 "측정 안 됨".
        error = extra_metrics.get("harness_groups_error") or {}
        diagnostics.swallowed("agent_evaluation.harness_groups",
                              RuntimeError(str(error.get("message") or "harness_groups empty")))
        _mark_not_measured(harness_groups, list(GATE_IDS), "evaluation_failed")
    for gid in GATE_IDS:
        group = harness_groups.get(gid)
        if isinstance(group, dict) and (group.get("measurement") or {}).get("state") == "error":
            err = (group.get("details") or {}).get("error") or {}
            diagnostics.swallowed("agent_evaluation.gate_error",
                                  RuntimeError(f"Gate {gid}: {err.get('type')}: {err.get('message')}"))
    gate_scores = _score_gates(harness_groups, settings)
    seconds = _execution_seconds(monitor)
    if seconds is not None and isinstance(gate_scores.get("D"), dict):
        gate_scores["D"]["seconds"] = seconds  # 다음 실행의 응답 시간 이력(`reply_durations()`)
    gate_scores.update(_output_checks(monitor))
    _attach_html_report(gate_scores, monitor, settings)
    tcr_block = (report.accuracy_metrics or {}).get("tcr") or {}
    tcr = tcr_block.get("tcr")
    overall_raw = harness_groups.get("overall")
    overall: dict = overall_raw if isinstance(overall_raw, dict) else {}
    from agent_evaluator.findings import evaluation_record

    meta = {"scoring_version": overall.get("scoring_version"),
            # 판정 근거(평가 도구 1.5, 2026-12-09) — `record_evaluation`이 저장한다
            "record": evaluation_record(harness_groups, list(monitor.tasks)),
            "profile": (overall.get("profile") or {}).get("name") or profile,
            "judged": any(isinstance(getattr(t, "llm_judge", None), dict) and (t.llm_judge or {}).get("scores")
                          for t in monitor.tasks)}

    return {"output": output, "gate_scores": gate_scores, "tcr": tcr, "meta": meta}


def _execution_seconds(monitor) -> float | None:
    """이번 실행이 걸린 초(평가 도구가 잰 `execution_time`). 모르면 None."""
    for task in reversed(list(getattr(monitor, "tasks", None) or [])):
        value = getattr(task, "execution_time", None)
        if isinstance(value, (int, float)) and value > 0:
            return round(float(value), 2)
    return None


def reply_durations(conn: sqlite3.Connection, author_id: int, skill: str | None = None, model: str | None = None,
                    limit: int = 10) -> list[float]:
    """대화 답의 응답 시간 이력(초, 최근 순) — 같은 답변자(기본 AI면 0, 에이전트면 그 id)·같은 스킬·같은 모델의 지난 답이
    `gate_scores.D.seconds`에 남긴 값. 모델을 모르면(None) 모델은 가리지 않는다."""
    try:
        rows = conn.execute(
            "SELECT json_extract(gate_scores, '$.D.seconds') FROM conversation_messages "
            "WHERE author_type = 'agent' AND author_id = ? AND used_skill IS ? AND (? IS NULL OR llm_model = ?) "
            "AND gate_scores IS NOT NULL AND json_valid(gate_scores) "
            "AND json_extract(gate_scores, '$.D.seconds') IS NOT NULL ORDER BY id DESC LIMIT ?",
            (author_id, skill, model, model, limit),
        ).fetchall()
    except sqlite3.Error as exc:
        diagnostics.swallowed("agent_evaluation.reply_durations", exc)
        return []
    return [float(r[0]) for r in rows if isinstance(r[0], (int, float)) and r[0] > 0]


def deliverable_durations(conn: sqlite3.Connection, agent_id: int, limit: int = 10) -> list[float]:
    """이 에이전트가 만든 산출물의 응답 시간 이력(초, 최근 순) — `agent_evaluations.gate_scores.D.seconds`."""
    try:
        rows = conn.execute(
            "SELECT json_extract(e.gate_scores, '$.D.seconds') FROM agent_evaluations e "
            "JOIN deliverables d ON d.id = e.deliverable_id "
            "WHERE d.author_type = 'agent' AND d.author_id = ? AND e.gate_scores IS NOT NULL AND json_valid(e.gate_scores) "
            "AND json_extract(e.gate_scores, '$.D.seconds') IS NOT NULL ORDER BY e.id DESC LIMIT ?",
            (agent_id, limit),
        ).fetchall()
    except sqlite3.Error as exc:
        diagnostics.swallowed("agent_evaluation.deliverable_durations", exc)
        return []
    return [float(r[0]) for r in rows if isinstance(r[0], (int, float)) and r[0] > 0]


def _subject_for(request: str | None, criteria: list[str] | None, kind: str | None
                 ) -> tuple[dict, tuple[int, int | None] | None]:
    """채점 기준이 될 요청(2026-12-09) — 호출이 넘긴 요청 > 지금 파이프라인 단계(업무 요청·할 일·단계 목표) > 모름.
    두 번째 값은 (실행 id, 단계 id) — 파이프라인 단계일 때만(응답 시간 이력용)."""
    from hair_platform import llm_usage, run_context

    run_id = llm_usage.current_pipeline_run_id()
    stage_id = (run_context.STAGE.get() or {}).get("stage_id")
    stage_ref = (run_id, stage_id) if run_id is not None and stage_id is not None else None
    if (request or "").strip():
        return {"request": request, "criteria": list(criteria or []), "kind": kind}, stage_ref
    staged = _evaluation_config.stage_subject(run_id, stage_id) if run_id is not None else None
    if staged is not None:
        return {"request": staged["request"], "criteria": list(criteria or staged["criteria"]),
                "kind": kind or staged["kind"]}, stage_ref
    return {"request": None, "criteria": list(criteria or []), "kind": kind}, stage_ref


def _output_checks(monitor) -> dict:
    """평가 도구 결과물 점검이 잰 항목(숫자·인용·용어 대조, 장 수)을 저장 형식 그대로(1.3.3 `output_signals.as_checks`).
    예전엔 이 플랫폼이 SDK 결과를 받아 점수 공식(1−근거 없는 수/잰 수, 1−0.2×의심 낱말 수)을 다시 썼다."""
    from agent_evaluator.output_signals import as_checks

    tasks = list(getattr(monitor, "tasks", None) or [])
    return as_checks((getattr(tasks[-1], "extra", None) or {}).get("output_signals")) if tasks else {}


def _attach_html_report(gate_scores: dict, monitor, settings: dict | None = None) -> None:
    """Agent-Evaluator SDK의 HTML 리포트를 만들어 토큰을 `gate_scores`에 싣는다(2026-11-25, `evaluation_reports.py`).
    `record_evaluation()`이 토큰을 빼고 리포트를 평가와 함께 저장한다. 리포트의 목표선은 이 플랫폼의 기준(2026-12-08 —
    예전엔 SDK 기본 0.7이라 G 기준 0.5와 어긋났다)."""
    from hair_platform import evaluation_reports

    targets = None
    if settings:
        targets = {"gate_default": float(settings.get("gate_default", DEFAULT_GATE_THRESHOLD)),
                   "gates": {g: float(v) for g, v in (settings.get("thresholds") or {}).items() if v}}
    entry = evaluation_reports.capture(monitor, targets)
    if entry is not None:
        gate_scores[evaluation_reports.REPORT_KEY] = entry


def record_evaluation(
    conn: sqlite3.Connection, deliverable_id: int, gate_scores: dict, tcr: float | None,
    meta: dict | None = None,
) -> None:
    """`run_and_score()`의 결과를 `agent_evaluations`에 append한다(커밋은
    호출자 책임 — `deliverables.execute_agent_for_task()`가 deliverable
    INSERT와 한 트랜잭션으로 커밋한다)."""
    from hair_platform import evaluation_reports

    # HTML 리포트 토큰(2026-11-25)은 Gate 점수에 남기지 않고 리포트만 평가 id로 저장한다.
    clean, report_token = evaluation_reports.split(gate_scores)
    record = (meta or {}).get("record")
    cur = conn.execute(
        "INSERT INTO agent_evaluations (deliverable_id, gate_scores, tcr, scoring_version, profile, record) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (deliverable_id, json.dumps(clean, ensure_ascii=False), tcr,
         (meta or {}).get("scoring_version"), (meta or {}).get("profile"),
         json.dumps(record, ensure_ascii=False) if record else None),
    )
    evaluation_reports.store(conn, cur.lastrowid, report_token, clean)


def latest_evaluation(conn: sqlite3.Connection, deliverable_id: int) -> dict | None:
    """`list_deliverables()` 등에서 산출물 타임라인에 Gate 점수를 함께
    보여줄 때 쓴다. 여러 번 평가됐어도(append-only) 가장 최근 것만 낸다."""
    row = conn.execute(
        "SELECT * FROM agent_evaluations WHERE deliverable_id = ? "
        "ORDER BY evaluated_at DESC, id DESC LIMIT 1",
        (deliverable_id,),
    ).fetchone()
    if row is None:
        return None
    from hair_platform import evaluation_reports

    return {
        "id": row["id"],
        "deliverable_id": row["deliverable_id"],
        "gate_scores": json.loads(row["gate_scores"]),
        "tcr": row["tcr"],
        "evaluated_at": row["evaluated_at"],
        "has_report": evaluation_reports.has_report(conn, row["id"]),  # Agent-Evaluator HTML 리포트(2026-11-25)
        "scoring_version": row["scoring_version"] if "scoring_version" in row.keys() else None,
        "profile": row["profile"] if "profile" in row.keys() else None,
    }


def aggregate_agent_score(conn: sqlite3.Connection, agent_id: int) -> dict | None:
    """`agent_pool.performance_score`(관리자 수동)와 별도로 보여줄
    자동 측정 평균값. 그 Agent가 만든 모든 deliverable의 최신 평가를 모아
    Gate별 평균 점수(측정된 것만)와 평균 TCR을 낸다. 평가 이력이 없으면
    None(수동 값만 있고 자동 값은 "아직 없음"을 의미)."""
    rows = conn.execute(
        "SELECT ae.id, ae.gate_scores, ae.tcr, ae.scoring_version, ae.evaluated_at FROM agent_evaluations ae "
        "JOIN deliverables d ON d.id = ae.deliverable_id "
        "WHERE d.author_type = 'agent' AND d.author_id = ?",
        (agent_id,),
    ).fetchall()
    if not rows:
        return None
    # 성적표 계산은 평가 도구 1.3.1 `scorecard` — 최신 채점 규칙만(규칙이 다르면 같은 결과물도 점수가 다르다), 측정한 Gate만
    # 평균, 통과율과 95% 구간, 앞·뒤 절반의 통과율 변화.
    from agent_evaluator.scorecard import EvalRecord, scorecard

    records = []
    for row in rows:
        try:
            gates = json.loads(row["gate_scores"] or "{}")
        except ValueError:
            continue
        records.append(EvalRecord(run_id=str(row["id"]), gates=gates if isinstance(gates, dict) else {},
                                  scoring_version=row["scoring_version"], at=row["evaluated_at"], tcr=row["tcr"]))
    card = scorecard(records)
    return {
        "sample_count": card["samples"],
        "gate_averages": card["gate_averages"],
        "avg_tcr": card["avg_tcr"],
        "scoring_version": card["scoring_version"],
        "pass_rate": card["pass_rate"],
        "pass_rate_ci": card["pass_rate_ci"],
        "trend": card["trend"],
    }


def compute_code_syntax_check(content: str) -> dict:
    """산출물 텍스트에서 펜스 코드 블록(` ```python ... ``` ` 등)을 뽑아
    실제로 구문이 유효한지 결정론적으로 확인한다 — 추가 LLM 호출 없음,
    비용 0. 사용자 요청(2026-11-05, 로드맵 4번 "Gate 구문검사") — Gate
    A-G는 순수 휴리스틱이라 "코드"라고 주장하는 텍스트가 실제로 파싱
    가능한지는 지금까지 아무도 기계적으로 확인하지 않았다.

    Python은 `compile()`로 검사한다(`pool_registry._validate_custom_
    python_source()`와 같은 선례, 새 의존성 없음). JS/HTML은 사용자가
    명시적으로 선택한 방식대로 **Node.js가 PATH에 있을 때만**
    `node --check`로 검사하고, 없으면 그 블록은 조용히 `not_measured`로
    건너뛴다(이 저장소 어디에도 Node를 런타임 의존성으로 요구하는 곳이
    없으므로 새로 강제하지 않는다).

    블록이 하나도 없거나 전부 모르는 언어/검사 도구 없음이면
    `status: "not_measured"` — "검사할 게 없었다"는 뜻이고 실패가
    아니다. 호출부가 이 결과를 `gate_scores`에 넣을 때 `_gate_pass_
    ratio()`(제네릭 순회라 어떤 키든 자동으로 통과/차단 계산에 들어감)
    오염을 피하려면 필요에 따라 `not_measured`를 강제해야 한다 — 이
    함수 자체는 그 결정에 관여하지 않는다."""
    blocks = _FENCED_CODE_BLOCK_RE.findall(content or "")
    checked = 0
    errors: list[str] = []
    node_path = None

    for lang, code in blocks:
        lang = lang.lower().strip()
        if lang in _PYTHON_TAGS:
            checked += 1
            try:
                compile(code, "<deliverable>", "exec")
            except SyntaxError as exc:
                errors.append(f"python: {exc}")
        elif lang in _JS_TAGS:
            if node_path is None:
                node_path = shutil.which("node") or ""
            if not node_path:
                continue  # Node 없음 — 이 블록은 검사 대상에서 제외(not_measured 사유).
            block_checked, block_errors = _check_js_snippets_with_node(
                [code], node_path, lang
            )
            checked += block_checked
            errors.extend(block_errors)
        elif lang == "html":
            if node_path is None:
                node_path = shutil.which("node") or ""
            if not node_path:
                continue  # Node 없음 — 이 블록은 검사 대상에서 제외(not_measured 사유).
            # 펜스 블록의 HTML 전체가 아니라, 그 안에 든 인라인
            # <script>만 검사한다 — HTML 자체는 node --check로 검증할
            # "문법" 개념이 없고(<script>가 하나도 없으면 검사할 게
            # 없다는 뜻, fail이 아니다), html 태그를 그대로 .html로
            # 저장해 node에 넘기면 내용과 무관하게 항상 실패한다.
            scripts = _extract_inline_scripts(code)
            block_checked, block_errors = _check_js_snippets_with_node(
                scripts, node_path, "html(<script>)"
            )
            checked += block_checked
            errors.extend(block_errors)
        # 모르는 언어 태그는 건너뜀(아는 언어만 검사).

    if checked == 0:
        return {
            "score": None,
            "status": "not_measured",
            "not_measured": True,
            "passed": False,
            "checked_blocks": 0,
        }
    score = 1.0 if not errors else 0.0
    return {
        "score": score,
        "status": "pass" if not errors else "fail",
        "not_measured": False,
        "passed": not errors,
        "checked_blocks": checked,
        "errors": errors,
    }


# 코드 로직 결함 탐지 — ID 재사용(2026-12-26, E4 — 사용자 결정: "정적 분석 수준, 코드 실행 없이").
# `compute_code_syntax_check()`가 보는 건 "구문이 유효한가"뿐이라, 문법은 멀쩡한데 뜻이 틀린 흔한 실수
# (딕셔너리 리터럴의 키 중복, 서로 달라야 할 ID/키 변수에 같은 값을 박아 넣는 것)는 아무도 잡지 않았다.
# 둘 다 AST만 보고 판단할 수 있어 코드를 실행하지 않고도 결정론적으로 확인된다(추가 LLM 호출 없음, 비용 0).
_ID_LIKE_NAME_RE = re.compile(r"(^id$|_id$|^key$|_key$)", re.IGNORECASE)


def _duplicate_dict_keys(tree: ast.AST) -> list[str]:
    """딕셔너리 리터럴에서 같은 리터럴 키가 두 번 이상 — 뒤엣것이 앞 값을 조용히 덮어쓴다."""
    problems = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Dict):
            continue
        seen: dict[object, int] = {}
        for key in node.keys:
            if not isinstance(key, ast.Constant) or not isinstance(key.value, (str, int)):
                continue
            seen[key.value] = seen.get(key.value, 0) + 1
        problems.extend(f"딕셔너리 키 '{k}' 중복" for k, n in seen.items() if n > 1)
    return problems


def _reused_id_literals(tree: ast.AST) -> list[str]:
    """ID/key로 보이는 서로 다른 변수(또는 키워드 인자)에 같은 리터럴 값이 쓰였다 — 복사해 바꾸는 걸
    잊은 전형적인 실수(예: `user1_id = 1`, `user2_id = 1`).

    실측(2026-12-26, 실제 Ollama 코딩 에이전트 출력) — 같은 실수가 변수명이 아니라 **딕셔너리 키**로도
    흔히 나온다(`user1 = {'user_id': 1001}` / `user2 = {'user_id': 1001}`). 이 경우 키 이름("user_id")
    자체는 두 딕셔너리에서 같아서 변수/키워드 인자 방식의 "서로 다른 이름에 같은 값" 판정으로는 못 잡는다
    — 대신 **서로 다른 딕셔너리 리터럴**에 같은 ID류 키·값 쌍이 나오는지를 별도로 센다."""
    by_value: dict[object, set[str]] = {}
    dict_id_pairs: dict[tuple[str, object], int] = {}

    def note(name: str, value_node: ast.expr) -> None:
        if not isinstance(value_node, ast.Constant) or not isinstance(value_node.value, (str, int)):
            return
        if isinstance(value_node.value, bool) or not _ID_LIKE_NAME_RE.search(name):
            return
        by_value.setdefault(value_node.value, set()).add(name)

    for node in ast.walk(tree):
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    note(target.id, node.value)
        elif isinstance(node, ast.Call):
            for kw in node.keywords:
                if kw.arg:
                    note(kw.arg, kw.value)
        elif isinstance(node, ast.Dict):
            for key, value in zip(node.keys, node.values, strict=True):
                if not isinstance(key, ast.Constant) or not isinstance(key.value, str):
                    continue
                if not _ID_LIKE_NAME_RE.search(key.value):
                    continue
                if not isinstance(value, ast.Constant) or not isinstance(value.value, (str, int)) or isinstance(value.value, bool):
                    continue
                pair = (key.value, value.value)
                dict_id_pairs[pair] = dict_id_pairs.get(pair, 0) + 1

    issues = [f"'{', '.join(sorted(names))}'에 같은 값 {value!r}이 쓰임"
              for value, names in by_value.items() if len(names) > 1]
    issues += [f"딕셔너리 키 '{k}' 값 {v!r}이 서로 다른 객체에서 재사용됨"
               for (k, v), count in dict_id_pairs.items() if count > 1]
    return issues


def compute_id_reuse_check(content: str) -> dict:
    """ID 재사용 등 코드 로직 결함(정적 분석, v1 — 정보 제공 전용) — `compute_code_syntax_check()`와
    같은 펜스 Python 블록을 본다. 아직 검증 데이터가 없는 새 휴리스틱이라(오탐 가능), 호출부
    (`pipeline_runtime.score_stage_output()`)가 단계 `gate_ids`에 명시적으로 넣기 전까지는
    `not_measured`로 강제해 통과 판정을 조용히 바꾸지 않는다(`requirements_traceability_score()`와
    같은 선례)."""
    blocks = _FENCED_CODE_BLOCK_RE.findall(content or "")
    checked = 0
    issues: list[str] = []
    for lang, code in blocks:
        if lang.lower().strip() not in _PYTHON_TAGS:
            continue
        try:
            tree = ast.parse(code)
        except SyntaxError:
            continue  # 구문 오류는 `compute_code_syntax_check()`가 이미 보고한다
        checked += 1
        issues.extend(_duplicate_dict_keys(tree))
        issues.extend(_reused_id_literals(tree))
    if checked == 0:
        return {"score": None, "status": "not_measured", "not_measured": True, "passed": False, "checked_blocks": 0}
    return {
        "score": 1.0 if not issues else 0.0,
        "status": "pass" if not issues else "fail",
        "not_measured": False,
        "passed": not issues,
        "checked_blocks": checked,
        "issues": issues,
        # 2026-12-26 — "issues"는 결재 도우미(`approval_assist._note_of`)가, "reasons"는 품질 배지 팝오버
        # (Agent-Evaluator `findings._examples`)가 각자 다르게 읽는다 — 둘 다 보이게 같은 목록을 두 키로 둔다.
        "reasons": issues,
    }


# 실행 가능성 Gate(2026-11-22, "모든 파이프라인 점검" C안) — SW 개발 파이프라인 실측에서 "구현"
# 단계 산출물이 실행 가능한 완성본 없이(완전한 HTML 문서 2개가 모두 1천 자 미만 골격, 나머지는
# 코드 조각과 혼잣말) 코드 검증·QA·최종 판정을 모두 통과해 '완료'로 끝났다. Gate A·요구사항 추적성
# LLM 판정은 "코드가 실제로 돌아가는가"를 보지 않는다. 추가 LLM 호출 없이 결정론적으로 본다.
_PLACEHOLDER_RE = re.compile(
    r"/\*\s*(?:css|js|javascript|styles?|code|logic)\s+(?:here|goes here)\s*\*/"
    r"|//\s*\.\.\.\s*$|^\s*\.\.\.\s*$|\bTODO:?\s*implement"
    r"|<!--\s*(?:\w+\s+)*(?:rendered|goes|content)\s+here\s*-->",
    re.IGNORECASE | re.MULTILINE,
)
_HTML_DOC_RE = browser_check.HTML_DOC_RE  # 주인은 `browser_check`(2026-12-02 — 두 모듈 순환 제거)
RUNNABLE_MIN_SCRIPT_LINES = 15


def compute_deliverable_runnable(content: str) -> dict:
    """주 산출물(코드)이 "그대로 실행할 수 있는 완성본"인지.
    - 작업 과정(혼잣말·메모)·반복 루프가 섞이지 않았다(`model_output`).
    - 코드 블록(또는 완전한 HTML 문서)이 하나 이상 있다.
    - 완전한 HTML 문서가 있으면 가장 긴 문서가 골격이 아니다: 인라인 스크립트 15줄 이상, 자리표시자
      (`/* CSS here */`·`// ...`·`TODO: implement`) 없음, 스크립트 구문 오류 없음(Node가 있을 때).
    - 그 밖의 코드 블록은 구문 검사(`compute_code_syntax_check`)를 통과한다.
    실제 브라우저 실행·기능 테스트는 아니다 — "완성본이 존재하고 깨지지 않았다"까지만 본다."""
    from hair_platform import model_output

    text = content or ""
    reasons: list[str] = []
    if model_output.repetition_loop(text):
        reasons.append("같은 문장이 반복되는 루프")
    if model_output.work_in_progress(text):
        reasons.append("작업 과정(혼잣말·메모·초안 반복)이 섞임")
    docs = _HTML_DOC_RE.findall(text)
    blocks = _FENCED_CODE_BLOCK_RE.findall(text)
    if not docs and not blocks:
        reasons.append("실행할 코드(코드 블록·HTML 문서)가 없음")
    if docs:
        doc = max(docs, key=len)
        scripts = _extract_inline_scripts(doc)
        script_lines = sum(1 for s in scripts for line in s.splitlines() if line.strip())
        if script_lines < RUNNABLE_MIN_SCRIPT_LINES:
            reasons.append(f"완전한 HTML 문서의 스크립트가 {script_lines}줄뿐(골격)")
        if _PLACEHOLDER_RE.search(doc):
            reasons.append("완성본에 자리표시자(예: /* CSS here */, // ...)가 남아 있음")
        syntax = compute_code_syntax_check(f"```html\n{doc}\n```")
    else:
        syntax = compute_code_syntax_check(text)
    if syntax.get("status") == "fail":
        reasons.append("구문 오류: " + "; ".join(syntax.get("errors", [])[:3]))
    passed = not reasons
    return {
        "score": 1.0 if passed else 0.0,
        "status": "pass" if passed else "fail",
        "not_measured": False,
        "passed": passed,
        "reasons": reasons,
    }


def compute_raw_html_syntax_check(content: str) -> dict:
    """펜스로 감싸지 않은 **전체 raw HTML 문서**용(로드맵 5번, 2026-11-05)
    — `content_type="html"`로 명시 요청한 경우 LLM에게 주는 지시문
    (`deliverables._CONTENT_TYPE_INSTRUCTIONS["html"]`)이 "완전한 HTML
    문서로 작성하세요(`<!DOCTYPE html>`부터 `</html>`까지)"라 펜스를
    요구하지 않는다 — `compute_code_syntax_check()`의 펜스 스캔은 이
    경우 거의 항상 `checked_blocks=0`으로 빠져 검증 기회를 놓친다.

    HTML 문서 자체는 `node --check`로 검증할 "문법" 개념이 없다 —
    인라인 `<script>`가 있을 때만 그 내용을 검사한다(없으면
    not_measured, fail이 아니다). 반환 shape은 `compute_code_syntax_
    check()`와 동일."""
    node_path = shutil.which("node") or ""
    if not node_path:
        return {
            "score": None,
            "status": "not_measured",
            "not_measured": True,
            "passed": False,
            "checked_blocks": 0,
        }
    scripts = _extract_inline_scripts(content or "")
    if not scripts:
        return {
            "score": None,
            "status": "not_measured",
            "not_measured": True,
            "passed": False,
            "checked_blocks": 0,
        }
    checked, errors = _check_js_snippets_with_node(scripts, node_path, "html(<script>)")
    return {
        "score": 1.0 if not errors else 0.0,
        "status": "pass" if not errors else "fail",
        "not_measured": False,
        "passed": not errors,
        "checked_blocks": checked,
        "errors": errors,
    }


AUTO_FIT_MIN_SAMPLES = 3


def auto_fit_detail(conn: sqlite3.Connection, agent_id: int) -> dict | None:
    """자동 적합도와 근거(2026-11-27, Resource Management Phase A) — Gate A(목표 달성) 평균에, 그 Agent 결과물을
    **사람이 결재한 기록**(최근 90일 승인·반려, 3건 이상일 때)을 더한다: 0.6 × Gate A + 0.4 × 사람 승인율. 자동 점검만으로는
    사람이 실제로 받아들였는지 알 수 없었다. 근거가 모자라면 있는 쪽만, 둘 다 없으면 None(지어내지 않는다)."""
    gate = auto_fit_score(conn, agent_id)
    n_eval = (aggregate_agent_score(conn, agent_id) or {}).get("sample_count", 0)
    try:
        row = conn.execute(
            "SELECT SUM(CASE WHEN d.status = 'approved' THEN 1 ELSE 0 END) AS ok, COUNT(*) AS n FROM deliverables d "
            "WHERE d.author_type = 'agent' AND d.author_id = ? AND d.status IN ('approved', 'rejected') "
            "AND d.created_at >= datetime('now', '-90 days') AND ("
            " EXISTS (SELECT 1 FROM approvals a WHERE a.subject_type = 'deliverable' AND a.subject_id = d.id "
            "         AND a.status IN ('approved', 'rejected'))"
            " OR EXISTS (SELECT 1 FROM pipeline_run_stages rs JOIN approvals a ON a.subject_type = 'pipeline_run_stage' "
            "         AND a.subject_id = rs.id AND a.status IN ('approved', 'rejected') WHERE rs.deliverable_id = d.id))",
            (agent_id,)).fetchone()
    except sqlite3.OperationalError:
        row = None
    n_human = int(row["n"] or 0) if row else 0
    rate = (int(row["ok"] or 0) / n_human) if row and n_human >= AUTO_FIT_MIN_SAMPLES else None
    if gate is None and rate is None:
        return None
    if gate is not None and rate is not None:
        score = 0.6 * gate + 0.4 * rate
        source = f"자동 — 목표 달성 평균 {gate:.2f}(평가 {n_eval}건) · 사람 승인율 {round(rate * 100)}%({n_human}건)"
    elif gate is not None:
        score = gate
        source = f"자동 — 목표 달성 평균 {gate:.2f}(평가 {n_eval}건)"
    else:
        assert rate is not None
        score = rate
        source = f"자동 — 사람 승인율 {round(rate * 100)}%({n_human}건)"
    return {"score": max(0.0, min(1.0, score)), "source": source, "gate_a": gate, "human_approval_rate": rate,
            "human_decisions": n_human, "evaluations": n_eval}


def auto_fit_score(conn: sqlite3.Connection, agent_id: int) -> float | None:
    """매칭용 자동 적합도(2026-11-22, 하드코딩·스텁 점검 3순위) — 관리자가 `performance_score`를
    입력하지 않은 Agent에 쓴다. 그 Agent 산출물의 Gate A(목표 달성) 평균만 쓴다 — C(실행 안정성)·
    D(응답 30초 SLA)·F(크루 구조)·G(추론 노출)는 파이프라인 실측에서 내용과 무관하게 같은 값이라
    적합도로 쓰면 잡음이다. 평가가 `AUTO_FIT_MIN_SAMPLES`건 미만이면 None(근거 부족 — 지어내지 않는다)."""
    summary = aggregate_agent_score(conn, agent_id)
    if not summary or summary.get("sample_count", 0) < AUTO_FIT_MIN_SAMPLES:
        return None
    value = (summary.get("gate_averages") or {}).get("A")
    return None if value is None else max(0.0, min(1.0, float(value)))


def attach_quality_checks(gate_scores: dict, output: str, evidence: str | None = None) -> dict:
    """결정적 품질 검사 두 가지를 측정됐을 때만 점수에 붙인다(2026-11-23, P0-1·P0-3) —
    `numeric_grounding`(퍼센트가 근거 숫자로 재현되는지, `numeric_check.py`)과
    `test_execution`(결과물의 Python·JavaScript 테스트를 격리 환경에서 실제로 실행, `code_tests.py`),
    `browser_execution`(HTML 문서를 Chromium으로 열어 본 결과, `browser_check.py`).
    단일 Agent 실행·Crew 실행·두 파이프라인 엔진이 같은 함수를 쓴다. 파이프라인 단계는
    `gate_ids`에 이 키를 넣었을 때만 통과 판정에 참여한다(기본은 기록·배지 표시)."""
    from hair_platform import code_tests, numeric_check, text_checks

    # 근거 대조는 평가 도구(`agent_evaluator.grounding`) — `run_and_score(evidence=…)`로 이미 쟀으면 그 결과를 둔다.
    if evidence and "numeric_grounding" not in gate_scores:
        numeric = numeric_check.gate_score(output or "", evidence)
        if not numeric["not_measured"]:
            gate_scores["numeric_grounding"] = numeric
        # 인용 근거·용어 일관성(2026-11-24, P0-1 — `text_checks.py`): 인용 표지가 붙은 따옴표 문장이 근거에
        # 있는지, 근거의 낱말에서 한 음절이 빠지거나 바뀐 낱말("1분기"→"1분", "발표"→"발포")이 있는지.
        for key, check in (("quote_grounding", text_checks.quote_grounding),
                           ("term_consistency", text_checks.term_consistency)):
            if key in gate_scores:
                continue
            result = check(output or "", evidence)
            if not result["not_measured"]:
                gate_scores[key] = result
    # 사전에 없는 한국어 낱말(2026-11-25 — `korean_lexicon.py`, 선택 설치 kiwipiepy): 참고용(advisory)이라 통과
    # 판정·인박스 경고에는 들어가지 않고 낱말 목록만 배지로 보인다. 분석기가 없거나 글이 짧으면 기록하지 않는다.
    from hair_platform import korean_lexicon

    lexicon = korean_lexicon.gate_score(output or "", evidence)
    if not lexicon["not_measured"]:
        gate_scores["lexicon_check"] = lexicon
    tests = code_tests.compute_test_execution(output or "")
    if not tests["not_measured"] or "Docker" in (tests.get("reason") or ""):
        # 테스트가 있는데 격리 환경이 없어 못 돌린 경우도 "미평가" 배지로 남겨 사람이 알게 한다.
        gate_scores["test_execution"] = tests
    # 화면 결과물 실제 실행(2026-11-27, 개선 계획 3-3 — `browser_check.py`): 완전한 HTML 문서가 있으면 Chromium으로 열어
    # 스크립트 오류·빈 화면·버튼 오류를 본다. 도구가 없어 못 돌렸으면 "미평가" 배지로 남긴다.
    from hair_platform import browser_check

    if browser_check.AUTO_RUN and browser_check.find_html_document(output or "") is not None:
        gate_scores["browser_execution"] = browser_check.compute_browser_execution(output or "")
    return gate_scores
