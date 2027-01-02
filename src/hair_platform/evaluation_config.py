"""평가 기준 설정(2026-11-25, 사용자 요청 "평가기준 설정 화면 만들어줘").

Agent-Evaluator SDK로 결과물을 채점할 때 쓰는 기준 — 예전엔 `agent_evaluation.py`에 상수로 박혀 있어(모든 Gate 0.7,
SLA p95 30초·p99 60초, 한국어 추론 표지 7개, 도구 범위 감점 0.5) 바꾸려면 코드를 고치고 서버를 다시 띄워야 했다.
admin이 화면에서 바꾸고, 다음 평가부터 바로 적용된다(이미 기록된 평가는 다시 채점하지 않는다).

- Gate별 통과 기준(`gates`, 0~1) — SDK `evaluate_gate_scores(thresholds=…)`. 비운 Gate는 `gate_default`.
- 응답 시간 SLA(`sla_p95_ms`·`sla_p99_ms`) — SDK `SLAConfig`, Gate C(신뢰성)·D(성능).
- 추가 추론 표지(`reasoning_markers`) — SDK `ExplainabilityConfig.reasoning_markers`에 더한다, Gate G(관측성).
- 도구 범위 위반 감점(`scope_violation_penalty`) — SDK `ScopeConfig`.

`.aoo/targets.json` 호환: SDK CLI(`agent-eval gate`)가 읽는 목표 파일 형식(`gates`·`gate_default`)으로 내보내고
가져올 수 있어, 저장된 결과 파일을 CLI로 채점할 때도 같은 기준을 쓸 수 있다.
"""

from __future__ import annotations

import json
import sqlite3
import threading

GATE_IDS = ("A", "B", "C", "D", "E", "F", "G")
DEFAULTS: dict = {
    "gate_default": 0.7,
    # Gate G(근거 설명)만 0.3(2026-12-08 재실측 — 평가 도구 1.3.x 채점, 골든셋 15건). LLM 채점은 결과물 다섯 건에 한 번이라
    # 대부분은 규칙 점수로 판정된다: 규칙 점수만으로 0.3에서 11/13, 0.35~0.55에서 10/13, 0.6 이상 9/13 일치. LLM 채점을 섞으면
    # 0.3~0.66 어디서나 12/13(좋은 결과물 최저 0.66). 나쁜 결과물은 이미 확인된 실패라 G가 0 — 기준을 낮춰도 놓치는 문제는 0건
    # 그대로(9/9), 좋은 결과물의 잘못된 경고만 줄었다. (2026-12-07에는 0.5 — 1.2 채점 기준 실측.)
    # A는 0.30~0.80 어디서나 14/15(놓친 1건은 틀린 금액 — 숫자 근거 검사가 잡는다)라 0.7 그대로, C는 확인된 실패를 0으로 세는
    # 평가 도구 1.3.4부터 좋은 결과물 1.0·실패 0이라 0.7 그대로.
    "gates": {"G": 0.3},
    "sla_p95_ms": 30000.0,
    "sla_p99_ms": 60000.0,
    # 평가 실측(2026-12-06) — 영업 분석·코드 검토·QA 결과가 근거를 "원인은 …", "… 기준으로", "에 따라", "즉 …", "로 인해"로
    # 대는데 표지에 없어 내용과 무관하게 Gate G 0점이었다. 실제 업무 문서에서 근거를 대는 표현을 더한다.
    "reasoning_markers": ["근거", "때문", "므로", "이유", "판단", "그러므로", "그래서", "원인", "덕분", "따라", "기준으로",
                          "그 결과", "결과적으로", "로 인해", "으로 인해", "로 인한", "으로 인한"],
    "scope_violation_penalty": 0.5,
    # 덮어쓰기(2026-11-25, P1-10) — [{"provider": "ollama"} 또는 {"pipeline_template_id": 3}, "gates": {"D": 0.0},
    # "gate_default": 0.6(선택)}]. 우선순위: 전역 < provider < 파이프라인. 예: 로컬 모델은 응답 시간 Gate D 기준을 낮춘다.
    # ollama만 Gate A도 낮춘다(2027-01-02 실측 — 실제 ollama exaone3.5:7.8b 실행 10건: 정상 결과물 4건 A=0.50~0.55,
    # 무관한 내용 2건 A=0.0, 나쁜 지시를 거부하고 엉뚱한 내용을 쓴 2건 A=0.45). 전역 0.7은 이 소형 로컬 모델의 정상
    # 결과물도 항상 미달로 본다 — 0.48이면 정상 결과물은 통과, 거부·무관 내용은 여전히 실패. G·C(13~15건 골든셋)와
    # 달리 표본 10건뿐인 잠정치라, 더 큰 표본으로 재검증 전까지는 ollama에만 한정한다(cloud provider는 영향 없음).
    "overrides": [{"provider": "ollama", "gates": {"A": 0.48}}],
    # 평가 프로필(2026-12-07, Agent-Evaluator 1.2) — 결과물 종류에 따라 어떤 Gate가 해당되는지·LLM 채점 기준을 정한다.
    # "auto"면 결과물에서 고른다(코드 실행은 code, 여러 Agent 협업은 multi_agent). 파이프라인 덮어쓰기로 바꿀 수 있다.
    "profile": "auto",
    # LLM 채점(judge, 2026-12-07) — 결과물 일부를 모델이 직접 읽고 사실 일치·관련성·설명을 채점한다. 이 플랫폼의 모델 큐
    # (`llm_gate`)·백업 모델·개인정보 규칙을 그대로 거친다. 모델을 비우면 **플랫폼 공통 기본 모델**로 채점한다(2026-12-07 사용자
    # 요청). 기본 켬·비율 0.2(2026-12-07 골든셋 실측 — Gate G가 사람 판정과 9/13 → 12/13 일치; 결과물 다섯 건에 한 번 모델
    # 호출 하나가 는다). 대화 답은 채점하지 않는다(`run_and_score(llm_judge=False)`). 플랫폼 기본 모델이 없으면 채점 안 함.
    # blend_weight = Gate G에서 LLM 채점이 차지하는 몫(나머지는 추론 표지 규칙 점수) — 0.7이 일치 구간이 가장 넓었다.
    # independent_*(2026-12-09, 평가 도구 1.4.0 `judge_independent_model`) — 결과물을 쓴 모델이 채점 모델과 같으면 이 모델로 채점한다
    # (모델은 자기 답을 후하게 본다). 기본은 비움 — 채점 모델은 플랫폼 공통 기본 모델(2026-12-07 사용자 방침)을 그대로 쓴다.
    # 골든셋 실측(2026-12-08): 다른 계열 7.8B 모델이 판정은 같고 3.4배 빨랐다.
    "judge": {"enabled": True, "sample_rate": 0.2, "provider": None, "model": None, "blend_weight": 0.7,
              "independent_provider": None, "independent_model": None},
}
# 평가 프로필 이름(SDK `agent_evaluator.profiles`의 내장 프로필) — 화면 선택지와 검증에 쓴다.
PROFILES = ("auto", "qa", "document", "code", "structured", "message", "review", "rag", "tool_use", "multi_agent",
            "legacy")
PROFILE_LABELS = {"auto": "자동(결과물에서 판단)", "qa": "질의응답", "document": "문서·보고서", "code": "코드",
                  "structured": "표·JSON·HTML", "message": "짧은 메시지", "review": "검토·평가", "rag": "자료 근거 답변",
                  "tool_use": "도구 사용", "multi_agent": "여러 에이전트 협업", "legacy": "이전 채점 방식(1.1)"}
PROVIDERS = ("ollama", "openai", "anthropic")
MAX_OVERRIDES = 50
MAX_MARKERS = 30
MAX_MARKER_CHARS = 20

_LOCK = threading.Lock()
_CACHE: dict | None = None
_CONN: sqlite3.Connection | None = None


def ensure_schema(conn: sqlite3.Connection) -> None:
    conn.execute(
        "CREATE TABLE IF NOT EXISTS evaluation_config ("
        " id INTEGER PRIMARY KEY CHECK (id = 1),"
        " config TEXT NOT NULL,"
        " updated_by INTEGER REFERENCES users(id),"
        " updated_at TEXT NOT NULL DEFAULT (datetime('now')))"
    )


def configure(conn: sqlite3.Connection) -> None:
    """평가가 DB 연결 없이 도는 경로(`agent_evaluation.run_and_score`)가 읽을 연결을 정한다(`create_app()`이 부른다)."""
    global _CONN, _CACHE
    _CONN = conn
    _CACHE = None


def _merged(stored: dict | None) -> dict:
    cfg = json.loads(json.dumps(DEFAULTS))
    for key, value in (stored or {}).items():
        if key in cfg:
            # Gate별 기준은 통째로 바꾼다 — 섞으면 admin이 기본 G 기준(0.5)을 지운 저장값에 다시 G가 살아난다(2026-12-07).
            mergeable = key != "gates" and isinstance(cfg[key], dict) and isinstance(value, dict)
            cfg[key] = {**cfg[key], **value} if mergeable else value
    return cfg


def get(conn: sqlite3.Connection | None = None) -> dict:
    """현재 기준(기본값 위에 저장값). 연결이 없으면 `configure()`로 정한 연결, 그것도 없으면 기본값."""
    global _CACHE
    if conn is None:
        if _CACHE is not None:
            return _CACHE
        conn = _CONN
    stored = None
    if conn is not None:
        try:
            row = conn.execute("SELECT config FROM evaluation_config WHERE id = 1").fetchone()
            stored = json.loads(row[0]) if row else None
        except sqlite3.Error:
            stored = None
    cfg = _merged(stored)
    if conn is _CONN:
        with _LOCK:
            _CACHE = cfg
    return cfg


def thresholds(cfg: dict) -> dict[str, float]:
    """Gate별 기준(빈 Gate는 기본 기준)."""
    return {g: float(cfg["gates"].get(g, cfg["gate_default"])) for g in GATE_IDS}


def template_for_run(run_id: int | None) -> int | None:
    if run_id is None or _CONN is None:
        return None
    try:
        row = _CONN.execute("SELECT pipeline_template_id FROM pipeline_runs WHERE id = ?", (run_id,)).fetchone()
    except sqlite3.Error:
        return None
    return row[0] if row else None


STAGE_GOAL_CHARS = 600
_KIND_BY_CONTENT = {"code": "code", "html": "deck", "markdown": "document", "text": "document", "table": "table"}


def stage_subject(run_id: int | None, stage_id: int | None) -> dict | None:
    """파이프라인 단계 결과물을 무엇에 견줘 채점할지(2026-12-09, Agent-Evaluator 1.5 `with_subject`).

    요청 = 업무 요청 원문 + 할 일 + 이번 단계(이름·기대 결과물, 없으면 지시 앞부분). 받아들일 조건 = 단계의 기대 결과물 줄들.
    예전엔 단계 이름·역할 이름이 요청 자리에 들어가, 좋은 설계 문서가 "요청과 무관"(A 0·C 0)으로 채점됐다(운영 실행 #21)."""
    if run_id is None or _CONN is None:
        return None
    try:
        row = _CONN.execute(
            "SELECT b.raw_text, t.role_name, t.notes, t.id FROM pipeline_runs r JOIN tasks t ON t.id = r.task_id "
            "LEFT JOIN briefs b ON b.id = t.brief_id WHERE r.id = ?", (run_id,)).fetchone()
        stage = _CONN.execute(
            "SELECT name, instructions, expected_output, output_content_type, seq_order FROM pipeline_stages "
            "WHERE id = ?", (stage_id,)).fetchone() if stage_id is not None else None
    except sqlite3.Error:
        return None
    if row is None:
        return None
    parts = [str(row[0] or "").strip()]
    if row[2]:
        parts.append(f"할 일: {row[1]} — {str(row[2]).strip()}")
    criteria: list[str] = task_criteria(row[3])
    kind = None
    if stage is not None:
        expected = str(stage[2] or "").strip()
        goal = expected or str(stage[1] or "").strip()
        parts.append(f"이번 단계: {stage[0]} — {goal[:STAGE_GOAL_CHARS]}")
        # 받아들일 조건(2026-12-09, H5): 할 일 조건 + 단계 기대 결과물, 없으면 이 실행의 요구사항 목록(1단계 산출물)
        stage_criteria = [ln.strip(" -•*\t") for ln in expected.splitlines() if ln.strip(" -•*\t")]
        criteria += stage_criteria or requirements_criteria(run_id, stage[4])
        kind = _KIND_BY_CONTENT.get(str(stage[3] or "").lower())
    request = "\n".join(p for p in parts if p)
    return {"request": request or None, "criteria": criteria, "kind": kind}


def stage_needs_human(stage_id: int | None) -> bool:
    """사람 승인을 받는 단계인가 — LLM 채점을 우선 붙인다(평가 개선 H7)."""
    if stage_id is None or _CONN is None:
        return False
    try:
        row = _CONN.execute("SELECT requires_human_approval FROM pipeline_stages WHERE id = ?", (stage_id,)).fetchone()
    except sqlite3.Error:
        return False
    return bool(row and row[0])


def task_criteria(task_id: int | None) -> list[str]:
    """할 일의 받아들일 조건 줄들(평가 개선 H5)."""
    if task_id is None or _CONN is None:
        return []
    try:
        row = _CONN.execute("SELECT acceptance_criteria FROM tasks WHERE id = ?", (task_id,)).fetchone()
    except sqlite3.Error:
        return []
    text = (row[0] if row else "") or ""
    return [ln.strip(" -•*\t") for ln in text.splitlines() if ln.strip(" -•*\t")]


def requirements_criteria(run_id: int, stage_seq: int | None) -> list[str]:
    """이 실행에서 앞서 통과한 요구사항 정의 단계(없으면 1단계)의 요구사항 목록 — 그 단계 자신과 그 앞 단계에는 쓰지 않는다
    (평가 도구 1.5 `criteria.extract_criteria` — SPEC-001·R1.·표의 번호 줄·요구사항 절의 목록)."""
    if _CONN is None or stage_seq is None:
        return []
    try:
        row = _CONN.execute(
            "SELECT prs.output, ps.seq_order FROM pipeline_run_stages prs JOIN pipeline_stages ps ON ps.id = prs.stage_id "
            "WHERE prs.pipeline_run_id = ? AND prs.status IN ('passed', 'approved') AND ps.seq_order < ? "
            "AND (ps.is_requirements_source = 1 OR ps.seq_order = 1) "
            "ORDER BY ps.is_requirements_source DESC, ps.seq_order DESC, prs.id DESC LIMIT 1",
            (run_id, stage_seq)).fetchone()
    except sqlite3.Error:
        return []
    if row is None:
        return []
    from agent_evaluator.criteria import extract_criteria

    return [f"{c['id']} {c['text']}".strip() for c in extract_criteria(row[0])]


def stage_durations(stage_id: int | None, exclude_run_id: int | None = None, limit: int = 10) -> list[float]:
    """같은 단계의 최근 끝난 시도들이 걸린 초(Agent-Evaluator 1.5 `with_latency_baseline`의 이력). 지금 실행은 뺀다."""
    if stage_id is None or _CONN is None:
        return []
    try:
        rows = _CONN.execute(
            "SELECT (julianday(finished_at) - julianday(started_at)) * 86400.0 FROM pipeline_run_stages "
            "WHERE stage_id = ? AND started_at IS NOT NULL AND finished_at IS NOT NULL AND pipeline_run_id != ? "
            "ORDER BY id DESC LIMIT ?", (stage_id, exclude_run_id if exclude_run_id is not None else -1, limit)).fetchall()
    except sqlite3.Error:
        return []
    return [float(r[0]) for r in rows if r[0] is not None and r[0] > 0]


def profile_for(cfg: dict, pipeline_template_id: int | None = None) -> str:
    """이번 실행에 쓸 평가 프로필 — 파이프라인 덮어쓰기 > 전역 설정."""
    for ov in cfg.get("overrides") or []:
        if pipeline_template_id is not None and ov.get("pipeline_template_id") == pipeline_template_id and ov.get("profile"):
            return str(ov["profile"])
    return str(cfg.get("profile") or "auto")


def effective(cfg: dict, providers: set[str] | None = None, pipeline_template_id: int | None = None) -> dict:
    """덮어쓰기를 반영한 {"thresholds", "gate_default", "applied"}. provider 덮어쓰기는 이번 실행의 호출이 **모두** 그
    provider였을 때만 적용한다(섞였으면 전역 기준). 파이프라인 덮어쓰기가 가장 나중(가장 강함)."""
    gate_default = float(cfg["gate_default"])
    gates = {g: float(v) for g, v in cfg["gates"].items()}
    applied: list[str] = []
    overrides = cfg.get("overrides") or []
    only = next(iter(providers)) if providers and len(providers) == 1 else None
    for kind in ("provider", "pipeline_template_id"):
        for ov in overrides:
            if kind == "provider" and (only is None or ov.get("provider") != only):
                continue
            if kind == "pipeline_template_id" and (
                pipeline_template_id is None or ov.get("pipeline_template_id") != pipeline_template_id
            ):
                continue
            if "gate_default" in ov:
                gate_default = float(ov["gate_default"])
            gates.update({g: float(v) for g, v in (ov.get("gates") or {}).items()})
            applied.append(f"provider:{only}" if kind == "provider" else f"pipeline:{pipeline_template_id}")
    return {"thresholds": {g: gates.get(g, gate_default) for g in GATE_IDS}, "gate_default": gate_default,
            "applied": applied}


def validate(payload: dict) -> dict:
    """입력 검증 — 잘못되면 ValueError("…" 한국어 사유)."""
    cfg = _merged(None)

    def _ratio(value, name):
        try:
            v = float(value)
        except (TypeError, ValueError):
            raise ValueError(f"{name}은 0~1 사이 숫자여야 합니다") from None
        if not 0.0 <= v <= 1.0:
            raise ValueError(f"{name}은 0~1 사이여야 합니다")
        return round(v, 3)

    cfg["gate_default"] = _ratio(payload.get("gate_default", cfg["gate_default"]), "기본 통과 기준")
    gates = payload.get("gates") or {}
    if not isinstance(gates, dict):
        raise ValueError("Gate별 기준 형식이 올바르지 않습니다")
    cfg["gates"] = {}
    for gid, value in gates.items():
        if gid not in GATE_IDS:
            raise ValueError(f"알 수 없는 Gate입니다: {gid}")
        if value in (None, ""):
            continue
        cfg["gates"][gid] = _ratio(value, f"Gate {gid} 기준")
    try:
        p95 = float(payload.get("sla_p95_ms", cfg["sla_p95_ms"]))
        p99 = float(payload.get("sla_p99_ms", cfg["sla_p99_ms"]))
    except (TypeError, ValueError):
        raise ValueError("응답 시간 SLA는 밀리초 숫자여야 합니다") from None
    if not 1000 <= p95 <= 3_600_000 or not 1000 <= p99 <= 3_600_000:
        raise ValueError("응답 시간 SLA는 1초(1000ms)~1시간 사이여야 합니다")
    if p99 < p95:
        raise ValueError("p99는 p95보다 같거나 커야 합니다")
    cfg["sla_p95_ms"], cfg["sla_p99_ms"] = p95, p99
    markers = payload.get("reasoning_markers", cfg["reasoning_markers"])
    if isinstance(markers, str):
        markers = [m for m in (x.strip() for x in markers.replace(",", "\n").splitlines()) if m]
    if not isinstance(markers, list) or not all(isinstance(m, str) for m in markers):
        raise ValueError("추론 표지는 낱말 목록이어야 합니다")
    markers = list(dict.fromkeys(m.strip() for m in markers if m.strip()))
    if len(markers) > MAX_MARKERS or any(len(m) > MAX_MARKER_CHARS for m in markers):
        raise ValueError(f"추론 표지는 {MAX_MARKERS}개, 각 {MAX_MARKER_CHARS}자까지입니다")
    cfg["reasoning_markers"] = markers
    cfg["scope_violation_penalty"] = _ratio(payload.get("scope_violation_penalty", cfg["scope_violation_penalty"]),
                                            "도구 범위 위반 감점")
    profile = payload.get("profile", cfg["profile"]) or "auto"
    if profile not in PROFILES:
        raise ValueError(f"알 수 없는 평가 프로필입니다: {profile}")
    cfg["profile"] = profile
    judge_in = payload.get("judge", cfg["judge"])
    if not isinstance(judge_in, dict):
        raise ValueError("LLM 채점 설정 형식이 올바르지 않습니다")
    judge = dict(cfg["judge"])
    judge["enabled"] = bool(judge_in.get("enabled", judge["enabled"]))
    judge["sample_rate"] = _ratio(judge_in.get("sample_rate", judge["sample_rate"]), "LLM 채점 비율")
    judge["blend_weight"] = _ratio(judge_in.get("blend_weight", judge["blend_weight"]), "LLM 채점 반영 비중")
    provider, model = judge_in.get("provider") or None, (judge_in.get("model") or "").strip() or None
    if provider is not None and provider not in PROVIDERS:
        raise ValueError("LLM 채점 모델 종류는 ollama·openai·anthropic 중 하나여야 합니다")
    if (provider is None) != (model is None):
        raise ValueError("LLM 채점 모델은 종류와 이름을 함께 고르거나 둘 다 비워 두세요")
    judge["provider"], judge["model"] = provider, model
    ind_provider = judge_in.get("independent_provider") or None
    ind_model = (judge_in.get("independent_model") or "").strip() or None
    if ind_provider is not None and ind_provider not in PROVIDERS:
        raise ValueError("독립 채점 모델 종류는 ollama·openai·anthropic 중 하나여야 합니다")
    if (ind_provider is None) != (ind_model is None):
        raise ValueError("독립 채점 모델은 종류와 이름을 함께 고르거나 둘 다 비워 두세요")
    judge["independent_provider"], judge["independent_model"] = ind_provider, ind_model
    cfg["judge"] = judge
    raw = payload.get("overrides", [])
    if not isinstance(raw, list) or len(raw) > MAX_OVERRIDES:
        raise ValueError(f"덮어쓰기는 {MAX_OVERRIDES}개까지의 목록이어야 합니다")
    overrides = []
    seen: set[tuple] = set()
    for ov in raw:
        if not isinstance(ov, dict):
            raise ValueError("덮어쓰기 항목 형식이 올바르지 않습니다")
        item: dict = {}
        if ov.get("provider"):
            if ov["provider"] not in PROVIDERS or ov.get("pipeline_template_id"):
                raise ValueError("덮어쓰기 대상은 provider(ollama·openai·anthropic) 또는 파이프라인 하나여야 합니다")
            item["provider"] = ov["provider"]
        elif ov.get("pipeline_template_id"):
            try:
                item["pipeline_template_id"] = int(ov["pipeline_template_id"])
            except (TypeError, ValueError):
                raise ValueError("파이프라인 id가 올바르지 않습니다") from None
        else:
            raise ValueError("덮어쓰기 대상(provider 또는 파이프라인)을 고르세요")
        key = tuple(sorted(item.items()))
        if key in seen:
            raise ValueError("같은 대상의 덮어쓰기가 두 번 있습니다")
        seen.add(key)
        if ov.get("gate_default") not in (None, ""):
            item["gate_default"] = _ratio(ov["gate_default"], "덮어쓰기 기본 기준")
        gates_ov = ov.get("gates") or {}
        if not isinstance(gates_ov, dict):
            raise ValueError("덮어쓰기 Gate 기준 형식이 올바르지 않습니다")
        item["gates"] = {}
        for gid, value in gates_ov.items():
            if gid not in GATE_IDS:
                raise ValueError(f"알 수 없는 Gate입니다: {gid}")
            if value in (None, ""):
                continue
            item["gates"][gid] = _ratio(value, f"덮어쓰기 Gate {gid} 기준")
        if ov.get("profile"):
            if "pipeline_template_id" not in item:
                raise ValueError("평가 프로필 덮어쓰기는 파이프라인에만 쓸 수 있습니다")
            if ov["profile"] not in PROFILES:
                raise ValueError(f"알 수 없는 평가 프로필입니다: {ov['profile']}")
            item["profile"] = ov["profile"]
        if not item["gates"] and "gate_default" not in item and "profile" not in item:
            raise ValueError("덮어쓰기에 바꿀 기준이 하나도 없습니다")
        overrides.append(item)
    cfg["overrides"] = overrides
    return cfg


def save(conn: sqlite3.Connection, actor_id: int, payload: dict) -> dict:
    from hair_platform import audit

    before = get(conn)
    cfg = validate(payload)
    conn.execute(
        "INSERT INTO evaluation_config (id, config, updated_by, updated_at) VALUES (1, ?, ?, datetime('now')) "
        "ON CONFLICT(id) DO UPDATE SET config = excluded.config, updated_by = excluded.updated_by, "
        "updated_at = excluded.updated_at",
        (json.dumps(cfg, ensure_ascii=False), actor_id),
    )
    audit.record(conn, actor_id, "evaluation_config_updated", "evaluation_config", 1, before=before, after=cfg)
    conn.commit()
    if conn is _CONN:
        configure(conn)
    return get(conn)


def reset(conn: sqlite3.Connection, actor_id: int) -> dict:
    """기본값으로 되돌린다."""
    return save(conn, actor_id, json.loads(json.dumps(DEFAULTS)))


def to_targets(cfg: dict) -> dict:
    """SDK `.aoo/targets.json` 형식(`agent-eval gate`가 읽음) — Gate 기준만 담는다(SLA·표지는 SDK CLI 대상 아님)."""
    return {"gate_default": cfg["gate_default"], "gates": thresholds(cfg)}


def from_targets(data: dict, current: dict) -> dict:
    """`.aoo/targets.json`의 Gate 기준을 현재 설정 위에 얹은 입력(저장 전 — `save()`로 검증·저장)."""
    if not isinstance(data, dict):
        raise ValueError("targets.json 형식이 올바르지 않습니다")
    merged = dict(current)
    if data.get("gate_default") is not None:
        merged["gate_default"] = data["gate_default"]
    if isinstance(data.get("gates"), dict):
        merged["gates"] = {k: v for k, v in data["gates"].items() if k in GATE_IDS}
    return merged
