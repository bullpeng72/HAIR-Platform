"""결과물 API(결과물·댓글·버전·내보내기·부분 수정 제안) — `create_app()` 분리(2026-11-25, 기술 부채 정리).

본문은 옮기기 전 `create_app()` 안의 라우트 그대로다(경로·권한·응답·묶음 안 등록 순서 동일). 새 라우트도 이 모듈의
`register()` 안에 둔다."""

from __future__ import annotations

import sqlite3

from fastapi import (
    BackgroundTasks,
    Body,
    Depends,
    FastAPI,
    HTTPException,
)
from fastapi.responses import HTMLResponse

from hair_platform import job_queue  # 백그라운드 작업 큐(2026-11-26, P1-6 2단계)
from hair_platform import (
    deck_settings,
    deliverables,
    presentation_deck,
    webui,
)
from hair_platform.auth import (
    Role,
    get_current_user,
    require_role,
)
from hair_platform.models import (
    ContentFixSuggestRequest,
    DeliverableCommentCreate,
    DeliverableContentUpdate,
    EditProposalCreate,
    GithubIssueActionRequest,
    RepoCommitRequest,
)


def register(app: FastAPI, conn: sqlite3.Connection) -> None:
    """결과물 API 라우트를 `app`에 등록한다(`create_app()`이 부른다)."""
    @app.get("/api/deliverables")
    def gallery_deliverables(
        content_type: str | None = None,
        task_id: int | None = None,
        status: str | None = None,
        sort: str = "created_desc",
        limit: int = 50,
        offset: int = 0,
        user: sqlite3.Row = Depends(get_current_user),
    ):
        """갤러리(사용자 요청, 2026-11-10, "최종 결과물을 모아보는 갤러리
        기능" → "필터링, 소팅 기능 등을 좀 더 다양하게 강화") —
        admin/manager는 조직 전체, member는 본인이 참가한 Task의
        결과물만. 캐시가 아니라 매번 실시간 조회라 결과물이 삭제되면
        다음 호출부터 자동으로 빠진다(별도 동기화 불필요)."""
        try:
            return deliverables.list_deliverables_gallery(
                conn,
                user["id"],
                user["role"],
                content_type,
                task_id,
                status,
                sort,
                limit,
                offset,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/deliverables/{deliverable_id}")
    def get_deliverable_endpoint(
        deliverable_id: int, user: sqlite3.Row = Depends(get_current_user)
    ):
        """단독 조회 — 갤러리 카드 클릭, 단독 뷰 페이지 양쪽에서 쓴다.
        RBAC은 `list_task_deliverables`와 동일(admin/manager 또는 그
        Task의 참가자)."""
        item = deliverables.get_deliverable(conn, deliverable_id)
        if item is None:
            raise HTTPException(status_code=404, detail="결과물을 찾을 수 없습니다")
        if user["role"] not in ("admin", "manager") and (
            deliverables.task_view_relationship(
                conn, item["task_id"], user["id"]
            )
            is None
        ):
            raise HTTPException(
                status_code=403,
                detail="이 업무의 협업 워크스페이스에 접근할 권한이 없습니다",
            )
        return item

    @app.patch("/api/deliverables/{deliverable_id}")
    def update_deliverable_content_endpoint(
        deliverable_id: int,
        payload: DeliverableContentUpdate,
        user: sqlite3.Row = Depends(get_current_user),
    ):
        """사용자 요청(2026-11-16, "PIP로 배포 가능한 환경에서 생성된
        HTML을 수정할 수 있는 기능") 1단계 — Agent가 만든 HTML 산출물에
        색 대비 등의 버그가 있을 때 소스를 직접 고쳐 저장한다. 권한은
        삭제와 동일(`deliverables.update_deliverable_content()` 참고).
        `base_content`가 실려 오고 그 사이 다른 사람이 먼저 바꿨으면(동시 편집 충돌, 2027-01-02) 409로
        막고 지금 DB의 최신 내용을 함께 돌려줘 화면이 그걸로 다시 보여주고 선택(덮어쓰기/새로고침)하게 한다."""
        try:
            updated = deliverables.update_deliverable_content(
                conn, deliverable_id, user["id"], user["role"], payload.content, payload.base_content
            )
        except ValueError as exc:
            if str(exc) == "content_conflict":
                latest = deliverables.get_deliverable(conn, deliverable_id)
                raise HTTPException(
                    status_code=409,
                    detail={"code": "content_conflict",
                            "message": "저장하는 사이 다른 사람이 이 결과물을 먼저 고쳤습니다 — 최신 내용을 확인한 뒤 다시 반영하세요.",
                            "current_content": latest["content"] if latest else None},
                ) from None
            raise HTTPException(
                status_code=404, detail="결과물을 찾을 수 없습니다"
            ) from None
        except PermissionError:
            raise HTTPException(
                status_code=403, detail="이 결과물을 수정할 권한이 없습니다"
            ) from None
        return updated

    @app.post("/api/deliverables/{deliverable_id}/restyle")
    def restyle_deliverable_endpoint(
        deliverable_id: int,
        payload: dict = Body(...),
        user: sqlite3.Row = Depends(get_current_user),
    ):
        """발표자료 테마 바꾸기(2026-12-08) — 테마·강조색·글자 크기·꼬리말·쪽 번호만 바꾼다(AI 호출 없음, 이전 내용은 수정
        이력에). 그 할 일에서 AI를 실행할 수 있는 사람(참가자·admin·manager)."""
        try:
            return deck_settings.restyle_deliverable(conn, deliverable_id, user["id"], user["role"], payload)
        except LookupError:
            raise HTTPException(status_code=404, detail="결과물을 찾을 수 없습니다") from None
        except PermissionError:
            raise HTTPException(status_code=403, detail="이 결과물의 테마를 바꿀 권한이 없습니다") from None
        except ValueError as exc:
            if str(exc) == "not_a_deck":
                raise HTTPException(status_code=400, detail="발표자료(HAIR 덱) 결과물만 테마를 바꿀 수 있습니다") from None
            raise HTTPException(status_code=400, detail=str(exc)) from None

    @app.get("/api/deck-options")
    def deck_option_catalog_endpoint(user: sqlite3.Row = Depends(get_current_user)):
        """발표자료 옵션 선택지와 회사 기본값(2026-12-08) — 화면이 옵션 상자를 그릴 때 쓴다."""
        return {**presentation_deck.option_catalog(), "org_defaults": presentation_deck.org_defaults(conn)}

    @app.get("/api/tasks/{task_id}/deck-options")
    def get_task_deck_options_endpoint(task_id: int, user: sqlite3.Row = Depends(get_current_user)):
        try:
            return deck_settings.task_options(conn, task_id, user["id"], user["role"])
        except ValueError:
            raise HTTPException(status_code=404, detail="할 일을 찾을 수 없습니다") from None
        except PermissionError:
            raise HTTPException(status_code=403, detail="이 할 일의 발표자료 옵션을 볼 권한이 없습니다") from None

    @app.put("/api/tasks/{task_id}/deck-options")
    def set_task_deck_options_endpoint(
        task_id: int,
        payload: dict = Body(...),
        user: sqlite3.Row = Depends(get_current_user),
    ):
        """할 일의 발표자료 옵션(2026-12-08) — `{"options": {...}}`, `{"options": null}`이면 지운다(회사 기본값으로).
        그 할 일에서 만드는 발표자료(단일·팀·임시 팀·파이프라인)가 모두 이 옵션을 쓴다."""
        try:
            return deck_settings.set_task_options(conn, task_id, user["id"], user["role"], payload.get("options"))
        except PermissionError:
            raise HTTPException(status_code=403, detail="이 할 일의 발표자료 옵션을 바꿀 권한이 없습니다") from None
        except ValueError as exc:
            if str(exc) == "task_not_found":
                raise HTTPException(status_code=404, detail="할 일을 찾을 수 없습니다") from None
            raise HTTPException(status_code=400, detail=str(exc)) from None

    @app.post("/api/deliverables/{deliverable_id}/suggest-fix")
    def suggest_deliverable_fix_endpoint(
        deliverable_id: int,
        payload: ContentFixSuggestRequest,
        user: sqlite3.Row = Depends(get_current_user),
    ):
        """사용자 요청(2026-11-16, "PIP로 배포 가능한 환경에서 생성된
        HTML을 수정할 수 있는 기능") 3단계 — "이 부분 색이 안 보여" 같은
        자연어 피드백으로 LLM 수정안을 받는다. 결과는 저장하지 않는다
        (`assist_task()`와 같은 설계 — 검토 후 위 PATCH로 직접 커밋).
        실제 LLM API를 호출하므로 비용이 발생한다. 팀원/뷰어는
        provider/model을 직접 선택할 수 없다(RBAC 결정, 비용 통제 —
        `assist_task()`와 동일)."""
        if user["role"] not in ("admin", "manager") and (
            payload.provider or payload.model
        ):
            raise HTTPException(
                status_code=400,
                detail="팀원은 provider/model을 직접 선택할 수 없습니다",
            )
        try:
            suggestion = deliverables.suggest_content_fix(
                conn,
                deliverable_id,
                user["id"],
                user["role"],
                payload.feedback,
                payload.provider,
                payload.model,
            )
        except ValueError:
            raise HTTPException(
                status_code=404, detail="결과물을 찾을 수 없습니다"
            ) from None
        except PermissionError:
            raise HTTPException(
                status_code=403, detail="이 결과물의 수정을 요청할 권한이 없습니다"
            ) from None
        return {"suggestion": suggestion}

    @app.delete("/api/deliverables/{deliverable_id}")
    def delete_deliverable_endpoint(
        deliverable_id: int, user: sqlite3.Row = Depends(get_current_user)
    ):
        """admin/manager는 항상, 그 외엔 본인이 작성한 draft 상태 결과물만
        삭제 가능(`deliverables.delete_deliverable()` 참고)."""
        try:
            deliverables.delete_deliverable(
                conn, deliverable_id, user["id"], user["role"]
            )
        except ValueError:
            raise HTTPException(
                status_code=404, detail="결과물을 찾을 수 없습니다"
            ) from None
        except PermissionError:
            raise HTTPException(
                status_code=403, detail="이 결과물을 삭제할 권한이 없습니다"
            ) from None
        conn.commit()
        return {"status": "deleted"}

    @app.get("/api/deliverables/{deliverable_id}/history")
    def get_deliverable_history(
        deliverable_id: int, user: sqlite3.Row = Depends(get_current_user)
    ):
        """결과물 버전 이력(2026-11-23, P1-6) — 같은 할 일·같은 작성자가 다시 낸 버전과, 사람이 직접
        고친 기록. 권한은 결과물 조회와 같다(admin/manager 또는 그 할 일의 참가자)."""
        row = conn.execute("SELECT task_id FROM deliverables WHERE id = ?", (deliverable_id,)).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="결과물을 찾을 수 없습니다")
        if user["role"] not in ("admin", "manager") and (
            deliverables.task_view_relationship(conn, row["task_id"], user["id"]) is None
        ):
            raise HTTPException(status_code=403, detail="이 업무의 결과물을 볼 권한이 없습니다")
        return deliverables.deliverable_history(conn, deliverable_id)

    # 결과물 부분 재작성 제안(2026-11-24, P1-6 — `edit_proposals.py`). 만들기·수락·거절은 결과물 편집과
    # 같은 권한, 목록·섹션 조회는 결과물 조회와 같은 권한. provider/model 직접 선택은 suggest-fix처럼
    # admin/manager만.
    def _deliverable_viewable(deliverable_id: int, user: sqlite3.Row) -> sqlite3.Row:
        row = conn.execute("SELECT * FROM deliverables WHERE id = ?", (deliverable_id,)).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="결과물을 찾을 수 없습니다")
        if user["role"] not in ("admin", "manager") and (
            deliverables.task_view_relationship(conn, row["task_id"], user["id"]) is None
        ):
            raise HTTPException(status_code=403, detail="이 업무의 결과물을 볼 권한이 없습니다")
        return row

    @app.get("/api/deliverables/{deliverable_id}/sections")
    def deliverable_sections(deliverable_id: int, user: sqlite3.Row = Depends(get_current_user)):
        from hair_platform import edit_proposals

        row = _deliverable_viewable(deliverable_id, user)
        return [{k: s[k] for k in ("index", "title", "chars")} for s in edit_proposals.sections(row["content"])]

    @app.get("/api/deliverables/{deliverable_id}/edit-proposals")
    def list_edit_proposals(deliverable_id: int, user: sqlite3.Row = Depends(get_current_user)):
        from hair_platform import edit_proposals

        _deliverable_viewable(deliverable_id, user)
        return edit_proposals.list_for(conn, deliverable_id)

    @app.post("/api/deliverables/{deliverable_id}/edit-proposals", status_code=201)
    def create_edit_proposal(
        deliverable_id: int, payload: EditProposalCreate,
        user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER, Role.MEMBER)),
    ):
        from hair_platform import edit_proposals

        if user["role"] not in ("admin", "manager") and (payload.provider or payload.model):
            raise HTTPException(status_code=403, detail="팀원은 provider/model을 직접 선택할 수 없습니다")
        try:
            return edit_proposals.propose(
                conn, deliverable_id, user["id"], user["role"], payload.instruction,
                payload.section_index, payload.selected_text, payload.provider, payload.model,
            )
        except LookupError as exc:
            raise HTTPException(status_code=404, detail="결과물을 찾을 수 없습니다") from exc
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail="이 결과물을 고칠 권한이 없습니다") from exc
        except edit_proposals.ProposalError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/edit-proposals/{proposal_id}/{decision}")
    def decide_edit_proposal(
        proposal_id: int, decision: str,
        user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER, Role.MEMBER)),
    ):
        from hair_platform import edit_proposals

        if decision not in ("accept", "reject"):
            raise HTTPException(status_code=404, detail="accept 또는 reject만 가능합니다")
        try:
            return edit_proposals.decide(conn, proposal_id, user["id"], user["role"], decision == "accept")
        except LookupError as exc:
            raise HTTPException(status_code=404, detail="수정안을 찾을 수 없습니다") from exc
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail="이 결과물을 고칠 권한이 없습니다") from exc
        except edit_proposals.ProposalError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    # 결과물 → 코드 저장소 커밋(2026-11-24, P0-3 2단계 — `repo_commit.py`) — 미리보기(아무것도 쓰지 않음)와 커밋(점검 재실행 후
    # 통과 시). 누가(2026-11-28, 개발 신입 관점 Phase B-2): admin은 두 방식 모두. 그 할 일의 참가자(manager·member)는
    # **PR 방식만** — 새 브랜치에 커밋해 push하고 PR을 연다(main은 그대로). 예전엔 admin 전용이라 승인된 자기 코드도
    # admin에게 부탁해야 했다. 점검(결재 완료·깨끗한 작업 트리·명시 경로·비밀 파일·테스트 실패 거부)은 그대로.
    def _commit_access(deliverable_id: int, user: sqlite3.Row, mode: str | None) -> None:
        if user["role"] == Role.ADMIN.value:
            return
        row = conn.execute("SELECT task_id FROM deliverables WHERE id = ?", (deliverable_id,)).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="결과물을 찾을 수 없습니다")
        if user["role"] == Role.VIEWER.value or (
                deliverables.task_participant_relationship(conn, row["task_id"], user["id"]) is None
                and user["role"] != Role.MANAGER.value):
            raise HTTPException(status_code=403, detail="이 업무의 참가자만 저장소에 올릴 수 있습니다")
        if mode is not None and mode != "pr":
            raise HTTPException(status_code=403, detail="main에 바로 커밋은 admin만 할 수 있습니다 — 브랜치에 올려 PR을 만드세요")

    @app.post("/api/deliverables/{deliverable_id}/repo-commit/preview")
    def preview_deliverable_repo_commit(
        deliverable_id: int, payload: RepoCommitRequest, user: sqlite3.Row = Depends(get_current_user)
    ):
        from hair_platform import repo_commit

        _commit_access(deliverable_id, user, None)
        try:
            return repo_commit.plan(conn, deliverable_id, payload.repository)
        except repo_commit.CommitError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/deliverables/{deliverable_id}/repo-commit")
    def commit_deliverable_to_repository(
        deliverable_id: int, payload: RepoCommitRequest, user: sqlite3.Row = Depends(get_current_user)
    ):
        from hair_platform import repo_commit

        _commit_access(deliverable_id, user, payload.mode)
        try:
            return repo_commit.commit(conn, deliverable_id, payload.repository, user, payload.message, payload.mode)
        except repo_commit.CommitError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/deliverables/{deliverable_id}/repo-commits")
    def list_deliverable_repo_commits(
        deliverable_id: int, user: sqlite3.Row = Depends(get_current_user)
    ):
        from hair_platform import repo_commit

        _commit_access(deliverable_id, user, None)

        return repo_commit.history(conn, deliverable_id)

    # 결과물 → GitHub 이슈 쓰기(2027-01-01, 0.7.0 — `github_issues.py`). `repo_commit`과 같은 접근 권한 —
    # admin은 제한 없음, 그 할 일의 참가자(manager·member)는 결재를 마친 자기 결과물만.
    @app.post("/api/deliverables/{deliverable_id}/github-issue/preview")
    def preview_deliverable_github_issue(
        deliverable_id: int, payload: GithubIssueActionRequest, user: sqlite3.Row = Depends(get_current_user)
    ):
        from hair_platform import github_issues, repo_commit

        _commit_access(deliverable_id, user, "pr")
        try:
            return github_issues.plan(conn, deliverable_id, payload.repository)
        except (github_issues.IssueActionError, repo_commit.CommitError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/deliverables/{deliverable_id}/github-issue")
    def apply_deliverable_github_issue(
        deliverable_id: int, payload: GithubIssueActionRequest, user: sqlite3.Row = Depends(get_current_user)
    ):
        from hair_platform import github_issues, repo_commit

        _commit_access(deliverable_id, user, "pr")
        try:
            return github_issues.apply(conn, deliverable_id, payload.repository, user, payload.force)
        except (github_issues.IssueActionError, repo_commit.CommitError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/deliverables/{deliverable_id}/github-issue-actions")
    def list_deliverable_github_issue_actions(
        deliverable_id: int, user: sqlite3.Row = Depends(get_current_user)
    ):
        from hair_platform import github_issues

        _commit_access(deliverable_id, user, None)
        return github_issues.history(conn, deliverable_id)

    @app.get("/api/deliverables/{deliverable_id}/export.docx")
    def export_deliverable_docx(
        deliverable_id: int, user: sqlite3.Row = Depends(get_current_user)
    ):
        """결과물 Word 내보내기(2026-11-23, P1-7 — `exports.py`). 권한은 결과물 조회와 같다."""
        from fastapi.responses import Response

        from hair_platform import exports

        row = conn.execute("SELECT * FROM deliverables WHERE id = ?", (deliverable_id,)).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="결과물을 찾을 수 없습니다")
        if user["role"] not in ("admin", "manager") and (
            deliverables.task_view_relationship(conn, row["task_id"], user["id"]) is None
        ):
            raise HTTPException(status_code=403, detail="이 업무의 결과물을 볼 권한이 없습니다")
        if not exports.available():
            raise HTTPException(status_code=400, detail=exports.INSTALL_HINT)
        data = exports.to_docx(row["content"], row["content_type"], title=f"결과물 #{deliverable_id}")
        return Response(
            content=data,
            media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            headers={"Content-Disposition": f'attachment; filename="deliverable-{deliverable_id}.docx"'},
        )

    # Excel·PowerPoint 내보내기(2026-11-24, P1-7 — `exports.to_xlsx`/`to_pptx`). 권한은 Word와 같다.
    _EXPORTERS = {
        "xlsx": ("to_xlsx", "xlsx_available", "XLSX_INSTALL_HINT",
                 "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
        "pptx": ("to_pptx", "pptx_available", "PPTX_INSTALL_HINT",
                 "application/vnd.openxmlformats-officedocument.presentationml.presentation"),
        "zip": ("to_zip", "zip_available", "ZIP_INSTALL_HINT", "application/zip"),  # 코드 파일(2026-11-28)
    }

    @app.get("/api/deliverables/{deliverable_id}/export.{fmt}")
    def export_deliverable_office(
        deliverable_id: int, fmt: str, user: sqlite3.Row = Depends(get_current_user)
    ):
        from fastapi.responses import Response

        from hair_platform import exports

        if fmt not in _EXPORTERS:
            raise HTTPException(status_code=404, detail="지원하지 않는 형식입니다(docx·xlsx·pptx·zip)")
        row = _deliverable_viewable(deliverable_id, user)
        fn, check, hint, media = _EXPORTERS[fmt]
        if not getattr(exports, check)():
            raise HTTPException(status_code=400, detail=getattr(exports, hint))
        try:
            data = getattr(exports, fn)(row["content"], row["content_type"], title=f"결과물 #{deliverable_id}")
        except ValueError as exc:  # zip — 경로가 적힌 코드 블록이 없다
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return Response(
            content=data, media_type=media,
            headers={"Content-Disposition": f'attachment; filename="deliverable-{deliverable_id}.{fmt}"'},
        )

    @app.get("/api/deliverables/{deliverable_id}/evaluation-report")
    def deliverable_evaluation_report(deliverable_id: int, user: sqlite3.Row = Depends(get_current_user)):
        """결과물의 최신 평가에 딸린 Agent-Evaluator HTML 리포트(2026-11-25 — `evaluation_reports.py`). 권한은
        결과물 조회와 같다. 리포트에는 SDK가 만든 스크립트(차트 등)가 들어 있어 CSP `sandbox`로 격리된 출처에서
        열리게 한다 — 이 페이지의 스크립트는 HAIR 로그인 세션·API에 접근할 수 없다."""
        from fastapi.responses import Response

        from hair_platform import evaluation_reports

        _deliverable_viewable(deliverable_id, user)
        html = evaluation_reports.html_for_deliverable(conn, deliverable_id)
        if html is None:
            raise HTTPException(status_code=404, detail="이 결과물에는 평가 리포트가 없습니다(리포트 기능 도입 전 평가이거나 꺼져 있음)")
        return Response(
            content=html, media_type="text/html; charset=utf-8",
            headers={"Content-Security-Policy": "sandbox allow-scripts allow-popups", "X-Content-Type-Options": "nosniff",
                     "Cache-Control": "private, max-age=300"},
        )

    @app.get("/api/deliverables/{deliverable_id}/evaluation-summary")
    def deliverable_evaluation_summary(deliverable_id: int, user: sqlite3.Row = Depends(get_current_user)):
        """평가 리포트 요약(2026-12-09, 평가 개선 H12) — 판정·확인할 점(민감 정보 포함)·문제 구간을 표시한 미리보기를 결재
        화면 안에서 보여 줄 데이터와 HTML 조각. 권한은 결과물 조회와 같다. 조각은 평가 도구가 글을 이스케이프해 만들고 스크립트가
        없다."""
        from hair_platform import evaluation_reports

        _deliverable_viewable(deliverable_id, user)
        summary = evaluation_reports.summary_for_deliverable(conn, deliverable_id)
        if summary is None:
            raise HTTPException(status_code=404, detail="이 결과물에는 평가 요약이 없습니다(이 기능 도입 전 평가이거나 리포트가 꺼져 있음)")
        return summary

    @app.get("/api/deliverables/{deliverable_id}/decision-record")
    def deliverable_decision_record(deliverable_id: int, user: sqlite3.Row = Depends(get_current_user)):
        """결정 기록 단일 뷰(2026-12-15, 백서 Ch07 "6필드") — 위임된 목표·수행한 행동·근거·예외 플래그·
        책임 소유자·에스컬레이션 결과를 한 번에. 권한은 결과물 조회와 같다."""
        from hair_platform import run_outcomes

        from hair_platform import automated_decisions

        _deliverable_viewable(deliverable_id, user)
        # 자동화된 결정 여부·거부·설명 요구(2026-12-17, PPL-05)
        return {**run_outcomes.decision_record(conn, deliverable_id), "automated_decision": automated_decisions.for_deliverable(conn, deliverable_id)}

    @app.post("/api/deliverables/{deliverable_id}/objection", status_code=201)
    def file_decision_objection(deliverable_id: int, payload: dict = Body(...),  # noqa: B008
                                user: sqlite3.Row = Depends(get_current_user)):
        """자동화된 결정에 대한 거부·설명 요구(2026-12-17, 운영 표준 PPL-05) — 결과물을 볼 수 있는 누구나 넣는다."""
        from hair_platform import automated_decisions

        _deliverable_viewable(deliverable_id, user)
        try:
            return automated_decisions.file(conn, user["id"], deliverable_id, str(payload.get("kind") or ""), str(payload.get("reason") or ""))
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from None
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None

    @app.post("/api/deliverables/{deliverable_id}/submit")
    def submit_task_deliverable(
        deliverable_id: int, user: sqlite3.Row = Depends(get_current_user)
    ):
        """후속(라이브 시나리오 실행에서 발견한 갭 보완) — 사람이
        작성한 결과물을 명시적으로 검토 대상으로 제출한다. Agent
        산출물과 같은 결재 체인을 재사용한다."""
        try:
            result = deliverables.submit_deliverable(conn, deliverable_id, user["id"])
        except ValueError as exc:
            if str(exc) == "deliverable_not_found":
                raise HTTPException(
                    status_code=404, detail="결과물을 찾을 수 없습니다"
                ) from None
            if str(exc) == "not_human_deliverable":
                raise HTTPException(
                    status_code=400,
                    detail="에이전트 산출물은 생성 즉시 자동으로 제출됩니다",
                ) from None
            raise HTTPException(
                status_code=409, detail="이미 제출되었거나 처리된 결과물입니다"
            ) from None
        except PermissionError:
            raise HTTPException(
                status_code=403, detail="본인이 작성한 결과물만 제출할 수 있습니다"
            ) from None
        return result

    @app.get("/api/deliverables/{deliverable_id}/comments")
    def get_deliverable_comments(
        deliverable_id: int, user: sqlite3.Row = Depends(get_current_user)
    ):
        """2026-10-08, Phase 2 — 초대만 된 사람도 자신이
        초대된 댓글 스레드는 읽을 수 있어야 하므로
        `can_comment_on_task()`(쓰기 판정과 동일)로 열람 권한도 넓힌다."""
        d = conn.execute(
            "SELECT task_id FROM deliverables WHERE id = ?", (deliverable_id,)
        ).fetchone()
        if d is None:
            raise HTTPException(status_code=404, detail="결과물을 찾을 수 없습니다")
        if user["role"] not in ("admin", "manager") and not (
            deliverables.can_comment_on_task(conn, d["task_id"], user["id"])
            # 업무 요청을 낸 사람은 읽기만(2026-12-06 — `task_view_relationship`)
            or deliverables.task_view_relationship(conn, d["task_id"], user["id"]) is not None
        ):
            raise HTTPException(
                status_code=403,
                detail="이 업무의 협업 워크스페이스에 접근할 권한이 없습니다",
            )
        return deliverables.list_comments(conn, deliverable_id)

    @app.post("/api/deliverables/{deliverable_id}/comments", status_code=201)
    def create_deliverable_comment(
        deliverable_id: int,
        payload: DeliverableCommentCreate,
        background_tasks: BackgroundTasks,
        user: sqlite3.Row = Depends(get_current_user),
    ):
        """2026-10-08, Phase 3 — 댓글에 `@에이전트이름`이
        있고 그 Agent가 이 task에 초대돼 있으면,
        댓글 저장 직후 가볍게 그 Agent를 실행한다(결재·Gate 없음 —
        사용자 결정 a, 결과는 항상 댓글로만 남는다). 이미 다른 실행이
        진행 중이면(버튼이든 다른 멘션이든) 조용히 건너뛰고
        `triggered: false`로 알린다 — 댓글 자체는 멘션 트리거 성패와
        무관하게 항상 저장돼야 한다."""
        try:
            result = deliverables.create_comment(
                conn, deliverable_id, user["id"], payload.content, actor_role=user["role"]
            )
        except ValueError as exc:
            if str(exc) == "deliverable_not_found":
                raise HTTPException(
                    status_code=404, detail="결과물을 찾을 수 없습니다"
                ) from None
            raise HTTPException(
                status_code=400, detail="내용을 입력해야 합니다"
            ) from None
        except PermissionError:
            raise HTTPException(
                status_code=403,
                detail="이 업무의 협업 워크스페이스에 접근할 권한이 없습니다",
            ) from None

        triggered_jobs = []
        skipped_agent_ids = []
        for agent in result["mentioned_agents"]:
            try:
                job_id = deliverables.start_comment_triggered_execution(
                    conn,
                    result["task_id"],
                    result["id"],
                    agent["id"],
                    user["id"],
                    payload.content,
                )
            except LookupError:
                skipped_agent_ids.append(agent["id"])
                continue
            job_queue.enqueue(
                conn, "deliverable.comment_execution",
                job_id,
                deliverable_id,
                agent["id"],
                user["id"],
                payload.content,
                background_tasks=background_tasks,
            )
            triggered_jobs.append({"agent_id": agent["id"], "job_id": job_id})

        return {
            "id": result["id"],
            "triggered_jobs": triggered_jobs,
            "skipped_agent_ids": skipped_agent_ids,
        }

    @app.get("/deliverables/{deliverable_id}/view", response_class=HTMLResponse)
    def view_deliverable_page(
        deliverable_id: int, user: sqlite3.Row = Depends(get_current_user)
    ):
        """결과물 단독 뷰(사용자 요청, 2026-11-10, "claude의 artifact
        처럼 최종 결과물을 전체 웹으로 확인") — SPA 밖, 새 탭에서 열리는
        독립 페이지지만 로그인 세션은 그대로 필요하다(비인증 공개 URL이
        아님, `Depends(get_current_user)` 유지). RBAC은 단독 조회
        엔드포인트와 동일."""
        item = deliverables.get_deliverable(conn, deliverable_id)
        if item is None:
            raise HTTPException(status_code=404, detail="결과물을 찾을 수 없습니다")
        if user["role"] not in ("admin", "manager") and (
            deliverables.task_view_relationship(
                conn, item["task_id"], user["id"]
            )
            is None
        ):
            raise HTTPException(
                status_code=403,
                detail="이 업무의 협업 워크스페이스에 접근할 권한이 없습니다",
            )
        task = conn.execute(
            "SELECT role_name FROM tasks WHERE id = ?", (item["task_id"],)
        ).fetchone()
        return webui.render_deliverable_view_page(
            item, task["role_name"] if task is not None else None
        )
