"""할 일 관리 API — 내 업무·전체 업무·인박스, 할 일 상세·예산·메모·상태·우선순위·일정·작업 시간, 자원 계획, 재시도 예산·사람 판단, 의존관계, 활동, 참여자, 결과물, AI 도움, 후보 매칭·배정·위임·팀 리더·배정 취소.
(2026-12-02 `routes_work`에서 분리 — 본문은 옮기기 전 그대로.)"""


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

from hair_platform import (
    assignments,
    audit,
    cost,
    dashboard,
    deliverables,
    inbox,
    match_llm_judge,
    org_policy,
    pool,
)
from hair_platform.assignment import match_candidates
from hair_platform.auth import (
    Role,
    get_current_user,
    require_role,
)
from hair_platform.models import (
    AssignmentCancelRequest,
    AssignmentRequest,
    AssistRequest,
    DelegateAgentRequest,
    DeliverableCreate,
    TaskDependencyCreate,
    TaskHumanJudgmentUpdate,
    TaskCriteriaUpdate,
    TaskNotesUpdate,
    TaskParticipantInvite,
    TaskPriorityUpdate,
    TaskRetryBudgetUpdate,
    TaskStatusUpdate,
    TeamLeaderUpdate,
)


def register(app: FastAPI, conn: sqlite3.Connection) -> None:
    """할 일 관리 API — 내 업무·전체 업무·인박스, 할 일 상세·예산·메모·상태·우선순위·일정·작업 시간, 자원 계획, 재시도 예산·사람 판단, 의존관계, 활동, 참여자, 결과물, AI 도움, 후보 매칭·배정·위임·팀 리더·배정 취소."""

    @app.post("/api/tasks/{task_id}/match")
    def match_task(
        task_id: int,
        use_llm_judge: bool = False,
        user: sqlite3.Row = Depends(
            require_role(Role.ADMIN, Role.MANAGER, Role.MEMBER)
        ),
    ):
        """매칭 미리보기 + 점수 breakdown — 배정 요청(assignments)은 v2 범위.

        사용자 결정(2026-09-29, "매칭 점수 breakdown을 배정 후보
        본인에게 공개") — MEMBER도 호출할 수 있게 열되, 다른 후보의
        breakdown까지 보이면 프라이버시 문제라 자기 자신(human_pool.
        user_id로 연결된 항목)에 해당하는 한 건만 필터링해 돌려준다.

        사용자 요청(2026-11-02, "LLM judge로 추천 인력을 찾도록 개선") —
        결정론적 매칭(`match_candidates()`, 무료·즉시 — 역할명 부분일치
        포함)이 `generate_new=True`를 반환했을 때만, 그리고 호출부가
        `use_llm_judge=True`를 명시적으로 줬을 때만 `match_llm_judge.
        judge_candidates()`를 2차로 호출한다 — `llm.py`의 "비용 발생
        호출은 상위에서 게이팅" 원칙과 동일하게 기본값은 호출 없이
        무료로 끝난다(`retry_job_item`의 `use_llm` 파라미터와 같은
        패턴).

        사용자 요청(2026-11-02, "1번 방식 찾기시에 3번(직접 검색)처럼
        부분일치로 찾아지도록 개선하고 3번 방식은 삭제") — 수동 검색
        폴백("인력 검색"과 같은 `/api/pool/search` 재사용)은 제거했다.
        결정론적 매칭 자체가 역할명 부분일치까지 보도록 넓어졌고
        (`assignment._role_matches()`), 그래도 못 찾으면 LLM judge가
        최종 수단이다."""
        task = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
        if task is None:
            raise HTTPException(status_code=404, detail="Task를 찾을 수 없습니다")

        if not deliverables.can_see_task(conn, task_id, user):
            raise HTTPException(status_code=403, detail="이 할 일을 볼 권한이 없습니다")
        required_skills = json.loads(task["required_skills"])
        candidates = pool.human_pool_candidates(conn) + pool.agent_pool_candidates(conn)
        result = match_candidates(task["role_name"], required_skills, candidates)
        match_mode = "deterministic"
        if result.generate_new:  # 채워지지 않은 수요(2026-11-27, Phase D — 자원 분석)
            from hair_platform import resource_insights

            resource_insights.record_match_miss(conn, task_id, task["role_name"], required_skills)

        if result.generate_new and use_llm_judge:
            result = match_llm_judge.judge_candidates(conn, task, candidates)
            match_mode = "llm_judge" if not result.generate_new else "llm_judge_failed"

        # 누르면 어떻게 되나(2026-12-11) — 사람은 바로 확정되는지, 에이전트는 바깥(유료) 모델을 쓰는지
        def outcome(c) -> dict:
            from hair_platform import agent_start, approvals as approvals_mod

            if c.type == "agent":
                return {"cloud": agent_start.uses_cloud(conn, c.id)}
            return {"direct": c.user_id is not None and user["id"] in (c.user_id, approvals_mod.direct_boss(conn, c.user_id))}

        top = [
            {
                **outcome(sc.candidate),
                "candidate": sc.candidate.model_dump(),
                "score": sc.score,
                "breakdown": sc.breakdown,
                "exact_match": sc.exact_match,
                "rationale": sc.rationale,
                "notes": sc.notes,
                "over_capacity": sc.over_capacity,
            }
            for sc in result.top
        ]
        if user["role"] == Role.MEMBER.value:
            my_human = conn.execute(
                "SELECT id FROM human_pool WHERE user_id = ?", (user["id"],)
            ).fetchone()
            my_human_id = my_human["id"] if my_human else None
            top = [
                t
                for t in top
                if t["candidate"]["type"] == "human"
                and t["candidate"]["id"] == my_human_id
            ]

        return {
            "task_id": task_id,
            "generate_new": result.generate_new,
            "top": top,
            "match_mode": match_mode,
        }

    @app.get("/api/tasks/{task_id}/assign-options")
    def task_assign_options(task_id: int, user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER))):
        """이 할 일을 맡길 수 있는 사람·에이전트·파이프라인·팀(2026-12-11) — 추천 먼저, 한 목록으로."""
        from hair_platform import assign_options

        task = conn.execute("SELECT t.role_name, t.required_skills, b.raw_text FROM tasks t LEFT JOIN briefs b ON b.id = t.brief_id WHERE t.id = ?",
                            (task_id,)).fetchone()
        if task is None:
            raise HTTPException(status_code=404, detail="할 일을 찾을 수 없습니다")
        skills = json.loads(task["required_skills"] or "[]")
        items = assign_options.build(conn, user["id"], task["role_name"], skills, f"{task['role_name']} {task['raw_text'] or ''}", task_id)
        if not any(i["recommended"] and i["type"] in ("human", "agent") for i in items):  # 채워지지 않은 수요 — 자원 분석
            from hair_platform import resource_insights

            resource_insights.record_match_miss(conn, task_id, task["role_name"], skills)
        important = bool(conn.execute("SELECT full_approval_line FROM tasks WHERE id = ?", (task_id,)).fetchone()[0])
        return {"title": task["role_name"], "items": items, "important": important}

    @app.post("/api/tasks/{task_id}/assignments", status_code=201)
    def request_assignment(
        task_id: int,
        payload: AssignmentRequest,
        background_tasks: BackgroundTasks,
        user: sqlite3.Row = Depends(
            require_role(Role.ADMIN, Role.MANAGER, Role.MEMBER)
        ),
    ):
        """배정 요청. 승인 전까지는 `requested` 상태로만 남는다.

        사용자 결정(2026-09-29, "팀원 셀프서비스(본인이 직접 배정 요청)를
        허용") — MEMBER는 본인의 human_pool 레코드로만 요청할 수 있다
        (다른 사람·Agent를 대신 요청하는 건 여전히 admin/manager 전용).
        승인 게이트와 self-approval 방지는 그대로 적용되므로
        셀프서비스는 "요청 권한"만 넓힐 뿐 확정 권한은 늘리지 않는다."""
        task = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
        if task is None:
            raise HTTPException(status_code=404, detail="Task를 찾을 수 없습니다")
        if user["role"] == Role.MEMBER.value:
            my_human = conn.execute(
                "SELECT id FROM human_pool WHERE user_id = ?", (user["id"],)
            ).fetchone()
            if (
                payload.resource_type != "human"
                or my_human is None
                or payload.resource_id != my_human["id"]
            ):
                raise HTTPException(
                    status_code=403, detail="본인 배정 요청만 가능합니다"
                )
            # 볼 수 있는 할 일만(2026-12-10) — 셀프배정은 결재 없이 확정돼, 관계없는 할 일에 스스로를 배정하면 내용을 보고 AI까지
            # 실행할 수 있었다.
            if not deliverables.can_see_task(conn, task_id, user):
                raise HTTPException(status_code=403, detail="내가 요청했거나 초대받은 할 일에만 스스로 배정할 수 있습니다")
        # 용량·부재 경고(2026-11-27, Resource Management Phase A) — 막지 않고 알려 주고 활동 기록에 남긴다.
        from hair_platform import resource_capacity

        warnings = resource_capacity.assignment_warnings(conn, payload.resource_type, payload.resource_id)
        try:
            result = assignments.create_assignment_request(
                conn,
                task_id,
                payload.resource_type,
                payload.resource_id,
                user["id"],
                team_leader_id=payload.team_leader_id,
                replaces_assignment_id=payload.replaces_assignment_id,
            )
            # 결재 없이 확정된 파이프라인 배정(2026-12-07, AI 배정 결재 정책) — 결재 승인 때와 같이 바로 실행을 시작한다.
            if isinstance(result, dict) and result.get("confirmed_by") == "policy" and payload.resource_type == "pipeline":
                from hair_platform import agent_start, job_queue, pipeline_runtime

                try:
                    waiting = agent_start.hold(conn, task_id, "pipeline", payload.resource_id)  # 앞선 할 일이 끝나면 시작(2026-12-11)
                    if waiting:
                        result = {**result, "waiting_for": waiting}
                    elif pipeline_runtime.already_run(conn, payload.resource_id, task_id):
                        raise LookupError("pipeline_already_run_for_task")  # 끝난 실행을 또 돌리지 않는다(2026-12-10)
                    else:
                        run_id = pipeline_runtime.start_pipeline_run(conn, user["id"], payload.resource_id, task_id)
                        job_queue.enqueue(conn, "pipeline.stage", run_id, user["id"], background_tasks=background_tasks)
                        result = {**result, "pipeline_run_id": run_id}
                except (LookupError, ValueError):
                    pass  # 이미 실행 중이거나 템플릿이 그 사이 꺼짐 — 배정만 확정(결재 승인 때와 같다)
            if payload.start and payload.resource_type == "agent" and isinstance(result, dict):
                from hair_platform import agent_start

                if result.get("status") == "confirmed":
                    result = {**result, **agent_start.start(conn, task_id, user["id"], payload.resource_id, background_tasks)}
                else:  # 결재를 거치는 조직 — 승인되는 순간 시작한다
                    conn.execute("UPDATE assignments SET start_on_confirm = 1 WHERE id = ?", (result["assignment_id"],))
                    conn.commit()
            if warnings:
                audit.record(conn, user["id"], "assignment_requested_with_warning", "task", task_id,
                             after={"resource_type": payload.resource_type, "resource_id": payload.resource_id,
                                    "warnings": warnings})
                conn.commit()
                if isinstance(result, dict):
                    result = {**result, "warnings": warnings}
            return result
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/tasks/{task_id}/delegate", status_code=201)
    def delegate_agent(
        task_id: int,
        payload: DelegateAgentRequest,
        user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER)),
    ):
        """위임 — 결재 없이 즉시 확정되는 경량 배정. `request_assignment`
        ("배정")와 같은 ADMIN/MANAGER 권한 경계를 쓴다(Agent 관련 배정
        행동이 지금까지 MEMBER 셀프서비스 밖이었던 것과 동일) — 결재가
        없어 더 즉각적인 만큼, 권한은 더 좁히지 않고 그대로 유지한다."""
        try:
            if org_policy.ai_assignment_approval() == "required":  # 조직 정책이 결재면 위임도 결재를 거친다(2026-12-10)
                return assignments.create_assignment_request(conn, task_id, "agent", payload.agent_id, user["id"])
            return assignments.create_delegation(
                conn, task_id, payload.agent_id, user["id"]
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/tasks/{task_id}/assignments")
    def list_task_assignments(
        task_id: int, user: sqlite3.Row = Depends(get_current_user)
    ):
        """사용자 요청(2026-10-06, "팀 구성과 협업 프로세스를 하나의
        화면으로 합치는 방안" → 옵션 C 채택) — "업무 요청" 탭에서 할 일
        하나의 배정 현황(요청됨/확정됨/반려됨/대체됨)을 바로 보여주려면
        이 할 일에 걸린 `assignments` 전체를 조회할 방법이 있어야 하는데
        지금까지 없었다(`/api/org-chart`는 confirmed만, 그마저 task
        단위 조회가 아니다). 조직도(`GET /api/org-chart`)가 이미 전원
        공개하는 것과 같은 수준(이름+상태, 비용·성과점수는 제외)이라
        `get_current_user`로 연다 — status 제한 없이 이력 전체를
        최신순으로 돌려준다(화면에서 현재 상태/과거 이력을 구분해
        보여줄 수 있도록)."""
        task = conn.execute("SELECT id FROM tasks WHERE id = ?", (task_id,)).fetchone()
        if task is None:
            raise HTTPException(status_code=404, detail="할 일을 찾을 수 없습니다")
        if not deliverables.can_see_task(conn, task_id, user):  # 2026-12-10 — 예전엔 누구나 번호만 알면 봤다
            raise HTTPException(status_code=403, detail="이 할 일을 볼 권한이 없습니다")
        rows = conn.execute(
            """
            SELECT a.id, a.resource_type, a.resource_id, a.status,
                   a.team_leader_id,
                   hp.name AS human_name,
                   COALESCE(ap.name, ap.role_name) AS agent_role_name,
                   t.name AS team_name,
                   pt.name AS pipeline_name
            FROM assignments a
            LEFT JOIN human_pool hp ON hp.id = a.resource_id AND a.resource_type = 'human'
            LEFT JOIN agent_pool ap ON ap.id = a.resource_id AND a.resource_type = 'agent'
            LEFT JOIN teams t ON t.id = a.resource_id AND a.resource_type = 'team'
            LEFT JOIN pipeline_templates pt ON pt.id = a.resource_id AND a.resource_type = 'pipeline'
            WHERE a.task_id = ?
            ORDER BY a.id DESC
            """,
            (task_id,),
        ).fetchall()
        resource_names = {
            "human": lambda row: row["human_name"],
            "agent": lambda row: row["agent_role_name"],
            "team": lambda row: row["team_name"],
            "pipeline": lambda row: row["pipeline_name"],
        }
        return [
            {
                "id": row["id"],
                "resource_type": row["resource_type"],
                "resource_id": row["resource_id"],
                "resource_name": resource_names[row["resource_type"]](row),
                "status": row["status"],
                "team_leader_id": row["team_leader_id"],
            }
            for row in rows
        ]

    @app.get("/api/my-work")
    def get_my_work(
        limit: int = 50,
        offset: int = 0,
        user: sqlite3.Row = Depends(get_current_user),
    ):
        """확정된 배정 중 내가 당사자이거나(사람) 요청자인(Agent) task."""
        return deliverables.list_my_work(conn, user["id"], limit, offset)

    @app.get("/api/all-work")
    def get_all_work(
        limit: int = 200,
        offset: int = 0,
        user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER)),
    ):
        """할 일 보드의 "전체" 범위. `/api/my-work`와 같은 모양을
        반환하되 user_id로 안 좁힌다 — 조직 전체 현황이라 ADMIN/MANAGER
        전용."""
        return deliverables.list_all_work(conn, limit, offset)

    @app.get("/api/inbox")
    def get_inbox_endpoint(user: sqlite3.Row = Depends(get_current_user)):
        """Phase 5 — 통합 인박스. 결재 대기(Admin/매니저)·Agent 실행
        실패·낮은 Gate 점수 경고를 한 목록으로 합쳐 반환한다. 새 권한
        규칙을 추가하지 않는다 — 각
        항목은 기존 조회 함수(`approvals.list_inbox`/`deliverables.
        list_my_work`)가 이미 강제하는 접근 범위를 그대로 물려받는다."""
        return inbox.get_inbox(conn, user["id"], user["role"])

    @app.get("/api/tasks/{task_id}")
    def get_task_endpoint(task_id: int, user: sqlite3.Row = Depends(get_current_user)):
        """2026-10-08 — Task 단건 조회.
        지금까지 Task 단건 조회 엔드포인트가 없어 `notes` 등 새 필드를
        확인하려면 `GET /api/briefs/{brief_id}/tasks` 전체를 받아 걸러내야
        했다."""
        detail = deliverables.get_task_detail(conn, task_id)
        if detail is None:
            raise HTTPException(status_code=404, detail="할 일을 찾을 수 없습니다")
        if user["role"] not in ("admin", "manager") and (
            deliverables.task_view_relationship(conn, task_id, user["id"])
            is None
        ):
            raise HTTPException(
                status_code=403,
                detail="이 업무의 협업 워크스페이스에 접근할 권한이 없습니다",
            )
        # 요청 내용·요청자·맡긴 사람(2026-11-28, 신입·일반 사용자 관점) — 일을 맡은 사람이 워크스페이스를 열어도 무엇을
        # 해 달라는 건지(업무 요청 본문)와 누가 요청·배정했는지가 어디에도 없었다. 참가자 확인을 지난 뒤라 그대로 준다.
        b = conn.execute("SELECT b.raw_text, u.username FROM briefs b LEFT JOIN users u ON u.id = b.submitted_by "
                         "WHERE b.id = ?", (detail.get("brief_id"),)).fetchone()
        a = conn.execute("SELECT u.username FROM assignments a JOIN users u ON u.id = a.requested_by "
                         "WHERE a.task_id = ? AND a.status = 'confirmed' ORDER BY a.id LIMIT 1", (task_id,)).fetchone()
        detail = {**detail, "brief_text": b["raw_text"] if b else None, "requested_by_name": b["username"] if b else None,
                  "assigned_by_name": a["username"] if a else None}
        # 지금 누구 차례인지(2026-12-11) — 결과가 나오면 요청한 사람의 확인이 마지막이다
        from hair_platform import brief_flow

        owner = conn.execute("SELECT submitted_by FROM briefs WHERE id = ?", (detail.get("brief_id"),)).fetchone()
        held = conn.execute("SELECT 1 FROM assignments WHERE task_id = ? AND status = 'confirmed' AND start_on_confirm = 1", (task_id,)).fetchone()
        from hair_platform import stage_conditions

        return {**detail, "waiting_for": brief_flow.unfinished_predecessors(conn, task_id) if held else [],
                "brief_progress": brief_flow.progress(conn, detail["brief_id"]), "result_ready": brief_flow.finished(conn, task_id),
                "change_request": brief_flow.open_change_request(conn, task_id),
                # 미해결 조건부 승인 체크리스트(2026-12-26, D2)
                "open_conditions": stage_conditions.for_task(conn, task_id),
                "can_confirm": owner is not None and (owner[0] == user["id"] or user["role"] in ("admin", "manager")),
                "is_requester": owner is not None and owner[0] == user["id"],
                # 이 할 일을 내가 직접 하는가(2026-12-18, UX 개선 P0-3) — 요청만 한 사람은 "맡긴 일"에서 연다
                "is_participant": deliverables.task_participant_relationship(conn, task_id, user["id"]) is not None,
                "does_it_myself": deliverables.task_participant_relationship(conn, task_id, user["id"])
                in ("assignee", "team_leader", "team_member")}

    @app.get("/api/tasks/{task_id}/budget")
    def get_task_budget_endpoint(
        task_id: int, user: sqlite3.Row = Depends(get_current_user)
    ):
        """사용자 요청(2026-11-05, 로드맵 9번 "Task 레벨 비용/재시도
        예산 추적") — `cost.task_report()`(단가 기반 추정 비용 + 실제
        토큰 사용량)와 `dashboard.task_retry_summary()`(파이프라인
        단계 시도 + Crew 재실행 합산)를 한 번에 돌려준다. 권한은
        위 `GET /api/tasks/{task_id}`와 동일."""
        task = conn.execute("SELECT id FROM tasks WHERE id = ?", (task_id,)).fetchone()
        if task is None:
            raise HTTPException(status_code=404, detail="할 일을 찾을 수 없습니다")
        if user["role"] not in ("admin", "manager") and (
            deliverables.task_view_relationship(conn, task_id, user["id"])
            is None
        ):
            raise HTTPException(
                status_code=403,
                detail="이 업무의 협업 워크스페이스에 접근할 권한이 없습니다",
            )
        return {
            "cost": cost.task_report(conn, task_id),
            "retries": dashboard.task_retry_summary(conn, task_id),
        }

    @app.patch("/api/tasks/{task_id}/notes")
    def update_task_notes_endpoint(
        task_id: int,
        payload: TaskNotesUpdate,
        user: sqlite3.Row = Depends(get_current_user),
    ):
        """Task 메모. 참가자 본인만 수정(결재 불필요한 가벼운
        메모라 대리 작성 제한만 `create_comment()`와 동일하게 건다)."""
        try:
            return deliverables.update_task_notes(
                conn, task_id, user["id"], payload.notes,
                allow_supervisor_override=user["role"] in ("admin", "manager"),
            )
        except ValueError:
            raise HTTPException(
                status_code=404, detail="할 일을 찾을 수 없습니다"
            ) from None
        except PermissionError:
            raise HTTPException(
                status_code=403,
                detail="이 업무의 협업 워크스페이스에 접근할 권한이 없습니다",
            ) from None

    @app.patch("/api/tasks/{task_id}/acceptance-criteria")
    def update_task_criteria_endpoint(
        task_id: int,
        payload: TaskCriteriaUpdate,
        user: sqlite3.Row = Depends(get_current_user),
    ):
        """할 일의 받아들일 조건(2026-12-09, 평가 개선 H5) — 메모와 같은 권한."""
        try:
            return deliverables.update_task_criteria(
                conn, task_id, user["id"], payload.criteria,
                allow_supervisor_override=user["role"] in ("admin", "manager"),
            )
        except ValueError:
            raise HTTPException(status_code=404, detail="할 일을 찾을 수 없습니다") from None
        except PermissionError:
            raise HTTPException(status_code=403, detail="이 업무의 협업 워크스페이스에 접근할 권한이 없습니다") from None

    @app.patch("/api/tasks/{task_id}/status")
    def update_task_status_endpoint(
        task_id: int,
        payload: TaskStatusUpdate,
        user: sqlite3.Row = Depends(get_current_user),
    ):
        """2026-10-08, Phase 4 — 할 일 보드 칸반 상태 이동.
        `update_task_notes_endpoint()`와 같은 참가자 전용 판정."""
        try:
            return deliverables.update_task_status(
                conn, task_id, user["id"], payload.status, allow_supervisor_override=user["role"] in ("admin", "manager")
            )
        except ValueError:
            raise HTTPException(
                status_code=404, detail="할 일을 찾을 수 없습니다"
            ) from None
        except PermissionError:
            raise HTTPException(
                status_code=403,
                detail="이 업무의 협업 워크스페이스에 접근할 권한이 없습니다",
            ) from None

    @app.patch("/api/tasks/{task_id}/priority")
    def update_task_priority_endpoint(
        task_id: int,
        payload: TaskPriorityUpdate,
        user: sqlite3.Row = Depends(get_current_user),
    ):
        """2026-10-08, Phase 4."""
        try:
            return deliverables.update_task_priority(
                conn, task_id, user["id"], payload.priority, allow_supervisor_override=user["role"] in ("admin", "manager")
            )
        except ValueError:
            raise HTTPException(
                status_code=404, detail="할 일을 찾을 수 없습니다"
            ) from None
        except PermissionError:
            raise HTTPException(
                status_code=403,
                detail="이 업무의 협업 워크스페이스에 접근할 권한이 없습니다",
            ) from None

    # 기한·예상 시간·인원(2026-11-27, Resource Management Phase B — `resource_planning`).
    @app.get("/api/tasks/{task_id}/schedule")
    def get_task_schedule(task_id: int, user: sqlite3.Row = Depends(get_current_user)):
        from hair_platform import resource_planning

        if (user["role"] not in (Role.ADMIN.value, Role.MANAGER.value)
                and deliverables.task_view_relationship(conn, task_id, user["id"]) is None):
            raise HTTPException(status_code=403, detail="이 업무의 협업 워크스페이스에 접근할 권한이 없습니다")
        try:
            return resource_planning.task_schedule_info(conn, task_id)
        except LookupError:
            raise HTTPException(status_code=404, detail="할 일을 찾을 수 없습니다") from None

    @app.patch("/api/tasks/{task_id}/schedule")
    def update_task_schedule(task_id: int, payload: dict = Body(...), user: sqlite3.Row = Depends(get_current_user)):
        """`{"due_date": "2026-12-05" | null, "estimate_hours": 6 | null}` — 참가자·admin·manager."""
        from hair_platform import resource_planning

        if user["role"] == Role.VIEWER.value or (
                user["role"] not in (Role.ADMIN.value, Role.MANAGER.value)
                and deliverables.task_participant_relationship(conn, task_id, user["id"]) is None):
            raise HTTPException(status_code=403, detail="이 업무의 협업 워크스페이스에 접근할 권한이 없습니다")
        est = payload.get("estimate_hours")
        if est is not None and (isinstance(est, bool) or not isinstance(est, int | float)):
            raise HTTPException(status_code=400, detail="estimate_hours_must_be_number")
        try:
            resource_planning.set_task_schedule(conn, user["id"], task_id, payload.get("due_date"), est)
            return resource_planning.task_schedule_info(conn, task_id)
        except LookupError:
            raise HTTPException(status_code=404, detail="할 일을 찾을 수 없습니다") from None
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    # ---------- 작업 시간 기록(2026-11-28, Resource Management 5번) ----------
    def _time_call(fn, *args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/tasks/{task_id}/time")
    def get_task_time(task_id: int, user: sqlite3.Row = Depends(get_current_user)):
        """그 할 일의 작업 시간 기록·사람별 합계 — 참가자·admin·manager(일정과 같은 범위)."""
        from hair_platform import time_entries

        if user["role"] not in (Role.ADMIN.value, Role.MANAGER.value) and \
                deliverables.task_view_relationship(conn, task_id, user["id"]) is None:
            raise HTTPException(status_code=403, detail="이 업무의 협업 워크스페이스에 접근할 권한이 없습니다")
        if conn.execute("SELECT 1 FROM tasks WHERE id = ?", (task_id,)).fetchone() is None:
            raise HTTPException(status_code=404, detail="task_not_found")
        return time_entries.for_task(conn, task_id, user)

    @app.post("/api/tasks/{task_id}/time", status_code=201)
    def post_task_time(task_id: int, payload: dict = Body(...), user: sqlite3.Row = Depends(get_current_user)):
        """`{"hours": 2.5, "work_date": "2026-11-28", "human_id": 3(admin·manager만, 없으면 본인), "note": ""}`."""
        from hair_platform import time_entries

        hid = payload.get("human_id")
        if hid is not None and (isinstance(hid, bool) or not isinstance(hid, int)):
            raise HTTPException(status_code=400, detail="human_id_must_be_integer")
        hours = payload.get("hours")
        if isinstance(hours, bool) or not isinstance(hours, int | float):
            raise HTTPException(status_code=400, detail="hours_must_be_number")
        return _time_call(time_entries.add_entry, conn, user, task_id, hours, payload.get("work_date"),
                          human_id=hid, note=str(payload.get("note") or ""))

    @app.delete("/api/time-entries/{entry_id}")
    def delete_time_entry(entry_id: int, user: sqlite3.Row = Depends(get_current_user)):
        from hair_platform import time_entries

        return _time_call(time_entries.delete_entry, conn, user, entry_id)

    @app.get("/api/resource-planning")
    def get_resource_planning(user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER))):
        """자원 운용 — 앞으로 4주 사람별 배분 시간/용량, 지연·임박, 인원 부족, 역할별 수요와 공급."""
        from hair_platform import resource_planning

        return resource_planning.overview(conn)

    @app.patch("/api/tasks/{task_id}/retry-budget")
    def update_task_retry_budget_endpoint(
        task_id: int,
        payload: TaskRetryBudgetUpdate,
        user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER)),
    ):
        """사용자 요청(2026-11-05, 로드맵 9번 "Task 레벨 비용/재시도
        예산 추적") — `notes`/`status`/`priority`(참가자 전용)와 달리
        거버넌스성 설정이라 admin/manager 전용으로 좁힌다."""
        try:
            return deliverables.update_task_retry_budget(
                conn, task_id, user["id"], payload.max_retry_budget
            )
        except ValueError:
            raise HTTPException(
                status_code=404, detail="할 일을 찾을 수 없습니다"
            ) from None

    @app.patch("/api/tasks/{task_id}/human-judgment")
    def update_task_human_judgment_endpoint(
        task_id: int,
        payload: TaskHumanJudgmentUpdate,
        user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER)),
    ):
        """사용자 요청(2026-11-17, "Human Agency Scale... 인간 고유
        능력을 보호하는 Task는 Gate 점수와 무관하게 항상 사람에게
        올라가야 한다" → "구현 시작") — `retry-budget`과 같은 이유로
        admin/manager 전용 거버넌스 설정."""
        try:
            return deliverables.update_task_human_judgment(
                conn, task_id, user["id"], payload.requires_human_judgment
            )
        except ValueError:
            raise HTTPException(
                status_code=404, detail="할 일을 찾을 수 없습니다"
            ) from None

    @app.post("/api/tasks/{task_id}/dependencies", status_code=201)
    def add_task_dependency_endpoint(
        task_id: int,
        payload: TaskDependencyCreate,
        user: sqlite3.Row = Depends(get_current_user),
    ):
        """2026-10-08, Phase 4 — 선행 작업 추가. 자기참조·순환은
        `deliverables.add_task_dependency()`가 검사한다."""
        try:
            return deliverables.add_task_dependency(
                conn, task_id, user["id"], payload.depends_on_task_id
            )
        except PermissionError:
            raise HTTPException(
                status_code=403,
                detail="이 업무의 협업 워크스페이스에 접근할 권한이 없습니다",
            ) from None
        except ValueError as exc:
            reason = str(exc)
            if reason == "task_not_found":
                raise HTTPException(
                    status_code=404, detail="할 일을 찾을 수 없습니다"
                ) from None
            if reason == "depends_on_task_not_found":
                raise HTTPException(
                    status_code=404, detail="선행 작업을 찾을 수 없습니다"
                ) from None
            if reason == "self_dependency":
                raise HTTPException(
                    status_code=400,
                    detail="자기 자신을 선행 작업으로 지정할 수 없습니다",
                ) from None
            if reason == "cycle_detected":
                raise HTTPException(
                    status_code=409, detail="이 의존관계를 추가하면 순환이 생깁니다"
                ) from None
            raise HTTPException(
                status_code=409, detail="이미 등록된 의존관계입니다"
            ) from None

    @app.delete("/api/tasks/{task_id}/dependencies/{depends_on_task_id}")
    def remove_task_dependency_endpoint(
        task_id: int,
        depends_on_task_id: int,
        user: sqlite3.Row = Depends(get_current_user),
    ):
        """2026-10-08, Phase 4 — 설계 문서엔 없지만 POST의 자연스러운
        대칭으로 추가(`remove_task_dependency()` 독스트링 참고)."""
        try:
            deliverables.remove_task_dependency(
                conn, task_id, user["id"], depends_on_task_id
            )
        except PermissionError:
            raise HTTPException(
                status_code=403,
                detail="이 업무의 협업 워크스페이스에 접근할 권한이 없습니다",
            ) from None
        except ValueError:
            raise HTTPException(
                status_code=404, detail="등록된 의존관계를 찾을 수 없습니다"
            ) from None
        return {
            "task_id": task_id,
            "depends_on_task_id": depends_on_task_id,
            "deleted": True,
        }

    @app.get("/api/tasks/{task_id}/dependencies")
    def get_task_dependencies_endpoint(
        task_id: int, user: sqlite3.Row = Depends(get_current_user)
    ):
        """2026-10-08, Phase 4 — **사용자 결정**: 1차 "선행 작업
        목록"이 아니라 Riido 수준의 그래프 시각화로 바로 간다. 이
        엔드포인트는 그 그래프가 그릴 노드/엣지(연결된 컴포넌트 전체)를
        반환한다(`deliverables.task_dependency_graph()`)."""
        if user["role"] not in ("admin", "manager") and (
            deliverables.task_view_relationship(conn, task_id, user["id"])
            is None
        ):
            raise HTTPException(
                status_code=403,
                detail="이 업무의 협업 워크스페이스에 접근할 권한이 없습니다",
            )
        try:
            return deliverables.task_dependency_graph(conn, task_id)
        except ValueError:
            raise HTTPException(
                status_code=404, detail="할 일을 찾을 수 없습니다"
            ) from None

    @app.get("/api/tasks/{task_id}/activity")
    def get_task_activity_endpoint(
        task_id: int, user: sqlite3.Row = Depends(get_current_user)
    ):
        """배정·결과물·댓글·Agent 실행·결재·Task 변경을 합친 통합
        타임라인."""
        if user["role"] not in ("admin", "manager") and (
            deliverables.task_view_relationship(conn, task_id, user["id"])
            is None
        ):
            raise HTTPException(
                status_code=403,
                detail="이 업무의 협업 워크스페이스에 접근할 권한이 없습니다",
            )
        try:
            return deliverables.task_activity(conn, task_id)
        except ValueError:
            raise HTTPException(
                status_code=404, detail="할 일을 찾을 수 없습니다"
            ) from None

    @app.post("/api/tasks/{task_id}/participants", status_code=201)
    def invite_task_participant_endpoint(
        task_id: int,
        payload: TaskParticipantInvite,
        user: sqlite3.Row = Depends(get_current_user),
    ):
        """2026-10-08, Phase 2 — 결재 불필요한 가벼운 초대.
        admin/manager는 항상 가능하고, 그 외엔
        이 task에 이미 댓글을 달 수 있는 사람(정식 참가자 또는 이미
        초대된 사람)만 — "초대의 초대"는 허용하되 완전한 외부인이
        마음대로 사람/Agent를 끌어들이진 못하게 한다."""
        if user["role"] not in ("admin", "manager") and not (
            deliverables.can_comment_on_task(conn, task_id, user["id"])
        ):
            raise HTTPException(
                status_code=403,
                detail="이 업무에 참가자를 초대할 권한이 없습니다",
            )
        try:
            return deliverables.invite_participant(
                conn,
                task_id,
                user["id"],
                payload.participant_type,
                payload.participant_id,
            )
        except ValueError as exc:
            if str(exc) == "task_not_found":
                raise HTTPException(
                    status_code=404, detail="할 일을 찾을 수 없습니다"
                ) from None
            if str(exc) == "agent_not_found":
                raise HTTPException(
                    status_code=404, detail="에이전트를 찾을 수 없습니다"
                ) from None
            if str(exc) == "user_not_found":
                raise HTTPException(
                    status_code=404, detail="사용자를 찾을 수 없습니다"
                ) from None
            raise HTTPException(
                status_code=409, detail="이미 초대된 참가자입니다"
            ) from None

    @app.get("/api/tasks/{task_id}/participants")
    def list_task_participants_endpoint(
        task_id: int, user: sqlite3.Row = Depends(get_current_user)
    ):
        """Phase 2 — 초대된 참가자 목록."""
        if user["role"] not in ("admin", "manager") and not (
            deliverables.can_comment_on_task(conn, task_id, user["id"])
        ):
            raise HTTPException(
                status_code=403,
                detail="이 업무의 협업 워크스페이스에 접근할 권한이 없습니다",
            )
        return deliverables.list_participants(conn, task_id)

    @app.get("/api/tasks/{task_id}/deliverables")
    def list_task_deliverables(
        task_id: int, user: sqlite3.Row = Depends(get_current_user)
    ):
        """협업 워크스페이스 타임라인(시간순)."""
        task = conn.execute("SELECT id FROM tasks WHERE id = ?", (task_id,)).fetchone()
        if task is None:
            raise HTTPException(status_code=404, detail="할 일을 찾을 수 없습니다")
        if user["role"] not in ("admin", "manager") and (
            deliverables.task_view_relationship(conn, task_id, user["id"])
            is None
        ):
            raise HTTPException(
                status_code=403,
                detail="이 업무의 협업 워크스페이스에 접근할 권한이 없습니다",
            )
        items = deliverables.list_deliverables(conn, task_id)
        # 구성원용 긴급정지(2026-12-17, 운영 표준 ACC-04) — 에이전트가 쓴 결과물 카드에 "이 에이전트 긴급정지"를 보여 줄지.
        # 권한 판단은 실제 정지(`agent_ownership.halt`)와 같은 함수를 쓴다.
        from hair_platform import agent_ownership

        agents: dict[int, dict | None] = {}
        for d in items:
            if d.get("author_type") != "agent" or d.get("author_id") is None:
                continue
            aid = d["author_id"]
            if aid not in agents:
                a = conn.execute("SELECT * FROM agent_pool WHERE id = ?", (aid,)).fetchone()
                agents[aid] = None if a is None else {"agent_id": aid, "status": a["status"],
                                                      "can_halt": agent_ownership.can_halt(conn, user, a),
                                                      # 자동 실행일 때만 — 결과물을 받는 사람이 한 단계 내릴 수 있다(ACC-04, 2026-12-19)
                                                      "can_lower": a["autonomy"] == "auto" and agent_ownership.can_lower(conn, user, a)}
            d["author_halt"] = agents[aid]
        # 자동화된 결정(2026-12-17, 운영 표준 PPL-05) — 표시된 파이프라인의 결과물이면 거부·설명 요구를 카드에서 넣게 한다.
        from hair_platform import automated_decisions

        flagged = automated_decisions.flagged_templates(conn)
        if flagged:
            for d in items:
                info = automated_decisions.for_deliverable(conn, d["id"])
                if info["automated"]:
                    d["automated_decision"] = info
        return items

    @app.post("/api/tasks/{task_id}/deliverables", status_code=201)
    def create_task_deliverable(
        task_id: int,
        payload: DeliverableCreate,
        user: sqlite3.Row = Depends(get_current_user),
    ):
        """사람 결과물 작성. 대리 작성 금지(참가자 본인만)."""
        try:
            deliverable_id = deliverables.create_deliverable(
                conn, task_id, user["id"], payload.content, payload.content_type
            )
        except ValueError as exc:
            if str(exc) == "task_not_found":
                raise HTTPException(
                    status_code=404, detail="할 일을 찾을 수 없습니다"
                ) from None
            raise HTTPException(
                status_code=400, detail="내용을 입력해야 합니다"
            ) from None
        except PermissionError:
            raise HTTPException(
                status_code=403,
                detail="이 업무의 협업 워크스페이스에 접근할 권한이 없습니다",
            ) from None
        return {"id": deliverable_id}

    @app.post("/api/tasks/{task_id}/assist")
    def assist_task(
        task_id: int,
        payload: AssistRequest,
        user: sqlite3.Row = Depends(get_current_user),
    ):
        """ "LLM으로 도와줘". 실제 LLM API를 호출하므로 비용이
        발생한다. 결과는 저장하지 않는다 — 검토 후 별도로 제출해야 한다.
        팀원/뷰어는 provider/model을 선택할 수 없다(RBAC 결정, 비용
        통제)."""
        if user["role"] not in ("admin", "manager") and (
            payload.provider or payload.model
        ):
            raise HTTPException(
                status_code=400,
                detail="팀원은 provider/model을 직접 선택할 수 없습니다",
            )
        try:
            draft = deliverables.assist(
                conn,
                task_id,
                user["id"],
                payload.draft_context,
                payload.provider,
                payload.model,
                payload.content_type,
            )
        except ValueError:
            raise HTTPException(
                status_code=404, detail="할 일을 찾을 수 없습니다"
            ) from None
        except PermissionError:
            raise HTTPException(
                status_code=403,
                detail="이 업무의 협업 워크스페이스에 접근할 권한이 없습니다",
            ) from None
        return {"draft": draft}

    # 인박스 알림 확인(숨김)(2026-11-30, 사용성 Phase B) — 상태가 바뀌면(키가 바뀌면) 다시 뜬다
    @app.post("/api/inbox/dismiss")
    def dismiss_inbox_item(payload: dict = Body(...), user: sqlite3.Row = Depends(get_current_user)):
        from hair_platform import inbox as inbox_mod

        key = str(payload.get("key") or "").strip()
        if not key:
            raise HTTPException(status_code=400, detail="key가 필요합니다")
        if key.split(":", 1)[0] not in inbox_mod.DISMISSABLE:
            raise HTTPException(status_code=400, detail="이 항목은 확인으로 숨길 수 없습니다 — 처리하면 사라집니다")
        inbox_mod.dismiss(conn, user["id"], key)
        return {"ok": True}

    @app.patch("/api/assignments/{assignment_id}/team-leader")
    def update_team_leader_endpoint(
        assignment_id: int,
        payload: TeamLeaderUpdate,
        user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER)),
    ):
        """사용자 결정(2026-10-06, "팀 리더는 배정 요청자가 기본값,
        변경 가능") — 팀 배정이 아직 `requested` 상태일 때만 바꿀 수
        있다(`assignments.update_team_leader()` 참고)."""
        try:
            assignments.update_team_leader(
                conn, user["id"], assignment_id, payload.team_leader_id
            )
        except ValueError as exc:
            detail = {
                "assignment_not_found": "배정을 찾을 수 없습니다",
                "not_a_team_assignment": "팀 배정이 아닙니다",
                "team_leader_only_changeable_while_requested": "결재 대기 중(requested)일 때만 팀 리더를 바꿀 수 있습니다",
                "user_not_found": "사용자를 찾을 수 없습니다",
            }.get(str(exc), str(exc))
            raise HTTPException(status_code=400, detail=detail) from exc
        return {"id": assignment_id, "team_leader_id": payload.team_leader_id}

    @app.post("/api/assignments/{assignment_id}/decline")
    def decline_assignment_endpoint(assignment_id: int, payload: AssignmentCancelRequest,
                                    user: sqlite3.Row = Depends(get_current_user)):
        """맡은 사람이 "맡기 어렵습니다"(2026-12-10) — 사유가 맡긴 사람의 인박스로 간다."""
        try:
            assignments.decline_assignment(conn, user["id"], assignment_id, payload.reason or "")
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from None
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None
        return {"assignment_id": assignment_id, "status": "cancelled"}

    @app.patch("/api/tasks/{task_id}/full-approval-line")
    def update_full_approval_line(task_id: int, payload: dict = Body(...),
                                  user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER))):
        """중요한 업무 — 결재를 직속 상사 한 명이 아니라 윗선 전체가 하게(2026-12-10). 켠 뒤에 생기는 결재부터."""
        on = bool(payload.get("enabled"))
        if conn.execute("UPDATE tasks SET full_approval_line = ? WHERE id = ?", (int(on), task_id)).rowcount == 0:
            raise HTTPException(status_code=404, detail="할 일을 찾을 수 없습니다")
        audit.record(conn, user["id"], "task_full_approval_line_set", "tasks", task_id, after={"enabled": on})
        conn.commit()
        return {"task_id": task_id, "full_approval_line": on}

    @app.post("/api/assignments/{assignment_id}/cancel")
    def cancel_assignment_endpoint(
        assignment_id: int,
        payload: AssignmentCancelRequest,
        user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER)),
    ):
        """사용자 보고(2026-10-19, "업무 요청 삭제가 확정된 배정 때문에
        막히는데 정리할 방법이 없다") — 결재 체인 없이(이미 확정됐거나,
        아직 결재 중인 배정 자체를 되돌리는 것뿐이라 새 승인이 필요
        없다) 즉시 취소한다. `assignments.cancel_assignment()` 참고."""
        try:
            result = assignments.cancel_assignment(
                conn, user["id"], assignment_id, payload.reason
            )
            # 파이프라인 배정을 취소하면 도는 실행도 멈춘다(2026-12-10 — 배정만 없어지고 AI는 계속 돌았다).
            from hair_platform import pipeline_runtime

            result["cancelled_run_ids"] = [
                pipeline_runtime.request_pipeline_run_cancel(conn, user["id"], r[0])["id"] for r in conn.execute(
                    "SELECT r.id FROM pipeline_runs r JOIN assignments a ON a.resource_type = 'pipeline' AND a.resource_id = r.pipeline_template_id "
                    "AND a.task_id = r.task_id WHERE a.id = ? AND r.status IN ('running', 'paused_for_approval')", (assignment_id,)).fetchall()]
        except ValueError as exc:
            detail = {
                "assignment_not_found": "배정을 찾을 수 없습니다",
                "assignment_not_cancellable": "이미 종료된 배정(반려/대체/취소됨)은 다시 취소할 수 없습니다",
            }.get(str(exc), str(exc))
            raise HTTPException(status_code=400, detail=detail) from exc
        return result
