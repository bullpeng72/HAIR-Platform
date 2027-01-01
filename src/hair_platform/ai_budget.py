"""AI 사용 한도(2026-11-25, P2-14 — "AI 비용 상한·할당이 없음").

예전에는 누구든(viewer 포함) 대화에서 AI를 부를 수 있었고 사용자·조직 단위 비용 한도가 없었다. admin이 한 달 기준
**사용자별 한도**와 **조직 전체 한도**(USD)를 정하고, viewer의 AI 호출 허용 여부를 정한다. 모두 기본값은 "제한 없음·
허용"이라 설정하기 전에는 동작이 바뀌지 않는다.

- 비용 = 이번 달(UTC 1일부터) `llm_usage` 토큰 × "모델 목록" 단가. 단가를 등록하지 않은 모델(로컬 Ollama 등 —
  기본값)은 0으로 센다 — 금액이 들지 않는 호출을 막지 않는다. admin이 "모델 목록"에서 그 모델에 단가(명목
  단가라도)를 등록하면 provider와 무관하게 그 값대로 셈한다(`is_unpriced()` 참고 — 2027-01-01 전에는 Ollama만
  등록한 단가를 무시하고 무조건 공짜로 쳐서, 로컬 모델 에이전트의 "폭주(무한 재시도 등)" 방지 한도(아래)까지
  못 걸던 버그가 있었다).
- 막는 곳: AI를 부르기 직전(`llm.call_llm`·`llm.call_llm_with_tools`(팀·크루·파이프라인 단계도 이 두 곳을 거친다)). 넘었으면 호출하지
  않고 `BudgetExceeded`(사람이 읽을 사유)를 올린다 — 실행 실패로 인박스에 남는다.
- 누구의 사용인지: 작업 입구에서 정한 요청자(`knowledge_access.current_viewer()`, P1-5와 같은 문맥)를 사용 기록
  (`llm_usage.user_id`)에 남긴다. admin은 사용자별 한도에서 빠지고 조직 전체 한도만 적용된다(갑작스러운 청구 방지).

**세분화된 한도**(2026-12-29, 경쟁 제품 벤치마크 — Paperclip의 company/agent/project 예산+강제 중단 대응, 스키마
버전 42): 조직·사용자 한 달 한도만으로는 에이전트 하나가 폭주(무한 재시도 등)해도 조직 한도에 걸릴 때까지 못
막았다. 추가로 두 축을 더 본다 — 둘 다 선택 항목이고 비어 있으면 지금까지와 동일하게 동작한다.
- **에이전트별 한 달 한도**(`agent_pool.monthly_budget_usd`) — 그 에이전트가 이번 달 쓴 비용 누적(`llm_usage.agent_id`
  기준, 실행 맥락 `llm_usage.scope(agent_id=...)`가 이미 남기던 값을 그대로 쓴다).
- **파이프라인 실행 1건 전체 한도**(`pipeline_templates.run_budget_usd`) — 월별이 아니라 그 실행(run) 하나가 시작부터
  지금까지 쓴 누적(`llm_usage.pipeline_run_id` 기준). 재시도를 거듭해도 실행 하나의 총비용은 이 한도를 못 넘는다.

둘 다 "부르기 직전 확인"이라 Paperclip 설명처럼 **이미 시작된 호출 하나**는 넘어도 끝까지 간다(한도는 다음 호출부터
막는다) — 토큰 생성 중간에 끊으면 결과물이 반쪽이 되는 것을 피하기 위한 의도된 동작이다.
"""

from __future__ import annotations

import json
import sqlite3
import threading
from datetime import UTC, datetime

DEFAULTS: dict = {
    "user_monthly_usd": None,   # 사용자 1명의 한 달 한도(없으면 제한 없음)
    "org_monthly_usd": None,    # 조직 전체 한 달 한도
    "warn_ratio": 0.8,          # 이 비율을 넘으면 비용 화면에 경고
    "viewer_ai_allowed": True,  # viewer가 대화에서 AI를 부를 수 있는지
}
_MAX_USD = 1_000_000.0

_CONN: sqlite3.Connection | None = None
_CACHE: dict | None = None
_LOCK = threading.Lock()


class BudgetExceeded(RuntimeError):
    """한도를 넘어 AI를 부르지 않았다 — 메시지는 그대로 사람에게 보여 준다."""


def ensure_schema(conn: sqlite3.Connection) -> None:
    conn.execute(
        "CREATE TABLE IF NOT EXISTS ai_budget_config ("
        " id INTEGER PRIMARY KEY CHECK (id = 1),"
        " config TEXT NOT NULL,"
        " updated_by INTEGER REFERENCES users(id),"
        " updated_at TEXT NOT NULL DEFAULT (datetime('now')))"
    )
    cols = {r[1] for r in conn.execute("PRAGMA table_info(llm_usage)")}
    if cols and "user_id" not in cols:
        conn.execute("ALTER TABLE llm_usage ADD COLUMN user_id INTEGER")
    if cols:
        conn.execute("CREATE INDEX IF NOT EXISTS idx_llm_usage_user_month ON llm_usage(user_id, created_at)")


def configure(conn: sqlite3.Connection) -> None:
    global _CONN, _CACHE
    _CONN = conn
    _CACHE = None


def get(conn: sqlite3.Connection | None = None) -> dict:
    global _CACHE
    if conn is None:
        if _CACHE is not None:
            return _CACHE
        conn = _CONN
    cfg = dict(DEFAULTS)
    if conn is not None:
        try:
            row = conn.execute("SELECT config FROM ai_budget_config WHERE id = 1").fetchone()
            if row:
                cfg.update({k: v for k, v in json.loads(row[0]).items() if k in DEFAULTS})
        except sqlite3.Error:
            pass
    if conn is _CONN:
        with _LOCK:
            _CACHE = cfg
    return cfg


def validate(payload: dict) -> dict:
    cfg = dict(DEFAULTS)

    def _usd(value, name):
        if value in (None, ""):
            return None
        try:
            v = float(value)
        except (TypeError, ValueError):
            raise ValueError(f"{name}은 금액(USD) 숫자여야 합니다") from None
        if not 0 <= v <= _MAX_USD:
            raise ValueError(f"{name}은 0~{int(_MAX_USD):,} USD 사이여야 합니다")
        return round(v, 2)

    cfg["user_monthly_usd"] = _usd(payload.get("user_monthly_usd"), "사용자별 한 달 한도")
    cfg["org_monthly_usd"] = _usd(payload.get("org_monthly_usd"), "조직 전체 한 달 한도")
    try:
        warn = float(payload.get("warn_ratio", DEFAULTS["warn_ratio"]))
    except (TypeError, ValueError):
        raise ValueError("경고 비율은 0~1 사이 숫자여야 합니다") from None
    if not 0.1 <= warn <= 1.0:
        raise ValueError("경고 비율은 0.1~1 사이여야 합니다")
    cfg["warn_ratio"] = round(warn, 2)
    cfg["viewer_ai_allowed"] = bool(payload.get("viewer_ai_allowed", True))
    return cfg


def save(conn: sqlite3.Connection, actor_id: int, payload: dict) -> dict:
    from hair_platform import audit

    global _CACHE
    before = get(conn)
    cfg = validate(payload)
    conn.execute(
        "INSERT INTO ai_budget_config (id, config, updated_by, updated_at) VALUES (1, ?, ?, datetime('now')) "
        "ON CONFLICT(id) DO UPDATE SET config = excluded.config, updated_by = excluded.updated_by, "
        "updated_at = excluded.updated_at",
        (json.dumps(cfg, ensure_ascii=False), actor_id),
    )
    audit.record(conn, actor_id, "ai_budget_updated", "ai_budget_config", 1, before=before, after=cfg)
    conn.commit()
    with _LOCK:
        _CACHE = None
    return cfg


def _month_start() -> str:
    now = datetime.now(UTC)
    return now.strftime("%Y-%m-01 00:00:00")


def month_cost(conn: sqlite3.Connection, user_id: int | None = None) -> float:
    """이번 달 비용(USD) — `user_id`를 주면 그 사람 것만. 단가 없는 모델은 0."""
    sql = (
        "SELECT COALESCE(SUM(u.prompt_tokens / 1000000.0 * COALESCE(m.price_input_per_1m, 0) "
        " + u.completion_tokens / 1000000.0 * COALESCE(m.price_output_per_1m, 0)), 0) "
        "FROM llm_usage u LEFT JOIN model_registry m ON m.provider = u.provider AND m.name = u.model "
        "WHERE u.created_at >= ?"
    )
    params: list = [_month_start()]
    if user_id is not None:
        sql += " AND u.user_id = ?"
        params.append(user_id)
    try:
        return float(conn.execute(sql, params).fetchone()[0] or 0.0)
    except sqlite3.Error:
        return 0.0


def agent_month_cost(conn: sqlite3.Connection, agent_id: int) -> float:
    """에이전트 하나가 이번 달 쓴 비용(USD, `llm_usage.agent_id` 기준). 단가 없는 모델은 0."""
    try:
        return float(conn.execute(
            "SELECT COALESCE(SUM(u.prompt_tokens / 1000000.0 * COALESCE(m.price_input_per_1m, 0) "
            " + u.completion_tokens / 1000000.0 * COALESCE(m.price_output_per_1m, 0)), 0) "
            "FROM llm_usage u LEFT JOIN model_registry m ON m.provider = u.provider AND m.name = u.model "
            "WHERE u.created_at >= ? AND u.agent_id = ?",
            (_month_start(), agent_id),
        ).fetchone()[0] or 0.0)
    except sqlite3.Error:
        return 0.0


def run_cost(conn: sqlite3.Connection, pipeline_run_id: int) -> float:
    """파이프라인 실행 1건이 시작부터 지금까지 쓴 비용(USD, `llm_usage.pipeline_run_id` 기준) — 월 구분 없이 그
    실행 전체 누적. 단가 없는 모델은 0."""
    try:
        return float(conn.execute(
            "SELECT COALESCE(SUM(u.prompt_tokens / 1000000.0 * COALESCE(m.price_input_per_1m, 0) "
            " + u.completion_tokens / 1000000.0 * COALESCE(m.price_output_per_1m, 0)), 0) "
            "FROM llm_usage u LEFT JOIN model_registry m ON m.provider = u.provider AND m.name = u.model "
            "WHERE u.pipeline_run_id = ?",
            (pipeline_run_id,),
        ).fetchone()[0] or 0.0)
    except sqlite3.Error:
        return 0.0


def set_agent_budget(conn: sqlite3.Connection, actor_id: int, agent_id: int, monthly_budget_usd: float | None) -> dict:
    """에이전트별 한 달 비용 한도. `None`이면 한도 없음(지운다)."""
    if monthly_budget_usd is not None:
        monthly_budget_usd = round(float(monthly_budget_usd), 2)
        if not 0 <= monthly_budget_usd <= _MAX_USD:
            raise ValueError(f"한도는 0~{int(_MAX_USD):,} USD 사이여야 합니다")
    row = conn.execute("SELECT monthly_budget_usd FROM agent_pool WHERE id = ?", (agent_id,)).fetchone()
    if row is None:
        raise LookupError("agent_not_found")
    conn.execute("UPDATE agent_pool SET monthly_budget_usd = ? WHERE id = ?", (monthly_budget_usd, agent_id))
    from hair_platform import audit

    audit.record(conn, actor_id, "agent_budget_set", "agent_pool", agent_id,
                 before={"monthly_budget_usd": row[0]}, after={"monthly_budget_usd": monthly_budget_usd})
    conn.commit()
    return {"agent_id": agent_id, "monthly_budget_usd": monthly_budget_usd}


def set_run_budget(conn: sqlite3.Connection, actor_id: int, template_id: int, run_budget_usd: float | None) -> dict:
    """파이프라인 템플릿의 실행 1건 전체 비용 한도. `None`이면 한도 없음(지운다) — 그 템플릿의 다음 실행부터 적용."""
    if run_budget_usd is not None:
        run_budget_usd = round(float(run_budget_usd), 2)
        if not 0 <= run_budget_usd <= _MAX_USD:
            raise ValueError(f"한도는 0~{int(_MAX_USD):,} USD 사이여야 합니다")
    row = conn.execute("SELECT run_budget_usd FROM pipeline_templates WHERE id = ?", (template_id,)).fetchone()
    if row is None:
        raise LookupError("pipeline_template_not_found")
    conn.execute("UPDATE pipeline_templates SET run_budget_usd = ? WHERE id = ?", (run_budget_usd, template_id))
    from hair_platform import audit

    audit.record(conn, actor_id, "pipeline_run_budget_set", "pipeline_template", template_id,
                 before={"run_budget_usd": row[0]}, after={"run_budget_usd": run_budget_usd})
    conn.commit()
    return {"template_id": template_id, "run_budget_usd": run_budget_usd}


def is_unpriced(conn: sqlite3.Connection, provider: str | None, model: str | None) -> bool:
    """단가를 등록하지 않은 모델(로컬 Ollama 등 — 기본은 금액이 안 들어 한도를 안 본다)인지. 모르면 False(한도
    적용 쪽).

    실측(2027-01-01, 전수 기능 테스트)으로 찾은 버그 — 예전엔 `provider == "ollama"`면 "모델 목록"에 admin이
    실제로 등록한 단가(`model_registry.price_input_per_1m`/`price_output_per_1m` — 화면에 입력 칸이 있고
    저장도 된다)를 무시하고 무조건 단가 없음으로 쳐서, 로컬 모델은 한 달 조직·사용자 한도는 물론
    에이전트·파이프라인 실행의 "폭주(무한 재시도 등)" 방지 한도(둘 다 이번 달 비용 누적을 보는 방식이라
    단가가 0이면 아무리 불러도 누적이 0에서 안 움직인다)까지 전혀 못 거는 빈틈이 있었다. 다른 provider와
    똑같이 레지스트리를 그대로 본다 — 단가를 등록 안 했으면(기본값) 여전히 공짜로 보고 한도를 안 걸지만,
    admin이 그 Ollama 모델에 명목 단가라도 등록하면(전기·장비 감가상각 등 이유로) 그 값대로 한도가 실제로
    걸린다."""
    if not provider or not model:
        return False
    try:
        row = conn.execute(
            "SELECT price_input_per_1m, price_output_per_1m FROM model_registry WHERE provider = ? AND name = ?",
            (provider, model),
        ).fetchone()
    except sqlite3.Error:
        return False
    return row is None or (row[0] is None and row[1] is None)


def check(user_id: int | None = None, provider: str | None = None, model: str | None = None,
          agent_id: int | None = None, pipeline_run_id: int | None = None) -> None:
    """AI를 부르기 직전 — 한도를 넘었거나 viewer 호출이 막혀 있으면 `BudgetExceeded`. 설정이 없으면 아무것도 안 한다.
    부를 모델(`provider`·`model`)이 단가 없는 모델(로컬 Ollama 등)이면 금액이 들지 않으므로 한도로 막지 않는다
    (viewer 호출 허용 여부는 그대로 본다). `agent_id`·`pipeline_run_id`를 안 주면 지금 실행 맥락(`run_context.SCOPE`,
    `llm_usage.scope()`가 세운 값 — 2026-12-29)에서 가져온다."""
    conn = _CONN
    if conn is None:
        return
    from hair_platform import run_context

    scope = run_context.SCOPE.get()
    if agent_id is None:
        agent_id = scope.get("agent_id")
    if pipeline_run_id is None:
        pipeline_run_id = scope.get("pipeline_run_id")
    cfg = get()
    if (cfg["user_monthly_usd"] is None and cfg["org_monthly_usd"] is None and cfg["viewer_ai_allowed"]
            and agent_id is None and pipeline_run_id is None):
        return
    if user_id is None:
        from hair_platform import knowledge_access

        user_id = knowledge_access.current_viewer()
    role = None
    if user_id is not None:
        try:
            row = conn.execute("SELECT role FROM users WHERE id = ?", (user_id,)).fetchone()
            role = row[0] if row else None
        except sqlite3.Error:
            role = None
    if role == "viewer" and not cfg["viewer_ai_allowed"]:
        raise BudgetExceeded("열람자(viewer) 계정은 AI를 부를 수 없도록 설정돼 있습니다 — admin에게 문의하세요")
    if is_unpriced(conn, provider, model):
        return
    # 에이전트·실행 단위 한도부터(더 좁은 범위) — 조회가 하나씩 더 들지만(agent_id·pipeline_run_id가 있을 때만),
    # 한 에이전트·한 실행의 폭주를 조직 한도보다 먼저 잡아야 한다(2026-12-29).
    if agent_id is not None:
        try:
            row = conn.execute("SELECT monthly_budget_usd FROM agent_pool WHERE id = ?", (agent_id,)).fetchone()
        except sqlite3.Error:
            row = None
        if row is not None and row[0] is not None:
            spent = agent_month_cost(conn, agent_id)
            if spent >= row[0]:
                raise BudgetExceeded(
                    f"이 에이전트의 이번 달 AI 비용 한도(${row[0]:,.2f})에 도달해 AI를 부르지 않았습니다 "
                    f"(사용 ${spent:,.2f}) — admin이 에이전트 상세에서 한도를 바꿀 수 있습니다"
                )
    if pipeline_run_id is not None:
        try:
            row = conn.execute(
                "SELECT pt.run_budget_usd FROM pipeline_runs pr "
                "JOIN pipeline_templates pt ON pt.id = pr.pipeline_template_id WHERE pr.id = ?",
                (pipeline_run_id,),
            ).fetchone()
        except sqlite3.Error:
            row = None
        if row is not None and row[0] is not None:
            spent = run_cost(conn, pipeline_run_id)
            if spent >= row[0]:
                raise BudgetExceeded(
                    f"이 파이프라인 실행의 전체 비용 한도(${row[0]:,.2f})에 도달해 AI를 부르지 않았습니다 "
                    f"(사용 ${spent:,.2f}) — admin이 파이프라인 설정에서 한도를 바꿀 수 있습니다"
                )
    if cfg["org_monthly_usd"] is not None:
        spent = month_cost(conn)
        if spent >= cfg["org_monthly_usd"]:
            raise BudgetExceeded(
                f"이번 달 조직 전체 AI 비용 한도(${cfg['org_monthly_usd']:,.2f})에 도달해 AI를 부르지 않았습니다 "
                f"(사용 ${spent:,.2f}) — admin이 \"비용\" 탭에서 한도를 바꿀 수 있습니다"
            )
    if cfg["user_monthly_usd"] is not None and user_id is not None and role != "admin":
        spent = month_cost(conn, user_id)
        if spent >= cfg["user_monthly_usd"]:
            raise BudgetExceeded(
                f"이번 달 내 AI 비용 한도(${cfg['user_monthly_usd']:,.2f})에 도달해 AI를 부르지 않았습니다 "
                f"(사용 ${spent:,.2f}) — 다음 달에 초기화되며, 더 필요하면 admin에게 요청하세요"
            )


def status(conn: sqlite3.Connection) -> dict:
    """비용 화면용 — 설정과 이번 달 사용(조직·사용자별 상위)."""
    cfg = get(conn)
    org = month_cost(conn)
    users = []
    try:
        rows = conn.execute(
            "SELECT u.user_id, us.username, us.role, "
            "SUM(u.prompt_tokens / 1000000.0 * COALESCE(m.price_input_per_1m, 0) "
            " + u.completion_tokens / 1000000.0 * COALESCE(m.price_output_per_1m, 0)) AS cost "
            "FROM llm_usage u LEFT JOIN model_registry m ON m.provider = u.provider AND m.name = u.model "
            "LEFT JOIN users us ON us.id = u.user_id WHERE u.created_at >= ? AND u.user_id IS NOT NULL "
            "GROUP BY u.user_id ORDER BY cost DESC LIMIT 50",
            (_month_start(),),
        ).fetchall()
        limit = cfg["user_monthly_usd"]
        for r in rows:
            cost = float(r["cost"] or 0.0)
            users.append({"user_id": r["user_id"], "username": r["username"], "role": r["role"],
                          "cost": round(cost, 4),
                          "ratio": (round(cost / limit, 3) if limit and r["role"] != "admin" else None)})
    except sqlite3.Error:
        pass
    org_ratio = round(org / cfg["org_monthly_usd"], 3) if cfg["org_monthly_usd"] else None
    return {"config": cfg, "month_start": _month_start(), "org_cost": round(org, 4), "org_ratio": org_ratio,
            "users": users}
