"""사람 인력 API — 인력 등록·수정·가져오기, 용량·부재·부하, 인계·결재 위임·에스컬레이션, 비용, 만약에, 스킬 숙련도, 동의·성과.
(2026-12-02 `routes_resources`에서 분리 — 본문은 옮기기 전 그대로.)"""


from __future__ import annotations

import json
import sqlite3

from fastapi import (
    Body,
    Depends,
    FastAPI,
    HTTPException,
)

from hair_platform import (
    ai_adoption,
    audit,
    data_admin,
    db,
    org_structure,
    performance,
)
from hair_platform.auth import (
    Role,
    get_current_user,
    is_hr_manager,
    require_people,
    require_role,
)
from hair_platform.models import (
    ConsentRequest,
    HumanPoolCreate,
    HumanPoolUpdate,
    PerformanceScoreRequest,
)


def register(app: FastAPI, conn: sqlite3.Connection) -> None:
    """사람 인력 API — 인력 등록·수정·가져오기, 용량·부재·부하, 인계·결재 위임·에스컬레이션, 비용, 만약에, 스킬 숙련도, 동의·성과."""
    def _placement_allowed(user: sqlite3.Row, payload) -> None:
        """부서·상사는 관리자·인사 관리자가 정한다(2026-12-11). 매니저는 자기 부서 사람의 스킬·업무량·휴가만."""
        if (payload.department is not None or payload.manager_id is not None) and not is_hr_manager(user):
            raise HTTPException(status_code=403, detail="부서와 상사는 관리자나 인사 관리자가 정합니다")

    def _finish_people_change(user: sqlite3.Row, before: dict, human_id: int, department: str | None, boss: int | None, linked: bool) -> None:
        """부서·상사를 조직에 맞추고 인사 관리자의 한계를 확인한다 — 어긋나면 모두 되돌린다."""
        try:
            if linked:
                org_structure.adopt_account(conn, human_id)
            changes: dict = {}
            if department is not None:
                changes["org_unit_id"] = org_structure.ensure_path(conn, department)
            if boss is not None:
                changes["boss_user_id"] = boss
            if changes:
                org_structure.place(conn, human_id, changes)
            org_structure.check_allowed(conn, user, before)
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except (ValueError, LookupError) as exc:
            raise HTTPException(status_code=404 if isinstance(exc, LookupError) else 400, detail=str(exc)) from exc

    @app.post("/api/human-pool", status_code=201)
    def create_human_pool_entry(
        payload: HumanPoolCreate,
        user: sqlite3.Row = Depends(require_people),
    ):
        with db.transaction(conn):  # 어긋나면 모두 되돌린다(2026-12-11)
            return _create_human_pool_entry(payload, user)

    def _create_human_pool_entry(
        payload: HumanPoolCreate,
        user: sqlite3.Row,
    ):
        _placement_allowed(user, payload)
        before = org_structure.snapshot(conn)
        if payload.user_id is not None:
            target_user = conn.execute(
                "SELECT id FROM users WHERE id = ?", (payload.user_id,)
            ).fetchone()
            if target_user is None:
                raise HTTPException(
                    status_code=404, detail="연결할 사용자를 찾을 수 없습니다"
                )
            already_linked = conn.execute(
                "SELECT id FROM human_pool WHERE user_id = ?", (payload.user_id,)
            ).fetchone()
            if already_linked is not None:
                raise HTTPException(
                    status_code=409,
                    detail="이미 다른 사람 인력(id="
                    f"{already_linked['id']})에 연결된 계정입니다",
                )
        try:
            cur = conn.execute(
                "INSERT INTO human_pool "
                "(name, role, skill_tags, availability, cost_estimate, manager_id, "
                "user_id, employee_id, department) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    payload.name,
                    payload.role,
                    json.dumps(payload.skill_tags, ensure_ascii=False),
                    payload.availability,
                    payload.cost_estimate,
                    payload.manager_id,
                    payload.user_id,
                    payload.employee_id,
                    ai_adoption.normalize_department(payload.department),  # 부서(2026-11-29) — `본부/팀` 경로(2026-11-30)
                ),
            )
        except sqlite3.IntegrityError as exc:
            raise HTTPException(
                status_code=409,
                detail=f"이미 등록된 사번입니다: {payload.employee_id}",
            ) from exc
        assert cur.lastrowid is not None
        _finish_people_change(user, before, cur.lastrowid, payload.department, payload.manager_id, payload.user_id is not None)
        conn.commit()
        return {"id": cur.lastrowid, "name": payload.name}

    @app.get("/api/human-pool")
    def list_human_pool(
        user: sqlite3.Row = Depends(require_people),
    ):
        """Web UI가 Human Pool 관리 화면(수정/오프보딩/동의)에서 원본 레코드가
        필요하다 — `/api/pool/search`는 공통 ResourceCandidate 어댑터라 availability
        원문·manager_id·performance_consent가 빠져 있어 이 목적에 못 쓴다."""
        rows = conn.execute("SELECT * FROM human_pool ORDER BY id DESC").fetchall()
        return [
            {
                "id": row["id"],
                # 사용자 요청(2026-10-27, "사람의 경우 ID는 향후 사번
                # 적용 예정으로 8자리~12자리 입력 및 표시 가능해야 함")
                "employee_id": row["employee_id"],
                "department": row["department"] if "department" in row.keys() else None,  # 부서(2026-11-29)
                "name": row["name"],
                "role": row["role"],
                "skill_tags": json.loads(row["skill_tags"]),
                "availability": row["availability"],
                "cost_estimate": row["cost_estimate"] if user["role"] in ("admin", "manager") else None,
                "manager_id": row["manager_id"],
                "user_id": row["user_id"],
                "performance_consent": bool(row["performance_consent"]),
                "performance_score": row["performance_score"] if user["role"] in ("admin", "manager") else None,
                "org_unit_id": row["org_unit_id"],  # 조직·직급(2026-12-11)
                "grade_id": row["grade_id"],
                "title_id": row["title_id"],
                "boss_user_id": row["boss_user_id"],
            }
            for row in rows
        ]

    @app.patch("/api/human-pool/{human_id}")
    def update_human_pool_entry(
        human_id: int,
        payload: HumanPoolUpdate,
        user: sqlite3.Row = Depends(require_people),
    ):
        with db.transaction(conn):  # 어긋나면 모두 되돌린다(2026-12-11)
            return _update_human_pool_entry(human_id, payload, user)

    def _update_human_pool_entry(
        human_id: int,
        payload: HumanPoolUpdate,
        user: sqlite3.Row,
    ):
        """코드 재점검(R3)에서 발견한 비대칭 보완 — Agent Pool엔 onboard/deprecate가
        있는데 Human Pool은 생성 후 수정할 방법이 전혀 없었다."""
        row = conn.execute(
            "SELECT * FROM human_pool WHERE id = ?", (human_id,)
        ).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="사람을 찾을 수 없습니다")

        # 사용자 결정(2026-09-29, "(b) Human Pool도 admin 전용으로
        # 좁히기") — Agent Pool의
        # cost_estimate/performance_score는 이미 admin 전용 전용
        # 엔드포인트로만 수정 가능한데, Human Pool은 이 일반
        # PATCH로 매니저도 자유롭게 고칠 수 있어 비대칭이었다. 다른
        # 필드(역할·스킬·가용성·상사 지정 등)는 매니저의 정상 인사
        # 업무라 그대로 두고, cost_estimate만 admin 전용으로 좁힌다.
        if payload.cost_estimate is not None and user["role"] != Role.ADMIN.value:
            raise HTTPException(
                status_code=403,
                detail="Human Pool 비용(cost_estimate) 수정은 admin 전용입니다",
            )

        _placement_allowed(user, payload)
        if not org_structure.manages(conn, user, human_id):
            raise HTTPException(status_code=403, detail="자기 부서 사람만 고칠 수 있습니다")
        before = org_structure.snapshot(conn)
        updates: dict[str, object] = {}
        if payload.role is not None:
            updates["role"] = payload.role
        if payload.department is not None:  # 부서(2026-11-29) — 빈 문자열이면 지움
            updates["department"] = ai_adoption.normalize_department(payload.department)
        if payload.skill_tags is not None:
            updates["skill_tags"] = json.dumps(payload.skill_tags, ensure_ascii=False)
        if payload.availability is not None:
            updates["availability"] = payload.availability
        if payload.cost_estimate is not None:
            updates["cost_estimate"] = payload.cost_estimate
        if payload.user_id is not None:
            target_user = conn.execute(
                "SELECT id FROM users WHERE id = ?", (payload.user_id,)
            ).fetchone()
            if target_user is None:
                raise HTTPException(
                    status_code=404, detail="연결할 사용자를 찾을 수 없습니다"
                )
            # 사용자 보고(2026-10-06)로 추가 — 두 Human Pool 레코드가 같은
            # 계정에 연결되면 `WHERE user_id = ?` 기반 조회(`/api/my-work`
            # 등)가 둘 중 하나만 조용히 골라 다른 쪽은 영원히 안 보이게
            # 된다. 자기 자신에게 다시 연결하는 건 허용(멱등).
            already_linked = conn.execute(
                "SELECT id FROM human_pool WHERE user_id = ? AND id != ?",
                (payload.user_id, human_id),
            ).fetchone()
            if already_linked is not None:
                raise HTTPException(
                    status_code=409,
                    detail="이미 다른 사람 인력(id="
                    f"{already_linked['id']})에 연결된 계정입니다",
                )
            updates["user_id"] = payload.user_id
        if payload.manager_id is not None:
            manager = conn.execute(
                "SELECT id FROM users WHERE id = ?", (payload.manager_id,)
            ).fetchone()
            if manager is None:
                raise HTTPException(status_code=404, detail="매니저를 찾을 수 없습니다")
            updates["manager_id"] = payload.manager_id
        if payload.employee_id is not None:
            updates["employee_id"] = payload.employee_id
        if not updates:
            raise HTTPException(status_code=400, detail="수정할 필드가 없습니다")

        set_clause = ", ".join(f"{key} = ?" for key in updates)
        try:
            conn.execute(
                f"UPDATE human_pool SET {set_clause} WHERE id = ?",
                (*updates.values(), human_id),
            )
        except sqlite3.IntegrityError as exc:
            raise HTTPException(
                status_code=409,
                detail=f"이미 등록된 사번입니다: {payload.employee_id}",
            ) from exc
        audit.record(
            conn,
            user["id"],
            "human_pool_updated",
            "human_pool",
            human_id,
            before={k: row[k] for k in updates},
            after=updates,
        )
        _finish_people_change(user, before, human_id, payload.department, payload.manager_id, payload.user_id is not None)
        conn.commit()
        return {"id": human_id, **updates}

    # ---------- 용량·부재 기간·부하(2026-11-27, Resource Management Phase A — `resource_capacity`) ----------
    def _can_edit_human(user: sqlite3.Row, human_id: int) -> bool:
        if user["role"] in (Role.ADMIN.value, Role.MANAGER.value) and org_structure.manages(conn, user, human_id):
            return True
        own = conn.execute("SELECT 1 FROM human_pool WHERE id = ? AND user_id = ?", (human_id, user["id"])).fetchone()
        return own is not None

    @app.get("/api/human-pool/me")
    def get_my_human_record(user: sqlite3.Row = Depends(get_current_user)):
        """로그인한 사람의 사람 인력 레코드(내 부재 적기용) — 연결된 레코드가 없으면 `{"id": null}`."""
        from hair_platform import pool_catalog

        row = conn.execute("SELECT id, name, role, max_concurrent_tasks FROM human_pool WHERE user_id = ? "
                           "AND availability != 'offboarded'", (user["id"],)).fetchone()
        if not row:
            return {"id": None, "is_developer": False}
        # 개발 역할이면 개발 Agent·스킬을 기본으로 보여 준다(2026-11-28)
        return {**dict(row), "is_developer": bool(pool_catalog.DEV_ROLE_RE.search(row["role"] or ""))}

    @app.put("/api/human-pool/{human_id}/capacity")
    def put_human_capacity(human_id: int, payload: dict = Body(...),
                           user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER))):
        """동시에 맡을 수 있는 할 일 수 — `{"max_concurrent_tasks": 4}`, null이면 기본값(3)."""
        from hair_platform import resource_capacity

        if not org_structure.manages(conn, user, human_id):
            raise HTTPException(status_code=403, detail="자기 부서 사람만 고칠 수 있습니다")
        v = payload.get("max_concurrent_tasks")
        if v is not None and (isinstance(v, bool) or not isinstance(v, int)):
            raise HTTPException(status_code=400, detail="max_concurrent_tasks_must_be_integer")
        try:
            return resource_capacity.set_capacity(conn, user["id"], human_id, v)
        except LookupError as exc:
            raise HTTPException(status_code=404, detail="사람을 찾을 수 없습니다") from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.put("/api/human-pool/{human_id}/weekly-hours")
    def put_human_weekly_hours(human_id: int, payload: dict = Body(...),
                               user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER))):
        """주당 일할 수 있는 시간 — `{"weekly_hours": 20}`, null이면 기본 40(자원 운용 활용도 계산, Phase B)."""
        from hair_platform import resource_planning

        if not org_structure.manages(conn, user, human_id):
            raise HTTPException(status_code=403, detail="자기 부서 사람만 고칠 수 있습니다")
        v = payload.get("weekly_hours")
        if v is not None and (isinstance(v, bool) or not isinstance(v, int | float)):
            raise HTTPException(status_code=400, detail="weekly_hours_must_be_number")
        try:
            return resource_planning.set_weekly_hours(conn, user["id"], human_id, v)
        except LookupError as exc:
            raise HTTPException(status_code=404, detail="사람을 찾을 수 없습니다") from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    # ---------- 인계·결재 위임·에스컬레이션·비용(2026-11-27, Phase C — `resource_lifecycle`) ----------
    def _rl_call(fn, *args):
        from hair_platform import resource_lifecycle  # noqa: F401 — 호출부가 모듈 함수를 넘긴다

        try:
            return fn(*args)
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/human-pool/{human_id}/handover")
    def get_handover(human_id: int, user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER))):
        """인계 점검 — 끝나지 않은 배정(대신 맡을 후보 제안)·요청 중 배정·팀 소속·대기 결재·보고 대상·이름으로 도는 자동화."""
        from hair_platform import resource_lifecycle

        return _rl_call(resource_lifecycle.handover, conn, human_id)

    @app.post("/api/users/{user_id}/transfer-approvals")
    def post_transfer_approvals(user_id: int, payload: dict = Body(...),
                                user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER))):
        """`{"to_user_id": 5}`(없으면 admin·manager 누구나) — 그 사람이 지정 승인자인 대기 결재를 넘긴다."""
        from hair_platform import resource_lifecycle

        to = payload.get("to_user_id")
        if to is not None and (isinstance(to, bool) or not isinstance(to, int)):
            raise HTTPException(status_code=400, detail="to_user_id_must_be_integer")
        return {"transferred": _rl_call(resource_lifecycle.transfer_approvals, conn, user["id"], user_id, to)}

    @app.post("/api/users/{user_id}/transfer-automations")
    def post_transfer_automations(user_id: int, payload: dict = Body(...),
                                  user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER))):
        """`{"to_user_id": 5}`(켜진 admin·manager) — 그 사람 이름의 정기 실행·이벤트 트리거·외부 입력 트리거를 넘긴다.
        만든 사람 때문에 멈춘 것은 다시 켠다(2026-11-28)."""
        from hair_platform import automation_owner

        to = payload.get("to_user_id")
        if isinstance(to, bool) or not isinstance(to, int):
            raise HTTPException(status_code=400, detail="to_user_id_must_be_integer")
        return {"transferred": _rl_call(automation_owner.transfer, conn, user["id"], user_id, to)}

    @app.get("/api/approval-delegations")
    def get_approval_delegations(user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER))):
        """오늘 이후 결재 위임 — admin은 전체, manager는 자기가 맡기거나 맡은 것. 에스컬레이션 설정도 함께."""
        from hair_platform import human_steps, resource_lifecycle

        mine = None if user["role"] == Role.ADMIN.value else user["id"]
        return {"delegations": resource_lifecycle.list_delegations(conn, mine),
                "escalation_days": resource_lifecycle.escalation_days(conn),
                "human_step_escalation_hours": human_steps.escalation_hours(conn),  # 사람 작업 넘김(2026-11-29)
                "candidates": [dict(r) for r in conn.execute(
                    "SELECT id, username, role FROM users WHERE is_active = 1 AND role IN ('admin', 'manager') ORDER BY username")]}

    @app.post("/api/approval-delegations", status_code=201)
    def post_approval_delegation(payload: dict = Body(...), user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER))):
        """`{"delegate_id", "starts_on", "ends_on", "reason"?, "user_id"?(admin만 — 다른 사람 대신 설정)}`"""
        from hair_platform import resource_lifecycle

        requested_owner = payload.get("user_id")
        owner: int = (requested_owner if user["role"] == Role.ADMIN.value and isinstance(requested_owner, int)
                      and not isinstance(requested_owner, bool) else user["id"])
        delegate = payload.get("delegate_id")
        if not isinstance(delegate, int) or isinstance(delegate, bool):
            raise HTTPException(status_code=400, detail="delegate_id_must_be_integer")
        return _rl_call(resource_lifecycle.add_delegation, conn, user["id"], owner, delegate,
                        str(payload.get("starts_on") or ""), str(payload.get("ends_on") or ""), str(payload.get("reason") or ""))

    @app.delete("/api/approval-delegations/{delegation_id}")
    def delete_approval_delegation(delegation_id: int, user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER))):
        from hair_platform import resource_lifecycle

        row = conn.execute("SELECT user_id FROM approval_delegations WHERE id = ?", (delegation_id,)).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="위임을 찾을 수 없습니다")
        if user["role"] != Role.ADMIN.value and row["user_id"] != user["id"]:
            raise HTTPException(status_code=403, detail="본인이 맡긴 위임만 지울 수 있습니다")
        _rl_call(resource_lifecycle.delete_delegation, conn, user["id"], delegation_id)
        return {"deleted": True}

    @app.put("/api/approval-escalation")
    def put_approval_escalation(payload: dict = Body(...), user: sqlite3.Row = Depends(require_role(Role.ADMIN))):
        """`{"days": 3}` — 지정 승인자에게 그보다 오래 머문 결재를 상사(없으면 누구나)에게 넘긴다. null이면 끔."""
        from hair_platform import resource_lifecycle

        d = payload.get("days")
        if d is not None and (isinstance(d, bool) or not isinstance(d, int)):
            raise HTTPException(status_code=400, detail="days_must_be_integer")
        return _rl_call(resource_lifecycle.set_escalation_days, conn, user["id"], d)

    @app.put("/api/human-step-escalation")
    def put_human_step_escalation(payload: dict = Body(...), user: sqlite3.Row = Depends(require_role(Role.ADMIN))):
        """`{"hours": 24}` — 사람 작업 기한이 지나고 그만큼 더 지나면 상사·책임자에게 넘긴다. null이면 끔(2026-11-29)."""
        from hair_platform import human_steps

        h = payload.get("hours")
        if h is not None and (isinstance(h, bool) or not isinstance(h, int)):
            raise HTTPException(status_code=400, detail="hours_must_be_integer")
        try:
            return human_steps.set_escalation_hours(conn, user["id"], h)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="1~336시간 사이로 정하세요(비우면 끔)") from exc

    @app.put("/api/human-pool/{human_id}/hourly-rate")
    def put_hourly_rate(human_id: int, payload: dict = Body(...), user: sqlite3.Row = Depends(require_role(Role.ADMIN))):
        """사람 시간당 단가(USD, admin) — `{"hourly_rate": 45}`, null이면 지움. 예상 시간과 곱해 인건비를 추정한다."""
        from hair_platform import resource_lifecycle

        v = payload.get("hourly_rate")
        if v is not None and (isinstance(v, bool) or not isinstance(v, int | float)):
            raise HTTPException(status_code=400, detail="hourly_rate_must_be_number")
        return _rl_call(resource_lifecycle.set_hourly_rate, conn, user["id"], human_id, v)

    @app.put("/api/briefs/{brief_id}/budget")
    def put_brief_budget(brief_id: int, payload: dict = Body(...), user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER))):
        """업무 요청 예산(USD) — `{"budget_usd": 500}`, null이면 지움."""
        from hair_platform import resource_lifecycle

        v = payload.get("budget_usd")
        if v is not None and (isinstance(v, bool) or not isinstance(v, int | float)):
            raise HTTPException(status_code=400, detail="budget_must_be_number")
        return _rl_call(resource_lifecycle.set_brief_budget, conn, user["id"], brief_id, v)

    @app.get("/api/cost-categories")
    def get_cost_categories(user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER))):
        """비용 7범주(2026-12-18, 화면 중복 점검) — 기준 화면(현황 › 비용)이 부른다. 자원 운용·분기 운영 리뷰는 한 줄 요약과 링크만."""
        from hair_platform import resource_lifecycle

        return resource_lifecycle.cost_categories(conn)

    @app.get("/api/resource-costs")
    def get_resource_costs(user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER))):
        """업무 요청별 비용(사람 추정 + AI 실측)·예산 대비, 팀별 비용."""
        from hair_platform import resource_lifecycle

        return resource_lifecycle.cost_overview(conn)

    @app.get("/api/quarterly-review")
    def get_quarterly_review(user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER))):
        """분기 운영 리뷰 체크리스트(3.4, 2026-12-16) — 재인증·퇴역 심사·지식 티어 승급·비용 7범주를 한 화면에."""
        from hair_platform import quarterly_review

        return quarterly_review.overview(conn)

    @app.get("/api/asset-inventory")
    def get_asset_inventory(user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER))):
        """AI 자산 중앙 인벤토리(1.1, 2026-12-16) — 에이전트·도구·모델 세 레지스트리를 리스크 등급과 함께 한 화면에."""
        from hair_platform import asset_inventory

        return asset_inventory.overview(conn)

    # ---------- 스킬 숙련도(2026-11-28 — `skill_levels`) ----------
    @app.get("/api/skill-levels/{resource_type}/{resource_id}")
    def get_skill_levels(resource_type: str, resource_id: int, user: sqlite3.Row = Depends(get_current_user)):
        """스킬마다 적용 수준·출처(확인/근거/본인 기재)·근거 건수. admin·manager는 전체, 구성원은 본인 것만."""
        from hair_platform import skill_levels

        if resource_type not in ("human", "agent"):
            raise HTTPException(status_code=404, detail="unknown_resource_type")
        if user["role"] not in (Role.ADMIN.value, Role.MANAGER.value) and not (
                resource_type == "human" and _can_edit_human(user, resource_id)):
            raise HTTPException(status_code=403, detail="본인 스킬만 볼 수 있습니다")
        try:
            return {"levels": skill_levels.LEVELS, "level_hints": skill_levels.LEVEL_HINTS,
                    "skills": skill_levels.resource_levels(conn, resource_type, resource_id)}
        except LookupError as exc:
            raise HTTPException(status_code=404, detail="자원을 찾을 수 없습니다") from exc

    @app.put("/api/skill-levels/{resource_type}/{resource_id}")
    def put_skill_level(resource_type: str, resource_id: int, payload: dict = Body(...),
                        user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER, Role.MEMBER))):
        """`{"skill": "python", "level": 3 | null}` — admin·manager가 정하면 '확인', 구성원이 자기 것에 적으면 '본인 기재'."""
        from hair_platform import skill_levels

        if resource_type not in ("human", "agent"):
            raise HTTPException(status_code=404, detail="unknown_resource_type")
        is_decider = user["role"] in (Role.ADMIN.value, Role.MANAGER.value)
        if not is_decider and not (resource_type == "human" and _can_edit_human(user, resource_id)):
            raise HTTPException(status_code=403, detail="본인 스킬만 적을 수 있습니다")
        level = payload.get("level")
        if level is not None and (isinstance(level, bool) or not isinstance(level, int)):
            raise HTTPException(status_code=400, detail="level_must_be_integer")
        try:
            return skill_levels.set_level(conn, user["id"], resource_type, resource_id, str(payload.get("skill") or ""),
                                          level, "verified" if is_decider else "self")
        except LookupError as exc:
            raise HTTPException(status_code=404, detail="자원을 찾을 수 없습니다") from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    # ---------- 만약에·인사 자료 가져오기(2026-11-28 — `resource_scenarios`) ----------
    @app.post("/api/resource-what-if")
    def post_resource_what_if(payload: dict = Body(...), user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER))):
        """`{"add_people": [{"role", "count", "weekly_hours"?}], "extra_model_slots": 0}` — 역할별 4주 활용도·파이프라인 대기 전후."""
        from hair_platform import resource_scenarios

        adds = payload.get("add_people") or []
        if not isinstance(adds, list):
            raise HTTPException(status_code=400, detail="add_people_must_be_list")
        try:
            return resource_scenarios.what_if(conn, adds, int(payload.get("extra_model_slots") or 0))
        except (ValueError, TypeError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/human-pool/import")
    def post_human_import(payload: dict = Body(...), user: sqlite3.Row = Depends(require_role(Role.ADMIN))):
        """인사 자료 CSV — `{"kind": "people"|"absences", "csv": "...", "apply": false}`. apply가 거짓이면 미리 보기만."""
        from hair_platform import resource_scenarios

        kind = payload.get("kind")
        fn = {"people": resource_scenarios.import_people, "absences": resource_scenarios.import_absences}.get(str(kind))
        if fn is None:
            raise HTTPException(status_code=400, detail="kind_must_be_people_or_absences")
        try:
            return fn(conn, user["id"], str(payload.get("csv") or ""), bool(payload.get("apply")))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/human-pool/import-calendar")
    def post_calendar_absence_import(payload: dict = Body(...), user: sqlite3.Row = Depends(require_role(Role.ADMIN))):
        """등록된 캘린더의 휴가·연차 일정 → 사람 부재(2026-11-28) — `{"feed_id": 1, "days": 60, "apply": false}`.
        apply가 거짓이면 미리 보기만."""
        from hair_platform import resource_scenarios

        fid, days = payload.get("feed_id"), payload.get("days", 60)
        if isinstance(fid, bool) or not isinstance(fid, int):
            raise HTTPException(status_code=400, detail="feed_id_must_be_integer")
        if isinstance(days, bool) or not isinstance(days, int):
            raise HTTPException(status_code=400, detail="days_must_be_integer")
        try:
            return resource_scenarios.import_calendar_absences(conn, user["id"], fid, bool(payload.get("apply")), days)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/resource-absences")
    def list_resource_absences(human_id: int | None = None, include_past: bool = False,
                               user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER, Role.MEMBER))):
        """부재 기간 — admin·manager는 전체, member는 본인 것만."""
        from hair_platform import resource_capacity

        if user["role"] == Role.MEMBER.value:
            own = conn.execute("SELECT id FROM human_pool WHERE user_id = ?", (user["id"],)).fetchone()
            if own is None:
                return []
            human_id = own["id"]
        return resource_capacity.list_absences(conn, human_id, include_past)

    @app.post("/api/human-pool/{human_id}/absences", status_code=201)
    def add_resource_absence(human_id: int, payload: dict = Body(...),
                             user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER, Role.MEMBER))):
        """부재 기간 추가 — `{"starts_on": "2026-12-01", "ends_on": "2026-12-05", "reason": "휴가"}`. 본인도 적을 수 있다."""
        from hair_platform import resource_capacity

        if not _can_edit_human(user, human_id):
            raise HTTPException(status_code=403, detail="본인 부재만 적을 수 있습니다")
        try:
            return resource_capacity.add_absence(conn, user["id"], human_id, str(payload.get("starts_on") or ""),
                                                 str(payload.get("ends_on") or ""), str(payload.get("reason") or ""))
        except LookupError as exc:
            raise HTTPException(status_code=404, detail="사람을 찾을 수 없습니다") from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.delete("/api/resource-absences/{absence_id}")
    def delete_resource_absence(absence_id: int,
                                user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER, Role.MEMBER))):
        from hair_platform import resource_capacity

        row = conn.execute("SELECT resource_id FROM resource_absences WHERE id = ?", (absence_id,)).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="부재 기간을 찾을 수 없습니다")
        if not _can_edit_human(user, row["resource_id"]):
            raise HTTPException(status_code=403, detail="본인 부재만 지울 수 있습니다")
        resource_capacity.delete_absence(conn, user["id"], absence_id)
        return {"deleted": True}

    @app.get("/api/resource-load")
    def get_resource_load(user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER))):
        """사람·Agent별 지금 부하 — 끝나지 않은 할 일 수, 용량, 부재, 모델 대기, 적합도 출처(매칭과 같은 계산)."""
        from hair_platform import pool, resource_capacity

        out = []
        for c in pool.human_pool_candidates(conn) + pool.agent_pool_candidates(conn):
            factor, notes, over = resource_capacity.availability_factor(c)
            out.append({**c.model_dump(), "availability_factor": factor, "notes": notes, "over_capacity": over,
                        "utilization": (c.active_tasks or 0) / c.capacity if c.capacity else None})
        return {"default_capacity": resource_capacity.DEFAULT_HUMAN_CAPACITY, "resources": out}

    @app.post("/api/human-pool/{human_id}/offboard")
    def offboard_human(
        human_id: int,
        user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER)),
    ):
        """코드 재점검(R3)에서 발견한 누락 보완 — 퇴사한 사람을 검색/매칭에서
        완전히 배제할 방법이 없었다(Agent의 `/deprecate`에 대응)."""
        row = conn.execute(
            "SELECT * FROM human_pool WHERE id = ?", (human_id,)
        ).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="사람을 찾을 수 없습니다")
        conn.execute(
            "UPDATE human_pool SET availability = 'offboarded' WHERE id = ?",
            (human_id,),
        )
        audit.record(
            conn,
            user["id"],
            "human_offboarded",
            "human_pool",
            human_id,
            before={"availability": row["availability"]},
            after={"availability": "offboarded"},
        )
        conn.commit()
        return {"id": human_id, "availability": "offboarded"}

    @app.delete("/api/human-pool/{human_id}")
    def delete_human_endpoint(
        human_id: int, user: sqlite3.Row = Depends(require_role(Role.ADMIN))
    ):
        """사용자 요청(2026-09-28) — 사람 인력 레코드를 완전히 지운다
        (오프보딩은 상태만 바꿀 뿐 지우지는 않는다 — 이건 그 위의 진짜
        삭제). `confirmed` 배정이 있으면 막는다."""
        try:
            data_admin.delete_human(conn, user["id"], human_id)
        except ValueError as exc:
            raise HTTPException(
                status_code=404, detail="사람을 찾을 수 없습니다"
            ) from exc
        except PermissionError as exc:
            # 무엇이 막는지(할 일·리소스)를 보여 준다(2026-11-25).
            raise HTTPException(
                status_code=409,
                detail=getattr(exc, "detail", None)
                or "확정된(confirmed) 배정이 있어 삭제할 수 없습니다 — 먼저 정리하세요",
            ) from exc
        except data_admin.DeleteBlocked as exc:
            raise HTTPException(status_code=409, detail=exc.reason) from exc
        except sqlite3.Error as exc:
            # 예상 못 한 DB 오류도 500 빈 응답 대신 이유를 보인다(삭제는 이미 되돌려짐 — `data_admin._atomic_delete`).
            raise HTTPException(status_code=409, detail=f"삭제하지 못했습니다(변경 없음): {exc}") from exc
        return {"id": human_id, "deleted": True}

    @app.post("/api/human-pool/{human_id}/consent")
    def set_performance_consent(
        human_id: int,
        payload: ConsentRequest,
        user: sqlite3.Row = Depends(get_current_user),
    ):
        """사전 동의(opt-in). 본인 또는 Admin만 설정할 수 있다."""
        human = conn.execute(
            "SELECT * FROM human_pool WHERE id = ?", (human_id,)
        ).fetchone()
        if human is None:
            raise HTTPException(
                status_code=404, detail="Human Pool 레코드를 찾을 수 없습니다"
            )
        if human["user_id"] != user["id"] and user["role"] != Role.ADMIN.value:
            raise HTTPException(
                status_code=403,
                detail="본인 또는 Admin만 동의를 설정할 수 있습니다",
            )
        performance.set_human_consent(conn, human_id, payload.consent)
        audit.record(
            conn,
            user["id"],
            "performance_consent_set",
            "human_pool",
            human_id,
            after={"consent": payload.consent},
        )
        conn.commit()
        return {"id": human_id, "performance_consent": payload.consent}

    @app.post("/api/human-pool/{human_id}/performance")
    def set_human_performance_score(
        human_id: int,
        payload: PerformanceScoreRequest,
        user: sqlite3.Row = Depends(require_role(Role.ADMIN)),
    ):
        """성과 점수 입력. 동의 없이는 거부된다.

        사용자 결정(2026-09-29,
        "(b) Human Pool도 admin 전용으로 좁히기") — Agent Pool의
        `/performance`(admin 전용)와 대칭을 맞췄다. 이전엔 admin+manager
        공용이었다."""
        try:
            performance.set_human_performance(conn, human_id, payload.score)
        except ValueError as exc:
            raise HTTPException(
                status_code=404, detail="사람을 찾을 수 없습니다"
            ) from exc
        except PermissionError as exc:
            raise HTTPException(
                status_code=403,
                detail="동의 없이는 성과데이터를 수집할 수 없습니다",
            ) from exc
        audit.record(
            conn,
            user["id"],
            "human_performance_recorded",
            "human_pool",
            human_id,
            after={"score": payload.score},
        )
        conn.commit()
        return {"id": human_id, "performance_score": payload.score}

    @app.post("/api/human-pool/{human_id}/morale-check")
    def record_morale_check_endpoint(human_id: int, payload: dict = Body(...),
                                     user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER))):
        """사기·역량유지 축(2.8, 2026-12-15, 백서 Ch13) — 분기 체크박스(번아웃 징후, 무작위 점검)."""
        from hair_platform import resource_insights

        try:
            return resource_insights.record_morale_check(conn, user["id"], human_id, bool(payload.get("burnout_signs")),
                                                          payload.get("random_check_passed"), payload.get("note"))
        except LookupError as exc:
            raise HTTPException(status_code=404, detail="사람을 찾을 수 없습니다") from exc

    @app.get("/api/human-pool/{human_id}/morale-history")
    def get_morale_history_endpoint(human_id: int, user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER))):
        from hair_platform import resource_insights

        return resource_insights.morale_history(conn, human_id, user["id"])  # 본인·점검자만(PPL-07, 2026-12-17)
