"""팀·파이프라인 템플릿·크루 실행 API — 팀 구성·임무·보호 설정, 파이프라인 템플릿·단계·가져오기·내보내기·초안, 크루 실행·이력·남은 작업 재시도.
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

from hair_platform import deliverable_execution
from hair_platform import job_queue  # 백그라운드 작업 큐(2026-11-26, P1-6 2단계)
from hair_platform import (
    crew_history,
    deliverables,
    pipeline_release,
    pipeline_runtime,
    team_runtime,
    teams,
)
from hair_platform.auth import (
    Role,
    get_current_user,
    require_role,
)
from hair_platform.models import (
    CrewRunRequest,
    PipelineStageCreate,
    PipelineStageReorder,
    PipelineStageUpdate,
    PipelineTemplateActiveUpdate,
    PipelineTemplateCreate,
    PipelineExampleCreate,
    PipelineExamplesAuto,
    PipelineTrialRequest,
    TeamActiveUpdate,
    TeamCreate,
    TeamDefaultsUpdate,
    TeamMemberAdd,
    TeamMemberReorder,
    TeamResetProtectionUpdate,
)


def register(app: FastAPI, conn: sqlite3.Connection) -> None:
    """팀·파이프라인 템플릿·크루 실행 API — 팀 구성·임무·보호 설정, 파이프라인 템플릿·단계·가져오기·내보내기·초안, 크루 실행·이력·남은 작업 재시도."""

    @app.get("/api/teams")
    def list_teams_endpoint(
        user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER)),
    ):
        return teams.list_teams(conn)

    @app.get("/api/teams/{team_id}")
    def get_team_endpoint(
        team_id: int,
        user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER)),
    ):
        team = teams.get_team(conn, team_id)
        if team is None:
            raise HTTPException(status_code=404, detail="팀을 찾을 수 없습니다")
        return team

    @app.post("/api/teams", status_code=201)
    def create_team_endpoint(
        payload: TeamCreate,
        user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER)),
    ):
        try:
            team_id = teams.create_team(
                conn,
                user["id"],
                payload.name,
                payload.description,
                task_id=payload.task_id,
                brief_id=payload.brief_id,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"id": team_id, "name": payload.name}

    @app.post("/api/teams/{team_id}/onboard")
    def onboard_team_endpoint(
        team_id: int,
        user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER)),
    ):
        """사용자 요청(2026-10-29, "Team 온보딩 라이프사이클") —
        `pending_onboarding` 상태의 TF팀을 실제로 @멘션/배정 후보에
        노출시킨다(Buzz 비교 분석의 "명시적 권한 부여" 원칙)."""
        try:
            return teams.onboard_team(conn, user["id"], team_id)
        except ValueError as exc:
            raise HTTPException(
                status_code=404, detail="팀을 찾을 수 없습니다"
            ) from exc

    @app.post("/api/teams/{team_id}/deprecate")
    def deprecate_team_endpoint(
        team_id: int,
        user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER)),
    ):
        try:
            return teams.deprecate_team(conn, user["id"], team_id)
        except ValueError as exc:
            raise HTTPException(
                status_code=404, detail="팀을 찾을 수 없습니다"
            ) from exc

    @app.post("/api/teams/{team_id}/complete-mission")
    def complete_team_mission_endpoint(
        team_id: int,
        user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER)),
    ):
        try:
            return teams.complete_team_mission(conn, user["id"], team_id)
        except ValueError as exc:
            if str(exc) == "team_not_found":
                raise HTTPException(
                    status_code=404, detail="팀을 찾을 수 없습니다"
                ) from exc
            detail = {
                "team_not_active": "활성 상태인 팀만 미션 완료로 표시할 수 있습니다",
            }.get(str(exc), str(exc))
            raise HTTPException(status_code=400, detail=detail) from exc

    @app.patch("/api/teams/{team_id}/active")
    def set_team_active_endpoint(
        team_id: int,
        payload: TeamActiveUpdate,
        user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER)),
    ):
        try:
            teams.set_team_active(conn, user["id"], team_id, payload.is_active)
        except ValueError as exc:
            raise HTTPException(
                status_code=404, detail="팀을 찾을 수 없습니다"
            ) from exc
        return {"id": team_id, "is_active": payload.is_active}

    @app.patch("/api/teams/{team_id}/reset-protection")
    def set_team_reset_protection_endpoint(
        team_id: int,
        payload: TeamResetProtectionUpdate,
        user: sqlite3.Row = Depends(require_role(Role.ADMIN)),
    ):
        """팀별 "공장 초기화 시 보호"(2026-11-21) — 초기화는 admin 전용 작업이라 켜고 끄는
        것도 admin만 한다."""
        try:
            teams.set_team_reset_protection(conn, user["id"], team_id, payload.protect_on_reset)
        except ValueError as exc:
            raise HTTPException(status_code=404, detail="팀을 찾을 수 없습니다") from exc
        return {"id": team_id, "protect_on_reset": payload.protect_on_reset}

    @app.patch("/api/teams/{team_id}")
    def update_team_defaults_endpoint(
        team_id: int,
        payload: TeamDefaultsUpdate,
        user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER)),
    ):
        """사용자 요청(2026-10-20, "고급 에이전트 관리") — 이 팀의
        기본 process/매니저를 저장한다. `teams.update_team_defaults()`
        참고."""
        try:
            saved = teams.update_team_defaults(
                conn, user["id"], team_id, **payload.model_dump(exclude_unset=True)
            )
        except ValueError as exc:
            if str(exc) == "team_not_found":
                raise HTTPException(
                    status_code=404, detail="팀을 찾을 수 없습니다"
                ) from exc
            detail = {
                "manager_must_be_active_agent_member_of_team": "지정한 매니저가 이 팀의 온보딩(active)된 에이전트 멤버가 아닙니다",
                "pipeline_template_not_found": "파이프라인 템플릿을 찾을 수 없습니다",
                "pipeline_template_inactive": "비활성화된 파이프라인 템플릿입니다",
            }.get(str(exc), str(exc))
            raise HTTPException(status_code=400, detail=detail) from exc
        return {"id": team_id, **saved}

    @app.delete("/api/teams/{team_id}")
    def delete_team_endpoint(
        team_id: int,
        user: sqlite3.Row = Depends(require_role(Role.ADMIN)),
    ):
        try:
            teams.delete_team(conn, user["id"], team_id)
        except ValueError as exc:
            if str(exc) == "confirmed_assignment_exists":
                raise HTTPException(
                    status_code=409, detail="확정된 배정이 있어 삭제할 수 없습니다"
                ) from exc
            raise HTTPException(
                status_code=404, detail="팀을 찾을 수 없습니다"
            ) from exc
        return {"id": team_id, "deleted": True}

    @app.post("/api/teams/{team_id}/members", status_code=201)
    def add_team_member_endpoint(
        team_id: int,
        payload: TeamMemberAdd,
        user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER)),
    ):
        try:
            member_row_id = teams.add_team_member(
                conn,
                user["id"],
                team_id,
                payload.member_type,
                payload.member_id,
                payload.role_label,
            )
        except ValueError as exc:
            detail = (
                "팀을 찾을 수 없습니다"
                if str(exc) == "team_not_found"
                else "멤버를 찾을 수 없습니다"
            )
            raise HTTPException(status_code=404, detail=detail) from exc
        except sqlite3.IntegrityError as exc:
            raise HTTPException(
                status_code=409, detail="이미 이 팀의 멤버입니다"
            ) from exc
        return {"id": member_row_id}

    @app.delete("/api/teams/{team_id}/members/{member_row_id}")
    def remove_team_member_endpoint(
        team_id: int,
        member_row_id: int,
        user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER)),
    ):
        try:
            teams.remove_team_member(conn, user["id"], team_id, member_row_id)
        except ValueError as exc:
            raise HTTPException(
                status_code=404, detail="팀 멤버를 찾을 수 없습니다"
            ) from exc
        return {"id": member_row_id, "deleted": True}

    @app.patch("/api/teams/{team_id}/members/order")
    def reorder_team_members_endpoint(
        team_id: int,
        payload: TeamMemberReorder,
        user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER)),
    ):
        """사용자 요청(2026-10-21, "팀 워크플로우 노드 캔버스") — 팀
        관리 화면의 Drawflow 캔버스에서 노드를 드래그해 순서를 바꾸면
        호출된다. `teams.reorder_team_members()` 참고."""
        try:
            teams.reorder_team_members(
                conn, user["id"], team_id, payload.member_row_ids
            )
        except ValueError as exc:
            if str(exc) == "team_not_found":
                raise HTTPException(
                    status_code=404, detail="팀을 찾을 수 없습니다"
                ) from exc
            detail = {
                "member_row_ids_mismatch": "이 팀의 현재 에이전트 멤버 전체와 정확히 일치하지 않습니다",
            }.get(str(exc), str(exc))
            raise HTTPException(status_code=400, detail=detail) from exc
        return teams.get_team(conn, team_id)

    # 업무 안내서(2026-11-29, AI Native 프로세스 혁신 Phase D — `process_guide`) — 참여하는 사람 누구나(열람 전용 포함) 읽는다.
    # 지금 설정에서 바로 만들고, 결재 뒤 동작은 종류만 보여 준다(받는 주소·웹훅 주소는 없음).
    @app.get("/api/pipeline-templates/{template_id}/guide")
    def get_pipeline_guide(template_id: int, user: sqlite3.Row = Depends(get_current_user)):
        from hair_platform import process_guide

        guide = process_guide.build(conn, template_id, user["id"])
        if guide is None:
            raise HTTPException(status_code=404, detail="파이프라인을 찾을 수 없습니다")
        from hair_platform import process_notices  # 열어 봤으면 "안내서 바뀜" 알림을 지운다(2026-11-29)

        process_notices.ack(conn, user["id"], "guide", str(template_id))
        return guide

    @app.get("/api/pipeline-templates")
    def list_pipeline_templates_endpoint(
        user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER)),
    ):
        return pipeline_runtime.list_pipeline_templates(conn)

    @app.get("/api/pipeline-templates/runnable")
    def list_runnable_pipeline_templates(user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER, Role.MEMBER))):
        """실행할 수 있는 파이프라인(2026-11-28, 개발 신입 관점 Phase A-1) — 할 일 참가자는 파이프라인을 실행할 수 있지만
        (`execute-pipeline`) 템플릿 목록이 admin·manager 전용이라 워크스페이스에 "등록된 파이프라인이 없습니다"만 보였다.
        켜진 템플릿의 이름·설명·단계 수만(단계 구성·지시문 같은 설정은 주지 않는다). `{template_id}`보다 먼저 선언."""
        return [{"id": t["id"], "name": t["name"], "description": t.get("description") or "",
                 "stage_count": t.get("stage_count", 0), "is_active": True}
                for t in pipeline_runtime.list_pipeline_templates(conn) if t.get("is_active")]

    @app.get("/api/pipeline-templates/frames")
    def list_pipeline_frames(user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER))):
        """파이프라인 틀(2026-12-10) — 문서형·코드형·분석형. `{template_id}`보다 먼저 선언."""
        from hair_platform import pipeline_frames

        return pipeline_frames.options()

    @app.get("/api/pipeline-templates/{template_id}")
    def get_pipeline_template_endpoint(
        template_id: int,
        user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER)),
    ):
        template = pipeline_runtime.get_pipeline_template(conn, template_id)
        if template is None:
            raise HTTPException(
                status_code=404, detail="파이프라인 템플릿을 찾을 수 없습니다"
            )
        from hair_platform import pipeline_examples

        return {**template, "release": pipeline_release.status(conn, template_id), "examples": pipeline_examples.summary(conn, template_id)}

    @app.get("/api/pipeline-templates/{template_id}/export")
    def export_pipeline_template_endpoint(template_id: int, user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER))):
        """파이프라인 내보내기(2026-12-01, AI Native Phase M) — 다른 팀·다른 HAIR 설치에서 가져올 수 있는 JSON 파일."""
        from hair_platform import pipeline_transfer

        try:
            data = pipeline_transfer.export_template(conn, template_id)
        except LookupError:
            raise HTTPException(status_code=404, detail="파이프라인 템플릿을 찾을 수 없습니다") from None
        fname = urllib.parse.quote(f"hair-pipeline-{data['template']['name']}.json")
        return PlainTextResponse(json.dumps(data, ensure_ascii=False, indent=2), media_type="application/json",
                                 headers={"Content-Disposition": f"attachment; filename*=UTF-8''{fname}"})

    @app.post("/api/pipeline-templates/import", status_code=201)
    def import_pipeline_template_endpoint(
        payload: dict = Body(...),  # noqa: B008 — FastAPI 본문 선언
        user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER)),
    ):
        """파이프라인 가져오기 — 내보낸 파일 내용으로 **새** 파이프라인을 만든다(덮어쓰지 않음). 없는 역할·도구는 결과에 알린다."""
        from hair_platform import pipeline_transfer

        try:
            result = pipeline_transfer.import_template(conn, user["id"], payload)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None
        pipeline_release.mark_draft(conn, result["template_id"])  # 시운전에 합격해야 켠다(2026-12-10)
        return result

    @app.post("/api/pipeline-templates", status_code=201)
    def create_pipeline_template_endpoint(
        payload: PipelineTemplateCreate,
        user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER)),
    ):
        try:
            template_id = pipeline_runtime.create_pipeline_template(
                conn, user["id"], payload.name, payload.description, payload.domain
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        pipeline_release.mark_draft(conn, template_id)  # 시운전에 합격해야 켠다(2026-12-10)
        return {"id": template_id, "name": payload.name}

    # 업무 설명으로 파이프라인 초안(2026-11-27, AI Native 분석 3단계 — `pipeline_drafting`).
    @app.post("/api/pipeline-templates/draft")
    def draft_pipeline_endpoint(payload: dict = Body(...), user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER))):
        """`{"description", "example_output"?}` → 단계 초안·비슷한 기존 파이프라인. DB에 쓰지 않는다(LLM 호출 비용 발생,
        실패하면 규칙 초안)."""
        from hair_platform import pipeline_drafting

        try:
            return pipeline_drafting.draft(conn, str(payload.get("description") or ""), payload.get("example_output"),
                                           frame=str(payload.get("frame") or ""))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/pipeline-templates/from-draft", status_code=201)
    def create_pipeline_from_draft_endpoint(payload: dict = Body(...),
                                            user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER))):
        """사람이 고친 초안으로 파이프라인을 만든다(역할은 모두 등록된 Agent 역할이어야 한다)."""
        from hair_platform import pipeline_drafting

        try:
            template_id = pipeline_drafting.create_from_draft(conn, user["id"], payload)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        pipeline_release.mark_draft(conn, template_id)
        return {"id": template_id}

    # 예시 업무로 품질 비교(2026-12-10, `pipeline_examples`)
    def _template_or_404(template_id: int) -> None:
        if conn.execute("SELECT 1 FROM pipeline_templates WHERE id = ?", (template_id,)).fetchone() is None:
            raise HTTPException(status_code=404, detail="파이프라인 템플릿을 찾을 수 없습니다")

    @app.post("/api/pipeline-templates/{template_id}/examples", status_code=201)
    def add_pipeline_example(template_id: int, payload: PipelineExampleCreate,
                             user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER))):
        from hair_platform import pipeline_examples

        _template_or_404(template_id)
        try:
            return {"id": pipeline_examples.add(conn, user["id"], template_id, payload.request, payload.must_include)}
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None

    @app.delete("/api/pipeline-examples/{example_id}")
    def delete_pipeline_example(example_id: int, user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER))):
        from hair_platform import pipeline_examples

        try:
            pipeline_examples.remove(conn, user["id"], example_id)
        except LookupError:
            raise HTTPException(status_code=404, detail="예시 업무를 찾을 수 없습니다") from None
        return {"id": example_id, "deleted": True}

    @app.post("/api/pipeline-templates/{template_id}/examples/run", status_code=202)
    def run_pipeline_examples(template_id: int, background_tasks: BackgroundTasks,
                              user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER))):
        """예시 업무를 모두 돌린다(DB 사본에서 — 실제 업무에 섞이지 않는다). AI 비용이 들고 오래 걸린다."""
        from hair_platform import pipeline_examples

        _template_or_404(template_id)
        try:
            return {"batch_id": pipeline_examples.start(conn, user["id"], template_id, background_tasks)}
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from None

    @app.post("/api/pipeline-templates/{template_id}/examples/stop")
    def stop_pipeline_examples(template_id: int, user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER))):
        from hair_platform import pipeline_examples

        return {"stopped": pipeline_examples.stop(conn, user["id"], template_id)}

    @app.put("/api/pipeline-templates/{template_id}/examples/auto")
    def set_pipeline_examples_auto(template_id: int, payload: PipelineExamplesAuto,
                                   user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER))):
        """설정이 바뀌면 밤에 자동으로 비교할지."""
        from hair_platform import pipeline_examples

        _template_or_404(template_id)
        pipeline_examples.set_auto(conn, user["id"], template_id, payload.on)
        return {"auto": payload.on}

    @app.post("/api/pipeline-templates/{template_id}/design-fix")
    def fix_pipeline_design(template_id: int, user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER))):
        """설계 점검에서 고칠 수 있는 것을 고친다(2026-12-10, `pipeline_design`) — 단계 표시·되돌릴 곳·사람 승인만, 지시문은 그대로."""
        from hair_platform import pipeline_design

        if pipeline_runtime.get_pipeline_template(conn, template_id) is None:
            raise HTTPException(status_code=404, detail="파이프라인 템플릿을 찾을 수 없습니다")
        return {"fixed": pipeline_design.fix(conn, user["id"], template_id), "release": pipeline_release.status(conn, template_id)}

    @app.post("/api/pipeline-templates/{template_id}/trial", status_code=202)
    def start_pipeline_trial(template_id: int, payload: PipelineTrialRequest, background_tasks: BackgroundTasks,
                             user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER))):
        """새 파이프라인을 예시 업무로 시운전한다(2026-12-10, `pipeline_release`) — 실제 실행과 같다(AI 비용 발생)."""
        if pipeline_runtime.get_pipeline_template(conn, template_id) is None:
            raise HTTPException(status_code=404, detail="파이프라인 템플릿을 찾을 수 없습니다")
        try:
            run_id = pipeline_release.start_trial(conn, user["id"], template_id, payload.request)
        except pipeline_release.NotReady as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from None
        job_queue.enqueue(conn, "pipeline.graph", run_id, user["id"], background_tasks=background_tasks)
        return {"run_id": run_id, **pipeline_release.trial(conn, template_id)}

    @app.patch("/api/pipeline-templates/{template_id}/active")
    def set_pipeline_template_active_endpoint(
        template_id: int,
        payload: PipelineTemplateActiveUpdate,
        user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER)),
    ):
        try:
            if payload.is_active:
                pipeline_release.release(conn, user["id"], template_id, admin=user["role"] == Role.ADMIN.value,
                                         exception_reason=payload.exception_reason)
            else:
                pipeline_runtime.set_pipeline_template_active(conn, user["id"], template_id, False)
        except pipeline_release.NotReady as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from None
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from None
        except ValueError as exc:
            raise HTTPException(
                status_code=404, detail="파이프라인 템플릿을 찾을 수 없습니다"
            ) from exc
        return {"id": template_id, "is_active": payload.is_active}

    @app.delete("/api/pipeline-templates/{template_id}")
    def delete_pipeline_template_endpoint(
        template_id: int,
        user: sqlite3.Row = Depends(require_role(Role.ADMIN)),
    ):
        try:
            pipeline_runtime.delete_pipeline_template(conn, user["id"], template_id)
        except ValueError as exc:
            detail = (
                "실행 이력이 있는 파이프라인 템플릿은 삭제할 수 없습니다"
                if str(exc) == "pipeline_template_has_run_history"
                else "파이프라인 템플릿을 찾을 수 없습니다"
            )
            status_code = (
                409 if str(exc) == "pipeline_template_has_run_history" else 404
            )
            raise HTTPException(status_code=status_code, detail=detail) from exc
        return {"id": template_id, "deleted": True}

    def _reject_structure_change_while_running(template_id: int) -> None:
        """진행 중인 실행이 있으면 단계 추가·순서 바꾸기를 받지 않는다(2026-11-30, `run_versions`) — 두 엔진이 단계를 다르게 따라가
        도중에 구조가 바뀌면 단계를 건너뛰거나 두 번 했다. 설정(지시문·모델 등) 변경은 다음 실행부터 적용되니 그대로 받는다."""
        from hair_platform import run_versions

        n = run_versions.active_runs(conn, template_id)
        if n:
            raise HTTPException(status_code=409, detail=f"진행 중인 실행 {n}건(실행 중·결재/사람 작업 대기)이 있어 단계를 더하거나 순서를 바꿀 수 "
                                "없습니다 — 끝나거나 중단된 뒤에 바꾸세요. 지시문·모델 같은 설정은 지금 바꿔도 다음 실행부터 적용됩니다.")

    @app.post("/api/pipeline-templates/{template_id}/stages", status_code=201)
    def add_pipeline_stage_endpoint(
        template_id: int,
        payload: PipelineStageCreate,
        user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER)),
    ):
        _reject_structure_change_while_running(template_id)
        try:
            stage_id = pipeline_runtime.add_stage(
                conn,
                user["id"],
                template_id,
                payload.name,
                payload.mode,
                [(a.role_name, a.instructions) for a in payload.agents],
                lead_role_name=payload.lead_role_name,
                instructions=payload.instructions,
                gate_ids=payload.gate_ids,
                min_gate_pass_ratio=payload.min_gate_pass_ratio,
                max_retry=payload.max_retry,
                requires_human_approval=payload.requires_human_approval,
                is_primary_deliverable=payload.is_primary_deliverable,
                checks_requirements_traceability=payload.checks_requirements_traceability,
                is_requirements_source=payload.is_requirements_source,
                on_fail_return_stage_id=payload.on_fail_return_stage_id,
                output_content_type=payload.output_content_type,
                expected_output=payload.expected_output,
            )
            if payload.mode == "human":  # 사람 작업 단계 설정(2026-11-29)
                pipeline_runtime.update_stage(conn, user["id"], stage_id, human_assignee_user_id=payload.human_assignee_user_id,
                                              human_assignee_role=payload.human_assignee_role,
                                              human_due_hours=payload.human_due_hours, human_form=payload.human_form)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"id": stage_id}

    @app.patch("/api/pipeline-templates/{template_id}/stages/{stage_id}")
    def update_pipeline_stage_endpoint(
        template_id: int,
        stage_id: int,
        payload: PipelineStageUpdate,
        user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER)),
    ):
        try:
            pipeline_runtime.update_stage(
                conn, user["id"], stage_id, **payload.model_dump(exclude_unset=True)
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"id": stage_id}

    @app.delete("/api/pipeline-templates/{template_id}/stages/{stage_id}")
    def delete_pipeline_stage_endpoint(
        template_id: int,
        stage_id: int,
        user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER)),
    ):
        try:
            pipeline_runtime.delete_stage(conn, user["id"], stage_id)
        except ValueError as exc:
            detail = (
                "실행 이력이 있는 단계는 삭제할 수 없습니다"
                if str(exc) == "pipeline_stage_has_run_history"
                else "단계를 찾을 수 없습니다"
            )
            status_code = 409 if str(exc) == "pipeline_stage_has_run_history" else 404
            raise HTTPException(status_code=status_code, detail=detail) from exc
        return {"id": stage_id, "deleted": True}

    @app.post("/api/pipeline-templates/{template_id}/stages/{stage_id}/reorder")
    def reorder_pipeline_stage_endpoint(
        template_id: int,
        stage_id: int,
        payload: PipelineStageReorder,
        user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER)),
    ):
        _reject_structure_change_while_running(template_id)
        try:
            pipeline_runtime.reorder_stage(
                conn, user["id"], stage_id, payload.direction
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"id": stage_id}

    @app.post("/api/crew/run", status_code=201)
    def run_crew_endpoint(
        payload: CrewRunRequest,
        user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER)),
    ):
        """여러 온보딩된 Agent를 CrewAI Crew로 묶어 실제 협업
        실행한다(Task.context로 산출물 전달 + allow_delegation으로 실제 동료
        위임/질의). 항상 실제 LLM API를 호출하므로 비용이 발생한다."""
        try:
            # 즉석 테스트는 DB 행이 없어 로컬 전용 자료 표시를 묶을 실행이 없었다 — 실행마다 고유 식별을 세운다(2026-12-02).
            import time

            from hair_platform import progress

            with progress.job_identity("crew_sandbox", time.time_ns()):
                result = team_runtime.run(  # 직접 호출 엔진(2026-12-02, #14 E2)
                    conn,
                    payload.agent_ids,
                    payload.task_descriptions,
                    user["id"],
                    process=payload.process,
                    provider=payload.provider,
                    model=payload.model,
                    manager_agent_id=payload.manager_agent_id,
                    manager_provider=payload.manager_provider,
                    manager_model=payload.manager_model,
                    parallel_agent_ids=payload.parallel_agent_ids,
                )
        except PermissionError as exc:
            raise HTTPException(
                status_code=409,
                detail=f"온보딩(active)된 에이전트만 참여할 수 있습니다: {exc}",
            ) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        from hair_platform import evaluation_reports

        return {**result, "gate_scores": evaluation_reports.public(result.get("gate_scores"))}  # 내부 항목 제외(2026-11-25)

    @app.get("/api/crew-runs")
    def list_crew_runs(
        limit: int = 50,
        team_id: int | None = None,
        user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER)),
    ):
        """사용자 요청(2026-10-20, "Crew 빌더... 실행 이력") — "Crew
        빌더"의 "실행 이력" 탭이 Task를 가로질러 조회한다(admin/manager
        전용 — 이 목록이 모든 Task의 실행을 한 번에 보여주므로 개별
        Task 참가자 권한 범위를 넘는다).

        `team_id`(2026-10-29, 개선 계획 Phase 1) — "팀 관리" 화면에서
        특정 팀의 실행 이력만 좁혀볼 수 있게 한다."""
        return crew_history.list_recent_runs(conn, limit=limit, team_id=team_id)

    @app.get("/api/crew-runs/{run_id}")
    def get_crew_run(run_id: int, user: sqlite3.Row = Depends(get_current_user)):
        """단건 상세 — 협업 다이어그램·토큰 사용량·Gate 점수까지 포함된
        전체 데이터(`crewDiagramSvg()`/`renderCrewResult()`가 그대로
        쓸 수 있는 모양). 권한은 그 Crew 실행이 속한 Task의 참가자
        판정과 동일(파이프라인 실행 이력 조회와 같은 기준)."""
        run = crew_history.get_run(conn, run_id)
        if run is None:
            raise HTTPException(
                status_code=404, detail="팀 실행 이력을 찾을 수 없습니다"
            )
        if user["role"] not in ("admin", "manager") and (
            deliverables.task_participant_relationship(conn, run["task_id"], user["id"])
            is None
        ):
            raise HTTPException(
                status_code=403,
                detail="이 업무의 협업 워크스페이스에 접근할 권한이 없습니다",
            )
        return run

    @app.post("/api/crew-runs/{run_id}/retry-remaining", status_code=202)
    def retry_crew_run_remaining(
        run_id: int,
        background_tasks: BackgroundTasks,
        user: sqlite3.Row = Depends(get_current_user),
    ):
        """사용자 요청(2026-10-20, "실패 시 일부 재시도" — Crew 빌더
        로드맵 5단계) — 실패한 Crew 실행에서 이미 완료된 Agent는
        제외하고 남은 Agent만으로 새 즉석 Crew 실행을 시작한다. 권한은
        `get_crew_run`과 동일(참가자 또는 admin/manager)."""
        run = crew_history.get_run(conn, run_id)
        if run is None:
            raise HTTPException(
                status_code=404, detail="팀 실행 이력을 찾을 수 없습니다"
            )
        if user["role"] not in ("admin", "manager") and (
            deliverables.task_participant_relationship(conn, run["task_id"], user["id"])
            is None
        ):
            raise HTTPException(
                status_code=403,
                detail="이 업무의 협업 워크스페이스에 접근할 권한이 없습니다",
            )
        try:
            retry = deliverable_execution.start_crew_run_retry(
                conn,
                run_id,
                user["id"],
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
                "run_not_found": "Crew 실행 이력을 찾을 수 없습니다",
                "run_not_failed": "실패한 실행만 재시도할 수 있습니다",
                "nothing_to_retry": "재시도할 에이전트가 남아있지 않습니다(이미 전원 완료됨)",
            }.get(str(exc), str(exc))
            raise HTTPException(status_code=400, detail=detail) from None
        job_queue.enqueue(
            conn, "deliverable.adhoc_crew",
            retry["job_by_agent_id"],
            retry["task_id"],
            user["id"],
            retry["agent_ids"],
            retry["task_descriptions"],
            "sequential",
            None,
            None,
            None,
            background_tasks=background_tasks,
        )
        return {"job_ids": list(retry["job_by_agent_id"].values()), "status": "running"}
