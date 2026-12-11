"""파이프라인 단계 결과물을 사람이 직접 고치기(2026-12-03, 사용자 요청 "파이프라인 중 AI 생성 결과물에 대해 사람이 일부
내용을 수정하는 기능").

예전엔 결재 대기 중인 단계 결과물을 사람이 고칠 길이 없었다 — 반려하고 AI가 다시 쓰게 하거나(재시도 비용·시간), 승인한 뒤
결과물 화면에서 고쳐야 했는데 그때는 다음 단계가 이미 AI 원문을 받아 진행한 뒤다.

이제 결재를 기다리는 단계(그 단계의 `pipeline_run_stage` 결재가 `pending`)의 결과물을 고칠 수 있다:

- 고친 글이 `pipeline_run_stages.output`이 된다 — 결재 화면이 보여 주는 글이고, 승인하면 다음 단계가 받는 글이다
  (`execution_graph`가 마지막 통과·승인 단계의 `output`을 다음 단계 입력으로 쓴다).
- 단계에 붙은 결과물(`deliverables`)도 같은 글로 바꾸고, 바꾸기 전 글을 `deliverable_revisions`에 남긴다 — 첫 판이 AI
  원문이라 "사람이 고친 내용에서 배우기"(`process_learning.refresh_edit_patterns`)가 그대로 이 수정을 배운다.
- 누가: 그 결재를 결정할 수 있는 사람(admin, 승인자 미지정이거나 자신이 승인자인 manager)과 결재를 요청한 사람
  (예: 파이프라인을 시작한 구성원이 매니저 결재 전에 AI 글을 바로잡는다). viewer는 못 한다.
- 활동 기록 `pipeline_stage_output_edited`(전·후 길이, 바뀐 줄 수).
"""

from __future__ import annotations

import difflib
import sqlite3

from hair_platform import approvals, audit

MAX_CONTENT_CHARS = 400_000


def pending_stage_approval(conn: sqlite3.Connection, stage_row_id: int):
    return conn.execute(
        "SELECT * FROM approvals WHERE subject_type = 'pipeline_run_stage' AND subject_id = ? AND status = 'pending' "
        "ORDER BY id DESC LIMIT 1", (stage_row_id,)).fetchone()


def can_edit(user, approval) -> bool:
    """이 사람이 결재 대기 중인 단계 결과물을 고칠 수 있나."""
    if approval is None or user is None or user["role"] == "viewer":
        return False
    if approval["requested_by"] == user["id"]:
        return True
    return approvals.could_decide(user, approval)  # 결재 결정 자격과 같은 규칙


def changed_lines(before: str, after: str) -> int:
    """바뀐(추가·삭제된) 줄 수."""
    return sum(1 for line in difflib.ndiff((before or "").splitlines(), (after or "").splitlines())
               if line[:1] in ("+", "-"))


def ai_original(conn: sqlite3.Connection, stage_row_id: int) -> str | None:
    """사람이 고치기 전 AI 원문 — 고친 적이 없으면 None."""
    row = conn.execute(
        "SELECT r.content FROM pipeline_run_stages prs JOIN deliverable_revisions r ON r.deliverable_id = prs.deliverable_id "
        "WHERE prs.id = ? ORDER BY r.id LIMIT 1", (stage_row_id,)).fetchone()
    return row["content"] if row else None


def edit_stage_output(conn: sqlite3.Connection, stage_row_id: int, user, content: str, allowed: bool = False) -> dict:
    """결재 대기 중인 단계 결과물을 사람이 고친 글로 바꾼다.

    Raises:
        LookupError: 단계 기록이 없다.
        ValueError: "not_awaiting_approval"(결재 대기가 아님) · "empty"(빈 글) · "too_long".
        PermissionError: 고칠 권한이 없다.
    """
    row = conn.execute("SELECT * FROM pipeline_run_stages WHERE id = ?", (stage_row_id,)).fetchone()
    if row is None:
        raise LookupError("stage_row_not_found")
    approval = pending_stage_approval(conn, stage_row_id)
    if approval is None:
        raise ValueError("not_awaiting_approval")
    if not allowed and not can_edit(user, approval):  # allowed — 부르는 쪽이 이미 확인했다(요청자의 답변)
        raise PermissionError("not_allowed")
    text = (content or "").strip()
    if not text:
        raise ValueError("empty")
    if len(content) > MAX_CONTENT_CHARS:
        raise ValueError("too_long")
    before = row["output"] or ""
    if content == before:
        return {"stage_row_id": stage_row_id, "changed": False, "changed_lines": 0,
                "ai_original_available": ai_original(conn, stage_row_id) is not None}
    if row["deliverable_id"] is not None:
        d = conn.execute("SELECT content FROM deliverables WHERE id = ?", (row["deliverable_id"],)).fetchone()
        if d is not None:
            conn.execute("INSERT INTO deliverable_revisions (deliverable_id, content, edited_by) VALUES (?, ?, ?)",
                         (row["deliverable_id"], d["content"], user["id"]))
            conn.execute("UPDATE deliverables SET content = ? WHERE id = ?", (content, row["deliverable_id"]))
    conn.execute("UPDATE pipeline_run_stages SET output = ? WHERE id = ?", (content, stage_row_id))
    n = changed_lines(before, content)
    audit.record(conn, user["id"], "pipeline_stage_output_edited", "pipeline_run_stage", stage_row_id,
                 {"content_length": len(before)},
                 {"content_length": len(content), "changed_lines": n, "approval_id": approval["id"]})
    conn.commit()
    return {"stage_row_id": stage_row_id, "changed": True, "changed_lines": n, "ai_original_available": True}
