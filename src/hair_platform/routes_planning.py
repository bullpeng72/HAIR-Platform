"""업무 계획 API — 업무 요청(등록·목록·삭제·할 일 분해·생성), 마법사 추천, 목표·목표 보고, 파이프라인 목표·결과의 지식 후보, 지식 후보 보내기·거절, 내가 AI로 얻은 것, 찾기, 시작 안내, 인력·에이전트 검색.
(2026-12-02 `routes_work`에서 분리 — 본문은 옮기기 전 그대로.)"""


from __future__ import annotations

import json
import sqlite3
from functools import partial

from fastapi import (
    BackgroundTasks,
    Body,
    Depends,
    FastAPI,
    HTTPException,
)
from fastapi.responses import JSONResponse

from hair_platform import job_queue  # 백그라운드 작업 큐(2026-11-26, P1-6 2단계)
from hair_platform import (
    audit,
    brief_decompose_llm,
    brief_flow,
    db,
    conversations,
    data_admin,
    delete_cleanup,
    deliverables,
    jobs,
    pipeline_runtime,
    pool,
    run_limits,
)
from hair_platform.app import (
    parse_brief_stub,
)
from hair_platform.auth import (
    Role,
    get_current_user,
    require_role,
)
from hair_platform.models import (
    BriefSubmission,
    GenerateRequest,
    PipelineExecuteRequest,
    TaskDecomposition,
    WizardRequest,
)


def register(app: FastAPI, conn: sqlite3.Connection) -> None:
    """업무 계획 API — 업무 요청(등록·목록·삭제·할 일 분해·생성), 마법사 추천, 목표·목표 보고, 파이프라인 목표·결과의 지식 후보, 지식 후보 보내기·거절, 내가 AI로 얻은 것, 찾기, 시작 안내, 인력·에이전트 검색."""
    @app.post("/api/briefs", status_code=201)
    def submit_brief(
        payload: BriefSubmission,
        user: sqlite3.Row = Depends(
            require_role(Role.ADMIN, Role.MANAGER, Role.MEMBER)
        ),
    ):
        if not payload.raw_text.strip():
            raise HTTPException(
                status_code=422, detail="업무 요청 내용을 입력하세요"
            )
        # 역할 후보(2026-11-22, 하드코딩·스텁 점검 2순위) — 요청 본문과 맞는 기존 Agent 역할을
        # 먼저 제안하고(LLM 없음·무료), 맞는 역할이 없을 때만 예전처럼 줄 단위로 나눈다.
        from hair_platform import wizard

        lines = parse_brief_stub(payload.raw_text)
        # 짧은 줄 여러 개("백엔드 개발자 1명\n디자이너 1명")는 사용자가 역할을 직접 나열한 것 — 그대로 쓴다.
        explicit_role_list = len(lines) >= 2 and all(len(line) <= 20 for line in lines)
        stub_roles = lines if explicit_role_list else (
            wizard.suggest_roles(conn, payload.raw_text) or lines
        )
        source = payload.source_conversation_id
        if source is not None and not conversations.is_participant(conn, source, user["id"]):
            raise HTTPException(status_code=403, detail="참가 중인 대화에서만 업무 요청으로 전환할 수 있습니다")
        cur = conn.execute(
            "INSERT INTO briefs (submitted_by, raw_text, stub_roles, source_conversation_id) "
            "VALUES (?, ?, ?, ?)",
            (user["id"], payload.raw_text, json.dumps(stub_roles, ensure_ascii=False), source),
        )
        conn.commit()
        brief_id = cur.lastrowid  # INSERT 직후라 늘 있다(타입상 int | None)
        if source is not None and brief_id is not None:
            conversations.record_brief_transfer(conn, source, user["id"], brief_id)
        return {"id": brief_id, "stub_roles": stub_roles, "status": "submitted",
                "source_conversation_id": source}

    # ---------- AI에게 일 맡기기 마법사(2026-11-24, P2-8 — `wizard.py`) ----------
    @app.post("/api/wizard/recommend")
    def wizard_recommend(payload: WizardRequest, user: sqlite3.Row = Depends(get_current_user)):
        """적은 업무 한 문장 → 맞는 방법(빠른 질문·Agent·파이프라인·정기 실행) 추천(LLM 없음·무료)."""
        from hair_platform import wizard

        try:
            return wizard.recommend(conn, payload.text, user["role"], intent=payload.intent)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="맡길 일을 한 문장 이상 적어 주세요") from exc

    # ------------------------------------------------------------ 목표(2026-12-01, AI Native Phase N — `goals.py`)
    @app.get("/api/goals")
    def list_goals_endpoint(include_inactive: bool = False, user: sqlite3.Row = Depends(get_current_user)):
        """업무 요청에 목표를 고를 수 있게 누구나 목록을 본다(보관한 목표는 admin·manager만)."""
        from hair_platform import goals

        return goals.list_goals(conn, include_inactive and user["role"] in (Role.ADMIN.value, Role.MANAGER.value))

    @app.post("/api/goals", status_code=201)
    def create_goal_endpoint(payload: dict = Body(...), user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER))):  # noqa: B008
        from hair_platform import goals

        try:
            return goals.create_goal(conn, user["id"], str(payload.get("name") or ""), str(payload.get("description") or ""),
                                     str(payload.get("target_note") or ""))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None

    @app.patch("/api/goals/{goal_id}")
    def update_goal_endpoint(goal_id: int, payload: dict = Body(...),  # noqa: B008
                             user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER))):
        from hair_platform import goals

        try:
            return goals.update_goal(conn, user["id"], goal_id, **{k: payload.get(k) for k in ("name", "description", "target_note", "is_active")})
        except LookupError:
            raise HTTPException(status_code=404, detail="goal_not_found") from None
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None

    @app.get("/api/goals/report")
    def goals_report_endpoint(days: int = 90, user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER))):
        from hair_platform import goals

        # 실측 버그(2027-01-02, 직접 테스트 — `days=-5` 등 PERIOD_CHOICES(7·30·90·0) 밖의 값을 주면
        # `process_metrics._normalize_days()`의 ValueError가 안 잡혀 500이 떴다. 같은 값을 쓰는
        # `/api/process-metrics`(routes_reports.py)는 이미 400으로 잡고 있었다 — 같은 처리로 맞춘다.
        try:
            return goals.report(conn, days)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.put("/api/briefs/{brief_id}/goal")
    def set_brief_goal_endpoint(brief_id: int, payload: dict = Body(...), user: sqlite3.Row = Depends(get_current_user)):  # noqa: B008
        """업무 요청의 목표 — 낸 사람이나 admin·manager만(viewer는 바꾸지 못한다)."""
        from hair_platform import goals

        row = conn.execute("SELECT submitted_by FROM briefs WHERE id = ?", (brief_id,)).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="brief_not_found")
        if user["role"] == Role.VIEWER.value or (user["role"] not in (Role.ADMIN.value, Role.MANAGER.value) and row["submitted_by"] != user["id"]):
            raise HTTPException(status_code=403, detail="forbidden")
        gid = payload.get("goal_id")
        try:
            goals.set_brief_goal(conn, user["id"], brief_id, int(gid) if gid else None)
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from None
        return {"brief_id": brief_id, "goal_id": int(gid) if gid else None}

    @app.put("/api/pipeline-templates/{template_id}/goal")
    def set_template_goal_endpoint(template_id: int, payload: dict = Body(...),  # noqa: B008
                                   user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER))):
        from hair_platform import goals

        gid = payload.get("goal_id")
        try:
            missing = goals.set_template_goal(conn, user["id"], template_id, int(gid) if gid else None)
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from None
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None
        return {"template_id": template_id, "goal_id": int(gid) if gid else None, "value_card_missing": missing}

    @app.get("/api/pipeline-templates/{template_id}/value-hypothesis")
    def get_value_hypothesis(template_id: int, user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER))):
        """가치 가설 카드(2026-12-17, VAL-01·03) — 가치 원천·지표·기준선·목표·기한·손절 기준·되돌리는 방법."""
        from hair_platform import value_hypothesis

        return value_hypothesis.get(conn, template_id)

    @app.put("/api/pipeline-templates/{template_id}/value-hypothesis")
    def put_value_hypothesis(template_id: int, payload: dict = Body(...),  # noqa: B008
                             user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER))):
        from hair_platform import value_hypothesis

        try:
            return value_hypothesis.save(conn, user["id"], template_id, payload)
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from None

    @app.put("/api/pipeline-templates/{template_id}/automated-decision")
    def set_automated_decision(template_id: int, payload: dict = Body(...),  # noqa: B008
                               user: sqlite3.Row = Depends(require_role(Role.ADMIN))):
        """'자동화된 결정' 표시(2026-12-17, 운영 표준 PPL-05) — 개인에게 중대한 결정을 에이전트가 확정하는 파이프라인."""
        from hair_platform import automated_decisions

        try:
            return automated_decisions.set_flag(conn, user["id"], template_id, bool(payload.get("on")), str(payload.get("note") or ""))
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from None

    @app.get("/api/automated-decision-templates")
    def list_automated_decision_templates(user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER))):
        from hair_platform import automated_decisions

        return {"template_ids": sorted(automated_decisions.flagged_templates(conn)), "response_days": automated_decisions.RESPONSE_DAYS}

    @app.post("/api/decision-objections/{objection_id}/answer")
    def answer_decision_objection(objection_id: int, payload: dict = Body(...),  # noqa: B008
                                  user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER))):
        from hair_platform import automated_decisions

        try:
            return automated_decisions.answer(conn, user["id"], objection_id, str(payload.get("response") or ""))
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from None
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from None
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None

    @app.put("/api/pipeline-templates/{template_id}/results-to-knowledge")
    def set_results_to_knowledge_endpoint(template_id: int, payload: dict = Body(...),  # noqa: B008
                                          user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER))):
        """끝난 결과를 지식 후보로(2026-12-01, AI Native Phase P) — 켜면 그 뒤에 끝난 실행의 마지막 결과가 지식 후보가 된다."""
        from hair_platform import knowledge_candidates

        try:
            return knowledge_candidates.set_option(conn, user["id"], template_id, bool(payload.get("on")))
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from None

    @app.post("/api/knowledge-candidates/{candidate_id}/send")
    def send_knowledge_candidate_endpoint(candidate_id: int, background_tasks: BackgroundTasks,
                                          user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER))):
        """지식 후보를 "지식베이스로 보내기"와 같은 길로 제출한다(admin이면 바로 등록, 아니면 admin 결재)."""
        from hair_platform import knowledge_candidates
        from hair_platform.routes_common import _knowledge_submission_http_error

        try:
            result = knowledge_candidates.send(conn, user["id"], user["role"], candidate_id)
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from None
        except (ValueError, PermissionError) as exc:
            if str(exc) == "knowledge_candidate_decided":
                raise HTTPException(status_code=409, detail=str(exc)) from None
            raise _knowledge_submission_http_error(exc) from None
        if result.pop("needs_registration"):
            job_queue.enqueue(conn, "knowledge.register_submission", result["id"], background_tasks=background_tasks)
        return result

    @app.post("/api/knowledge-candidates/{candidate_id}/link-as-confirmation")
    def link_knowledge_candidate_as_confirmation_endpoint(candidate_id: int, payload: dict = Body(...),  # noqa: B008
                                                          user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER))):
        """거짓 조직기억 방지(section 6, 2026-12-16) — 이 후보가 기존 문서와 같은 패턴이면, 새 문서로 또 등록하는
        대신 그 문서의 독립 프로젝트 확인으로 이어 붙인다."""
        from hair_platform import knowledge_candidates

        try:
            return knowledge_candidates.link_as_pattern_confirmation(conn, user["id"], candidate_id, int(payload.get("document_id") or 0))
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from None
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from None

    @app.post("/api/knowledge-candidates/{candidate_id}/dismiss")
    def dismiss_knowledge_candidate_endpoint(candidate_id: int,
                                             user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER))):
        from hair_platform import knowledge_candidates

        try:
            knowledge_candidates.dismiss(conn, user["id"], candidate_id)
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from None
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from None
        return {"ok": True}

    @app.get("/api/me/ai-value")
    def my_ai_value_endpoint(days: int = 30, user: sqlite3.Row = Depends(get_current_user)):
        """내가 AI로 얻은 것(2026-12-01, AI Native Phase P) — 홈 카드. 내 것만, AI 활용 현황과 같은 셈법."""
        from hair_platform import my_ai_value

        return my_ai_value.summary(conn, user["id"], days)

    @app.get("/api/find")
    def find_content(q: str = "", user: sqlite3.Row = Depends(get_current_user)):
        """메뉴 찾기(Ctrl+K)의 "내용으로 찾기"(2026-11-30) — 대화·업무 요청·결과물에서 글자를 찾는다. 각 목록과 같은
        권한(같은 함수를 부름) 안에서만 찾는다 — `content_find.find`."""
        from hair_platform import content_find

        return content_find.find(conn, user, q)

    @app.get("/api/briefs")
    def list_briefs(mine: bool = False, limit: int | None = None, user: sqlite3.Row = Depends(get_current_user)):
        """Web UI가 브리프 목록을 브라우징할 수 있어야 Task 분해 화면으로
        이어갈 수 있다 — 지금까지는 생성 응답의 id를 기억해야만 했다.

        사용자 요청(2026-11-02, "업무 요청 목록에 요청자를 명시해줘") —
        `submitted_by`는 원래도 응답에 있었지만 숫자 ID뿐이라 화면에
        표시할 수 없었다. `users`를 조인해 이름도 같이 내려준다(계정이
        삭제돼도 `submitted_by` 자체는 FK라 브리프가 남아있는 한 안
        끊기지만, 혹시 몰라 `None` 폴백은 둔다).

        사용자 보고(2026-11-02, "admin이 요청한 업무가 모든 멤버에게
        보이고 있어") — 실측 확인된 진짜 버그. 이 엔드포인트는
        `get_current_user`만 요구해 member/viewer를 포함한 로그인한
        전원이 조직 전체 브리프를 다 봤다. `/api/my-work`
        (`deliverables.list_my_work`, 전원 — 본인 관련 것만) vs
        `/api/all-work`(admin/manager 전용, 조직 전체)로 이미 갈라
        둔 "조직 전체 현황은 admin/manager만" 원칙과 어긋난다. 같은
        원칙을 그대로 적용한다: admin/manager는 전체, member/viewer는
        **본인이 제출했거나(submitted_by) 그 브리프 아래 Task에 확정
        배정으로 관련된(사람 당사자/Agent 요청자/팀 리더·팀원) 것만**
        — `list_my_work()`의 관계 판정 로직(사람은 human_pool.user_id로,
        팀은 team_leader_id 또는 team_members 소속으로 식별)을 그대로
        따른다."""
        base_sql = (
            "SELECT b.*, u.username AS submitted_by_username, "
            "(SELECT COUNT(*) FROM tasks t0 WHERE t0.brief_id = b.id) AS task_count FROM briefs b "  # 진행 안내(2026-11-28)
            "LEFT JOIN users u ON u.id = b.submitted_by"
        )
        # `mine=true`(+`limit`) — 홈 "내가 낸 업무 요청"용(2026-11-28). admin·manager는 전체 목록이 기본이라 홈이 요청 수천 건
        # (실측 2만 건 → 2.7MB)을 받아 자기 것 네 건만 골랐다.
        lim = max(1, min(int(limit), 500)) if limit else None
        if mine:
            rows = conn.execute(base_sql + " WHERE b.submitted_by = ? ORDER BY b.id DESC" + (" LIMIT ?" if lim else ""),
                                (user["id"], lim) if lim else (user["id"],)).fetchall()
        elif user["role"] in (Role.ADMIN.value, Role.MANAGER.value):
            rows = conn.execute(base_sql + " ORDER BY b.id DESC" + (" LIMIT ?" if lim else ""), (lim,) if lim else ()).fetchall()
        else:
            rows = conn.execute(
                base_sql + """
                WHERE b.submitted_by = ?
                   OR EXISTS (
                       SELECT 1 FROM tasks t
                       JOIN assignments a ON a.task_id = t.id AND a.status = 'confirmed'
                       LEFT JOIN human_pool hp
                           ON hp.id = a.resource_id AND a.resource_type = 'human'
                       WHERE t.brief_id = b.id
                         AND (
                           (a.resource_type = 'human' AND hp.user_id = ?)
                           OR (a.resource_type = 'agent' AND a.requested_by = ?)
                           OR (a.resource_type = 'team' AND (
                               a.team_leader_id = ?
                               OR EXISTS (
                                   SELECT 1 FROM team_members tm
                                   JOIN human_pool hp2
                                       ON hp2.id = tm.member_id AND tm.member_type = 'human'
                                   WHERE tm.team_id = a.resource_id AND hp2.user_id = ?
                               )
                           ))
                         )
                   )
                ORDER BY b.id DESC
                """,
                (user["id"], user["id"], user["id"], user["id"], user["id"]),
            ).fetchall()
        steps = brief_flow.progress_map(conn, rows)
        return [
            {
                "id": row["id"],
                "progress": steps[row["id"]],
                "status_note": row["status_note"],
                # 접수를 기다리는 요청이면 바로 시작할 수 있는 파이프라인(2026-12-10)
                "suggested_template": brief_flow.suggested_template(conn, row["raw_text"])
                if steps[row["id"]] == "waiting" and i < 50 else None,
                "raw_text": row["raw_text"],
                "stub_roles": json.loads(row["stub_roles"]),
                "status": row["status"],
                "submitted_by": row["submitted_by"],
                "submitted_by_username": row["submitted_by_username"],
                "task_count": row["task_count"],
            }
            for i, row in enumerate(rows)
        ]

    @app.get("/api/briefs/funnel")
    def get_briefs_funnel(user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER))):
        """조직 전체 업무 요청 단계별 건수(2026-12-29, 개선 우선순위 제안 5번) — `/api/briefs`는 admin·manager라도
        본문 전체(실측 2만 건 → 2.7MB)를 내려 집계용으로 쓰기엔 무겁다. 건수만 센다."""
        del user
        return brief_flow.funnel_counts(conn)

    def _blocked(reason: str, task_ids: list[int]) -> JSONResponse:
        """삭제를 막는 409 — `detail`(문구, 예전과 같음)에 `blockers`(정리할 목록)를 더한다(2026-12-09)."""
        return JSONResponse(status_code=409, content={"detail": reason,
                                                      "blockers": delete_cleanup.blockers(conn, task_ids)})

    @app.post("/api/briefs/{brief_id}/stop-for-delete")
    def stop_brief_for_delete(brief_id: int, user: sqlite3.Row = Depends(require_role(Role.ADMIN))):
        """지우기 전에 정리(2026-12-09) — 확정 배정 취소·파이프라인 중단. `stopping_runs`가 비면 바로 지울 수 있다."""
        task_ids = delete_cleanup.task_ids_of_brief(conn, brief_id)
        if task_ids is None:
            raise HTTPException(status_code=404, detail="업무 요청을 찾을 수 없습니다")
        return delete_cleanup.stop_for_delete(conn, user["id"], task_ids)

    @app.post("/api/briefs/{brief_id}/tasks/{task_id}/stop-for-delete")
    def stop_task_for_delete(brief_id: int, task_id: int, user: sqlite3.Row = Depends(require_role(Role.ADMIN))):
        del brief_id
        if conn.execute("SELECT 1 FROM tasks WHERE id = ?", (task_id,)).fetchone() is None:
            raise HTTPException(status_code=404, detail="할 일을 찾을 수 없습니다")
        return delete_cleanup.stop_for_delete(conn, user["id"], [task_id])

    @app.delete("/api/briefs/{brief_id}")
    def delete_brief_endpoint(
        brief_id: int, user: sqlite3.Row = Depends(require_role(Role.ADMIN))
    ):
        """사용자 요청(2026-09-28, "각 메뉴에서 데이터 삭제나, 초기화 기능
        추가") — brief와 그 아래 tasks·jobs·assignments를 전부 지운다.
        `confirmed` 배정이 있으면 막는다(먼저 배정/결재에서 정리)."""
        try:
            data_admin.delete_brief(conn, user["id"], brief_id)
        except ValueError as exc:
            raise HTTPException(
                status_code=404, detail="업무 요청을 찾을 수 없습니다"
            ) from exc
        except PermissionError as exc:
            # 무엇이 막는지(할 일·리소스)를 보여 준다(2026-11-25) + 정리할 목록(2026-12-09, `delete_cleanup`).
            return _blocked(getattr(exc, "detail", None)
                            or "확정된(confirmed) 배정이 있어 삭제할 수 없습니다 — 먼저 정리하세요",
                            delete_cleanup.task_ids_of_brief(conn, brief_id) or [])
        except data_admin.DeleteBlocked as exc:
            return _blocked(exc.reason, delete_cleanup.task_ids_of_brief(conn, brief_id) or [])
        except sqlite3.Error as exc:
            # 예상 못 한 DB 오류도 500 빈 응답 대신 이유를 보인다(삭제는 이미 되돌려짐 — `data_admin._atomic_delete`).
            raise HTTPException(status_code=409, detail=f"삭제하지 못했습니다(변경 없음): {exc}") from exc
        return {"id": brief_id, "deleted": True}

    # ---------- 요청한 사람과 처리하는 사람(2026-12-10, `brief_flow`)
    def _flow(call):
        try:
            call()
        except LookupError:
            raise HTTPException(status_code=404, detail="업무 요청을 찾을 수 없습니다") from None
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from None
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from None
        return {"ok": True}

    @app.patch("/api/briefs/{brief_id}")
    def update_brief(brief_id: int, payload: dict = Body(...), user: sqlite3.Row = Depends(get_current_user)):  # noqa: B008
        """요청한 사람이 내용을 고친다 — 할 일로 나누기 전까지."""
        return _flow(lambda: brief_flow.update_text(conn, user["id"], brief_id, str(payload.get("raw_text") or "")[:20000]))

    @app.post("/api/briefs/{brief_id}/withdraw")
    def withdraw_brief(brief_id: int, user: sqlite3.Row = Depends(get_current_user)):
        """요청한 사람이 요청을 거둔다 — 할 일로 나누기 전까지."""
        return _flow(lambda: brief_flow.withdraw(conn, user["id"], brief_id))

    @app.post("/api/briefs/{brief_id}/decline")
    def decline_brief(brief_id: int, payload: dict = Body(...),  # noqa: B008
                      user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER))):
        """사유를 적어 돌려보낸다 — 요청한 사람의 인박스에 뜬다."""
        return _flow(lambda: brief_flow.decline(conn, user["id"], brief_id, str(payload.get("reason") or "")))

    @app.post("/api/briefs/{brief_id}/confirm")
    def confirm_brief(brief_id: int, user: sqlite3.Row = Depends(get_current_user)):
        """결과를 확인하고 업무를 닫는다."""
        return _flow(lambda: brief_flow.confirm(conn, user["id"], brief_id, user["role"] in ("admin", "manager")))

    @app.post("/api/tasks/{task_id}/request-changes")
    def request_task_changes(task_id: int, payload: dict = Body(...), user: sqlite3.Row = Depends(get_current_user)):  # noqa: B008
        """나온 결과를 고쳐 달라고 한다(2026-12-11) — 사유가 맡은 쪽에 간다."""
        return _flow(lambda: brief_flow.request_changes(conn, user["id"], task_id, str(payload.get("reason") or ""), user["role"] in ("admin", "manager")))

    @app.post("/api/briefs/{brief_id}/start-pipeline", status_code=202)
    def start_brief_pipeline(brief_id: int, payload: PipelineExecuteRequest, background_tasks: BackgroundTasks,
                             user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER, Role.MEMBER))):
        """업무 요청을 할 일 하나로 만들어 파이프라인을 바로 시작한다(2026-12-10) — 구성원은 자기 요청만(한도 안에서).

        admin·manager가 구성원의 요청을 시작하면 **요청한 사람의 이름으로** 돈다: 진행·완료·질문이 요청한 사람에게 가고, 결재는 그
        사람의 상사가 한다."""
        brief = conn.execute("SELECT b.*, u.is_active, u.role FROM briefs b JOIN users u ON u.id = b.submitted_by WHERE b.id = ?",
                             (brief_id,)).fetchone()
        if brief is None:
            raise HTTPException(status_code=404, detail="업무 요청을 찾을 수 없습니다")
        own = brief["submitted_by"] == user["id"]
        if user["role"] == Role.MEMBER.value and not own:
            raise HTTPException(status_code=403, detail="내가 올린 업무 요청만 시작할 수 있습니다")
        if brief["status"] in brief_flow.CLOSED or conn.execute("SELECT 1 FROM tasks WHERE brief_id = ?", (brief_id,)).fetchone():
            raise HTTPException(status_code=409, detail="이미 진행 중이거나 닫힌 업무 요청입니다")
        template = conn.execute("SELECT t.name FROM pipeline_templates t WHERE t.id = ? AND t.is_active = 1 AND EXISTS "
                                "(SELECT 1 FROM pipeline_stages s WHERE s.pipeline_template_id = t.id)",
                                (payload.pipeline_template_id,)).fetchone()
        if template is None:
            raise HTTPException(status_code=400, detail="실행할 수 없는 파이프라인입니다(꺼져 있거나 단계가 없음)")
        owner = brief["submitted_by"] if brief["is_active"] and brief["role"] != Role.VIEWER.value else user["id"]
        try:
            if own:
                run_limits.check(conn, user["id"])
        except run_limits.RunLimitReached as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from None
        from hair_platform.routes_execution import pipeline_approval_request

        task_id = conn.execute("INSERT INTO tasks (brief_id, role_name) VALUES (?, ?)", (brief_id, template["name"])).lastrowid
        assert task_id is not None
        audit.record(conn, user["id"], "brief_started", "briefs", brief_id, after={"task_id": task_id, "run_as": owner,
                                                                                   "pipeline_template_id": payload.pipeline_template_id})
        conn.execute("UPDATE briefs SET status = 'reviewed' WHERE id = ?", (brief_id,))
        conn.commit()
        waiting = pipeline_approval_request(conn, task_id, payload.pipeline_template_id, owner)
        if waiting is not None:
            return {**waiting, "task_id": task_id}
        run_id = pipeline_runtime.start_pipeline_run(conn, owner, payload.pipeline_template_id, task_id)
        job_queue.enqueue(conn, "pipeline.graph", run_id, owner, background_tasks=background_tasks)
        return {"run_id": run_id, "status": "running", "task_id": task_id}

    @app.get("/api/assign-queue")
    def assign_queue(user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER))):
        """아직 담당이 없는 업무(2026-12-11) — 할 일이 없는 업무 요청과, 배정도 결재 대기도 없는 끝나지 않은 할 일. 예전엔 화면이
        업무 요청마다 할 일 목록을 따로 불러, 요청이 수백 건이면 그만큼 요청을 보냈다."""
        briefs = conn.execute("SELECT b.*, u.username AS submitted_by_username FROM briefs b LEFT JOIN users u ON u.id = b.submitted_by "
                              "WHERE b.status NOT IN ('withdrawn', 'declined', 'done') ORDER BY b.id DESC").fetchall()
        steps = brief_flow.progress_map(conn, briefs)
        out = []
        for b in briefs:
            if steps[b["id"]] in ("done", "declined", "withdrawn"):
                continue
            base = {"brief_id": b["id"], "brief_text": b["raw_text"], "submitted_by_username": b["submitted_by_username"]}
            tasks = conn.execute(
                "SELECT t.id, t.role_name FROM tasks t WHERE t.brief_id = ? AND t.status != 'done' AND NOT EXISTS "
                "(SELECT 1 FROM assignments a WHERE a.task_id = t.id AND a.status IN ('requested', 'confirmed')) ORDER BY t.id", (b["id"],)).fetchall()
            has_tasks = conn.execute("SELECT 1 FROM tasks WHERE brief_id = ?", (b["id"],)).fetchone() is not None
            if not has_tasks:
                out.append({**base, "task_id": None, "name": None})
            out += [{**base, "task_id": t["id"], "name": t["role_name"]} for t in tasks]
        return out

    @app.get("/api/briefs/{brief_id}/assign-options")
    def brief_assign_options(brief_id: int, user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER))):
        """이 업무 요청을 통째로 맡길 수 있는 사람·에이전트·파이프라인·팀(2026-12-11) — 할 일로 나누지 않고 바로 고른다."""
        from hair_platform import assign_options

        brief = conn.execute("SELECT raw_text FROM briefs WHERE id = ?", (brief_id,)).fetchone()
        if brief is None:
            raise HTTPException(status_code=404, detail="업무 요청을 찾을 수 없습니다")
        title = assign_options.brief_title(brief["raw_text"])
        return {"title": title, "items": assign_options.build(conn, user["id"], title, [], brief["raw_text"])}

    @app.post("/api/briefs/{brief_id}/tasks", status_code=201)
    def decompose_brief_into_tasks(
        brief_id: int,
        payload: TaskDecomposition,
        user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER)),
    ):
        """Task 분해 결과 등록(후보 매칭은 포함하지 않는다).

        `depends_on_index`(사용자 요청, 2026-11-04, "업무 분해 단위
        가이드" 설계) — 같은 배치 안의 다른 항목을 선행 작업으로
        지정할 수 있다. 전체 Task를 먼저 다 만든 뒤에야 실제
        `task_id`가 생기므로, 의존관계는 Task 삽입이 끝난 다음
        두 번째 루프에서 연결한다. 순환 등으로 하나라도 실패하면
        이미 삽입한 Task·의존관계를 전부 롤백한다(부분 생성 상태로
        남기지 않음 — 기존 코드는 이 분기 자체가 없었다)."""
        brief = conn.execute(
            "SELECT * FROM briefs WHERE id = ?", (brief_id,)
        ).fetchone()
        if brief is None:
            raise HTTPException(status_code=404, detail="브리프를 찾을 수 없습니다")

        with db.transaction(conn):  # 함께 확정·함께 취소(2026-12-01, P0-1)
            created = []
            from datetime import date as _date

            for item in payload.tasks:
                due = None
                if item.due_date:
                    try:
                        due = _date.fromisoformat(item.due_date).isoformat()
                    except ValueError:
                        raise HTTPException(status_code=400, detail="due_date는 YYYY-MM-DD 형식입니다") from None
                if item.estimate_hours is not None and not 0 < item.estimate_hours <= 2000:
                    raise HTTPException(status_code=400, detail="estimate_hours는 0보다 크고 2000 이하입니다")
                cur = conn.execute(
                    "INSERT INTO tasks (brief_id, role_name, required_skills, headcount, due_date, estimate_hours) "
                    "VALUES (?, ?, ?, ?, ?, ?)",
                    (
                        brief_id,
                        item.role_name,
                        json.dumps(item.required_skills, ensure_ascii=False),
                        item.headcount,
                        due,
                        item.estimate_hours,
                    ),
                )
                created.append({"id": cur.lastrowid, "role_name": item.role_name})

            try:
                for i, item in enumerate(payload.tasks):
                    if item.depends_on_index is None:
                        continue
                    deliverables.add_task_dependency_for_decomposition(
                        conn,
                        created[i]["id"],
                        user["id"],
                        created[item.depends_on_index]["id"],
                    )
            except ValueError as exc:
                detail = {
                    "cycle_detected": "이 의존관계 조합은 순환을 만듭니다",
                }.get(str(exc), str(exc))
                raise HTTPException(status_code=409, detail=detail) from None

            conn.execute("UPDATE briefs SET status = 'reviewed' WHERE id = ?", (brief_id,))
        return {"brief_id": brief_id, "tasks": created}

    @app.post("/api/briefs/{brief_id}/decompose-suggest")
    def suggest_brief_decomposition_endpoint(
        brief_id: int,
        user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER)),
    ):
        """LLM이 업무 요청을 독립 검증 가능한 할 일 단위로 쪼개도록
        제안만 돌려준다 — DB에 아무것도 쓰지 않는다(admin이 검토·수정
        후 `POST /api/briefs/{brief_id}/tasks`로 직접 제출해야 실제로
        생성됨). 실제 LLM API를 호출해 비용이 발생한다(이 엔드포인트를
        명시적으로 호출했을 때만)."""
        try:
            return brief_decompose_llm.suggest_decomposition(conn, brief_id)
        except ValueError as exc:
            if str(exc) == "brief_not_found":
                raise HTTPException(
                    status_code=404, detail="브리프를 찾을 수 없습니다"
                ) from None
            raise

    @app.get("/api/briefs/{brief_id}")
    def get_brief_endpoint(brief_id: int, user: sqlite3.Row = Depends(get_current_user)):
        """업무 한 건 화면의 머리(2026-12-18, UX 개선 P0-3) — 요청 원문·요청자·진행. 볼 수 있는 범위는 할 일 목록과 같다."""
        row = conn.execute("SELECT b.id, b.raw_text, b.status, b.created_at, b.submitted_by, u.username AS submitted_by_name "
                           "FROM briefs b LEFT JOIN users u ON u.id = b.submitted_by WHERE b.id = ?", (brief_id,)).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="업무 요청을 찾을 수 없습니다")
        if not deliverables.can_see_brief(conn, brief_id, user):
            raise HTTPException(status_code=403, detail="이 업무 요청을 볼 권한이 없습니다")
        from hair_platform import brief_flow

        return {**dict(row), "progress": brief_flow.progress(conn, brief_id), "is_requester": row["submitted_by"] == user["id"]}

    @app.get("/api/briefs/{brief_id}/tasks")
    def list_tasks_for_brief(
        brief_id: int, user: sqlite3.Row = Depends(get_current_user)
    ):
        """Web UI가 매칭/배분 화면에서 브리프별 Task 목록을 골라야 한다 —
        지금까지는 분해 응답의 id를 기억해야만 했다.

        사용자 요청(2026-09-29, "각 업무의 결과물을 어떻게 확인하는지...
        분석하고 부족한 기능을 개선해줘")에 따라 `deliverables.
        task_completion_summary()`(`내 업무` 목록과 공용)를 붙여, 이
        화면만 보고도 어떤 할 일이 최종 결과물(승인됨)까지 나왔는지
        알 수 있게 했다 — 이전엔 할 일마다 워크스페이스를 직접 열어야
        했다."""
        if not deliverables.can_see_brief(conn, brief_id, user):  # 2026-12-10 — 예전엔 누구나 번호만 알면 봤다
            raise HTTPException(status_code=403, detail="이 업무 요청을 볼 권한이 없습니다")
        rows = conn.execute(
            "SELECT * FROM tasks WHERE brief_id = ? ORDER BY id", (brief_id,)
        ).fetchall()
        # 배정 현황(2026-11-27, 사용성 평가 8번 — 업무 요청 상세의 단계 표시·"다음에 할 일"): 확정·결재 대기(requested) 수.
        assign = {}
        for r in conn.execute(
            "SELECT task_id, status, COUNT(*) AS n FROM assignments WHERE task_id IN "
            "(SELECT id FROM tasks WHERE brief_id = ?) AND status != 'cancelled' GROUP BY task_id, status",
            (brief_id,),
        ):
            assign.setdefault(r["task_id"], {})[r["status"]] = r["n"]
        return [
            {
                "id": row["id"],
                "assigned_count": assign.get(row["id"], {}).get("confirmed", 0),
                "assignment_pending_count": assign.get(row["id"], {}).get("requested", 0),  # 배정 결재 대기
                # 협업 워크스페이스를 열 수 있나(2026-12-03, "실행권한이 없는 경우는 디스에이블") — 서버 판정
                # (`GET /api/tasks/{id}/deliverables`)과 같은 규칙: admin·manager 또는 이 할 일의 참가자.
                "can_open_workspace": user["role"] in ("admin", "manager")
                or deliverables.task_view_relationship(conn, row["id"], user["id"]) is not None,
                # 업무 요청을 낸 사람은 읽기만(2026-12-06) — 화면이 "승인할 단계 보기" 같은 행동 단추 대신 "진행 보기(읽기 전용)"로
                "workspace_read_only": user["role"] not in ("admin", "manager")
                and deliverables.task_view_relationship(conn, row["id"], user["id"]) == "brief_requester",
                "role_name": row["role_name"],
                "required_skills": json.loads(row["required_skills"]),
                "headcount": row["headcount"],
                "notes": row["notes"],
                "status": row["status"],
                "priority": row["priority"],
                **deliverables.task_completion_summary(conn, row["id"]),
            }
            for row in rows
        ]

    @app.delete("/api/briefs/{brief_id}/tasks/{task_id}")
    def delete_task_endpoint(
        brief_id: int,
        task_id: int,
        user: sqlite3.Row = Depends(require_role(Role.ADMIN)),
    ):
        """사용자 요청(2026-09-28) — 할 일(task) 하나를 그 아래
        assignments·job_items까지 지운다. `confirmed` 배정이 있으면
        막는다. `brief_id`는 URL 일관성(중첩 리소스)을 위해 받지만 실제
        조회·삭제는 `task_id`만으로 한다."""
        del brief_id
        try:
            data_admin.delete_task(conn, user["id"], task_id)
        except ValueError as exc:
            raise HTTPException(
                status_code=404, detail="할 일을 찾을 수 없습니다"
            ) from exc
        except PermissionError as exc:
            # 무엇이 막는지(할 일·리소스)를 보여 준다(2026-11-25) + 정리할 목록(2026-12-09, `delete_cleanup`).
            return _blocked(getattr(exc, "detail", None)
                            or "확정된(confirmed) 배정이 있어 삭제할 수 없습니다 — 먼저 정리하세요", [task_id])
        except data_admin.DeleteBlocked as exc:
            return _blocked(exc.reason, [task_id])
        except sqlite3.Error as exc:
            # 예상 못 한 DB 오류도 500 빈 응답 대신 이유를 보인다(삭제는 이미 되돌려짐 — `data_admin._atomic_delete`).
            raise HTTPException(status_code=409, detail=f"삭제하지 못했습니다(변경 없음): {exc}") from exc
        return {"id": task_id, "deleted": True}

    @app.get("/api/pool/search")
    def search_pool(
        role: str | None = None,
        skill: str | None = None,
        availability: str | None = None,
        limit: int = 50,
        offset: int = 0,
        department: str | None = None,
        user: sqlite3.Row = Depends(get_current_user),
    ):
        """Human Pool + Agent Pool(스텁) 통합 검색. 전원 조회 가능(RBAC 매트릭스).

        부서 필터(2026-12-01) — 아래 "부서 필터는 넣지 않았다"는 부서 칸이 없던 때의 결정이다. 사람 인력에 부서가
        생긴 뒤(2026-11-29) 추가했다: 고른 부서와 그 아래 부서(`영업본부` → `영업본부/영업1팀`)의 사람만, 에이전트는 부서가
        없어 뺀다. 응답의 `departments`는 고를 수 있는 부서(단계마다 — `영업본부`, `영업본부/영업1팀`).

        코드 재점검(2026-09-26)에서 발견: role/skill 필터가 human_pool에만 걸리고
        Agent Pool은 무조건 전부 반환되던 버그를 수정 — 양쪽에 동일 필터를 적용한다.

        Phase 5("검색/필터 스케일") — `available_only`(boolean)를
        `availability`(가능/불가 둘 다 명시적으로 찾을 수 있게)로 넓히고,
        감사로그와 같은 `limit`/`offset`+`total` 페이지네이션 규약을
        적용했다. Human+Agent를 하나로 합친 뒤 자르는 방식이라(두 풀을
        SQL에서 각각 페이지네이션하면 "한 페이지"가 한쪽 풀로만 채워질
        수 있어 부정확해진다) 큰 풀에서는 비효율적일 수 있다 — 이 저장소가
        전제하는 소규모 팀 규모에서는 허용 가능한 트레이드오프다.

        "부서" 필터(원안)는 넣지 않았다 — 이 스키마엔 애초에 "부서"라는
        필드가 없다(조직 구조는 `manager_id` 상사 체인/조직도로만 표현된다).
        존재하지 않는 데이터를 필터로 꾸며내지 않고, 이미 있는 `role`이
        사실상 같은 역할(직군 단위 검색)을 한다는 점을 그대로 문서화한다.

        **실측으로 발견한 버그(리뷰, "Phase1~5까지... 분석하고 개선해줘")**:
        `availability` 필터가 `human_pool_candidates()` 안에만 있어서,
        `availability='unavailable'`로 검색해도 Agent(항상 `is_available
        =True`로 고정)는 이 필터를 아예 안 받아 그대로 결과에 섞여
        나왔다 — "불가능한 후보만" 찾는 필터가 사실상 안 지켜졌다.
        Agent는 애초에 "불가" 상태가 없다는 걸 반영해, `availability=
        'unavailable'`일 땐 Agent 후보 자체를 통째로 뺀다.
        """
        limit = max(1, min(limit, 200))
        dept = (department or "").strip().strip("/")
        agent_candidates = (
            []
            if availability == "unavailable" or dept
            else pool.agent_pool_candidates(conn, role=role, skill=skill)
        )
        candidates = (
            pool.human_pool_candidates(
                conn, role=role, skill=skill, availability=availability
            )
            + agent_candidates
        )
        rows = conn.execute("SELECT id, name, department FROM human_pool").fetchall()
        name_by_id = {row["id"]: row["name"] for row in rows}
        dept_by_id = {row["id"]: (row["department"] or "") for row in rows}
        if dept:
            candidates = [c for c in candidates if c.type == "human" and
                          (dept_by_id.get(c.id) == dept or dept_by_id.get(c.id, "").startswith(dept + "/"))]
        departments: set[str] = set()
        for d in dept_by_id.values():
            parts = [p for p in d.split("/") if p]
            for i in range(1, len(parts) + 1):
                departments.add("/".join(parts[:i]))
        # 사용자 보고(2026-10-06)로 `ResourceCandidate.user_id`가 추가됐다
        # — 이 검색은 viewer까지 전원 조회 가능(RBAC 매트릭스)이라, 계정
        # 미연결 경고는 그보다 좁은 매칭/배정 화면(admin/manager/member)
        # 응답에만 노출하고 여긴 그대로 뺀다(불필요한 노출 확대 방지).
        items = [
            {
                **c.model_dump(exclude={"user_id"}),
                # 사용자 요청(2026-10-13, "AI Agent에도 이름을 지정") —
                # 전엔 Agent는 항상 None으로 덮어썼다(이름 자체가 없던
                # 시절 코드). `pool.agent_pool_candidates()`가 이제
                # `candidate.name`을 채워 주므로 Agent는 그 값을 그대로
                # 쓴다(사람은 기존처럼 따로 조회한 값을 그대로 쓴다).
                "name": name_by_id.get(c.id) if c.type == "human" else c.name,
                "department": dept_by_id.get(c.id) or None if c.type == "human" else None,
            }
            for c in candidates
        ]
        return {
            "items": items[offset : offset + limit],
            "departments": sorted(departments),
            "total": len(items),
            "limit": limit,
            "offset": offset,
        }

    @app.get("/api/me/getting-started")
    def get_getting_started(user: sqlite3.Row = Depends(get_current_user)):
        """처음 써 보기(2026-11-28, 신입·일반 사용자 관점 Phase D) — 홈의 첫날 점검표가 쓰는 두 가지. 세 번째(Word로 받기·
        복사)는 화면이 브라우저에 기억한다."""
        asked = conn.execute("SELECT 1 FROM conversation_messages WHERE author_type = 'human' AND author_id = ? LIMIT 1",
                             (user["id"],)).fetchone() is not None
        delegated = conn.execute("SELECT 1 FROM briefs WHERE submitted_by = ? LIMIT 1", (user["id"],)).fetchone() is not None or \
            conn.execute("SELECT 1 FROM conversation_participants WHERE participant_type IN ('agent', 'team') AND invited_by = ? LIMIT 1",
                         (user["id"],)).fetchone() is not None
        result: dict = {"asked": asked, "delegated": delegated}
        # 역할별 첫날 점검표(2026-12-07, UX 개선 P2-12) — 구성원 셋(위)에 더해 manager·admin이 처음 할 일. 기록으로 체크한다.
        from hair_platform import onboarding

        steps = onboarding.role_steps(conn, user["id"], user["role"])
        if steps:
            result["steps"] = steps
        return result

    @app.post("/api/briefs/{brief_id}/generate", status_code=201)
    def generate_agents(
        brief_id: int,
        payload: GenerateRequest,
        user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER)),
    ):
        """생성 버튼. Job Queue+샌드박스로 부족한 역할을 배치 생성한다.

        `framework`: `tools`(기본 — 스킬 도구를 쓰는 직접 호출 엔진) · `simple_llm`(한 번 답하기) · `stub`(등록만, 무료).
        `use_llm=True`+미지정이면 simple_llm(2026-12-02, #14 E3 — CrewAI 방식 제거).
        """
        brief = conn.execute(
            "SELECT * FROM briefs WHERE id = ?", (brief_id,)
        ).fetchone()
        if brief is None:
            raise HTTPException(status_code=404, detail="브리프를 찾을 수 없습니다")
        generator = None
        framework = payload.framework or ("simple_llm" if payload.use_llm else "tools")
        if framework == "tools":
            generator = partial(jobs.tool_agent_generator, provider=payload.provider, model=payload.model)
        elif framework == "simple_llm":
            generator = partial(jobs.llm_agent_generator, provider=payload.provider, model=payload.model)
        return jobs.create_and_run_job(
            conn, brief_id, payload.task_ids, user["id"], generator=generator
        )
