"""팀·크루 실행 — 직접 호출 엔진으로(2026-12-02, 아키텍처 개선 #14 E2 — 에이전트 실행엔진 단일화).

예전엔 팀 멘션·즉석 크루(`/api/crew/run`)·할 일의 팀 실행·즉석 Crew 실행이 모두 CrewAI(`crew_runtime.run_crew`)로 돌았다.
같은 일을 파이프라인 단계는 이미 직접 호출 엔진(`stage_runner`·`plan_merge`)으로 하고 있었고, 실측에서 CrewAI 팀 멘션은
28분이 지나도 답이 없었다(도구는 제대로 호출됐는데 크루가 끝나지 않음). 이제 모든 다인원 실행이 같은 엔진을 쓴다:

- `sequential`(순차 릴레이): 참여자가 차례로, 앞사람 결과를 이어받아 자기 몫을 쓴다. `parallel_agent_ids`에 든 참여자는
  같은 차례에 함께(앞사람 결과는 받고 서로의 결과는 받지 않는다) — 클라우드 모델이면 동시에, 로컬이면 차례로.
- `hierarchical`(계획 분담): 리드(`manager_agent_id`, 없으면 첫 참여자)가 하위 작업을 나누고, 팀원이 각자 수행하고,
  리드가 합친다(`plan_merge` — 모델의 즉흥 위임 대신 플랫폼이 직접 진행).

각 참여자 호출은 `agent_runtime.execute_agent`(스킬·도구·지식·데이터 정책·백업 모델 재시도 포함)이고, 결과는 Gate A-G로
채점한다. 반환 형식은 예전 `run_crew()`와 같아 호출자(대화 답글·산출물 저장·실행 이력)는 그대로 쓴다.

CrewAI 전용 옵션은 없앴다(호환성 보장 불필요 — 사용자 결정 2026-12-02): `memory`(CrewAI 메모리 — 플랫폼 대화 기억·지식이
대신한다)·`planning`(CrewAI 사전 계획 — 계획 분담이 대신한다)·자동 매니저(`manager_provider`/`manager_model`은 이제
리드의 모델 지정으로 쓴다).
"""

from __future__ import annotations

import contextvars
import json
import sqlite3
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor

from hair_platform import diagnostics  # 삼킨 오류 기록
from hair_platform import agent_evaluation, agent_runtime, data_policy, llm, llm_usage, model_output, plan_merge, progress, run_context
from hair_platform import presentation_deck  # 발표 조건(2026-12-08)

PROCESSES = ("sequential", "hierarchical")
# 팀 실행 상한(2026-12-17, 운영 표준 SEC-06 — 단계·재시도·비용에 상한). 참여자 수와 한 번의 팀 실행이 쓰는 토큰.
# 재시도는 참여자마다 한 번(`_call`)으로 이미 묶여 있다. 토큰 상한은 순차 릴레이에서 다음 차례로 넘어가기 전에 본다.
MAX_TEAM_AGENTS = 12
TEAM_TOKEN_CAP = 400_000
_EMPTY_RETRY_NOTE = "\n\n[다시 작성] 직전 시도의 결과가 비어 있었습니다. 위 요청에 대한 결과물 본문을 빠짐없이 작성하세요."
# 결과물 품질 바닥선(2026-12-02, #14 후속) — 예전 CrewAI 경로의 출력 검사(guardrail)가 하던 재작성을 직접 호출 엔진에서
# 한다. 검사 자체는 `model_output`(평가·대화와 같은 함수)이고, 한 번만 다시 시킨다.
_RETRY_NOTES = {
    "repetition": "\n\n[다시 작성] 직전 시도는 같은 문장을 되풀이하다 끝났습니다. 반복 없이 요청에 대한 결과물 본문만 작성하세요.",
    "work_in_progress": "\n\n[다시 작성] 직전 시도는 결과물이 아니라 작업 메모·혼잣말이 섞인 초안이었습니다. 메모 없이 완성된 "
                        "결과물 본문만 작성하세요.",
    "truncated": "\n\n[다시 작성] 직전 시도의 HTML이 끝까지 쓰이지 않고 잘렸습니다(열린 태그가 닫히지 않음). 분량을 줄여서라도 "
                 "처음부터 끝까지 완결된 결과물을 작성하세요.",
}


def retry_reason(output: str | None) -> str | None:
    """다시 시킬 이유 — 빈 결과·반복 루프·작업 중 메모·잘린 HTML. 없으면 None."""
    if not (output or "").strip():
        return "empty"
    if model_output.repetition_loop(output):
        return "repetition"
    if model_output.work_in_progress(output):
        return "work_in_progress"
    if model_output.truncated_markup(output):
        return "truncated"
    return None
_SELF_REVIEW_NOTE = (
    "\n\n[자기 검토] 아래는 당신이 방금 쓴 초안이다. 요청·기대 산출물 형식에 비추어 빠진 부분·틀린 수치·근거 없는 주장을 "
    "고친 **최종본만** 출력한다(검토 의견은 쓰지 않는다).\n\n[초안]\n"
)


def _rows(conn: sqlite3.Connection, agent_ids: list[int]) -> dict[int, sqlite3.Row]:
    out = {}
    for agent_id in agent_ids:
        row = conn.execute("SELECT * FROM agent_pool WHERE id = ?", (agent_id,)).fetchone()
        if row is None:
            raise ValueError(f"agent_not_found:{agent_id}")
        if row["status"] != "active":
            raise PermissionError(f"agent_not_active:{agent_id}")
        out[agent_id] = row
    return out


def _expected(row: sqlite3.Row, given: str | None) -> str:
    if given and given.strip():
        return given.strip()
    return (row["expected_output"] or "").strip() if "expected_output" in row.keys() else ""


def _call(conn, agent_id: int, actor_id: int, prompt: str, provider, model, evidence: list[str],
          self_review: bool) -> tuple[str | None, str, str | None]:
    """참여자 한 명 — 결과가 비었거나 반복·작업 메모·잘린 HTML이면 이유를 알려 한 번 더(`retry_reason`), `self_review`면
    초안을 스스로 고친 최종본으로. 반환: (초안 또는 None, 최종본, 최종본을 쓸 때 받은 지식 조회 결과 또는 None).

    지식 인용 확인(KNW-02, 2026-12-20)의 근거 — 자기 검토는 다시 조회하지 않고 초안을 고치기만 하므로, 최종본의
    근거는 그 최종본이 된 시도(재시도 전이든 후든)의 조회 결과 그대로다."""
    output = ""
    retrieved: str | None = None
    reason: str | None = None
    for attempt in range(2):
        sink: dict = {}
        note = "" if attempt == 0 else (_EMPTY_RETRY_NOTE if reason == "empty" else _RETRY_NOTES[reason or "empty"])
        retried = agent_runtime.execute_agent(conn, agent_id, actor_id, prompt + note, provider, model, retrieval_sink=sink)
        evidence.extend(sink.get("tool_results") or [])
        # 다시 쓴 결과가 비었으면 첫 결과를 남긴다(문제가 있어도 빈 것보다 낫다).
        if attempt == 0 or (retried or "").strip():
            output, retrieved = retried, sink.get("retrieved_context")
        reason = retry_reason(output) if attempt == 0 else None
        if reason is None:
            break
    if self_review and (output or "").strip():
        revised = agent_runtime.execute_agent(conn, agent_id, actor_id, prompt + _SELF_REVIEW_NOTE + output, provider, model)
        return output, (revised if (revised or "").strip() else output), retrieved
    return None, output, retrieved


def relay_interactions(agents: list[dict]) -> list[dict]:
    """순차 릴레이의 주고받음(Gate F 신호) — 참여자마다 자기 결과를 다음 참여자에게(마지막은 최종 결과로) 넘긴다."""
    out = []
    for i, agent in enumerate(agents):
        nxt = agents[i + 1]["role_name"] if i + 1 < len(agents) else "final"
        out.append({"from_agent": agent["role_name"], "to_agent": nxt, "type": "handoff" if nxt != "final" else "task_completion",
                    "success": bool((agent.get("output") or "").strip()), "context": "sequential_relay",
                    "result": (agent.get("output") or "")[:300]})
    return out


def _is_cloud(conn, agent_id: int, provider, model) -> bool:
    return plan_merge._is_cloud(conn, agent_id, provider, model)


def _notify(on_task_complete: Callable[[dict], None] | None, agent: dict) -> None:
    if on_task_complete is None:
        return
    raw = agent.get("output") or ""
    try:
        on_task_complete({"agent_role": agent["role_name"], "agent_id": agent["agent_id"],
                          "output_preview": raw[:200], "output_raw": raw})
    except Exception as exc:  # noqa: BLE001 — 진행 기록 실패가 실행을 깨면 안 된다
        diagnostics.swallowed("team_runtime._notify", exc)


def _token_usage(items: list[dict]) -> dict:
    prompt = sum(int(i.get("input_tokens") or 0) for i in items)
    completion = sum(int(i.get("output_tokens") or 0) for i in items)
    return {"total_tokens": prompt + completion, "prompt_tokens": prompt, "completion_tokens": completion,
            "successful_requests": len(items)}


def _relay(conn, agent_ids, task_descriptions, actor_id, rows, *, provider, model, expected_outputs,
           parallel_ids: set[int], self_review: bool, on_task_complete, evidence: list[str],
           usage: list | None = None) -> list[dict]:
    """순차 릴레이 — `parallel_ids`가 이어진 구간은 한 차례로 묶는다."""
    groups: list[list[int]] = []
    for i, agent_id in enumerate(agent_ids):
        if groups and agent_id in parallel_ids and agent_ids[groups[-1][-1]] in parallel_ids:
            groups[-1].append(i)
        else:
            groups.append([i])
    agents: list[dict] = []
    previous: list[tuple[str, str]] = []

    def _prompt(i: int) -> str:
        prompt = task_descriptions[i] if i < len(task_descriptions) else task_descriptions[-1]
        if previous:
            prompt += "\n\n[앞 참여자 결과 — 이어받아 당신 몫을 작성]\n" + plan_merge.AGENT_TEXT_NOTE + "\n" + "\n\n".join(f"### {r}\n{o}" for r, o in previous)
        given = expected_outputs[i] if i < len(expected_outputs) else ""
        expected = _expected(rows[agent_ids[i]], given)
        if expected:
            prompt += f"\n\n[기대 산출물 형식] {expected}"
        return prompt

    def _one(i: int, own_conn) -> list[dict]:
        """참여자 한 명의 결과 — 자기 검토면 [초안, 최종본](초안은 실행 이력에만 남고 결과물·답글은 최종본만)."""
        agent_id = agent_ids[i]
        role = rows[agent_id]["role_name"]
        name = rows[agent_id]["name"] if "name" in rows[agent_id].keys() else None
        progress.report(f"작성 중 — {role}")
        # 앞 참여자들이 이 참여자에게 일·글을 넘겼다(SEC-06) — 그들의 등급을 넘지 않고, 받은 글은 신뢰하지 않는다.
        with run_context.delegated(tuple(prior_ids), bool(prior_ids)):
            draft, output, retrieved = _call(own_conn, agent_id, actor_id, _prompt(i), provider, model, evidence, self_review)
        entry = {"agent_id": agent_id, "role_name": role, "name": name, "output": output, "stage": "final", "retrieved_context": retrieved}
        return ([{**entry, "output": draft, "stage": "draft"}] if draft is not None else []) + [entry]

    path = plan_merge._db_path(conn)
    prior_ids: list[int] = []
    for group in groups:
        if usage is not None and _token_usage(usage)["total_tokens"] > TEAM_TOKEN_CAP:
            raise ValueError("team_budget_exceeded")
        if path is not None and len(group) > 1 and all(_is_cloud(conn, agent_ids[i], provider, model) for i in group):
            from hair_platform import db

            def _own(i: int, path: str = path) -> list[dict]:
                own = db.get_connection(path)
                try:
                    progress._REPORTER.set(None)
                    progress._PARTIAL.set(None)
                    return _one(i, own)
                finally:
                    own.close()

            with ThreadPoolExecutor(max_workers=min(plan_merge._MAX_PARALLEL, len(group))) as pool:
                done = [e for f in [pool.submit(contextvars.copy_context().run, _own, i) for i in group] for e in f.result()]
        else:
            done = [e for i in group for e in _one(i, conn)]
        for agent in done:
            agents.append(agent)
            if agent["stage"] == "final":
                _notify(on_task_complete, agent)
        previous.extend((a["role_name"], a["output"]) for a in done if a["stage"] == "final")
        prior_ids.extend(agent_ids[i] for i in group)
    return agents


def run(
    conn: sqlite3.Connection,
    agent_ids: list[int],
    task_descriptions: list[str],
    actor_id: int,
    *,
    process: str = "sequential",
    provider: str | None = None,
    model: str | None = None,
    manager_agent_id: int | None = None,
    manager_provider: str | None = None,
    manager_model: str | None = None,
    expected_outputs: list[str] | None = None,
    on_task_complete: Callable[[dict], None] | None = None,
    parallel_agent_ids: list[int] | None = None,
    self_review: bool = False,
    eval_task_type: str = agent_evaluation.DEFAULT_EVAL_TASK_TYPE,
    label: str | None = None,
    eval_request: str | None = None,
) -> dict:
    """여러 Agent를 한 번 실행한다. `eval_request`(2026-12-09) — 채점 기준이 될 실제 요청(대화에서 물은 말 등). 없으면 파이프라인
    단계는 업무 요청·단계 목표로, 그 밖은 "요청 모름"으로 채점한다(역할 이름과 견주지 않는다). `label`은 Gate 채점 기록의 이름(파이프라인 단계면 단계 이름). 반환: `agents`(참여자별 결과)·`final_output`·`gate_scores`·`tcr`·`delegations`·
    `tool_evidence`·`process`·`resolved_provider`/`resolved_model`·`token_usage`·`memory`(항상 None)."""
    if not agent_ids:
        raise ValueError("no_agents")
    if len(task_descriptions) != len(agent_ids):  # N번째 참여자가 N번째 지시를 맡는다
        raise ValueError("agent_ids and task_descriptions must have the same length")
    if process not in PROCESSES:
        raise ValueError(f"unknown_process:{process}")
    if len(set(agent_ids) | ({manager_agent_id} if manager_agent_id else set())) > MAX_TEAM_AGENTS:
        raise ValueError("team_too_large")
    ids = list(agent_ids)
    if process == "hierarchical" and manager_agent_id is not None and manager_agent_id not in ids:
        ids_for_check = [*ids, manager_agent_id]
    else:
        ids_for_check = ids
    rows = _rows(conn, ids_for_check)
    resolved_provider, resolved_model = llm.resolve_provider_and_model(provider, model)
    evidence: list[str] = []
    delegations: list[dict] = []
    with llm_usage.measure() as usage:
        if process == "hierarchical" and (len(ids) > 1 or manager_agent_id is not None):
            lead_id = manager_agent_id if manager_agent_id is not None else ids[0]
            worker_ids = [a for a in ids if a != lead_id]
            lead = {"agent_id": lead_id, "role_name": rows[lead_id]["role_name"], "instructions": ""}
            workers = [{"agent_id": a, "role_name": rows[a]["role_name"],
                        "instructions": task_descriptions[ids.index(a)] if ids.index(a) < len(task_descriptions) else ""}
                       for a in worker_ids]
            base = task_descriptions[0] if len(set(task_descriptions)) == 1 else "\n\n".join(
                f"[{rows[a]['role_name']}] {task_descriptions[i] if i < len(task_descriptions) else task_descriptions[-1]}"
                for i, a in enumerate(ids))
            expected = _expected(rows[lead_id], (expected_outputs or [""])[0] if expected_outputs else "")
            if not workers:  # 리드만 있으면 순차 한 명과 같다
                return run(conn, [lead_id], task_descriptions[:1], actor_id, provider=provider, model=model,
                           expected_outputs=expected_outputs, on_task_complete=on_task_complete,
                           self_review=self_review, eval_task_type=eval_task_type)
            result = plan_merge.run(conn, lead, workers, base, actor_id, expected_output=expected,
                                    provider=manager_provider or provider, model=manager_model or model,
                                    eval_task_type=eval_task_type)
            # 결과물은 리드가 합친 하나뿐이다(팀원 결과는 중간 산출 — `delegations`에 하위 작업·결과로 남긴다).
            # 호출자는 `agents`마다 대화 답글·산출물을 만들므로, 팀원 결과까지 넣으면 같은 일의 결과물이 여럿 생긴다.
            worker_out = {a["role_name"]: a["output"] for a in result["agents"] if a["agent_id"] != lead_id}
            delegations = [{**d, "output": worker_out.get(d.get("to"))} for d in result.get("delegations") or []]
            evidence.append(result.get("tool_evidence") or "")
            agents = [a for a in result["agents"] if a["agent_id"] == lead_id][-1:]
            for agent in agents:
                _notify(on_task_complete, agent)
            final_output = result["final_output"]
            gate_scores, tcr, eval_meta = result["gate_scores"], result["tcr"], result.get("meta")
        else:
            holder: dict = {}

            def _chain() -> str:
                holder["agents"] = _relay(conn, ids, task_descriptions, actor_id, rows, provider=provider, model=model,
                                          expected_outputs=list(expected_outputs or []),
                                          parallel_ids=set(parallel_agent_ids or []), self_review=self_review,
                                          on_task_complete=on_task_complete, evidence=evidence, usage=usage)
                finals = [a for a in holder["agents"] if a["stage"] == "final"]
                return finals[-1]["output"] if finals else ""

            def _interactions() -> list[dict]:
                finals = [a for a in holder.get("agents") or [] if a["stage"] == "final"]
                return relay_interactions(finals)

            score_label = label or (rows[ids[0]]["role_name"] if len(ids) == 1 else f"팀 실행(순차 {len(ids)}명)")
            scored = agent_evaluation.run_and_score(score_label, _chain, task_type=eval_task_type, long_running=True,
                                                    request=eval_request,
                                                    interactions_fn=_interactions,
                                                    # 근거 자료 = 받은 지시(앞 단계 산출물·요청) + 이번 실행의 도구 결과 —
                                                    # 평가 도구가 숫자·인용·용어를 대조한다(1.3.2)
                                                    evidence=lambda: "\n\n".join([*task_descriptions, *evidence]))
            agents, final_output = holder.get("agents") or [], scored["output"]
            gate_scores, tcr, eval_meta = scored["gate_scores"], scored["tcr"], scored.get("meta")
    # 실제로 쓴 모델을 알린다(2026-12-02) — 로컬 전용 자료를 쓴 실행은 호출마다 로컬 모델로 바뀌었는데(`llm` → `data_policy.
    # enforce`), 결과에는 요청한 클라우드 모델이 적혀 대화·이력의 "사용 모델" 표시가 틀렸다. 같은 규칙으로 다시 판정한다.
    policy_note = None
    try:
        resolved_provider, resolved_model, policy_note = data_policy.enforce(resolved_provider, resolved_model)
    except data_policy.LocalOnlyError as exc:  # 로컬 모델이 없어 호출이 이미 실패했을 경우 — 요청한 모델 그대로 표시
        diagnostics.swallowed("team_runtime.resolved_model", exc)
    return {
        "final_output": final_output,
        "process": process,
        "delegations": delegations,
        "tool_evidence": "\n\n".join(e for e in evidence if e),
        "agents": agents,
        "gate_scores": gate_scores,
        "tcr": tcr,
        "meta": eval_meta,
        "resolved_provider": resolved_provider,
        "resolved_model": resolved_model,
        "policy_note": policy_note,
        "token_usage": _token_usage(usage),
        "memory": None,
        "runtime": "direct",
    }


def run_for_team(
    conn: sqlite3.Connection,
    team_id: int,
    task_id: int,
    actor_id: int,
    *,
    process: str = "sequential",
    provider: str | None = None,
    model: str | None = None,
    manager_agent_id: int | None = None,
    content_type: str = "text",
    on_task_complete: Callable[[dict], None] | None = None,
) -> dict:
    """할 일에 확정 배정된 팀의 활성 Agent 멤버로 실행한다 — 참여자 전원이 같은 지시(할 일 역할·필요 스킬·최신 사람
    작성 자료·산출물 형식)를 받는다. `hierarchical`인데 리드를 안 정했으면 팀의 매니저 역할 Agent를 리드로."""
    from hair_platform import deliverables, teams

    if conn.execute("SELECT id FROM teams WHERE id = ?", (team_id,)).fetchone() is None:
        raise ValueError("team_not_found")
    confirmed = conn.execute(
        "SELECT id FROM assignments WHERE task_id = ? AND resource_type = 'team' AND resource_id = ? AND status = 'confirmed'",
        (task_id, team_id),
    ).fetchone()
    if confirmed is None:
        raise ValueError("team_not_confirmed_for_task")
    agent_ids = teams.active_agent_member_ids(conn, team_id)
    if not agent_ids:
        raise ValueError("team_has_no_active_agents")
    if process == "hierarchical" and manager_agent_id is None:
        manager_agent_id = teams.manager_agent_id_for_team(conn, team_id)
    description = describe_for_team_task(conn, task_id, content_type, deliverables._CONTENT_TYPE_INSTRUCTIONS)
    return run(conn, agent_ids, [description] * len(agent_ids), actor_id, process=process, provider=provider,
               model=model, manager_agent_id=manager_agent_id, on_task_complete=on_task_complete)


def describe_for_team_task(conn: sqlite3.Connection, task_id: int, content_type: str, instructions: dict[str, str]) -> str:
    """할 일을 팀에 맡길 때 참여자 공통 지시 — 할 일 역할·필요 스킬·최신 사람 작성 자료·산출물 형식."""
    task = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
    if task is None:
        raise ValueError("task_not_found")
    latest_human = conn.execute(
        "SELECT content FROM deliverables WHERE task_id = ? AND author_type = 'human' ORDER BY created_at DESC, id DESC LIMIT 1",
        (task_id,),
    ).fetchone()
    required = json.loads(task["required_skills"]) if task["required_skills"] else []
    parts = [f"'{task['role_name']}' 업무를 수행하세요(필요 스킬: {', '.join(required) if required else '없음'})."]
    from hair_platform import brief_flow

    parts += brief_flow.work_request(conn, task_id)
    if latest_human is not None:
        parts.append(f"참고할 사람 작성 자료:\n{latest_human['content']}")
    instruction = presentation_deck.format_instruction(conn, task_id, content_type, instructions)  # 발표 조건(2026-12-08)
    if instruction:
        parts.append(instruction)
    return "\n\n".join(parts) + brief_flow.redo_draft(conn, task_id)
