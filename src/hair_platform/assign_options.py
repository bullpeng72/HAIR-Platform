"""누구에게 맡길까 — 사람·AI 에이전트·파이프라인·팀을 한 목록으로(2026-12-11).

예전엔 업무 요청을 먼저 "할 일로 나누기"로 쪼갠 뒤, 할 일마다 후보 매칭·팀·파이프라인을 세 칸에서 따로 찾아야 했다. 고를 수 있는 것을
모두 모아 추천을 앞에 두고, 누르면 무슨 일이 일어나는지(`effect`)를 함께 돌려준다. AI를 부르지 않는다(비용 없음)."""

from __future__ import annotations

import re
import sqlite3

from hair_platform import agent_start, approvals, assignment, brief_flow, org_policy, pool, pool_catalog, wizard

_SUGGESTION_RE = re.compile(r"\s*\[추천 실행 방식\].*$", re.S)


def brief_title(text: str) -> str:
    """업무 요청의 첫 줄 — 할 일 하나로 맡길 때의 이름."""
    body = _SUGGESTION_RE.sub("", text or "").strip()
    return (body.splitlines()[0] if body else "할 일")[:40]


def build(conn: sqlite3.Connection, user_id: int, role_name: str, skills: list[str], text: str, task_id: int | None = None) -> list[dict]:
    """고를 수 있는 것 전부 — 추천 먼저. `state`가 있으면 이미 배정됐거나 결재를 기다린다."""
    humans, agents = pool.human_pool_candidates(conn), pool.agent_pool_candidates(conn)
    matched = {(s.candidate.type, s.candidate.id) for s in assignment.match_candidates(role_name, skills, humans + agents).top}
    close_roles = {s["role_name"] for s in wizard.close_roles(conn, text)}
    template = brief_flow.suggested_template(conn, text)
    needs_approval = org_policy.ai_assignment_approval() == "required"
    taken = {} if task_id is None else {(r["resource_type"], r["resource_id"]): r["status"] for r in conn.execute(
        "SELECT resource_type, resource_id, status FROM assignments WHERE task_id = ? AND status IN ('requested', 'confirmed')", (task_id,))}
    words = pool_catalog._stems(text)

    def role_in_text(role: str) -> bool:  # "안내문 작성자" — 맡은 역할의 낱말 절반 이상이 요청에 나온다
        own = pool_catalog._stems(role)
        return bool(own) and len(own & words) * 2 >= len(own)

    held = bool(task_id is not None and brief_flow.unfinished_predecessors(conn, task_id))
    ai = "결재 뒤 시작" if needs_approval else "앞선 할 일이 끝나면 시작" if held else "바로 시작"
    items: list[dict] = []

    def add(kind: str, rid: int, name: str, detail: list[str], effect: str, recommended: bool, score: float = 0.0, **extra) -> None:
        items.append({"type": kind, "id": rid, "name": name, "detail": " · ".join(d for d in detail if d), "effect": effect,
                      "recommended": recommended, "score": score, "state": taken.get((kind, rid)), **extra})

    for c in humans:
        s = assignment._score(c, humans, required_skills=skills)
        direct = c.user_id is not None and user_id in (c.user_id, approvals.direct_boss(conn, c.user_id))
        add("human", c.id, c.name or c.role, [c.role, "" if c.is_available else "지금은 맡기 어려움", *s.notes],
            "바로 확정" if direct else "맡을 사람의 상사 결재", c.is_available and (("human", c.id) in matched or role_in_text(c.role)), s.score if c.is_available else -1.0,
            role=c.role, unlinked=c.user_id is None, over_capacity=s.over_capacity)
    names = {r["id"]: r for r in conn.execute("SELECT id, name, role_name, goal, llm_provider, llm_model FROM agent_pool")}
    cloud: dict[tuple, bool] = {}
    for c in agents:
        row = names[c.id]
        key = (row["llm_provider"], row["llm_model"])
        if key not in cloud:
            cloud[key] = agent_start.uses_cloud(conn, c.id)
        s = assignment._score(c, agents, required_skills=skills)
        add("agent", c.id, row["name"] or c.role, [(row["goal"] or "")[:80], *s.notes], ai,
            ("agent", c.id) in matched or c.role in close_roles, s.score, role=c.role, cloud=cloud[key])
    for r in conn.execute("SELECT t.id, t.name, COUNT(s.id) AS n FROM pipeline_templates t JOIN pipeline_stages s ON s.pipeline_template_id = t.id "
                          "WHERE t.is_active = 1 GROUP BY t.id ORDER BY t.name"):
        add("pipeline", r["id"], r["name"], [f"{r['n']}단계를 차례로 — 계획을 사람이 승인"], ai, bool(template and template["id"] == r["id"]), role=r["name"])
    for r in conn.execute("SELECT id, name FROM teams WHERE is_active = 1 ORDER BY name"):
        add("team", r["id"], r["name"], [], "팀 리더의 상사 결재", False, role=r["name"])
    order = {"human": 0, "agent": 1, "pipeline": 2, "team": 3}
    first = {"pipeline": 0, "human": 1, "agent": 2, "team": 3}  # 추천끼리는 절차가 정해진 파이프라인부터
    items.sort(key=lambda i: (i["state"] is None, not i["recommended"], (first if i["recommended"] else order)[i["type"]], -i["score"], i["name"]))
    return items
