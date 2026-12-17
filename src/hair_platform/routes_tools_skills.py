"""도구·스킬 API — 도구 풀, 도구 실행 요청, 데이터 원본의 로컬 전용 설정, OpenTelemetry 상태, 스킬 풀·가져오기·내보내기, 스킬 변경 이력·테스트 재실행·되돌리기.
(2026-12-02 `routes_resources`에서 분리 — 본문은 옮기기 전 그대로.)"""


from __future__ import annotations

import json
import sqlite3
import urllib.parse

from fastapi import (
    BackgroundTasks,
    Body,
    Depends,
    FastAPI,
    HTTPException,
)
from fastapi.responses import PlainTextResponse

from hair_platform import (
    pool_registry,
    skill_markdown,
)
from hair_platform.auth import (
    Role,
    get_current_user,
    require_role,
)
from hair_platform.models import (
    SkillMarkdownImport,
    SkillPoolCreate,
    SkillPoolUpdate,
    ToolActiveUpdate,
    ToolPoolCreate,
    ToolPoolUpdate,
)


def register(app: FastAPI, conn: sqlite3.Connection) -> None:
    """도구·스킬 API — 도구 풀, 도구 실행 요청, 데이터 원본의 로컬 전용 설정, OpenTelemetry 상태, 스킬 풀·가져오기·내보내기, 스킬 변경 이력·테스트 재실행·되돌리기."""

    @app.get("/api/skill-pool/{skill_id}/changes")
    def list_skill_changes_endpoint(skill_id: int, user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER))):
        """스킬 변경 기록(2026-11-29, AI Agent 2차 Phase B) — 변경마다 그 스킬을 가진 Agent들의 전·후 결과물 지표와 판정."""
        from hair_platform import agent_changes

        if conn.execute("SELECT 1 FROM skill_pool WHERE id = ?", (skill_id,)).fetchone() is None:
            raise HTTPException(status_code=404, detail="스킬을 찾을 수 없습니다")
        return agent_changes.list_skill_changes(conn, skill_id)

    @app.post("/api/skill-pool/{skill_id}/rerun-tests", status_code=202)
    def rerun_skill_agent_tests(skill_id: int, background_tasks: BackgroundTasks,
                                user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER))):
        """스킬을 바꾼 뒤 — 그 스킬을 가진 Agent 중 테스트 요청이 있는 Agent의 테스트를 다시 돌린다(비용 발생, 2026-11-29)."""
        from hair_platform import agent_changes, agent_tests

        skill = conn.execute("SELECT name FROM skill_pool WHERE id = ?", (skill_id,)).fetchone()
        if skill is None:
            raise HTTPException(status_code=404, detail="스킬을 찾을 수 없습니다")
        started, skipped = [], []
        for agent_id in agent_changes.skill_agent_ids(conn, skill["name"]):
            try:
                started.append(agent_tests.start_run(conn, user["id"], agent_id, background_tasks=background_tasks))
            except (ValueError, LookupError) as exc:
                skipped.append({"agent_id": agent_id, "reason": str(exc)})
        return {"started": started, "skipped": skipped}

    @app.post("/api/skill-changes/{change_id}/revert")
    def revert_skill_change_endpoint(change_id: int, user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER))):
        from hair_platform import agent_change_requests, change_revert  # 되돌리기(2026-12-02, #4 — 순환 제거)

        ch = conn.execute("SELECT skill_id, before_value FROM skill_changes WHERE id = ?", (change_id,)).fetchone()
        if ch is not None and agent_change_requests.skill_adds_tools(conn, user, ch["skill_id"], json.loads(ch["before_value"] or "{}")):
            raise HTTPException(status_code=403, detail="쓰는 중인 에이전트에 도구를 다시 붙이는 되돌리기는 관리자가 해야 합니다")
        try:
            return change_revert.revert_skill_change(conn, user["id"], change_id)
        except LookupError as exc:
            raise HTTPException(status_code=404, detail="변경 기록을 찾을 수 없습니다") from exc
        except ValueError as exc:
            detail = {"change_superseded": "그 뒤에 같은 항목이 다시 바뀌어 되돌릴 수 없습니다 — 최신 변경부터 되돌리세요",
                      "change_already_reverted": "이미 되돌린 변경입니다",
                      "change_not_revertible": "되돌릴 수 없는 변경입니다"}.get(str(exc), str(exc))
            raise HTTPException(status_code=409, detail=detail) from exc

    @app.get("/api/tool-pool")
    def list_tool_pool(
        category: str | None = None,
        user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER)),
    ):
        """재사용 가능한 도구(MCP 서버 또는 native Tool)
        레지스트리 조회. `category`(사용자 요청, 2026-11-11, "스킬과
        도구를 SW개발업무와 일반업무로 구분하고 필터링 되도록 개선")를
        주면 `'sw_dev'`/`'general'` 중 하나로만 좁힌다."""
        try:
            return pool_registry.list_tools(conn, category)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/tool-pool", status_code=201)
    def create_tool_pool_entry(
        payload: ToolPoolCreate,
        user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER)),
    ):
        # 사용자 결정(2026-09-29, "(a) MCP 종류만 admin 전용으로
        # 좁히기") — mcp_stdio/mcp_remote는
        # 등록되는 순간이 아니라 "그 스킬을 가진 Agent가 실행될 때" 조직
        # 전체 Agent가 실제 외부 프로세스/네트워크에 접속하게 만드는
        # 조직 차원 정책이라(GitHub Copilot 원칙 1), native(웹서치 도구
        # 등)와 달리 admin 전용으로 좁힌다. 엔드포인트 전체를 admin
        # 전용으로 만들지 않고 이 두 kind만 막는 이유는 native 도구
        # 등록(운영 업무 성격)까지 매니저에게서 뺏을 이유가 없어서다.
        #
        # 사용자 요청(2026-10-13, "@데코레이터 툴을 추가 생성할 수 있는
        # 기능") — `custom_python`은 등록된 Python 소스가 실행되는 순간
        # 서버 프로세스와 같은 신뢰 수준으로 동작한다(`pool_registry.
        # _run_custom_python_tool()` 참고) — mcp_stdio와 같은 등급의
        # 위험이라 같은 이유로 admin 전용으로 묶는다.
        if (
            payload.kind in ("mcp_stdio", "mcp_remote", "custom_python")
            and user["role"] != Role.ADMIN.value
        ):
            raise HTTPException(
                status_code=403,
                detail="MCP·커스텀 Python 도구(mcp_stdio/mcp_remote/custom_python) 등록은 admin 전용입니다",
            )
        try:
            tool_id = pool_registry.create_tool(
                conn,
                user["id"],
                payload.name,
                payload.description,
                payload.kind,
                payload.config,
                payload.tool_names,
                payload.category,
                payload.side_effects,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except sqlite3.IntegrityError as exc:
            raise HTTPException(
                status_code=409, detail=f"이미 있는 이름입니다: {payload.name}"
            ) from exc
        return {"id": tool_id}

    @app.get("/api/admin/otel-status")
    def otel_status(user: sqlite3.Row = Depends(require_role(Role.ADMIN))):
        """실행 추적 내보내기(OpenTelemetry) 상태 — 켜짐 여부·수집기 주소(호스트만)·최근 1일 보낸 수·최근 실패."""
        from hair_platform import otel_export

        return otel_export.status(conn)

    @app.put("/api/data-sources/{kind}/{source_id}/local-only")
    def set_data_source_local_only(kind: str, source_id: int, payload: dict = Body(...),
                                   user: sqlite3.Row = Depends(require_role(Role.ADMIN))):
        """로컬 모델 전용(2026-11-29, `data_policy`) — document·mailbox·database·calendar. 켜면 클라우드 모델에는 넘기지 않는다."""
        from hair_platform import data_policy

        try:
            return data_policy.set_local_only(conn, user["id"], kind, source_id, bool(payload.get("local_only")))
        except LookupError as exc:
            raise HTTPException(status_code=404, detail="자료를 찾을 수 없습니다") from exc
        except ValueError as exc:
            if str(exc) == "red_line_locked":  # 금지선(GOV-04)
                raise HTTPException(status_code=400, detail="red_line_locked") from exc
            raise HTTPException(status_code=400, detail="kind는 document·mailbox·database·calendar 중 하나여야 합니다") from exc

    @app.put("/api/tool-pool/{tool_id}/approval")
    def set_tool_approval(tool_id: int, payload: dict = Body(...), user: sqlite3.Row = Depends(require_role(Role.ADMIN))):
        """도구별 사람 확인(2026-11-29) — 'auto'(바로 실행) 또는 'ask'(실행 요청으로 보관 → 사람이 실행). 위험한 설정이라 admin만."""
        from hair_platform import tool_requests

        try:
            return tool_requests.set_approval(conn, user["id"], tool_id, str(payload.get("approval") or ""))
        except LookupError as exc:
            raise HTTPException(status_code=404, detail="도구를 찾을 수 없습니다") from exc
        except ValueError as exc:
            if str(exc) == "red_line_locked":  # 금지선(GOV-04)
                raise HTTPException(status_code=400, detail="red_line_locked") from exc
            raise HTTPException(status_code=400, detail="approval은 auto 또는 ask여야 합니다") from exc

    @app.put("/api/tool-pool/{tool_id}/risk-tier")
    def set_tool_risk_tier_endpoint(tool_id: int, payload: dict = Body(...), user: sqlite3.Row = Depends(require_role(Role.ADMIN))):
        """중앙 인벤토리의 리스크 등급(1.1, 2026-12-16) — admin만 매긴다."""
        from hair_platform import audit

        tier = str(payload.get("risk_tier") or "")
        if tier not in ("high", "low"):
            raise HTTPException(status_code=400, detail="risk_tier는 high/low만 가능합니다")
        row = conn.execute("SELECT id, risk_tier FROM tool_pool WHERE id = ?", (tool_id,)).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="도구를 찾을 수 없습니다")
        conn.execute("UPDATE tool_pool SET risk_tier = ? WHERE id = ?", (tier, tool_id))
        audit.record(conn, user["id"], "tool_risk_tier_changed", "tool_pool", tool_id, before={"risk_tier": row["risk_tier"]}, after={"risk_tier": tier})
        conn.commit()
        return {"id": tool_id, "risk_tier": tier}

    @app.get("/api/tool-requests")
    def list_tool_requests(user: sqlite3.Row = Depends(get_current_user)):
        """대화·Agent 실행에서 보관한 도구 실행 요청(대기) — admin·manager는 전부, 그 밖은 자기 요청만."""
        from hair_platform import tool_requests

        return tool_requests.list_open(conn, user)

    @app.post("/api/tool-requests/{request_id}/{decision}")
    def decide_tool_request(request_id: int, decision: str, user: sqlite3.Row = Depends(get_current_user)):
        """실행(execute) 또는 거절(reject) — admin·manager나 그 요청을 만든 사람. 파이프라인 단계의 요청은 단계 결재에서만."""
        from hair_platform import tool_requests

        if decision not in ("execute", "reject"):
            raise HTTPException(status_code=404, detail="알 수 없는 처리입니다")
        row = conn.execute("SELECT * FROM tool_call_requests WHERE id = ?", (request_id,)).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="실행 요청을 찾을 수 없습니다")
        if not tool_requests.can_decide(user, dict(row)):
            raise HTTPException(status_code=403, detail="이 실행 요청을 처리할 권한이 없습니다(파이프라인 단계의 요청은 그 단계 결재에서 처리)")
        try:
            return (tool_requests.execute if decision == "execute" else tool_requests.reject)(conn, user["id"], request_id)
        except ValueError as exc:
            raise HTTPException(status_code=409, detail="이미 처리된 실행 요청입니다") from exc

    @app.patch("/api/tool-pool/{tool_id}")
    def update_tool_pool_entry(
        tool_id: int,
        payload: ToolPoolUpdate,
        user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER)),
    ):
        """사용자 요청(2026-10-20, "도구·스킬에 수정 기능을
        추가해줘") — 지금까지 등록 뒤엔 삭제·재등록만 가능했다. `kind`·
        `name`은 바꿀 수 없다(`pool_registry.update_tool()` 참고 — name은
        Agent/Skill 연결이 참조하는 문자열이라 바꾸면 그 연결이 조용히
        끊어진다). 등록(POST)과 같은 이유로 mcp_stdio/mcp_remote/
        custom_python 종류는 admin 전용으로 좁힌다 — 수정 경로로 그
        제한을 우회할 수 없어야 한다."""
        row = conn.execute(
            "SELECT kind FROM tool_pool WHERE id = ?", (tool_id,)
        ).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="도구를 찾을 수 없습니다")
        if (
            row["kind"] in ("mcp_stdio", "mcp_remote", "custom_python")
            and user["role"] != Role.ADMIN.value
        ):
            raise HTTPException(
                status_code=403,
                detail="MCP·커스텀 Python 도구(mcp_stdio/mcp_remote/custom_python) 수정은 admin 전용입니다",
            )
        try:
            pool_registry.update_tool(
                conn, user["id"], tool_id, **payload.model_dump(exclude_unset=True)
            )
        except ValueError as exc:
            detail = {"tool_not_found": "도구를 찾을 수 없습니다"}.get(
                str(exc), str(exc)
            )
            raise HTTPException(status_code=400, detail=detail) from exc
        return {"id": tool_id}

    @app.patch("/api/tool-pool/{tool_id}/active")
    def set_tool_pool_active(
        tool_id: int,
        payload: ToolActiveUpdate,
        user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER)),
    ):
        try:
            pool_registry.set_tool_active(conn, user["id"], tool_id, payload.is_active)
        except ValueError as exc:
            raise HTTPException(
                status_code=404, detail="도구를 찾을 수 없습니다"
            ) from exc
        return {"id": tool_id, "is_active": payload.is_active}

    @app.delete("/api/tool-pool/{tool_id}")
    def delete_tool_pool_entry(
        tool_id: int,
        user: sqlite3.Row = Depends(require_role(Role.ADMIN)),
    ):
        """사용자 요청(2026-09-28) — Tool Pool 항목을 완전히 지운다(비활성화가
        아니라 진짜 삭제). 참조하던 `agent_tool_links`도 같이 지운다."""
        try:
            pool_registry.delete_tool(conn, user["id"], tool_id)
        except ValueError as exc:
            raise HTTPException(
                status_code=404, detail="도구를 찾을 수 없습니다"
            ) from exc
        return {"id": tool_id, "deleted": True}

    @app.get("/api/skill-pool")
    def list_skill_pool(
        category: str | None = None,
        user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER)),
    ):
        """`skill_tags`를 정식 엔티티로 승격한 Skill Pool
        조회. `augmentation_mode="tool"`인 스킬은 `default_tool_pool_ids`가
        가리키는 도구를 이 스킬을 가진 모든 Agent에 자동으로 붙인다.
        `category`(사용자 요청, 2026-11-11, "스킬과 도구를 SW개발업무와
        일반업무로 구분하고 필터링 되도록 개선")를 주면 `'sw_dev'`/
        `'general'` 중 하나로만 좁힌다."""
        try:
            return pool_registry.list_skills(conn, category)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/skill-pool/names")
    def list_skill_pool_names(
        conversation: bool = False,
        include_dev: bool = False,
        user: sqlite3.Row = Depends(get_current_user),
    ):
        """Phase 5 — Skill 자동완성(사용자 요청, "협업 워크스페이스 UX
        개선"). `/api/skill-pool`은 도구 연결 상세(augmentation_mode 등)
        까지 담아 Admin/매니저 전용이지만, 스킬 "이름"만 필요한 자동완성은
        `required_skills`/`skill_tags`를 입력하는 모든 role(팀원 포함)이
        써야 한다 — 이름만 떼어 노출하는 별도 엔드포인트를 둔다.

        `conversation=true`(사용자 요청, 2026-10-22, "skill에 대화창
        표시 속성 추가, 가능한 것들만 표시되도록 개선") — 대화창 스킬
        드롭다운(`conv-skill-select`)만 `show_in_conversation=0`인
        스킬(mcp_remote/mcp_stdio/custom_python 도구가 붙어 대화창
        단발 호출 경로에서 구조적으로 실행이 안 되는 것들)을 뺀다.
        Agent/Task의 `skill_tags` 자동완성(`skill-datalist`)은 이
        파라미터 없이 그대로 호출해 전체 목록을 계속 받는다 — 그
        경로(CrewAI 실행)는 이 스킬들도 실제로 동작하기 때문이다.

        `include_dev=true`(사용자 요청, 2026-11-11, "개발업무 Skill의
        경우 Default로 대화창에 보이지 않도록 설정하고, 필요시
        노출하도록" — 한 번 "예외 없이 항상 제외"로 단순화했다가, 이
        요청으로 "기본은 숨김, 필요하면 노출"로 되돌렸다) —
        `conversation=true`일 때만 의미가 있다: 기본값은 `category=
        'general'`만 보여주고, 이 플래그를 켜야 `'sw_dev'` 스킬도 함께
        보인다(완전히 숨기는 게 아니라 default-off). `conversation=false`
        (Agent/Task 자동완성)는 이 플래그와 무관하게 항상 전체 목록이다."""
        skills = pool_registry.list_skills(conn)
        if conversation:
            skills = [s for s in skills if s["show_in_conversation"]]
            if not include_dev:
                skills = [s for s in skills if s["category"] != "sw_dev"]
        return [s["name"] for s in skills]

    @app.get("/api/skill-pool/context-policies")
    def list_skill_context_policies(
        user: sqlite3.Row = Depends(get_current_user),
    ):
        """대화 컨텍스트 정책(2026-11-20) — 대화 입력창의 "이전 대화" 칩이
        스킬을 고를 때 그 스킬 기본값을 보여주는 데 쓴다. `names`
        엔드포인트처럼 모든 role에 이름 수준 정보만 노출한다."""
        return {
            s["name"]: {"history": s["history_mode"], "attachments": s["use_attachments"]}
            for s in pool_registry.list_skills(conn)
        }

    @app.post("/api/skill-pool", status_code=201)
    def create_skill_pool_entry(
        payload: SkillPoolCreate,
        user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER)),
    ):
        try:
            skill_id = pool_registry.create_skill(
                conn,
                user["id"],
                payload.name,
                payload.description,
                payload.default_tool_pool_ids,
                payload.augmentation_mode,
                payload.show_in_conversation,
                payload.category,
                payload.output_format,
                payload.examples,
                payload.constraints,
                payload.includes,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except sqlite3.IntegrityError as exc:
            raise HTTPException(
                status_code=409, detail=f"이미 있는 이름입니다: {payload.name}"
            ) from exc
        return {"id": skill_id}

    @app.patch("/api/skill-pool/{skill_id}")
    def update_skill_pool_entry(
        skill_id: int,
        payload: SkillPoolUpdate,
        user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER)),
    ):
        """사용자 요청(2026-10-20, "도구·스킬에 수정 기능을
        추가해줘") — `name`은 바꿀 수 없다(`pool_registry.update_skill()`
        참고)."""
        from hair_platform import agent_change_requests

        fields, request_id = payload.model_dump(exclude_unset=True), None
        asks = agent_change_requests.skill_adds_tools(conn, user, skill_id, fields)  # 쓰는 중인 에이전트에 도구가 더해진다(2026-12-11)
        try:
            if asks is not None:
                fields = {k: v for k, v in fields.items() if k not in asks[0]}
            pool_registry.update_skill(conn, user["id"], skill_id, **fields)
            if asks is not None:
                request_id = agent_change_requests.request(conn, user["id"], asks[1], agent_change_requests.SKILL, asks[0])
        except ValueError as exc:
            if str(exc) == "skill_not_found":
                raise HTTPException(
                    status_code=404, detail="스킬을 찾을 수 없습니다"
                ) from exc
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"id": skill_id, **({"pending_request_id": request_id} if request_id else {})}

    @app.get("/api/skill-pool/{skill_id}/export")
    def export_skill_pool_entry(
        skill_id: int,
        user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER)),
    ):
        """사용자 요청(2026-11-17, "마크다운 규격으로 export") — 이
        스킬을 frontmatter + 섹션 규격 마크다운 원문으로 내려준다."""
        skills = pool_registry.list_skills(conn)
        skill = next((s for s in skills if s["id"] == skill_id), None)
        if skill is None:
            raise HTTPException(status_code=404, detail="스킬을 찾을 수 없습니다")
        markdown_text = skill_markdown.export_skill_markdown(conn, skill)
        # 한글 스킬 이름은 Content-Disposition 헤더에 latin-1로 인코딩할
        # 수 없으므로(실측: UnicodeEncodeError) RFC 5987 filename*로
        # UTF-8 퍼센트 인코딩한다 — filename(ASCII 폴백)은 코드로.
        encoded_name = urllib.parse.quote(f"{skill['name']}.md")
        return PlainTextResponse(
            markdown_text,
            media_type="text/markdown; charset=utf-8",
            headers={
                "Content-Disposition": (
                    f'attachment; filename="{skill["code"]}.md"; '
                    f"filename*=UTF-8''{encoded_name}"
                )
            },
        )

    @app.post("/api/skill-pool/import", status_code=201)
    def import_skill_pool_entry(
        payload: SkillMarkdownImport,
        user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER)),
    ):
        """사용자 요청(2026-11-17, "외부에서 마크다운 포멧의 Skill을
        import") — `export_skill_pool_entry()`가 내려주는 것과 같은
        규격의 마크다운을 받아 새 Skill Pool 항목으로 등록한다."""
        try:
            fields = skill_markdown.parse_skill_markdown(conn, payload.markdown)
        except ValueError as exc:
            raise HTTPException(
                status_code=400, detail=f"마크다운 형식을 해석할 수 없습니다: {exc}"
            ) from exc
        try:
            skill_id = pool_registry.create_skill(conn, user["id"], **fields)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except sqlite3.IntegrityError as exc:
            raise HTTPException(
                status_code=409, detail=f"이미 있는 이름입니다: {fields['name']}"
            ) from exc
        return {"id": skill_id}

    @app.delete("/api/skill-pool/{skill_id}")
    def delete_skill_pool_entry(
        skill_id: int,
        user: sqlite3.Row = Depends(require_role(Role.ADMIN)),
    ):
        """사용자 요청(2026-09-28) — Skill Pool 항목을 완전히 지운다.
        같은 skill_tags를 가진 Agent/사람은 그대로 남고, 다음 실행부터
        이 스킬 기반 자동 도구 연결만 사라진다."""
        try:
            pool_registry.delete_skill(conn, user["id"], skill_id)
        except ValueError as exc:
            raise HTTPException(
                status_code=404, detail="스킬을 찾을 수 없습니다"
            ) from exc
        return {"id": skill_id, "deleted": True}
