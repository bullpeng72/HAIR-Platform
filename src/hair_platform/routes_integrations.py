"""연동 설정 API(2026-11-25 — `create_app()` 분리 1단계, 기술 부채 정리).

`create_app()`이 5,900줄을 넘는 한 함수라(모든 라우트가 그 안의 클로저) 읽고 고치기 어려웠다. 자기완결적인 라우트
묶음부터 모듈로 옮긴다 — 이 파일은 "연동 설정" 화면이 쓰는 API(개인 API 키·코드 저장소 등록·기본 구성 점검·외부
알림·정기 실행·이벤트 트리거)이고, 본문은 옮기기 전과 한 글자도 다르지 않다(같은 경로·권한·응답).

다음 묶음도 같은 방식으로 옮긴다: `register(app, conn)` 함수 하나에 라우트를 정의하고 `create_app()`에서 부른다.
라우트가 `create_app()` 안의 다른 지역 함수에 기대면 그 함수를 먼저 모듈 수준으로 옮긴다.
"""

from __future__ import annotations

import sqlite3

from fastapi import Body, Depends, FastAPI, HTTPException, Request
from fastapi.routing import APIRoute

from hair_platform import diagnostics  # 삼킨 오류 기록(2026-12-02)
from hair_platform.auth import Role, get_current_user, require_role
from hair_platform.models import (
    ActiveToggle,
    ApiKeyCreate,
    AutomationTriggerCreate,
    CodeRepositoryActive,
    CodeRepositoryCreate,
    ConfigCheckApply,
    NotifyConfigUpdate,
    PipelineScheduleCreate,
)


def register(app: FastAPI, conn: sqlite3.Connection) -> None:
    """연동 설정 라우트를 `app`에 등록한다(`create_app()`이 부른다)."""
    # ---------- 개인 API 키(2026-11-23, P1-5 — `integrations.py`) ----------
    @app.get("/api/api-keys")
    def list_api_keys_endpoint(
        all_users: bool = False,
        user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER, Role.MEMBER)),
    ):
        """내 키 목록(원문 토큰은 다시 볼 수 없다). admin은 `all_users=true`로 전체를 본다."""
        from hair_platform import integrations

        if all_users and user["role"] != Role.ADMIN.value:
            raise HTTPException(status_code=403, detail="전체 키 목록은 admin만 볼 수 있습니다")
        return integrations.list_api_keys(conn, None if all_users else user["id"])

    @app.post("/api/api-keys", status_code=201)
    def create_api_key_endpoint(
        payload: ApiKeyCreate,
        user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER, Role.MEMBER)),
    ):
        from hair_platform import integrations

        try:
            return integrations.create_api_key(conn, user["id"], payload.name)
        except ValueError as exc:
            detail = {"empty_name": "키 이름을 입력하세요",
                      "too_many_keys": "사용 중인 키가 너무 많습니다(최대 10개) — 쓰지 않는 키를 폐기하세요"}.get(str(exc), str(exc))
            raise HTTPException(status_code=400, detail=detail) from exc

    @app.delete("/api/api-keys/{key_id}")
    def revoke_api_key_endpoint(
        key_id: int,
        user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER, Role.MEMBER)),
    ):
        from hair_platform import integrations

        try:
            integrations.revoke_api_key(conn, user["id"], key_id, user["role"] == Role.ADMIN.value)
        except ValueError as exc:
            raise HTTPException(status_code=404, detail="API 키를 찾을 수 없습니다") from exc
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail="본인 키만 폐기할 수 있습니다") from exc
        return {"id": key_id, "revoked": True}

    # ---------- 코드 저장소 읽기 연동(2026-11-24, P0-3 1단계 — `code_repos.py`, admin) ----------
    _REPO_ERROR_KO = {
        "invalid_name": "저장소 이름은 글자·숫자·._- 60자 이내로 입력하세요(에이전트가 이 이름으로 부릅니다)",
        "path_not_found": "서버에 그 경로가 없습니다(이 서버 PC 안의 폴더 경로를 입력하세요)",
        "not_a_git_repository": "Git 저장소가 아닙니다",
        "name_already_exists": "같은 이름의 저장소가 이미 있습니다",
        "repository_not_found": "저장소를 찾을 수 없습니다",
        "git_not_installed": "서버에 git이 설치돼 있지 않습니다",
    }

    @app.get("/api/code-repositories/available")
    def list_available_code_repositories(user: sqlite3.Row = Depends(get_current_user)):
        """Agent가 읽을 수 있는 코드 저장소(2026-11-28, 개발 신입 관점 Phase A-3) — 목록이 admin 전용이라 개발자가
        Agent가 코드베이스를 볼 수 있는지, 어떤 이름으로 부를지 알 수 없었다. 켜진 저장소의 이름·설명·현재 브랜치만
        (서버 경로는 주지 않는다)."""
        from hair_platform import code_repos

        out = []
        for r in code_repos.list_repositories(conn):
            try:
                branch = code_repos._git(r["path"], "rev-parse", "--abbrev-ref", "HEAD").strip()
            except Exception as _exc:  # noqa: BLE001 — 경로가 사라졌거나 git 오류여도 목록은 보인다
                diagnostics.swallowed("routes_integrations.register.list_available_code_repositories", _exc)
                branch = None
            out.append({"name": r["name"], "description": r["description"], "branch": branch})
        return out

    @app.get("/api/code-repositories")
    def list_code_repositories_endpoint(user: sqlite3.Row = Depends(require_role(Role.ADMIN))):
        from hair_platform import code_repos

        return code_repos.list_repositories(conn, include_inactive=True)

    @app.post("/api/code-repositories", status_code=201)
    def register_code_repository_endpoint(
        payload: CodeRepositoryCreate, user: sqlite3.Row = Depends(require_role(Role.ADMIN))
    ):
        from hair_platform import code_repos

        try:
            return code_repos.register_repository(conn, user["id"], payload.name, payload.path, payload.description)
        except code_repos.RepoError as exc:
            # 커밋이 하나도 없는 저장소 등 git 자체 메시지는 그대로 보여 준다.
            raise HTTPException(status_code=400, detail=_REPO_ERROR_KO.get(str(exc), str(exc))) from exc

    @app.patch("/api/code-repositories/{repo_id}")
    def set_code_repository_active_endpoint(
        repo_id: int, payload: CodeRepositoryActive, user: sqlite3.Row = Depends(require_role(Role.ADMIN))
    ):
        from hair_platform import code_repos

        try:
            code_repos.set_repository_active(conn, user["id"], repo_id, payload.is_active)
        except code_repos.RepoError as exc:
            raise HTTPException(status_code=404, detail=_REPO_ERROR_KO.get(str(exc), str(exc))) from exc
        return {"id": repo_id, "is_active": payload.is_active}

    # ---------- 사내 DB 조회 연동(2026-11-26, P1-9 — `data_connectors.py`, admin) ----------
    @app.get("/api/data-connections")
    def list_data_connections_endpoint(user: sqlite3.Row = Depends(require_role(Role.ADMIN))):
        from hair_platform import data_connectors

        return data_connectors.list_connections(conn, include_inactive=True)

    @app.post("/api/data-connections", status_code=201)
    def register_data_connection_endpoint(
        payload: dict = Body(...), user: sqlite3.Row = Depends(require_role(Role.ADMIN))
    ):
        from hair_platform import data_connectors

        try:
            return data_connectors.register(
                conn, user["id"], str(payload.get("name") or ""), str(payload.get("kind") or ""),
                str(payload.get("target") or ""), username=payload.get("username") or None,
                password_env=payload.get("password_env") or None, description=str(payload.get("description") or ""),
                row_limit=int(payload.get("row_limit") or data_connectors.DEFAULT_ROW_LIMIT),
            )
        except (data_connectors.ConnectorError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.patch("/api/data-connections/{connection_id}")
    def set_data_connection_active_endpoint(
        connection_id: int, payload: dict = Body(...), user: sqlite3.Row = Depends(require_role(Role.ADMIN))
    ):
        from hair_platform import data_connectors

        try:
            return data_connectors.set_active(conn, user["id"], connection_id, bool(payload.get("is_active")))
        except data_connectors.ConnectorError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.post("/api/data-connections/{connection_id}/test")
    def test_data_connection_endpoint(connection_id: int, user: sqlite3.Row = Depends(require_role(Role.ADMIN))):
        """연결 확인 — 테이블 목록을 읽어 본다(쓰기 없음)."""
        from hair_platform import data_connectors

        try:
            row = data_connectors.get(conn, connection_id)
            return {"ok": True, "tables": data_connectors.list_tables(conn, row["name"])}
        except data_connectors.ConnectorError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    # ---------- 메일 수신함 읽기(2026-11-26, P1-9 2단계 — `mail_inbox.py`, admin) ----------
    @app.get("/api/mail-inboxes")
    def list_mail_inboxes_endpoint(user: sqlite3.Row = Depends(require_role(Role.ADMIN))):
        from hair_platform import mail_inbox

        return mail_inbox.list_inboxes(conn, include_inactive=True)

    @app.post("/api/mail-inboxes", status_code=201)
    def register_mail_inbox_endpoint(payload: dict = Body(...), user: sqlite3.Row = Depends(require_role(Role.ADMIN))):
        from hair_platform import mail_inbox

        try:
            return mail_inbox.register(
                conn, user["id"], str(payload.get("name") or ""), str(payload.get("host") or ""),
                str(payload.get("username") or ""), str(payload.get("password_env") or ""),
                port=int(payload.get("port") or 993), folder=str(payload.get("folder") or "INBOX"),
                visibility=str(payload.get("visibility") or "admin"), description=str(payload.get("description") or ""),
            )
        except (mail_inbox.MailError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.patch("/api/mail-inboxes/{inbox_id}")
    def update_mail_inbox_endpoint(inbox_id: int, payload: dict = Body(...),
                                   user: sqlite3.Row = Depends(require_role(Role.ADMIN))):
        from hair_platform import mail_inbox

        try:
            return mail_inbox.update(
                conn, user["id"], inbox_id,
                is_active=bool(payload["is_active"]) if "is_active" in payload else None,
                visibility=str(payload["visibility"]) if payload.get("visibility") else None,
            )
        except mail_inbox.MailError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/mail-inboxes/{inbox_id}/test")
    def test_mail_inbox_endpoint(inbox_id: int, user: sqlite3.Row = Depends(require_role(Role.ADMIN))):
        """연결 확인 — admin 본인 이름으로 최근 1일 메일을 검색해 본다(읽기 전용)."""
        from hair_platform import knowledge_access, mail_inbox

        try:
            box = mail_inbox.get(conn, inbox_id)
            if not box["is_active"]:
                raise mail_inbox.MailError("꺼진 메일함입니다")
            with knowledge_access.as_viewer(user["id"]):
                found = mail_inbox.search(conn, box["name"], days=1, limit=5)
            return {"ok": True, "recent": len(found)}
        except mail_inbox.MailError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    # ---------- 캘린더 읽기(2026-11-26, P1-9 3단계 — `calendar_feeds.py`, admin) ----------
    @app.get("/api/calendar-feeds")
    def list_calendar_feeds_endpoint(user: sqlite3.Row = Depends(require_role(Role.ADMIN))):
        from hair_platform import calendar_feeds

        return calendar_feeds.list_feeds(conn, include_inactive=True)

    @app.post("/api/calendar-feeds", status_code=201)
    def register_calendar_feed_endpoint(payload: dict = Body(...), user: sqlite3.Row = Depends(require_role(Role.ADMIN))):
        from hair_platform import calendar_feeds

        try:
            return calendar_feeds.register(
                conn, user["id"], str(payload.get("name") or ""), str(payload.get("source_kind") or ""),
                str(payload.get("source") or ""), visibility=str(payload.get("visibility") or "admin"),
                description=str(payload.get("description") or ""),
            )
        except (calendar_feeds.CalendarError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.patch("/api/calendar-feeds/{feed_id}")
    def update_calendar_feed_endpoint(feed_id: int, payload: dict = Body(...),
                                      user: sqlite3.Row = Depends(require_role(Role.ADMIN))):
        from hair_platform import calendar_feeds

        try:
            return calendar_feeds.update(
                conn, user["id"], feed_id,
                is_active=bool(payload["is_active"]) if "is_active" in payload else None,
                visibility=str(payload["visibility"]) if payload.get("visibility") else None,
            )
        except calendar_feeds.CalendarError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/calendar-feeds/{feed_id}/test")
    def test_calendar_feed_endpoint(feed_id: int, user: sqlite3.Row = Depends(require_role(Role.ADMIN))):
        """연결 확인 — admin 본인 이름으로 오늘부터 30일 일정을 읽어 본다(읽기 전용)."""
        from hair_platform import calendar_feeds, knowledge_access

        try:
            feed = calendar_feeds.get(conn, feed_id)
            if not feed["is_active"]:
                raise calendar_feeds.CalendarError("꺼진 캘린더입니다")
            calendar_feeds._CACHE.pop(feed_id, None)
            with knowledge_access.as_viewer(user["id"]):
                r = calendar_feeds.events_between(conn, feed["name"], days=30)
            # 테스트용 ICS는 과거 날짜일 수 있어, 30일 안이 비면 전체 VEVENT 수도 알려 준다
            total = len(calendar_feeds.parse_events(calendar_feeds._fetch(conn.execute(
                "SELECT * FROM calendar_feeds WHERE id = ?", (feed_id,)).fetchone()), calendar_feeds.local_tz()))
            return {"ok": True, "upcoming": len(r["events"]), "events": total, "tz": r["tz"]}
        except calendar_feeds.CalendarError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    # ---------- 연결 상태 한눈에(2026-11-26, 개선 계획 2-3 — `connection_health.py`, admin) ----------
    @app.get("/api/admin/connection-status")
    def connection_status_endpoint(user: sqlite3.Row = Depends(require_role(Role.ADMIN))):
        from hair_platform import connection_health

        return {"items": connection_health.summary(conn), "warnings": connection_health.warnings(conn)}

    # ---------- 시스템 상태 한눈에(2026-11-27, 사용성 평가 11번 — `system_status.py`, admin) ----------
    @app.get("/api/admin/system-status")
    def system_status_endpoint(user: sqlite3.Row = Depends(require_role(Role.ADMIN))):
        from hair_platform import system_status

        return system_status.summary(conn)

    # ---------- "넘어간 오류" 확인(2026-12-21, 사용자 요청 — 한 번 보고 나면 서버 재시작 전까지 지울 길이 없었다)
    @app.post("/api/admin/system-status/{key}/ack")
    def ack_system_status_item(key: str, user: sqlite3.Row = Depends(require_role(Role.ADMIN))):
        """경고 항목을 "확인했다"고 표시해 당장은 가라앉힌다 — 기록(횟수·마지막 오류)은 남고, 그 뒤 또 나면 1시간을
        기다리지 않고 바로 다시 경고로 뜬다. 지금은 "넘어간 오류"(`diagnostics`)만 지원한다 — 나머지 항목은 매번
        새로 계산돼 "확인"할 상태 자체가 없다."""
        from hair_platform import audit, diagnostics, system_status

        if key != "swallowed":
            raise HTTPException(status_code=400, detail="이 항목은 확인 기능을 지원하지 않습니다")
        diagnostics.ack()
        audit.record(conn, user["id"], "system_status_acked", "diagnostics", None, after={"key": key})
        conn.commit()
        return system_status.summary(conn)

    # ---------- 작업 프로세스 상태(2026-11-26, P1-6 2단계 — `job_queue.py`, admin) ----------
    @app.get("/api/admin/code-run-status")
    def get_code_run_status(user: sqlite3.Row = Depends(require_role(Role.ADMIN))):
        """개발 결과물 테스트를 실제로 돌릴 수 있는가(2026-11-28, 개발 신입 관점 Phase B-7) — 홈 관리 점검용.
        docker(격리) | local(HAIR_ALLOW_LOCAL_CODE_RUN=1) | None(실행 안 함 → 테스트 결과가 늘 '미평가')."""
        from hair_platform import code_tests

        return {"mode": code_tests._isolation()}

    @app.get("/api/admin/worker-status")
    def worker_status_endpoint(user: sqlite3.Row = Depends(require_role(Role.ADMIN))):
        from hair_platform import job_queue

        return {**job_queue.status(conn), "warnings": job_queue.warnings(conn)}

    # ---------- 기본 구성 점검(2026-11-23, P2-10 — `config_check.py`, admin) ----------
    @app.get("/api/admin/config-check")
    def config_check_endpoint(user: sqlite3.Row = Depends(require_role(Role.ADMIN))):
        from hair_platform import config_check

        return config_check.check(conn)

    @app.post("/api/admin/config-check/apply")
    def config_check_apply_endpoint(
        payload: ConfigCheckApply, user: sqlite3.Row = Depends(require_role(Role.ADMIN))
    ):
        from hair_platform import config_check

        return config_check.apply(conn, user["id"], payload.item_ids)

    # ---------- 외부 알림 웹훅(2026-11-23, P1-5 — `integrations.py`, admin) ----------
    @app.get("/api/integrations/notify")
    def get_notify_config_endpoint(user: sqlite3.Row = Depends(require_role(Role.ADMIN))):
        from hair_platform import integrations

        return {**integrations.get_notify_config(conn), "available_events": integrations.NOTIFY_EVENTS}

    @app.put("/api/integrations/notify")
    def set_notify_config_endpoint(
        payload: NotifyConfigUpdate, user: sqlite3.Row = Depends(require_role(Role.ADMIN))
    ):
        from hair_platform import integrations

        try:
            return integrations.set_notify_config(conn, user["id"], payload.webhook_url, payload.events,
                                                  payload.emails)
        except ValueError as exc:
            msg = str(exc)
            detail = ("웹훅 URL은 http:// 또는 https://로 시작해야 합니다" if msg == "invalid_webhook_url"
                      else "사설망·내부망 주소는 웹훅으로 쓸 수 없습니다" if msg == "webhook_url_not_allowed"
                      else "메일 주소 형식이 맞지 않습니다: " + msg.split(":", 1)[1] if msg.startswith("invalid_emails")
                      else f"메일 수신자는 {integrations.MAX_NOTIFY_EMAILS}명까지입니다" if msg == "too_many_emails"
                      else msg)
            raise HTTPException(status_code=400, detail=detail) from exc

    # ---------- Slack 양방향 결재(2027-01-01, 사용성 개선 제안 — `slack_approvals.py`) ----------
    @app.get("/api/integrations/slack")
    def get_slack_config_endpoint(user: sqlite3.Row = Depends(require_role(Role.ADMIN))):
        from hair_platform import integrations

        return {"configured": integrations.slack_signing_secret(conn) is not None,
                "is_slack_webhook": integrations.is_slack_webhook(integrations.get_notify_config(conn)["webhook_url"])}

    @app.put("/api/integrations/slack-signing-secret")
    def set_slack_signing_secret_endpoint(payload: dict = Body(...), user: sqlite3.Row = Depends(require_role(Role.ADMIN))):
        """Slack 앱(Basic Information → Signing Secret)에서 그대로 복사해 붙인다. 인터랙티브 버튼
        (승인/반려)을 켜려면 Slack 앱에서 Interactivity Request URL도 이 서버의
        `/api/integrations/slack/interactive`로 등록해야 한다(admin이 Slack 쪽에서 직접)."""
        from hair_platform import integrations

        return integrations.set_slack_signing_secret(conn, user["id"], payload.get("secret"))

    def _find_decide_endpoint():
        """`/api/approvals/{approval_id}/decide`의 원본 함수 — 결재 판단 로직(배정 확정·파이프라인
        재개·수치 확인 등)을 여기서 다시 만들지 않고 그대로 부르기 위해서다. FastAPI는 `Depends(...)`를
        매개변수 기본값으로만 쓰므로, 인자를 직접 다 채워 부르면 그 라우트와 똑같이 동작한다."""
        for route in app.routes:
            if isinstance(route, APIRoute) and route.path == "/api/approvals/{approval_id}/decide" and "POST" in (route.methods or ()):
                return route.endpoint
        return None

    @app.post("/api/integrations/slack/interactive")
    async def slack_interactive_endpoint(request: Request):
        """Slack이 인터랙티브 버튼(승인/반려)을 누르면 호출하는 콜백 — HAIR 로그인 없이 Slack 서명만으로
        확인한다. 결정 자체는 `/api/approvals/{id}/decide`를 그대로 불러 처리하므로, 그 라우트의 모든
        검사(자기 승인 금지·지정 승인자·수치 확인 등)가 여기서도 똑같이 적용된다."""
        from fastapi import BackgroundTasks

        from hair_platform import integrations, slack_approvals
        from hair_platform.models import ApprovalDecision

        secret = integrations.slack_signing_secret(conn)
        if not secret:
            raise HTTPException(status_code=404, detail="슬랙 연동이 설정되지 않았습니다")
        body = await request.body()
        if not slack_approvals.verify_signature(
            secret, request.headers.get("x-slack-request-timestamp", ""), body,
            request.headers.get("x-slack-signature", ""),
        ):
            raise HTTPException(status_code=401, detail="서명이 유효하지 않습니다")
        import json as _json
        import urllib.parse

        form = urllib.parse.parse_qs(body.decode("utf-8"))
        try:
            action_payload = _json.loads((form.get("payload") or [""])[0])
        except ValueError:
            raise HTTPException(status_code=400, detail="payload 형식이 아닙니다") from None
        actions = action_payload.get("actions") or []
        if not actions:
            return {"response_type": "ephemeral", "text": "처리할 동작이 없습니다."}
        claim = slack_approvals.consume_token(conn, actions[0].get("value") or "")
        if claim is None:
            return {"response_type": "ephemeral", "text": "이미 처리됐거나 오래된 버튼입니다 — HAIR 화면에서 확인하세요."}
        actor = conn.execute("SELECT * FROM users WHERE id = ?", (claim["actor_id"],)).fetchone()
        if actor is None or not actor["is_active"] or actor["role"] not in (Role.ADMIN.value, Role.MANAGER.value):
            return {"response_type": "ephemeral", "text": "이 계정으로는 처리할 수 없습니다 — HAIR 화면에서 확인하세요."}
        endpoint = _find_decide_endpoint()
        if endpoint is None:
            return {"response_type": "ephemeral", "text": "서버 설정 오류로 처리하지 못했습니다 — HAIR 화면에서 확인하세요."}
        approve = claim["decision"] == "approved"
        # 반려는 사유가 필수(`_check_decision_input`) — 버튼은 글을 못 받으니 기본 문구를 넣는다. 자세한
        # 사유는 화면에서 보완하도록 안내한다(Slack 모달로 입력을 받는 건 이 시범 범위 밖).
        reason = None if approve else "Slack에서 반려함 — 자세한 사유는 HAIR 화면에서 보완하세요."
        try:
            endpoint(approval_id=claim["approval_id"], payload=ApprovalDecision(approve=approve, reason=reason),
                     background_tasks=BackgroundTasks(), user=actor)
        except HTTPException as exc:
            return {"response_type": "ephemeral", "text": f"처리하지 못했습니다({exc.detail}) — HAIR 화면에서 확인하세요."}
        label = "승인" if claim["decision"] == "approved" else "반려"
        return {"response_type": "in_channel", "replace_original": True,
                "text": f"#{claim['approval_id']} 결재를 {label}했습니다."}

    @app.post("/api/integrations/notify/test")
    def test_notify_endpoint(user: sqlite3.Row = Depends(require_role(Role.ADMIN))):
        """웹훅과 메일(설정된 것만)에 테스트를 보낸다(2026-11-24 — 메일 채널 추가)."""
        from hair_platform import integrations

        cfg = integrations.get_notify_config(conn)
        if not cfg["webhook_url"] and not cfg["emails"]:
            raise HTTPException(status_code=400, detail="먼저 웹훅 URL이나 메일 수신자를 저장하세요")
        results = {}
        if cfg["webhook_url"]:
            results["webhook"] = integrations.send_webhook(cfg["webhook_url"], "[HAIR] 알림 연결 테스트입니다.")
        if cfg["emails"]:
            results["email"] = integrations.send_email(cfg["emails"], "[HAIR] 알림 연결 테스트",
                                                       "[HAIR] 메일 알림 연결 테스트입니다.")
        errors = [f"{'웹훅' if k == 'webhook' else '메일'}: {err}" for k, (ok, err) in results.items() if not ok]
        return {"ok": not errors, "error": " / ".join(errors) or None,
                "channels": {k: ok for k, (ok, _err) in results.items()}}

    # ---------- 정기 실행(2026-11-23, P1-5 — `automation.py`, admin/manager) ----------
    _SCHEDULE_ERRORS = {
        "empty_name": "이름을 입력하세요",
        "empty_brief_text": "업무 요청 내용을 입력하세요",
        "empty_role_name": "할 일 역할을 입력하세요",
        "invalid_interval": "반복 주기를 고르세요",
        "weekday_required": "매주 실행은 요일을 골라야 합니다",
        "invalid_time": "시각은 HH:MM(00:00~23:59) 형식이어야 합니다",
        "pipeline_template_not_found": "파이프라인 템플릿을 찾을 수 없습니다",
        "pipeline_template_inactive": "비활성화된 파이프라인 템플릿입니다",
        "schedule_not_found": "정기 실행을 찾을 수 없습니다",
    }

    @app.get("/api/pipeline-schedules")
    def list_pipeline_schedules(user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER))):
        from hair_platform import automation

        return automation.list_schedules(conn)

    @app.post("/api/pipeline-schedules", status_code=201)
    def create_pipeline_schedule(
        payload: PipelineScheduleCreate,
        user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER)),
    ):
        from hair_platform import automation

        try:
            return automation.create_schedule(conn, user["id"], payload.model_dump())
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=_SCHEDULE_ERRORS.get(str(exc), str(exc))) from exc

    @app.patch("/api/pipeline-schedules/{schedule_id}")
    def toggle_pipeline_schedule(
        schedule_id: int, payload: ActiveToggle,
        user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER)),
    ):
        from hair_platform import automation

        try:
            return automation.set_active(conn, user["id"], schedule_id, payload.active)
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=_SCHEDULE_ERRORS.get(str(exc), str(exc))) from exc

    @app.delete("/api/pipeline-schedules/{schedule_id}")
    def delete_pipeline_schedule(
        schedule_id: int, user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER))
    ):
        from hair_platform import automation

        try:
            automation.delete_schedule(conn, user["id"], schedule_id)
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=_SCHEDULE_ERRORS.get(str(exc), str(exc))) from exc
        return {"id": schedule_id, "deleted": True}

    # ---------- 이벤트 트리거(2026-11-24, P1-5 — `triggers.py`, admin/manager — 정기 실행과 같은 권한) ----------
    @app.get("/api/automation-triggers")
    def list_automation_triggers(user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER))):
        from hair_platform import triggers

        return {"events": triggers.EVENTS, "max_chain_depth": triggers.MAX_CHAIN_DEPTH,
                "triggers": triggers.list_all(conn)}

    @app.post("/api/automation-triggers", status_code=201)
    def create_automation_trigger(
        payload: AutomationTriggerCreate, user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER))
    ):
        from hair_platform import triggers

        try:
            return triggers.create(conn, user["id"], payload.model_dump())
        except triggers.TriggerError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.patch("/api/automation-triggers/{trigger_id}")
    def toggle_automation_trigger(
        trigger_id: int, payload: ActiveToggle,
        user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER)),
    ):
        from hair_platform import triggers

        try:
            return triggers.set_active(conn, user["id"], trigger_id, payload.active)
        except LookupError as exc:
            raise HTTPException(status_code=404, detail="트리거를 찾을 수 없습니다") from exc

    # ---------- 외부 입력 트리거(2026-11-27, AI Native 분석 4단계 — `inbound`) ----------
    @app.get("/api/inbound-triggers")
    def list_inbound_triggers(user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER))):
        from hair_platform import inbound

        return {"sources": inbound.SOURCES, "triggers": inbound.list_all(conn)}

    @app.post("/api/inbound-triggers", status_code=201)
    def create_inbound_trigger(payload: dict = Body(...), user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER))):
        """메일·웹훅·일정으로 파이프라인을 시작하는 트리거. 웹훅이면 응답의 `token`은 이때 한 번만 보인다."""
        from hair_platform import inbound

        try:
            return inbound.create(conn, user["id"], payload)
        except (inbound.InboundError, ValueError, TypeError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/inbound-triggers/{trigger_id}/events")
    def list_inbound_events(trigger_id: int, user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER))):
        from hair_platform import inbound

        return inbound.recent_events(conn, trigger_id)

    @app.get("/api/inbound-triggers/{trigger_id}/metrics")
    def inbound_trigger_metrics(trigger_id: int, user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER))):
        """고객 쪽 성과 지표(2026-12-17, 운영 표준 VAL-08) — 해결률·재문의율·사람 전환 뒤 해결 시간(사람 전환율은 관찰만)."""
        from hair_platform import inbound

        return inbound.metrics(conn, trigger_id)

    @app.patch("/api/inbound-triggers/{trigger_id}")
    def toggle_inbound_trigger(trigger_id: int, payload: ActiveToggle,
                               user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER))):
        from hair_platform import inbound

        try:
            return inbound.set_active(conn, user["id"], trigger_id, payload.active)
        except LookupError as exc:
            raise HTTPException(status_code=404, detail="트리거를 찾을 수 없습니다") from exc

    @app.delete("/api/inbound-triggers/{trigger_id}")
    def delete_inbound_trigger(trigger_id: int, user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER))):
        from hair_platform import inbound

        try:
            inbound.delete(conn, user["id"], trigger_id)
        except LookupError as exc:
            raise HTTPException(status_code=404, detail="트리거를 찾을 수 없습니다") from exc
        return {"deleted": True}

    @app.post("/api/inbound/{trigger_id}", status_code=202)
    async def receive_inbound_webhook(trigger_id: int, request: Request):
        """외부 시스템이 보내는 일(로그인 없음 — 트리거 토큰: `X-HAIR-Token` 헤더). 받은 일은 곧바로 시작 대기열에 들어간다.
        `{"id": 외부 식별자(중복 방지), "title": ..., "text": ...}` 권장 — 다른 JSON도 통째로 받는다(최대 2만 자).
        본문은 64KB를 넘으면 읽기 전에(선언 길이) 또는 읽는 도중에 거절한다(413) — 큰 본문을 메모리에 다 올리지 않는다.
        시간당 받기 상한(실행 상한 × 5)을 넘으면 429."""
        import json as _json

        from starlette.concurrency import run_in_threadpool

        from hair_platform import inbound

        declared = request.headers.get("content-length")
        if declared and declared.isdigit() and int(declared) > inbound.MAX_BODY_BYTES:
            raise HTTPException(status_code=413, detail="payload_too_large")
        chunks, size = [], 0
        async for chunk in request.stream():
            size += len(chunk)
            if size > inbound.MAX_BODY_BYTES:
                raise HTTPException(status_code=413, detail="payload_too_large")
            chunks.append(chunk)
        try:
            payload = _json.loads(b"".join(chunks) or b"null")
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="body_must_be_json") from exc
        if not isinstance(payload, dict):
            raise HTTPException(status_code=400, detail="body_must_be_json_object")
        token = request.headers.get("x-hair-token", "")

        def _receive():
            result = inbound.receive_webhook(conn, trigger_id, token, payload)
            if result["accepted"]:
                inbound.fire(conn, trigger_id=trigger_id)
            return result

        try:
            return await run_in_threadpool(_receive)  # DB 작업은 다른 라우트처럼 스레드에서
        except PermissionError as exc:
            raise HTTPException(status_code=401, detail="토큰이 맞지 않습니다") from exc
        except inbound.InboundError as exc:
            code = {"payload_too_large": 413, "rate_limited": 429}.get(str(exc), 409)
            raise HTTPException(status_code=code, detail=str(exc)) from exc

    # ---------- 결재 후 실행 동작(2026-11-27, 4단계 — `stage_actions`, admin) ----------
    @app.get("/api/stage-actions")
    def list_stage_actions(user: sqlite3.Row = Depends(require_role(Role.ADMIN))):
        from hair_platform import integrations, stage_actions

        return {"kinds": stage_actions.KINDS, "actions": stage_actions.list_all(conn),
                "executions": stage_actions.recent_executions(conn),
                "smtp_configured": integrations.smtp_settings() is not None}

    @app.put("/api/pipeline-stages/{stage_id}/action")
    def put_stage_action(stage_id: int, payload: dict = Body(...), user: sqlite3.Row = Depends(require_role(Role.ADMIN))):
        """`{"kind": "email"|"chat"|"json_webhook", "config": {...}, "is_active": true}`"""
        from hair_platform import stage_actions

        try:
            return stage_actions.set_action(conn, user["id"], stage_id, str(payload.get("kind") or ""),
                                            payload.get("config") or {}, bool(payload.get("is_active", True)))
        except LookupError as exc:
            raise HTTPException(status_code=404, detail="단계를 찾을 수 없습니다") from exc
        except stage_actions.ActionError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.delete("/api/pipeline-stages/{stage_id}/action")
    def delete_stage_action(stage_id: int, user: sqlite3.Row = Depends(require_role(Role.ADMIN))):
        from hair_platform import stage_actions

        try:
            stage_actions.remove_action(conn, user["id"], stage_id)
        except LookupError as exc:
            raise HTTPException(status_code=404, detail="실행 동작이 없습니다") from exc
        return {"deleted": True}

    @app.delete("/api/automation-triggers/{trigger_id}")
    def delete_automation_trigger(
        trigger_id: int, user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER))
    ):
        from hair_platform import triggers

        try:
            triggers.delete(conn, user["id"], trigger_id)
        except LookupError as exc:
            raise HTTPException(status_code=404, detail="트리거를 찾을 수 없습니다") from exc
        return {"id": trigger_id, "deleted": True}
