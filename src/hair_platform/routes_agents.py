"""AI 에이전트 API — 에이전트 등록·조회·실행, 모델·튜닝·페르소나·대화 정책, 변경 이력·되돌리기, 테스트, 최적화 추천, 도구 연결, 온보딩·폐기, 성과·비용·이름.
(2026-12-02 `routes_resources`에서 분리 — 본문은 옮기기 전 그대로.)"""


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
    agent_profile,
    agent_evaluation,
    agent_optimizer,
    agent_runtime,
    audit,
    context_policy,
    cost,
    data_admin,
    language_qa,
    performance,
    pool_registry,
    teams,
)
from hair_platform.auth import (
    Role,
    get_current_user,
    require_role,
)
from hair_platform.models import (
    AgentBudgetRequest,
    AgentContextPolicyUpdate,
    AgentCreateDirect,
    AgentExecuteRequest,
    AgentModelConfig,
    AgentNameUpdate,
    AgentPersonaConfig,
    AgentTuningConfig,
    CostUpdateRequest,
    PerformanceScoreRequest,
)



def _agent_areas(conn: sqlite3.Connection) -> dict[str, str]:
    """역할 이름 → 업무 영역(파이프라인 `domain`). 그 에이전트가 단계로 들어 있는 파이프라인에서 가장 많이 나오는 영역이고,
    어느 파이프라인에도 없으면 스킬 절반 넘게 개발(sw_dev)이면 software_dev, 아니면 general."""
    counts: dict[str, dict[str, int]] = {}
    for r in conn.execute("SELECT sa.role_name, t.domain FROM pipeline_stage_agents sa JOIN pipeline_stages s ON s.id = sa.stage_id "
                          "JOIN pipeline_templates t ON t.id = s.pipeline_template_id"):
        if r["domain"]:
            counts.setdefault(r["role_name"], {}).setdefault(r["domain"], 0)
            counts[r["role_name"]][r["domain"]] += 1
    out = {name: max(c, key=lambda d: (d != "general", c[d])) for name, c in counts.items()}
    dev_skills = {r[0] for r in conn.execute("SELECT name FROM skill_pool WHERE category = 'sw_dev'")}
    for r in conn.execute("SELECT role_name, skill_tags FROM agent_pool"):
        if r["role_name"] in out:
            continue
        try:
            tags = [t for t in json.loads(r["skill_tags"] or "[]") if isinstance(t, str)]
        except ValueError:
            tags = []
        out[r["role_name"]] = "software_dev" if tags and sum(t in dev_skills for t in tags) * 2 > len(tags) else "general"
    return out

def register(app: FastAPI, conn: sqlite3.Connection) -> None:
    """AI 에이전트 API — 에이전트 등록·조회·실행, 모델·튜닝·페르소나·대화 정책, 변경 이력·되돌리기, 테스트, 최적화 추천, 도구 연결, 온보딩·폐기, 성과·비용·이름."""

    @app.post("/api/agent-pool", status_code=201)
    def create_agent_direct(
        payload: AgentCreateDirect,
        user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER)),
    ):
        """사용자 요청(2026-10-21, "Agent 직접 생성" — CrewAI Studio UI
        참조) — Brief/Task 분해 없이 역할명·goal·backstory·
        expected_output·skill_tags를 한 번에 입력해 즉시 Agent를
        등록한다("AI 에이전트 만들기" 탭의 두 번째 모드). 기존 Task 기반
        생성과 동일하게 `pending_onboarding`으로 시작 — 온보딩 승인
        (`POST /api/agent-pool/{id}/onboard`)은 그대로 admin 전용."""
        try:
            agent_id = agent_runtime.create_agent_directly(
                conn,
                user["id"],
                payload.role_name,
                payload.skill_tags,
                goal=payload.goal,
                backstory=payload.backstory,
                expected_output=payload.expected_output,
            )
        except ValueError as exc:
            detail = {
                "empty_role_name": "역할명을 입력하세요",
            }.get(str(exc), str(exc))
            raise HTTPException(status_code=400, detail=detail) from exc
        return {
            "id": agent_id,
            "role_name": payload.role_name,
            "status": "pending_onboarding",
        }

    @app.get("/api/agent-directory")
    def get_agent_directory(user: sqlite3.Row = Depends(get_current_user)):
        """누구에게 맡길까(2026-11-28, 신입·일반 사용자 관점) — 로그인한 누구나 볼 수 있는 활성 Agent 목록. 대화에서
        @이름으로 부르려면 이름과 하는 일을 알아야 하는데 Agent 목록은 admin·manager 전용이었다. 이름·하는 일·스킬
        이름만 준다(모델·비용·프롬프트 같은 설정은 주지 않는다)."""
        import json as _json

        from hair_platform import pool_catalog

        dev_skills = {r[0] for r in conn.execute("SELECT name FROM skill_pool WHERE category = 'sw_dev'")}
        out = []
        for r in conn.execute("SELECT id, role_name, goal, skill_tags FROM agent_pool WHERE status = 'active' ORDER BY role_name"):
            try:
                tags = [t for t in _json.loads(r["skill_tags"] or "[]") if isinstance(t, str)]
            except ValueError:
                tags = []
            # 개발 Agent — 스킬 절반 넘게 소프트웨어 개발(sw_dev)이면. 화면은 일반 업무 Agent를 먼저 보여 준다.
            dev = bool(tags) and sum(t in dev_skills for t in tags) * 2 > len(tags)
            out.append({"id": r["id"], "role_name": r["role_name"],
                        "does": pool_catalog.agent_does(conn, r["goal"], tags, 160, role_name=r["role_name"]), "skills": tags[:6], "dev": dev})
        return out

    def _drift(row):
        from hair_platform import agent_ownership

        if row["autonomy"] != "auto":
            return None
        d = agent_ownership.drift(conn, row["id"])
        return {"since": d["since"], "reasons": d["reasons"]} if d["needed"] else None

    def _probation(row):
        from hair_platform import agent_ownership

        if not ("probation_since" in row.keys() and row["probation_since"]):
            return None
        p = agent_ownership.probation(conn, row["id"])
        return {k: p[k] for k in ("since", "streak", "need", "ready", "resets", "rethink", "open_errors")}

    @app.get("/api/agent-pool")
    def list_agent_pool(
        user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER)),
    ):
        """Web UI가 온보딩/오프보딩 화면에서 status 무관 전체 목록을 봐야
        한다 — 검색(`/api/pool/search`)은 `status='active'`만 노출해서
        온보딩 대기(pending_onboarding) 항목을 찾을 방법이 없었다.

        **실측으로 발견한 갭(2026-09-28, "Phase1~4까지... 분석하고
        개선해줘" 리뷰 중)**: Phase 3가 만든 `agent_evaluation.
        aggregate_agent_score()`("자동값과 수동값을 구분해서
        보여준다")가 실제로는 어떤 API/화면에도 연결돼 있지 않아 테스트
        말고는 아무도 못 보고 있었다 — `auto_evaluation`으로 여기 얹어서
        `performance_score`(관리자 수동)와 나란히 노출한다."""
        from hair_platform import agent_tests

        rows = conn.execute("SELECT * FROM agent_pool ORDER BY id DESC").fetchall()
        area_of = _agent_areas(conn)
        return [
            {
                "id": row["id"],
                "area": area_of.get(row["role_name"]),  # 업무 영역(2026-12-18, UX 개선 P2-12 — 39줄 평면 표를 영역별로 묶는다)
                # 사용자 요청(2026-10-27, "에이전트, 도구/skill ID 체계를
                # 수립하고(종류 구분 가능) 초기화하여 정리") — "AGT-REF-
                # 001"(레퍼런스 22종)/"AGT-CUSTOM-001"(관리자 생성) 형식
                # 표시용 코드(`id_scheme.py`). id는 FK·URL 경로가 그대로
                # 쓰므로 안 바뀐다.
                "code": row["code"],
                "role_name": row["role_name"],
                # 사용자 요청(2026-10-13, "AI Agent에도 이름을 지정") —
                # 선택 입력이라 비어 있을 수 있다(비어 있으면 화면이
                # role_name으로 폴백한다).
                "name": row["name"],
                "skill_tags": json.loads(row["skill_tags"]),
                "cost_estimate": row["cost_estimate"],
                "monthly_budget_usd": row["monthly_budget_usd"],  # 세분화된 한도(2026-12-29) — null이면 한도 없음
                "performance_score": row["performance_score"],
                "auto_evaluation": agent_evaluation.aggregate_agent_score(
                    conn, row["id"]
                ),
                # 온보딩 전 테스트(2026-11-29, AI Agent 2차 Phase C) — 승인 버튼 옆에 최근 테스트 결과를 보여 준다.
                "latest_test": agent_tests.latest(conn, row["id"]) if row["status"] == "pending_onboarding" else None,
                # 배치 전 검증 체크리스트(3.1, 2026-12-16) — 보안 레드팀 통과 여부. 온보딩 뒤에도 "검사했는지"가
                # 목록에서 구분되지 않아(2026-12-21, "UI로 구분되지 않아") 모든 상태에서 보여 준다.
                "security_status": agent_tests.security_status(conn, row["id"]),
                "status": row["status"],
                "llm_provider": row["llm_provider"],
                "llm_model": row["llm_model"],
                "last_output": row["last_output"],
                "framework": row["framework"],
                "mcp_servers": json.loads(row["mcp_servers"]),
                # 사용자 요청(2026-10-13, "생성된 CrewAI 에이전트를 선택해
                # Finetuning") — 지정 안 한 값은 전부 키 자체가 없다(={}),
                # 화면이 그걸 "CrewAI 기본값 사용 중"으로 보여준다.
                "tuning_config": json.loads(row["tuning_config"]),
                "linked_tool_ids": pool_registry.list_agent_tool_ids(conn, row["id"]),
                "owner_user_id": row["owner_user_id"],  # 책임자·소속·자율 등급(2026-12-11)
                "org_unit_id": row["org_unit_id"],
                "autonomy": row["autonomy"],
                # 대기 중인 등급 상향(5.2·ACC-03) — 화면의 "확인 대기"·확인 버튼이 이 값을 본다.
                "level_pending": row["level_pending"] if "level_pending" in row.keys() else None,
                "level_pending_by": row["level_pending_by"] if "level_pending_by" in row.keys() else None,
                # 수습(LCY-03·04) — 수습 중이면 연속 무오류 결재 수·기준, 아니면 None.
                "probation": _probation(row),
                # 바뀐 뒤 재점검(LCY-06) — 자동 실행 에이전트가 테스트를 다시 통과해야 할 때만.
                "drift": _drift(row),
                "fallback_user_id": row["fallback_user_id"] if "fallback_user_id" in row.keys() else None,  # LCY-09
                "ops_note": row["ops_note"], "stop_minutes": row["stop_minutes"],  # 인계 메모(ACC-08, 2026-12-19)
                "workforce_impact": bool(row["workforce_impact"]),  # LCY-05·PPL-11, 2026-12-20
                # 사용자 요청(2026-10-07, "AI 에이전트 관리 노출 검토") —
                # 이 Agent가 어느 팀 소속인지 여기서 바로 보여준다(팀은
                # "팀 관리" 탭에서 정의하지만, 관리 화면에도 연결 관계가
                # 보여야 "복수 에이전트 그룹"이 업무와 어떻게 이어지는지
                # 알 수 있다).
                "team_names": teams.team_names_for_agent(conn, row["id"]),
                # 대화 컨텍스트 정책(2026-11-20) — NULL이면 스킬에서 계산.
                "history_mode": row["history_mode"],
                "use_attachments": None
                if row["use_attachments"] is None
                else bool(row["use_attachments"]),
                "effective_context_policy": context_policy.for_agent(conn, row["id"]),
                # 사용자 요청(2026-10-20, "고급 에이전트 관리") — 저장된
                # 오버라이드(없으면 빈 문자열/None)와, 실제 Crew 실행에
                # "지금 적용되는" 값을 구분해 둘 다 보여준다 — 후자는
                # `crew_runtime.py`의 자동 생성 로직을 그대로 호출해
                # 미리보기로 쓴다(화면이 그 로직을 중복 구현하지 않도록).
                "goal": row["goal"],
                "backstory": row["backstory"],
                "expected_output": row["expected_output"],
                "effective_goal": row["goal"]
                or agent_profile.agent_goal(
                    row["role_name"], json.loads(row["skill_tags"])
                ),
                "effective_backstory": row["backstory"]
                or agent_profile.agent_backstory(
                    conn, row["role_name"], json.loads(row["skill_tags"])
                ),
                "effective_expected_output": row["expected_output"]
                or agent_profile.DEFAULT_EXPECTED_OUTPUT,
            }
            for row in rows
        ]

    @app.post("/api/agent-pool/{agent_id}/execute")
    def execute_agent_endpoint(
        agent_id: int,
        payload: AgentExecuteRequest,
        user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER)),
    ):
        """온보딩된 Agent에게 실제 업무를 맡긴다(사용자 요청, 2026-09-26) —
        호출하면 실제 Anthropic/OpenAI API가 불려 비용이 발생한다."""
        retrieval_sink: dict = {}
        try:
            output = agent_runtime.execute_agent(
                conn,
                agent_id,
                user["id"],
                payload.prompt,
                payload.provider,
                payload.model,
                retrieval_sink=retrieval_sink,
            )
        except ValueError as exc:
            raise HTTPException(
                status_code=404, detail="에이전트를 찾을 수 없습니다"
            ) from exc
        except PermissionError as exc:
            raise HTTPException(
                status_code=409, detail="온보딩(active)된 에이전트만 실행할 수 있습니다"
            ) from exc
        # 언어 품질 검사(2026-11-22 점검 — 대화·산출물 경로와 달리 이 직접 실행 API만
        # 빠져 있었다, `language_qa.py`).
        output = language_qa.repair_output(
            conn,
            output,
            retrieval_sink.get("llm_provider"),
            retrieval_sink.get("llm_model"),
            user["id"],
            "agent_execute_api",
            evidence=payload.prompt,
        )
        return {
            "id": agent_id,
            "output": output,
            "retrieved_context": retrieval_sink.get("retrieved_context"),
        }

    @app.patch("/api/agent-pool/{agent_id}/model")
    def set_agent_model_config(
        agent_id: int,
        payload: AgentModelConfig,
        user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER)),
    ):
        """Agent별 기본 LLM provider/model(+ MCP 서버 설정)을 저장한다(사용자
        요청, 2026-09-26, 2차 — Anthropic/OpenAI/Ollama 중 선택; MCP는
        2026-09-27 추가). 비용이 발생하지 않는다 — LLM/MCP를 호출하지 않고
        설정만 저장한다. 이후 `/execute`가 provider/model을 안 받으면 여기서
        저장한 값을 기본으로 쓰고, `POST /api/crew/run`이 여기서 저장한
        `mcp_servers`로 그 Agent에 실제 MCP 도구를 붙인다."""
        from hair_platform import agent_change_requests

        servers = [s.model_dump() for s in payload.mcp_servers] if payload.mcp_servers is not None else None
        request_id = None  # 쓰는 중인 에이전트에 새 서버를 붙이는 것은 관리자가 확인한다(2026-12-11)
        if servers and agent_change_requests.needs_approval(conn, user, agent_id) and agent_change_requests.adds_servers(conn, agent_id, servers):
            request_id = agent_change_requests.request(conn, user["id"], agent_id, agent_change_requests.MCP, {"mcp_servers": servers})
            servers = None
        try:
            resolved_provider, resolved_model = agent_runtime.set_model_config(
                conn,
                agent_id,
                user["id"],
                payload.provider,
                payload.model,
                mcp_servers=servers,
            )
        except ValueError as exc:
            raise HTTPException(
                status_code=404, detail="에이전트를 찾을 수 없습니다"
            ) from exc
        return {
            "id": agent_id,
            "llm_provider": resolved_provider,
            "llm_model": resolved_model,
            **({"pending_request_id": request_id} if request_id else {}),
        }

    @app.patch("/api/agent-pool/{agent_id}/tuning")
    def set_agent_tuning_config(
        agent_id: int,
        payload: AgentTuningConfig,
        user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER)),
    ):
        """사용자 요청(2026-10-13, "생성된 CrewAI 에이전트를 선택해
        Finetuning 하는 기능") — CrewAI Agent/LLM 동작 파라미터 저장.
        `set_agent_model_config`와 같은 권한(admin+manager, 비용 없는
        설정 전용 엔드포인트)."""
        try:
            saved = agent_runtime.set_tuning_config(
                conn, agent_id, user["id"], payload.model_dump()
            )
        except ValueError as exc:
            raise HTTPException(
                status_code=404, detail="에이전트를 찾을 수 없습니다"
            ) from exc
        return {"id": agent_id, "tuning_config": saved}

    @app.get("/api/agent-pool/{agent_id}/changes")
    def list_agent_changes_endpoint(agent_id: int, user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER))):
        """Agent 설정 변경 기록(2026-11-29, AI Agent 관점 Phase D) — 변경마다 전·후 결과물 지표와 판정. 권한은 설정 변경과 같다."""
        from hair_platform import agent_changes

        if conn.execute("SELECT 1 FROM agent_pool WHERE id = ?", (agent_id,)).fetchone() is None:
            raise HTTPException(status_code=404, detail="에이전트를 찾을 수 없습니다")
        return agent_changes.list_changes(conn, agent_id)

    @app.get("/api/agent-pool/{agent_id}/trend")
    def agent_trend_endpoint(agent_id: int, user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER))):
        """주별 품질 추이(2026-12-01, AI Native Phase M) — 최근 8주 결과물 수·승인률·자동 평가. 권한은 변경 기록과 같다."""
        from hair_platform import agent_changes

        if conn.execute("SELECT 1 FROM agent_pool WHERE id = ?", (agent_id,)).fetchone() is None:
            raise HTTPException(status_code=404, detail="에이전트를 찾을 수 없습니다")
        return agent_changes.weekly_trend(conn, agent_id)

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

    # Agent 테스트(2026-11-29, AI Agent 관점 Phase D) — 저장한 테스트 요청을 지금 설정으로 돌려 채점·비교(온보딩 전에도).
    _TEST_ERRORS = {"empty_prompt": (400, "테스트 요청 글을 입력하세요"),
                    "too_many_cases": (400, "테스트 요청은 에이전트마다 20개까지입니다"),
                    "no_cases": (400, "먼저 테스트 요청을 하나 이상 저장하세요"),
                    "test_running": (409, "이미 테스트가 진행 중입니다 — 끝난 뒤 다시 실행하세요"),
                    "agent_deprecated": (409, "오프보딩된 에이전트는 테스트할 수 없습니다"),
                    "bad_repeat": (400, "반복 횟수는 1~8회입니다")}

    def _test_error(exc: Exception):
        if isinstance(exc, LookupError):
            return HTTPException(status_code=404, detail="에이전트 또는 테스트 요청을 찾을 수 없습니다")
        code, detail = _TEST_ERRORS.get(str(exc), (400, str(exc)))
        return HTTPException(status_code=code, detail=detail)

    @app.get("/api/agent-pool/{agent_id}/tests")
    def get_agent_tests(agent_id: int, user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER))):
        from hair_platform import agent_tests

        if conn.execute("SELECT 1 FROM agent_pool WHERE id = ?", (agent_id,)).fetchone() is None:
            raise HTTPException(status_code=404, detail="에이전트를 찾을 수 없습니다")
        return {"cases": agent_tests.list_cases(conn, agent_id), "runs": agent_tests.list_runs(conn, agent_id)}

    @app.post("/api/agent-pool/{agent_id}/test-cases", status_code=201)
    def add_agent_test_case(agent_id: int, payload: dict = Body(...),
                            user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER))):
        from hair_platform import agent_tests

        words = payload.get("must_include") or []
        if isinstance(words, str):
            words = [w for w in words.replace("\n", ",").split(",")]
        try:
            return agent_tests.add_case(conn, user["id"], agent_id, str(payload.get("title") or ""),
                                        str(payload.get("prompt") or ""), [str(w) for w in words])
        except (LookupError, ValueError) as exc:
            raise _test_error(exc) from exc

    @app.delete("/api/agent-test-cases/{case_id}")
    def delete_agent_test_case(case_id: int, user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER))):
        from hair_platform import agent_tests

        try:
            agent_tests.delete_case(conn, user["id"], case_id)
        except LookupError as exc:
            raise _test_error(exc) from exc
        return {"deleted": case_id}

    @app.post("/api/agent-pool/{agent_id}/test-runs", status_code=202)
    def start_agent_test_run(agent_id: int, background_tasks: BackgroundTasks, payload: dict | None = Body(None),
                             user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER))):
        """실제 모델을 부르므로 비용이 든다. 쓰기·실행 도구는 테스트에서 실행하지 않는다. `repeat_k`(선택, 1~8) —
        요청마다 반복할 횟수(반복 벤치마크, EVD-03 — 비용도 그만큼 늘어난다)."""
        from hair_platform import agent_tests

        try:
            k = int((payload or {}).get("repeat_k") or 1)
        except (TypeError, ValueError):
            k = 0
        try:
            return {"run_id": agent_tests.start_run(conn, user["id"], agent_id, background_tasks=background_tasks, repeat_k=k)}
        except (LookupError, ValueError) as exc:
            raise _test_error(exc) from exc

    @app.patch("/api/agent-pool/{agent_id}/persona")
    def set_agent_persona(
        agent_id: int,
        payload: AgentPersonaConfig,
        user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER)),
    ):
        """사용자 요청(2026-10-20, "CrewAI 에이전트... goal, backstory...
        고급 에이전트 관리 기능") — `set_agent_tuning_config`와 같은
        권한(admin+manager, 비용 없는 설정 전용 엔드포인트).
        `agent_runtime.set_persona()` 참고."""
        try:
            saved = agent_runtime.set_persona(
                conn, agent_id, user["id"], **payload.model_dump(exclude_unset=True)
            )
        except ValueError as exc:
            if str(exc) == "agent_not_found":
                raise HTTPException(
                    status_code=404, detail="에이전트를 찾을 수 없습니다"
                ) from exc
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"id": agent_id, **saved}

    @app.patch("/api/agent-pool/{agent_id}/context-policy")
    def set_agent_context_policy(
        agent_id: int,
        payload: AgentContextPolicyUpdate,
        user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER)),
    ):
        """대화 컨텍스트 정책(2026-11-20) — 이 Agent를 `@멘션`했을 때의
        이전 대화/첨부 사용 덮어쓰기. `null`이면 스킬에서 계산(가장
        포괄적인 값)으로 되돌린다. 권한은 persona/tuning과 같다."""
        row = conn.execute("SELECT id FROM agent_pool WHERE id = ?", (agent_id,)).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="에이전트를 찾을 수 없습니다")
        conn.execute(
            "UPDATE agent_pool SET history_mode = ?, use_attachments = ? WHERE id = ?",
            (
                payload.history_mode,
                None if payload.use_attachments is None else int(payload.use_attachments),
                agent_id,
            ),
        )
        audit.record(
            conn,
            user["id"],
            "agent_context_policy_updated",
            "agent_pool",
            agent_id,
            after=payload.model_dump(),
        )
        conn.commit()
        return {
            "id": agent_id,
            "history_mode": payload.history_mode,
            "use_attachments": payload.use_attachments,
            "effective_context_policy": context_policy.for_agent(conn, agent_id),
        }

    @app.get("/api/agent-pool/{agent_id}/optimize-recommendation")
    def get_agent_optimize_recommendation(
        agent_id: int,
        user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER)),
    ):
        """사용자 요청(2026-10-18, "Agent의 목표, 기능, 입출력 등을 고려해
        가용한 LLM 모델에서 종류 및 설정 등을 최적화 setting 하는 admin
        기능") — 규칙 기반 1차 추천(비용 없음, `agent_optimizer.py`).
        저장은 하지 않는다 — admin이 검토 후 기존 모델/파인튜닝 저장
        버튼으로 직접 적용한다."""
        try:
            return agent_optimizer.recommend_for_agent(conn, agent_id)
        except ValueError as exc:
            raise HTTPException(
                status_code=404, detail="에이전트를 찾을 수 없습니다"
            ) from exc

    @app.post("/api/agent-pool/{agent_id}/optimize-recommendation/refine")
    def refine_agent_optimize_recommendation(
        agent_id: int,
        user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER)),
    ):
        """규칙 기반 추천을 LLM에게 검토·보정받는다 — **실제 LLM API를
        호출해 비용이 발생한다**(명시적으로 이 엔드포인트를 호출했을 때만).
        LLM이 레지스트리에 없는 모델을 환각하거나 잘못된 JSON을 내면
        규칙 기반 추천으로 안전하게 되돌아간다(`source` 필드로 구분)."""
        try:
            return agent_optimizer.refine_with_llm(conn, agent_id)
        except ValueError as exc:
            raise HTTPException(
                status_code=404, detail="에이전트를 찾을 수 없습니다"
            ) from exc

    @app.get("/api/agent-pool-optimization/recommendations")
    def list_agent_optimize_recommendations(
        user: sqlite3.Row = Depends(require_role(Role.ADMIN)),
    ):
        """ "모델 추천·최적화" 일괄 화면용 — 전체 Agent(deprecated 제외)의
        규칙 기반 추천을 한 번에 반환한다(비용 없음).

        사용자 요청(2026-11-02, "모델 관리 메뉴 영역은 관리자(admin)
        전용으로 변경") — "AI 에이전트 관리" 화면의 Agent별 "⚡ 최적화
        추천"(`GET /api/agent-pool/{id}/optimize-recommendation`)은
        manager도 그대로 쓸 수 있다(다른 엔드포인트, 영향 없음) — 이
        엔드포인트는 "모델 추천·최적화" 일괄 화면 전용이라 그 화면만
        admin 전용으로 좁힌다."""
        return agent_optimizer.recommend_all(conn)

    @app.post("/api/agent-pool/{agent_id}/tools/{tool_pool_id}", status_code=201)
    def link_agent_tool_endpoint(
        agent_id: int,
        tool_pool_id: int,
        user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER)),
    ):
        """Agent별로 skill 매칭과 무관하게 Tool Pool 항목을 하나 더 붙인다
        — 다음 `run_crew()`/`crewai_agent_generator()` 실행
        부터 반영된다."""
        from hair_platform import agent_change_requests

        if agent_change_requests.needs_approval(conn, user, agent_id):
            linked = conn.execute("SELECT 1 FROM agent_tool_links WHERE agent_id = ? AND tool_pool_id = ?", (agent_id, tool_pool_id)).fetchone()
            known = conn.execute("SELECT 1 FROM tool_pool WHERE id = ?", (tool_pool_id,)).fetchone()
            if known is not None and linked is None:
                request_id = agent_change_requests.request(conn, user["id"], agent_id, agent_change_requests.TOOL, {"tool_pool_id": tool_pool_id})
                return {"agent_id": agent_id, "tool_pool_id": tool_pool_id, "pending_request_id": request_id}
        try:
            pool_registry.link_agent_tool(conn, user["id"], agent_id, tool_pool_id)
        except ValueError as exc:
            detail = (
                "에이전트를 찾을 수 없습니다"
                if str(exc) == "agent_not_found"
                else "도구를 찾을 수 없습니다"
            )
            raise HTTPException(status_code=404, detail=detail) from exc
        from hair_platform import agent_ownership

        warning = (f"자율 등급을 올린 지 {agent_ownership.SCOPE_FREEZE_DAYS}일 안에 도구를 더 붙였습니다 — 문제가 생기면 원인을 가리기 "
                   "어려우니 결과를 눈여겨보세요(월간 포트폴리오에 표시됩니다)") if agent_ownership.widened_both(conn, agent_id) else None
        return {"agent_id": agent_id, "tool_pool_id": tool_pool_id, "warning": warning}

    @app.delete("/api/agent-pool/{agent_id}/tools/{tool_pool_id}")
    def unlink_agent_tool_endpoint(
        agent_id: int,
        tool_pool_id: int,
        user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER)),
    ):
        pool_registry.unlink_agent_tool(conn, user["id"], agent_id, tool_pool_id)
        return {"agent_id": agent_id, "tool_pool_id": tool_pool_id}

    def _latest_test(agent_id: int) -> dict:
        from hair_platform import agent_tests

        return agent_tests.latest(conn, agent_id)

    @app.post("/api/agent-pool/{agent_id}/onboard")
    def onboard_agent(
        agent_id: int, payload: dict | None = Body(None), user: sqlite3.Row = Depends(require_role(Role.ADMIN))
    ):
        """Agent 온보딩 승인(Admin 전용). 승인 후 검색에 노출된다.

        배치 전 하한선(2026-12-17, 운영 표준 ACC-02·SEC-01) — ① 책임자(쓰는 중인 계정)가 없으면 승인하지 않는다.
        ② 표준 보안 시나리오를 돌려 통과하지 않았으면 승인하지 않는다. 다만 보안 점검을 다른 방식(외부 스캔·표준
        체크리스트)으로 했다면 그 사실을 `reason`에 적어 승인할 수 있다 — 생략이 아니라 방식을 줄인 것이므로 기록에 남긴다."""
        from hair_platform import agent_ownership, agent_tests

        agent = conn.execute(
            "SELECT * FROM agent_pool WHERE id = ?", (agent_id,)
        ).fetchone()
        if agent is None:
            raise HTTPException(status_code=404, detail="에이전트를 찾을 수 없습니다")
        if not agent_ownership.can_own(conn, agent["owner_user_id"]):
            raise HTTPException(status_code=400, detail="책임자가 없는 에이전트는 배치할 수 없습니다 — 먼저 책임자(쓰는 중인 계정)를 정하세요")
        reason = str((payload or {}).get("reason") or "").strip()
        sec = agent_tests.security_status(conn, agent_id)
        if not sec["ok"] and not reason:
            raise HTTPException(status_code=400, detail=f"배치 전 보안 점검이 끝나지 않았습니다({sec['now']}) — 테스트 탭에서 표준 보안 "
                                                        "시나리오를 돌리거나, 다른 방식으로 점검했다면 그 내용을 이유로 적으세요")
        # 수습부터 시작한다(2026-12-17, LCY-03·04) — 자동 실행이었다면 '검토 후 사용'으로 내려 둔다.
        conn.execute(
            "UPDATE agent_pool SET status = 'active', probation_since = datetime('now'), "
            "autonomy = CASE WHEN autonomy = 'auto' THEN 'review' ELSE autonomy END WHERE id = ?", (agent_id,)
        )
        audit.record(
            conn,
            user["id"],
            # 오프보딩한 에이전트를 다시 쓰기(2026-12-01) — 같은 경로지만 기록은 구분한다.
            "agent_reactivated" if agent["status"] == "deprecated" else "agent_onboarded",
            "agent_pool",
            agent_id,
            before={"status": agent["status"]},
            # 승인할 때의 최근 테스트(2026-11-29, AI Agent 2차 Phase C) — 무엇을 보고 승인했는지 남긴다.
            after={"status": "active", "latest_test": _latest_test(agent_id), "security": sec["now"],
                   **({"security_reason": reason[:300]} if not sec["ok"] else {})},
        )
        conn.commit()
        return {"id": agent_id, "status": "active", "probation": True, "warning": agent_ownership.missing_benchmark(conn, agent_id)}

    @app.post("/api/agent-pool/{agent_id}/end-probation")
    def end_agent_probation(agent_id: int, payload: dict | None = Body(None), user: sqlite3.Row = Depends(get_current_user)):
        """수습 종료(LCY-03) — 사람이 결재한 결과물 연속 n건 무오류(일반 30·고위험 60)를 채운 뒤 관리자가."""
        from hair_platform import agent_ownership

        try:
            return agent_ownership.end_probation(conn, user, agent_id, str((payload or {}).get("reason") or ""))
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except LookupError as exc:
            raise HTTPException(status_code=404, detail="에이전트를 찾을 수 없습니다") from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/agent-pool/{agent_id}/deprecate")
    def deprecate_agent(
        agent_id: int, payload: dict | None = Body(None), user: sqlite3.Row = Depends(require_role(Role.ADMIN))
    ):
        """Agent 오프보딩(Admin 전용). 이후 검색에서 제외된다. 책임자 본인은 퇴역시킬 수 없다(ACC-03)."""
        from hair_platform import agent_ownership

        try:
            return agent_ownership.deprecate(conn, user, agent_id, str((payload or {}).get("reason") or ""))
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except LookupError as exc:
            raise HTTPException(status_code=404, detail="에이전트를 찾을 수 없습니다") from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.delete("/api/agent-pool/{agent_id}")
    def delete_agent_endpoint(
        agent_id: int, user: sqlite3.Row = Depends(require_role(Role.ADMIN))
    ):
        """사용자 요청(2026-09-28) — AI 에이전트 레코드를 그 아래 지식
        색인·도구 연결까지 전부 지운다(오프보딩은 상태만 바꿀 뿐 지우지는
        않는다 — 이건 진짜 삭제). `confirmed` 배정이 있으면 막는다."""
        try:
            data_admin.delete_agent(conn, user["id"], agent_id)
        except ValueError as exc:
            raise HTTPException(
                status_code=404, detail="에이전트를 찾을 수 없습니다"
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
        return {"id": agent_id, "deleted": True}

    @app.post("/api/agent-pool/{agent_id}/performance")
    def set_agent_performance_score(
        agent_id: int,
        payload: PerformanceScoreRequest,
        user: sqlite3.Row = Depends(require_role(Role.ADMIN)),
    ):
        """Agent 성과 점수(사람이 아니므로 동의 불필요)."""
        performance.set_agent_performance(conn, agent_id, payload.score)
        audit.record(
            conn,
            user["id"],
            "agent_performance_recorded",
            "agent_pool",
            agent_id,
            after={"score": payload.score},
        )
        conn.commit()
        return {"id": agent_id, "performance_score": payload.score}

    @app.post("/api/agent-pool/{agent_id}/cost")
    def set_agent_cost(
        agent_id: int,
        payload: CostUpdateRequest,
        user: sqlite3.Row = Depends(require_role(Role.ADMIN)),
    ):
        """Agent 비용 수동 입력(1차 범위)."""
        cost.set_agent_cost(conn, agent_id, payload.cost_estimate)
        audit.record(
            conn,
            user["id"],
            "agent_cost_updated",
            "agent_pool",
            agent_id,
            after={"cost_estimate": payload.cost_estimate},
        )
        conn.commit()
        return {"id": agent_id, "cost_estimate": payload.cost_estimate}

    @app.put("/api/agent-pool/{agent_id}/budget")
    def set_agent_budget(
        agent_id: int,
        payload: AgentBudgetRequest,
        user: sqlite3.Row = Depends(require_role(Role.ADMIN)),
    ):
        """에이전트별 한 달 AI 비용 한도(2026-12-29, 세분화된 한도 — `ai_budget.py`). `monthly_budget_usd: null`이면
        한도를 지운다. 넘으면 그 에이전트의 다음 AI 호출부터 막힌다(`ai_budget.check`)."""
        from hair_platform import ai_budget

        try:
            return ai_budget.set_agent_budget(conn, user["id"], agent_id, payload.monthly_budget_usd)
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.patch("/api/agent-pool/{agent_id}/name")
    def set_agent_name(
        agent_id: int,
        payload: AgentNameUpdate,
        user: sqlite3.Row = Depends(require_role(Role.ADMIN, Role.MANAGER)),
    ):
        """사용자 요청(2026-10-13, "AI Agent에도 이름을 지정하고... 호출시
        (채팅 포함)에도 활용될 수 있도록 개선") — `role_name`은 생성
        당시 역할이라 같은 역할의 Agent가 여럿이면 구분이 안 됐다.
        비용/성과점수(admin 전용)와 달리 이건 human_pool의 역할·스킬
        수정과 같은 "정상 운영 업무"라 admin+manager 둘 다 허용한다
        (사람 인력 쪽과의 권한 비대칭 방지). 빈 문자열/공백은 이름
        지우기(다시 role_name 표시로 복귀)로 정규화한다."""
        row = conn.execute(
            "SELECT id FROM agent_pool WHERE id = ?", (agent_id,)
        ).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="에이전트를 찾을 수 없습니다")
        name = (payload.name.strip() if payload.name else "") or None
        conn.execute("UPDATE agent_pool SET name = ? WHERE id = ?", (name, agent_id))
        audit.record(
            conn,
            user["id"],
            "agent_name_updated",
            "agent_pool",
            agent_id,
            after={"name": name},
        )
        conn.commit()
        return {"id": agent_id, "name": name}
