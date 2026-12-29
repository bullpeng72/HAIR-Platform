"""AI 에이전트 거버넌스 API — 책임자·자율 등급, 포스트모템·사고 대응, 리스크 등급·긴급정지·대체 담당자,
보안 레드팀·법적 증거 패키지, 도구·MCP 변경 요청 승인과 되돌리기. (2026-12-29 `routes_agents`에서 분리 —
register() 1000줄 상한 초과, 본문은 옮기기 전 그대로.)"""


from __future__ import annotations

import json
import sqlite3

from fastapi import (
    BackgroundTasks,
    Body,
    Depends,
    FastAPI,
    HTTPException,
)

from hair_platform.auth import (
    Role,
    get_current_user,
    require_role,
)


def register(app: FastAPI, conn: sqlite3.Connection) -> None:
    """AI 에이전트 거버넌스 API — 책임자·자율 등급, 포스트모템·사고 대응, 리스크 등급·긴급정지·대체 담당자,
    보안 레드팀·법적 증거 패키지, 도구·MCP 변경 요청 승인과 되돌리기."""

    @app.put("/api/agent-pool/{agent_id}/ownership")
    def set_agent_ownership(agent_id: int, payload: dict = Body(...), user: sqlite3.Row = Depends(require_role(Role.ADMIN))):
        """책임자와 소속 부서 — 책임자가 null이면 '검토 후 사용'까지만, 부서가 null이면 전사 공용."""
        from hair_platform import agent_ownership

        ids = [payload.get("owner_user_id"), payload.get("org_unit_id")]
        if any(v is not None and (isinstance(v, bool) or not isinstance(v, int)) for v in ids):
            raise HTTPException(status_code=400, detail="책임자와 부서는 번호로 보내세요")
        try:
            return agent_ownership.set_ownership(conn, user["id"], agent_id, ids[0], ids[1])
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/agent-pool/{agent_id}/autonomy")
    def get_agent_autonomy(agent_id: int, user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER))):
        from hair_platform import agent_ownership

        try:
            return agent_ownership.evidence(conn, agent_id)
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.put("/api/agent-pool/{agent_id}/autonomy")
    def set_agent_autonomy(agent_id: int, payload: dict = Body(...), user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER, Role.MEMBER))):
        """자율 등급 — 올리기는 관리자, 내리기는 매니저·책임자도."""
        from hair_platform import agent_ownership

        try:
            return agent_ownership.set_level(conn, user, agent_id, str(payload.get("level") or ""), str(payload.get("reason") or ""))
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/agent-pool/{agent_id}/confirm-level")
    def confirm_agent_level_endpoint(agent_id: int, user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER, Role.MEMBER))):
        """고위험 에이전트 등급 상향 — 책임자 확인(5.2, 2026-12-16)."""
        from hair_platform import agent_ownership

        try:
            return agent_ownership.confirm_pending_level(conn, user, agent_id)
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/agent-pool/{agent_id}/cross-check")
    def cross_check_agent_action_endpoint(agent_id: int, payload: dict = Body(...), user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER))):
        """이중 확인 체계(3.2, 2026-12-16) — 킬스위치·재인증 강등을 발동한 사람과 다른 사람이 24시간 안에 재확인."""
        from hair_platform import agent_ownership

        try:
            return agent_ownership.cross_check(conn, user, agent_id, str(payload.get("action") or ""))
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/agent-pool/{agent_id}/postmortems")
    def list_postmortems_endpoint(agent_id: int, user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER))):
        """사고 대응 프로세스(3.5, 2026-12-16) — 이 에이전트의 킬스위치 포스트모템 기록."""
        from hair_platform import incident_postmortem

        return {"pitfalls": incident_postmortem.PITFALLS, "postmortems": incident_postmortem.list_for_agent(conn, agent_id)}

    @app.post("/api/agent-pool/{agent_id}/postmortems")
    def create_postmortem_endpoint(agent_id: int, payload: dict = Body(...), user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER))):
        from hair_platform import incident_postmortem

        try:
            return incident_postmortem.create_postmortem(
                conn, user, agent_id, str(payload.get("category") or ""),
                str(payload.get("summary") or ""), str(payload.get("prevention") or ""))
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/agent-pool/{agent_id}/decisions")
    def agent_decision_records(agent_id: int, user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER))):
        """에이전트에 대한 결정 기록(EVD-01, 2026-12-17) — 등급 변경·정지·해제·수습 종료·퇴역·재인증."""
        from hair_platform import run_outcomes

        if conn.execute("SELECT 1 FROM agent_pool WHERE id = ?", (agent_id,)).fetchone() is None:
            raise HTTPException(status_code=404, detail="에이전트를 찾을 수 없습니다")
        return {"decisions": run_outcomes.agent_decisions(conn, agent_id)}

    # 사고 대응 다섯 단계(2026-12-17, 운영 표준 LCY-10) — 킬스위치 발동 한 건이 사고 한 건이다.
    @app.get("/api/incidents/{halt_audit_id}")
    def get_incident(halt_audit_id: int, user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER, Role.MEMBER))):
        from hair_platform import incident_postmortem

        try:
            p = incident_postmortem.progress(conn, halt_audit_id)
        except LookupError as exc:
            raise HTTPException(status_code=404, detail="사고 기록을 찾을 수 없습니다") from exc
        if user["role"] == "member" and user["id"] not in {s["owner_user_id"] for s in p["steps"]}:
            raise HTTPException(status_code=403, detail="이 사고의 대응 담당자가 아닙니다")
        return p

    @app.post("/api/incidents/{halt_audit_id}/steps/{step}")
    def complete_incident_step(halt_audit_id: int, step: str, payload: dict = Body(...),
                               user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER, Role.MEMBER))):
        from hair_platform import incident_postmortem

        try:
            return incident_postmortem.complete_step(conn, user, halt_audit_id, step, str(payload.get("note") or ""))
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except LookupError as exc:
            raise HTTPException(status_code=404, detail="사고 기록을 찾을 수 없습니다") from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.put("/api/incident-roles")
    def set_incident_roles(payload: dict = Body(...), user: sqlite3.Row = Depends(require_role(Role.ADMIN))):
        """사고 대응 역할표 — 단계별 담당자를 사고 전에 정해 둔다(LCY-10)."""
        from hair_platform import incident_postmortem

        try:
            return incident_postmortem.set_roles(conn, user, {k: (int(v) if v not in (None, "") else None) for k, v in payload.items()})
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except (TypeError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.put("/api/agent-pool/{agent_id}/risk-tier")
    def set_agent_risk_tier_endpoint(agent_id: int, payload: dict = Body(...), user: sqlite3.Row = Depends(require_role(Role.ADMIN))):
        """중앙 인벤토리의 리스크 등급(1.1, 2026-12-16) — admin만 매긴다."""
        from hair_platform import audit

        tier = str(payload.get("risk_tier") or "")
        if tier not in ("high", "low"):
            raise HTTPException(status_code=400, detail="risk_tier는 high/low만 가능합니다")
        row = conn.execute("SELECT id, risk_tier FROM agent_pool WHERE id = ?", (agent_id,)).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="agent_not_found")
        from hair_platform import governance

        if tier != "high" and governance.is_locked(conn, "agent", agent_id):  # 금지선(GOV-04, 2026-12-17)
            raise HTTPException(status_code=400, detail="red_line_locked")
        conn.execute("UPDATE agent_pool SET risk_tier = ? WHERE id = ?", (tier, agent_id))
        audit.record(conn, user["id"], "agent_risk_tier_changed", "agent_pool", agent_id, before={"risk_tier": row["risk_tier"]}, after={"risk_tier": tier})
        conn.commit()
        return {"id": agent_id, "risk_tier": tier}

    @app.post("/api/agent-pool/{agent_id}/halt")
    def halt_agent_endpoint(agent_id: int, payload: dict = Body(...), user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER, Role.MEMBER))):
        """긴급정지(킬스위치, 2026-12-15) — 적용되는 즉시 이 에이전트의 모든 실행 경로(대화·업무 실행·팀·파이프라인)가
        막힌다. 열람자를 뺀 구성원 누구나 할 수 있고 사유는 선택이다(ACC-04, 2026-12-19)."""
        from hair_platform import agent_ownership

        try:
            return agent_ownership.halt(conn, user, agent_id, str(payload.get("reason") or ""))
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.put("/api/agent-pool/{agent_id}/fallback")
    def set_agent_fallback(agent_id: int, payload: dict = Body(...), user: sqlite3.Row = Depends(get_current_user)):
        """대체 담당자(LCY-09, 2026-12-17) — 멈추면 이 에이전트의 일을 넘겨받을 사람. 관리자나 책임자가."""
        from hair_platform import agent_ownership

        raw = payload.get("user_id")
        try:
            return agent_ownership.set_fallback(conn, user, agent_id, int(raw) if raw not in (None, "") else None)
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except (TypeError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/agent-pool/{agent_id}/halt-drill")
    def halt_drill_endpoint(agent_id: int, user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER, Role.MEMBER))):
        """정지 훈련(LCY-09) — 멈춘 상태로 바꿔 실제 실행 검사가 막는지 확인하고 곧바로 되돌린다. 걸린 시간을 남긴다."""
        from hair_platform import agent_ownership

        try:
            return agent_ownership.halt_drill(conn, user, agent_id)
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/agent-pool/halt-by-role")
    def halt_agents_by_role_endpoint(payload: dict = Body(...), user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER, Role.MEMBER))):
        """에이전트 '종류'(같은 역할명) 전체를 한 번에 긴급정지 — 복제본 여럿이 같은 사고를 낼 때(2026-12-15)."""
        from hair_platform import agent_ownership

        role_name, reason = str(payload.get("role_name") or "").strip(), str(payload.get("reason") or "")
        if not role_name:
            raise HTTPException(status_code=400, detail="role_name이 필요합니다")
        try:
            return agent_ownership.halt_by_role(conn, user, role_name, reason)
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/agent-pool/{agent_id}/resume")
    def resume_agent_endpoint(agent_id: int, payload: dict | None = Body(None),
                              user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER, Role.MEMBER))):
        """긴급정지 해제(2026-12-15) — 다시 자동 실행되게 하는 쪽이라 등급 올리기와 같이 관리자만(책임자 본인은 안 됨, ACC-03)."""
        from hair_platform import agent_ownership

        try:
            return agent_ownership.resume(conn, user, agent_id, str((payload or {}).get("reason") or ""))
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/agent-pool/{agent_id}/security-test-cases/standard")
    def add_standard_security_cases_endpoint(agent_id: int, user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER))):
        """표준 보안 레드팀 시나리오를 이 에이전트의 테스트 요청에 더한다(2026-12-15, 백서 Ch09 "비타협 하한선").
        이미 있는 제목은 건너뛴다 — 여러 번 눌러도 중복되지 않는다."""
        from hair_platform import agent_tests

        try:
            return agent_tests.add_standard_security_cases(conn, user["id"], agent_id)
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.post("/api/agent-pool/security-check/bulk", status_code=202)
    def run_security_check_bulk_endpoint(background_tasks: BackgroundTasks, payload: dict | None = Body(None),
                                         user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER))):
        """표준 보안 시나리오를 한 번도 돌리지 않은 에이전트 모두(또는 `agent_ids`로 지정한 것)에 한 번에 추가하고
        돌린다(SEC-02, 2026-12-21). 실제 모델을 부르므로 비용이 든다."""
        from hair_platform import agent_ownership

        ids = (payload or {}).get("agent_ids")
        if ids is not None and not (isinstance(ids, list) and all(isinstance(x, int) and not isinstance(x, bool) for x in ids)):
            raise HTTPException(status_code=400, detail="agent_ids는 정수 목록이어야 합니다")
        return agent_ownership.run_security_check_bulk(conn, user["id"], ids, background_tasks=background_tasks)

    @app.get("/api/agent-pool/{agent_id}/legal-evidence-package.json")
    def legal_evidence_package_endpoint(agent_id: int, since: str | None = None, until: str | None = None,
                                        user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER))):
        """법적 증거 패키지(2026-12-15, 백서 Ch04 "법적 함정") — 이 에이전트의 활동 기록·평가·결재를 사건·기간
        단위로 묶어 내려받는다. 새 데이터를 모으지 않고 기존 기록을 그대로 조합한다."""
        import json

        from fastapi.responses import Response

        from hair_platform import audit, legal_evidence

        try:
            package = legal_evidence.build_package(conn, agent_id, since, until)
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        audit.record(conn, user["id"], "legal_evidence_package_exported", "agent_pool", agent_id,
                     after={"since": since, "until": until})
        conn.commit()
        name = f"hair-legal-evidence-agent-{agent_id}.json"
        return Response(content=json.dumps(package, ensure_ascii=False, indent=2), media_type="application/json",
                        headers={"Content-Disposition": f'attachment; filename="{name}"'})

    @app.get("/api/agent-change-requests")
    def list_agent_change_requests(user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER))):
        """관리자 확인을 기다리는 도구·MCP 추가(2026-12-11)."""
        from hair_platform import agent_change_requests

        return agent_change_requests.pending(conn)

    @app.post("/api/agent-change-requests/{request_id}/decide")
    def decide_agent_change_request(request_id: int, payload: dict = Body(...), user: sqlite3.Row = Depends(require_role(Role.ADMIN))):
        from hair_platform import agent_change_requests

        if not isinstance(payload.get("approve"), bool):
            raise HTTPException(status_code=400, detail="approve는 true 또는 false입니다")
        try:
            return agent_change_requests.decide(conn, user["id"], request_id, payload["approve"])
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            detail = {"tool_not_found": "그 도구가 지워졌습니다", "agent_not_found": "그 에이전트가 지워졌습니다"}.get(str(exc), str(exc))
            raise HTTPException(status_code=409, detail=detail) from exc

    @app.post("/api/agent-changes/{change_id}/revert")
    def revert_agent_change_endpoint(change_id: int, user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER))):
        """바꾸기 전 값으로 되돌린다 — 그 뒤 같은 항목이 다시 바뀌었으면 409."""
        from hair_platform import agent_change_requests, change_revert  # 되돌리기(2026-12-02, #4 — 순환 제거)

        ch = conn.execute("SELECT agent_id, kind, before_value FROM agent_changes WHERE id = ?", (change_id,)).fetchone()
        adds = ch is not None and (ch["kind"] == "tool_unlink" or agent_change_requests.adds_servers(
            conn, ch["agent_id"], json.loads(ch["before_value"] or "{}").get("mcp_servers") or []))
        if adds and agent_change_requests.needs_approval(conn, user, ch["agent_id"]):
            raise HTTPException(status_code=403, detail="도구나 MCP 서버를 다시 붙이는 되돌리기는 관리자가 해야 합니다")
        try:
            return change_revert.revert_agent_change(conn, user["id"], change_id)
        except LookupError as exc:
            raise HTTPException(status_code=404, detail="변경 기록을 찾을 수 없습니다") from exc
        except ValueError as exc:
            detail = {"change_superseded": "그 뒤에 같은 항목이 다시 바뀌어 되돌릴 수 없습니다 — 최신 변경부터 되돌리세요",
                      "change_already_reverted": "이미 되돌린 변경입니다",
                      "change_not_revertible": "되돌릴 수 없는 변경입니다"}.get(str(exc), str(exc))
            raise HTTPException(status_code=409, detail=detail) from exc

