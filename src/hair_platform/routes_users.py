"""사용자 관리 API(계정 생성·권한·상사 지정·비밀번호·사번·활성화) — `create_app()` 분리(2026-11-25, 기술 부채 정리).

본문은 옮기기 전 `create_app()` 안의 라우트 그대로다(경로·권한·응답·묶음 안 등록 순서 동일). 새 라우트도 이 모듈의
`register()` 안에 둔다."""

from __future__ import annotations

import sqlite3

from fastapi import (
    Body,
    Depends,
    FastAPI,
    HTTPException,
    Request,
)

from hair_platform import (
    audit,
    db,
)
from hair_platform.auth import (
    Role,
    create_session_token,
    create_user,
    get_current_user,
    hash_password,
    password_version,
    require_people,
    require_role,
    verify_password,
)
from hair_platform.models import (
    ManagerUpdate,
    UserCreate,
    UserEmployeeIdUpdate,
    MyPasswordChange,
    UserPasswordReset,
    UserStatusUpdate,
)

MIN_PASSWORD_LENGTH = 8  # 내 비밀번호 바꾸기(2026-11-27)


def register(app: FastAPI, conn: sqlite3.Connection) -> None:
    """사용자 관리 API 라우트를 `app`에 등록한다(`create_app()`이 부른다)."""
    @app.post("/api/users", status_code=201)
    def create_user_account(
        payload: UserCreate,
        user: sqlite3.Row = Depends(require_role(Role.ADMIN)),
    ):
        """코드 재점검(2026-09-26)에서 발견한 누락 보완 — `users`·`manager_id`를
        Web UI/API로 설정할 방법이 전무해 결재라인이 항상 flat(단일 단계)으로
        축소되던 갭을 닫는다. ADMIN 전용(사용자 계정 생성은 조직 관리 권한)."""
        try:
            new_id = create_user(
                conn,
                payload.username,
                payload.password,
                Role(payload.role),
                payload.manager_id,
                payload.employee_id,
            )
        except sqlite3.IntegrityError as exc:
            # 사용자 요청(2026-10-27, "사용자 등록에 사번 입력 및
            # 표시되도록") — username UNIQUE 외에 employee_id UNIQUE도
            # 이제 이 INSERT에서 걸릴 수 있어, 실제로 어떤 제약이
            # 깨졌는지 구분해 메시지를 보여준다.
            if "employee_id" in str(exc):
                raise HTTPException(
                    status_code=409,
                    detail=f"이미 등록된 사번입니다: {payload.employee_id}",
                ) from exc
            raise HTTPException(
                status_code=409, detail="이미 존재하는 username입니다"
            ) from exc
        audit.record(
            conn,
            user["id"],
            "user_created",
            "user",
            new_id,
            after={
                "username": payload.username,
                "role": payload.role,
                "manager_id": payload.manager_id,
            },
        )
        conn.commit()
        return {"id": new_id, "username": payload.username, "role": payload.role}

    @app.patch("/api/users/{user_id}/manager")
    def set_user_manager(
        user_id: int,
        payload: ManagerUpdate,
        user: sqlite3.Row = Depends(require_role(Role.ADMIN)),
    ):
        """결재라인 라우팅에 쓰는 `users.manager_id`를 갱신한다(ADMIN 전용)."""
        target = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
        if target is None:
            raise HTTPException(status_code=404, detail="사용자를 찾을 수 없습니다")
        if payload.manager_id is not None:
            manager = conn.execute(
                "SELECT id FROM users WHERE id = ?", (payload.manager_id,)
            ).fetchone()
            if manager is None:
                raise HTTPException(status_code=404, detail="매니저를 찾을 수 없습니다")
            if payload.manager_id == user_id:
                raise HTTPException(
                    status_code=400, detail="본인을 상사로 지정할 수 없습니다"
                )
        from hair_platform import org_structure

        try:
            with db.transaction(conn):
                org_structure.set_account_boss(conn, user_id, payload.manager_id)  # 사람 인력의 상사와 함께(2026-12-11)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        audit.record(
            conn,
            user["id"],
            "user_manager_updated",
            "user",
            user_id,
            before={"manager_id": target["manager_id"]},
            after={"manager_id": payload.manager_id},
        )
        conn.commit()
        return {"id": user_id, "manager_id": payload.manager_id}

    @app.patch("/api/users/{user_id}/employee-id")
    def set_user_employee_id(
        user_id: int,
        payload: UserEmployeeIdUpdate,
        user: sqlite3.Row = Depends(require_role(Role.ADMIN)),
    ):
        """사용자 요청(2026-10-27, "사용자 등록에 사번 입력 및
        표시되도록 UI개선") — 등록 시점에 비워뒀거나 잘못 입력한 사번을
        나중에 바로잡는 전용 엔드포인트(ADMIN 전용, `.../manager`·
        `.../password`와 같은 "필드 하나당 PATCH 하나" 관례)."""
        target = conn.execute(
            "SELECT id FROM users WHERE id = ?", (user_id,)
        ).fetchone()
        if target is None:
            raise HTTPException(status_code=404, detail="사용자를 찾을 수 없습니다")
        try:
            conn.execute(
                "UPDATE users SET employee_id = ? WHERE id = ?",
                (payload.employee_id, user_id),
            )
        except sqlite3.IntegrityError as exc:
            raise HTTPException(
                status_code=409,
                detail=f"이미 등록된 사번입니다: {payload.employee_id}",
            ) from exc
        audit.record(conn, user["id"], "user_employee_id_updated", "user", user_id)
        conn.commit()
        return {"id": user_id, "employee_id": payload.employee_id}

    # 개인 알림(2026-11-30, `personal_notify`) — 내 메일 주소·받는 방식·받을 일. 본인만.
    _NOTIFY_ERRORS = {"invalid_email": "메일 주소 형식이 아닙니다", "invalid_mode": "받는 방식은 바로·하루 한 번·받지 않음 중 하나입니다",
                      "email_required": "받으려면 메일 주소가 필요합니다", "no_categories": "받을 일을 하나 이상 고르세요"}

    @app.get("/api/me/notifications")
    def get_my_notifications(user: sqlite3.Row = Depends(get_current_user)):
        from hair_platform import personal_notify

        return personal_notify.get_prefs(conn, user["id"])

    @app.put("/api/me/notifications")
    def put_my_notifications(payload: dict = Body(...), user: sqlite3.Row = Depends(get_current_user)):
        from hair_platform import personal_notify

        cats = payload.get("categories") or []
        if not isinstance(cats, list):
            raise HTTPException(status_code=400, detail="categories는 목록입니다")
        try:
            return personal_notify.set_prefs(conn, user, str(payload.get("email") or ""), str(payload.get("mode") or "off"),
                                             [str(c) for c in cats])
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=_NOTIFY_ERRORS.get(str(exc), str(exc))) from exc

    @app.post("/api/me/notifications/test")
    def test_my_notifications(user: sqlite3.Row = Depends(get_current_user)):
        from hair_platform import personal_notify

        ok, err = personal_notify.send_test(conn, user["id"])
        if not ok:
            raise HTTPException(status_code=400, detail=f"보내지 못했습니다 — {err}")
        return {"ok": True}

    @app.get("/api/me/sessions")
    def list_my_sessions(request: Request, user: sqlite3.Row = Depends(get_current_user)):
        """내 로그인 기기(2026-12-02, #11 후속) — 끊기지 않은 내 세션 목록. 본인 것만."""
        from hair_platform import user_sessions
        from hair_platform.auth import current_session_id

        return user_sessions.list_active(conn, user["id"], current_session_id(request))

    @app.post("/api/me/sessions/end-others")
    def end_my_other_sessions(request: Request, user: sqlite3.Row = Depends(get_current_user)):
        """지금 쓰는 이 로그인만 남기고 내 다른 로그인을 모두 끊는다(잃어버린 PC·공용 PC 대비)."""
        from hair_platform import user_sessions
        from hair_platform.auth import current_session_id

        ended = user_sessions.revoke_all(conn, user["id"], "user_ended", keep=current_session_id(request))
        audit.record(conn, user["id"], "user_sessions_ended", "user", user["id"], after={"ended": ended})
        conn.commit()
        return {"ended": ended}

    @app.delete("/api/me/sessions/{key}")
    def end_my_session(key: str, user: sqlite3.Row = Depends(get_current_user)):
        """내 로그인 하나 끊기 — 남의 세션은 키가 맞아도 끊지 못한다(404)."""
        from hair_platform import user_sessions

        if not user_sessions.revoke_by_key(conn, user["id"], key):
            raise HTTPException(status_code=404, detail="끊을 로그인을 찾을 수 없습니다")
        audit.record(conn, user["id"], "user_sessions_ended", "user", user["id"], after={"ended": 1})
        conn.commit()
        return {"ended": 1}

    @app.post("/api/me/password")
    def change_my_password(
        payload: MyPasswordChange,
        request: Request,
        user: sqlite3.Row = Depends(get_current_user),
    ):
        """내 비밀번호 바꾸기(2026-11-27, 사용성 평가 13번) — 예전엔 관리자 재설정밖에 없었다. 바꾸면 다른 곳(다른 브라우저·
        탭)의 로그인은 모두 끊기고, 지금 이 탭은 새 토큰으로 이어진다(`auth.password_version`)."""
        if not verify_password(payload.current_password, user["password_hash"]):
            raise HTTPException(status_code=400, detail="지금 비밀번호가 맞지 않습니다")
        new = payload.new_password or ""
        if len(new) < MIN_PASSWORD_LENGTH:
            raise HTTPException(status_code=400, detail=f"새 비밀번호는 {MIN_PASSWORD_LENGTH}자 이상이어야 합니다")
        if new == payload.current_password:
            raise HTTPException(status_code=400, detail="지금 비밀번호와 다른 비밀번호를 쓰세요")
        new_hash = hash_password(new)
        conn.execute("UPDATE users SET password_hash = ? WHERE id = ?", (new_hash, user["id"]))
        audit.record(conn, user["id"], "user_password_changed", "user", user["id"])
        conn.commit()
        pv = password_version(new_hash)
        from hair_platform import user_sessions
        from hair_platform.auth import current_session_id

        sid = current_session_id(request)
        user_sessions.revoke_all(conn, user["id"], "password_changed", keep=sid)  # 다른 기기의 로그인은 끊는다
        if request.session.get("user"):
            request.session["user"] = {**request.session["user"], "pv": pv}
        return {"status": "password_changed",
                "token": create_session_token(request.app.state.secret_key, user["id"], pv, sid)}

    @app.patch("/api/users/{user_id}/password")
    def reset_user_password(
        user_id: int,
        payload: UserPasswordReset,
        user: sqlite3.Row = Depends(require_role(Role.ADMIN)),
    ):
        """사용자 요청(2026-09-29, "비밀번호 조회/초기화 기능 추가 필요") —
        조회는 bcrypt 해시라 원리상 불가능하고, 초기화만 제공한다(ADMIN
        전용). 감사로그엔 비밀번호 값 자체를 남기지 않는다."""
        target = conn.execute(
            "SELECT id FROM users WHERE id = ?", (user_id,)
        ).fetchone()
        if target is None:
            raise HTTPException(status_code=404, detail="사용자를 찾을 수 없습니다")
        if not payload.password:
            raise HTTPException(status_code=400, detail="비밀번호를 입력해야 합니다")
        conn.execute(
            "UPDATE users SET password_hash = ? WHERE id = ?",
            (hash_password(payload.password), user_id),
        )
        audit.record(conn, user["id"], "user_password_reset", "user", user_id)
        from hair_platform import user_sessions

        user_sessions.revoke_all(conn, user_id, "password_reset")  # 그 계정의 로그인을 모두 끊는다(2026-12-02, #11)
        from hair_platform import login_guard  # 재설정하면 그 계정의 로그인 잠금도 푼다(2026-11-27, 5-2)

        name = conn.execute("SELECT username FROM users WHERE id = ?", (user_id,)).fetchone()
        if name is not None:
            login_guard.unlock(name["username"])
        conn.commit()
        return {"id": user_id, "status": "password_reset"}

    @app.patch("/api/users/{user_id}/status")
    def set_user_status(
        user_id: int,
        payload: UserStatusUpdate,
        user: sqlite3.Row = Depends(require_role(Role.ADMIN)),
    ):
        """사용자 요청(2026-09-29, "사용자 삭제 기능 필요") — `users.id`는
        audit_log/assignments/approvals/human_pool.user_id에서 NOT NULL로
        참조돼 하드 삭제가 FK 위반으로 불가능하다(감사 이력 보존과
        정면 충돌). Human/Agent Pool의 오프보딩과 같은 "비활성화" 방식을
        쓴다 — 비활성화된 계정은 로그인이 막히고(`auth.authenticate()`/
        `get_current_user()`), 이력은 그대로 남는다."""
        target = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
        if target is None:
            raise HTTPException(status_code=404, detail="사용자를 찾을 수 없습니다")
        if user_id == user["id"]:
            raise HTTPException(
                status_code=400, detail="본인 계정은 비활성화할 수 없습니다"
            )
        conn.execute(
            "UPDATE users SET is_active = ? WHERE id = ?",
            (int(payload.is_active), user_id),
        )
        audit.record(
            conn,
            user["id"],
            "user_status_updated",
            "user",
            user_id,
            before={"is_active": bool(target["is_active"])},
            after={"is_active": payload.is_active},
        )
        released = 0
        if not payload.is_active:
            from hair_platform import agent_ownership, user_sessions

            agent_ownership.demote_orphaned(conn, user["id"])  # 책임자를 잃은 자동 실행 에이전트(ACC-02)
            from hair_platform import knowledge_freshness

            knowledge_freshness.apply_leaver_policy(conn, user["id"], user_id)  # 떠난 사람이 남긴 지식(KNW-07)

            user_sessions.revoke_all(conn, user_id, "deactivated")  # 비활성화 즉시 세션도 끊는다(2026-12-02, #11)
        if not payload.is_active and target["is_active"]:
            # 꺼진 계정이 지정 승인자인 결재(대기·다음 차례)를 admin·manager 누구나로 푼다(2026-11-28) — 그대로 두면
            # 아무도 결정하지 못한다. 한 건씩 활동 기록("결재 넘김")에 남는다.
            from hair_platform import resource_lifecycle

            released = resource_lifecycle.transfer_approvals(conn, user["id"], user_id, None)
        conn.commit()
        return {"id": user_id, "is_active": payload.is_active, "approvals_released": released}

    @app.patch("/api/users/{user_id}/role")
    def set_user_role(user_id: int, payload: dict = Body(...), user: sqlite3.Row = Depends(require_role(Role.ADMIN))):
        """계정 유형 바꾸기(2026-12-11) — 예전엔 만들 때만 정할 수 있어, 승진하거나 자리를 옮긴 사람의 권한을 바꿀 수 없었다."""
        from hair_platform import resource_lifecycle

        target = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
        if target is None:
            raise HTTPException(status_code=404, detail="사용자를 찾을 수 없습니다")
        try:
            role = Role(payload.get("role"))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="없는 계정 유형입니다") from exc
        if user_id == user["id"]:
            raise HTTPException(status_code=400, detail="본인의 계정 유형은 바꿀 수 없습니다 — 다른 관리자에게 부탁하세요")
        if role.value == target["role"]:
            return {"id": user_id, "role": role.value, "approvals_released": 0}
        conn.execute("UPDATE users SET role = ?, is_hr = CASE WHEN ? = 'viewer' THEN 0 ELSE is_hr END WHERE id = ?",
                     (role.value, role.value, user_id))
        audit.record(conn, user["id"], "user_role_changed", "user", user_id, before={"role": target["role"]}, after={"role": role.value})
        if role.value == "viewer":
            from hair_platform import agent_ownership

            agent_ownership.demote_orphaned(conn, user["id"])  # 열람자는 책임자가 될 수 없다(ACC-02)
        released = 0
        if target["role"] in ("admin", "manager") and role.value not in ("admin", "manager"):
            released = resource_lifecycle.transfer_approvals(conn, user["id"], user_id, None)  # 이제 결정할 수 없는 결재를 풀어 준다
        conn.commit()
        return {"id": user_id, "role": role.value, "approvals_released": released}

    @app.patch("/api/users/{user_id}/hr")
    def set_user_hr(user_id: int, payload: dict = Body(...), user: sqlite3.Row = Depends(require_role(Role.ADMIN))):
        """인사 관리자로 정하기·해제(2026-12-11)."""
        target = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
        if target is None:
            raise HTTPException(status_code=404, detail="사용자를 찾을 수 없습니다")
        on = payload.get("is_hr")
        if not isinstance(on, bool):
            raise HTTPException(status_code=400, detail="is_hr는 true 또는 false입니다")
        if on and target["role"] == "viewer":
            raise HTTPException(status_code=400, detail="열람자는 인사 관리자가 될 수 없습니다 — 계정 유형을 먼저 바꾸세요")
        conn.execute("UPDATE users SET is_hr = ? WHERE id = ?", (int(on), user_id))
        audit.record(conn, user["id"], "user_hr_changed", "user", user_id, before={"is_hr": bool(target["is_hr"])}, after={"is_hr": on})
        conn.commit()
        return {"id": user_id, "is_hr": on}

    @app.get("/api/users")
    def list_users(user: sqlite3.Row = Depends(require_role(Role.ADMIN))):
        """코드 재점검(2026-09-26)에서 발견한 누락 보완 — PATCH .../manager를
        쓰려면 상사로 지정할 user_id를 조회할 방법이 있어야 하는데 없었다."""
        rows = conn.execute(
            "SELECT id, username, role, manager_id, is_active, employee_id, is_hr "
            "FROM users ORDER BY id"
        ).fetchall()
        return [{**dict(row), "is_active": bool(row["is_active"]), "is_hr": bool(row["is_hr"])} for row in rows]

    @app.get("/api/users/names")
    def list_user_names(
        user: sqlite3.Row = Depends(require_people),
    ):
        """사용자 보고(2026-10-06, "사람 인력으로 등록되어 있지만 사용자
        관리에 등록되지 않은 경우 로그인도 안 돼 일을 할 수 없다")로 추가
        — "사람 인력 등록" 화면(ADMIN/MANAGER 둘 다 접근 가능)이 "이미
        만들어진 계정 중에서 골라 연결"하려면 계정 목록을 읽을 수 있어야
        하는데, `GET /api/users`는 ADMIN 전용이라 MANAGER는 못 쓴다.
        `/api/skill-pool/names`와 같은 이유로 — 관리 목적의 전체 레코드
        (manager_id·is_active 등)가 아니라 연결 용도로 꼭 필요한 최소
        정보(id/username/role)만, 그 화면과 같은 권한 범위로 노출한다.
        비활성 계정은 연결 대상에서 의미가 없어 제외한다."""
        rows = conn.execute(
            "SELECT id, username, role FROM users WHERE is_active = 1 ORDER BY username"
        ).fetchall()
        return [dict(row) for row in rows]
