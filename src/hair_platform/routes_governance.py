"""경영 화면·거버넌스 라우트(2026-12-17, 운영 표준 Stage D — `operating_review`·`governance`)."""

from __future__ import annotations

import sqlite3

from fastapi import Body, Depends, FastAPI, HTTPException

from hair_platform.auth import Role, require_role


def _http(exc: Exception) -> HTTPException:
    if isinstance(exc, LookupError):
        return HTTPException(status_code=404, detail=str(exc))
    if isinstance(exc, PermissionError):
        return HTTPException(status_code=403, detail=str(exc))
    return HTTPException(status_code=400, detail=str(exc))


def register(app: FastAPI, conn: sqlite3.Connection) -> None:
    lead = Depends(require_role(Role.ADMIN, Role.MANAGER))
    admin = Depends(require_role(Role.ADMIN))

    # ------------------------------------------------ 경영 화면(모으기만)
    @app.get("/api/operating-review/stage-gate")
    def stage_gate(user: sqlite3.Row = lead):
        """단계 전환 다섯 지표(GOV-03)."""
        from hair_platform import operating_review

        return operating_review.stage_gate_metrics(conn)

    @app.get("/api/operating-review/supervision")
    def supervision(user: sqlite3.Row = lead):
        """감독자별 감독 부하(PPL-08)."""
        from hair_platform import operating_review

        return operating_review.supervision_load(conn)

    @app.get("/api/operating-review/six-axes")
    def six_axes(user: sqlite3.Row = lead):
        """6개 축 + 목표별 사업 성과(GOV-02·EVD-08)."""
        from hair_platform import operating_review

        return operating_review.six_axes(conn)

    @app.get("/api/operating-review/portfolio")
    def portfolio(user: sqlite3.Row = lead):
        """월간 포트폴리오 리뷰(GOV-01)."""
        from hair_platform import operating_review

        return operating_review.portfolio(conn)

    @app.put("/api/operating-review/portfolio/{agent_id}")
    def portfolio_decision(agent_id: int, payload: dict = Body(...), user: sqlite3.Row = lead):  # noqa: B008
        from hair_platform import operating_review

        try:
            return operating_review.record_decision(conn, user["id"], agent_id, str(payload.get("decision") or ""))
        except (LookupError, ValueError) as exc:
            raise _http(exc) from None

    # ------------------------------------------------ 결정권 매트릭스·겸임(ACC-05·06)
    @app.get("/api/decision-rights")
    def get_decision_rights(user: sqlite3.Row = lead):
        from hair_platform import governance

        return governance.matrix(conn)

    @app.put("/api/decision-rights")
    def put_decision_rights(payload: dict = Body(...), user: sqlite3.Row = admin):  # noqa: B008
        from hair_platform import governance

        try:
            return governance.set_cell(conn, user["id"], str(payload.get("decision") or ""), str(payload.get("cell") or ""),
                                       list(payload.get("user_ids") or []))
        except ValueError as exc:
            raise _http(exc) from None

    @app.post("/api/decision-rights/concurrent/{holder_id}/confirm")
    def confirm_concurrent(holder_id: int, payload: dict = Body(...), user: sqlite3.Row = lead):  # noqa: B008
        from hair_platform import governance

        try:
            return governance.confirm_concurrent(conn, user["id"], holder_id, str(payload.get("note") or ""))
        except (PermissionError, ValueError) as exc:
            raise _http(exc) from None

    # ------------------------------------------------ 금지선(GOV-04)
    @app.get("/api/red-lines")
    def get_red_lines(user: sqlite3.Row = lead):
        from hair_platform import governance

        return governance.red_lines(conn)

    @app.post("/api/red-lines")
    def add_red_line(payload: dict = Body(...), user: sqlite3.Row = admin):  # noqa: B008
        from hair_platform import governance

        try:
            return governance.add_red_line(conn, user["id"], str(payload.get("kind") or ""), int(payload.get("ref_id") or 0),
                                           str(payload.get("note") or ""))
        except (LookupError, ValueError, TypeError) as exc:
            raise _http(exc) from None

    @app.post("/api/red-lines/{kind}/{ref_id}/remove")
    def remove_red_line(kind: str, ref_id: int, payload: dict = Body(...), user: sqlite3.Row = admin):  # noqa: B008
        from hair_platform import governance

        try:
            return governance.remove_red_line(conn, user["id"], kind, ref_id, str(payload.get("reason") or ""))
        except (LookupError, ValueError) as exc:
            raise _http(exc) from None

    # ------------------------------------------------ 도구 출처(SEC-04)·벤더 계약(GOV-05)
    @app.get("/api/tool-provenance")
    def get_tool_provenance(user: sqlite3.Row = lead):
        from hair_platform import governance

        return governance.tool_provenance(conn)

    @app.put("/api/tool-pool/{tool_id}/provenance")
    def put_tool_provenance(tool_id: int, payload: dict = Body(...), user: sqlite3.Row = admin):  # noqa: B008
        from hair_platform import governance

        try:
            return governance.review_tool(conn, user["id"], tool_id, str(payload.get("source_ref") or ""), str(payload.get("note") or ""))
        except (LookupError, ValueError) as exc:
            raise _http(exc) from None

    # ------------------------------------------------ 조직이 확인할 몫(SEC-07, PPL-02·03·10, GOV-05)
    @app.get("/api/org-checks")
    def get_org_checks(user: sqlite3.Row = lead):
        from hair_platform import governance

        return governance.org_checks(conn)

    @app.put("/api/org-checks/{key}")
    def put_org_check(key: str, payload: dict = Body(...), user: sqlite3.Row = admin):  # noqa: B008
        from hair_platform import governance

        try:
            return governance.check_org_item(conn, user["id"], key, str(payload.get("status") or ""), str(payload.get("note") or ""))
        except ValueError as exc:
            raise _http(exc) from None

    @app.get("/api/vendor-contracts")
    def get_vendor_contracts(user: sqlite3.Row = lead):
        from hair_platform import governance

        return governance.vendors(conn)

    @app.put("/api/vendor-contracts/{provider}")
    def put_vendor_contract(provider: str, payload: dict = Body(...), user: sqlite3.Row = admin):  # noqa: B008
        from hair_platform import governance

        try:
            return governance.set_vendor(conn, user["id"], provider, list(payload.get("checked") or []),
                                         list(payload.get("non_negotiable") or []), str(payload.get("note") or ""))
        except ValueError as exc:
            raise _http(exc) from None
