"""파이프라인 단계 실행기 — 단계의 참여 Agent를 직접 호출 엔진으로(2026-12-02, 아키텍처 개선 #14 E3 — CrewAI 제거).

예전엔 단계마다 CrewAI(`crew_runtime.run_crew`)와 직접 호출 중에서 골랐다(`HAIR_STAGE_RUNTIME`, 2026-11-26부터 기본 직접
호출 — 실측: 품질·판정 동일, 영업 제안 메일 −18% 시간·−29% 호출). 이제 CrewAI가 없어 선택지도 없다: 단일·순차 릴레이 단계는
팀·크루 실행과 같은 `team_runtime.run`(순차 릴레이 — 앞사람 결과를 이어받고, 기대 산출물 형식을 지시에 넣고, 빈 결과면 한 번
다시 시킨다)으로 돈다. 계획 분담(`plan_merge`)은 호출자가 따로 돈다. 반환 형식은 `team_runtime.run`과 같다.
"""

from __future__ import annotations

import sqlite3

from hair_platform import agent_evaluation, team_runtime


def run_stage_agents(
    conn: sqlite3.Connection,
    stage,
    agent_ids: list[int],
    task_descriptions: list[str],
    actor_id: int,
    *,
    process: str = "sequential",
    provider: str | None = None,
    model: str | None = None,
    manager_agent_id: int | None = None,
    expected_outputs: list[str] | None = None,
    self_review: bool = False,
    eval_task_type: str = agent_evaluation.DEFAULT_EVAL_TASK_TYPE,
) -> dict:
    """단계의 참여 Agent를 실행한다(계획 분담은 호출자가 `plan_merge.run()`으로 따로 돈다)."""
    label = None if len(agent_ids) == 1 else f"{stage['name']}(순차 {len(agent_ids)}명)"
    return team_runtime.run(
        conn,
        agent_ids,
        task_descriptions,
        actor_id,
        process=process if process in team_runtime.PROCESSES else "sequential",
        provider=provider,
        model=model,
        manager_agent_id=manager_agent_id,
        expected_outputs=expected_outputs,
        self_review=self_review,
        eval_task_type=eval_task_type,
        label=label,
    )
