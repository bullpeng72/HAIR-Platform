"""일의 이름 — "이게 어떤 업무인지"를 어디서나 같은 말로(2026-12-10, 사용자 보고 "상단 작업에서 어떤 작업인지 확인 불가").

작업 목록·내 업무·결재가 저마다 실행 번호(#22)·할 일 번호(#82)·파이프라인 이름만 보여 줘, 업무 요청(#40)과 이어 볼 수
없었다. 할 일 이름은 파이프라인 이름이라 같은 파이프라인을 두 번 쓰면 구분되지 않았다. 이 모듈이 업무 요청 첫 줄을 제목으로
삼아 번호들과 함께 준다. 다른 플랫폼 모듈을 부르지 않는다."""

from __future__ import annotations

import sqlite3

TITLE_CHARS = 60


def short(text: str | None, limit: int = TITLE_CHARS) -> str:
    """글의 첫 줄(빈 줄 제외)을 제목 길이로."""
    for line in (text or "").splitlines():
        line = " ".join(line.split()).strip("#*- ")
        if line:
            return line if len(line) <= limit else line[: limit - 1].rstrip() + "…"
    return ""


def for_task(conn: sqlite3.Connection, task_id: int | None) -> dict:
    """할 일 → {task_id, brief_id, title, role_name}. 없으면 빈 dict."""
    if task_id is None:
        return {}
    row = conn.execute("SELECT t.id, t.brief_id, t.role_name, b.raw_text FROM tasks t JOIN briefs b ON b.id = t.brief_id "
                       "WHERE t.id = ?", (task_id,)).fetchone()
    if row is None:
        return {}
    return {"task_id": row[0], "brief_id": row[1], "role_name": row[2], "title": short(row[3])}


def for_run(conn: sqlite3.Connection, run_id: int | None) -> dict:
    """파이프라인 실행 → 업무 이름에 파이프라인·단계·상태를 더한 것. 없으면 빈 dict."""
    if run_id is None:
        return {}
    r = conn.execute("SELECT r.id, r.task_id, r.status, r.current_stage_seq, t.name, t.id FROM pipeline_runs r "
                     "JOIN pipeline_templates t ON t.id = r.pipeline_template_id WHERE r.id = ?", (run_id,)).fetchone()
    if r is None:
        return {}
    stages = conn.execute("SELECT seq_order, name FROM pipeline_stages WHERE pipeline_template_id = ? ORDER BY seq_order",
                          (r[5],)).fetchall()
    stage = next((s[1] for s in stages if s[0] == r[3]), None)
    return {**for_task(conn, r[1]), "pipeline_run_id": r[0], "run_status": r[2], "pipeline_name": r[4],
            "stage_seq": r[3], "stage_total": len(stages), "stage_name": stage}
