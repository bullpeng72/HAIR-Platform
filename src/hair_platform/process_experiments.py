"""비교 실행(같은 기간에 나눠 돌려 비교) — 단계 변경안을 실행 일부에만 적용해 지금 방식과 같은 기간에 견준다
(2026-11-29, AI Native 프로세스 혁신 분석 Phase D — 5번).

예전에는 단계 설정을 바꾸면 "그 전 30일 vs 그 뒤"(`process_learning.list_changes`)로만 효과를 볼 수 있었다 — 그 사이 일의
양·종류·계절이 달라지면 변경 효과와 섞인다. 비교 실행은 한 단계의 **지시문·기대 산출물·모델** 중 하나를 바꾼 변경안을
정한 비율(10~50%)의 실행에만 쓰고, 나머지는 지금 방식 그대로 돌린다. 둘 다 같은 기간에 돌므로 일의 변화가 양쪽에 똑같이 든다.

- 배정: 실행이 그 단계에 처음 올 때 정해지고(실행·비교 번호의 해시 — 다시 시도·재시작해도 같은 쪽), `experiment_runs`에 남는다.
  두 실행 엔진 모두 단계를 읽은 직후 `apply()`를 거친다 — 나머지 실행 코드는 바뀐 값을 그대로 쓴다.
- 비교: 양쪽 실행의 한 번에 완료 비율·완료까지(중앙값)·재작업·그 단계 다시 작성 비율·사람 반려·건당 비용.
  양쪽 다 끝난 실행이 `MIN_FINISHED`건 이상일 때만 판정한다(그 전엔 "아직 이르다").
- 채택: 변경안을 단계 설정에 그대로 저장(변경 기록에 남음)하고 비교를 끝낸다. 중단: 아무것도 바꾸지 않고 끝낸다.
- 한 파이프라인에 진행 중인 비교는 하나만(둘이 겹치면 어느 변경 효과인지 가를 수 없다).
"""

from __future__ import annotations

import hashlib
import sqlite3
from typing import Any

from hair_platform import audit

FIELDS = {"instructions": "지시문", "expected_output": "기대 산출물", "model": "모델"}
SHARE_MIN, SHARE_MAX = 10, 50
MIN_FINISHED = 5
FIRST_PASS_MARGIN = 0.1  # 한 번에 완료 비율이 이만큼 이상 차이 나야 "낫다/나쁘다"
LEAD_MARGIN = 0.2  # 완료까지 중앙값이 20% 이상 차이 나야

_SCHEMA = """
CREATE TABLE IF NOT EXISTS process_experiments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    template_id INTEGER NOT NULL REFERENCES pipeline_templates(id),
    stage_id INTEGER NOT NULL REFERENCES pipeline_stages(id),
    field TEXT NOT NULL,
    variant_value TEXT NOT NULL,
    baseline_value TEXT,
    share INTEGER NOT NULL,
    note TEXT,
    status TEXT NOT NULL DEFAULT 'running',
    created_by INTEGER REFERENCES users(id),
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    ended_at TEXT,
    ended_by INTEGER REFERENCES users(id)
);
CREATE TABLE IF NOT EXISTS experiment_runs (
    experiment_id INTEGER NOT NULL REFERENCES process_experiments(id),
    pipeline_run_id INTEGER NOT NULL REFERENCES pipeline_runs(id),
    arm TEXT NOT NULL CHECK (arm IN ('current', 'variant')),
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    PRIMARY KEY (experiment_id, pipeline_run_id)
);
CREATE INDEX IF NOT EXISTS idx_process_experiments_template ON process_experiments(template_id, status);
"""


def ensure_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(_SCHEMA)


def _stage_value(stage, field: str) -> str:
    if field == "model":
        return (stage["llm_provider"] or "") + "|" + (stage["llm_model"] or "") if stage["llm_provider"] else ""
    return stage[field] or ""


def active(conn: sqlite3.Connection, template_id: int) -> dict | None:
    try:
        row = conn.execute("SELECT * FROM process_experiments WHERE template_id = ? AND status = 'running' ORDER BY id DESC LIMIT 1",
                           (template_id,)).fetchone()
    except sqlite3.OperationalError:
        return None
    return dict(row) if row else None


def start(conn: sqlite3.Connection, actor_id: int, template_id: int, stage_id: int, field: str, value: str,
          share: int, note: str = "") -> dict:
    stage = conn.execute("SELECT * FROM pipeline_stages WHERE id = ? AND pipeline_template_id = ?", (stage_id, template_id)).fetchone()
    if stage is None:
        raise LookupError("stage_not_found")
    if field not in FIELDS:
        raise ValueError("invalid_field")
    if stage["mode"] == "human":
        raise ValueError("human_stage")  # 사람 작업 단계는 AI 설정이 없다
    if not SHARE_MIN <= int(share) <= SHARE_MAX:
        raise ValueError("invalid_share")
    value = (value or "").strip()
    if field == "model":
        provider, _, model = value.partition("|")
        if not provider or not model:
            raise ValueError("invalid_model")
    elif not value:
        raise ValueError("empty_value")
    baseline = _stage_value(stage, field)
    if value == baseline:
        raise ValueError("same_as_current")
    if active(conn, template_id) is not None:
        raise ValueError("experiment_running")
    eid = int(conn.execute(
        "INSERT INTO process_experiments (template_id, stage_id, field, variant_value, baseline_value, share, note, created_by) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?)", (template_id, stage_id, field, value, baseline, int(share), (note or "")[:500], actor_id)).lastrowid or 0)
    audit.record(conn, actor_id, "process_experiment_started", "pipeline_templates", template_id,
                 after={"experiment_id": eid, "stage_id": stage_id, "field": field, "share": int(share)})
    conn.commit()
    return get(conn, eid) or {}


def _arm_for(experiment: dict, run_id: int) -> str:
    h = int(hashlib.sha256(f"{experiment['id']}:{run_id}".encode()).hexdigest()[:8], 16) % 100
    return "variant" if h < experiment["share"] else "current"


def apply(conn: sqlite3.Connection, run_id: int, stage: Any) -> Any:
    """두 실행 엔진이 단계를 읽은 직후 — 이 실행이 비교 실행의 변경안 쪽이면 바뀐 값을 넣은 사본을, 아니면 그대로 돌려준다."""
    if stage is None:
        return stage
    exp = active(conn, stage["pipeline_template_id"])
    if exp is None or exp["stage_id"] != stage["id"]:
        return stage
    row = conn.execute("SELECT arm FROM experiment_runs WHERE experiment_id = ? AND pipeline_run_id = ?", (exp["id"], run_id)).fetchone()
    if row is None:
        arm = _arm_for(exp, run_id)
        conn.execute("INSERT OR IGNORE INTO experiment_runs (experiment_id, pipeline_run_id, arm) VALUES (?, ?, ?)", (exp["id"], run_id, arm))
        conn.commit()
    else:
        arm = row["arm"]
    if arm != "variant":
        return stage
    out = dict(stage)
    if exp["field"] == "model":
        provider, _, model = exp["variant_value"].partition("|")
        out["llm_provider"], out["llm_model"] = provider, model
    else:
        out[exp["field"]] = exp["variant_value"]
    return out


def _arm_summary(conn: sqlite3.Connection, template_id: int, stage_id: int, run_ids: list[int]) -> dict:
    from hair_platform import process_metrics as pm

    ids = set(run_ids)
    now = pm._now()
    runs = [r for r in pm._load_runs(conn, 0, template_id) if r["id"] in ids]
    for r in runs:
        r["m"] = pm._run_metrics(r, now)
    s = pm._summarize(runs, None)
    rows = [x for r in runs for x in r["stages"] if x["stage_id"] == stage_id]
    return {"runs": len(runs), "completed": s["completed"], "failed": s["failed"], "finished": s["completed"] + s["failed"],
            "first_pass_rate": s["first_pass_rate"], "lead_median_seconds": s["lead_median_seconds"],
            "rework_per_run": s["rework_per_run"], "cost_per_run": s.get("cost_per_run"),
            "stage_rework_rate": pm._rate(sum(1 for x in rows if x["status"] in pm._REWORK_STATUSES), len(rows)),
            "stage_rejections": sum(1 for x in rows if x["status"] == "rejected"),
            "usable_rate": _usable(conn, [r["id"] for r in runs])}  # 맡긴 사람이 쓸 만했다고 한 비율(2026-11-30)


def _usable(conn: sqlite3.Connection, run_ids: list[int]) -> float | None:
    from hair_platform import run_outcomes

    return run_outcomes.summarize(conn, run_ids)["usable_rate"]


def _verdict(cur: dict, var: dict) -> dict:
    if min(cur["finished"], var["finished"]) < MIN_FINISHED:
        need = max(0, MIN_FINISHED - cur["finished"]) + max(0, MIN_FINISHED - var["finished"])
        return {"state": "too_early", "text": f"아직 이릅니다 — 양쪽 다 끝난 실행이 {MIN_FINISHED}건 이상이어야 판정합니다(앞으로 약 {need}건 더)."}
    better, worse = [], []
    a, b = cur["first_pass_rate"], var["first_pass_rate"]
    if a is not None and b is not None:
        if b - a >= FIRST_PASS_MARGIN:
            better.append(f"한 번에 완료 {round(a * 100)}% → {round(b * 100)}%")
        elif a - b >= FIRST_PASS_MARGIN:
            worse.append(f"한 번에 완료 {round(a * 100)}% → {round(b * 100)}%")
    a, b = cur["lead_median_seconds"], var["lead_median_seconds"]
    if a and b:
        if b <= a * (1 - LEAD_MARGIN):
            better.append(f"완료까지 {round((1 - b / a) * 100)}% 빨라짐")
        elif b >= a * (1 + LEAD_MARGIN):
            worse.append(f"완료까지 {round((b / a - 1) * 100)}% 느려짐")
    if better and not worse:
        return {"state": "variant_better", "text": "변경안이 낫습니다 — " + ", ".join(better) + ". 채택을 검토하세요."}
    if worse and not better:
        return {"state": "variant_worse", "text": "변경안이 나쁩니다 — " + ", ".join(worse) + ". 중단을 검토하세요."}
    if better and worse:
        return {"state": "mixed", "text": "엇갈립니다 — 좋아진 것: " + ", ".join(better) + " / 나빠진 것: " + ", ".join(worse) + "."}
    return {"state": "similar", "text": "뚜렷한 차이가 없습니다(한 번에 완료 10%p·완료까지 20% 미만). 더 쌓거나, 비용·품질을 보고 정하세요."}


# 변경 횟수(2026-12-02, 계층 정리 #4 2단계 — 서로 부르던 두 모듈의 순환 제거) — 예전엔 끝낼 때 `process_notices.clear_cache()`를 직접 불러 두 모듈이 서로를 불렀다. 이제
# 이 값만 올리고, 알림 쪽이 값이 바뀐 걸 보고 캐시를 버린다(한 방향: process_notices → process_experiments).
_CHANGE_COUNTER = 0


def _bump_change_counter() -> None:
    global _CHANGE_COUNTER
    _CHANGE_COUNTER += 1


def change_counter() -> int:
    return _CHANGE_COUNTER


def get(conn: sqlite3.Connection, experiment_id: int) -> dict | None:
    row = conn.execute("SELECT e.*, s.name AS stage_name, u.username AS created_by_name FROM process_experiments e "
                       "JOIN pipeline_stages s ON s.id = e.stage_id LEFT JOIN users u ON u.id = e.created_by WHERE e.id = ?",
                       (experiment_id,)).fetchone()
    if row is None:
        return None
    e = dict(row)
    arms = {"current": [], "variant": []}
    for r in conn.execute("SELECT pipeline_run_id, arm FROM experiment_runs WHERE experiment_id = ?", (experiment_id,)):
        arms[r["arm"]].append(r["pipeline_run_id"])
    e["field_label"] = FIELDS.get(e["field"], e["field"])
    e["current"] = _arm_summary(conn, e["template_id"], e["stage_id"], arms["current"])
    e["variant"] = _arm_summary(conn, e["template_id"], e["stage_id"], arms["variant"])
    e["verdict"] = _verdict(e["current"], e["variant"])
    return e


def for_template(conn: sqlite3.Connection, template_id: int) -> dict:
    try:
        past = [dict(r) for r in conn.execute(
            "SELECT e.id, e.field, e.status, e.share, e.created_at, e.ended_at, s.name AS stage_name FROM process_experiments e "
            "JOIN pipeline_stages s ON s.id = e.stage_id WHERE e.template_id = ? AND e.status != 'running' ORDER BY e.id DESC LIMIT 10",
            (template_id,))]
    except sqlite3.OperationalError:
        past = []
    for p in past:
        p["field_label"] = FIELDS.get(p["field"], p["field"])
    a = active(conn, template_id)
    stages = [{"id": s["id"], "seq_order": s["seq_order"], "name": s["name"], "instructions": s["instructions"] or "",
               "expected_output": s["expected_output"] or "", "model": _stage_value(s, "model")}
              for s in conn.execute("SELECT * FROM pipeline_stages WHERE pipeline_template_id = ? AND mode != 'human' ORDER BY seq_order",
                                    (template_id,))]
    return {"active": get(conn, a["id"]) if a else None, "past": past, "share_range": [SHARE_MIN, SHARE_MAX],
            "min_finished": MIN_FINISHED, "fields": FIELDS, "stages": stages}


def end(conn: sqlite3.Connection, actor_id: int, experiment_id: int, adopt: bool) -> dict:
    from hair_platform import pipeline_runtime as pr

    e = conn.execute("SELECT * FROM process_experiments WHERE id = ?", (experiment_id,)).fetchone()
    if e is None:
        raise LookupError("experiment_not_found")
    if e["status"] != "running":
        raise ValueError("experiment_not_running")
    if adopt:
        if e["field"] == "model":
            provider, _, model = e["variant_value"].partition("|")
            pr.update_stage(conn, actor_id, e["stage_id"], llm_provider=provider, llm_model=model)
        else:
            pr.update_stage(conn, actor_id, e["stage_id"], **{e["field"]: e["variant_value"]})
    _bump_change_counter()  # 판정 알림이 바로 사라지게(`process_notices`가 이 값이 바뀌면 캐시를 버린다)
    conn.execute("UPDATE process_experiments SET status = ?, ended_at = datetime('now'), ended_by = ? WHERE id = ?",
                 ("adopted" if adopt else "stopped", actor_id, experiment_id))
    audit.record(conn, actor_id, "process_experiment_adopted" if adopt else "process_experiment_stopped", "pipeline_templates",
                 e["template_id"], after={"experiment_id": experiment_id})
    conn.commit()
    return {"id": experiment_id, "status": "adopted" if adopt else "stopped"}
