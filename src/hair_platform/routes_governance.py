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

    # ------------------------------------------------ 책임·정지(2026-12-19, ACC-01·04)
    @app.post("/api/agent-pool/{agent_id}/halt-reason")
    def add_halt_reason_endpoint(agent_id: int, payload: dict = Body(...), user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER, Role.MEMBER))):
        """사유 없이 멈춘 긴급정지에 이유를 덧붙인다(ACC-04, 2026-12-19) — 멈춘 사람·책임자·관리자·매니저."""
        from hair_platform import agent_ownership

        try:
            return agent_ownership.add_halt_reason(conn, user, agent_id, str(payload.get("reason") or ""))
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/agent-owners/assign-unowned")
    def assign_unowned_agents_endpoint(payload: dict = Body(...), user: sqlite3.Row = Depends(require_role(Role.ADMIN))):
        """책임자를 정한 적이 없는 에이전트 모두의 책임자를 한 번에 정한다(ACC-01, 2026-12-19)."""
        from hair_platform import agent_ownership

        owner = payload.get("owner_user_id")
        if isinstance(owner, bool) or not isinstance(owner, int):
            raise HTTPException(status_code=400, detail="책임자를 번호로 보내세요")
        try:
            return agent_ownership.assign_owner_to_unowned(conn, user["id"], owner)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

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

    @app.get("/api/agent-pool/{agent_id}/overview")
    def agent_overview(agent_id: int, user: sqlite3.Row = lead):
        """에이전트 한 건 개요(2026-12-18, 화면 중복 점검) — 책임자·자율·비용·품질·위험이 AI 에이전트 관리·소속·책임자·AI 자산
        인벤토리·월간 포트폴리오에 흩어져 있었다. 월간 포트폴리오와 같은 계산(최근 30일)으로 한 에이전트만 모은다."""
        from hair_platform import agent_evaluation, agent_ownership, diagnostics, operating_review

        rows = operating_review.portfolio(conn, 30, agent_id)["agents"]
        if not rows:
            raise HTTPException(status_code=404, detail="에이전트를 찾을 수 없습니다")
        a = conn.execute("SELECT a.risk_tier, a.org_unit_id, a.fallback_user_id, (SELECT name FROM org_units WHERE id = a.org_unit_id) AS org_unit, "
                         "(SELECT username FROM users WHERE id = a.fallback_user_id) AS fallback FROM agent_pool a WHERE a.id = ?",
                         (agent_id,)).fetchone()
        try:
            quality = agent_evaluation.aggregate_agent_score(conn, agent_id)
        except Exception as exc:  # noqa: BLE001 — 개요는 품질 계산이 실패해도 나머지를 보인다
            diagnostics.swallowed("routes_governance.agent_overview.quality", exc)
            quality = None
        return {**rows[0], "risk_tier": a["risk_tier"], "org_unit": a["org_unit"], "fallback": a["fallback"],
                "probation": agent_ownership.probation(conn, agent_id), "quality": quality}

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
