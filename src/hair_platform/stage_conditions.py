"""조건부 승인 추적(2026-12-26, D2 — 사용자 결정: "조건을 구조화해 저장 + 업무 완료 시 '미해결 조건'
체크리스트로 표시, 조건을 다음 단계 AI 입력에 그대로 전달").

검토자가 조건부로 승인한 사항(`pipeline_runtime.review_verdict()`의 `note`)은 지금까지 결재 화면의
노란 배지로만 떴다(마우스를 올려야 보임) — 단계의 "엄격 검토"가 꺼져 있으면(기본값) 그 조건이 실제로
처리됐는지 아무도 추적하지 않았고, 다음 단계를 쓰는 AI도 그 조건을 모른 채 이어 썼다. 단계 결과가 나올
때마다 구조화해 저장하고(`record`), 업무 상세 화면이 모아서 보여 주며(`for_task`), 다음 단계 입력에
그대로 덧붙인다(`forward_note`)."""

from __future__ import annotations

import sqlite3

SCHEMA = """
CREATE TABLE IF NOT EXISTS stage_conditions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    pipeline_run_id INTEGER NOT NULL,
    run_stage_id INTEGER NOT NULL,
    task_id INTEGER NOT NULL,
    stage_name TEXT NOT NULL,
    note TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_stage_conditions_task ON stage_conditions(task_id);
CREATE INDEX IF NOT EXISTS idx_stage_conditions_run ON stage_conditions(pipeline_run_id);
"""


def ensure_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA)
    conn.commit()


def record(conn: sqlite3.Connection, *, pipeline_run_id: int, run_stage_id: int, task_id: int,
           stage_name: str, note: str) -> None:
    """검토자가 조건부로 승인한 사항을 남긴다(커밋은 호출자)."""
    conn.execute(
        "INSERT INTO stage_conditions (pipeline_run_id, run_stage_id, task_id, stage_name, note) "
        "VALUES (?, ?, ?, ?, ?)",
        (pipeline_run_id, run_stage_id, task_id, stage_name, note),
    )


def for_task(conn: sqlite3.Connection, task_id: int) -> list[dict]:
    """업무 상세 화면의 '미해결 조건' 체크리스트 — 이 업무의 실행에서 조건부로 승인된 것 전부."""
    try:
        rows = conn.execute(
            "SELECT id, stage_name, note, created_at FROM stage_conditions WHERE task_id = ? ORDER BY id",
            (task_id,),
        ).fetchall()
    except sqlite3.OperationalError:
        return []
    return [{"id": r["id"], "stage_name": r["stage_name"], "note": r["note"], "created_at": r["created_at"]}
            for r in rows]


def forward_note(gate_scores: dict | None, base_input: str) -> str:
    """조건부 승인된 단계 결과를 다음 단계 입력에 넘길 때, 검토자가 짚은 조건을 그대로 덧붙인다 —
    모르는 채로 다음 단계가 그 위에 이어 쓰지 않게."""
    verdict = (gate_scores or {}).get("review_verdict")
    if not isinstance(verdict, dict) or not verdict.get("conditional") or not verdict.get("passed"):
        return base_input
    note = verdict.get("note")
    if not note:
        return base_input
    return base_input + f"\n\n[앞 단계가 조건부로 승인됐습니다 — 검토자가 짚은 조건: {note}]"
