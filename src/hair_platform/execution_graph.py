"""LangGraph 기반 파이프라인 실행 엔진 — 사용자 요청(2026-11-18, "대화,
업무 배정에서 skill, tool, agent, 파이프라인 등을 공고하게 실행시키고...
에이전틱 실행엔진 개념을 도입하려고 해" → 조사+제안 → "langgraph +
langgraph-checkpoint-sqlite 신규 의존성 추가 방향으로 설계를 구체화하고
진행해줘") 1단계 구현.

**왜 LangGraph 코어만 채택했는지** — `pipeline_runtime.py`의 단계별
실행은 사실상 수작업으로 짠 상태 머신(재시도/에스컬레이션을 if문으로
직접 구현)인데, 체크포인트가 전혀 없어 서버가 죽으면(이번 세션에만
`conversation_jobs`가 "running"에 40분 넘게 멈춘 사고가 2번 있었음—
같은 범주의 문제가 파이프라인에도 있다) 그 실행은 영원히 고아가
된다. LangGraph의 그래프+조건부 엣지+SQLite 체크포인터는 바로 이
문제(상태 머신 자체의 신뢰성)를 해결하는 전용 도구라 코어만 가져왔다
— LangChain의 LLM 래퍼/에이전트 추상화는 전혀 안 쓴다. 단계의 에이전트 실행은
`stage_runner.run_stage_agents()`(직접 호출 엔진 `team_runtime`)·`plan_merge`를 그대로 쓴다(중복 구현 없음).

**범위(2단계, 2026-11-18 "진행해줘") — 기능 폭을 넓혔다**:
- `single`/`sequential_relay` 모드(여전히 `parallel_delegated`는 제외 —
  이유는 1단계와 동일, 외부 조사로 확인한 CrewAI hierarchical 모드의
  신뢰성 문제).
- `self_review` 티어(마지막 자동 재시도에서 자가검토), Task 전체
  `max_retry_budget`(`dashboard.task_retry_summary()` 재사용), 실행 중
  `cancel_requested` 확인, 사람 반려 사유(`decision_reason`) 재주입.
- **읽기 쪽 호환성** — 기존 `deliverables`/`agent_evaluations`/
  `approvals`/`pipeline_runs.current_stage_seq`를 전부 기존과 똑같이
  기록한다. 그래서 Task 협업 워크스페이스·결재함(`GET /api/approvals`)
  ·파이프라인 진행률 화면이 이 엔진으로 실행된 결과도 **수정 없이**
  그대로 보여준다.
- **아직 제외한 것**: `requirements_traceability`/`delegation_check`
  Gate(parallel_delegated 전용이라 모드 자체가 빠지면서 자연히 범위 밖).

**3단계(2026-11-18 "다음 개선 진행해줘") — 실제 라이브 엔드포인트 연결**:
- `pipeline_runs.engine`(기본 `'legacy'`) — `run_pipeline_graph()`가
  시작하는 즉시 `'graph'`로 표시한다. `app.py`의 `decide_approval()`은
  `subject_type == 'pipeline_run_stage'`를 처리할 때 이 플래그로
  분기한다 — `'graph'`면 `resume_pipeline_graph_from_approval()`을
  불러 실제로 `interrupt()`를 재개시키고, 아니면 기존 `pipeline_
  runtime.resolve_stage_decision()`(DB 컬럼을 직접 조작하는 상태
  머신 전제)을 그대로 쓴다 — 두 "진실의 원천"을 섞어 호출하면 충돌
  하므로 반드시 분기해야 한다.
- `POST /api/tasks/{task_id}/execute-pipeline`의 `use_graph_engine:
  bool`(기본 `False`, `models.PipelineExecuteRequest`) — admin/manager
  가 opt-in으로 이 엔진을 켤 수 있는 실제 진입점. 템플릿이
  `parallel_delegated` 단계를 포함하면 run 생성 직후 즉시 취소하고
  400을 돌린다(고아 run을 안 남김).
- **체크포인터 생애주기(실측으로 잡은 버그)** — `:memory:` DB(개발/
  테스트 기본값)에서 매 호출마다 새 `SqliteSaver(":memory:")`를 열면
  SQLite의 `:memory:`는 커넥션마다 완전히 분리된 별개 DB라, 시작
  시점에 멈춘 체크포인트를 재개 시점이 영원히 못 찾는다(파일 기반은
  같은 파일이라 원래부터 문제없었음). `get_checkpointer(conn)`이
  메인 `conn` 인스턴스당 체크포인터를 하나만 열어 캐시·재사용한다
  (`app.state.db`가 메인 커넥션 하나를 공유하는 것과 같은 원리) —
  `run_pipeline_graph_job()`/`resume_pipeline_graph_from_approval()`
  둘 다 이 함수를 통해서만 체크포인터를 얻는다. `langgraph` 관련
  import는 전부 함수 안에서 지연 로드한다(`graph` extra가 선택적
  의존성이라 — 그래프 엔진 run이 하나도 없는 배포에서는 이 import
  자체가 안 일어나야 한다).

**검증된 핵심 가치**: 서버 프로세스를 완전히 종료하고 재시작해도
(`SqliteSaver`가 파일에 체크포인트를 남김) 중단된 지점부터 정확히
재개된다 — `tests/unit/test_execution_graph.py`의 크래시-재개 테스트가
실제로 커넥션을 닫고 새로 열어 이를 재현·확인한다. 실제 HTTP
엔드포인트(`execute-pipeline` → Gate 실패로 에스컬레이션 → 실제
`POST /api/approvals/{id}/decide`로 승인 → 완료)로 이어지는 전체
경로도 `test_live_trigger_and_approval_decide_bridges_to_graph_engine`
으로 종단 검증했다."""

from __future__ import annotations

import json
import sqlite3
import threading
from typing import Literal, TypedDict

from langchain_core.runnables import RunnableConfig
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt

from hair_platform import (
    agent_evaluation,
    approval_assist,  # 위험 기반 결재(2026-11-27)
    approvals,
    audit,
    dashboard,
    deliverables,
    diagnostics,
    evaluation_reports,  # 리포트 토큰을 저장에서 뺀다(2026-11-25)
    llm_usage,  # 업무 맥락별 사용량(2026-11-23, P2-11)
    presentation_deck,
    process_learning,  # 배운 점(2026-11-27)
)
from hair_platform import pipeline_runtime as pr


class PipelineGraphState(TypedDict):
    run_id: int
    task_id: int
    actor_id: int
    pipeline_template_id: int
    seq_orders: list[int]
    seq_index: int
    base_input: str
    retry_feedback: str
    attempt: int
    gate_scores: dict | None
    stage_output: str | None
    passed: bool | None
    needs_human: bool | None
    # 버그 수정(구현 직후 자체 테스트 중 발견) — `_node_run_stage()`가
    # 반환 dict에 이 3개 키를 넣어뒀는데 TypedDict 스키마에 선언을
    # 안 해뒀더니, LangGraph가 노드 간 상태 전달(채널 병합)에서 이
    # 키들을 안정적으로 안 넘겨 재시도 라우팅(`_route_after_stage()`가
    # `state["_stage_max_retry"]`를 읽음)이 조용히 틀리게 동작했다
    # (재시도 없이 곧장 다음 단계로 넘어감 — 실제 재현해 잡음). 노드가
    # 반환하는 모든 키는 반드시 TypedDict에 선언돼 있어야 한다는 게
    # 이번에 확인한 핵심 교훈.
    stage_max_retry: int | None
    stage_row_id: int | None
    stage_name: str | None
    # 2단계(2026-11-18, "진행해줘") 추가 — 실행 중 취소 여부(사람이
    # `pipeline_runs.cancel_requested`를 세운 경우)와, Task 전체
    # `max_retry_budget` 소진 여부(단계 내 `max_retry`가 남아 있어도
    # 재시도를 막아야 하는지) — 둘 다 라우팅 결정에 쓰여 TypedDict에
    # 선언해야 한다(위 교훈 참고).
    cancelled: bool | None
    # 반려된 단계가 시도 한도를 다 써서 실행을 끝냈는지(2026-11-29, 두 엔진 비교에서 발견 — 라우팅에 쓰여 선언한다).
    rejected_final: bool | None
    budget_exceeded: bool | None


def _ordered_seq_orders(conn: sqlite3.Connection, template_id: int) -> list[int]:
    rows = conn.execute(
        "SELECT seq_order FROM pipeline_stages WHERE pipeline_template_id = ? "
        "ORDER BY seq_order",
        (template_id,),
    ).fetchall()
    return [r["seq_order"] for r in rows]


def _node_run_stage(state: PipelineGraphState, config) -> dict:
    conn: sqlite3.Connection = config["configurable"]["conn"]
    run_id = state["run_id"]

    # 2단계(2026-11-18, "진행해줘") — 실행 중 취소 확인. `pipeline_
    # runtime.py`와 동일하게, 이미 시작된 Crew 호출 자체를 끊지는
    # 않고(더 큰 작업) 비용이 드는 다음 호출 직전(단계 시작 시점)
    # 에서만 멈춘다.
    run = conn.execute("SELECT * FROM pipeline_runs WHERE id = ?", (run_id,)).fetchone()
    if run["cancel_requested"]:
        conn.execute(
            "UPDATE pipeline_runs SET status = 'cancelled', finished_at = datetime('now') "
            "WHERE id = ?",
            (run_id,),
        )
        audit.record(
            conn, state["actor_id"], "pipeline_run_cancelled", "pipeline_runs", run_id
        )
        conn.commit()
        return {"cancelled": True}

    stage = conn.execute(
        "SELECT * FROM pipeline_stages WHERE pipeline_template_id = ? AND seq_order = ?",
        (state["pipeline_template_id"], state["seq_orders"][state["seq_index"]]),
    ).fetchone()
    # 비교 실행(2026-11-29, AI Native 프로세스 혁신 Phase D — `process_experiments`) — 이 실행이 변경안 쪽이면 바뀐 값으로
    from hair_platform import process_experiments, run_versions

    stage = run_versions.pin(conn, state["run_id"], stage)  # 시작할 때 설정으로(2026-11-30) — 바꾼 설정은 다음 실행부터
    stage = process_experiments.apply(conn, state["run_id"], stage)

    # 사람 작업 단계(2026-11-29, AI Native 프로세스 혁신 Phase B — `human_steps`) — 사람 작업을 열고 멈춘다. 맡은 사람이 완료하면
    # 이 노드가 처음부터 다시 돌아(LangGraph 재개) 같은 작업을 찾고, 그 결과를 단계 산출물로 남겨 다음 단계로 간다.
    if stage["mode"] == "human":
        from hair_platform import human_steps

        run_row = conn.execute("SELECT * FROM pipeline_runs WHERE id = ?", (state["run_id"],)).fetchone()
        task = human_steps.open_task(conn, run_row, stage, state["attempt"], state["base_input"])
        interrupt({"run_id": state["run_id"], "human_step_id": task["id"], "stage_name": stage["name"]})
        done = human_steps.task_view(conn, task["id"])
        if done["status"] != "done":
            raise RuntimeError(f"human_step_not_done:{task['id']}")
        row_id = human_steps.record_stage_row(conn, done)
        final = human_steps.ask_final_approval(conn, done, row_id)
        conn.execute("UPDATE pipeline_runs SET status = 'running' WHERE id = ?", (state["run_id"],))
        conn.commit()
        return {"stage_output": done["output"], "gate_scores": {}, "passed": True, "needs_human": final,
                "attempt": state["attempt"], "retry_feedback": "", "stage_row_id": row_id,
                "stage_max_retry": stage["max_retry"], "stage_name": stage["name"], "cancelled": False,
                "budget_exceeded": False}  # type: ignore[return-value]

    stage_agents = conn.execute(
        "SELECT * FROM pipeline_stage_agents WHERE stage_id = ? ORDER BY seq_order, id",
        (stage["id"],),
    ).fetchall()
    agent_ids = [pr._resolve_role_agent_id(conn, a["role_name"]) for a in stage_agents]

    # 검토 단계(2026-12-10, `stage_checks`) — 요구사항·검토할 결과물·실제로 실행해 본 결과를 함께 준다. 예전엔 바로 앞 단계의
    # 글만 받아, 시험 단계가 검토서만 보고 정작 시험할 코드를 못 보거나 요구사항 없이 검토했다.
    review = pr.is_review_stage(stage)
    check_input = ""
    if review:
        from hair_platform import stage_checks

        check_input = stage_checks.context(conn, state["run_id"], stage, state["base_input"])
    else:  # 만드는 단계 — 앞 단계들의 자료를 함께(2026-12-10, `run_memory`)
        from hair_platform import run_memory

        check_input = run_memory.context(conn, state["run_id"], stage, state["base_input"],
                                         run_memory.budget_chars(conn, *pr._resolve_stage_llm(conn, stage)))
        from hair_platform import org_knowledge  # 조직 지식(2026-12-10) — 요구사항·조사·계획 단계에

        known = org_knowledge.stage_context(conn, run_id, stage, state["task_id"], state["actor_id"], agent_ids,
                                            *pr._resolve_stage_llm(conn, stage))
        check_input = "\n\n".join(x for x in (known, check_input) if x)
    # 여러 사람이 이어 쓰는 검토 단계는 마지막 사람만 판정을 쓴다
    verdict_note = pr.verdict_instruction(stage)  # 검토 단계는 '## 판정' 형식(2026-12-09, H2)
    if review:  # 지적 목록(2026-12-10) — 다시 검토할 때는 지난 지적의 해결 여부부터
        from hair_platform import review_findings

        versions = [r[0] for r in conn.execute(
            "SELECT prs.output FROM pipeline_run_stages prs JOIN pipeline_stages ps ON ps.id = prs.stage_id WHERE prs.pipeline_run_id = ? AND "
            "ps.is_primary_deliverable = 1 AND ps.seq_order < ? AND prs.status IN ('passed', 'approved') ORDER BY prs.id DESC LIMIT 2",
            (state["run_id"], stage["seq_order"]))]
        verdict_note += review_findings.instruction(review_findings.previous(conn, state["run_id"], stage["id"]),
                                                    review_findings.changes(versions[1], versions[0]) if len(versions) == 2 else "")
    else:
        from hair_platform import stage_checks

        verdict_note += stage_checks.requirements_note(stage)
    relay = stage["mode"] == "sequential_relay"
    # 필수 도구 자동 선호출(2026-12-25, 파이프라인 품질 테스트 실측 — 계약서 1차 검토·채용 공고 파이프라인
    # 둘 다 "반드시 호출하라"는 지시에도 로컬 모델이 끝내 호출하지 않아 반려됐다) — 입력이 텍스트 한
    # 필드뿐인 필수 도구는 모델이 부르길 기다리지 않고 미리 실행해 결과를 그대로 끼워 넣는다.
    auto_tool_note = pr.auto_call_single_text_tools(conn, state["run_id"], stage, state["attempt"], state["base_input"])
    stage_instructions = (
        pr.plain_document_note(conn, stage, state["task_id"]) + pr.grounding_note() + auto_tool_note
        + (check_input + "\n\n" if check_input else "") + stage["instructions"] + ("" if relay else verdict_note)
        + process_learning.lessons_prompt(conn, stage["id"]) + state["retry_feedback"]
    )
    combined_base = (
        f"{state['base_input']}\n\n{stage_instructions}"
        if stage_instructions
        else state["base_input"]
    )
    if stage["mode"] == "sequential_relay":
        task_descriptions = [
            combined_base
            + (
                f"\n\n[이 단계에서 당신의 구체적 역할] {a['instructions']}"
                if a["instructions"]
                else ""
            )
            + (verdict_note if i == len(stage_agents) - 1 else "")
            for i, a in enumerate(stage_agents)
        ]
    else:  # single
        task_descriptions = [combined_base]

    # 2단계 — self_review 티어. "이 단계의 마지막 자동 재시도"일 때만
    # 켠다 — 일반 재시도보다 한 단계 더 꼼꼼한 자가검토를 사람에게
    # 올리기 전 마지막으로 시도한다(`pipeline_runtime.py`의 로드맵
    # 6번과 동일한 설계). 이 엔진은 parallel_delegated를 이미 제외해
    # process가 항상 "sequential"이라, 원본의 구조적 비호환 가드가
    # 필요 없다(항상 호환).
    # 검토 단계에는 붙이지 않는다(2026-12-10) — "초안을 고친 최종본만, 검토 의견은 쓰지 않는다"는 지시라, #21의 코드 검증·QA가
    # 검토 대신 코드를 다시 써 냈다.
    use_self_review = state["attempt"] == stage["max_retry"] and not review
    if use_self_review:
        last_try_notice = (
            "\n\n[마지막 자동 재시도] 이번이 자동 재시도의 마지막 기회입니다 — "
            "스스로 작성한 초안을 원 요구사항과 한 줄씩 대조해 빠지거나 "
            "깨진 부분을 반드시 수정하세요. 이번에도 기준을 충족하지 못하면 "
            "사람에게 결재 요청이 올라갑니다."
        )
        task_descriptions = [d + last_try_notice for d in task_descriptions]

    expected_outputs = [stage["expected_output"]] * len(agent_ids)
    stage_provider, stage_model = pr._resolve_stage_llm(conn, stage)

    # 진행 표시(2026-11-24, P0-2 파이프라인 진행률) — 단계 시작 시각·지금 하는 일·작성 중 미리보기를
    # 실행 행에 남긴다(`stage_progress`).
    with pr.stage_progress(conn, state["run_id"], stage, state["attempt"]):
        if stage["mode"] == "plan_merge":
            # 계획 분담(2026-11-23, P2-9) — 기존 엔진과 같은 `plan_merge.run()`. 병합본이 단계 산출물.
            from hair_platform import plan_merge

            lead_name = stage["lead_role_name"]
            result = plan_merge.run(
                conn,
                {"agent_id": pr._resolve_role_agent_id(conn, lead_name), "role_name": lead_name, "instructions": ""},
                [{"agent_id": aid, "role_name": a["role_name"], "instructions": a["instructions"]}
                 for a, aid in zip(stage_agents, agent_ids, strict=False) if a["role_name"] != lead_name],
                combined_base,
                state["actor_id"],
                expected_output=stage["expected_output"],
                provider=stage_provider,
                model=stage_model,
                eval_task_type=agent_evaluation.eval_task_type_for(stage["output_content_type"]),
            )
        else:
            # 두 엔진 공통 단계 실행기(2026-11-25, P1-7 — `stage_runner.py`).
            from hair_platform import stage_runner

            result = stage_runner.run_stage_agents(
                conn,
                stage,
                agent_ids,
                task_descriptions,
                state["actor_id"],
                process="sequential",
                provider=stage_provider,
                model=stage_model,
                expected_outputs=expected_outputs,
                self_review=use_self_review,
                eval_task_type=agent_evaluation.eval_task_type_for(stage["output_content_type"]),
            )

    # 산출물 조립·언어 교정·채점·통과 판정 — classic 엔진과 같은 함수(2026-11-25 공통화).
    stage_output, author_agent_id, retrieved_context = pr.assemble_stage_output(stage, result, agent_ids[-1])
    # 근거 자료(2026-12-09, 평가 개선 H4) — 요청·앞 단계 산출물(`base_input`)·관리자가 쓴 단계 지시문·도구 결과만. 재시도
    # 의견·검토 의견·배운 점은 시스템이 만든 글이라 뺀다 — 검토자가 "35%는 근거가 없다"고 짚은 글이 근거에 들어가면, 다시 쓴
    # 결과물의 같은 35%가 "근거 있음"으로 통과했다.
    evidence = "\n\n".join(filter(None, [state["base_input"], check_input, stage["instructions"], result.get("tool_evidence")]))
    stage_output = pr.repair_stage_language(
        conn, stage_output, stage_provider, stage_model, state["actor_id"], evidence=evidence,
    )
    gate_scores, passed = pr.score_stage_output(
        conn, state["run_id"], stage, result, stage_output,
        evidence,
        attempt=state["attempt"],
    )

    task_row = conn.execute(
        "SELECT max_retry_budget, requires_human_judgment, full_approval_line FROM tasks WHERE id = ?",
        (state["task_id"],),
    ).fetchone()
    # 중요한 업무는 최종본(마지막 단계)도 결재한다(2026-12-11) — 보통 업무의 최종본은 요청한 사람의 확인으로 끝난다
    important_final = bool(task_row is not None and task_row["full_approval_line"] and state["seq_index"] == len(state["seq_orders"]) - 1)
    always_human = important_final or bool(task_row is not None and task_row["requires_human_judgment"])
    needs_human_on_pass = bool(
        stage["requires_human_approval"]
        or always_human
        or pr.needs_human_for_gates(gate_scores)  # 막힌 쓰기 도구·점검기와 검토 판정 불일치
    )
    # 낮은 위험 자동 승인(2026-11-27, 3단계 — `pipeline_runtime`과 같은 판정).
    auto_risk = None
    if passed and needs_human_on_pass:
        auto_risk = approval_assist.auto_approval_check(
            conn, stage, always_human, gate_scores,
            pr.needs_human_for_gates(gate_scores),
            stage_output=stage_output,
        )
        if auto_risk is not None and not auto_risk.get("sample"):
            needs_human_on_pass = False

    attempt = state["attempt"]
    if passed and not needs_human_on_pass:
        row_status = "passed"
    elif passed and needs_human_on_pass:
        # 기존 엔진과 같이 '통과'로 남긴다(2026-11-29, 두 엔진 전체 비교에서 발견 — 예전엔 'running'으로 남아 결재를 기다리는
        # 동안 진행 카드에 "진행 중"으로 보였다). 결재 대기는 실행 상태(paused_for_approval)와 결재 건으로 나타난다.
        row_status = "passed"
    elif attempt < stage["max_retry"]:
        row_status = "failed_retrying"
    else:
        row_status = "escalated"

    cur = conn.execute(
        "INSERT INTO pipeline_run_stages "
        "(pipeline_run_id, stage_id, attempt, status, output, gate_scores, tcr, retrieved_context) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (
            run_id,
            stage["id"],
            attempt,
            row_status,
            stage_output,
            json.dumps(evaluation_reports.public(gate_scores), ensure_ascii=False),  # 내부 항목(리포트 토큰) 제외
            result["tcr"],
            retrieved_context,  # 지식 인용 확인의 근거(KNW-02, 2026-12-20)
        ),
    )
    stage_row_id = cur.lastrowid
    pr.record_stage_started_at(conn, run_id, stage_row_id)
    assert stage_row_id is not None
    # 조건부 승인 구조화 저장(2026-12-26, D2) — 검토자가 조건부로 승인한 사항을 노란 배지(결재 화면)
    # 말고도 추적할 수 있게 남긴다. `verdict["passed"]`가 참일 때만(엄격 검토로 되돌려졌으면 조건이
    # 아니라 반려라 여기 넣지 않는다 — `_stage_flag(stage, "strict_review")` 분기 참고).
    review_verdict = gate_scores.get("review_verdict")
    if isinstance(review_verdict, dict) and review_verdict.get("conditional") and review_verdict.get("passed") \
            and review_verdict.get("note"):
        from hair_platform import stage_conditions

        stage_conditions.record(conn, pipeline_run_id=run_id, run_stage_id=stage_row_id,
                                task_id=state["task_id"], stage_name=stage["name"], note=review_verdict["note"])
    if auto_risk is not None:
        if auto_risk.get("sample"):
            approval_assist.mark_sampled(conn, stage, stage_row_id, auto_risk)
        else:
            approval_assist.record_auto_approval(conn, state["actor_id"], stage, stage_row_id, auto_risk)

    # 2단계 — Task 전체 재시도 예산(`pipeline_runtime.py`의 로드맵
    # 9번과 동일). `dashboard.task_retry_summary()`는 방금 위에서
    # 커밋 전 INSERT한 이 시도 자신의 행도 같은 커넥션·같은(아직
    # 커밋 전) 트랜잭션 안에서 바로 보인다 — 그래서 "이번 시도까지
    # 포함한 총 재시도 수"가 예산을 넘겼으면, 단계 내 `max_retry`가
    # 아직 남아 있어도(`attempt < max_retry`) 재시도 대신 바로
    # 에스컬레이션으로 덮어쓴다(원본과 동일한 순서 — 원본도 INSERT
    # 먼저, 예산 체크는 그다음).
    budget_exceeded = False
    if (
        row_status == "failed_retrying"
        and task_row is not None
        and task_row["max_retry_budget"] is not None
    ):
        retries_so_far = dashboard.task_retry_summary(conn, state["task_id"])[
            "total_retries"
        ]
        budget_exceeded = retries_so_far >= task_row["max_retry_budget"]
        if budget_exceeded:
            row_status = "escalated"
            conn.execute(
                "UPDATE pipeline_run_stages SET status = 'escalated' WHERE id = ?",
                (stage_row_id,),
            )
    conn.commit()

    # 2단계 — 읽기 쪽 호환성: 통과한 단계는 기존과 똑같이 `deliverables`
    # 행을 남긴다(Task 협업 워크스페이스가 이걸로 결과를 보여줌).
    # 승인이 필요 없으면 통과 자체가 승인('approved'), 필요하면
    # 'pending_review'로 올라간다 — `pipeline_runtime.py`와 동일.
    deliverable_id = None
    if passed:
        deliverable_status = "pending_review" if needs_human_on_pass else "approved"
        cur2 = conn.execute(
            "INSERT INTO deliverables (task_id, author_type, author_id, content, "
            "content_type, status) VALUES (?, 'agent', ?, ?, ?, ?)",
            (
                state["task_id"],
                author_agent_id,
                # HAIR 덱(2026-11-20) — `pipeline_runtime`과 동일. 발표자료를 요청하지 않은 글에 덱이 섞였으면 글을 남긴다(2026-12-10).
                *presentation_deck.finalize_with_type(
                    pr.document_body(conn, stage, state["task_id"], stage_output), stage["output_content_type"],
                    presentation_deck.options_for_task(conn, state["task_id"]),  # 발표자료 옵션(2026-12-08)
                ),
                deliverable_status,
            ),
        )
        deliverable_id = cur2.lastrowid
        assert deliverable_id is not None
        agent_evaluation.record_evaluation(conn, deliverable_id, gate_scores, result["tcr"], result.get("meta"))
        conn.execute(
            "UPDATE pipeline_run_stages SET deliverable_id = ?, finished_at = datetime('now') "
            "WHERE id = ?",
            (deliverable_id, stage_row_id),
        )
        conn.commit()

    # 2단계 — 읽기 쪽 호환성: 결재함(`GET /api/approvals`)이 실제로
    # 보여주려면 진짜 `approvals` 행이 있어야 한다. 에스컬레이션과
    # "통과했지만 승인 필요" 둘 다 같은 체인 생성 함수를 쓴다(원본과
    # 동일). 결재함의 승인/반려는 `routes_approvals`가 job `conversation.resume_graph_from_approval`
    # → `resume_pipeline_graph_from_approval_with_callback()`로 이 그래프의 `interrupt()`를 재개한다(3단계에서 연결 —
    # 예전 주석의 "다음 단계"는 끝났다, 2026-11-29 정정).
    if row_status == "escalated":
        approvals.create_approval_chain(
            conn, state["actor_id"], "pipeline_run_stage", stage_row_id
        )
        audit.record(
            conn,
            state["actor_id"],
            "pipeline_stage_escalated",
            "pipeline_run_stage",
            stage_row_id,
            after={
                "attempt": attempt,
                "gate_scores": evaluation_reports.public(gate_scores),
                "retry_budget_exceeded": budget_exceeded,
            },
        )
        conn.commit()
    elif passed and needs_human_on_pass:
        approvals.create_approval_chain(
            conn, state["actor_id"], "pipeline_run_stage", stage_row_id
        )
        audit.record(
            conn,
            state["actor_id"],
            "pipeline_stage_awaiting_approval",
            "pipeline_run_stage",
            stage_row_id,
            after={"deliverable_id": deliverable_id},
        )
        conn.commit()

    return {
        "stage_output": stage_output,
        "gate_scores": gate_scores,
        "passed": passed,
        "needs_human": needs_human_on_pass,
        "attempt": attempt,
        "retry_feedback": "",
        "stage_row_id": stage_row_id,
        "stage_max_retry": stage["max_retry"],
        "stage_name": stage["name"],
        "cancelled": False,
        "budget_exceeded": budget_exceeded,
    }  # type: ignore[return-value]


def _route_after_stage(
    state: PipelineGraphState,
) -> Literal["cancelled", "retry", "human_approval", "advance"]:
    if state.get("cancelled"):
        return "cancelled"
    if state["passed"] and not state["needs_human"]:
        return "advance"
    if state["passed"] and state["needs_human"]:
        return "human_approval"
    if state["attempt"] < state["stage_max_retry"] and not state.get(  # type: ignore[operator]
        "budget_exceeded"
    ):
        return "retry"
    return "human_approval"


def _next_attempt(conn: sqlite3.Connection, run_id: int, stage_id: int) -> int:
    """이 실행에서 그 단계의 다음 시도 번호 — DB 기록 기준(2026-11-22). 상태값으로만 세면 검토
    실패 후 앞 단계로 돌아갔다 다시 올 때 1로 초기화돼, 검토 재시도 한도가 무의미해진다."""
    return (
        conn.execute(
            "SELECT COALESCE(MAX(attempt), 0) FROM pipeline_run_stages "
            "WHERE pipeline_run_id = ? AND stage_id = ?",
            (run_id, stage_id),
        ).fetchone()[0]
        + 1
    )


def _node_prepare_retry(state: PipelineGraphState, config) -> dict:
    conn: sqlite3.Connection = config["configurable"]["conn"]
    stage = conn.execute(
        "SELECT * FROM pipeline_stages WHERE pipeline_template_id = ? AND seq_order = ?",
        (state["pipeline_template_id"], state["seq_orders"][state["seq_index"]]),
    ).fetchone()
    from hair_platform import run_versions

    stage = run_versions.pin(conn, state["run_id"], stage)  # 되돌릴 단계도 시작할 때 설정으로(2026-11-30)
    target = pr.return_target_stage(conn, stage) if stage is not None else None
    if target is not None and pr.review_itself_failed(state["gate_scores"] or {}):
        target = None  # 검토가 검토를 하지 않았다 — 작성 단계가 아니라 검토를 다시 한다(2026-12-10)
    if target is not None and target["seq_order"] in state["seq_orders"]:
        # 검토 실패 → 지정한 앞 단계(작성)로 돌아가 검토 의견을 반영해 다시 쓴다(기존 엔진과 같은 동작).
        draft = conn.execute(
            "SELECT output FROM pipeline_run_stages WHERE pipeline_run_id = ? AND stage_id = ? "
            "AND status IN ('passed', 'approved') ORDER BY id DESC LIMIT 1",
            (state["run_id"], target["id"]),
        ).fetchone()
        conn.execute(
            "UPDATE pipeline_runs SET current_stage_seq = ? WHERE id = ?",
            (target["seq_order"], state["run_id"]),
        )
        audit.record(
            conn, state["actor_id"], "pipeline_stage_rework_requested", "pipeline_run_stage",
            state.get("stage_row_id"), after={"return_to_stage_id": target["id"]},
        )
        conn.commit()
        return {
            "seq_index": state["seq_orders"].index(target["seq_order"]),
            "attempt": _next_attempt(conn, state["run_id"], target["id"]),
            "retry_feedback": pr.rework_feedback(conn, state["run_id"], target),
            "base_input": pr.with_brief_reference(
                conn, state["task_id"], draft["output"] if draft else state["base_input"]
            ),
        }
    feedback = pr._gate_failure_summary(state["gate_scores"] or {})
    # 고칠 초안을 함께(2026-12-10) — 실행해 보고 찾은 문제는 처음부터 다시 쓰는 것보다 그 코드를 고치는 편이 낫다.
    draft = ""
    scores = state["gate_scores"] or {}
    if any((scores.get(k) or {}).get("status") == "fail" for k in ("deliverable_runnable", "document_check")):
        row = conn.execute("SELECT output FROM pipeline_run_stages WHERE id = ?", (state.get("stage_row_id"),)).fetchone()
        if row is not None and len(row["output"] or "") > 1500:
            # 같은 단계를 다시 시도하는 이 경로도 되돌아온 재작성(`pr.rework_feedback`)과 같은 체크리스트를
            # 쓴다(2026-12-25 실측 — "표현 검토" 단계가 바로 이 경로에서 같은 분량 축소·섹션 유실을 냈다).
            draft = ("\n\n[직전 시도의 결과물 — 처음부터 다시 쓰지 말고 여기서 위 문제를 고친 전체를 내세요. "
                     "분량을 줄이거나 섹션을 통째로 빼지 마세요]\n"
                     + pr.document_body(conn, stage, state["task_id"], row["output"])
                     + pr.no_shortening_checklist(row["output"]))
    return {
        "attempt": state["attempt"] + 1,
        "retry_feedback": (
            f"\n\n[이전 시도({state['attempt']}차) Gate 결과] 다음 기준을 "
            f"통과하지 못했습니다: {feedback}. 이를 구체적으로 보완해 "
            "다시 작성하세요." + draft
        ),
    }


def _node_human_approval(state: PipelineGraphState, config) -> dict:
    conn: sqlite3.Connection = config["configurable"]["conn"]
    # 버그 수정(구현 직후 자체 테스트 중 발견) — `interrupt()` 호출 이후의
    # 코드는 사람이 결정을 내려 재개(resume)할 때만 실행된다(첫 호출은
    # 여기서 그래프 실행 자체가 멈춘다) — 그래서 "승인 대기 상태로
    # 표시"는 반드시 `interrupt()` **이전**에 커밋해야, 멈춰 있는 동안
    # 밖에서 `pipeline_runs.status`를 조회했을 때 정확히 보인다.
    conn.execute(
        "UPDATE pipeline_runs SET status = 'paused_for_approval' WHERE id = ?",
        (state["run_id"],),
    )
    conn.commit()
    decision = interrupt(
        {
            "run_id": state["run_id"],
            "stage_name": state.get("stage_name"),
            "gate_scores": state["gate_scores"],
            "passed": state["passed"],
        }
    )
    status = "approved" if decision.get("decision") == "approve" else "rejected"
    run_stage_row = conn.execute(
        "SELECT id, deliverable_id, stage_id, attempt FROM pipeline_run_stages WHERE pipeline_run_id = ? "
        "ORDER BY id DESC LIMIT 1",
        (state["run_id"],),
    ).fetchone()
    reason = decision.get("reason")
    target = None
    if status == "rejected" and decision.get("return_to_stage_id"):
        # 반려하며 되돌아갈 앞 단계를 골랐다(2026-12-06 — `pr.restart_from_stage`와 같은 지시). 고른 단계가 지금 단계면
        # 아래 기존 동작(같은 단계 다시)과 같다.
        run_row = conn.execute("SELECT * FROM pipeline_runs WHERE id = ?", (state["run_id"],)).fetchone()
        try:
            picked = pr.return_target(conn, run_row, int(decision["return_to_stage_id"]))
        except (ValueError, TypeError):
            picked = None  # 결재 화면이 미리 확인한다 — 그 사이 바뀌었으면 같은 단계 다시로
        if picked is not None and picked["id"] != run_stage_row["stage_id"]:
            target = picked
    # 반려 사유를 단계 기록에도 남긴다(기존 엔진과 같다 — 결재 도우미의 "최근 반려 사유"·배운 점이 이 값을 읽는다).
    conn.execute(
        "UPDATE pipeline_run_stages SET status = ?, decision_reason = ? WHERE id = ?",
        (status, reason if status == "rejected" else None, run_stage_row["id"]),
    )
    # 반려인데 이 단계의 시도 한도를 다 썼으면 실행을 실패로 끝낸다(기존 엔진과 같다 — 예전 그래프 엔진은 한도 없이 다시 돌았다).
    # 앞 단계로 되돌렸으면 끝내지 않는다 — 사람이 고칠 곳을 정했다.
    rejected_final = (status == "rejected" and target is None
                      and run_stage_row["attempt"] >= (state.get("stage_max_retry") or 0))
    if rejected_final:
        conn.execute("UPDATE pipeline_runs SET status = 'failed', finished_at = datetime('now') WHERE id = ?", (state["run_id"],))
    else:
        conn.execute(
            "UPDATE pipeline_runs SET status = 'running' WHERE id = ?", (state["run_id"],)
        )
    if status == "approved" and run_stage_row["deliverable_id"] is not None:
        # 읽기 쪽 호환성(`pipeline_runtime.resolve_stage_decision()`와
        # 동일) — 사람 승인까지 끝난 단계인데 deliverable 자체가
        # 'pending_review'로 남아 있으면 `inbox.get_inbox()`의
        # low_gate_score 항목이 계속 "아직 조치 필요"로 집어 올린다.
        deliverables.resolve_deliverable_decision(
            conn, run_stage_row["deliverable_id"], True
        )
    conn.commit()
    if status == "approved":
        return {"passed": True, "retry_feedback": "", "rejected_final": False}
    if rejected_final:
        return {"passed": False, "rejected_final": True}
    if target is not None and decision.get("content"):
        # 되돌아간 단계를 사람이 직접 고쳐 썼다(2026-12-26, 사용자 요청 "진행 중인 실행에서도 앞 단계를 당장 직접
        # 수정") — AI가 다시 쓰지 않고, 고친 글을 그대로 그 단계의 결과로 확정한 뒤 그 다음 단계로 넘어간다
        # (`pr.restart_from_stage_with_edit()`와 같은 동작을, 실행이 멈추지 않은 채로 한다).
        content = decision["content"]
        target_row = conn.execute(
            "SELECT * FROM pipeline_run_stages WHERE pipeline_run_id = ? AND stage_id = ? ORDER BY id DESC LIMIT 1",
            (state["run_id"], target["id"]),
        ).fetchone()
        before = target_row["output"] or ""
        if content != before and target_row["deliverable_id"] is not None:
            d = conn.execute("SELECT content FROM deliverables WHERE id = ?", (target_row["deliverable_id"],)).fetchone()
            if d is not None:
                conn.execute(
                    "INSERT INTO deliverable_revisions (deliverable_id, content, edited_by) VALUES (?, ?, ?)",
                    (target_row["deliverable_id"], d["content"], state["actor_id"]))
                conn.execute("UPDATE deliverables SET content = ?, status = 'approved' WHERE id = ?",
                             (content, target_row["deliverable_id"]))
        conn.execute("UPDATE pipeline_run_stages SET output = ?, status = 'approved' WHERE id = ?",
                     (content, target_row["id"]))
        from hair_platform import stage_edits

        audit.record(conn, state["actor_id"], "pipeline_run_stage_edited_and_restarted", "pipeline_run_stage",
                     target_row["id"],
                     before={"content_length": len(before)},
                     after={"content_length": len(content), "changed_lines": stage_edits.changed_lines(before, content),
                            "stage": target["name"], "via": "approval_reject"})
        conn.commit()
        return {
            "passed": True,
            "rejected_final": False,
            "seq_index": state["seq_orders"].index(target["seq_order"]),
            "retry_feedback": "",
            "stage_output": content,
        }
    if target is not None:
        from_stage = conn.execute("SELECT * FROM pipeline_stages WHERE id = ?", (run_stage_row["stage_id"],)).fetchone()
        conn.execute("UPDATE pipeline_runs SET current_stage_seq = ? WHERE id = ?", (target["seq_order"], state["run_id"]))
        audit.record(conn, state["actor_id"], "pipeline_run_returned_to_stage", "pipeline_runs", state["run_id"],
                     before={"stage": from_stage["name"] if from_stage else None},
                     after={"stage_id": target["id"], "stage": target["name"], "stage_seq": target["seq_order"],
                            "reason": (reason or "")[:500], "via": "approval_reject"})
        conn.commit()
        return {
            "passed": False,
            "rejected_final": False,
            "seq_index": state["seq_orders"].index(target["seq_order"]),
            "attempt": _next_attempt(conn, state["run_id"], target["id"]),
            "retry_feedback": pr.return_note(conn, state["run_id"], from_stage, target, reason),
            "base_input": pr.return_base_input(conn, state["run_id"], state["task_id"], target),
        }
    # 같은 단계를 다음 시도로 바로 다시 돈다 — 예전엔 Gate 재시도 노드(`prepare_retry`)를 거쳐 시도 번호가 한 번 더 올라가고
    # (1차 반려 → 3차), 사람 반려 사유가 Gate 요약으로 덮여 다시 쓰는 Agent에게 전달되지 않았다(2026-11-29 두 엔진 비교에서 발견).
    # 문구는 기존 엔진(`_execute_stage_attempt`)과 같다.
    attempt = run_stage_row["attempt"]
    feedback = (f"\n\n[이전 시도({attempt}차) 사람 반려 사유] {reason} 이를 구체적으로 반영해 다시 작성하세요." if reason else
                f"\n\n[이전 시도({attempt}차)] 사람이 반려했습니다(구체적 사유 입력 없음) — 내용을 다시 점검해 더 신중하게 작성하세요.")
    return {
        "passed": False,
        "rejected_final": False,
        "attempt": _next_attempt(conn, state["run_id"], run_stage_row["stage_id"]),
        "retry_feedback": feedback,
    }


def _route_after_approval(state: PipelineGraphState) -> str:
    if state["passed"]:
        return "advance"
    return END if state.get("rejected_final") else "rerun"


def _node_advance(state: PipelineGraphState, config) -> dict:
    conn: sqlite3.Connection = config["configurable"]["conn"]
    next_index = state["seq_index"] + 1
    if next_index >= len(state["seq_orders"]):
        conn.execute(
            "UPDATE pipeline_runs SET status = 'completed', finished_at = datetime('now') "
            "WHERE id = ?",
            (state["run_id"],),
        )
        audit.record(
            conn, state["actor_id"], "pipeline_run_completed", "pipeline_runs",
            state["run_id"],
        )
        conn.commit()
        return {"seq_index": next_index}
    # 2단계 — 읽기 쪽 호환성: 기존 파이프라인 진행률 화면이 읽는
    # `pipeline_runs.current_stage_seq`를 똑같이 유지한다.
    conn.execute(
        "UPDATE pipeline_runs SET current_stage_seq = ? WHERE id = ?",
        (state["seq_orders"][next_index], state["run_id"]),
    )
    conn.commit()
    next_stage = conn.execute(
        "SELECT id FROM pipeline_stages WHERE pipeline_template_id = ? AND seq_order = ?",
        (state["pipeline_template_id"], state["seq_orders"][next_index]),
    ).fetchone()
    from hair_platform import stage_conditions

    base_input = pr.with_brief_reference(conn, state["task_id"], state["stage_output"] or "")
    # 조건부 승인 전달(2026-12-26, D2) — 앞 단계가 조건부로 승인됐으면, 다음 단계를 쓰는 AI가 그 조건을
    # 모른 채 이어 쓰지 않게 입력에 덧붙인다.
    base_input = stage_conditions.forward_note(state.get("gate_scores"), base_input)
    return {
        "seq_index": next_index,
        "base_input": base_input,
        # DB 기준 시도 번호(처음 오는 단계는 1) — 검토 실패로 돌아갔다 다시 와도 이어서 센다.
        "attempt": _next_attempt(conn, state["run_id"], next_stage["id"]) if next_stage else 1,
        "retry_feedback": "",
    }


def _route_after_advance(state: PipelineGraphState) -> str:
    # 반환값은 노드 이름 또는 END("__end__") — LangGraph의 END 상수는 타입상 그냥 str라
    # Literal 반환형과 맞지 않아(Pylance reportReturnType) str로 선언한다(2026-11-23).
    return END if state["seq_index"] >= len(state["seq_orders"]) else "run_stage"


def _run_config(conn: sqlite3.Connection, run_id: int) -> RunnableConfig:
    """그래프 실행 설정 — 실행마다 같은 thread_id(체크포인트 키)와 DB 연결을 노드에 넘긴다.
    네 곳(실행·재개 × invoke·stream)이 같은 모양이라 한 곳에 둔다(RunnableConfig 타입 명시)."""
    return {"configurable": {"thread_id": f"pipeline_run_{run_id}", "conn": conn}}


def build_graph():
    builder = StateGraph(PipelineGraphState)
    builder.add_node("run_stage", _node_run_stage)
    builder.add_node("prepare_retry", _node_prepare_retry)
    builder.add_node("human_approval", _node_human_approval)
    builder.add_node("advance", _node_advance)

    builder.add_edge(START, "run_stage")
    builder.add_conditional_edges(
        "run_stage",
        _route_after_stage,
        {
            "retry": "prepare_retry",
            "human_approval": "human_approval",
            "advance": "advance",
            "cancelled": END,
        },
    )
    builder.add_edge("prepare_retry", "run_stage")
    builder.add_conditional_edges(
        "human_approval",
        _route_after_approval,
        {"advance": "advance", "rerun": "run_stage", END: END},
    )
    builder.add_conditional_edges(
        "advance", _route_after_advance, {"run_stage": "run_stage", END: END}
    )
    return builder


def _build_initial_state(
    conn: sqlite3.Connection, run_id: int, actor_id: int, run: sqlite3.Row
) -> PipelineGraphState:
    seq_orders = _ordered_seq_orders(conn, run["pipeline_template_id"])
    return {
        "run_id": run_id,
        "task_id": run["task_id"],
        "actor_id": actor_id,
        "pipeline_template_id": run["pipeline_template_id"],
        "seq_orders": seq_orders,
        "seq_index": 0,
        "base_input": pr._stage_initial_input(conn, run["task_id"]),
        "retry_feedback": "",
        "attempt": 1,
        "gate_scores": None,
        "stage_output": None,
        "passed": None,
        "needs_human": None,
        "stage_max_retry": None,
        "stage_row_id": None,
        "stage_name": None,
        "cancelled": None,
        "budget_exceeded": None,
        "rejected_final": None,
    }


def _continue_state(conn: sqlite3.Connection, run_id: int, actor_id: int, run: sqlite3.Row) -> PipelineGraphState | None:
    """지금 단계부터 잇는 상태(2026-12-01, 기존 실행 엔진 제거) — 메인 DB 기록이 정본이다. 다음 시도 번호, 바로 앞 시도가
    사람 반려면 그 사유·품질 미달이면 미달 요약, 되돌림 피드백, 앞 단계 결과를 입력으로. 남은 단계가 없으면 None."""
    state = _build_initial_state(conn, run_id, actor_id, run)
    seq = run["current_stage_seq"]
    if seq not in state["seq_orders"]:
        return None
    stage = conn.execute(
        "SELECT * FROM pipeline_stages WHERE pipeline_template_id = ? AND seq_order = ?",
        (run["pipeline_template_id"], seq),
    ).fetchone()
    attempt = _next_attempt(conn, run_id, stage["id"])
    feedback = ""
    if attempt > 1:
        last = conn.execute(
            "SELECT status, gate_scores, decision_reason FROM pipeline_run_stages WHERE pipeline_run_id = ? AND stage_id = ? "
            "AND attempt = ? ORDER BY id DESC LIMIT 1", (run_id, stage["id"], attempt - 1)).fetchone()
        if last is not None and last["status"] == "rejected":
            feedback = (f"\n\n[이전 시도({attempt - 1}차) 사람 반려 사유] {last['decision_reason']} 이를 구체적으로 반영해 다시 작성하세요."
                        if last["decision_reason"] else
                        f"\n\n[이전 시도({attempt - 1}차)] 사람이 반려했습니다(구체적 사유 입력 없음) — 내용을 다시 점검해 더 신중하게 "
                        "작성하세요.")
        elif last is not None and last["gate_scores"]:
            summary = pr._gate_failure_summary(json.loads(last["gate_scores"]))
            feedback = (f"\n\n[이전 시도({attempt - 1}차) Gate 결과] 다음 기준을 통과하지 못했습니다: {summary}. "
                        "이를 구체적으로 보완해 다시 작성하세요.")
    feedback += pr.rework_feedback(conn, run_id, stage)
    note = run["return_note"] if "return_note" in run.keys() else None
    if note:
        # 사람이 이 단계로 되돌렸다(2026-12-06, `pr.restart_from_stage`) — 사유·직전 결과로 고쳐 쓰고, 입력은 처음 받았던 것.
        state.update({
            "seq_index": state["seq_orders"].index(seq),
            "attempt": attempt,
            "retry_feedback": note,
            "base_input": pr.return_base_input(conn, run_id, run["task_id"], stage),
        })
        return state
    prior = conn.execute(
        "SELECT output FROM pipeline_run_stages WHERE pipeline_run_id = ? AND status IN ('passed', 'approved') "
        "ORDER BY id DESC LIMIT 1", (run_id,)).fetchone()
    state.update({
        "seq_index": state["seq_orders"].index(seq),
        "attempt": attempt,
        "retry_feedback": feedback,
        "base_input": pr.with_brief_reference(conn, run["task_id"], prior["output"]) if prior else state["base_input"],
    })
    return state


def continue_pipeline_graph(
    conn: sqlite3.Connection,
    run_id: int,
    actor_id: int,
    checkpointer,
    on_stage_resolved=None,
) -> None:
    """실행을 **지금 단계부터** 그래프 엔진으로 잇는다(2026-12-01, 기존 실행 엔진 제거). 결재 결정(`resolve_stage_decision`)·
    사람 작업 완료(`human_steps.continue_legacy`)가 DB 상태를 바꾼 뒤 부른다 — 예전 엔진으로 시작해 승인 대기 중이던 실행도
    업그레이드 뒤 이 길로 이어진다. 그 실행에 남은 체크포인트는 버린다(DB가 정본)."""
    run = conn.execute("SELECT * FROM pipeline_runs WHERE id = ?", (run_id,)).fetchone()
    if run is None or run["status"] != "running":
        return  # 이미 멈춰 있거나(승인 대기·완료·실패) 지워짐
    state = _continue_state(conn, run_id, actor_id, run)
    if state is None:
        conn.execute("UPDATE pipeline_runs SET status = 'completed', finished_at = datetime('now') WHERE id = ?", (run_id,))
        conn.commit()
        if on_stage_resolved is not None:
            on_stage_resolved()
        return
    # 되돌림 지시는 상태에 실었으니 비운다(다시 이어 갈 때 또 쓰지 않게).
    conn.execute("UPDATE pipeline_runs SET engine = 'graph', return_note = NULL WHERE id = ?", (run_id,))
    conn.commit()
    checkpointer.delete_thread(f"pipeline_run_{run_id}")
    graph = build_graph().compile(checkpointer=checkpointer)
    on_stage_resolved = _change_only(conn, run_id, on_stage_resolved)
    for step in graph.stream(state, config=_run_config(conn, run_id), stream_mode="updates"):
        if on_stage_resolved is not None and _notify_step(step):
            on_stage_resolved()
    _cleanup_checkpoint_if_terminal(conn, run_id, checkpointer)


def run_pipeline_graph(
    conn: sqlite3.Connection,
    run_id: int,
    actor_id: int,
    checkpointer,
) -> dict:
    """새 실행을 시작한다(이미 진행 중인 `thread_id`가 있으면
    `resume_pipeline_graph()`를 쓸 것 — 이 함수는 항상 처음부터
    시작한다)."""
    run = conn.execute("SELECT * FROM pipeline_runs WHERE id = ?", (run_id,)).fetchone()
    if run is None:
        raise ValueError("pipeline_run_not_found")
    # 3단계(2026-11-18) — 이 run이 그래프 엔진으로 실행 중임을 표시한다.
    # `app.py`의 `decide_approval()`이 이 플래그로 `pipeline_runtime.
    # resolve_stage_decision()`(DB 컬럼 직접 조작 전제)과 혼용하지
    # 않고 올바른 엔진으로만 재개하도록 분기한다.
    conn.execute("UPDATE pipeline_runs SET engine = 'graph' WHERE id = ?", (run_id,))
    conn.commit()
    initial_state = _build_initial_state(conn, run_id, actor_id, run)
    graph = build_graph().compile(checkpointer=checkpointer)
    config = _run_config(conn, run_id)
    result = graph.invoke(initial_state, config=config)
    _cleanup_checkpoint_if_terminal(conn, run_id, checkpointer)
    return result


# 6단계(2026-11-18, "conversations.py 통합") — `graph.invoke()`는
# 여러 단계가 자동 통과해도 전부 끝날 때까지(또는 interrupt까지)
# 한 번에 쭉 돈다. 대화에서 트리거된 run은 `pipeline_runtime.
# run_pipeline_stage_job()`의 `on_stage_resolved` 콜백처럼 "몇 단계가
# 지났는지"를 바로 알려야 한다(2026-10-28에 이미 한 번 고친 바로 그
# "자동 통과 단계가 여러 개 이어지면 대화창에 긴 시간 신호가 없다"는
# 문제 — 그래프 엔진에도 똑같이 적용됨). `graph.stream(stream_mode=
# "updates")`로 바꾸면 노드별 업데이트가 그때그때 나오므로, "run_stage"
# /"advance" 청크가 보일 때마다 콜백을 부른다(`__interrupt__` 청크도
# 그대로 나온다 — 실측 확인, `tests/unit/test_execution_graph.py`).
# `__interrupt__`(2026-11-29, 기본 엔진 전환 때 발견) — 사람 승인에서 멈추면 승인 노드가 끝나지 않고 이 키만 온다. 예전엔 이때
# 콜백이 없어 대화에 "진행 중"으로 남고 결재자 초대·@멘션도 없었다(기존 엔진은 승인 대기 상태로 한 번 더 알린다).
_PER_STAGE_STEP_KEYS = {"run_stage", "advance", "__interrupt__"}


def _notify_step(step: dict) -> bool:
    """이 스트림 업데이트에서 대화에 진행 상황을 알릴지 — 단계가 곧 사람 승인으로 멈출 때의 `run_stage`는 건너뛴다(바로 뒤
    `__interrupt__`가 승인 대기 상태로 한 번 알린다 — 기존 엔진처럼 한 번만)."""
    if not (_PER_STAGE_STEP_KEYS & set(step.keys())):
        return False
    upd = step.get("run_stage")
    if isinstance(upd, dict) and "__interrupt__" not in step:
        to_approval = (upd.get("passed") and upd.get("needs_human")) or (
            not upd.get("passed") and not upd.get("cancelled")
            and ((upd.get("attempt") or 0) >= (upd.get("stage_max_retry") or 0) or upd.get("budget_exceeded")))
        if to_approval:
            return False
    return True


def _change_only(conn: sqlite3.Connection, run_id: int, on_stage_resolved):
    """진행 알림을 **보이는 내용이 바뀔 때만** 부르게 감싼다(2026-12-01). 단계마다 "단계 실행"과 "다음 단계로" 두 업데이트가
    와서, 대화에 같은 진행 요약이 두 번씩 올라왔다. 단계별 마지막 상태와 실행 상태가 같으면 건너뛴다."""
    if on_stage_resolved is None:
        return None
    last: list = [None]

    def signature():
        rows = conn.execute(
            "SELECT stage_id, status, attempt FROM pipeline_run_stages WHERE pipeline_run_id = ? ORDER BY id", (run_id,)
        ).fetchall()
        latest = {r["stage_id"]: (r["status"], r["attempt"]) for r in rows}
        status = conn.execute("SELECT status FROM pipeline_runs WHERE id = ?", (run_id,)).fetchone()
        return (status[0] if status else None, tuple(sorted(latest.items())))

    def notify():
        sig = signature()
        if sig != last[0]:
            last[0] = sig
            on_stage_resolved()

    return notify


def run_pipeline_graph_with_callback(
    conn: sqlite3.Connection,
    run_id: int,
    actor_id: int,
    checkpointer,
    on_stage_resolved=None,
) -> None:
    """`run_pipeline_graph()`의 스트리밍 버전 — 반환값이 없다(스트림은
    노드별 업데이트만 주지 전체 state dict를 안 줌 — 호출자가 run
    상태를 다시 조회해야 한다, `conversations.py`가 이미 그렇게 함)."""
    run = conn.execute("SELECT * FROM pipeline_runs WHERE id = ?", (run_id,)).fetchone()
    if run is None:
        raise ValueError("pipeline_run_not_found")
    conn.execute("UPDATE pipeline_runs SET engine = 'graph' WHERE id = ?", (run_id,))
    conn.commit()
    initial_state = _build_initial_state(conn, run_id, actor_id, run)
    graph = build_graph().compile(checkpointer=checkpointer)
    config = _run_config(conn, run_id)
    on_stage_resolved = _change_only(conn, run_id, on_stage_resolved)
    for step in graph.stream(initial_state, config=config, stream_mode="updates"):
        if on_stage_resolved is not None and _notify_step(step):
            on_stage_resolved()
    _cleanup_checkpoint_if_terminal(conn, run_id, checkpointer)


def resume_pipeline_graph(
    conn: sqlite3.Connection,
    run_id: int,
    checkpointer,
    decision: dict | None = None,
) -> dict:
    """서버 재시작 후 재개하거나(decision=None — 체크포인트 그대로
    이어감), 사람 승인/반려 결정을 전달한다(`{"decision": "approve"|
    "reject", "reason": str}`)."""
    graph = build_graph().compile(checkpointer=checkpointer)
    config = _run_config(conn, run_id)
    resume_value = Command(resume=decision) if decision is not None else None
    result = graph.invoke(resume_value, config=config)
    _cleanup_checkpoint_if_terminal(conn, run_id, checkpointer)
    return result


def resume_pipeline_graph_with_callback(
    conn: sqlite3.Connection,
    run_id: int,
    checkpointer,
    decision: dict | None = None,
    on_stage_resolved=None,
) -> None:
    """`resume_pipeline_graph()`의 스트리밍 버전(`run_pipeline_graph_
    with_callback()`과 동일한 이유 — 위 모듈 레벨 주석 참고)."""
    graph = build_graph().compile(checkpointer=checkpointer)
    config = _run_config(conn, run_id)
    resume_value = Command(resume=decision) if decision is not None else None
    on_stage_resolved = _change_only(conn, run_id, on_stage_resolved)
    for step in graph.stream(resume_value, config=config, stream_mode="updates"):
        if on_stage_resolved is not None and _notify_step(step):
            on_stage_resolved()
    _cleanup_checkpoint_if_terminal(conn, run_id, checkpointer)


def _cleanup_checkpoint_if_terminal(
    conn: sqlite3.Connection, run_id: int, checkpointer
) -> None:
    """실측으로 발견한 운영 공백(2026-11-18) — 완료/취소된 run의
    LangGraph 체크포인트(`checkpoints`/`writes` 테이블)를 그대로
    두면 무기한 쌓인다(완료된 run은 다시 재개될 일이 없어 더 이상
    필요 없음). `graph.invoke()`가 끝난 직후(그래프가 완전히 정지한
    뒤)에만 호출해야 안전하다 — 실행 중인 체크포인트 쓰기 시퀀스와
    겹칠 위험이 없는 지점. `pipeline_run_stages`/`deliverables` 등
    실제 "진실"은 메인 DB에 이미 전부 영속돼 있으므로(2단계에서
    보장한 읽기 쪽 호환성), 체크포인트 삭제는 순수 정리일 뿐
    데이터 손실이 아니다."""
    run = conn.execute(
        "SELECT status FROM pipeline_runs WHERE id = ?", (run_id,)
    ).fetchone()
    if run is not None and run["status"] in ("completed", "cancelled", "failed"):
        checkpointer.delete_thread(f"pipeline_run_{run_id}")


def is_graph_engine_run(conn: sqlite3.Connection, run_id: int) -> bool:
    """`app.py`의 `decide_approval()`이 `pipeline_runtime.resolve_stage_
    decision()`(기존 엔진)과 `resume_pipeline_graph_from_approval()`
    (이 엔진) 중 어느 쪽으로 재개해야 하는지 분기하는 데 쓴다."""
    row = conn.execute(
        "SELECT engine FROM pipeline_runs WHERE id = ?", (run_id,)
    ).fetchone()
    return row is not None and row["engine"] == "graph"


def checkpoint_db_path(conn: sqlite3.Connection) -> str:
    """메인 DB와 같은 디렉터리에 체크포인트 파일을 둔다 — "SQLite
    하나로 전부"라는 기존 철학과 맞추면서도, LangGraph 체크포인터는
    자기 전용 스키마(`checkpoints`/`writes` 테이블)가 필요해 메인
    DB 파일 자체를 공유하진 않고 옆에 별도 파일을 둔다. 메인 DB가
    `:memory:`(개발/테스트 기본값, `app.py`의 `HAIR_PLATFORM_DB_PATH`
    미설정 시 폴백)면 체크포인트도 `:memory:`."""
    row = conn.execute("PRAGMA database_list").fetchall()
    main_path = next((r["file"] for r in row if r["name"] == "main"), "") or ""
    if not main_path:
        return ":memory:"
    from pathlib import Path

    return str(Path(main_path).with_name(Path(main_path).name + ".langgraph_checkpoints.sqlite3"))


# 실측으로 발견한 제약(2026-11-18, 라이브 연결 작업 중) — `:memory:`
# DB(개발/테스트 기본값)에서 `SqliteSaver.from_conn_string(":memory:")`
# 를 호출마다 새로 열면, SQLite의 `:memory:`는 커넥션마다 완전히
# 분리된 별개의 DB라(파일 기반과 달리 "같은 경로 = 같은 내용"이 전혀
# 아님) 매번 텅 빈 체크포인트로 시작한다 — 즉 "서버가 죽었다 재시작"
# 처럼 일부러 새로 여는 테스트에서는 맞는 동작이었지만, 같은 프로세스
# 안에서 ① 그래프를 시작해 사람 승인 대기로 멈추고 ② 결재함에서
# 승인해 재개하는 **정상 흐름**에서도 매번 새 커넥션을 열면 ①에서
# 멈춘 체크포인트를 ②가 영원히 찾지 못한다. `app.state.db`가 메인
# 커넥션 하나를 프로세스 전체가 공유하는 것과 똑같은 이유로, 체크포인터도
# 메인 `conn` 인스턴스당 하나만 열어 재사용해야 한다(파일 기반 DB는
# 매번 새로 열어도 같은 파일이라 원래부터 문제없었음 — 크래시 복구
# 테스트가 실제로 그렇게 함).
#
# 실측 버그(구현 중 바로 발견) — `sqlite3.Connection`은 C로 구현된
# 타입이라 `weakref.ref()`를 못 건다(`TypeError: cannot create weak
# reference to 'sqlite3.Connection' object`) — `WeakKeyDictionary`를
# 못 쓴다. 대신 `id(conn)`을 키로 쓰고, 값에 `conn` 자신도 같이
# 저장해(`(conn, saver)`) 매 조회마다 `is` 동일성을 재확인한다 — 이
# 캐시가 `conn`을 계속 참조해 절대 GC되지 않게 만들어서(의도적인
# 트레이드오프) `id()` 재사용으로 전혀 다른 커넥션이 같은 키로
# 조회되는 사고를 원천적으로 막는다. 실제 서버는 프로세스 생애주기
# 내내 `conn` 단 하나뿐이라 메모리 증가가 없고, 테스트 스위트에서도
# `:memory:` 커넥션 자체가 가벼워 세션 전체에 누적돼도 무시할 수준.
_checkpointer_cache: dict[int, tuple[sqlite3.Connection, object]] = {}
_checkpointer_lock = threading.Lock()


def get_checkpointer(conn: sqlite3.Connection):
    """이 메인 `conn` 인스턴스에 묶인 체크포인터를 재사용(없으면 1회
    생성)한다. `conn`을 캐시 키로 쓰는 이유 — 경로 문자열(`":memory:"`
    등)로 캐시하면 서로 다른 앱 인스턴스(예: 테스트 스위트의 여러
    `client_and_conn` fixture 인스턴스)가 전부 같은 체크포인터를
    공유해버려 테스트 간 상태가 새는 사고가 난다; `conn` 객체 자체는
    인스턴스마다 항상 다르므로 안전하다. LangGraph import는 캐시
    미스일 때만 일어난다 — `graph` extra가 선택적 의존성이라, 그래프
    엔진을 한 번도 안 쓰는 배포에서는 이 함수 자체가 호출되지 않아야
    한다(호출부가 그래프 엔진 run에서만 불러야 함)."""
    with _checkpointer_lock:
        cached = _checkpointer_cache.get(id(conn))
        if cached is not None and cached[0] is conn:
            return cached[1]
        from langgraph.checkpoint.sqlite import SqliteSaver

        path = checkpoint_db_path(conn)
        raw_conn = sqlite3.connect(path, check_same_thread=False)
        saver = SqliteSaver(raw_conn)
        _checkpointer_cache[id(conn)] = (conn, saver)
        return saver


def _fail_run_on_error(fn):
    """그래프 엔진 백그라운드 작업의 최종 경계(2026-11-26, P1-7 3단계). 예전엔 노드에서 예외가 나면(LLM 호출 실패 등)
    `graph.invoke()` 밖으로 그대로 올라가 실행이 'running'으로 영원히 남았다 — 기본 엔진처럼 실패로 기록한다.
    멈춤 감시가 이미 정리한 시도(`StageAbandoned`)는 상태를 건드리지 않는다(이어서 실행 중일 수 있다)."""
    import functools
    import inspect

    sig = inspect.signature(fn)

    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except pr.StageAbandoned:
            return None
        except Exception as exc:  # noqa: BLE001 — 백그라운드 작업의 최종 경계
            bound = sig.bind_partial(*args, **kwargs).arguments
            conn, run_id = bound.get("conn"), bound.get("run_id")
            if conn is not None and run_id is not None:
                try:
                    conn.rollback()
                    conn.execute(
                        "UPDATE pipeline_runs SET status = 'failed', finished_at = datetime('now') "
                        "WHERE id = ? AND status IN ('running', 'paused_for_approval')",
                        (run_id,),
                    )
                    actor = conn.execute("SELECT actor_id FROM pipeline_runs WHERE id = ?", (run_id,)).fetchone()
                    if actor is not None:
                        audit.record(conn, actor[0], "pipeline_run_failed", "pipeline_run", run_id,
                                     after={"error": str(exc), "engine": "graph"})
                    conn.commit()
                except sqlite3.Error as db_exc:  # 실패로 기록하는 마지막 시도 — 이마저 안 되면 흔적은 남긴다(2026-12-22)
                    diagnostics.swallowed("execution_graph._fail_run_on_error.mark_failed", db_exc)
            return None

    return wrapper


@_fail_run_on_error
@llm_usage.with_scope(task_id=llm_usage.task_of_pipeline_run, pipeline_run_id="run_id")
def resume_interrupted_graph_job(conn: sqlite3.Connection, run_id: int) -> dict:
    """서버 재시작으로 중단된 그래프 실행을 마지막 체크포인트부터 이어 간다(2026-11-25, P1-6 — "이어서 실행").
    사용량·평가 맥락(업무·실행)을 다른 작업 진입점과 같게 둔다."""
    return resume_pipeline_graph(conn, run_id, get_checkpointer(conn))


@_fail_run_on_error
# 실행 맥락(2026-11-29 수정) — 예전엔 이 맥락이 `_fail_run_on_error`(데코레이터 함수 자체)에 붙어 있어 워크스페이스에서
# 시작한 그래프 실행의 도구·LLM 사용 기록에 pipeline_run_id가 비었다 → 필수 도구 판정이 늘 실패(재시도·에스컬레이션),
# 외부 데이터 표시(쓰기 도구 차단)가 단계를 넘어 이어지지 않고, 실행별 비용이 잡히지 않았다. 테스트: test_phase187.
@llm_usage.with_scope(task_id=llm_usage.task_of_pipeline_run, pipeline_run_id="run_id")
def run_pipeline_graph_job(conn: sqlite3.Connection, run_id: int, actor_id: int) -> dict:
    """`app.py`의 `trigger_pipeline_execution()`이 `payload.use_graph_
    engine=True`일 때 `BackgroundTasks`로 거는 진입점 — 공유
    체크포인터(`get_checkpointer()`)를 알아서 구해 쓴다."""
    return run_pipeline_graph(conn, run_id, actor_id, get_checkpointer(conn))


@_fail_run_on_error
@llm_usage.with_scope(task_id=llm_usage.task_of_pipeline_run, pipeline_run_id="run_id")
def run_pipeline_graph_job_with_callback(
    conn: sqlite3.Connection, run_id: int, actor_id: int, on_stage_resolved=None
) -> None:
    """`conversations.py`의 `_run_team_mention_via_pipeline()`이 거는
    진입점 — `run_pipeline_graph_job()`의 콜백 버전(매 단계마다
    `on_stage_resolved()`를 부른다)."""
    run_pipeline_graph_with_callback(
        conn, run_id, actor_id, get_checkpointer(conn), on_stage_resolved=on_stage_resolved
    )


@_fail_run_on_error
@llm_usage.with_scope(task_id=llm_usage.task_of_pipeline_run, pipeline_run_id="run_id")  # 결재 뒤 재개도 같은 실행 맥락(2026-11-29)
def resume_pipeline_graph_from_approval(
    conn: sqlite3.Connection, run_id: int, decision: dict
) -> dict:
    """결재함의 승인/반려 버튼이 이 함수를 호출해 실제로 `interrupt()`
    를 재개시킨다(`app.py`의 `decide_approval()`이 `BackgroundTasks`로
    건다). 호출 전에 반드시 `is_graph_engine_run()`으로 확인할 것 —
    기존 엔진 run에 호출하면 체크포인트가 없어 그냥 아무 일도 안
    일어난다(LangGraph가 모르는 thread_id는 처음부터 시작하려 들기
    때문 — `app.py`가 분기 자체를 틀리게 하지 않는 한 발생하지 않음).
    `run_pipeline_graph_job()`과 반드시 같은 체크포인터(`get_
    checkpointer()`)를 써야 한다 — 그래야 `:memory:` 모드에서도 멈춘
    지점을 찾는다(위 모듈 레벨 주석 참고)."""
    return resume_pipeline_graph(conn, run_id, get_checkpointer(conn), decision=decision)


@_fail_run_on_error
@llm_usage.with_scope(task_id=llm_usage.task_of_pipeline_run, pipeline_run_id="run_id")
def resume_pipeline_graph_from_approval_with_callback(
    conn: sqlite3.Connection, run_id: int, decision: dict, on_stage_resolved=None
) -> None:
    """`conversations.py`의 `resume_pipeline_graph_from_approval_and_
    notify()`가 거는 진입점 — `resume_pipeline_graph_from_approval()`
    의 콜백 버전."""
    resume_pipeline_graph_with_callback(
        conn, run_id, get_checkpointer(conn), decision=decision,
        on_stage_resolved=on_stage_resolved,
    )


@_fail_run_on_error
@llm_usage.with_scope(task_id=llm_usage.task_of_pipeline_run, pipeline_run_id="run_id")
def continue_pipeline_graph_job(conn: sqlite3.Connection, run_id: int, actor_id: int, on_stage_resolved=None) -> None:
    """지금 단계부터 잇는 작업 진입점(2026-12-01) — 예전 `pipeline.stage` 작업과 결재·사람 작업 뒤 이어 가기가 이리로 온다."""
    continue_pipeline_graph(conn, run_id, actor_id, get_checkpointer(conn), on_stage_resolved=on_stage_resolved)
