"""문서·지식 조각·지식 등록 결재·조직 관계 그래프·온톨로지 API — `routes_conversations.register()`에서 분리
(2026-12-22, `test_phase234_route_split.test_route_register_functions_stay_small` — 온톨로지 확인 기능 추가로
1000줄을 넘겨 나눴다). 본문은 옮기기 전 그대로다(경로·권한·응답·등록 순서 동일). 새 라우트도 이 모듈에 둔다."""

from __future__ import annotations

import sqlite3

from starlette.concurrency import run_in_threadpool

from fastapi import (
    BackgroundTasks,
    Body,
    Depends,
    FastAPI,
    File,
    HTTPException,
    UploadFile,
)

from hair_platform import job_queue  # 백그라운드 작업 큐(2026-11-26, P1-6 2단계)
from hair_platform import (
    conversations,
    documents,
    graphquery,
    knowledge_access,
    knowledge_submissions,
    ontology,
    vectorstore,
)
from hair_platform.auth import (
    Role,
    get_current_user,
    require_role,
)
from hair_platform.models import (
    KnowledgeSubmissionCreate,
    ManualKnowledgeTextCreate,
)
from hair_platform.routes_common import (
    _knowledge_submission_http_error,
    _reject_if_too_large,
)


def register(app: FastAPI, conn: sqlite3.Connection) -> None:
    """문서·지식·그래프·온톨로지 API 라우트를 `app`에 등록한다(`create_app()`이 부른다)."""

    @app.post("/api/documents", status_code=201)
    async def upload_document(
        file: UploadFile,
        background_tasks: BackgroundTasks,
        user: sqlite3.Row = Depends(require_role(Role.ADMIN)),
    ):
        raw_bytes = await file.read()
        _reject_if_too_large(file.filename or "", raw_bytes)

        try:
            # 스레드에서 — async 라우트 안에서 직접 부르면 임베딩 호출이 끝날 때까지 이벤트 루프가 멈춘다(2026-12-20).
            return await run_in_threadpool(
                documents.ingest_document,
                conn, user["id"], file.filename or "업로드 파일", raw_bytes,
                background_tasks=background_tasks,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/conversations/{conversation_id}/attachments", status_code=201)
    async def upload_conversation_attachment(
        conversation_id: int,
        file: UploadFile,
        user: sqlite3.Row = Depends(get_current_user),
    ):
        """대화의 참가자만(역할 무관) 올릴 수 있다. VectorDB/문서 저장소를
        전혀 거치지 않고 추출한 텍스트를 그대로 대화 메시지로 남긴다 —
        `conversations.create_attachment_message()` 참고(휘발성 설계)."""
        if not conversations.is_participant(conn, conversation_id, user["id"]):
            raise HTTPException(
                status_code=403, detail="이 대화의 참가자만 파일을 올릴 수 있습니다"
            )
        raw_bytes = await file.read()
        _reject_if_too_large(file.filename or "", raw_bytes)

        filename = file.filename or "첨부 파일"
        try:
            text = documents.extract_text(filename, raw_bytes)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        try:
            message_id = conversations.create_attachment_message(
                conn, conversation_id, user["id"], filename, text, raw_bytes=raw_bytes
            )
        except ValueError as exc:
            raise HTTPException(
                status_code=404, detail="대화를 찾을 수 없습니다"
            ) from exc
        except PermissionError as exc:
            raise HTTPException(
                status_code=403, detail="이 대화의 참가자만 파일을 올릴 수 있습니다"
            ) from exc

        return {
            "conversation_message_id": message_id,
            "filename": filename,
            "char_count": len(text),
        }

    # 폴더 첨부(2026-11-30) — 안의 코드·글·문서만 한 묶음으로(비밀 파일·node_modules 등 건너뜀)
    @app.post("/api/conversations/{conversation_id}/attachments/folder", status_code=201)
    async def upload_conversation_folder(conversation_id: int, files: list[UploadFile] = File(...),
                                         user: sqlite3.Row = Depends(get_current_user)):
        from hair_platform.routes_common import read_folder_upload

        if not conversations.is_participant(conn, conversation_id, user["id"]):
            raise HTTPException(status_code=403, detail="이 대화의 참가자만 파일을 올릴 수 있습니다")
        label, text = await read_folder_upload(files)
        try:
            message_id = conversations.create_attachment_message(conn, conversation_id, user["id"], label, text)
        except ValueError as exc:
            raise HTTPException(status_code=404, detail="대화를 찾을 수 없습니다") from exc
        return {"conversation_message_id": message_id, "filename": label, "char_count": len(text)}

    @app.get("/api/documents")
    def list_documents_endpoint(
        user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER)),
    ):
        return documents.list_documents(conn)

    @app.post("/api/documents/{document_id}/review")
    def review_document_endpoint(document_id: int, user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER))):
        """지식 문서 검토함(2026-12-01, AI Native Phase O) — 내용이 지금도 맞음을 확인, 다음 검토 기한이 새로 시작된다."""
        from hair_platform import knowledge_freshness

        try:
            return knowledge_freshness.mark_reviewed(conn, user["id"], document_id)
        except LookupError:
            raise HTTPException(status_code=404, detail="document_not_found") from None

    @app.put("/api/documents/{document_id}/review-cycle")
    def review_cycle_endpoint(document_id: int, payload: dict = Body(...),  # noqa: B008
                              user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER))):
        """검토 주기(0·30·90·180·365일)와 책임자(admin·manager 계정)."""
        from hair_platform import knowledge_freshness

        try:
            owner = payload.get("owner_id")
            return knowledge_freshness.set_cycle(conn, user["id"], document_id, int(payload.get("days", -1)),
                                                 int(owner) if owner else None)
        except LookupError:
            raise HTTPException(status_code=404, detail="document_not_found") from None
        except (ValueError, TypeError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None

    @app.post("/api/documents/{document_id}/promote-tier")
    def promote_document_tier_endpoint(
        document_id: int, payload: dict | None = Body(None), user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER))
    ):
        """지식 3단 티어 승급(1.3, 2026-12-16) — 단기→중기는 바로, 중기→장기는 두 번째(다른 사람) 확인이 와야 승급된다.
        확인할 admin·manager가 본인뿐이면 `payload.reason`을 받아 1인·2인 조직 재확인 예외로 대신한다(2026-12-28)."""
        from hair_platform import knowledge_freshness

        row = conn.execute("SELECT tier FROM documents WHERE id = ?", (document_id,)).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="document_not_found")
        try:
            if row["tier"] == "short":
                return knowledge_freshness.promote_to_medium(conn, user["id"], document_id)
            reason = str((payload or {}).get("reason") or "")
            return knowledge_freshness.confirm_long_tier(conn, user["id"], document_id, reason)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None

    @app.patch("/api/documents/{document_id}/visibility")
    def set_document_visibility_endpoint(
        document_id: int,
        payload: dict = Body(...),
        user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER)),
    ):
        """문서 공개 범위(2026-11-25, P1-5) — all·manager·admin·team:<팀 id>. manager는 자기가 못 보게 되는
        "admin만"으로 바꾸거나 이미 "admin만"인 문서를 바꾸지 못한다(admin 전용 자료 보호)."""
        visibility = str(payload.get("visibility") or "")
        if user["role"] != Role.ADMIN.value:
            current = conn.execute("SELECT visibility FROM documents WHERE id = ?", (document_id,)).fetchone()
            if visibility == "admin" or (current is not None and current[0] == "admin"):
                raise HTTPException(status_code=403, detail="'admin만' 공개 범위는 admin만 정하거나 바꿀 수 있습니다")
        try:
            return knowledge_access.set_visibility(conn, user["id"], document_id, visibility)
        except ValueError as exc:
            status = 404 if "찾을 수 없습니다" in str(exc) else 400
            raise HTTPException(status_code=status, detail=str(exc)) from exc

    @app.delete("/api/documents/{document_id}")
    def delete_document_endpoint(
        document_id: int,
        user: sqlite3.Row = Depends(require_role(Role.ADMIN)),
    ):
        try:
            documents.delete_document(conn, user["id"], document_id)
        except ValueError as exc:
            raise HTTPException(
                status_code=404, detail="문서를 찾을 수 없습니다"
            ) from exc
        return {"id": document_id, "deleted": True}

    @app.post("/api/documents/text", status_code=201)
    def upload_document_text(
        payload: ManualKnowledgeTextCreate,
        background_tasks: BackgroundTasks,
        user: sqlite3.Row = Depends(require_role(Role.ADMIN)),
    ):
        """파일 없이 텍스트를 바로 붙여넣어 색인한다(`지식 자료실`의
        업로드와 같은 색인기, 추출 단계만 없음)."""
        try:
            return documents.ingest_text(
                conn, user["id"], payload.text, payload.label, background_tasks=background_tasks
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/knowledge-chunks")
    def list_knowledge_chunks_endpoint(
        limit: int = 50,
        offset: int = 0,
        user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER)),
    ):
        return vectorstore.list_chunks(conn, limit, offset)

    @app.get("/api/knowledge-chunks/stats")
    def get_knowledge_chunks_stats(
        user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER)),
    ):
        return vectorstore.stats(conn)

    @app.delete("/api/knowledge-chunks/{chunk_id}")
    def delete_knowledge_chunk_endpoint(
        chunk_id: int,
        user: sqlite3.Row = Depends(require_role(Role.ADMIN)),
    ):
        try:
            vectorstore.delete_chunk(conn, user["id"], chunk_id)
        except ValueError as exc:
            raise HTTPException(
                status_code=404, detail="조각을 찾을 수 없습니다"
            ) from exc
        return {"id": chunk_id, "deleted": True}

    @app.post("/api/knowledge-submissions", status_code=201)
    def create_knowledge_submission(
        payload: KnowledgeSubmissionCreate,
        background_tasks: BackgroundTasks,
        user: sqlite3.Row = Depends(get_current_user),
    ):
        try:
            result = knowledge_submissions.submit(
                conn,
                user["id"],
                user["role"],
                payload.source_type,
                payload.source_id,
                title=payload.title,
                note=payload.note,
                allow_code=payload.allow_code,
                contains_personal_traits=payload.contains_personal_traits,
            )
        except (ValueError, PermissionError) as exc:
            raise _knowledge_submission_http_error(exc) from None
        if result.pop("needs_registration"):
            # admin 본인 제출 — 결재 없이 바로 색인(경로 A와 같은 권한).
            job_queue.enqueue(
                conn, "knowledge.register_submission",
                result["id"],
                background_tasks=background_tasks,
            )
        return result

    @app.get("/api/knowledge-submissions")
    def list_knowledge_submissions(
        status: str | None = None,
        source_type: str | None = None,
        source_id: int | None = None,
        user: sqlite3.Row = Depends(get_current_user),
    ):
        return knowledge_submissions.list_submissions(
            conn, user["id"], user["role"], status, source_type, source_id
        )

    @app.post("/api/knowledge-submissions/preview")
    def preview_knowledge_submission(
        payload: KnowledgeSubmissionCreate,
        user: sqlite3.Row = Depends(get_current_user),
    ):
        """제출 모달 — 저장 없이 등록될 텍스트(전처리 결과)를 미리 보여준다."""
        try:
            return knowledge_submissions.preview(
                conn,
                user["id"],
                user["role"],
                payload.source_type,
                payload.source_id,
                allow_code=payload.allow_code,
            )
        except (ValueError, PermissionError) as exc:
            raise _knowledge_submission_http_error(exc) from None

    # `/{submission_id}`보다 먼저 선언해야 "status"가 정수 경로로 잡히지 않는다.
    @app.get("/api/knowledge-submissions/status")
    def knowledge_submission_status(
        source_type: str,
        ids: str = "",
        user: sqlite3.Row = Depends(get_current_user),
    ):
        """배지용 — `ids`는 쉼표 구분 원본 id 목록. `{원본id: 최신 상태}`."""
        try:
            id_list = [int(x) for x in ids.split(",") if x.strip()]
        except ValueError:
            raise HTTPException(status_code=400, detail="ids는 쉼표로 구분한 정수여야 합니다") from None
        return knowledge_submissions.status_map(
            conn, user["id"], user["role"], source_type, id_list
        )

    @app.get("/api/knowledge-submissions/{submission_id}")
    def get_knowledge_submission(
        submission_id: int,
        user: sqlite3.Row = Depends(get_current_user),
    ):
        try:
            row = knowledge_submissions.get_submission(conn, submission_id)
        except ValueError as exc:
            raise _knowledge_submission_http_error(exc) from None
        if user["role"] != Role.ADMIN.value and row["submitted_by"] != user["id"]:
            raise HTTPException(status_code=404, detail="지식 등록 요청을 찾을 수 없습니다")
        return row

    @app.post("/api/knowledge-submissions/{submission_id}/withdraw")
    def withdraw_knowledge_submission(
        submission_id: int,
        user: sqlite3.Row = Depends(get_current_user),
    ):
        try:
            return knowledge_submissions.withdraw(conn, submission_id, user["id"])
        except (ValueError, PermissionError) as exc:
            raise _knowledge_submission_http_error(exc) from None

    @app.post("/api/knowledge-submissions/{submission_id}/retry")
    def retry_knowledge_submission(
        submission_id: int,
        background_tasks: BackgroundTasks,
        user: sqlite3.Row = Depends(require_role(Role.ADMIN)),
    ):
        """임베딩 실패(`failed`)한 승인 건을 다시 색인한다(admin 전용 —
        이미 결재를 통과한 건이므로 결재를 다시 거치지 않는다)."""
        try:
            row = knowledge_submissions.get_submission(conn, submission_id)
        except ValueError as exc:
            raise _knowledge_submission_http_error(exc) from None
        if row["status"] != "failed":
            raise HTTPException(status_code=409, detail="실패한 요청만 재시도할 수 있습니다")
        conn.execute(
            "UPDATE knowledge_submissions SET status = 'registering', error = NULL "
            "WHERE id = ?",
            (submission_id,),
        )
        conn.commit()
        job_queue.enqueue(
            conn, "knowledge.register_submission",
            submission_id,
            background_tasks=background_tasks,
        )
        return {**row, "status": "registering", "error": None}

    @app.get("/api/graph/relationships")
    def list_graph_relationships(
        limit: int = 100,
        user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER)),
    ):
        """GraphDB는 별도 저장소가 없어(`graphquery.py` 참고) 조회만
        제공한다 — 관계 자체를 바꾸려면 "사람 인력 관리"에서 상사를
        지정하거나 배정을 승인/반려해야 한다."""
        return graphquery.org_chart_summary(conn, limit=max(1, min(limit, 200)))

    @app.get("/api/graph/stats")
    def get_graph_stats(
        user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER)),
    ):
        return graphquery.stats(conn)

    @app.get("/api/ontology/status")
    def get_ontology_status(
        user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER)),
    ):
        """"온톨로지 확인"(2026-12-21, 사용자 요청) 카드의 상태 줄 — 설치 여부·개념/관계/문서 수.
        LLM 호출 없음(SPARQL COUNT만)."""
        return ontology.stats(conn)

    @app.get("/api/ontology/search")
    def search_ontology_concepts(
        q: str,
        user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER)),
    ):
        """개념 이름으로 찾기 — 나온 문서 파일명과 관련 개념(1단계)까지 붙여 돌려준다."""
        results = ontology.search_concepts(conn, q)
        doc_ids = {doc_id for r in results for doc_id in r["document_ids"]}
        filenames: dict[int, str] = {}
        if doc_ids:
            placeholders = ",".join("?" * len(doc_ids))
            rows = conn.execute(
                f"SELECT id, filename FROM documents WHERE id IN ({placeholders})", list(doc_ids)
            ).fetchall()
            filenames = {row["id"]: row["filename"] for row in rows}
        return [
            {
                "name": r["name"],
                "type": r["type"],
                "documents": [filenames.get(d, f"#{d}") for d in r["document_ids"]],
                "related": ontology.related_concepts(conn, r["name"]),
                "snippet": r.get("snippet"),
            }
            for r in results
        ]

    @app.get("/api/ontology/graph")
    def get_ontology_graph(
        user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER)),
    ):
        """전체 개념·관계 그래프(2026-12-29, "찾기 방법 이외의 시각화" 제안 1번) — 이름을 몰라도 전체 구조를
        한 번에 본다. LLM 호출 없음(SPARQL만)."""
        return ontology.full_graph(conn)

    @app.get("/api/ontology/distribution")
    def get_ontology_distribution(
        user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER)),
    ):
        """타입별 개념 수·predicate별 관계 수(2026-12-29, "찾기 방법 이외의 시각화" 제안 2번). LLM 호출 없음."""
        return ontology.distribution(conn)
