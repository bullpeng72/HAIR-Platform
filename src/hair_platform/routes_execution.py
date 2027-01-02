"""업무 실행 API — AI 에이전트·팀 크루·즉석 크루·파이프라인 실행, 실행 작업·파이프라인 실행 기록(피드백·도구 호출·추적·이어서 실행·취소), 사람 작업(확인·재배정·파일·완료), 크루 실행 기록, 작업 항목 재시도.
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
    File,
    Form,
    HTTPException,
    UploadFile,
)

from hair_platform import deliverable_execution
from hair_platform import job_queue  # 백그라운드 작업 큐(2026-11-26, P1-6 2단계)
from hair_platform import llm_gate, work, work_titles  # 작업 목록·중단(2026-12-06)
from hair_platform import (
    assignments,
    audit,
    crew_history,
    deliverables,
    documents,
    jobs,
    org_policy,
    pipeline_runtime,
    pool_registry,
    run_limits,
    teams,
)
from hair_platform.auth import (
    Role,
    get_current_user,
    require_role,
)
from hair_platform.models import (
    AdhocCrewExecuteRequest,
    PipelineExecuteRequest,
    TeamCrewExecuteRequest,
)
from hair_platform.routes_common import (
    _reject_if_too_large,
)


def pipeline_approval_request(conn: sqlite3.Connection, task_id: int, template_id: int, user_id: int) -> dict | None:
    """조직 정책이 "AI에게 맡길 때 결재"면 실행 대신 배정 결재를 올린다(2026-12-10 — 승인되면 저절로 실행된다). 이미 승인된 배정이
    있거나 결재가 필요 없는 정책이면 None."""
    if org_policy.ai_assignment_approval() != "required" or conn.execute(
            "SELECT 1 FROM assignments WHERE task_id = ? AND resource_type = 'pipeline' AND resource_id = ? AND status = 'confirmed'",
            (task_id, template_id)).fetchone():
        return None
    try:
        result = assignments.create_assignment_request(conn, task_id, "pipeline", template_id, user_id)
    except ValueError as exc:
        if str(exc) != "already_assigned":
            raise
        raise LookupError("이 파이프라인은 이미 결재를 기다리고 있습니다 — 승인되면 저절로 시작합니다") from None
    return {"run_id": None, "status": "approval_requested", "assignment_id": result["assignment_id"]}


def register(app: FastAPI, conn: sqlite3.Connection) -> None:
    """업무 실행 API — AI 에이전트·팀 크루·즉석 크루·파이프라인 실행, 실행 작업·파이프라인 실행 기록(피드백·도구 호출·추적·이어서 실행·취소), 사람 작업(확인·재배정·파일·완료), 크루 실행 기록, 작업 항목 재시도."""

    @app.post("/api/tasks/{task_id}/execute-agent", status_code=202)
    async def trigger_agent_execution(
        task_id: int,
        background_tasks: BackgroundTasks,
        provider: str | None = Form(None),
        model: str | None = Form(None),
        agent_id: int | None = Form(None),
        content_type: str = Form("text"),
        attachment: UploadFile | None = File(None),
        folder: list[UploadFile] | None = File(None),  # 폴더 참고자료(2026-11-30) — 파일마다 폴더 안 경로가 이름
        user: sqlite3.Row = Depends(get_current_user),
    ):
        """Phase 4로 비동기화 — task에 배정된 Agent 실행을 큐에
        올린다. 검증만 동기로 마치고 202로 즉시 응답하며, 실제 LLM 호출
        (비용 발생)은 응답 전송 후 백그라운드에서 진행된다 — Web UI는
        `GET .../agent-execution-jobs`로 폴링해 완료를 확인한다. 요청자
        본인 또는 매니저/관리자(감독 대리 실행 허용 — "작성"과
        달리 "지금 실행시켜라"는 대리해도 저자성이 안 흐려짐).

        사용자 요청(2026-10-26, "A안 + B안")으로 멀티파트로 전환했다 —
        `attachment`(선택)는 이번 1회 실행에만 쓸 참고자료다. 추출한
        텍스트만 `deliverable_execution.start_agent_execution()`에 넘기고 그
        원본 파일이나 텍스트는 어디에도 저장하지 않는다(감사 로그엔
        파일명·글자수만 남김). "AI 에이전트 관리" 화면의 전역 "자료
        업로드" 버튼(지난 설계)은 업무 맥락이 없어 폐지했고, 그 자리를
        여기(업무에 실제로 배정된 실행 경로)가 대신한다."""
        if user["role"] not in ("admin", "manager") and (provider or model):
            raise HTTPException(
                status_code=400,
                detail="팀원은 provider/model을 직접 선택할 수 없습니다",
            )

        attachment_text: str | None = None
        attachment_filename: str | None = None
        if attachment is not None and attachment.filename:
            raw_bytes = await attachment.read()
            _reject_if_too_large(attachment.filename, raw_bytes)
            attachment_filename = attachment.filename
            try:
                attachment_text = documents.extract_text(attachment_filename, raw_bytes)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
        elif folder:
            from hair_platform.routes_common import read_folder_upload

            attachment_filename, attachment_text = await read_folder_upload([f for f in folder if f.filename])

        try:
            job = deliverable_execution.start_agent_execution(
                conn,
                task_id,
                user["id"],
                allow_supervisor_override=user["role"] in ("admin", "manager"),
                agent_id=agent_id,
                content_type=content_type,
                attachment_text=attachment_text,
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
        except LookupError as exc:
            if str(exc) == "agent_already_running":
                raise HTTPException(
                    status_code=409,
                    detail="이미 실행 중인 작업이 있습니다 — 완료를 기다려 주세요",
                ) from None
            if str(exc) == "agent_not_active":
                raise HTTPException(
                    status_code=409,
                    detail="배정된 에이전트가 긴급정지·퇴역 상태라 실행할 수 없습니다 — 다시 배정하세요",
                ) from None
            raise HTTPException(
                status_code=409,
                detail="이 업무에 확정된 AI 에이전트 배정이 없습니다",
            ) from None
        if attachment_text is not None:
            audit.record(
                conn,
                user["id"],
                "agent_execution_attachment_used",
                "agent_execution_jobs",
                job["job_id"],
                after={
                    "filename": attachment_filename,
                    "char_count": len(attachment_text),
                },
            )
            conn.commit()
        job_queue.enqueue(
            conn, "deliverable.agent_execution",
            job["job_id"],
            task_id,
            job["agent_id"],
            user["id"],
            job["role_name"],
            job["prompt"],
            provider,
            model,
            content_type,
            background_tasks=background_tasks,
        )
        return {"job_id": job["job_id"], "status": "running"}

    @app.post("/api/tasks/{task_id}/execute-team-crew", status_code=202)
    def trigger_team_crew_execution(
        task_id: int,
        payload: TeamCrewExecuteRequest,
        background_tasks: BackgroundTasks,
        user: sqlite3.Row = Depends(get_current_user),
    ):
        """사용자 요청(2026-10-07, "crew 실행에서... 복수 그룹 가능하도록
        개선... 사람-에이전트 연동이 가능한 구조인지 확인") — Phase 3.
        이 할 일에 confirmed로 배정된 팀 하나의 Agent 멤버 전원을 CrewAI Crew로
        실행하고, 결과를 이 할 일의 deliverables/결재 체인에 연결한다 —
        단일 Agent 실행(`execute-agent`)과 같은 비동기 패턴."""
        if user["role"] not in ("admin", "manager") and (
            payload.provider
            or payload.model
            or payload.planning
            or payload.manager_provider
            or payload.manager_model
        ):
            raise HTTPException(
                status_code=400,
                detail="팀원은 provider/model/매니저 LLM/planning을 직접 선택할 수 없습니다",
            )
        try:
            job = deliverable_execution.start_team_crew_execution(
                conn,
                task_id,
                payload.team_id,
                user["id"],
                manager_agent_id=payload.manager_agent_id,
                allow_supervisor_override=user["role"] in ("admin", "manager"),
            )
        except PermissionError:
            raise HTTPException(
                status_code=403,
                detail="이 업무의 협업 워크스페이스에 접근할 권한이 없습니다",
            ) from None
        except LookupError as exc:
            if str(exc) == "agent_already_running":
                raise HTTPException(
                    status_code=409,
                    detail="이미 실행 중인 작업이 있습니다 — 완료를 기다려 주세요",
                ) from None
            raise HTTPException(status_code=409, detail=str(exc)) from None
        except ValueError as exc:
            detail = {
                "team_not_found": "팀을 찾을 수 없습니다",
                "team_not_confirmed_for_task": "이 할 일에 확정 배정된 팀이 아닙니다",
                "team_has_no_active_agents": "이 팀에 온보딩(active)된 에이전트 멤버가 없습니다",
                "manager_agent_not_in_team": "매니저로 지정한 에이전트가 이 팀의 멤버가 아닙니다",
            }.get(str(exc), str(exc))
            raise HTTPException(status_code=400, detail=detail) from None
        # 사용자 요청(2026-10-20, "고급 에이전트 관리") — 호출자가
        # process/manager_agent_id를 명시하지 않았으면(기존처럼 매번
        # 새로 고르지 않아도 되도록) "팀 관리"에서 저장해둔 팀 기본값을
        # 쓴다 — 그마저 없으면 기존처럼 "sequential"/None(자동 추정)으로
        # 떨어진다(하위 호환).
        team_defaults = teams.get_team(conn, payload.team_id)
        effective_process = (
            payload.process
            or (team_defaults["default_process"] if team_defaults else None)
            or "sequential"
        )
        effective_manager_agent_id = payload.manager_agent_id or (
            team_defaults["default_manager_agent_id"] if team_defaults else None
        )
        job_queue.enqueue(
            conn, "deliverable.team_crew",
            job["job_by_agent_id"],
            task_id,
            payload.team_id,
            user["id"],
            effective_process,
            payload.provider,
            payload.model,
            effective_manager_agent_id,
            payload.content_type,
            memory=payload.memory,
            planning=payload.planning,
            manager_provider=payload.manager_provider,
            manager_model=payload.manager_model,
            background_tasks=background_tasks,
        )
        return {"job_ids": list(job["job_by_agent_id"].values()), "status": "running"}

    @app.post("/api/tasks/{task_id}/execute-adhoc-crew", status_code=202)
    def trigger_adhoc_crew_execution(
        task_id: int,
        payload: AdhocCrewExecuteRequest,
        background_tasks: BackgroundTasks,
        user: sqlite3.Row = Depends(get_current_user),
    ):
        """사용자 요청(2026-10-20, "Crew 빌더... 업무에 바로 실행") —
        팀 사전 등록·배정·승인 없이, 이 Task의 참가자가 Agent를 즉석으로
        골라 바로 CrewAI Crew로 실행하고 결과를 이 Task의 deliverable+
        결재 체인에 연결한다(`execute-team-crew`와 같은 비동기 패턴,
        `deliverable_execution.start_adhoc_crew_execution()` 참고)."""
        if user["role"] not in ("admin", "manager") and (
            payload.provider
            or payload.model
            or payload.planning
            or payload.manager_provider
            or payload.manager_model
        ):
            raise HTTPException(
                status_code=400,
                detail="팀원은 provider/model/매니저 LLM/planning을 직접 선택할 수 없습니다",
            )
        if len(payload.agent_ids) != len(payload.task_descriptions):
            raise HTTPException(
                status_code=400,
                detail="agent_ids와 task_descriptions의 개수가 같아야 합니다",
            )
        # 사용자 요청(2026-10-20, "독립 작업 병렬 실행") — 이 검증은
        # `crew_runtime.run_crew()` 안에서도 하지만, 거기서 걸리면
        # BackgroundTasks 안에서 조용히 'failed' job으로만 남는다(길이
        # 불일치 검증을 여기서 미리 막는 것과 같은 이유 — 사용자가 즉시
        # 알 수 있게 요청 시점에 400으로 막는다).
        if payload.parallel_agent_ids and payload.process != "sequential":
            raise HTTPException(
                status_code=400,
                detail="병렬 실행(parallel_agent_ids)은 process='sequential'에서만 지정할 수 있습니다",
            )
        # 사용자 요청(2026-11-04, "Agent 자가비평" 설계) — 위 parallel_
        # agent_ids 검증과 같은 이유로 BackgroundTasks 안에서 조용히
        # 'failed'로만 남기지 않고 요청 시점에 400으로 막는다. self_review
        # 자체는 provider/model 같은 비용 선택권이 없는 단순 토글이라
        # 위 supervisor 전용 필드 체크에는 포함하지 않는다 — member도
        # 설정할 수 있어야 한다.
        if payload.self_review and (
            payload.process != "sequential" or payload.parallel_agent_ids
        ):
            raise HTTPException(
                status_code=400,
                detail="자기 검토(self_review)는 process='sequential'이고 parallel_agent_ids가 비어 있을 때만 사용할 수 있습니다",
            )
        from hair_platform import brief_flow

        # 적은 지시에 업무 요청 원문·앞선 결과·고칠 점을 붙인다(2026-12-11) — 적은 글만 받아 무엇에 대한 일인지 몰랐다
        shared = "\n\n".join(brief_flow.work_request(conn, task_id)) + brief_flow.redo_draft(conn, task_id)
        descriptions = [f"{d}\n\n{shared}" if shared else d for d in payload.task_descriptions]
        try:
            job = deliverable_execution.start_adhoc_crew_execution(
                conn,
                task_id,
                user["id"],
                payload.agent_ids,
                manager_agent_id=payload.manager_agent_id,
                allow_supervisor_override=user["role"] in ("admin", "manager"),
            )
        except PermissionError:
            raise HTTPException(
                status_code=403,
                detail="이 업무의 협업 워크스페이스에 접근할 권한이 없습니다",
            ) from None
        except LookupError as exc:
            if str(exc) == "agent_already_running":
                raise HTTPException(
                    status_code=409,
                    detail="이미 실행 중인 작업이 있습니다 — 완료를 기다려 주세요",
                ) from None
            raise HTTPException(status_code=409, detail=str(exc)) from None
        except ValueError as exc:
            detail = {
                "no_agents_selected": "참여할 에이전트를 1명 이상 선택하세요",
                "some_agents_not_active": "선택한 에이전트 중 온보딩(active) 상태가 아닌 에이전트가 있습니다",
                "manager_agent_not_in_agent_ids": "매니저로 지정한 에이전트가 참여 에이전트 목록에 없습니다",
            }.get(str(exc), str(exc))
            raise HTTPException(status_code=400, detail=detail) from None
        job_queue.enqueue(
            conn, "deliverable.adhoc_crew",
            job["job_by_agent_id"],
            task_id,
            user["id"],
            payload.agent_ids,
            descriptions,
            payload.process,
            payload.provider,
            payload.model,
            payload.manager_agent_id,
            payload.content_type,
            memory=payload.memory,
            planning=payload.planning,
            manager_provider=payload.manager_provider,
            manager_model=payload.manager_model,
            parallel_agent_ids=payload.parallel_agent_ids,
            self_review=payload.self_review,
            background_tasks=background_tasks,
        )
        return {"job_ids": list(job["job_by_agent_id"].values()), "status": "running"}

    @app.get("/api/tasks/{task_id}/suggested-agents")
    def suggest_agents_for_task_endpoint(
        task_id: int, limit: int = 5, user: sqlite3.Row = Depends(get_current_user)
    ):
        """사용자 요청(2026-10-20, "Crew 구성 추천/자동 채움" — Crew
        빌더 로드맵 5단계) — "업무에 바로 실행" 모드가 Task 선택 시
        호출해 Agent 선택 행을 자동으로 채운다. 읽기 전용·비용 없음이라
        `execute-adhoc-crew`와 같은 기준(이 Task의 참가자 또는 admin/
        manager)으로 넓게 허용한다."""
        task = conn.execute("SELECT id FROM tasks WHERE id = ?", (task_id,)).fetchone()
        if task is None:
            raise HTTPException(status_code=404, detail="할 일을 찾을 수 없습니다")
        if user["role"] not in ("admin", "manager") and (
            deliverables.task_participant_relationship(conn, task_id, user["id"])
            is None
        ):
            raise HTTPException(
                status_code=403,
                detail="이 업무의 협업 워크스페이스에 접근할 권한이 없습니다",
            )
        return pool_registry.suggest_agents_for_task(conn, task_id, limit=limit)

    @app.get("/api/tasks/{task_id}/agent-execution-jobs")
    def list_task_agent_execution_jobs(
        task_id: int, user: sqlite3.Row = Depends(get_current_user)
    ):
        """Phase 4 — Web UI가 폴링해 "생성 중…"/실패 상태를 협업
        워크스페이스 타임라인에 얹는다. 접근 권한은 결과물 타임라인
        조회와 동일하다."""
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
        return deliverable_execution.list_execution_jobs(conn, task_id)

    @app.post("/api/tasks/{task_id}/execute-pipeline", status_code=202)
    def trigger_pipeline_execution(
        task_id: int,
        payload: PipelineExecuteRequest,
        background_tasks: BackgroundTasks,
        user: sqlite3.Row = Depends(get_current_user),
    ):
        """사용자 요청(2026-10-18, "BMAD-METHOD와 하네스 방법론을 참조해...
        개발 Agent 팀을 구성... 각 단계별 단독 또는 복수의 에이전트가
        순차/병행 처리") — 할 일 하나에 단계형 파이프라인을 실행한다.
        `execute-team-crew`와 같은 비동기 2단계 패턴(동기로 run 행만
        만들고, 실제 단계 실행은 BackgroundTasks)."""
        task = conn.execute("SELECT id FROM tasks WHERE id = ?", (task_id,)).fetchone()
        if task is None:
            raise HTTPException(status_code=404, detail="할 일을 찾을 수 없습니다")
        if not deliverables.can_run_pipeline(conn, task_id, user):
            raise HTTPException(
                status_code=403,
                detail="이 업무의 협업 워크스페이스에 접근할 권한이 없습니다",
            )
        # 실행 엔진은 LangGraph 하나(2026-12-01).
        try:
            run_limits.check(conn, user["id"])  # 구성원의 실행 한도(2026-12-10)
            waiting = pipeline_approval_request(conn, task_id, payload.pipeline_template_id, user["id"])
            if waiting is not None:
                return waiting
            run_id = pipeline_runtime.start_pipeline_run(
                conn, user["id"], payload.pipeline_template_id, task_id
            )
        except (LookupError, run_limits.RunLimitReached) as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from None
        except ValueError as exc:
            detail = {
                "pipeline_template_not_found": "파이프라인 템플릿을 찾을 수 없습니다",
                "pipeline_template_inactive": "비활성화된 파이프라인 템플릿입니다",
                "task_not_found": "할 일을 찾을 수 없습니다",
                "pipeline_template_has_no_stages": "단계가 없는 파이프라인 템플릿입니다",
            }.get(str(exc), str(exc))
            raise HTTPException(status_code=400, detail=detail) from None
        job_queue.enqueue(conn, "pipeline.graph", run_id, user["id"], background_tasks=background_tasks)
        return {"run_id": run_id, "status": "running"}

    @app.get("/api/tasks/{task_id}/pipeline-runs")
    def list_task_pipeline_runs(
        task_id: int, user: sqlite3.Row = Depends(get_current_user)
    ):
        """파이프라인 진행상황 카드가 폴링한다 — 권한은 위 Agent 실행 잡
        목록 조회와 동일하다."""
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
        return pipeline_runtime.list_pipeline_runs_for_task(conn, task_id)

    # 사람 작업 단계(2026-11-29, AI Native 프로세스 혁신 Phase B — `human_steps`)
    @app.get("/api/human-steps/{step_id}")
    def get_human_step(step_id: int, user: sqlite3.Row = Depends(get_current_user)):
        from hair_platform import human_steps

        try:
            t = human_steps.task_view(conn, step_id)
        except LookupError as exc:
            raise HTTPException(status_code=404, detail="사람 작업을 찾을 수 없습니다") from exc
        if not human_steps.can_complete(user, t):
            raise HTTPException(status_code=403, detail="맡은 사람이나 admin·manager만 볼 수 있습니다")
        return {**t, "files": human_steps.list_files(conn, step_id)}

    # 결과가 쓸 만했나(2026-11-30, `run_outcomes`) — 실행을 시작한 사람·업무를 요청한 사람만, 끝난 실행에
    @app.post("/api/pipeline-runs/{run_id}/feedback")
    def post_run_feedback(run_id: int, payload: dict = Body(...), user: sqlite3.Row = Depends(get_current_user)):
        from hair_platform import run_outcomes

        try:
            return run_outcomes.set_feedback(conn, user["id"], run_id, str(payload.get("verdict") or ""), payload.get("reason"))
        except LookupError as exc:
            raise HTTPException(status_code=404, detail="실행을 찾을 수 없습니다") from exc
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail="이 실행을 맡긴 사람만 답할 수 있습니다") from exc
        except ValueError as exc:
            detail = {"run_not_completed": "끝난 실행에만 답할 수 있습니다", "invalid_verdict": "그대로 씀·고쳐 씀·못 씀 중 하나입니다"}
            raise HTTPException(status_code=400, detail=detail.get(str(exc), str(exc))) from exc

    # 아낀 시간 재배치(2.9, 2026-12-15, 백서 Ch13) — 선택 입력, 강제하지 않음. 권한은 결과 평가와 같다.
    @app.post("/api/pipeline-runs/{run_id}/time-reallocation")
    def post_time_reallocation(run_id: int, payload: dict = Body(...), user: sqlite3.Row = Depends(get_current_user)):
        from hair_platform import run_outcomes

        try:
            return run_outcomes.set_time_reallocation(conn, user["id"], run_id, str(payload.get("note") or ""))
        except LookupError as exc:
            raise HTTPException(status_code=404, detail="실행을 찾을 수 없습니다") from exc
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail="이 실행을 맡긴 사람만 적을 수 있습니다") from exc

    # 다른 사람에게 맡기기(2026-11-29, 기한 지남·넘김) — 맡은 사람 본인·admin·manager
    @app.post("/api/human-steps/{step_id}/reassign")
    def reassign_human_step(step_id: int, payload: dict = Body(...), user: sqlite3.Row = Depends(get_current_user)):
        from hair_platform import human_steps

        try:
            t = human_steps.task_view(conn, step_id)
        except LookupError as exc:
            raise HTTPException(status_code=404, detail="사람 작업을 찾을 수 없습니다") from exc
        if not human_steps.can_reassign(user, t):
            raise HTTPException(status_code=403, detail="맡은 사람이나 admin·manager만 다른 사람에게 맡길 수 있습니다")
        new_user = payload.get("user_id")
        if not isinstance(new_user, int) or isinstance(new_user, bool):
            raise HTTPException(status_code=400, detail="user_id가 필요합니다")
        try:
            return human_steps.reassign(conn, user["id"], step_id, new_user)
        except ValueError as exc:
            detail = {"human_step_not_pending": "이미 끝났거나 더 기다리지 않는 작업입니다",
                      "invalid_human_assignee": "맡길 수 없는 계정입니다(쓰는 중인 계정, 열람 전용 제외)",
                      "same_assignee": "지금 맡은 사람과 같습니다"}.get(str(exc), str(exc))
            raise HTTPException(status_code=409 if str(exc) == "human_step_not_pending" else 400, detail=detail) from exc

    # 첨부 파일(2026-11-29, 진행 점검 다음 개선 3) — 끝내기 전에 올리고, 끝낸 뒤에는 내려받기만
    _FILE_ERRORS = {"human_step_not_pending": (409, "이미 끝났거나 더 기다리지 않는 작업입니다"),
                    "unsupported_file_type": (400, "올릴 수 있는 형식: 문서(PDF·Word·Excel·PowerPoint·CSV·텍스트·HTML)와 사진(PNG·JPG·GIF·WebP)"),
                    "empty_file": (400, "빈 파일입니다"), "file_too_large": (400, "파일이 너무 큽니다(최대 10MB)"),
                    "too_many_files": (400, "한 작업에 파일은 5개까지 올릴 수 있습니다")}

    @app.post("/api/human-steps/{step_id}/files", status_code=201)
    async def upload_human_step_file(step_id: int, file: UploadFile, user: sqlite3.Row = Depends(get_current_user)):
        from hair_platform import human_steps

        try:
            t = human_steps.task_view(conn, step_id)
        except LookupError as exc:
            raise HTTPException(status_code=404, detail="사람 작업을 찾을 수 없습니다") from exc
        if not human_steps.can_complete(user, t):
            raise HTTPException(status_code=403, detail="맡은 사람이나 admin·manager만 파일을 올릴 수 있습니다")
        data = await file.read(human_steps.MAX_FILE_BYTES + 1)
        try:
            return human_steps.add_file(conn, user["id"], step_id, file.filename or "", data)
        except ValueError as exc:
            code, detail = _FILE_ERRORS.get(str(exc), (400, str(exc)))
            raise HTTPException(status_code=code, detail=detail) from exc

    @app.get("/api/human-step-files/{file_id}")
    def download_human_step_file(file_id: int, user: sqlite3.Row = Depends(get_current_user)):
        import urllib.parse

        from fastapi import Response

        from hair_platform import human_steps

        try:
            f = human_steps.get_file(conn, file_id)
        except LookupError as exc:
            raise HTTPException(status_code=404, detail="파일을 찾을 수 없습니다") from exc
        if not human_steps.can_view_file(conn, user, f):
            raise HTTPException(status_code=403, detail="이 파일을 볼 수 없습니다")
        # 늘 내려받기로(브라우저에서 바로 열지 않음) — 올린 HTML·SVG가 이 사이트 안에서 실행되지 않게
        return Response(content=f["data"], media_type=f["content_type"], headers={
            "Content-Disposition": "attachment; filename=\"file\"; filename*=UTF-8''" + urllib.parse.quote(f["filename"]),
            "X-Content-Type-Options": "nosniff"})

    @app.delete("/api/human-step-files/{file_id}")
    def delete_human_step_file(file_id: int, user: sqlite3.Row = Depends(get_current_user)):
        from hair_platform import human_steps

        try:
            f = human_steps.get_file(conn, file_id)
        except LookupError as exc:
            raise HTTPException(status_code=404, detail="파일을 찾을 수 없습니다") from exc
        if not (user["role"] in ("admin", "manager") or f["uploaded_by"] == user["id"]):
            raise HTTPException(status_code=403, detail="올린 사람이나 admin·manager만 지울 수 있습니다")
        try:
            human_steps.delete_file(conn, user["id"], file_id)
        except ValueError as exc:
            raise HTTPException(status_code=409, detail="끝낸 작업의 파일은 지울 수 없습니다(결과물의 근거)") from exc
        return {"deleted": True}

    @app.post("/api/human-steps/{step_id}/complete")
    def complete_human_step(step_id: int, background_tasks: BackgroundTasks, payload: dict = Body(...),
                            user: sqlite3.Row = Depends(get_current_user)):
        """결과를 적어 끝내고 다음 단계로 잇는다 — 맡은 사람 또는 admin·manager. 기존 엔진은 다음 단계 작업을, LangGraph는 멈춘
        그래프를 재개한다."""
        from hair_platform import human_steps

        try:
            t = human_steps.task_view(conn, step_id)
        except LookupError as exc:
            raise HTTPException(status_code=404, detail="사람 작업을 찾을 수 없습니다") from exc
        if not human_steps.can_complete(user, t):
            raise HTTPException(status_code=403, detail="이 작업을 맡은 사람이나 admin·manager만 완료할 수 있습니다")
        try:
            values = payload.get("values") or {}
            if not isinstance(values, dict):
                raise HTTPException(status_code=400, detail="values는 {칸: 값} 형태입니다")
            done = human_steps.complete(conn, user["id"], step_id, str(payload.get("output") or ""), values)
        except human_steps.FormError as exc:  # 입력 칸(2026-11-30) — 칸별 이유를 돌려준다
            raise HTTPException(status_code=400, detail={"message": "입력한 값을 확인하세요", "fields": exc.errors}) from exc
        except ValueError as exc:
            detail = {"empty_output": "결과를 적어 주세요", "human_step_not_pending": "이미 끝났거나 실행이 멈춰 있지 않은 작업입니다"}
            raise HTTPException(status_code=409 if str(exc) != "empty_output" else 400, detail=detail.get(str(exc), str(exc))) from exc
        if done["engine"] == "graph":
            job_queue.enqueue(conn, "conversation.resume_graph_from_approval", done["pipeline_run_id"],
                              {"decision": "human_done", "human_step_id": step_id}, background_tasks=background_tasks)
        else:
            human_steps.continue_legacy(conn, done)
            row = conn.execute("SELECT status FROM pipeline_runs WHERE id = ?", (done["pipeline_run_id"],)).fetchone()
            if row and row["status"] == "running":
                job_queue.enqueue(conn, "pipeline.stage", done["pipeline_run_id"], done["actor_id"], background_tasks=background_tasks)
        return {"id": step_id, "status": "done", "run_id": done["pipeline_run_id"]}

    @app.get("/api/pipeline-runs/{run_id}/tool-calls")
    def list_pipeline_run_tool_calls(run_id: int, user: sqlite3.Row = Depends(get_current_user)):
        """이 실행에서 Agent가 실제로 부른 도구(2026-11-26, 개선 계획 1-1 — `tool_audit`). 권한은 진행상황 카드와 같다."""
        from hair_platform import tool_audit

        run = conn.execute("SELECT task_id FROM pipeline_runs WHERE id = ?", (run_id,)).fetchone()
        if run is None:
            raise HTTPException(status_code=404, detail="파이프라인 실행을 찾을 수 없습니다")
        if user["role"] not in ("admin", "manager") and (
            deliverables.task_view_relationship(conn, run["task_id"], user["id"]) is None
        ):
            raise HTTPException(status_code=403, detail="이 업무의 협업 워크스페이스에 접근할 권한이 없습니다")
        return tool_audit.for_run(conn, run_id)

    @app.get("/api/pipeline-runs/{run_id}/trace")
    def pipeline_run_trace(run_id: int, user: sqlite3.Row = Depends(get_current_user)):
        """실행 추적(2026-11-29, AI Agent 관점 Phase B) — 이 실행의 모델·도구 호출을 시간 순으로(단계·시도·걸린 시간·토큰).
        권한은 진행상황 카드와 같다(admin·manager, 또는 그 할 일의 참가자)."""
        from hair_platform import llm_usage

        run = conn.execute("SELECT task_id FROM pipeline_runs WHERE id = ?", (run_id,)).fetchone()
        if run is None:
            raise HTTPException(status_code=404, detail="파이프라인 실행을 찾을 수 없습니다")
        if user["role"] not in ("admin", "manager") and (
            deliverables.task_view_relationship(conn, run["task_id"], user["id"]) is None
        ):
            raise HTTPException(status_code=403, detail="이 업무의 협업 워크스페이스에 접근할 권한이 없습니다")
        return llm_usage.run_trace(conn, run_id)

    @app.post("/api/pipeline-runs/{run_id}/resume")
    def resume_pipeline_run_endpoint(
        run_id: int,
        background_tasks: BackgroundTasks,
        user: sqlite3.Row = Depends(get_current_user),
    ):
        """서버 재시작으로 중단된 실행 이어서 실행(2026-11-25, P1-6) — AI를 다시 부르므로 파이프라인 실행과 같은
        권한(`can_run_pipeline`, 2026-12-10 — 시작한 구성원이 이어 갈 수는 없었다). 끝난 단계는 다시 하지 않는다(기본 엔진: 진행 중이던 단계부터, 그래프: 마지막 체크포인트부터)."""
        run = _run_for_restart(run_id, user)
        try:
            engine = pipeline_runtime.resume_interrupted_run(conn, user["id"], run_id)
        except ValueError as exc:
            status = 404 if "찾을 수 없습니다" in str(exc) else 409
            raise HTTPException(status_code=status, detail=str(exc)) from exc
        # 진행 중이던 단계부터 DB 기록으로 잇는다(2026-12-01 — 체크포인트가 지워진 실행도 이어지게).
        job_queue.enqueue(conn, "pipeline.stage", run_id, user["id"], background_tasks=background_tasks)
        _record_resume_wait(run, user)
        return {"run_id": run_id, "status": "running", "engine": engine}

    def _record_resume_wait(run, user) -> None:
        """실패(중단)부터 "이어서 실행"까지 걸린 시간(2026-12-18, 개선 효과 기록) — 합계만. 기록 실패는 실행과 무관."""
        from hair_platform import ux_metrics

        since = run["interrupted_at"] or run["finished_at"]
        hours = ux_metrics._hours(since, conn.execute("SELECT datetime('now')").fetchone()[0])
        if hours is None:
            return
        try:
            ux_metrics.record_event(conn, "resume_after_failure", "interrupted" if run["interrupted_at"] else "failed", user["role"], hours)
        except sqlite3.Error:
            pass

    def _run_for_restart(run_id: int, user):
        run = conn.execute("SELECT * FROM pipeline_runs WHERE id = ?", (run_id,)).fetchone()
        if run is None:
            raise HTTPException(status_code=404, detail="파이프라인 실행을 찾을 수 없습니다")
        # 권한은 파이프라인 실행과 같다(AI를 다시 부른다) — 이 할 일의 참가자 또는 admin·manager.
        if not deliverables.can_run_pipeline(conn, run["task_id"], user):
            raise HTTPException(status_code=403, detail="이 업무의 협업 워크스페이스에 접근할 권한이 없습니다")
        return run

    @app.get("/api/pipeline-runs/{run_id}/return-options")
    def pipeline_run_return_options(run_id: int, user: sqlite3.Row = Depends(get_current_user)):
        """단계를 골라 다시 진행할 수 있는 단계(2026-12-06) — 실패·중단·완료된 실행만."""
        run = _run_for_restart(run_id, user)
        allowed = run["status"] in pipeline_runtime.RESTARTABLE_STATUSES
        return {"allowed": allowed, "status": run["status"], "current_stage_seq": run["current_stage_seq"],
                "stages": pipeline_runtime.returnable_stages(conn, run) if allowed else []}

    @app.get("/api/pipeline-runs/{run_id}/stage-output")
    def pipeline_run_stage_output(run_id: int, stage_id: int, user: sqlite3.Row = Depends(get_current_user)):
        """단계 골라 다시 진행 — 고른 단계의 지금 결과물(2026-12-26, "직접 고쳐 쓰기"가 미리 채워 보여줄 글)."""
        run = _run_for_restart(run_id, user)
        try:
            target = pipeline_runtime.return_target(conn, run, stage_id)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        content = pipeline_runtime.stage_output_for_return(conn, run_id, stage_id)
        return {"stage_id": target["id"], "stage": target["name"], "content": content or ""}

    @app.post("/api/pipeline-runs/{run_id}/restart-from-stage", status_code=202)
    def restart_pipeline_run_from_stage(
        run_id: int,
        payload: dict,
        background_tasks: BackgroundTasks,
        user: sqlite3.Row = Depends(get_current_user),
    ):
        """고른 단계부터 다시 진행(2026-12-06, 사용자 보고 "반려 후 이전 특정 단계로 가 수정 후 다시 진행하는 기능 부재") —
        실패(반려 한도 소진 등)·중단·완료된 실행. 고른 단계는 사유와 직전 결과를 받아 고쳐 쓰고, 그 뒤 단계는 다시 돈다.
        `content`를 함께 주면(2026-12-26, 사용자 요청 "몇 단계 전으로 가서 직접 수정하는 기능도 추가") AI가 다시 쓰지
        않고, 고른 단계의 결과물을 그 글로 바로 바꾼 뒤 그 다음 단계부터 잇는다."""
        _run_for_restart(run_id, user)
        try:
            stage_id = int(payload.get("stage_id") or "")
        except (TypeError, ValueError):
            raise HTTPException(status_code=400, detail="다시 시작할 단계를 고르세요") from None
        reason = str(payload.get("reason") or "")[:2000]
        content = payload.get("content")
        if content is not None and not str(content).strip():
            raise HTTPException(status_code=400, detail="빈 내용으로 바꿀 수 없습니다")
        try:
            if content is not None:
                result = pipeline_runtime.restart_from_stage_with_edit(
                    conn, user["id"], run_id, stage_id, str(content), reason
                )
            else:
                result = pipeline_runtime.restart_from_stage(conn, user["id"], run_id, stage_id, reason)
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            detail = {"empty": "빈 내용으로 바꿀 수 없습니다", "too_long": "내용이 너무 깁니다"}.get(str(exc), str(exc))
            status = 400 if str(exc) in ("empty", "too_long") else 409
            raise HTTPException(status_code=status, detail=detail) from exc
        if result.get("status") != "completed":
            job_queue.enqueue(conn, "pipeline.stage", run_id, user["id"], background_tasks=background_tasks)
        return result

    @app.post("/api/pipeline-runs/{run_id}/cancel")
    def cancel_pipeline_run_endpoint(
        run_id: int, user: sqlite3.Row = Depends(get_current_user)
    ):
        """사용자 요청(2026-11-17, "Human Agency Scale... 코파일럿...
        실행 중단 요청" → "구현 시작") — 권한은 위 파이프라인 실행
        이력 조회와 동일(참가자 또는 admin/manager)."""
        run = conn.execute(
            "SELECT task_id FROM pipeline_runs WHERE id = ?", (run_id,)
        ).fetchone()
        if run is None:
            raise HTTPException(status_code=404, detail="실행을 찾을 수 없습니다")
        if not deliverables.can_run_pipeline(conn, run["task_id"], user):
            raise HTTPException(
                status_code=403,
                detail="이 업무의 협업 워크스페이스에 접근할 권한이 없습니다",
            )
        try:
            return pipeline_runtime.request_pipeline_run_cancel(
                conn, user["id"], run_id
            )
        except ValueError as exc:
            if str(exc) == "pipeline_run_already_finished":
                raise HTTPException(
                    status_code=409, detail="이미 끝난 실행입니다"
                ) from exc
            raise HTTPException(status_code=404, detail="실행을 찾을 수 없습니다") from exc

    @app.get("/api/tasks/{task_id}/crew-runs")
    def list_task_crew_runs(
        task_id: int, user: sqlite3.Row = Depends(get_current_user)
    ):
        """사용자 요청(2026-10-20, "Crew 빌더... 실행 이력 + 진행
        가시성") — 이 Task의 팀/즉석 Crew 실행 이력(진행 중인 것
        포함 — `progress` 필드로 "N명 중 M명 완료"를 보여줄 수 있다).
        권한은 위 파이프라인 실행 이력 조회와 동일하다."""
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
        return crew_history.list_runs_for_task(conn, task_id)

    # ── 작업 목록·중단(2026-12-06, 사용자 요청 "어떤 작업이 진행 중인지(큐에 남아 있는지) 알 수 없다 — 작업 목록·중단") ──
    # 작업 큐의 아직 끝나지 않은 작업 + 지금 모델 호출(생성 중·기다림, `work`) + 모델을 바로 부르는 화면 요청.
    # admin·manager는 모두, 그 밖의 사람은 자기가 시작한 것만 본다·멈춘다.
    def _work_names() -> dict[int, str]:
        return {r["id"]: r["username"] for r in conn.execute("SELECT id, username FROM users")}

    def _job_progress(kind: str, args: list) -> tuple[str | None, int | None]:
        table = job_queue._ROW_TABLE.get(kind)  # noqa: SLF001 — 작업 종류 → 진행 기록 표(같은 모듈의 표를 그대로 쓴다)
        first = args[0] if args else None
        if isinstance(first, dict):  # 팀 실행: {agent_id: job_id}
            first = next(iter(first.values()), None)
        if not table or not isinstance(first, int):
            return None, None
        cols = {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}  # noqa: S608 — 고정 표 이름
        if "progress" not in cols:
            return None, (first if table == "pipeline_runs" else None)
        row = conn.execute(f"SELECT progress FROM {table} WHERE id = ?", (first,)).fetchone()  # noqa: S608
        return (row["progress"] if row else None), (first if table == "pipeline_runs" else None)

    def _job_names(kind: str, args: list, run_id: int | None) -> dict:
        """이 작업이 어떤 업무인지(2026-12-10, `work_titles`) — 제목·업무 요청/할 일/실행 번호·단계."""
        if run_id is not None:
            return work_titles.for_run(conn, run_id)
        table = job_queue._ROW_TABLE.get(kind)  # noqa: SLF001
        first = args[0] if args else None
        if isinstance(first, dict):
            first = next(iter(first.values()), None)
        if kind == "agent.test_run" and isinstance(first, int):
            # 사용자 보고(2026-12-23, "모든 에이전트가 '에이전트 테스트 #'으로 표시되어 어떤 에이전트인지 알지 못함")
            # — `agent_test_runs`는 `_ROW_TABLE`에 없다(진행 기록·고아 작업 정리 대상이 아님, `protected_ids` 영향 피함).
            row = conn.execute("SELECT a.name, a.role_name FROM agent_test_runs r JOIN agent_pool a ON a.id = r.agent_id "
                               "WHERE r.id = ?", (first,)).fetchone()
            return {"title": row["name"] or row["role_name"]} if row else {}
        if kind == "pipeline.examples" and isinstance(first, int):
            # 같은 보고 — "예시 업무로 품질 비교"도 어느 파이프라인인지 안 보였다.
            row = conn.execute("SELECT t.name FROM pipeline_example_batches b JOIN pipeline_templates t ON t.id = b.template_id "
                               "WHERE b.id = ?", (first,)).fetchone()
            return {"title": row["name"]} if row else {}
        if not isinstance(first, int):
            return {}
        if table == "agent_execution_jobs":
            row = conn.execute("SELECT task_id FROM agent_execution_jobs WHERE id = ?", (first,)).fetchone()
            return work_titles.for_task(conn, row["task_id"]) if row else {}
        if table == "conversation_jobs":
            row = conn.execute("SELECT c.id, c.title FROM conversation_jobs j JOIN conversations c ON c.id = j.conversation_id "
                               "WHERE j.id = ?", (first,)).fetchone()
            return {"conversation_id": row["id"], "title": work_titles.short(row["title"])} if row else {}
        return {}

    def _may_see(user, owner_id) -> bool:
        return user["role"] in ("admin", "manager") or (owner_id is not None and owner_id == user["id"])

    @app.get("/api/work")
    def list_work(user: sqlite3.Row = Depends(get_current_user)):
        names = _work_names()
        jobs = []
        for r in conn.execute("SELECT * FROM background_jobs WHERE status IN ('queued', 'running') ORDER BY id"):
            owner = r["requested_by"] if "requested_by" in r.keys() else None
            if not _may_see(user, owner):
                continue
            args = json.loads(r["args"] or "[]")
            progress_text, run_id = _job_progress(r["kind"], args)
            jobs.append({"id": r["id"], "kind": r["kind"], "label": job_queue.job_label(r["kind"], args),
                         "status": r["status"], "created_at": r["created_at"], "started_at": r["started_at"],
                         "requested_by": names.get(owner) if owner else None, "progress": progress_text,
                         **({} if "conversation_id" in (names_of := _job_names(r["kind"], args, run_id)) and owner != user["id"]
                            else names_of),  # 대화 제목은 본인에게만(남의 대화 내용이 드러나지 않게)
                         "pipeline_run_id": run_id, "cancel_requested": work.job_cancel_requested(r["id"])})
        calls = []
        for c in work.calls():
            owner = c["user_id"]
            if owner is None and c["job_id"] is not None:
                row = conn.execute("SELECT requested_by FROM background_jobs WHERE id = ?", (c["job_id"],)).fetchone()
                owner = row["requested_by"] if row else None
            if not _may_see(user, owner):
                continue
            calls.append({**c, "user": names.get(owner) if owner else None, "user_id": owner})
        requests = [{**r, "user": names.get(r["user_id"])} for r in work.active_requests(conn) if _may_see(user, r["user_id"])]
        # 결재를 기다리며 멈춘 파이프라인(2026-12-10) — 작업 큐에는 없어 여기서 빠졌다. 어디서 멈췄는지·중단하는 곳을 찾을 수
        # 없었다(작업 수에는 세지 않는다).
        waiting = [{**work_titles.for_run(conn, r["id"]), "requested_by": names.get(r["actor_id"]), "since": r["progress_at"]}
                   for r in conn.execute("SELECT id, actor_id, progress_at FROM pipeline_runs WHERE status = 'paused_for_approval' "
                                         "ORDER BY id DESC LIMIT 20") if _may_see(user, r["actor_id"])]
        return {"jobs": jobs, "model_calls": calls, "requests": requests, "waiting_approval": waiting,
                "summary": {"jobs": len(jobs), "running_calls": sum(1 for c in calls if c["state"] == "running"),
                            "waiting_calls": sum(1 for c in calls if c["state"] == "waiting")}}

    @app.get("/api/work/failures")
    def get_work_failures(
        hours: int = 24,
        user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER)),
    ):
        """최근 N시간 작업 실패율(2026-12-27, 관제 개선 — `job_queue.failure_report`). 다른 구성원의
        작업·오류 메시지가 섞여 나오므로 admin·manager만(위 `/api/work`의 본인 작업 필터와 다르다)."""
        return job_queue.failure_report(conn, hours)

    @app.post("/api/work/jobs/{job_id}/cancel")
    def cancel_work_job(job_id: int, user: sqlite3.Row = Depends(get_current_user)):
        r = conn.execute("SELECT * FROM background_jobs WHERE id = ?", (job_id,)).fetchone()
        if r is None:
            raise HTTPException(status_code=404, detail="작업을 찾을 수 없습니다")
        owner = r["requested_by"] if "requested_by" in r.keys() else None
        if not _may_see(user, owner):
            raise HTTPException(status_code=403, detail="이 작업을 멈출 권한이 없습니다(시작한 사람과 admin·manager만)")
        if r["status"] not in ("queued", "running"):
            raise HTTPException(status_code=409, detail="이미 끝난 작업입니다")
        args = json.loads(r["args"] or "[]")
        _progress, run_id = _job_progress(r["kind"], args)
        if run_id is not None:  # 파이프라인 — 기존 "실행 중단 요청"(진행 중인 단계가 끝나면 멈춤)
            try:
                pipeline_runtime.request_pipeline_run_cancel(conn, user["id"], run_id)
            except ValueError:
                pass  # 이미 끝난 실행
        if r["status"] == "queued" and job_queue.cancel_queued(conn, job_id):
            audit.record(conn, user["id"], "work_job_cancelled", "background_job", job_id, None,
                         {"kind": r["kind"], "was": "queued"})
            conn.commit()
            return {"id": job_id, "status": "cancelled", "message": "시작하기 전에 뺐습니다."}
        work.cancel_job(job_id)
        llm_gate.wake_all()
        audit.record(conn, user["id"], "work_job_cancelled", "background_job", job_id, None,
                     {"kind": r["kind"], "was": "running"})
        conn.commit()
        return {"id": job_id, "status": "cancel_requested",
                "message": "중단을 요청했습니다 — 모델을 기다리던 호출은 바로, 생성 중인 응답은 끝난 뒤 멈춥니다."}

    @app.post("/api/work/calls/{call_id}/cancel")
    def cancel_work_call(call_id: int, user: sqlite3.Row = Depends(get_current_user)):
        call = next((c for c in work.calls() if c["id"] == call_id), None)
        if call is None:
            raise HTTPException(status_code=404, detail="이미 끝난 모델 호출입니다")
        owner = call["user_id"]
        if owner is None and call["job_id"] is not None:
            row = conn.execute("SELECT requested_by FROM background_jobs WHERE id = ?", (call["job_id"],)).fetchone()
            owner = row["requested_by"] if row else None
        if not _may_see(user, owner):
            raise HTTPException(status_code=403, detail="이 모델 호출을 멈출 권한이 없습니다(시작한 사람과 admin·manager만)")
        done = work.cancel_call(call_id)
        llm_gate.wake_all()
        audit.record(conn, user["id"], "work_call_cancelled", "model_call", call_id, None,
                     {"label": call["label"], "model": call["model"], "was": call["state"]})
        conn.commit()
        return {"id": call_id, "state": (done or {}).get("state"),
                "message": "기다리던 호출을 뺐습니다." if call["state"] == "waiting"
                else "중단을 요청했습니다 — 지금 생성 중인 응답이 끝나면 그 작업이 멈춥니다."}

    @app.get("/api/tasks/{task_id}/execution-permission")
    def get_execution_permission(
        task_id: int, user: sqlite3.Row = Depends(get_current_user)
    ):
        """사용자가 스크린샷으로 보고한 갭(2026-09-29, "이 업무의 협업
        워크스페이스에 접근할 권한이 없습니다") 보완 — 웹 UI가 "이 업무의
        AI 에이전트 실행" 버튼을 실제로 보여주기 전에 먼저 확인한다."""
        try:
            return deliverable_execution.execution_eligibility(
                conn, task_id, user["id"], user["role"] in ("admin", "manager")
            )
        except ValueError:
            raise HTTPException(
                status_code=404, detail="할 일을 찾을 수 없습니다"
            ) from None

    @app.post("/api/jobs/{job_id}/items/{item_id}/retry")
    def retry_job_item(
        job_id: int,
        item_id: int,
        use_llm: bool = False,
        provider: str | None = None,
        model: str | None = None,
        user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER)),
    ):
        """실패 역할만 재시도."""
        generator = None
        if use_llm:
            generator = partial(
                jobs.llm_agent_generator, provider=provider, model=model
            )
        try:
            return jobs.retry_failed_item(
                conn, job_id, item_id, user["id"], generator=generator
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
