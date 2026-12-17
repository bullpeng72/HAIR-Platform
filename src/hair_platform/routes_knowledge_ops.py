"""지식 운영 표준 라우트(2026-12-17 — 운영 표준 KNW-01·04·06·07). `routes_conversations.register()`가 1000줄을 넘지 않게 분리."""

from __future__ import annotations

import sqlite3

from fastapi import Body, Depends, FastAPI, HTTPException

from hair_platform.auth import Role, require_role


def register(app: FastAPI, conn: sqlite3.Connection) -> None:
    @app.put("/api/documents/{document_id}/source")
    def set_document_source_endpoint(document_id: int, payload: dict = Body(...),  # noqa: B008
                                     user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER))):
        """원문 출처(2026-12-17, 운영 표준 KNW-01) — URL·문서 번호·담당 부서."""
        from hair_platform import knowledge_freshness

        try:
            return knowledge_freshness.set_source(conn, user["id"], document_id, str(payload.get("source_ref") or ""))
        except LookupError:
            raise HTTPException(status_code=404, detail="document_not_found") from None

    @app.get("/api/knowledge-metrics")
    def get_knowledge_metrics(user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER))):
        """지식 네 지표(2026-12-17, 운영 표준 KNW-04) — 반복률·인용 정확도·만료 지식 비율·인수인계 리드타임."""
        from hair_platform import knowledge_freshness

        return knowledge_freshness.metrics(conn)

    @app.get("/api/knowledge-retention")
    def get_knowledge_retention(user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER))):
        """지식 티어별 보존기한(2026-12-17, 운영 표준 KNW-06)과 기한이 지난 문서."""
        from hair_platform import knowledge_freshness

        return {**knowledge_freshness.retention_policy(conn), "due": knowledge_freshness.retention_due(conn)}

    @app.put("/api/knowledge-retention")
    def put_knowledge_retention(payload: dict = Body(...), user: sqlite3.Row = Depends(require_role(Role.ADMIN))):  # noqa: B008
        from hair_platform import knowledge_freshness

        try:
            return knowledge_freshness.set_retention_policy(conn, user["id"], payload.get("days") or {},
                                                            str(payload.get("jurisdiction_note") or ""), payload.get("leaver_policy"))
        except (ValueError, TypeError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None
