"""결재 API(승인 대기함·결재 처리) — `create_app()` 분리(2026-11-25, 기술 부채 정리).

본문은 옮기기 전 `create_app()` 안의 라우트 그대로다(경로·권한·응답·묶음 안 등록 순서 동일). 새 라우트도 이 모듈의
`register()` 안에 둔다."""

from __future__ import annotations

import sqlite3

from fastapi import (
    BackgroundTasks,
    Depends,
    FastAPI,
    HTTPException,
)

from hair_platform import job_queue  # 백그라운드 작업 큐(2026-11-26, P1-6 2단계)
from hair_platform import approvals as approvals_mod
from hair_platform import (
    agent_start,
    assignments,
    audit,
    db,
    deliverables,
    approval_assist,
    knowledge_submissions,
    stage_actions,
    pipeline_runtime,
    process_learning,
    stage_checks,
    stage_edits,
)
from hair_platform.auth import (
    Role,
    get_current_user,
    require_role,
)
from hair_platform.models import (
    ApprovalDecision,
    StageAnswers,
    StageOutputEdit,
)


def _run_of_stage_approval(conn: sqlite3.Connection, approval: sqlite3.Row):
    row = conn.execute(
        "SELECT r.* FROM pipeline_run_stages s JOIN pipeline_runs r ON r.id = s.pipeline_run_id WHERE s.id = ?",
        (approval["subject_id"],),
    ).fetchone()
    return row


# decide_approval()의 입력 검증(2026-12-28, 기술 부채 정리 — 가드절만 분리, 트랜잭션 본문·결재 후 실행 동작은 손대지
# 않는다) — 각자 approval·user·payload만 보고 그 자리에서 막거나(HTTPException), 트랜잭션에서 쓸 값 하나만 돌려준다.
# 순서를 바꾸면 안 된다(예: 자기 승인 검사가 위임 검사보다 먼저 와야 한다) — decide_approval() 안의 호출 순서 그대로.
def _check_approval_pending(approval: sqlite3.Row | None) -> None:
    """결재 대상이 지금 결정할 수 있는 상태인지 — 없거나, 이전 단계가 안 끝났거나, 이미 처리됐으면 막는다."""
    if approval is None:
        raise HTTPException(status_code=404, detail="승인 요청을 찾을 수 없습니다")
    if approval["status"] == "waiting":
        # 다단계 결재라인: 이전 단계가 아직 안 끝났다.
        raise HTTPException(status_code=409, detail="이전 단계 승인이 필요합니다")
    if approval["status"] != "pending":
        # 이미 처리된 승인을 재처리해 결재라인을 우회하지 못하게 막는다.
        raise HTTPException(status_code=409, detail="이미 처리된 승인입니다")


def _check_self_approval(conn: sqlite3.Connection, approval: sqlite3.Row, user: sqlite3.Row) -> bool:
    """self-approval 방지 — 단, 결정할 수 있는 다른 사람이 아무도 없으면 본인이 결정한다(2026-12-03, `sole_approver`).
    본인이 요청한 건인지(self_decided)를 돌려준다 — 트랜잭션 뒤 감사 기록에도 쓰인다."""
    self_decided = approval["requested_by"] == user["id"]
    if self_decided and not approvals_mod.sole_approver(conn, approval):
        raise HTTPException(status_code=403, detail="본인이 요청한 건은 승인할 수 없습니다")
    return self_decided


def _check_delegated_approver(conn: sqlite3.Connection, approval: sqlite3.Row, user: sqlite3.Row) -> int | None:
    """결재 위임(2026-11-27, Resource Management Phase C) — 지정 승인자가 오늘 나에게 맡겼으면 대신 결정한다.
    대신 결정하는 것이면 원래 승인자 id를, 아니면 None을 돌려준다."""
    from hair_platform import resource_lifecycle

    decided_on_behalf_of = (
        approval["approver_id"]
        if approval["approver_id"] is not None and approval["approver_id"] != user["id"]
        and approval["approver_id"] in resource_lifecycle.delegators_for(conn, user["id"])
        else None
    )
    if (
        approval["approver_id"] is not None
        and approval["approver_id"] != user["id"]
        and user["role"] != Role.ADMIN.value
        and decided_on_behalf_of is None
    ):
        raise HTTPException(
            status_code=403, detail="지정된 승인자만 이 단계를 승인할 수 있습니다"
        )
    return decided_on_behalf_of


def _check_decision_input(approval: sqlite3.Row, user: sqlite3.Row, payload: ApprovalDecision) -> None:
    """반려 사유·지식 등록 결재 전용 규칙 — 결정을 쓰기 전에 입력이 맞는지 본다."""
    if approval["subject_type"] == knowledge_submissions.SUBJECT_TYPE:
        # 지식베이스 등록 결재(2026-11-20)는 admin 전용이다 — 매니저
        # 결재 체인이 아니라 approver_id가 비어 있으므로 위 "지정된
        # 승인자" 검사만으로는 매니저가 통과해 버린다.
        if user["role"] != Role.ADMIN.value:
            raise HTTPException(
                status_code=403, detail="지식 등록 결재는 Admin만 처리할 수 있습니다"
            )
        if not payload.approve and not (payload.reason or "").strip():
            raise HTTPException(
                status_code=400, detail="지식 등록을 반려할 때는 사유를 입력하세요"
            )
    if not payload.approve and not (payload.reason or "").strip():  # 2026-12-10 — 왜 반려됐는지 모르면 고칠 수 없다
        raise HTTPException(status_code=400, detail="반려할 때는 사유를 적어 주세요 — 요청한 사람에게 전달됩니다")


def _check_return_to_stage(conn: sqlite3.Connection, approval: sqlite3.Row, payload: ApprovalDecision) -> None:
    """앞 단계로 되돌리기(2026-12-06)·되돌아간 단계를 직접 고쳐 쓰기(2026-12-26) — 결정을 쓰기 전에 고른 단계가 맞는지 본다."""
    if payload.return_to_stage_id is not None:
        # 앞 단계로 되돌리기(2026-12-06) — 결정을 쓰기 전에 고른 단계가 맞는지 본다.
        if payload.approve or approval["subject_type"] != "pipeline_run_stage":
            raise HTTPException(status_code=400, detail="되돌아갈 단계는 파이프라인 단계를 반려할 때만 고를 수 있습니다")
        run_for_return = _run_of_stage_approval(conn, approval)
        if run_for_return is None or run_for_return["engine"] != "graph":
            raise HTTPException(status_code=409, detail="이 실행은 앞 단계로 되돌릴 수 없습니다(예전 엔진으로 시작한 실행)")
        try:
            pipeline_runtime.return_target(conn, run_for_return, payload.return_to_stage_id)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    if payload.return_to_stage_content is not None:
        # 되돌아간 단계를 직접 고쳐 쓰기(2026-12-26) — `return_to_stage_id`와 함께만 뜻이 있다.
        if payload.return_to_stage_id is None:
            raise HTTPException(status_code=400, detail="직접 고쳐 쓰려면 되돌아갈 단계를 함께 골라야 합니다")
        from hair_platform import stage_edits

        if not payload.return_to_stage_content.strip():
            raise HTTPException(status_code=400, detail="빈 내용으로 바꿀 수 없습니다")
        if len(payload.return_to_stage_content) > stage_edits.MAX_CONTENT_CHARS:
            raise HTTPException(status_code=400, detail="내용이 너무 깁니다")


def _check_numeric_confirmations(conn: sqlite3.Connection, approval: sqlite3.Row, payload: ApprovalDecision) -> list[str]:
    """수치 근거 확인(2026-12-02) — 승인할 때만. 근거 자료로 재현되지 않는 숫자는 하나씩 확인해야 승인할 수 있다."""
    if not payload.approve:
        return []
    flags = approval_assist.numeric_flags(approval_assist.gate_scores_for_approval(conn, approval))
    try:
        approval_assist.check_numeric_confirmations(flags, payload.numeric_confirmations)
    except ValueError:
        raise HTTPException(
            status_code=400,
            detail={"code": "numeric_review_required",
                    "message": f"근거 자료로 재현되지 않는 숫자 {len(flags)}개를 하나씩 확인(맞음/고침)해야 승인할 수 있습니다",
                    "claims": flags},
        ) from None
    return list(payload.numeric_confirmations or []) if flags else []


def register(app: FastAPI, conn: sqlite3.Connection) -> None:
    """결재 API 라우트를 `app`에 등록한다(`create_app()`이 부른다)."""
    @app.get("/api/approvals")
    def list_approvals(
        scope: str = "inbox",
        limit: int = 100,
        user: sqlite3.Row = Depends(get_current_user),
    ):
        """코드 재점검(2026-09-26)에서 발견한 누락 보완 — 승인권자가 자신에게 무엇이
        결재 대기 중인지 조회할 API가 전무했다(결재 체인이 이론상으로만 동작). `decide_approval`
        의 권한 로직과 동일한 기준으로 "내가 지금 결정할 수 있는 건"만 보여준다.

        - `scope=mine`(누구나): 내가 요청한 승인 전체(상태 무관).
        - `scope=inbox`(Admin/매니저 전용, 기본값): 아직 `pending`이고, 내가
          요청자가 아니며(self-approval 제외), Admin이면 전부,
          매니저면 승인자 미지정이거나 나로 지정된 건만.

        사용자 보고(2026-10-13, "에이전트 ID만 노출되고 사람이름이나
        에이전트명이 표시되지 않는 경우도 있어") — 응답의 `subject_type`/
        `subject_id`는 `assignments.id`/`deliverables.id`일 뿐이라 그
        자체로는 승인권자가 "무엇을 승인하는지" 알 길이 없었다.
        `approvals_mod.describe_subject()`로 업무 역할명·대상 이름을
        함께 내려준다(대상이 지워졌으면 전부 None — 에러로 막지 않음).
        """
        if scope == "mine":
            # 사용자 요청(2026-11-03, "내가 요청한 건의 경우 결재권자가
            # 표시되도록") — `list_inbox()`와 같은 3종 username 조인
            # (요청자는 자기 자신이라 의미 없지만, 응답 모양을
            # scope 둘 다 똑같이 맞춰두면 프런트가 고르기 편하다).
            rows = conn.execute(
                "SELECT a.*, "
                "ru.username AS requested_by_username, "
                "apv.username AS approver_username, "
                "adu.username AS approved_by_username "
                "FROM approvals a "
                "LEFT JOIN users ru ON ru.id = a.requested_by "
                "LEFT JOIN users apv ON apv.id = a.approver_id "
                "LEFT JOIN users adu ON adu.id = a.approved_by "
                # 열린 건 전부 + 최근 `limit`개 대상(2026-11-28) — 예전엔 요청 이력 전체를 결과물 본문까지 붙여 줬다(실측: 2만 건
                # 27.7MB·1초). 한 대상의 단계는 함께 둔다(화면이 결재 체인을 한 줄로 묶는다).
                "JOIN (SELECT subject_type AS st, subject_id AS sid FROM approvals WHERE requested_by = ? "
                "      GROUP BY subject_type, subject_id "
                "      ORDER BY MAX(status IN ('pending', 'waiting')) DESC, MAX(id) DESC LIMIT ?) pick "
                "  ON pick.st = a.subject_type AND pick.sid = a.subject_id "
                "WHERE a.requested_by = ? ORDER BY a.id DESC",
                (user["id"], max(1, min(int(limit), 500)), user["id"]),
            ).fetchall()
            out = []
            for row in rows:
                d = approvals_mod.describe_subject(conn, row["subject_type"], row["subject_id"])
                # 본문은 목록에 싣지 않는다 — "내용 보기"가 `/api/approvals/{id}/content`로 그때 받는다
                d["has_content"] = bool(d.pop("content", None))
                d.pop("content_type", None)
                out.append({**dict(row), **d})
            return out
        if scope != "inbox":
            raise HTTPException(
                status_code=400, detail="scope는 inbox 또는 mine이어야 합니다"
            )
        if user["role"] not in (Role.ADMIN.value, Role.MANAGER.value):
            raise HTTPException(
                status_code=403,
                detail="결재 대기함은 Admin/매니저만 조회할 수 있습니다",
            )
        return [
            {
                **row,
                **approvals_mod.describe_subject(
                    conn, row["subject_type"], row["subject_id"]
                ),
            }
            for row in approvals_mod.list_inbox(conn, user["id"], user["role"])
        ]

    @app.get("/api/approvals/{approval_id}/content")
    def get_approval_content(approval_id: int, user: sqlite3.Row = Depends(get_current_user)):
        """결재 대상 본문(2026-11-28) — "내가 요청한 건" 목록이 본문을 싣지 않게 되면서 "내용 보기"가 그때 받는다.
        요청자 본인과 결정할 수 있는 Admin·매니저만(결재 도우미와 같은 범위)."""
        row = conn.execute("SELECT * FROM approvals WHERE id = ?", (approval_id,)).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="결재를 찾을 수 없습니다")
        if row["requested_by"] != user["id"] and user["role"] not in (Role.ADMIN.value, Role.MANAGER.value):
            raise HTTPException(status_code=403, detail="이 결재의 내용을 볼 권한이 없습니다")
        d = approvals_mod.describe_subject(conn, row["subject_type"], row["subject_id"])
        out = {"id": approval_id, "content": d.get("content"), "content_type": d.get("content_type"),
               "resource_name": d.get("resource_name"), "subject_type": row["subject_type"]}
        if row["subject_type"] == "pipeline_run_stage":
            # 사람이 고치기(2026-12-03, `stage_edits`) — 결재 대기 중이면 고칠 수 있는지와, 고쳤으면 AI 원문을 함께 준다.
            out["can_edit_output"] = row["status"] == "pending" and stage_edits.can_edit(user, row)
            out["ai_original"] = stage_edits.ai_original(conn, row["subject_id"])
        return out

    @app.patch("/api/approvals/{approval_id}/stage-output")
    def edit_approval_stage_output(approval_id: int, payload: StageOutputEdit,
                                   user: sqlite3.Row = Depends(get_current_user)):
        """결재 대기 중인 파이프라인 단계 결과물을 사람이 고친다(2026-12-03, `stage_edits.edit_stage_output`).
        고친 글을 승인하면 다음 단계가 그 글을 받는다."""
        row = conn.execute("SELECT * FROM approvals WHERE id = ?", (approval_id,)).fetchone()
        if row is None or row["subject_type"] != "pipeline_run_stage":
            raise HTTPException(status_code=404, detail="파이프라인 단계 결재를 찾을 수 없습니다")
        if row["status"] != "pending":
            raise HTTPException(status_code=409, detail="결재가 끝난 단계는 고칠 수 없습니다")
        try:
            return stage_edits.edit_stage_output(conn, row["subject_id"], user, payload.content)
        except LookupError:
            raise HTTPException(status_code=404, detail="단계 기록을 찾을 수 없습니다") from None
        except PermissionError:
            raise HTTPException(status_code=403,
                                detail="이 단계 결과물을 고칠 권한이 없습니다(결재할 수 있는 사람과 요청한 사람만)") from None
        except ValueError as exc:
            msg = {"empty": "빈 내용으로 바꿀 수 없습니다", "too_long": "내용이 너무 깁니다",
                   "not_awaiting_approval": "결재를 기다리는 단계만 고칠 수 있습니다"}.get(str(exc), str(exc))
            raise HTTPException(status_code=400 if str(exc) != "not_awaiting_approval" else 409, detail=msg) from None

    @app.post("/api/approvals/{approval_id}/answers")
    def answer_stage_questions(approval_id: int, payload: StageAnswers, user: sqlite3.Row = Depends(get_current_user)):
        """AI가 확인을 요청한 것에 답한다(2026-12-10) — 답을 단계 결과물 끝에 붙여, 승인하면 다음 단계가 받는다. 권한·상태 확인은
        단계 결과물 고치기와 같다."""
        row = conn.execute("SELECT * FROM approvals WHERE id = ?", (approval_id,)).fetchone()
        stage_row = conn.execute("SELECT output FROM pipeline_run_stages WHERE id = ?", (row["subject_id"],)).fetchone() \
            if row is not None and row["subject_type"] == "pipeline_run_stage" else None
        if stage_row is None:
            raise HTTPException(status_code=404, detail="파이프라인 단계 결재를 찾을 수 없습니다")
        text = stage_checks.with_answers(stage_row["output"] or "", [(a.question, a.answer) for a in payload.answers])
        # 업무를 요청한 사람도 답한다 — 답을 아는 사람은 결재자가 아니라 요청한 사람이다.
        task = conn.execute("SELECT r.task_id FROM pipeline_run_stages s JOIN pipeline_runs r ON r.id = s.pipeline_run_id WHERE s.id = ?",
                            (row["subject_id"],)).fetchone()
        if row["status"] == "pending" and user["role"] != "viewer" and \
                deliverables.task_view_relationship(conn, task["task_id"], user["id"]) == "brief_requester":
            return stage_edits.edit_stage_output(conn, row["subject_id"], user, text, allowed=True)
        return edit_approval_stage_output(approval_id, StageOutputEdit(content=text), user)

    @app.post("/api/approvals/{approval_id}/answer-suggestions")
    def suggest_stage_answers(approval_id: int, user: sqlite3.Row = Depends(get_current_user)):
        """AI가 확인을 요청한 것의 답을 지식 베이스에서 찾는다(2026-12-10, `org_knowledge`) — 보여 주기만 하고, 사람이 확인해 쓴다.
        답할 수 있는 사람(결재할 수 있는 사람과 업무를 요청한 사람)만. AI를 한 번 부른다."""
        row = conn.execute(
            "SELECT a.*, s.output, r.task_id FROM approvals a JOIN pipeline_run_stages s ON s.id = a.subject_id "
            "JOIN pipeline_runs r ON r.id = s.pipeline_run_id WHERE a.id = ? AND a.subject_type = 'pipeline_run_stage'",
            (approval_id,)).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="파이프라인 단계 결재를 찾을 수 없습니다")
        requester = user["role"] != "viewer" and \
            deliverables.task_view_relationship(conn, row["task_id"], user["id"]) == "brief_requester"
        if not (requester or stage_edits.can_edit(user, row)):
            raise HTTPException(status_code=403, detail="이 질문에 답할 권한이 없습니다(결재할 수 있는 사람과 요청한 사람만)")
        if row["status"] != "pending":
            raise HTTPException(status_code=409, detail="결재가 끝난 단계입니다")
        from hair_platform import diagnostics, org_knowledge

        if not org_knowledge.has_knowledge(conn):
            return {"items": [], "message": "지식 베이스에 등록된 자료가 없습니다 — 회사·제품 소개서를 등록하면 답을 찾아 줍니다"}
        try:
            items = org_knowledge.suggest_answers(conn, user["id"], stage_checks.open_questions(row["output"]))
        except Exception as exc:  # noqa: BLE001 — 모델·검색 오류는 안내로
            diagnostics.swallowed("routes_approvals.suggest_stage_answers", exc)
            raise HTTPException(status_code=503, detail="지금은 답을 찾을 수 없습니다(AI 모델에 연결하지 못했습니다)") from exc
        return {"items": items, "message": "" if items else "지식 베이스에서 답을 찾지 못했습니다"}

    @app.get("/api/approvals/{approval_id}/brief")
    def get_approval_brief(approval_id: int, user: sqlite3.Row = Depends(get_current_user)):
        """결재 도우미(2026-11-27, AI Native 분석 3단계) — 품질 점검 요약·이전 판과의 차이·확인할 점·과거 반려 사유·
        위험도와 추천. 결정할 수 있는 Admin·매니저와 요청자 본인만."""
        row = conn.execute("SELECT requested_by FROM approvals WHERE id = ?", (approval_id,)).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="승인 요청을 찾을 수 없습니다")
        if user["role"] not in (Role.ADMIN.value, Role.MANAGER.value) and row["requested_by"] != user["id"]:
            raise HTTPException(status_code=403, detail="이 결재를 볼 권한이 없습니다")
        try:
            return approval_assist.brief_for_approval(conn, approval_id)
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.get("/api/approvals/{approval_id}/return-options")
    def approval_return_options(
        approval_id: int, user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER)),
    ):
        """반려할 때 되돌아갈 수 있는 단계(2026-12-06) — 파이프라인 단계 결재만. 지금 단계와 그 앞 단계."""
        approval = conn.execute("SELECT * FROM approvals WHERE id = ?", (approval_id,)).fetchone()
        if approval is None:
            raise HTTPException(status_code=404, detail="승인 요청을 찾을 수 없습니다")
        if approval["subject_type"] != "pipeline_run_stage":
            return {"stages": [], "current_stage_id": None}
        run = _run_of_stage_approval(conn, approval)
        if run is None or run["engine"] != "graph":
            return {"stages": [], "current_stage_id": None}
        current = conn.execute("SELECT stage_id FROM pipeline_run_stages WHERE id = ?", (approval["subject_id"],)).fetchone()
        return {"stages": pipeline_runtime.returnable_stages(conn, run),
                "current_stage_id": current["stage_id"] if current else None}

    @app.post("/api/approvals/{approval_id}/decide")
    def decide_approval(
        approval_id: int,
        payload: ApprovalDecision,
        background_tasks: BackgroundTasks,
        user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER)),
    ):
        approval = conn.execute(
            "SELECT * FROM approvals WHERE id = ?", (approval_id,)
        ).fetchone()
        _check_approval_pending(approval)
        self_decided = _check_self_approval(conn, approval, user)
        decided_on_behalf_of = _check_delegated_approver(conn, approval, user)
        _check_decision_input(approval, user, payload)
        _check_return_to_stage(conn, approval, payload)
        numeric_verdicts = _check_numeric_confirmations(conn, approval, payload)
        new_status = "approved" if payload.approve else "rejected"
        subject_type = approval["subject_type"]
        subject_id = approval["subject_id"]
        with db.transaction(conn):  # 결재 결정 전체를 함께 확정·함께 취소(2026-12-01, P0-1)
            # 실측 버그(2027-01-02, 직접 동시 테스트 — 30회 중 29회 재현) — 위 `_check_approval_pending()`의
            # SELECT는 이 트랜잭션(쓰기 잠금) 밖이라, 거의 동시에 들어온 두 요청이 둘 다 status='pending'을
            # 보고 통과한 뒤 각자 UPDATE해 버려서 같은 승인이 승인·반려 둘 다로 처리됐다(감사 기록도 모순).
            # `WHERE status='pending'`을 걸고 실제로 바뀐 행이 없으면(먼저 들어온 다른 요청이 이미 처리) 같은
            # 409 메시지로 막는다 — 두 번째 요청은 이 시점엔 이미 커밋된 최신 상태를 보게 된다(BEGIN IMMEDIATE).
            cur = conn.execute(
                "UPDATE approvals SET status = ?, approved_by = ? WHERE id = ? AND status = 'pending'",
                (new_status, user["id"], approval_id),
            )
            if cur.rowcount == 0:
                raise HTTPException(status_code=409, detail="이미 처리된 승인입니다")
            if numeric_verdicts:
                audit.record(conn, user["id"], "numeric_claims_reviewed", "approval", approval_id,
                             after={"verdicts": numeric_verdicts, "subject_type": approval["subject_type"],
                                    "subject_id": approval["subject_id"]})
            assignment_result = None
            deliverable_result = None
            pipeline_run_id = None
            # 사용자 요청(2026-11-18, "langgraph + langgraph-checkpoint-
            # sqlite... 결재함과 연결") — `pipeline_run_stage` 결재 대상이
            # 기존 `pipeline_runtime` 상태 머신이 아니라 LangGraph 실행
            # 엔진(`execution_graph.py`)으로 진행 중인 run이면, 재개
            # 방식이 완전히 다르다(DB 컬럼 직접 조작 대신 `interrupt()`
            # 재개) — 아래서 `pipeline_run_stage` 분기 진입 시 확정된다.
            pipeline_run_is_graph_engine = False
            action_run_stage_id = None  # 결재 후 실행 동작(2026-11-27) — 최종 승인된 파이프라인 단계
            rejected_run_stage_id = None  # 반려된 파이프라인 단계 — 보관한 도구 실행 요청을 실행 안 함으로(2026-11-29)
            new_pipeline_run_id = None
            new_pipeline_run_actor_id = None
            agent_to_start = None  # 승인되면 바로 시작할 에이전트 배정(2026-12-11)
            next_step_pending = False
            knowledge_submission_to_register = None
            if payload.approve:
                next_step_pending = approvals_mod.activate_next_step(
                    conn, subject_type, subject_id, approval["step"]
                )
                if not next_step_pending and subject_type == "assignment":
                    # 체인의 마지막 단계 통과 시에만 최종 확정한다.
                    assignment_result = assignments.resolve_assignment_decision(
                        conn, subject_id, True, user["id"]
                    )
                    # 사용자 요청(2026-10-29, "파이프라인을 assignments.
                    # resource_type에 추가... 사람/Agent/Team 배정과 동일하게
                    # 결재를 거치게") — 지금까지 배정 승인은 레코드 상태만
                    # 바꿀 뿐 아무 실행도 트리거하지 않았다. resource_type이
                    # "pipeline"이면 확정되는 순간 실제로 실행을 시작한다.
                    if assignment_result["status"] == "confirmed":
                        arow = conn.execute(
                            "SELECT resource_type, resource_id, task_id, requested_by, start_on_confirm "
                            "FROM assignments WHERE id = ?",
                            (subject_id,),
                        ).fetchone()
                        if arow["resource_type"] == "agent" and arow["start_on_confirm"]:
                            agent_to_start = (arow["task_id"], arow["requested_by"], arow["resource_id"])
                        if arow["resource_type"] == "pipeline" and not pipeline_runtime.already_run(
                            conn, arow["resource_id"], arow["task_id"]
                        ) and not agent_start.hold(conn, arow["task_id"], "pipeline", arow["resource_id"]):
                            # 이미 실행한 할 일이면 배정만 확정한다(2026-12-10 — 끝난 실행이 한 번 더 돌았다)
                            # 앞선 할 일이 안 끝났으면 끝난 다음에 시작한다(2026-12-11)
                            try:
                                new_pipeline_run_id = (
                                    pipeline_runtime.start_pipeline_run(
                                        conn,
                                        arow["requested_by"],
                                        arow["resource_id"],
                                        arow["task_id"],
                                    )
                                )
                                new_pipeline_run_actor_id = arow["requested_by"]
                            except (LookupError, ValueError):
                                # 이미 같은 task에 실행 중인 run이 있거나
                                # 템플릿이 그 사이 비활성화됨 — 배정 자체는
                                # confirmed로 남기고 실행은 건너뛴다.
                                pass
                elif not next_step_pending and subject_type == "deliverable":
                    # Phase 2 — 체인의 마지막 단계 통과 시에만 산출물을 확정한다
                    # (assignment와 같은 원리 — deliverables.py docstring
                    # "Phase 2 설계" 참고).
                    deliverable_result = deliverables.resolve_deliverable_decision(
                        conn, subject_id, True
                    )
                elif (
                    not next_step_pending
                    and subject_type == knowledge_submissions.SUBJECT_TYPE
                ):
                    knowledge_submissions.decide(
                        conn, subject_id, user["id"], True, payload.reason
                    )
                    knowledge_submission_to_register = subject_id
                elif not next_step_pending and subject_type == "pipeline_run_stage":
                    # 추천 대 사람 결정(2026-11-27, 3단계 — 위험 기반 결재 검증용).
                    approval_assist.record_decision(conn, subject_id, True)
                    action_run_stage_id = subject_id
                    # 사용자 요청(2026-10-18, "최소 HITL/HOTL") — 계획
                    # 확정 체크포인트 또는 반복 실패 에스컬레이션을 사람이
                    # 승인하면, 파이프라인이 다음 단계로 이어서 진행된다
                    # (LLM 호출이 들어가므로 여기선 DB 상태만 바꾸고
                    # BackgroundTasks로 이어서 돌린다).
                    #
                    # 사용자 요청(2026-11-18, "결재함과 연결") — 이 단계가
                    # LangGraph 실행엔진으로 진행 중이면 `pipeline_runtime.
                    # resolve_stage_decision()`(DB 컬럼을 직접 조작하는
                    # 상태 머신 전제)을 호출하면 안 된다 — 그 엔진의
                    # "진실의 원천"은 LangGraph 체크포인트라 서로 충돌한다.
                    stage_run_row = conn.execute(
                        "SELECT pipeline_run_id FROM pipeline_run_stages WHERE id = ?",
                        (subject_id,),
                    ).fetchone()
                    engine_row = (
                        conn.execute(
                            "SELECT engine FROM pipeline_runs WHERE id = ?",
                            (stage_run_row["pipeline_run_id"],),
                        ).fetchone()
                        if stage_run_row is not None
                        else None
                    )
                    if engine_row is not None and engine_row["engine"] == "graph":
                        assert stage_run_row is not None
                        pipeline_run_is_graph_engine = True
                        pipeline_run_id = stage_run_row["pipeline_run_id"]
                    else:
                        pipeline_run_id = pipeline_runtime.resolve_stage_decision(
                            conn, user["id"], subject_id, True, payload.reason
                        )
            else:
                approvals_mod.skip_remaining_steps(
                    conn, subject_type, subject_id, approval["step"]
                )
                if subject_type == "assignment":
                    assignment_result = assignments.resolve_assignment_decision(
                        conn, subject_id, False, user["id"]
                    )
                elif subject_type == "deliverable":
                    deliverable_result = deliverables.resolve_deliverable_decision(
                        conn, subject_id, False
                    )
                elif subject_type == knowledge_submissions.SUBJECT_TYPE:
                    knowledge_submissions.decide(
                        conn, subject_id, user["id"], False, payload.reason
                    )
                elif subject_type == "pipeline_run_stage":
                    rejected_run_stage_id = subject_id
                    # 배운 점 후보(2026-11-27, AI Native 분석 2단계) — 반려 사유는 이 실행의 재시도뿐 아니라
                    # 운영자가 적용하면 같은 단계의 다음 실행들에도 들어간다(`process_learning`).
                    process_learning.capture_rejection(conn, subject_id, payload.reason)
                    approval_assist.record_decision(conn, subject_id, False)
                    # 반려 = "다시 해와"(승인루프 스킬 안내와
                    # 일치) — 재시도 여력이 남아 있으면 파이프라인은
                    # 'running'으로 돌아가 같은 단계를 재시도한다.
                    # 그래프 엔진 분기는 위 승인 branch와 동일한 이유.
                    stage_run_row = conn.execute(
                        "SELECT pipeline_run_id FROM pipeline_run_stages WHERE id = ?",
                        (subject_id,),
                    ).fetchone()
                    engine_row = (
                        conn.execute(
                            "SELECT engine FROM pipeline_runs WHERE id = ?",
                            (stage_run_row["pipeline_run_id"],),
                        ).fetchone()
                        if stage_run_row is not None
                        else None
                    )
                    if engine_row is not None and engine_row["engine"] == "graph":
                        assert stage_run_row is not None
                        pipeline_run_is_graph_engine = True
                        pipeline_run_id = stage_run_row["pipeline_run_id"]
                    else:
                        pipeline_run_id = pipeline_runtime.resolve_stage_decision(
                            conn, user["id"], subject_id, False, payload.reason
                        )
            audit.record(
                conn,
                user["id"],
                f"approval_{new_status}",
                "approval",
                approval_id,
                before={"step": approval["step"], "subject_type": subject_type},
                after={
                    "next_step_pending": next_step_pending,
                    "reason": payload.reason,
                    **({"on_behalf_of": decided_on_behalf_of} if decided_on_behalf_of else {}),
                },
            )
            # 2026-10-07, 실사용 리뷰로 발견한 갭 — 결재 사유를 그
            # 산출물의 댓글 타임라인에도 남긴다(참가자 여부와 무관하게,
            # deliverables.record_decision_comment() 참고). assignment
            # 결재는 아직 댓글 개념이 없어 감사로그에만 남는다.
            if payload.reason and subject_type == "deliverable":
                deliverables.record_decision_comment(
                    conn,
                    subject_id,
                    user["id"],
                    ("[승인 사유] " if payload.approve else "[반려 사유] ")
                    + payload.reason,
                )
        # 결재 후 실행 동작(2026-11-27, 4단계) — 커밋 뒤, 결재자가 "승인하고 실행"을 골랐을 때만 보낸다.
        action_result = (stage_actions.execute(conn, action_run_stage_id, user["id"], bool(payload.run_action))
                         if action_run_stage_id is not None else None)
        # 사람 확인 도구의 실행 요청(2026-11-29, `tool_requests`) — "승인하고 실행"이면 실행, 승인만·반려면 실행하지 않는다.
        from hair_platform import tool_requests

        tool_request_results = []
        if action_run_stage_id is not None:
            tool_request_results = tool_requests.decide_for_run_stage(conn, user["id"], action_run_stage_id, bool(payload.run_action))
        elif rejected_run_stage_id is not None:
            tool_request_results = tool_requests.decide_for_run_stage(conn, user["id"], rejected_run_stage_id, False)
        if knowledge_submission_to_register is not None:
            # 승인된 지식 등록 — 임베딩은 오래 걸릴 수 있어 커밋 뒤
            # 백그라운드에서 색인한다(`knowledge_submissions` 모듈 설명).
            job_queue.enqueue(
                conn, "knowledge.register_submission",
                knowledge_submission_to_register,
                background_tasks=background_tasks,
            )
        if pipeline_run_id is not None and pipeline_run_is_graph_engine:
            # 사용자 요청(2026-11-18, "결재함과 연결") — 이 run은 아직
            # `pipeline_runs.status`가 'paused_for_approval'인 채다(실제
            # 상태 전이는 `_node_human_approval()`이 재개될 때 일어난다
            # — 그래서 레거시 엔진의 `status == "running"` 체크가 여기선
            # 적용되지 않는다, 즉시 재개 작업을 건다). `conversations.
            # resume_pipeline_graph_from_approval_and_notify()`를 거쳐야
            # — 대화에서 트리거된 run이면 재개 후 진행 메시지도 올린다
            # (`run_pipeline_stage_job_and_notify()`와 같은 이유, 레거시
            # 엔진도 직접 `pipeline_runtime`을 안 부르고 그 래퍼를 씀).
            job_queue.enqueue(
                conn, "conversation.resume_graph_from_approval",
                pipeline_run_id,
                {
                    "decision": "approve" if payload.approve else "reject",
                    "reason": payload.reason,
                    **({"return_to_stage_id": payload.return_to_stage_id}
                       if payload.return_to_stage_id is not None and not payload.approve else {}),
                    **({"content": payload.return_to_stage_content}
                       if payload.return_to_stage_content is not None and not payload.approve else {}),
                },
                background_tasks=background_tasks,
            )
        elif pipeline_run_id is not None:
            pipeline_run_row = conn.execute(
                "SELECT status, actor_id FROM pipeline_runs WHERE id = ?",
                (pipeline_run_id,),
            ).fetchone()
            if pipeline_run_row["status"] == "running":
                # 사용자 보고(2026-10-28, "코드 검증의 경우 요청자가
                # 대화중인 사람이 아닌 admin에 표기되며 어느 누구도
                # 승인할 수 있는 상황이 아님") 원인 수정 — 지금까지
                # 재개 시 넘기는 actor_id가 "지금 승인한 사람"(`user
                # ["id"]`)이었다. 다음 단계가 또 에스컬레이션되면
                # `approvals.create_approval_chain()`의 `requested_by`
                # 가 그 **승인자 자신**이 돼, 그 사람이 다시 승인하려
                # 하면 자기 승인 방지(`decide_approval()`의 self-
                # approval 차단)에 걸려 아무도 승인할 수 없는 교착
                # 상태가 됐다(실측 확인). 파이프라인을 일관되게
                # "원래 실행을 요청한 사람"(`pipeline_runs.actor_id`,
                # `start_pipeline_run()` 시점에 한 번 고정) 명의로
                # 계속 진행해야 한다 — 승인 행위 자체의 감사 기록은
                # `approvals.approved_by`에 이미 따로 남는다.
                # 대화 `@팀이름` 멘션이 띄운 run이면 다음 단계 진행
                # 후 그 대화에도 진행 상황을 올려야 하므로
                # `conversation_jobs.run_pipeline_stage_job_and_notify()`가
                # 감싼다(Task 기원 run은 평소와 동일하게 동작).
                job_queue.enqueue(
                    conn, "conversation.pipeline_stage_and_notify",
                    pipeline_run_id,
                    pipeline_run_row["actor_id"],
                    background_tasks=background_tasks,
                )
        agent_started: dict = {}
        if agent_to_start is not None:
            agent_started = agent_start.start(conn, *agent_to_start, background_tasks)
        if new_pipeline_run_id is not None:
            # 배정(assignment) 승인으로 새로 시작된 run — 연결된 대화가
            # 없으므로 `execute-pipeline` 엔드포인트와 동일하게 알림
            # 콜백 없는 plain 버전을 쓴다. actor_id는 승인자(`user["id"]`)
            # 가 아니라 배정을 원래 요청한 사람(`new_pipeline_run_actor_id`)
            # — 위 self-approval 교착과 똑같은 이유.
            assert new_pipeline_run_actor_id is not None
            job_queue.enqueue(
                conn, "pipeline.stage",
                new_pipeline_run_id,
                new_pipeline_run_actor_id,
                background_tasks=background_tasks,
            )
        if payload.approve:
            agent_start.start_ready(conn, background_tasks)  # 이 승인으로 앞선 할 일이 끝났으면 다음 일을 시작한다
        if self_decided:
            audit.record(conn, user["id"], "approval_self_decided_sole_approver", "approval", approval_id,
                         None, {"approve": bool(payload.approve), "subject_type": approval["subject_type"],
                                "reason": "결정할 수 있는 다른 결재권자가 없음"})
            conn.commit()
        return {
            "id": approval_id,
            "status": new_status,
            "next_step_pending": next_step_pending,
            "assignment": assignment_result,
            "deliverable": deliverable_result,
            "pipeline_run_id": pipeline_run_id,
            "new_pipeline_run_id": new_pipeline_run_id,
            "start_error": agent_started.get("start_error"),
            "action": action_result,
            "tool_requests": tool_request_results,
        }
