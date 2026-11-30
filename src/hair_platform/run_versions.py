"""실행마다 시작할 때의 파이프라인 설정으로 돈다(2026-11-30, AI Native 재분석 Phase A — 1번).

예전에는 실행에 버전이 없었다 — 두 실행 엔진 모두 단계마다 지금의 단계 설정을 다시 읽어서, 진행 중인 실행 도중에 지시문·모델·
품질 기준을 바꾸면 그 실행의 남은 단계가 바뀐 설정으로 돌았다(비교 실행의 "지금 방식" 쪽도 섞였다). 구조는 더 나빴다 — LangGraph
엔진은 시작할 때의 단계 위치 목록(`seq_orders`)을 들고 가고 기존 엔진은 지금의 `current_stage_seq`를 따라가서, 도중에 단계 순서를
바꾸면 그래프 실행은 그 위치에 새로 온 단계를 돌려 한 단계를 건너뛰고 다른 단계를 두 번 할 수 있었고, 단계를 더하면 기존 엔진만
새 단계를 돌았다.

- **설정 고정**: 실행이 처음 단계를 읽을 때 그 파이프라인 모든 단계의 설정을 `pipeline_run_versions`에 저장하고, 두 엔진이 단계를
  읽는 곳(`execution_graph._node_run_stage`·`_node_prepare_retry`, `pipeline_runtime.run_pipeline_stage_job`)에서 저장한 값을
  덮어쓴다 — 바꾼 설정은 **다음 실행부터** 쓰인다. 비교 실행의 변경안은 그 위에 얹는다(`process_experiments.apply`).
  배운 점(`stage_lessons`)은 지시문에 덧붙는 안내라 그대로 다음 시도부터 바로 들어간다.
- **구조 고정**: 진행 중(실행 중·결재/사람 작업 대기)인 실행이 있으면 단계 추가·순서 바꾸기를 받지 않는다(`active_runs` — 화면·API
  409). 단계 삭제는 이미 실행 기록이 있으면 막혀 있다. 구조가 그대로이니 두 엔진이 같은 단계를 같은 순서로 돈다.
- 업그레이드 때 이미 진행 중이던 실행은 다음 단계를 읽을 때 그 시점 설정으로 고정된다.
"""

from __future__ import annotations

import json
import sqlite3
from typing import Any

_FIXED = ("id", "pipeline_template_id", "seq_order")  # 구조 — 덮어쓰지 않는다
ACTIVE_STATUSES = ("running", "paused_for_approval")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS pipeline_run_versions (
    pipeline_run_id INTEGER PRIMARY KEY REFERENCES pipeline_runs(id),
    stages TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
"""


def ensure_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(_SCHEMA)


def _capture(conn: sqlite3.Connection, template_id: int) -> dict[str, dict]:
    return {str(r["id"]): {k: r[k] for k in r.keys() if k not in _FIXED}
            for r in conn.execute("SELECT * FROM pipeline_stages WHERE pipeline_template_id = ?", (template_id,))}


def snapshot(conn: sqlite3.Connection, run_id: int, template_id: int) -> dict[str, dict]:
    """이 실행의 고정된 설정 — 없으면 지금 설정으로 만든다(처음 단계를 읽을 때 한 번)."""
    try:
        row = conn.execute("SELECT stages FROM pipeline_run_versions WHERE pipeline_run_id = ?", (run_id,)).fetchone()
    except sqlite3.OperationalError:  # 마이그레이션 전
        return {}
    if row is not None:
        return json.loads(row[0])
    snap = _capture(conn, template_id)
    conn.execute("INSERT OR IGNORE INTO pipeline_run_versions (pipeline_run_id, stages) VALUES (?, ?)",
                 (run_id, json.dumps(snap, ensure_ascii=False)))
    conn.commit()
    return snap


def pin(conn: sqlite3.Connection, run_id: int, stage: Any) -> Any:
    """두 엔진이 단계를 읽은 직후 — 이 실행이 시작할 때의 설정으로 덮어쓴 사본(없던 단계면 그대로)."""
    if stage is None:
        return stage
    saved = snapshot(conn, run_id, stage["pipeline_template_id"]).get(str(stage["id"]))
    if not saved:
        return stage
    out = dict(stage)
    out.update({k: v for k, v in saved.items() if k in out})
    return out


def active_runs(conn: sqlite3.Connection, template_id: int) -> int:
    return conn.execute(
        f"SELECT COUNT(*) FROM pipeline_runs WHERE pipeline_template_id = ? AND status IN ({','.join('?' * len(ACTIVE_STATUSES))})",  # noqa: S608
        (template_id, *ACTIVE_STATUSES)).fetchone()[0]


def changed_since_start(conn: sqlite3.Connection, run_id: int) -> list[str]:
    """업무 화면 — 이 실행이 시작한 뒤 설정이 바뀐 단계 이름(이 실행은 시작할 때 설정으로 돈다)."""
    try:
        row = conn.execute("SELECT v.stages, r.pipeline_template_id FROM pipeline_run_versions v JOIN pipeline_runs r "
                           "ON r.id = v.pipeline_run_id WHERE v.pipeline_run_id = ?", (run_id,)).fetchone()
    except sqlite3.OperationalError:
        return []
    if row is None:
        return []
    saved, live = json.loads(row[0]), _capture(conn, row[1])
    return [live[k].get("name") or saved[k].get("name") or f"#{k}" for k in saved if k in live and live[k] != saved[k]]
