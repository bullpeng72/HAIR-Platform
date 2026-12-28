"""단계형 개발 파이프라인 — 사용자 요청(2026-10-18, "BMAD-METHOD
(https://github.com/bmad-code-org/bmad-method)와 하네스 방법론을 참조해,
최소의 HITL, HOTL으로 수준높은 개발 결과물 생성 가능한 개발 Agent 팀을
구성... 각 agent가 역할을 구분해 각 개발 단계별 단독 또는 복수의
에이전트가 순차/병행 처리하며 개발 진행... 다른 업무(시장조사-분석-전략/
기획 수립 등)에도 적용될 수 있도록 일반화").

**현재(2026-12-02, 실행 엔진 단일화 #14)** — 단계 실행은 `stage_runner.
run_stage_agents()` → `team_runtime.run()`(순차 릴레이)·`plan_merge`
(계획 분담)이고, 흐름 제어는 LangGraph(`execution_graph`) 하나다. 지원
모드는 `VALID_MODES`(아래) 넷뿐: `single`/`sequential_relay`/
`plan_merge`/`human`. **CrewAI 기반 `crew_runtime.run_crew()`와
`parallel_delegated`(hierarchical 위임) 모드는 2026-11-26 제거됐다**
(실측에서 리드가 실제로 위임하지 않고 혼자 처리하거나 계획만 요약하는
문제가 반복됐다 — 자세한 내용은 `VALID_MODES` 옆 주석). 아래 "배경"·
"설계 원칙" 문단은 이 모듈이 처음 만들어진 2026-10-18 시점의 동기를
설명하는 역사적 기록이고, 거기 나오는 구체적 구현 설명(`crew_runtime.
run_crew()` 재사용 등)은 지금 코드와 다르다.

**배경(이 모듈을 처음 만들게 된, 2026-10-18 당시의 두 문제)**:
1. `agent_pool`에는 PM/AA/DA/요구분석/스펙작성/코드검증/QA/테스트계획/
   품질관리 등 22개 SW개발 역할이 명확히 구분돼 있는데, 실제 자동 협업
   ("자율 개발 크루")에는 12명만 들어가 있고 나머지 10개 역할은 개별
   `@멘션`으로만 호출 가능할 뿐 자동 파이프라인에 전혀 안 들어간다.
2. Gate A-G 측정은 (당시) `crew_runtime.run_crew()` 안에서 항상 계산
   되지만, 대화창 `@멘션` 경로는 그 결과를 저장/활용하지 않고 버린다.
   결재함(HITL)·품질 기준 연동은 "할 일(Task) 협업 워크스페이스" 경로
   (`deliverables.py`)에만 있다.

**이 모듈의 설계 원칙(BMAD-METHOD 대응, 지금도 유효)** — BMAD는
Analyst/PM/Architect가 만든 계획(PRD+Architecture)을 사람이 **한 번**
승인하면, 그 뒤 Scrum Master가 컨텍스트를 전부 담은 story로 쪼개
Dev→QA Gate(YAML 기준) 반복으로 진행하고, 반복해도 기준을 못 넘기는
경우에만 다시 사람에게 올라간다. 이 모듈은 그 패턴을 그대로 구현한다:
- `pipeline_stages.requires_human_approval`로 "계획 확정" 같은 핵심
  변곡점에만 사람 승인을 두고(기본 시드는 1단계뿐), 나머지는 Gate A-G
  (`min_gate_pass_ratio`) 통과 여부로 자동 진행한다 — 이게 "최소 HITL"의
  실제 구현이다.
- Gate가 fail하면 "무엇이 왜 fail했는지"를 다음 시도의 지시문에 그대로
  적어 재시도시킨다(`max_retry`까지) — "측정만 하고 버림"이 아니라
  실제 피드백 반영 반복개선이다.
- `max_retry`를 넘겨도 fail하면 그때만 사람에게 에스컬레이션한다 —
  "최소지만 0은 아닌" HOTL.

**범용성** — 이 엔진은 "단계(stage) + 역할(role_name)"만 알고 그 역할이
개발자인지 시장조사가인지 전혀 모른다. `pipeline_stages.mode`는
`VALID_MODES`(아래) 중 하나다: `single`(역할 1명) / `sequential_relay`
(역할 N명, 앞사람 결과를 이어받아 순서대로) / `plan_merge`(리드 1명이
세운 계획을 플랫폼이 팀원에게 역할별로 직접 분담·실행시키고 리드가
병합 — 모델의 즉흥 위임에 맡기지 않는다, 2026-11-23 `plan_merge.py`) /
`human`(사람 작업 단계).

**기존 코드와의 관계** — 새 LLM 호출/평가 로직을 만들지 않는다.
`stage_runner.run_stage_agents()`가 반환하는 `gate_scores`/`tcr`/
`agents`를 그대로 쓰고, `approvals.create_approval_chain()`/
`agent_evaluation.record_evaluation()`을 그대로 재사용한다. 이 모듈
자체(단계 실행/Gate 재시도/에스컬레이션 로직)는 호출자가 누구든 전혀
모른다 — "자율 개발 크루" 팀(`teams`/`team_members`)이 Task 협업
워크스페이스에서 직접 호출하든, 대화 `@팀이름` 멘션이 호출하든 똑같이
동작한다.

(2026-10-28 갱신 — 처음 추가됐을 땐 "자율 개발 크루" 팀은 건드리지
않고 하위 호환용 수동 Crew 실행으로만 남겨뒀었다. 사용자 요청
("'자율 개발 크루'의 경우 파이프라인을 참조해 실제 개발 품질을
보장하며 수행될 수 있도록 재구성")으로 이제 그 팀도
`teams.pipeline_template_id`를 통해 이 엔진에 연결돼 있다 —
`conversation_jobs.run_team_mention_job()`/`_run_team_mention_via_
pipeline()` 참고. 연결 안 된 다른 팀은 여전히 기존 단발 Crew 실행
그대로다.)"""

from __future__ import annotations

import contextlib
import json
import re
import sqlite3
from collections.abc import Iterator, Sequence

from hair_platform import diagnostics  # 삼킨 오류 기록(2026-12-02)
from hair_platform import (
    agent_evaluation,
    audit,
    deliverables,
    llm_usage,  # 업무 맥락별 사용량(2026-11-23, P2-11)
    model_output,
    process_learning,  # 배운 점·변경 기록(2026-11-27, AI Native 분석 2단계)
    requirements_traceability_llm,
)

# `plan_merge`(2026-11-23, P2-9 — `plan_merge.py`): 리드 계획 → 팀원 분담 실행 → 리드 병합을 플랫폼이
# 직접 진행한다(위임형처럼 모델의 즉흥 위임에 맡기지 않는다).
# 병행 위임(parallel_delegated, CrewAI hierarchical)은 2026-11-26 제거(P1-7 4단계) — 실측에서 리드가 실제로 위임하지 않고
# 혼자 처리하거나 계획만 요약하는 문제가 반복돼 신규 지정을 막아 뒀고 사용 0건이었다. 남은 단계는 기동 때 계획 분담으로
# 바뀐다(`db._migrate_parallel_delegated_to_plan_merge`).
VALID_MODES = ("single", "sequential_relay", "plan_merge", "human")  # human — 사람 작업 단계(2026-11-29, `human_steps`)
LEAD_MODES = ("plan_merge",)
GATE_IDS = ["A", "B", "C", "D", "E", "F", "G"]


# ---------- 템플릿/단계 CRUD (빌더 UI가 호출) ----------


def create_pipeline_template(
    conn: sqlite3.Connection,
    actor_id: int,
    name: str,
    description: str = "",
    domain: str = "general",
) -> int:
    name = name.strip()
    if not name:
        raise ValueError("empty_name")
    cur = conn.execute(
        "INSERT INTO pipeline_templates (name, description, domain) VALUES (?, ?, ?)",
        (name, description, domain or "general"),
    )
    template_id = cur.lastrowid
    assert template_id is not None
    audit.record(
        conn,
        actor_id,
        "pipeline_template_created",
        "pipeline_template",
        template_id,
        after={"name": name, "domain": domain},
    )
    conn.commit()
    return template_id


def _human_stage_fields(conn: sqlite3.Connection, stage_row) -> dict:
    keys = stage_row.keys()
    user_id = stage_row["human_assignee_user_id"] if "human_assignee_user_id" in keys else None
    name = conn.execute("SELECT username FROM users WHERE id = ?", (user_id,)).fetchone() if user_id else None
    return {"human_assignee_user_id": user_id, "human_assignee_name": name[0] if name else None,
            "human_assignee_role": stage_row["human_assignee_role"] if "human_assignee_role" in keys else None,
            "human_due_hours": stage_row["human_due_hours"] if "human_due_hours" in keys else None,
            **_human_form_fields(stage_row, keys)}


def _human_form_fields(stage_row, keys) -> dict:
    from hair_platform import human_steps

    fields = human_steps.form_fields(stage_row["human_form"]) if "human_form" in keys else []
    return {"human_form": fields, "human_form_text": human_steps.form_spec_text(fields)}


def _stage_to_dict(conn: sqlite3.Connection, stage_row: sqlite3.Row) -> dict:
    agents = conn.execute(
        "SELECT role_name, seq_order, instructions FROM pipeline_stage_agents "
        "WHERE stage_id = ? ORDER BY seq_order, id",
        (stage_row["id"],),
    ).fetchall()
    return {
        "id": stage_row["id"],
        "pipeline_template_id": stage_row["pipeline_template_id"],
        "seq_order": stage_row["seq_order"],
        "name": stage_row["name"],
        "mode": stage_row["mode"],
        "lead_role_name": stage_row["lead_role_name"],
        "instructions": stage_row["instructions"],
        "gate_ids": json.loads(stage_row["gate_ids"]),
        "min_gate_pass_ratio": stage_row["min_gate_pass_ratio"],
        "max_retry": stage_row["max_retry"],
        "requires_human_approval": bool(stage_row["requires_human_approval"]),
        "is_primary_deliverable": bool(stage_row["is_primary_deliverable"]),
        "checks_requirements_traceability": bool(
            stage_row["checks_requirements_traceability"]
        ),
        "is_requirements_source": bool(stage_row["is_requirements_source"]),
        "strict_review": bool(stage_row["strict_review"]) if "strict_review" in stage_row.keys() else False,
        "required_tools": _required_tools(stage_row),  # 필수 도구(2026-11-26, 개선 계획 1-2)
        # 사람 작업 단계(2026-11-29, `human_steps`) — 맡을 사람·역할·기한
        **_human_stage_fields(conn, stage_row),
        # 단계별 모델(2026-11-26, 개선 계획 3-2) — 비어 있으면 대표 Agent의 모델
        "llm_provider": stage_row["llm_provider"] if "llm_provider" in stage_row.keys() else None,
        "llm_model": stage_row["llm_model"] if "llm_model" in stage_row.keys() else None,
        "on_fail_return_stage_id": stage_row["on_fail_return_stage_id"],
        "output_content_type": stage_row["output_content_type"],
        "expected_output": stage_row["expected_output"],
        "agents": [
            {
                "role_name": a["role_name"],
                "seq_order": a["seq_order"],
                "instructions": a["instructions"],
            }
            for a in agents
        ],
    }


def get_pipeline_template(conn: sqlite3.Connection, template_id: int) -> dict | None:
    row = conn.execute(
        "SELECT * FROM pipeline_templates WHERE id = ?", (template_id,)
    ).fetchone()
    if row is None:
        return None
    stages = conn.execute(
        "SELECT * FROM pipeline_stages WHERE pipeline_template_id = ? "
        "ORDER BY seq_order, id",
        (template_id,),
    ).fetchall()
    return {
        "id": row["id"],
        "name": row["name"],
        "description": row["description"],
        "domain": row["domain"],
        "is_active": bool(row["is_active"]),
        "created_at": row["created_at"],
        "stages": [_stage_to_dict(conn, s) for s in stages],
        # 진행 중인 실행 수(2026-11-30, `run_versions`) — 있으면 단계 추가·순서 바꾸기를 받지 않는다(화면이 미리 알린다)
        "active_runs": conn.execute("SELECT COUNT(*) FROM pipeline_runs WHERE pipeline_template_id = ? "
                                    "AND status IN ('running', 'paused_for_approval')", (template_id,)).fetchone()[0],
    }


def list_pipeline_templates(conn: sqlite3.Connection) -> list[dict]:
    rows = conn.execute(
        "SELECT t.*, (SELECT COUNT(*) FROM pipeline_stages s WHERE s.pipeline_template_id = t.id) "
        "AS stage_count FROM pipeline_templates t ORDER BY t.id"
    ).fetchall()
    return [
        {
            "id": r["id"],
            "name": r["name"],
            "description": r["description"],
            "domain": r["domain"],
            "is_active": bool(r["is_active"]),
            "stage_count": r["stage_count"],
            "created_at": r["created_at"],
            "goal_id": r["goal_id"] if "goal_id" in r.keys() else None,  # 목표(2026-12-01, `goals.py`)
            "is_draft": "release_state" in r.keys() and r["release_state"] == "draft",  # 준비 중(2026-12-10, `pipeline_release`)
        }
        for r in rows
    ]


def set_pipeline_template_active(
    conn: sqlite3.Connection, actor_id: int, template_id: int, is_active: bool
) -> None:
    row = conn.execute(
        "SELECT is_active FROM pipeline_templates WHERE id = ?", (template_id,)
    ).fetchone()
    if row is None:
        raise ValueError("pipeline_template_not_found")
    conn.execute(
        "UPDATE pipeline_templates SET is_active = ? WHERE id = ?",
        (1 if is_active else 0, template_id),
    )
    audit.record(
        conn,
        actor_id,
        "pipeline_template_active_changed",
        "pipeline_template",
        template_id,
        before={"is_active": bool(row["is_active"])},
        after={"is_active": is_active},
    )
    conn.commit()


def delete_pipeline_template(
    conn: sqlite3.Connection, actor_id: int, template_id: int
) -> None:
    """`teams.delete_team()`과 같은 수동 FK-safe 연쇄 삭제 패턴 — `PRAGMA
    foreign_keys=ON`이 전역으로 걸려 있어(`db.get_connection()`) 자식
    행이 남아있으면 그냥 DELETE가 IntegrityError로 막힌다. 실행 이력
    (`pipeline_runs`)이 있으면 지우지 않는다 — assignment_history와 같은
    "과거 이력은 감사 목적으로 남긴다" 원칙."""
    row = conn.execute(
        "SELECT * FROM pipeline_templates WHERE id = ?", (template_id,)
    ).fetchone()
    if row is None:
        raise ValueError("pipeline_template_not_found")
    has_runs = conn.execute(
        "SELECT 1 FROM pipeline_runs WHERE pipeline_template_id = ? LIMIT 1",
        (template_id,),
    ).fetchone()
    if has_runs is not None:
        raise ValueError("pipeline_template_has_run_history")
    stage_ids = [
        r["id"]
        for r in conn.execute(
            "SELECT id FROM pipeline_stages WHERE pipeline_template_id = ?",
            (template_id,),
        ).fetchall()
    ]
    for stage_id in stage_ids:
        conn.execute(
            "DELETE FROM pipeline_stage_agents WHERE stage_id = ?", (stage_id,)
        )
    process_learning.purge_template(conn, template_id, stage_ids)
    from hair_platform import pipeline_examples

    pipeline_examples.purge_template(conn, template_id)
    conn.execute(
        "DELETE FROM pipeline_stages WHERE pipeline_template_id = ?", (template_id,)
    )
    conn.execute("DELETE FROM pipeline_templates WHERE id = ?", (template_id,))
    audit.record(
        conn,
        actor_id,
        "pipeline_template_deleted",
        "pipeline_template",
        template_id,
        before={"name": row["name"]},
    )
    conn.commit()


def add_stage(
    conn: sqlite3.Connection,
    actor_id: int,
    template_id: int,
    name: str,
    mode: str,
    agents: list[tuple[str, str]],
    lead_role_name: str | None = None,
    instructions: str = "",
    gate_ids: Sequence[str] | None = None,
    min_gate_pass_ratio: float = 0.0,
    max_retry: int = 2,
    requires_human_approval: bool = False,
    is_primary_deliverable: bool = False,
    checks_requirements_traceability: bool = False,
    is_requirements_source: bool = False,
    on_fail_return_stage_id: int | None = None,
    output_content_type: str = "text",
    expected_output: str = "",
) -> int:
    """`agents`는 `(role_name, instructions)` 튜플 목록, 입력 순서가
    `sequential_relay`의 처리 순서가 된다(`parallel_delegated`는 순서
    무의미 — 리드가 알아서 나눠 위임). `single`은 `agents`가 정확히
    1개여야 한다.

    `expected_output`(사용자 요청, 2026-10-20, "고급 에이전트 관리") —
    이 단계의 `Task.expected_output` 기본값. 빈 문자열이면
    `crew_runtime.run_crew()`의 플랫폼 공통 기본 문구를 그대로 쓴다."""
    name = name.strip()
    if not name:
        raise ValueError("empty_stage_name")
    if mode not in VALID_MODES:
        raise ValueError(f"invalid_mode:{mode!r}")
    if output_content_type not in ("text", "markdown", "html", "code"):
        raise ValueError(f"invalid_output_content_type:{output_content_type!r}")
    if not agents and mode != "human":  # 사람 작업 단계에는 Agent가 없다(2026-11-29)
        raise ValueError("stage_needs_at_least_one_agent")
    if mode == "single" and len(agents) != 1:
        raise ValueError("single_mode_requires_exactly_one_agent")
    if mode in LEAD_MODES:
        if not lead_role_name:
            raise ValueError(f"{mode}_requires_lead_role_name")
        if lead_role_name not in [r for r, _ in agents]:
            raise ValueError("lead_role_name_must_be_in_agents")
        if len(agents) < 2:
            raise ValueError(f"{mode}_requires_at_least_one_coworker")
    template = conn.execute(
        "SELECT id FROM pipeline_templates WHERE id = ?", (template_id,)
    ).fetchone()
    if template is None:
        raise ValueError("pipeline_template_not_found")

    next_seq = conn.execute(
        "SELECT COALESCE(MAX(seq_order), 0) + 1 AS next_seq FROM pipeline_stages "
        "WHERE pipeline_template_id = ?",
        (template_id,),
    ).fetchone()["next_seq"]
    cur = conn.execute(
        "INSERT INTO pipeline_stages (pipeline_template_id, seq_order, name, mode, "
        "lead_role_name, instructions, gate_ids, min_gate_pass_ratio, max_retry, "
        "requires_human_approval, is_primary_deliverable, "
        "checks_requirements_traceability, output_content_type, expected_output, "
        "is_requirements_source, on_fail_return_stage_id) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            template_id,
            next_seq,
            name,
            mode,
            lead_role_name,
            instructions,
            json.dumps(gate_ids or GATE_IDS, ensure_ascii=False),
            min_gate_pass_ratio,
            max_retry,
            1 if requires_human_approval else 0,
            1 if is_primary_deliverable else 0,
            1 if checks_requirements_traceability else 0,
            output_content_type,
            expected_output,
            1 if is_requirements_source else 0,
            on_fail_return_stage_id or None,
        ),
    )
    stage_id = cur.lastrowid
    assert stage_id is not None
    for seq, (role_name, agent_instructions) in enumerate(agents, start=1):
        conn.execute(
            "INSERT INTO pipeline_stage_agents (stage_id, role_name, seq_order, "
            "instructions) VALUES (?, ?, ?, ?)",
            (stage_id, role_name, seq, agent_instructions),
        )
    audit.record(
        conn,
        actor_id,
        "pipeline_stage_added",
        "pipeline_stage",
        stage_id,
        after={"template_id": template_id, "name": name, "mode": mode},
    )
    process_learning.record_change(conn, actor_id, template_id, stage_id, "stage_add", f"단계 추가 — {name}",
                                   None, {"name": name, "mode": mode})
    conn.commit()
    return stage_id


def update_stage(
    conn: sqlite3.Connection, actor_id: int, stage_id: int, **fields
) -> None:
    """허용 필드만 갱신한다 — `agents`/`mode` 변경은 구조가 바뀌므로
    지원하지 않는다(단계를 지우고 새로 만드는 쪽이 안전하다 — 실행
    이력이 `stage_id`를 FK로 참조하는데 구성을 바꿔버리면 과거 이력의
    의미가 틀어진다)."""
    allowed = {
        "name",
        "instructions",
        "gate_ids",
        "min_gate_pass_ratio",
        "max_retry",
        "requires_human_approval",
        "is_primary_deliverable",
        "checks_requirements_traceability",
        "is_requirements_source",
        "on_fail_return_stage_id",
        "output_content_type",
        "expected_output",
        "strict_review",
        "required_tools",
        "llm_provider",
        "llm_model",
        # 사람 작업 단계(2026-11-29, `human_steps`) — 맡을 사람(계정 또는 사람 인력 역할)·기한(시간)
        "human_assignee_user_id",
        "human_assignee_role",
        "human_due_hours",
        "human_form",  # 사람 작업 입력 칸(2026-11-30) — `라벨 | 종류 | 필수 | 선택지` 줄들
    }
    unknown = set(fields) - allowed
    if unknown:
        raise ValueError(f"unsupported_fields:{sorted(unknown)}")
    if "output_content_type" in fields and fields["output_content_type"] not in (
        "text",
        "markdown",
        "html",
        "code",
    ):
        raise ValueError(
            f"invalid_output_content_type:{fields['output_content_type']!r}"
        )
    row = conn.execute(
        "SELECT * FROM pipeline_stages WHERE id = ?", (stage_id,)
    ).fetchone()
    if row is None:
        raise ValueError("pipeline_stage_not_found")
    if not fields:
        return
    set_clauses = []
    values: list[object] = []
    for key, value in fields.items():
        if key == "gate_ids":
            value = json.dumps(value, ensure_ascii=False)
        elif key in ("llm_provider", "llm_model"):
            value = (str(value).strip() or None) if value is not None else None
            if key == "llm_provider" and value is not None and value not in ("anthropic", "openai", "ollama"):
                raise ValueError(f"unsupported_provider:{value}")
        elif key == "required_tools":
            names = [str(t).strip() for t in (value or []) if str(t).strip()]
            known = {r[0] for r in conn.execute("SELECT name FROM tool_pool")}
            unknown_tools = [t for t in names if t not in known]
            if unknown_tools:
                raise ValueError(f"unknown_required_tools:{unknown_tools}")
            value = json.dumps(names, ensure_ascii=False) if names else None
        elif key in (
            "requires_human_approval",
            "is_primary_deliverable",
            "checks_requirements_traceability",
            "is_requirements_source",
            "strict_review",
        ):
            value = 1 if value else 0
        if key == "on_fail_return_stage_id":
            value = value or None  # 0·빈 값 = 해제
        if key == "human_assignee_user_id" and value:
            u = conn.execute("SELECT 1 FROM users WHERE id = ? AND is_active = 1 AND role != 'viewer'", (value,)).fetchone()
            if u is None:
                raise ValueError("invalid_human_assignee")
        elif key == "human_assignee_user_id":
            value = None
        if key == "human_assignee_role":
            value = (str(value).strip() or None) if value else None
        if key == "human_form":
            from hair_platform import human_steps

            form = human_steps.parse_form_spec(str(value) if value else None)  # `fields`(이 함수 인자)와 다른 이름
            value = json.dumps(form, ensure_ascii=False) if form else None
        if key == "human_due_hours":
            if value in (None, "", 0):
                value = None
            elif not (1 <= int(value) <= 720):
                raise ValueError("invalid_human_due_hours")
            else:
                value = int(value)
        set_clauses.append(f"{key} = ?")
        values.append(value)
    values.append(stage_id)
    conn.execute(
        f"UPDATE pipeline_stages SET {', '.join(set_clauses)} WHERE id = ?",
        values,
    )
    audit.record(
        conn,
        actor_id,
        "pipeline_stage_updated",
        "pipeline_stage",
        stage_id,
        after=fields,
    )
    # 변경 기록(2026-11-27) — 실제로 바뀐 값만, 바꾸기 전 값과 함께(효과 비교·되돌리기).
    updated = conn.execute("SELECT * FROM pipeline_stages WHERE id = ?", (stage_id,)).fetchone()
    process_learning.record_stage_update(conn, actor_id, row, updated)
    conn.commit()


def delete_stage(conn: sqlite3.Connection, actor_id: int, stage_id: int) -> None:
    row = conn.execute(
        "SELECT * FROM pipeline_stages WHERE id = ?", (stage_id,)
    ).fetchone()
    if row is None:
        raise ValueError("pipeline_stage_not_found")
    has_runs = conn.execute(
        "SELECT 1 FROM pipeline_run_stages WHERE stage_id = ? LIMIT 1", (stage_id,)
    ).fetchone()
    if has_runs is not None:
        raise ValueError("pipeline_stage_has_run_history")
    conn.execute("DELETE FROM pipeline_stage_agents WHERE stage_id = ?", (stage_id,))
    process_learning.purge_stage(conn, stage_id)
    conn.execute("DELETE FROM pipeline_stages WHERE id = ?", (stage_id,))
    audit.record(
        conn,
        actor_id,
        "pipeline_stage_deleted",
        "pipeline_stage",
        stage_id,
        before={"name": row["name"]},
    )
    process_learning.record_change(conn, actor_id, row["pipeline_template_id"], None, "stage_delete",
                                   f"단계 삭제 — {row['name']}", {"name": row["name"]}, None)
    conn.commit()


def reorder_stage(
    conn: sqlite3.Connection, actor_id: int, stage_id: int, direction: str
) -> None:
    """인접 단계와 `seq_order`를 교체한다(`direction`: "up"|"down")."""
    if direction not in ("up", "down"):
        raise ValueError(f"invalid_direction:{direction!r}")
    row = conn.execute(
        "SELECT * FROM pipeline_stages WHERE id = ?", (stage_id,)
    ).fetchone()
    if row is None:
        raise ValueError("pipeline_stage_not_found")
    comparator = "<" if direction == "up" else ">"
    order_by = "DESC" if direction == "up" else "ASC"
    neighbor = conn.execute(
        f"SELECT * FROM pipeline_stages WHERE pipeline_template_id = ? "
        f"AND seq_order {comparator} ? ORDER BY seq_order {order_by} LIMIT 1",
        (row["pipeline_template_id"], row["seq_order"]),
    ).fetchone()
    if neighbor is None:
        return  # 이미 맨 위/맨 아래 — 조용히 아무 것도 안 함(UI 쪽에서 버튼 비활성 처리와 중복 방어)
    # 실측으로 발견한 버그 — UNIQUE(pipeline_template_id, seq_order) 제약은
    # SQLite에서 즉시(문장 단위로) 검사된다. 두 행의 seq_order를 그대로
    # 맞바꾸면 첫 UPDATE가 상대방이 아직 갖고 있는 값과 충돌해
    # IntegrityError가 난다 — 음수 임시값(절대 실제 seq_order로 쓰이지
    # 않음, `next_seq`는 항상 MAX+1)을 거쳐 3단계로 교체한다.
    conn.execute("UPDATE pipeline_stages SET seq_order = -1 WHERE id = ?", (row["id"],))
    conn.execute(
        "UPDATE pipeline_stages SET seq_order = ? WHERE id = ?",
        (row["seq_order"], neighbor["id"]),
    )
    conn.execute(
        "UPDATE pipeline_stages SET seq_order = ? WHERE id = ?",
        (neighbor["seq_order"], row["id"]),
    )
    audit.record(
        conn,
        actor_id,
        "pipeline_stage_reordered",
        "pipeline_stage",
        stage_id,
        before={"seq_order": row["seq_order"]},
        after={"seq_order": neighbor["seq_order"]},
    )
    process_learning.record_change(conn, actor_id, row["pipeline_template_id"], row["id"], "stage_reorder",
                                   f"단계 순서 — {row['name']}: {row['seq_order']}번 → {neighbor['seq_order']}번",
                                   {"seq_order": row["seq_order"]}, {"seq_order": neighbor["seq_order"]})
    conn.commit()


# ---------- 실행 엔진 ----------


def reap_orphaned_pipeline_runs(conn: sqlite3.Connection, keep: frozenset[int] | set[int] = frozenset()) -> int:
    """실측(2026-11-06, park_member 로드러너 게임 데모) — CrewAI 매니저가
    위임을 반복하다 LLM 컨텍스트 윈도우를 초과하면, 그 예외가 CrewAI/
    LiteLLM 내부에서 로그만 남기고(`ERROR:root:...`) 재시도를 무한히
    반복할 뿐 우리 코드까지 올라오지 않는다 — `run_pipeline_stage_job()`
    의 기존 `try/except`(이 파일 상단)는 "예외가 올라오면" 잡는데, 이
    경우는 예외가 아예 안 올라오고 그 자리에서 영원히 멈춘다(실측:
    `pipeline_runs.status='running'`으로 2시간 넘게 방치, 에러 기록도
    에스컬레이션도 전혀 없었다 — 직접 DB를 찾아 수동으로 'failed'로
    고쳐야 했다).

    `deliverable_execution.reap_orphaned_execution_jobs()`와 같은 전제(이 앱은
    단일 프로세스 — 기동 시점에 `running`으로 남은 행은 전부 이전
    프로세스의 잔재로 확정할 수 있다)로, 서버 재기동 시 이런 멈춘 실행을
    전부 정리한다. 프로세스가 살아있는 동안의 실시간 복구(타임아웃
    워치독)는 이 앱 전체가 공유하는 단일 sqlite3 커넥션을 다른 스레드와
    동시에 쓰게 만들어야 해 더 위험한 변경이라 범위 밖으로 둔다 — 재기동
    (이 세션 전체가 이미 관례로 삼은 WAL-safe 백업 후 재기동)이 그 복구
    지점이 된다."""
    rows = conn.execute(
        "SELECT id FROM pipeline_runs WHERE status = 'running'"
    ).fetchall()
    # 작업 큐에 아직 대기 중인 작업의 행은 남긴다(2026-11-26, P1-6 2단계 — 작업 프로세스가 곧 실행한다).
    rows = [r for r in rows if r["id"] not in keep]
    for row in rows:
        conn.execute(
            "UPDATE pipeline_runs SET status = 'failed', finished_at = datetime('now') "
            "WHERE id = ?",
            (row["id"],),
        )
        # 재시작으로 중단됨 표시(2026-11-25, P1-6) — "이어서 실행"으로 진행 중이던 단계부터 다시 돌릴 수 있다.
        # 자동으로 이어 가지는 않는다: 위 사례처럼 멈춘 실행이 재시작마다 같은 비용을 반복할 수 있어 사람이 확인한다.
        try:
            conn.execute("UPDATE pipeline_runs SET interrupted_at = datetime('now') WHERE id = ?", (row["id"],))
        except sqlite3.OperationalError:
            pass
    if rows:
        conn.commit()
    return len(rows)


# ---------------------------------------------------------------- 앞 단계로 되돌려 다시 진행(2026-12-06)
# 사용자 보고: "파이프라인 중간에 반려한 경우, 이전 특정 단계로 가 수정 후 다시 진행하는 기능이 없다(예: 코드 리뷰 실패 후
# 이후 절차 진행 불가로 처음부터 다시 하거나 더 진행할 수 없음)". 지금까지 사람 반려는 그 단계만 다시 돌렸고, 시도 한도를 다
# 쓰면 실행이 실패로 끝나 처음부터 새로 실행해야 했다. 두 길을 연다:
# - 결재에서 반려하며 "되돌아갈 단계"를 고른다(`execution_graph._node_human_approval`).
# - 실패·중단·완료된 실행을 고른 단계부터 다시 진행한다(`restart_from_stage`).
# 되돌아간 단계는 사람의 사유와 되돌리기 직전 결과(예: 코드 리뷰 지적), 자기 직전 결과물을 받아 고쳐 쓰고, 그 뒤 단계는
# 순서대로 다시 돈다. 끝난 단계 기록·결과물은 지우지 않는다(시도 번호가 이어진다).
RESTARTABLE_STATUSES = ("failed", "cancelled", "completed")
_RETURN_REVIEW_CHARS = 4000
_RETURN_DRAFT_CHARS = 12000


def returnable_stages(conn: sqlite3.Connection, run) -> list[dict]:
    """이 실행이 되돌아갈 수 있는 단계 — 지금 단계와 그 앞 단계(완료된 실행은 전부)."""
    rows = conn.execute(
        "SELECT id, seq_order, name, mode FROM pipeline_stages WHERE pipeline_template_id = ? ORDER BY seq_order",
        (run["pipeline_template_id"],),
    ).fetchall()
    upto = max((r["seq_order"] for r in rows), default=0) if run["status"] == "completed" else run["current_stage_seq"]
    return [dict(r) for r in rows if r["seq_order"] <= upto]


def return_target(conn: sqlite3.Connection, run, stage_id: int):
    stage = conn.execute(
        "SELECT * FROM pipeline_stages WHERE id = ? AND pipeline_template_id = ?",
        (stage_id, run["pipeline_template_id"]),
    ).fetchone()
    if stage is None:
        raise ValueError("이 파이프라인의 단계가 아닙니다")
    if stage["id"] not in {s["id"] for s in returnable_stages(conn, run)}:
        raise ValueError("아직 진행하지 않은 뒤 단계로는 갈 수 없습니다 — 지금 단계나 그 앞 단계를 고르세요")
    return stage


def _latest_output(conn: sqlite3.Connection, run_id: int, stage_id: int) -> str | None:
    row = conn.execute(
        "SELECT output FROM pipeline_run_stages WHERE pipeline_run_id = ? AND stage_id = ? AND output IS NOT NULL "
        "AND output != '' ORDER BY id DESC LIMIT 1", (run_id, stage_id)).fetchone()
    return row["output"] if row else None


def stage_output_for_return(conn: sqlite3.Connection, run_id: int, stage_id: int) -> str | None:
    """단계 골라 다시 진행 모달의 "직접 고쳐 쓰기"가 미리 채워 보여줄 지금 결과물(2026-12-26)."""
    return _latest_output(conn, run_id, stage_id)


def return_note(conn: sqlite3.Connection, run_id: int, from_stage, target, reason: str | None) -> str:
    """되돌아간 단계가 받을 지시 — 사람의 사유, 되돌리기 직전 단계의 결과(검토 지적 등), 이 단계의 직전 결과물."""
    parts = []
    where = f"'{from_stage['name']}' 단계에서" if from_stage is not None and from_stage["id"] != target["id"] else "이 단계에서"
    parts.append(f"\n\n[사람이 {where} 이 단계('{target['name']}')로 되돌려 다시 하도록 했습니다]"
                 + (f" 사유: {reason.strip()}" if reason and reason.strip() else " (사유 입력 없음 — 아래 결과를 보고 고칠 점을 찾으세요)"))
    if from_stage is not None and from_stage["id"] != target["id"]:
        review = _latest_output(conn, run_id, from_stage["id"])
        if review:
            parts.append(f"[되돌리기 직전 '{from_stage['name']}' 단계 결과 — 지적된 문제를 고치세요]\n{review[:_RETURN_REVIEW_CHARS]}")
    draft = _latest_output(conn, run_id, target["id"])
    if draft:
        parts.append(f"[이 단계의 직전 결과물 — 처음부터 새로 쓰지 말고 이것을 고쳐 완성하세요]\n{draft[:_RETURN_DRAFT_CHARS]}")
    return "\n\n".join(parts)


def return_base_input(conn: sqlite3.Connection, run_id: int, task_id: int, target) -> str:
    """되돌아간 단계의 입력 — 처음 받았던 것(바로 앞 단계의 마지막 통과 결과, 첫 단계면 요청 내용)."""
    prev = conn.execute(
        "SELECT prs.output FROM pipeline_run_stages prs JOIN pipeline_stages ps ON ps.id = prs.stage_id "
        "WHERE prs.pipeline_run_id = ? AND ps.seq_order < ? AND prs.status IN ('passed', 'approved') "
        "ORDER BY ps.seq_order DESC, prs.id DESC LIMIT 1", (run_id, target["seq_order"])).fetchone()
    if prev is None:
        return _stage_initial_input(conn, task_id)
    return with_brief_reference(conn, task_id, prev["output"])


def restart_from_stage(conn: sqlite3.Connection, actor_id: int, run_id: int, stage_id: int, reason: str | None) -> dict:
    """실패·중단·완료된 실행을 고른 단계부터 다시 진행하게 한다. 호출자가 `pipeline.stage` 작업을 건다."""
    run = conn.execute("SELECT * FROM pipeline_runs WHERE id = ?", (run_id,)).fetchone()
    if run is None:
        raise LookupError("실행을 찾을 수 없습니다")
    if run["status"] not in RESTARTABLE_STATUSES:
        raise ValueError("실패·중단·완료된 실행만 단계를 골라 다시 진행할 수 있습니다 — 결재를 기다리는 단계는 반려할 때 "
                         "되돌아갈 단계를 고르세요")
    other = conn.execute("SELECT id FROM pipeline_runs WHERE task_id = ? AND id != ? AND status IN ('running', 'paused_for_approval')",
                         (run["task_id"], run_id)).fetchone()
    if other is not None:
        raise ValueError(f"이 할 일에 진행 중인 다른 파이프라인 실행(#{other['id']})이 있습니다")
    target = return_target(conn, run, stage_id)
    from_stage = conn.execute("SELECT * FROM pipeline_stages WHERE pipeline_template_id = ? AND seq_order = ?",
                              (run["pipeline_template_id"], run["current_stage_seq"])).fetchone()
    from hair_platform import brief_flow

    asked = brief_flow.open_change_request(conn, run["task_id"])  # 요청한 사람의 '고쳐 주세요' — 다시 적지 않아도 전달한다(2026-12-11)
    if asked and asked not in (reason or ""):
        reason = f"{reason.strip()}\n요청한 사람: {asked}" if reason and reason.strip() else asked
    note = return_note(conn, run_id, from_stage, target, reason)
    conn.execute(
        "UPDATE pipeline_runs SET status = 'running', current_stage_seq = ?, finished_at = NULL, cancel_requested = 0, "
        "interrupted_at = NULL, return_note = ? WHERE id = ?", (target["seq_order"], note, run_id))
    audit.record(conn, actor_id, "pipeline_run_returned_to_stage", "pipeline_runs", run_id,
                 before={"status": run["status"], "stage_seq": run["current_stage_seq"]},
                 after={"stage_id": target["id"], "stage": target["name"], "stage_seq": target["seq_order"],
                        "reason": (reason or "")[:500]})
    conn.commit()
    return {"run_id": run_id, "status": "running", "stage_id": target["id"], "stage": target["name"],
            "stage_seq": target["seq_order"]}


def _edit_and_advance_note(stage_name: str, reason: str | None) -> str:
    """직접 수정 뒤 다음 단계에 줄 안내 — `return_note()`와 달리 이 단계를 다시 쓰라는 게 아니라, 사람이 이미 고친
    결과를 받아 그대로 이어가라는 뜻이다."""
    note = f"\n\n[사람이 '{stage_name}' 단계 결과물을 직접 고쳐 썼습니다 — 그 내용을 이어받아 이 단계를 진행하세요]"
    if reason and reason.strip():
        note += f" 고친 이유: {reason.strip()}"
    return note


def restart_from_stage_with_edit(
    conn: sqlite3.Connection, actor_id: int, run_id: int, stage_id: int, content: str, reason: str | None
) -> dict:
    """실패·중단·완료된 실행에서, 고른 단계의 결과물을 사람이 직접 고쳐 쓰고 그 다음 단계부터 잇는다(2026-12-26, 사용자
    요청 "몇 단계 전으로 가서 직접 수정하는 기능도 추가"). `restart_from_stage()`와 달리 고른 단계 자체는 AI가 다시 쓰지
    않는다 — 깨끗이 자동 통과한 단계는 결재 대기 자체가 생기지 않아(`execution_graph.py`의 `needs_human_on_pass`) 기존
    `stage_edits.edit_stage_output()`(결재 대기 중인 지금 단계만)으로는 손이 닿지 않았다. 고른 단계가 마지막 단계면 더
    이을 단계가 없어 실행이 그대로 끝난다."""
    run = conn.execute("SELECT * FROM pipeline_runs WHERE id = ?", (run_id,)).fetchone()
    if run is None:
        raise LookupError("실행을 찾을 수 없습니다")
    if run["status"] not in RESTARTABLE_STATUSES:
        raise ValueError("실패·중단·완료된 실행만 단계를 골라 고칠 수 있습니다 — 결재를 기다리는 단계는 결재 화면에서 "
                         "바로 고치세요")
    other = conn.execute("SELECT id FROM pipeline_runs WHERE task_id = ? AND id != ? AND status IN ('running', 'paused_for_approval')",
                         (run["task_id"], run_id)).fetchone()
    if other is not None:
        raise ValueError(f"이 할 일에 진행 중인 다른 파이프라인 실행(#{other['id']})이 있습니다")
    target = return_target(conn, run, stage_id)
    run_stage = conn.execute(
        "SELECT * FROM pipeline_run_stages WHERE pipeline_run_id = ? AND stage_id = ? ORDER BY id DESC LIMIT 1",
        (run_id, stage_id),
    ).fetchone()
    if run_stage is None:
        raise ValueError("이 단계는 아직 실행된 적이 없어 고칠 결과물이 없습니다")
    from hair_platform import stage_edits

    text = (content or "").strip()
    if not text:
        raise ValueError("empty")
    if len(content) > stage_edits.MAX_CONTENT_CHARS:
        raise ValueError("too_long")

    before = run_stage["output"] or ""
    changed = content != before
    if changed and run_stage["deliverable_id"] is not None:
        d = conn.execute("SELECT content FROM deliverables WHERE id = ?", (run_stage["deliverable_id"],)).fetchone()
        if d is not None:
            conn.execute("INSERT INTO deliverable_revisions (deliverable_id, content, edited_by) VALUES (?, ?, ?)",
                         (run_stage["deliverable_id"], d["content"], actor_id))
            conn.execute("UPDATE deliverables SET content = ?, status = 'approved' WHERE id = ?",
                         (content, run_stage["deliverable_id"]))
    conn.execute("UPDATE pipeline_run_stages SET output = ?, status = 'approved' WHERE id = ?",
                 (content, run_stage["id"]))

    next_seq = target["seq_order"] + 1
    has_next = conn.execute(
        "SELECT 1 FROM pipeline_stages WHERE pipeline_template_id = ? AND seq_order = ?",
        (run["pipeline_template_id"], next_seq),
    ).fetchone()
    result_status = "completed" if has_next is None else "running"
    if has_next is None:
        conn.execute(
            "UPDATE pipeline_runs SET status = 'completed', finished_at = datetime('now'), return_note = NULL "
            "WHERE id = ?", (run_id,))
    else:
        note = _edit_and_advance_note(target["name"], reason)
        conn.execute(
            "UPDATE pipeline_runs SET status = 'running', current_stage_seq = ?, finished_at = NULL, cancel_requested = 0, "
            "interrupted_at = NULL, return_note = ? WHERE id = ?", (next_seq, note, run_id))
    n = stage_edits.changed_lines(before, content)
    audit.record(conn, actor_id, "pipeline_run_stage_edited_and_restarted", "pipeline_run_stages", run_stage["id"],
                 before={"content_length": len(before), "run_status": run["status"]},
                 after={"content_length": len(content), "changed_lines": n, "stage": target["name"],
                        "reason": (reason or "")[:500], "run_status": result_status})
    conn.commit()
    return {"run_id": run_id, "status": result_status, "stage_id": target["id"], "stage": target["name"],
            "stage_seq": target["seq_order"], "changed_lines": n}


def resume_interrupted_run(conn: sqlite3.Connection, actor_id: int, run_id: int) -> str:
    """재시작·멈춤 감지로 중단된 실행을 다시 `running`으로 돌린다(2026-11-25, P1-6). 호출자가 `pipeline.stage` 작업
    (`run_pipeline_stage_job` → 그래프 엔진 `continue_pipeline_graph`)을 건다 — 끝난 단계는 다시 하지 않고 진행 중이던
    단계(`current_stage_seq`)부터 잇는다. 체크포인트가 아니라 DB 기록으로 이어 가므로(2026-12-01), 멈춤 감지가 실행을
    실패로 정리하며 체크포인트를 지운 경우와 예전 엔진으로 시작한 실행도 같은 길로 이어진다. 반환값은 늘 'graph'."""
    run = conn.execute("SELECT * FROM pipeline_runs WHERE id = ?", (run_id,)).fetchone()
    if run is None:
        raise ValueError("실행을 찾을 수 없습니다")
    keys = run.keys()
    if run["status"] != "failed" or "interrupted_at" not in keys or not run["interrupted_at"]:
        raise ValueError("서버 재시작으로 중단된 실행만 이어서 실행할 수 있습니다")
    conn.execute(
        "UPDATE pipeline_runs SET status = 'running', finished_at = NULL, interrupted_at = NULL WHERE id = ?",
        (run_id,),
    )
    audit.record(conn, actor_id, "pipeline_run_resumed", "pipeline_runs", run_id,
                 before={"interrupted_at": run["interrupted_at"]},
                 after={"stage_seq": run["current_stage_seq"], "engine": run["engine"] if "engine" in keys else "legacy"})
    conn.commit()
    return "graph"


def start_pipeline_run(
    conn: sqlite3.Connection, actor_id: int, template_id: int, task_id: int, trial: bool = False
) -> int:
    """실행을 시작하고 run id를 돌려준다. `trial` — 아직 켜지 않은 파이프라인의 시운전(`pipeline_release`)."""
    template = conn.execute(
        "SELECT * FROM pipeline_templates WHERE id = ?", (template_id,)
    ).fetchone()
    if template is None:
        raise ValueError("pipeline_template_not_found")
    if not template["is_active"] and not trial:
        raise ValueError("pipeline_template_inactive")
    task = conn.execute("SELECT id FROM tasks WHERE id = ?", (task_id,)).fetchone()
    if task is None:
        raise ValueError("task_not_found")
    stage_count = conn.execute(
        "SELECT COUNT(*) AS c FROM pipeline_stages WHERE pipeline_template_id = ?",
        (template_id,),
    ).fetchone()["c"]
    if stage_count == 0:
        raise ValueError("pipeline_template_has_no_stages")
    already_running = conn.execute(
        "SELECT id FROM pipeline_runs WHERE task_id = ? AND status IN "
        "('running', 'paused_for_approval')",
        (task_id,),
    ).fetchone()
    if already_running is not None:
        raise LookupError("pipeline_already_running_for_task")
    cur = conn.execute(
        "INSERT INTO pipeline_runs (pipeline_template_id, task_id, actor_id) "
        "VALUES (?, ?, ?)",
        (template_id, task_id, actor_id),
    )
    run_id = cur.lastrowid
    assert run_id is not None
    audit.record(
        conn,
        actor_id,
        "pipeline_run_started",
        "pipeline_run",
        run_id,
        after={"template_id": template_id, "task_id": task_id},
    )
    if not trial:  # 첫 실행인데 가치 가설 카드가 비었으면 한 번 알린다(VAL-01, 2026-12-19)
        from hair_platform import value_hypothesis

        value_hypothesis.note_first_run(conn, actor_id, template_id)
    # 실행 = 맡김(2026-12-10) — "내 업무"에 바로 보이게 담당 배정을 함께 확정한다(홈·정기 실행·트리거·대화 모두 이 함수를 지난다).
    from hair_platform import assignments

    assignments.ensure_pipeline_assignment(conn, task_id, template_id, actor_id)
    from hair_platform import brief_flow

    brief_flow.mark_started(conn, task_id)
    conn.commit()
    return run_id


def already_run(conn: sqlite3.Connection, template_id: int, task_id: int) -> bool:
    """이 할 일에서 이 파이프라인이 돌고 있거나 이미 끝났나 — 그렇다면 배정을 확정해도 다시 실행하지 않는다(2026-12-10).
    실패·취소된 실행은 세지 않는다(다시 맡기는 뜻이므로 실행한다)."""
    return conn.execute("SELECT 1 FROM pipeline_runs WHERE pipeline_template_id = ? AND task_id = ? "
                        "AND status IN ('running', 'paused_for_approval', 'completed') LIMIT 1",
                        (template_id, task_id)).fetchone() is not None


def request_pipeline_run_cancel(
    conn: sqlite3.Connection, actor_id: int, run_id: int
) -> dict:
    """사용자 요청(2026-11-17, "Human Agency Scale... 코파일럿... 실행
    중단 요청" → "구현 시작"). `status='running'`이면 지금 당장 멈추지
    않고 `cancel_requested` 플래그만 세워 `_execute_stage_attempt()`가
    다음 안전한 지점(다음 시도/다음 단계 시작 직전)에서 알아서
    멈추게 한다. `status='paused_for_approval'`이면 그 사이에 실행
    중인 배경 작업이 아예 없으므로(사람 결재를 기다리며 그냥 멈춰
    있음) 즉시 'cancelled'로 전이한다. 이미 끝난 실행(`completed`/
    `failed`/`cancelled`)은 취소할 대상이 없어 거부한다."""
    run = conn.execute("SELECT * FROM pipeline_runs WHERE id = ?", (run_id,)).fetchone()
    if run is None:
        raise ValueError("pipeline_run_not_found")
    if run["status"] == "running":
        conn.execute(
            "UPDATE pipeline_runs SET cancel_requested = 1 WHERE id = ?", (run_id,)
        )
        audit.record(
            conn, actor_id, "pipeline_run_cancel_requested", "pipeline_runs", run_id
        )
    elif run["status"] == "paused_for_approval":
        conn.execute(
            "UPDATE pipeline_runs SET status = 'cancelled', finished_at = datetime('now') "
            "WHERE id = ?",
            (run_id,),
        )
        # 기다리던 결재도 닫는다(2026-12-10) — 남겨 두면 멈춘 실행의 결재가 결재함에 계속 떴다.
        conn.execute("UPDATE approvals SET status = 'skipped' WHERE subject_type = 'pipeline_run_stage' AND status IN ('pending', 'waiting') "
                     "AND subject_id IN (SELECT id FROM pipeline_run_stages WHERE pipeline_run_id = ?)", (run_id,))
        audit.record(
            conn, actor_id, "pipeline_run_cancelled", "pipeline_runs", run_id
        )
    else:
        raise ValueError("pipeline_run_already_finished")
    conn.commit()
    run = conn.execute("SELECT * FROM pipeline_runs WHERE id = ?", (run_id,)).fetchone()
    assert run is not None
    return dict(run)


def _gate_pass_ratio(gate_scores: dict, gate_ids=None) -> float:
    """통과 비율 — `gate_ids`(단계 설정)를 주면 그 목록에 든 점수만 센다(2026-11-21, "모든 파이프라인 점검" — C·D·F·G가
    내용과 무관하게 같은 값이라 검증 단계가 매번 사람 검토로 넘어갔다). 측정 안 됨·참고용(낱말확인 등) 항목은 세지 않고,
    셀 것이 없으면 1.0. 규칙은 평가 도구 1.3.2 `pipeline_runs.stage_pass_ratio`(2026-12-08 — 예전엔 여기서 직접 셌다)."""
    from agent_evaluator.pipeline_runs import stage_pass_ratio

    return stage_pass_ratio(gate_scores, gate_ids)


def requirements_traceability_score(
    conn: sqlite3.Connection, run_id: int, stage, stage_output: str
) -> dict | None:
    """요구사항 추적성(1단계 요구사항 대비 이 단계 산출물) — `checks_requirements_traceability`
    단계에서만 잰다. 두 실행 엔진 공통(2026-11-21 — 그래프 엔진은 지금까지 아예 재지
    않았다). 단계 `gate_ids`에 'requirements_traceability'가 있으면 통과 판정에 참여하고,
    없으면 예전처럼 정보 제공용(not_measured)으로만 남긴다."""
    if not stage["checks_requirements_traceability"]:
        return None
    # 기준 문서 = '요구사항 정의 단계'로 지정된 단계의 최신 통과 산출물(2026-11-22). 지정이 없으면
    # 1단계(기존 동작). 여러 단계를 지정했으면 이 단계보다 앞선 것 중 가장 뒤의 것.
    from hair_platform import stage_checks

    requirements = stage_checks.requirements_output(conn, run_id, stage)
    if requirements is None:
        return None
    extra = {}
    if not _checks_code(conn, stage):  # 글 문서만 — 요청에 자료가 없는 요구사항을 빠뜨린 것과 구별한다(2026-12-11)
        brief = conn.execute("SELECT b.raw_text FROM pipeline_runs r JOIN tasks t ON t.id = r.task_id JOIN briefs b ON b.id = t.brief_id "
                             "WHERE r.id = ?", (run_id,)).fetchone()
        subject = stage_checks._subject(conn, run_id, stage)
        if brief is not None and subject is not None:
            extra = {"request": brief["raw_text"], "document": subject["output"]}
    traceability = requirements_traceability_llm.assess_traceability(conn, requirements, stage_output, **extra)
    gate_ids = json.loads(stage["gate_ids"]) if stage["gate_ids"] else []
    if "requirements_traceability" not in gate_ids:
        traceability["not_measured"] = True
    return traceability


def return_target_stage(conn: sqlite3.Connection, stage) -> sqlite3.Row | None:
    """검토 실패 시 되돌아갈 단계(`on_fail_return_stage_id`) — 같은 템플릿의, 이 단계보다 앞선
    단계일 때만. 지정이 없거나 잘못됐으면 None(예전처럼 이 단계만 재시도)."""
    target_id = stage["on_fail_return_stage_id"]
    if not target_id:
        return None
    target = conn.execute(
        "SELECT * FROM pipeline_stages WHERE id = ? AND pipeline_template_id = ?",
        (target_id, stage["pipeline_template_id"]),
    ).fetchone()
    if target is None or target["seq_order"] >= stage["seq_order"]:
        return None
    return target


_REWORK_REVIEW_CHARS = 6000


# '## 판정', '## 1. 최종 판정 — 승인', '**판정**: 보완 요청' — 2026-12-10부터 판정이 없으면 통과시키지 않으므로 흔한 변형도 읽는다.
_VERDICT_HEADING_RE = re.compile(
    r"^#{1,4}[ \t]*(?:\d+[.)][ \t]*)?\**(?:최종|종합|검토)?[ \t]*판정(?:[ \t]*결과)?\**[ \t]*(?=$|[:：—–-])"
    r"|^[ \t]*(?:[-*>][ \t]+)?\**(?:최종|종합|검토)?[ \t]*판정(?:[ \t]*결과)?\**[ \t]*(?=[:：])", re.MULTILINE)
_VERDICT_REWORK_WORDS = ("보완 요청", "보완요청", "반려", "재작성", "수정 요청")
# 승인하면서 앞으로 고칠 곳을 요구하는 표현(조건부 승인) — "수정하면 완성도가 높아집니다", "고쳐야", "오타가 남아 있다".
# 이미 고친 것을 설명하는 문장("'화미팅' 오타→'화상 미팅' 수정 … 반영되었고" — 영업 실측 2차 판정)은 걸리지 않게
# "오타" 단독은 보지 않고, 앞으로의 요구(…하면·…해야·…필요)나 "남아 있음/발견" 같은 현재형만 본다.
_CONDITIONAL_FIX_RE = re.compile(
    r"(?:수정|보완|정정|교정)(?:하면|해야|이 필요|가 필요| 필요|을 권|를 권|하시기|해 주)"
    r"|고치면|고쳐야|바로잡아야|(?:통일|삭제|추가|보강|명시|정리)해야|맞춰야"
    # 2026-11-26 실측(P1-7 영업 메일)에서 놓친 표현 — "승인(조건부) … 확인 후 발송하세요", "… 반영하면 좋습니다"
    r"|조건부|반영하면|반영해야|반영이 필요|확인 후 (?:발송|진행|제출|사용|배포|공유)"
    r"|(?:오타|오기|오탈자|오류)[^.\n]{0,30}?(?:남아|있습니다|있음|있으며|있어|발견)"
    # 2026-12-26 실측(Ollama 실제 리뷰어 출력) — "승인 (수정 권고)"처럼 조사 없이 붙는 "권고/권장"을 놓쳤다.
    r"|(?:수정|보완|정정|교정)(?:[은는을를]?\s*)(?:권고|권장)"
)


def _stage_flag(stage, name: str) -> bool:
    """단계 행(sqlite3.Row 또는 dict)의 선택 플래그 — 예전 스키마(열 없음)면 False."""
    try:
        return bool(stage[name])
    except (IndexError, KeyError):
        return False


def review_verdict(output: str, last: bool = False) -> dict:
    """검토 산출물의 '## 판정' 절에서 승인/보완 요청을 읽는다(2026-11-25). 절 첫 머리(400자)만 본다 —
    본문 다른 곳의 "보완 요청" 언급(예: 과거 이력 설명)으로 잘못 막지 않으려고. 절이 없거나 둘 다
    없으면 `not_measured`. `last` — 여러 사람이 이어 쓴 단계(순차 릴레이)면 마지막 사람의 판정을 읽는다."""
    text = output or ""
    found = list(_VERDICT_HEADING_RE.finditer(text))
    m = (found[-1] if last else found[0]) if found else None
    if not m:
        return {"score": None, "status": "not_measured", "not_measured": True, "passed": False, "verdict": None}
    head = text[m.end(): m.end() + 400]
    nxt = re.search(r"^#{1,4}\s", head, re.MULTILINE)
    if nxt:
        head = head[: nxt.start()]
    rework_at = min((head.find(w) for w in _VERDICT_REWORK_WORDS if w in head), default=-1)
    approve_at = head.find("승인")
    if rework_at < 0 and approve_at < 0:
        return {"score": None, "status": "not_measured", "not_measured": True, "passed": False, "verdict": None}
    rework = rework_at >= 0 and (approve_at < 0 or rework_at <= approve_at)
    if rework:
        return {"score": 0.0, "status": "fail", "not_measured": False, "passed": False, "verdict": "보완 요청"}
    # 조건부 승인(2026-11-25, P0-4 실측 — 계약서 검토): "승인 — … 단, 용어 오타 2곳(면약·지지재권)을 수정하면
    # 완성도가 높아집니다"처럼 승인하면서 고칠 곳을 짚으면, 그 오타가 결과물에 그대로 남았다. 판정 절에서 수정
    # 요구 표현을 찾아 "조건부 승인"으로 표시한다. 기본은 통과(재작성 시간이 들지 않게) — 단계의 "엄격 검토"를
    # 켜면 보완 요청과 같이 되돌린다(`evaluate_stage_gates`).
    conditional = _CONDITIONAL_FIX_RE.search(head[approve_at:] if approve_at >= 0 else head)
    if conditional:
        start = max(head.rfind(".", 0, conditional.start()), head.rfind("\n", 0, conditional.start()), -1) + 1
        end_candidates = [i for i in (head.find(".", conditional.end()), head.find("\n", conditional.end())) if i >= 0]
        note = head[start: (min(end_candidates) + 1) if end_candidates else len(head)].strip(" -—*\n")
        return {"score": 0.5, "status": "conditional", "not_measured": False, "passed": True,
                "verdict": "조건부 승인", "conditional": True, "note": note[:300]}
    return {"score": 1.0, "status": "pass", "not_measured": False, "passed": True, "verdict": "승인"}


# 검토 단계의 판정 기준(2026-12-09, 평가 개선 H2) — 되돌아갈 단계가 지정된 검토 단계는 A(요청 낱말이 결과물에 들어 있나)가
# 아니라 요구사항 추적성과 검토자의 '## 판정'으로 통과를 정한다. 실측(실행 #21 코드 검증): 검토 결과물을 실제 요청과 견주자
# A가 0.70 → 0.60이 돼 검토 단계가 재작업으로 돌 뻔했다 — 검토 결과(체크리스트·판정)를 낱말 수로 재는 것 자체가 맞지 않는다.
# A는 참고로 남긴다(점수·리포트에는 그대로). 추적성도 판정도 재지 못했으면 예전처럼 A로 정한다.
REVIEW_VERDICT_INSTRUCTION = (
    "\n\n[판정 형식] 검토 결과 맨 앞에 '## 판정' 절을 두고 첫 줄에 '승인' 또는 '보완 요청'과 한 줄 이유를 쓰세요. "
    "보완 요청이면 아래에 고칠 위치와 방법을 적으세요. 플랫폼이 이 판정으로 통과·되돌리기를 정합니다."
)


def is_review_stage(stage) -> bool:
    """검토 단계 — 되돌아갈 단계가 지정됐거나, 지시가 판정을 요구하는 단계(최종 판정 단계 등). 단계 이름은 보지 않는다."""
    try:
        if stage["on_fail_return_stage_id"]:
            return True
        return "판정" in (stage["instructions"] or "")
    except (KeyError, IndexError, TypeError):
        return False


def requires_verdict(stage) -> bool:
    """판정이 없으면 통과시키지 않을 단계(2026-12-10) — 되돌아갈 단계가 있거나 판정을 쓰라고 지시한 단계. #21의 코드 검증이
    검토 대신 구현 코드를 그대로 다시 냈는데, 판정이 없어도 막지 않아 통과했다."""
    try:
        return bool(stage["on_fail_return_stage_id"]) or bool(re.search(r"## 판정|판정하", stage["instructions"] or ""))
    except (KeyError, IndexError, TypeError):
        return False


def review_itself_failed(gate_scores: dict) -> bool:
    """검토한 결과가 나쁜 게 아니라 검토 자체가 제대로 되지 않았나 — 그렇다면 작성 단계로 되돌리지 않고 검토를 다시 한다."""
    trace = gate_scores.get("requirements_traceability") or {}
    if not trace.get("not_measured") and trace.get("status") == "fail":
        return False  # 빠진 요구사항을 짚었다 — 고칠 사람에게 보낸다
    verdict = gate_scores.get("review_verdict") or {}
    if verdict.get("missing"):
        return True
    claims = gate_scores.get("claimed_tests") or {}
    return claims.get("status") == "fail" and bool(verdict.get("passed"))


def verdict_instruction(stage) -> str:
    """검토 단계 지시 끝에 붙일 판정 형식 안내 — 지시에 이미 '## 판정'이 있으면 붙이지 않는다."""
    if not is_review_stage(stage):
        return ""
    try:
        text = stage["instructions"] or ""
    except (KeyError, IndexError, TypeError):
        text = ""
    return "" if "## 판정" in text else REVIEW_VERDICT_INSTRUCTION


def review_decision_gates(stage, gate_scores: dict, stage_gate_ids, verdict: dict | None):
    """통과 비율에 셀 점검 id — 검토 단계면 A 대신 요구사항 추적성·검토 판정(잰 것만). 그 밖은 단계 설정 그대로."""
    if not is_review_stage(stage) or not stage_gate_ids or "A" not in stage_gate_ids:
        return stage_gate_ids
    trace = gate_scores.get("requirements_traceability")
    trace_measured = ("requirements_traceability" in stage_gate_ids and isinstance(trace, dict)
                      and not trace.get("not_measured"))
    verdict_measured = verdict is not None and not verdict.get("not_measured")
    if not (trace_measured or verdict_measured):
        return stage_gate_ids  # 판단할 신호가 없으면 예전처럼 A로
    a = gate_scores.get("A")
    if isinstance(a, dict):
        a["advisory"] = True  # 검토 단계에서는 참고 — 확인할 점·통과 판정에 세지 않는다
        a["note"] = "검토 단계는 요구사항 추적성·검토 판정으로 통과를 정합니다(A는 참고)"
    ids = [g for g in stage_gate_ids if g != "A"]
    if verdict_measured:
        ids.append("review_verdict")
    return ids


def no_shortening_checklist(previous_output: str | None) -> str:
    """재작성 때 앞 원고 섹션이 사라지지 않게 — 소제목을 체크리스트로 못박는다(2026-12-25, 파이프라인
    품질 테스트 실측). "지적되지 않은 부분은 유지하라"는 말만으로는 다시 쓰다가 분량이 크게 줄거나
    기존 섹션이 통째로 빠지는 일이 반복됐다(제안서 작성·영업 제안 메일에서 같은 경로로, '표현 검토'
    같은 같은 단계 재시도 경로에서도 재현). 검토가 실제로 거는 기준(`doc_checks.check()`의 "앞 원고에
    있던 섹션이 사라졌습니다")과 지시문을 일치시킨다 — 같은 단계 재시도·되돌아온 재작성 두 경로 모두
    이 함수를 공유한다."""
    from hair_platform import doc_checks

    heading_list = doc_checks.headings(previous_output) if previous_output else []
    if not heading_list:
        return ""
    return "\n\n[유지해야 할 소제목 목록 — 다시 쓴 글에 이 중 하나라도 빠지면 안 됩니다] " + "; ".join(heading_list)


def rework_feedback(conn: sqlite3.Connection, run_id: int, stage) -> str:
    """이 단계로 되돌아온 검토 의견(2026-11-22, 하드코딩·스텁 점검 4순위) — 이 단계를 되돌아갈
    곳으로 지정한 검토 단계가 이 단계의 마지막 시도 뒤에 Gate 미달로 끝났으면, 그 검토 산출물과
    미통과 사유를 다시 쓰기 지시로 돌려준다. 예전에는 검토 단계만 재시도해, 검토자가 결함을
    짚어도 고칠 사람이 없어 결국 사람 검토로 넘어갔다(사업/기획 2차 실측).

    2026-12-25 — 재작성 퇴행을 막는 체크리스트는 `no_shortening_checklist()` 참고."""
    last_own = conn.execute(
        "SELECT MAX(id) FROM pipeline_run_stages WHERE pipeline_run_id = ? AND stage_id = ?",
        (run_id, stage["id"]),
    ).fetchone()[0] or 0
    row = conn.execute(
        "SELECT prs.output, prs.gate_scores, ps.name FROM pipeline_run_stages prs "
        "JOIN pipeline_stages ps ON ps.id = prs.stage_id "
        "WHERE prs.pipeline_run_id = ? AND ps.on_fail_return_stage_id = ? "
        "AND prs.status = 'failed_retrying' AND prs.id > ? ORDER BY prs.id DESC LIMIT 1",
        (run_id, stage["id"], last_own),
    ).fetchone()
    if row is None:
        return ""
    from hair_platform import review_findings

    scores = json.loads(row["gate_scores"] or "{}")
    summary = _gate_failure_summary(scores)
    to_fix = review_findings.to_fix((scores.get("review_findings") or {}).get("items") or [])
    review = (row["output"] or "")[:_REWORK_REVIEW_CHARS]
    draft_row = conn.execute(
        "SELECT output FROM pipeline_run_stages WHERE pipeline_run_id = ? AND stage_id = ? "
        "AND status IN ('passed', 'approved') ORDER BY id DESC LIMIT 1",
        (run_id, stage["id"]),
    ).fetchone()
    checklist = no_shortening_checklist(draft_row["output"] if draft_row else None)
    return (
        f"\n\n[되돌아온 검토 결과 — '{row['name']}' 단계, 미통과: {summary}]\n{review}\n\n"
        "위 검토 의견을 반영해 직전 초안을 고친 완성본 전체를 다시 작성하세요. 지적된 곳만 고치고, "
        "그 외 문장·섹션은 한 글자도 지우거나 줄이지 마세요 — 분량을 줄이거나 섹션을 통째로 빼는 것은 "
        "고치는 게 아니라 새로 쓰는 것입니다. 사실·수치는 근거 없이 바꾸지 마세요." + checklist + to_fix
    )


def _required_tools(stage) -> list[str]:
    try:
        raw = stage["required_tools"] if "required_tools" in stage.keys() else None
    except (AttributeError, IndexError):
        raw = stage.get("required_tools") if isinstance(stage, dict) else None
    if not raw:
        return []
    value = json.loads(raw) if isinstance(raw, str) else raw
    return [str(t) for t in value if str(t).strip()]


def _gate_failure_summary(gate_scores: dict) -> str:
    # 미달 = 평가 도구 `findings.check_status`의 "fail"(2026-12-08) — 예전엔 참고 항목(장 수 등)과 `passed`가 없는 항목까지
    # 미달로 넘겨, 에이전트가 고칠 필요 없는 것을 고치라고 받았다.
    from agent_evaluator.findings import check_status

    failed = [
        f"{gid}({g.get('score')})"
        for gid, g in gate_scores.items()
        if not str(gid).startswith("_") and check_status(g) == "fail"
    ]
    # 엄격 검토로 되돌아온 조건부 승인(2026-11-25, P0-4) — 고칠 곳을 그대로 짚어 준다.
    verdict = gate_scores.get("review_verdict")
    if isinstance(verdict, dict) and verdict.get("conditional") and verdict.get("note"):
        failed.append(f"검토자가 고치라고 한 곳: {verdict['note']}")
    # 필수 도구(2026-11-26, 개선 계획 1-2) — 무엇을 다르게 해야 하는지 분명하게.
    # 왜 안 됐는지(2026-12-10) — "deliverable_runnable(0.0)"만으로는 무엇을 고칠지 알 수 없었다.
    runnable = gate_scores.get("deliverable_runnable")
    if isinstance(runnable, dict) and runnable.get("status") == "fail" and runnable.get("reasons"):
        failed.append("실제로 실행해 확인한 문제: " + " / ".join(str(r) for r in runnable["reasons"][:5]))
    for key in ("claimed_tests", "review_verdict", "document_check"):
        g = gate_scores.get(key)
        if isinstance(g, dict) and not g.get("passed") and g.get("reason"):
            failed.append(str(g["reason"]))
    tools = gate_scores.get("required_tools")
    if isinstance(tools, dict) and not tools.get("not_measured") and not tools.get("passed"):
        failed.append(
            "필수 도구를 실제로 부르지 않았습니다(" + ", ".join(tools.get("missing") or []) + ") — 결과를 적기 전에 "
            "반드시 그 도구를 호출하고, 도구가 돌려준 결과를 그대로 근거로 쓰세요(호출 기록이 남아 확인됩니다)"
        )
    # 용어·수치 불일치(2026-12-25, 파이프라인 8개 전수 재검증) — 점수만 보여주면("term_consistency(0.8)")
    # 재시도해도 "어느 쪽이 맞는지" 몰라 다른 방식으로 다시 틀렸다(재무 분석: "건건비"↔"인건비" 표기 혼동,
    # 계약서 검토: 이자율 연율 환산이 문서 안에서 월 30%·연 365%로 계속 바뀜). 찾은 낱말·문장을 그대로 짚어준다.
    term = gate_scores.get("term_consistency")
    if isinstance(term, dict) and term.get("suspects"):
        pairs = "; ".join(f"'{s['found']}'→'{s['expected']}'(문맥: {s['context']})" for s in term["suspects"][:5])
        failed.append(f"용어 표기가 근거 자료와 다릅니다({pairs}) — 근거 자료의 표기를 그대로 쓰고, 문서 전체에서 하나로 통일하세요")
    numeric = gate_scores.get("numeric_grounding")
    if isinstance(numeric, dict) and numeric.get("unsupported"):
        claims = "; ".join(f"'{c['text']}'(문장: {c['sentence']})" for c in numeric["unsupported"][:5])
        failed.append(
            f"근거 자료 숫자로 재현되지 않는 수치가 있습니다({claims}) — 계산이 맞으면 계산식을 덧붙이고, "
            "틀렸으면 근거대로 고치되, 문서 전체에서 같은 계산 기준으로 통일하세요"
        )
    return ", ".join(failed) if failed else "(세부 사유 없음)"


def _stage_initial_input(conn: sqlite3.Connection, task_id: int) -> str:
    """1단계(이전 산출물이 없는 단계)의 입력 — `run_crew_for_team()`과
    같은 패턴: Task의 role_name/required_skills + 최신 사람 작성
    deliverable.

    실측 버그(2026-11-08, park_member 로드러너 게임 데모) — 이 함수가
    지금까지 Task를 낳은 Brief의 `raw_text`(사용자가 실제로 쓴 요청
    원문, 예: "격자 기반 맵에서 플레이어가 금을 모으고... 바닥을
    일시적으로 뚫어 적을 가두는 고전 아케이드 게임")를 **전혀 안
    읽었다** — 1단계(요구사항 분석가)는 Task의 짧은 role_name만 보고
    매번 그 이름을 제멋대로 해석했다("로드러너"를 "Road Runner" 점프
    게임으로 오해하는 식). Brief 본문을 추가로 넘겨 이 공백을 메운다
    — Task 1건이 Brief 1건에 N:1로 묶이므로(`tasks.brief_id`), 다른
    Task와 같은 브리프를 공유해도 전혀 문제없다."""
    task = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
    required_skills = json.loads(task["required_skills"])
    skills_text = ", ".join(required_skills) if required_skills else "없음"
    parts = [f"'{task['role_name']}' 업무를 수행하세요(필요 스킬: {skills_text})."]
    brief = conn.execute(
        "SELECT raw_text FROM briefs WHERE id = ?", (task["brief_id"],)
    ).fetchone()
    if brief is not None and brief["raw_text"].strip():
        parts.append(f"원 업무 요청(Brief) 전문:\n{brief['raw_text']}")
    latest_human = conn.execute(
        "SELECT content FROM deliverables WHERE task_id = ? AND author_type = 'human' "
        "ORDER BY created_at DESC, id DESC LIMIT 1",
        (task_id,),
    ).fetchone()
    if latest_human is not None:
        parts.append(f"참고할 사람 작성 자료:\n{latest_human['content']}")
    from hair_platform import brief_flow

    parts += brief_flow.predecessor_results(conn, task_id) + brief_flow.change_note(conn, task_id)  # 앞선 할 일의 결과·고칠 점(2026-12-11)
    return "\n\n".join(parts)


def with_brief_reference(conn: sqlite3.Connection, task_id: int, prior_output: str) -> str:
    """2단계 이후의 입력 — 이전 단계 산출물 + 원 업무 요청(Brief) 전문(참고용).

    실측(2026-11-21, 실적 보고 파이프라인 실제 실행): Brief는 1단계에만 들어가고 이후
    단계는 직전 산출물만 받았다. 2단계 산출물이 깨지자(도구 호출 문자열뿐) 3·4단계가
    원 요청의 목표 52억·영업이익·지역 비중을 잃고 '확인 필요'로 채웠고, 4단계 요구사항
    추적성 검사가 바로 그 항목들을 누락으로 잡았다. 앞 단계가 무엇을 내든 원 요청을
    다시 확인할 수 있게 모든 단계에 함께 넣는다(두 실행 엔진 공통)."""
    task = conn.execute("SELECT brief_id FROM tasks WHERE id = ?", (task_id,)).fetchone()
    brief = (
        conn.execute("SELECT raw_text FROM briefs WHERE id = ?", (task["brief_id"],)).fetchone()
        if task is not None
        else None
    )
    if brief is None or not (brief["raw_text"] or "").strip():
        return prior_output
    return (
        f"{prior_output}\n\n[원 업무 요청(Brief) — 모든 단계 공통 참고, 수치·조건은 여기서 "
        f"확인하세요]\n{brief['raw_text']}"
    )


def _resolve_role_agent_id(conn: sqlite3.Connection, role_name: str) -> int:
    row = conn.execute(
        "SELECT id FROM agent_pool WHERE role_name = ? AND status = 'active'",
        (role_name,),
    ).fetchone()
    if row is None:
        raise ValueError(f"stage_role_not_active_or_missing:{role_name!r}")
    return row["id"]


def repair_stage_language(
    conn: sqlite3.Connection,
    stage_output: str,
    stage_provider: str | None,
    stage_model: str | None,
    actor_id: int,
    evidence: str | None = None,
) -> str:
    """언어 품질 검사 + 자동 교정 1회(2026-11-24, P2-12 실측) — 대화·댓글·단독 실행 경로는
    이미 `language_qa.repair_output`을 거치는데 파이프라인 단계 산출물만 빠져 있어, 재무
    보고서 "작성" 단계에 "1周内" 같은 한자가 그대로 남아 검토 단계에서야 지적됐다. 두 엔진
    (classic·graph)이 Gate 채점 전에 이 함수로 교정해 다음 단계·최종 결과물이 교정본을 받는다.
    교정 모델은 단계가 실제로 쓴 모델(대표 Agent 설정 → 플랫폼 기본)이고, 문제 조각이 없으면
    LLM을 호출하지 않는다."""
    from hair_platform import language_qa
    from hair_platform import llm as _llm

    try:
        provider, model = _llm.resolve_provider_and_model(stage_provider, stage_model)
    except Exception as _exc:  # noqa: BLE001 — 교정 모델을 못 정하면 교정 없이 진행
        diagnostics.swallowed("pipeline_runtime.repair_stage_language", _exc)
        return stage_output
    # 사전에 없는 낱말 교정도 같은 함수가 한다(2026-12-06 — 모든 응답 경로 공통으로 옮김).
    return language_qa.repair_output(conn, stage_output, provider, model, actor_id, "pipeline_stage", evidence=evidence)


def _resolve_stage_llm(
    conn: sqlite3.Connection, stage: sqlite3.Row
) -> tuple[str | None, str | None]:
    """실측(2026-11-06, park_member 로드러너 게임 데모) — `crew_runtime.
    run_crew()`는 호출자가 넘긴 단 하나의 `provider`/`model`로 크루
    전체의 LLM을 통일한다(함수 자체 설계 — Crew 하나에 LLM 하나).
    그런데 이 모듈의 `_execute_stage_attempt()`는 지금까지 `provider`/
    `model`을 전혀 안 넘겼다 — 그래서 매번 "지정 없음" → 자동판별
    (Anthropic 키 없으면 OpenAI) 경로를 탔다. "AI 에이전트 관리" 화면
    에서 각 역할별로 Ollama 모델을 지정해둬도(`agent_pool.llm_provider`/
    `llm_model`) **파이프라인 경로에서는 그 설정이 전혀 적용되지 않고
    있었다** — 설정과 실제 실행이 완전히 어긋나 있던 실제 버그.

    이 단계의 "대표 Agent"(parallel_delegated면 리드, 아니면 첫 번째
    참여 Agent — `run_crew()`가 크루 전체에 LLM 하나만 쓰는 설계이므로
    여러 참여 Agent 중 하나를 대표로 고를 수밖에 없다) 저장된 provider/
    model을 그대로 돌려준다. 그 Agent에 provider/model이 아직 설정 안
    돼 있으면(`NULL`) `(None, None)`을 돌려줘 기존 동작(자동판별)을
    그대로 유지한다 — 이 수정으로 "설정 안 한 기존 Task"가 갑자기
    달라지지 않는다."""
    # 단계별 모델(2026-11-26, 개선 계획 3-2) — 지정돼 있으면 Agent 설정보다 우선. 여러 파이프라인이 같은 Agent(업무 요구사항
    # 분석가 등)를 쓰므로, Agent 모델을 바꾸지 않고 이 단계만 작은 모델로 보낼 수 있게 한다.
    keys = stage.keys() if hasattr(stage, "keys") else []
    if "llm_provider" in keys and stage["llm_provider"]:
        return stage["llm_provider"], stage["llm_model"] or None
    representative_role = (
        stage["lead_role_name"]
        if stage["mode"] in LEAD_MODES and stage["lead_role_name"]
        else None
    )
    if representative_role is None:
        first_agent = conn.execute(
            "SELECT role_name FROM pipeline_stage_agents WHERE stage_id = ? "
            "ORDER BY seq_order, id LIMIT 1",
            (stage["id"],),
        ).fetchone()
        if first_agent is None:
            return None, None
        representative_role = first_agent["role_name"]
    agent_row = conn.execute(
        "SELECT llm_provider, llm_model FROM agent_pool WHERE role_name = ? "
        "AND status = 'active'",
        (representative_role,),
    ).fetchone()
    if agent_row is None:
        return None, None
    return agent_row["llm_provider"], agent_row["llm_model"]


def record_stage_started_at(conn: sqlite3.Connection, run_id: int, run_stage_id: int | None) -> None:
    """방금 만든 단계 기록에 이 단계의 시작 시각(실행 행의 `stage_started_at`)을 남긴다(2026-11-25, P0-3).
    예상 남은 시간(`estimate_remaining`)이 과거 단계 소요 시간을 계산하는 데 쓴다. 커밋은 호출자."""
    if run_stage_id is None:
        return
    try:
        conn.execute(
            "UPDATE pipeline_run_stages SET started_at = "
            "(SELECT stage_started_at FROM pipeline_runs WHERE id = ?) WHERE id = ?",
            (run_id, run_stage_id),
        )
    except sqlite3.OperationalError:  # 마이그레이션 전 — 추정만 못 할 뿐 실행은 계속
        pass


# 예상 남은 시간(2026-11-25, P0-3) — 같은 템플릿 같은 단계의 최근 기록(최대 5회)의 평균 소요 시간으로 추정한다.
# 사람 승인을 기다린 시간은 단계 시작 전이라 들어가지 않는다. 기록이 없는 단계가 하나라도 있으면 그만큼 모른다고 표시.
_ETA_HISTORY_RUNS = 5


def estimate_remaining(conn: sqlite3.Connection, run) -> dict | None:
    """{"remaining_seconds", "known_stages", "unknown_stages", "basis"} — 실행 중이 아니거나 추정할 기록이 없으면 None."""
    if run["status"] != "running":
        return None
    try:
        stages = conn.execute(
            "SELECT id, seq_order FROM pipeline_stages WHERE pipeline_template_id = ? AND seq_order >= ? "
            "ORDER BY seq_order",
            (run["pipeline_template_id"], run["current_stage_seq"] or 1),
        ).fetchall()
        total = 0.0
        known = unknown = 0
        basis = 0
        for st in stages:
            rows = conn.execute(
                "SELECT (julianday(created_at) - julianday(started_at)) * 86400.0 AS sec FROM pipeline_run_stages "
                "WHERE stage_id = ? AND started_at IS NOT NULL AND pipeline_run_id != ? "
                "AND status IN ('passed', 'approved', 'awaiting_approval') ORDER BY id DESC LIMIT ?",
                (st["id"], run["id"], _ETA_HISTORY_RUNS),
            ).fetchall()
            secs = [r["sec"] for r in rows if r["sec"] is not None and r["sec"] >= 0]
            if not secs:
                unknown += 1
                continue
            avg = sum(secs) / len(secs)
            if st["seq_order"] == run["current_stage_seq"] and run["stage_started_at"]:
                elapsed = conn.execute(
                    "SELECT (julianday('now') - julianday(?)) * 86400.0", (run["stage_started_at"],)
                ).fetchone()[0] or 0.0
                avg = max(avg - elapsed, 0.0)
            total += avg
            known += 1
            basis = max(basis, len(secs))
    except sqlite3.OperationalError:
        return None
    if known == 0:
        return None
    return {"remaining_seconds": int(total), "known_stages": known, "unknown_stages": unknown, "basis": basis}


class StageAbandoned(RuntimeError):
    """멈춤 감시가 이미 이 단계 시도를 정리했다 — 뒤늦게 끝난 결과는 쓰지 않는다."""


class StageWatchdog:
    """단계 멈춤 감시(2026-11-26, P1-7 3단계 — 실측: 그래프 엔진 + 직접 실행에서 도구 호출 직후 프로세스가 잠금 대기로
    21분간 멈췄고, 다시 돌리면 재현되지 않았다(간헐). 원인을 찾을 때까지 운영이 무한정 묶이지 않게 한다).

    단계가 도는 동안 진행 문구·작성 중 미리보기(`progress.touch`)가 `stall_seconds` 동안 한 번도 없으면 멈춘 것으로 본다:
    모든 스레드의 파이썬 스택을 활동 기록에 남기고(원인 추적용), 실행을 "재시작으로 중단됨"과 같은 상태로 표시해
    "이어서 실행"으로 다시 돌릴 수 있게 한다. 멈춘 스레드는 강제로 끝낼 수 없으므로, 나중에 깨어나도 결과를 쓰지 못하게
    이 시도를 `abandoned`로 표시한다(`stage_progress`가 블록을 나올 때 `StageAbandoned`). 이어서 실행한 새 시도는
    자기 감시 객체를 따로 가지므로 영향이 없다."""

    def __init__(self, conn: sqlite3.Connection, run_id: int, stage, stall_seconds: float, poll_seconds: float):
        import threading

        self.conn, self.run_id, self.stage = conn, run_id, stage
        self.stall_seconds, self.poll_seconds = stall_seconds, poll_seconds
        self.abandoned = False
        self._stop = threading.Event()
        self._started = None
        self._thread = threading.Thread(target=self._watch, name=f"hair-stage-watchdog-{run_id}", daemon=True)

    def start(self) -> None:
        import time

        self._started = time.monotonic()
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def _idle_seconds(self) -> float:
        import time

        from hair_platform import progress

        last = progress.last_activity("pipeline_runs", self.run_id) or 0.0
        return time.monotonic() - max(last, self._started or 0.0)

    def _watch(self) -> None:
        while not self._stop.wait(self.poll_seconds):
            idle = self._idle_seconds()
            if idle >= self.stall_seconds:
                self._abandon(idle)
                return

    def _abandon(self, idle: float) -> None:
        import faulthandler
        import tempfile

        self.abandoned = True
        stacks = ""
        try:
            with tempfile.TemporaryFile("w+") as f:
                faulthandler.dump_traceback(file=f, all_threads=True)
                f.seek(0)
                stacks = f.read()[-30000:]
        except Exception as _exc:  # noqa: BLE001 — 스택을 못 남겨도 정리는 한다
            diagnostics.swallowed("pipeline_runtime.StageWatchdog._abandon", _exc)
            stacks = "(스택을 남기지 못했습니다)"
        minutes = int(idle // 60)
        try:
            from hair_platform import db

            # `with self.conn:`이 아니다(2026-12-22, 더 심각한 걸 발견) — `self.conn`은 보통 `db.ThreadLocalConnection`인데,
            # 그 `__exit__`은 트랜잭션을 끝내는 게 아니라 **연결 전체를 닫는다**(`db.py`의 `with db.get_connection(path) as
            # conn:` 용법과 맞추려고 정의됨). 멈춤이 한 번이라도 나면 이 줄에서 서버 전체가 쓰는 연결이 닫혀, 그 뒤 모든
            # 요청의 DB 접근이 "Cannot operate on a closed database"로 죽었을 것이다(흔적도 못 남길 뻔했다 — 바로 다음
            # 줄들이 전부 이 예외로 실패해 `except sqlite3.Error`에 걸리는데, 그마저 2026-12-22 전엔 조용히 삼켰다).
            with db.transaction(self.conn):
                self.conn.execute(
                    "UPDATE pipeline_runs SET status = 'failed', finished_at = datetime('now'), "
                    "interrupted_at = datetime('now'), progress = ? WHERE id = ? AND status = 'running'",
                    (f"멈춤 감지 — {minutes}분 동안 진척이 없어 중단했습니다(이어서 실행 가능)", self.run_id),
                )
            actor = self.conn.execute("SELECT actor_id FROM pipeline_runs WHERE id = ?", (self.run_id,)).fetchone()
            if actor is not None:
                audit.record(self.conn, actor[0], "pipeline_stage_stalled", "pipeline_runs", self.run_id,
                             after={"stage": self.stage["name"], "idle_seconds": int(idle), "stacks": stacks})
                self.conn.commit()
        except sqlite3.Error as exc:  # 멈춤을 기록하는 마지막 시도 — DB 경합으로 이마저 실패해도 흔적은 남긴다(2026-12-22)
            diagnostics.swallowed("pipeline_runtime.StageWatchdog._abandon.mark_failed", exc)


def _stall_seconds() -> float:
    import os

    try:
        return float(os.environ.get("HAIR_STAGE_STALL_SECONDS", "2700"))
    except ValueError:
        return 2700.0


@contextlib.contextmanager
def stage_progress(conn: sqlite3.Connection, run_id: int, stage, attempt: int | None = None) -> Iterator[None]:
    """단계 실행 중 진행 표시(2026-11-24, P0-2 "파이프라인 진행률") — 두 엔진이 단계를 돌리는 동안 감싼다.
    단계 시작 시각과 첫 문구를 남기고, 그 안의 `progress.report()`(CrewAI 작업·도구 이벤트, 단일 Agent
    호출의 조회·생성·교정 단계)와 작성 중 미리보기가 이 실행 행에 기록된다. 멈춤 감시(`StageWatchdog`,
    `HAIR_STAGE_STALL_SECONDS`, 기본 45분 — 0이면 끔)도 같이 돈다."""
    import os

    from hair_platform import progress

    try:
        conn.execute(
            "UPDATE pipeline_runs SET stage_started_at = datetime('now'), progress = ?, "
            "progress_at = datetime('now') WHERE id = ?",
            (f"'{stage['name']}' 시작", run_id),
        )
        conn.commit()
    except sqlite3.OperationalError:  # 컬럼이 생기기 전(마이그레이션 도중) — 표시 없이 진행
        pass
    stall = _stall_seconds()
    watchdog = None
    if stall > 0:
        poll = float(os.environ.get("HAIR_STAGE_WATCHDOG_POLL_SECONDS", "30") or 30)
        watchdog = StageWatchdog(conn, run_id, stage, stall, poll)
        watchdog.start()
    from hair_platform import tool_audit  # 도구 사용 기록을 (실행, 단계, 시도)에 잇는다(2026-11-26, 개선 계획 1-1)

    try:
        with progress.reporting(conn, "pipeline_runs", run_id), tool_audit.stage(stage["id"], attempt):
            yield
    finally:
        if watchdog is not None:
            watchdog.stop()
    if watchdog is not None and watchdog.abandoned:
        raise StageAbandoned(f"pipeline_run {run_id}: 멈춤 감시가 정리한 단계 시도 — 결과를 쓰지 않습니다")


def assemble_stage_output(stage, result: dict, fallback_agent_id: int) -> tuple[str, int, str | None]:
    """단계 산출물과 그 작성 Agent — 두 실행 엔진 공통(2026-11-25 기술 부채 정리: classic `_execute_stage_attempt`와
    graph `execution_graph._node_run_stage`에 같은 코드가 따로 있었다)."""
    # 실측 발견(2026-11-07, "구현" 단계를 sequential_relay로 전환하며
    # 드러남) — 기존엔 `sequential_relay`든 뭐든 항상 **마지막 참여자의
    # 답변만** stage_output으로 캡처했다(`result["agents"][-1]`). "설계"
    # (AA→DA)/"QA 기능테스트"(테스트계획→QA테스터)도 이미 이 버그를
    # 안고 있었다 — 앞 참여자의 실제 산출물이 조용히 버려지고 있었는데,
    # 그 단계들이 `is_primary_deliverable`이 아니라 아무도 눈치 못
    # 챘을 뿐이다. "구현"이 sequential_relay가 되면서(5명이 각자 다른
    # 모듈을 작성) 즉시 치명적으로 드러난다 — 4명분 코드가 사라지는
    # 셈이라, 로드맵 3번(위임 결과 합성)과 같은 원칙으로 **참여자 전원의
    # 최종 산출물을 순서대로 이어붙인다**. self_review로 draft/final이
    # 섞여 있으면(`"stage"` 키) final만 남긴다 — draft는 중간 산물이라
    # 최종 결과물에 포함하지 않는다(기존 adhoc/team crew 경로와 동일
    # 원칙). 참여자가 1명뿐이면(single, 또는 hierarchical의 매니저 1건)
    # 이어붙일 게 없으니 그 1건 그대로 — 기존 동작과 100% 동일하다.
    final_stage_entries = [
        a for a in result["agents"] if a.get("stage", "final") == "final"
    ] or result["agents"]
    if stage["mode"] == "sequential_relay" and len(final_stage_entries) > 1:
        stage_output = "\n\n---\n\n".join(
            f"### {a['role_name']}\n\n{a['output']}" for a in final_stage_entries
        )
    elif final_stage_entries:
        stage_output = final_stage_entries[-1]["output"]
    else:
        stage_output = result["final_output"]
    author_agent_id = (
        final_stage_entries[-1]["agent_id"]
        if final_stage_entries
        else fallback_agent_id
    )
    # 지식 인용 확인(KNW-02, 2026-12-20)의 근거 — 단계 산출물이 여러 참여자 몫을 이어붙인 것이면, 조회 결과도 같이 이어
    # 붙인다(출력에 없는 번호가 인용되면 알 수 있게, `knowledge_citation.check`가 하나의 글로 본다).
    retrieved_context = "\n\n".join(a["retrieved_context"] for a in final_stage_entries if a.get("retrieved_context")) or None
    # 다시 쓴 결과물 앞머리의 수정 메모(2026-12-01 실측 — `model_output.drop_revision_preface`)
    return model_output.drop_revision_preface(stage_output), author_agent_id, retrieved_context


def _wants_deck(conn: sqlite3.Connection, task_id: int) -> bool:
    """이 업무가 발표자료를 원하나 — 요청 글에 적었거나 발표자료 옵션을 골랐다."""
    from hair_platform import doc_checks

    row = conn.execute("SELECT b.raw_text, t.deck_options, t.role_name FROM tasks t JOIN briefs b ON b.id = t.brief_id WHERE t.id = ?",
                       (task_id,)).fetchone()
    return row is not None and (bool(row["deck_options"]) or doc_checks.wants_deck(f"{row['raw_text']} {row['role_name']}"))


def plain_document_note(conn: sqlite3.Connection, stage, task_id: int) -> str:
    """글을 만드는 단계인데 발표자료를 요청하지 않았으면 — 글로 쓰라고 알린다(2026-12-10, 기획서 대신 발표자료만 남았다)."""
    if not stage["is_primary_deliverable"] or stage["output_content_type"] not in ("text", "markdown") or _wants_deck(conn, task_id):
        return ""
    return "[결과물 형식] 문서(마크다운)로 쓰세요. 발표자료(HTML 슬라이드)는 만들지 마세요.\n\n"


# 2026-12-25 파이프라인 8개 전수 품질 테스트 실측 — 8개 중 4개(제안서 작성·영업 제안 메일·채용
# 공고·소프트웨어 개발)에서 같은 두 가지가 반복됐다: (1) 요청·자료에 없는 구체적 수치·이름(담당자명·
# "연간 인력 절감" 등)을 사실처럼 단정, (2) "실행/확인/수정했다"고 썼지만 실제로는 하지 않음(오타
# "수정했다"면서 그대로 남김, 버튼만 눌러보고 "기능 확인"이라 서술 등). 두 결함 모두 "검토" 단계가
# 매번 정확히 잡아내 반려했지만, 사전에 막지 않고 매번 사후 검증에만 맡기고 있었다 — 1단계(요구분석)의
# "[NEEDS CLARIFICATION]" 자가점검과 같은 원리를 전 단계로 확장한다.
#
# 2026-12-25 재검증(이 지시문 적용 후 제안서 작성 파이프라인 재실행) — "요청·자료에 없는" 기준만으로는
# 안 걸리는 경계 사례가 나왔다: "비교 사례 4,375만 원(개발비 86.8%) — 바로양식 [2]"처럼 출처 번호를
# 붙였지만, 그 출처([2])가 실제 조회 결과인지 추정인지 본인도 확신하지 못하는 채로 확정 수치처럼 썼다.
# 출처 표시 유무가 아니라 "그 출처를 스스로 확신하는가"가 기준이어야 해서 문장을 보강한다.
#
# 2026-12-25 8개 전수 재검증(A~C3 적용 후) — "작성" 단계가 전보다 잘 통과해 사업/기획 파이프라인이
# 처음으로 "표현 검토" 단계까지 갔는데, 거기서 새 문제가 드러났다: 담당자·기한 칸을 전부 "(미정)",
# 리스크 절을 "확인 필요" 항목으로 채워 기존 빈칸 검사(`doc_checks.MAX_BLANKS`)에 반려됐다. 근거 없는
# 단정을 막으려다 반대로 "모르면 그냥 비워 두자"는 회피로 흐른 것 — 같은 자가점검 원리를 "빈칸 대신
# 합리적인 가정으로 채우라"는 방향으로 넓힌다.
GROUNDING_NOTE = (
    "[사실·수치 확인] 요청·자료에 없는 구체적인 수치·이름·날짜를 쓸 때는 사실처럼 단정하지 말고 "
    "반드시 '(제안)'이나 '(가정)'을 붙이세요. 출처를 인용했더라도 그 출처가 실제로 확인한 조회 결과인지 "
    "스스로 확신할 수 없다면(추정·짐작이라면) 마찬가지로 '(추정)'을 붙이세요 — 출처 표시 자체가 "
    "확실성을 보장하지 않습니다. '실행했다'·'확인했다'·'고쳤다'처럼 직접 했다고 쓰는 모든 문장은 "
    "실제로 그렇게 했을 때만 쓰세요 — 하지 않은 일을 했다고 쓰면 안 됩니다. 담당자·기한처럼 아직 정해지지 "
    "않은 항목이라고 '(미정)'·'확인 필요'로 빈칸만 남기지 마세요 — 합리적인 안을 만들어 '(가정)'을 붙여 "
    "채우세요(정말 사람이 직접 정해야만 하는 것만 문서 끝에 한 번 모아 적으세요). 제출하기 전에 스스로 "
    "다음을 확인하세요 — 1) 이 글의 구체적 수치·이름 중 요청·자료에 없는데 '(제안)'·'(가정)' 표시 없이 "
    "단정한 것이 있는가, 2) 출처를 인용한 수치 중 그 출처가 확실한 조회 결과인지 스스로 확신할 수 없는데 "
    "'(추정)' 표시가 없는 것이 있는가, 3) '실행/확인/수정했다'고 쓴 문장 중 실제로 하지 않은 것이 있는가, "
    "4) '(미정)'·'확인 필요'로 빈칸만 남긴 항목 중 합리적으로 가정해 채울 수 있었던 것이 있는가.\n\n"
)


def grounding_note() -> str:
    """사실 근거·과장 자가점검 공통 지시(위 `GROUNDING_NOTE` 참고) — 모든 단계에 똑같이 적용한다."""
    return GROUNDING_NOTE


_AUTO_CALL_TOOL_MAX_CHARS = 20_000  # 자동 호출에 넘기는 본문 길이 상한(도구 실행 시간 보호)


def auto_call_single_text_tools(conn: sqlite3.Connection, run_id: int, stage, attempt: int, text: str) -> str:
    """필수 도구 중 입력이 "본문 텍스트 하나"뿐인 도구는 모델이 부르길 기다리지 않고 하니스가 먼저
    실행해 결과를 프롬프트에 끼워 넣는다(2026-12-25, 파이프라인 품질 테스트 실측 — "계약 조항
    점검기"·"채용 공고 점검기"를 지시문에서 "반드시 호출하라"고 재시도 피드백까지 넣어도, 로컬
    모델이 끝내 호출하지 않는 일이 반복됐다 — 계약서 1차 검토는 2회 재시도 모두). 입력 스키마가
    정확히 'text' 한 필드뿐인 도구에만 적용한다 — 모델이 방금 쓴 글 자체를 검사해야 하는 도구(입력이
    생성 전엔 존재하지 않음)는 범위 밖이다."""
    required = _required_tools(stage)
    if not required or not (text or "").strip():
        return ""
    from hair_platform import pool_registry, run_context, tool_audit

    notes = []
    for name in required:
        row = conn.execute(
            "SELECT id, config FROM tool_pool WHERE name = ? AND is_active = 1 AND kind = 'custom_python'",
            (name,),
        ).fetchone()
        if row is None:
            continue
        config = json.loads(row["config"] or "{}")
        schema = config.get("input_schema") or {}
        if set((schema.get("properties") or {}).keys()) != {"text"} or schema.get("required") != ["text"]:
            continue  # 입력이 여러 필드거나 'text' 하나가 아니면 범위 밖
        source = config.get("function_source", "")
        timeout = int(config.get("timeout_seconds") or 10)
        result = pool_registry._run_custom_python_tool(source, text[:_AUTO_CALL_TOOL_MAX_CHARS], timeout)
        tool_audit.ensure_schema(conn)
        with run_context.LOCK:
            conn.execute(
                "INSERT INTO tool_calls (tool_name, tool_label, ok, duration_ms, args_preview, result_preview, "
                "pipeline_run_id, stage_id, stage_attempt, external, blocked) VALUES (?, ?, 1, NULL, ?, ?, ?, ?, ?, 0, 0)",
                (f"custom_tool_{row['id']}", name, text[:600], str(result)[:600], run_id, stage["id"], attempt),
            )
            conn.commit()
        notes.append(
            f"[시스템이 자동으로 이미 실행한 필수 도구 '{name}' 결과 — 다시 부를 필요 없이 이 결과를 "
            f"그대로 근거로 쓰세요]\n{result}"
        )
    return ("\n\n".join(notes) + "\n\n") if notes else ""


def document_body(conn: sqlite3.Connection, stage, task_id: int, output: str) -> str:
    """저장할 결과물 — 발표자료를 요청하지 않은 글에 덱(HTML)이 섞였으면 덱을 걷어 낸 글. 글이 얼마 없으면 그대로."""
    from hair_platform import presentation_deck

    if stage["output_content_type"] not in ("text", "markdown") or not presentation_deck.is_deck(output) or _wants_deck(conn, task_id):
        return output
    body = presentation_deck.without_deck(output)
    return body if len(re.sub(r"\s+", "", body)) >= 1_000 else output


def _document_check(conn: sqlite3.Connection, run_id: int, stage, stage_output: str) -> dict | None:
    """최종 결과물 단계의 합격 기준(2026-12-10, `doc_checks`) — 문서는 빈칸·미작성·섹션·퇴보, 코드는 퇴보."""
    from hair_platform import doc_checks, run_memory, stage_checks

    if not stage["is_primary_deliverable"] or not (stage_output or "").strip():
        return None
    run = conn.execute("SELECT r.task_id, b.raw_text FROM pipeline_runs r JOIN tasks t ON t.id = r.task_id JOIN briefs b ON b.id = t.brief_id "
                       "WHERE r.id = ?", (run_id,)).fetchone()
    draft = run_memory.manuscript(conn, run_id, stage)
    if draft is not None:
        previous = draft["output"]  # 다듬는 단계 — 앞 원고에서 빠진 것이 없어야 한다
    else:
        row = conn.execute("SELECT output FROM pipeline_run_stages WHERE pipeline_run_id = ? AND stage_id = ? "
                           "AND status IN ('passed', 'approved') ORDER BY id DESC LIMIT 1", (run_id, stage["id"])).fetchone()
        previous = row["output"] if row else None
    task_id = run["task_id"] if run else 0
    plans = [r["output"] for r in run_memory._earlier(conn, run_id, stage)]
    return doc_checks.check(
        document_body(conn, stage, task_id, stage_output), run["raw_text"] if run else "",
        (stage_checks.requirements_output(conn, run_id, stage), *plans),
        document_body(conn, stage, task_id, previous) if previous else None, code=stage["output_content_type"] == "code",
        materials=plans)


def _merge_browser_result(gate_scores: dict) -> None:
    """브라우저 실행에서 난 문제를 실행 가능성 판정에 합친다. 막은 외부 요청 탓일 수 있는 스크립트 오류는 막지 않는다."""
    runnable, browser = gate_scores.get("deliverable_runnable"), gate_scores.get("browser_execution")
    if not isinstance(runnable, dict) or not isinstance(browser, dict):
        return
    if browser.get("not_measured") or browser.get("passed") or (browser.get("blocked_count") and not browser.get("problems")):
        return
    reasons = list(browser.get("problems") or [])
    if not reasons:
        reasons = [str(browser.get("reason") or "브라우저에서 실행하면 오류가 납니다"), *[str(e) for e in browser.get("errors") or []][:3]]
    runnable.update(score=0.0, status="fail", passed=False, reasons=[*(runnable.get("reasons") or []), *reasons])


def _checks_code(conn: sqlite3.Connection, stage) -> bool:
    """이 단계가 검토하는 결과물이 코드인가."""
    row = conn.execute("SELECT output_content_type FROM pipeline_stages WHERE pipeline_template_id = ? AND is_primary_deliverable = 1 "
                       "AND seq_order < ? ORDER BY seq_order DESC LIMIT 1", (stage["pipeline_template_id"], stage["seq_order"])).fetchone()
    return row is not None and row[0] == "code"


def score_stage_output(
    conn: sqlite3.Connection, run_id: int, stage, result: dict, stage_output: str, evidence: str,
    attempt: int | None = None,
) -> tuple[dict, bool]:
    """단계 산출물 채점과 통과 판정 — 두 실행 엔진 공통(2026-11-25 기술 부채 정리). 예전엔 두 엔진에 같은 코드가 따로
    있어 새 검사(검토 판정 등)를 양쪽에 손으로 넣어야 했다. `evidence`는 근거(업무 요청·앞 단계 산출물·이번 단계
    도구 결과). 반환: (gate_scores, passed)."""
    # 사용자 요청(2026-11-05, 로드맵 4번 "Gate 구문검사 + 요구사항
    # 추적성 자동 채점") — Gate A-G는 순수 휴리스틱이라 "구현" 단계
    # 산출물이 실제로 파싱 가능한 코드인지 기계적으로 확인하지 않았다.
    # `_gate_pass_ratio()`(아래)는 제네릭하게 모든 키를 순회하므로,
    # 실제 차단 임계값(min_gate_pass_ratio=0.5)이 걸린 "코드 검증"/
    # "QA 기능테스트"/"품질 관리 최종 판정" 단계에까지 이 점수를
    # 무심코 끼워 넣으면(그 단계들의 리포트성 산출물이 코드를 인용하는
    # 경우) 기존 통과/차단 동작이 조용히 바뀔 위험이 있다 — 그래서
    # "이 단계의 산출물이 Task의 진짜 최종 결과물인 단계"에만 한정해
    # 실제 점수로 참여시킨다. 다른 단계는 아예 이 키를 추가하지 않는다.
    #
    # 사용자 요청(2026-11-08, "게임이 아닌 일상 사무 업무도 일반화") —
    # 원래는 `stage["name"] == "구현"` 문자열 매칭이었다. 다른 도메인
    # 파이프라인(사업기획서 등)의 "작성" 단계가 이름을 다르게 지어도
    # 똑같이 검사받도록, 이미 있던 `is_primary_deliverable` 플래그로
    # 바꾼다 — "이 단계 산출물이 Task의 진짜 최종 결과물"이라는 뜻이
    # 정확히 "실제로 뭔가를 만들어내는 단계"와 일치해 의미상으로도
    # 더 맞다. 펜스 코드 블록이 없는 산출물(기획서 프로즈 등)은
    # 기존처럼 `not_measured`로 떨어질 뿐이라 안전하다.
    gate_scores = dict(result["gate_scores"])
    if stage["is_primary_deliverable"]:
        gate_scores["code_syntax"] = agent_evaluation.compute_code_syntax_check(
            stage_output
        )
        # ID 재사용 등 코드 로직 결함(2026-12-26, E4) — 아직 검증 데이터가 없는 새 휴리스틱이라, 단계
        # `gate_ids`에 명시적으로 넣기 전까지는 정보 제공 전용(`requirements_traceability_score()`와
        # 같은 선례 — 위 docstring 참고).
        id_reuse = agent_evaluation.compute_id_reuse_check(stage_output)
        if "id_reuse" not in json.loads(stage["gate_ids"] or "[]"):
            id_reuse = {**id_reuse, "not_measured": True}
        gate_scores["id_reuse"] = id_reuse
    # 수치 근거·테스트 실제 실행(2026-11-23, P0-1·P0-3 — `agent_evaluation.attach_quality_checks`).
    # 근거는 이 단계 입력(앞 단계 산출물 + 원 업무 요청). 단계 gate_ids에 넣지 않으면
    # `_gate_pass_ratio()`가 세지 않으므로 통과 판정은 바꾸지 않는다(정보 제공·배지 표시).
    # 근거 = 브리프·앞 단계 산출물 + 이번 단계의 도구 결과(2026-11-24 — 계산기 결과 수치 오탐 방지).
    agent_evaluation.attach_quality_checks(
        gate_scores, stage_output, evidence
    )
    # 실행 가능성 Gate(2026-11-22 C안) — 단계 gate_ids에 있을 때만 잰다(SW 개발 "구현").
    if "deliverable_runnable" in json.loads(stage["gate_ids"] or "[]"):
        gate_scores["deliverable_runnable"] = agent_evaluation.compute_deliverable_runnable(
            stage_output
        )
        # 브라우저에서 실제로 돌려 본 결과도(2026-12-10) — 구문만 맞으면 만점이라, 시작도 안 되는 게임이 통과했다.
        _merge_browser_result(gate_scores)

    # 실측(2026-11-06, park_member 로드러너 게임 데모) — "구현" 단계
    # 매니저가 'Delegate work to coworker'를 한 번도 호출하지 않고
    # 자기 전문 분야(모듈 분해)대로 계획 문서만 다시 쓴 채 그대로
    # 통과한 사례가 재현됨(crew_runtime.py의 hierarchical_description
    # 안내문이 이미 위임을 강하게 유도하지만, LLM이 안 따를 수 있다는
    # 건 2026-10-18에 이미 받아들인 리스크 — crew_runtime.py 주석
    # 참고). 그 결과 빈 계획 문서가 "코드 검증" 단계로 넘어가서야
    # `requirements_traceability`에 뒤늦게 걸려 재시도를 낭비했다.
    # code_syntax와 달리 이건 "내용 품질"이 아니라 "이 단계의 핵심
    # 메커니즘(위임) 자체가 작동했는지"를 보는 구조적 확인이라 —
    # min_gate_pass_ratio=0.0(절대 차단 안 함, 위 code_syntax 주석과
    # 같은 이유)을 그대로 두는 대신 `passed`를 직접 덮어써 "구현"
    # 단계 안에서 바로 재시도시킨다.

    # 이 단계는 바로 위 `prior` 조회처럼 이전 단계 출력만 보고 1단계
    # (요구분석/계획 확정)의 요구사항 문서를 자동으로 보지 못한다 —
    # 별도로 직접 조회해 LLM judge로 요구사항 추적성을 채점한다.
    # 실제 차단 임계값이 걸려 있을 수 있는 단계라, 아직 임계값을
    # 신뢰할 데이터가 없는 이 새 점수가 그 판정을 조용히 바꾸지 않도록
    # `not_measured`를 강제한다 — 정보 제공 전용(v1), 실제 점수/세부
    # 내역은 그대로 저장돼 화면에는 보인다.
    #
    # 사용자 요청(2026-11-08, "게임이 아닌 일상 사무 업무도 일반화") —
    # 원래는 `stage["name"] == "코드 검증"` 문자열 매칭이었다. 다른
    # 도메인 파이프라인의 검증 단계가 이름을 다르게 지어도 똑같이
    # 요구사항 추적성을 검사받도록, 단계명과 무관한 명시적 플래그
    # (`checks_requirements_traceability`)로 바꾼다.
    stage_gate_ids = json.loads(stage["gate_ids"]) if stage["gate_ids"] else None
    traceability = requirements_traceability_score(conn, run_id, stage, stage_output)
    if traceability is not None:
        gate_scores["requirements_traceability"] = traceability

    # 검토 판정 반영(2026-11-25 실측 — 계약서·영업 파이프라인): 검토 단계가 '## 판정'에 "보완 요청"을 써도
    # 통과/미통과는 Gate 점수로만 정해져, 고칠 곳을 짚은 검토가 그대로 최종 결과가 됐다. 되돌아갈 단계가
    # 지정된 검토 단계에서는 판정을 읽어 "보완 요청"이면 미통과로 보고 작성 단계로 돌려보낸다(재시도 상한을
    # 넘으면 지금처럼 사람 검토). 판정이 없으면 검토를 다시 한다(2026-12-10 — 예전엔 막지 않아, 검토하지 않은 검토가 통과했다).
    verdict = None
    if is_review_stage(stage):  # 2026-12-09: 판정을 요구하는 최종 판정 단계도(되돌아갈 단계가 없으면 그 단계를 다시 하거나 사람에게)
        verdict = review_verdict(stage_output, last=stage["mode"] == "sequential_relay")
        gate_scores["review_verdict"] = verdict
        if verdict["not_measured"] and requires_verdict(stage):
            verdict["missing"] = True
            verdict["reason"] = ("검토 결과에 '## 판정'이 없습니다 — 결과물을 다시 쓰지 말고, 맨 앞에 '## 판정'을 두어 '승인' 또는 "
                                 "'보완 요청'과 이유를 적으세요")
        # 지적 목록(2026-12-10, `review_findings`) — 지난 지적을 고쳤는데 사소한 새 지적으로 다시 되돌리지 않게.
        from hair_platform import review_findings
        from hair_platform.stage_checks import _subject

        reviewed = _subject(conn, run_id, stage)
        found = review_findings.update(review_findings.previous(conn, run_id, stage["id"]), stage_output, attempt,
                                       reviewed["output"] if reviewed is not None else None)
        if found["items"]:
            if not verdict["not_measured"]:
                review_findings.apply_decision(verdict, found["decision"], found["items"])
            gate_scores["review_findings"] = review_findings.gate(found["items"])
        if _checks_code(conn, stage):
            from hair_platform import stage_checks

            claims = stage_checks.claimed_tests(stage_output, gate_scores)
            if claims is not None:
                gate_scores["claimed_tests"] = claims

    counted_ids = review_decision_gates(stage, gate_scores, stage_gate_ids, verdict)
    ratio = _gate_pass_ratio(gate_scores, counted_ids)
    passed = ratio >= stage["min_gate_pass_ratio"]
    if verdict is not None and (verdict.get("missing") or (not verdict["not_measured"] and not verdict["passed"])):
        passed = False
    if "claimed_tests" in gate_scores:
        passed = False
    document = _document_check(conn, run_id, stage, stage_output)
    if document is not None and attempt == 1:  # 점검기·인용 대조는 틀릴 수도 있어 첫 시도에만 다시 쓰게 한다
        from hair_platform import checker_crosscheck

        extra = checker_crosscheck.stage_problems(conn, stage, stage_output, gate_scores)
        if stage["output_content_type"] in ("text", "markdown"):  # 지어낸 기한·담당·출처(2026-12-11)
            from hair_platform import invention_checks

            invented = invention_checks.problem(stage_output, evidence)
            if invented:
                extra.append(invented)
        if extra:
            document.update(score=0.0, status="fail", passed=False, problems=[*document["problems"], *extra],
                            reason=" / ".join([*document["problems"], *extra]))
    if document is not None:
        gate_scores["document_check"] = document
        if not document["passed"]:
            passed = False
    # 필수 도구(2026-11-26, 개선 계획 1-2 — 인사 실측: 결과물에 "점검기 결과 0건"이라고만 적고 실제 호출은
    # 확인할 수 없었다). 단계에 지정한 도구를 이 시도에서 실제로 부르지 않았으면 미통과 — 다시 시도에서 반드시 부르게.
    # 외부 데이터(2026-11-26, 개선 계획 1-3) — 읽은 외부 데이터와 막힌 쓰기 도구를 참고 항목으로 남긴다.
    from hair_platform import tool_audit as _ta

    ext = _ta.external_data_gate(conn, run_id, stage["id"], attempt)
    if ext is not None:
        gate_scores["external_data"] = ext
    # 사람 확인으로 보관한 도구 실행 요청(2026-11-29, `tool_requests`) — 있으면 결재로 넘기고, "승인하고 실행"에서 실행한다.
    from hair_platform import tool_requests as _tr

    held = _tr.stage_gate(conn, run_id, stage["id"], attempt)
    if held is not None:
        gate_scores["tool_requests"] = held
    required = _required_tools(stage)
    if required:
        from hair_platform import tool_audit

        tool_gate = tool_audit.check_required(conn, run_id, stage, attempt, required)
        gate_scores["required_tools"] = tool_gate
        if not tool_gate["not_measured"] and not tool_gate["passed"]:
            passed = False
    # 엄격 검토(2026-11-25, P0-4): 조건부 승인도 되돌려 지적된 곳을 고치게 한다(재시도 상한 안에서).
    if verdict is not None and verdict.get("conditional") and _stage_flag(stage, "strict_review"):
        verdict["passed"] = False
        verdict["status"] = "fail"
        verdict["strict"] = True
        passed = False
    # 점검기 대조(2026-11-27, 개선 계획 2-4 후반) — 검토는 승인했는데 점검기가 최종본에서 문제를 찾으면 사람이 정한다
    # (참고용 — 통과 판정은 바꾸지 않고, 결재 단계에서 `needs_human_for_gates`가 사람에게 올린다).
    if passed and verdict is not None:
        from hair_platform import checker_crosscheck

        cross = checker_crosscheck.crosscheck(conn, run_id, stage, verdict)
        if cross is not None:
            gate_scores["checker_crosscheck"] = cross
    return gate_scores, passed


def enqueue_new_run(conn: sqlite3.Connection, run_id: int, actor_id: int, background_tasks: object = None) -> str:
    """새로 만든 실행을 돌린다 — 정기 실행·이벤트 트리거·외부 입력 트리거가 쓴다. 실행 엔진은 LangGraph 하나다
    (2026-12-01, 기존 실행 엔진 제거). 반환값은 예전 호출자 호환으로 늘 'graph'."""
    from hair_platform import job_queue

    job_queue.enqueue(conn, "pipeline.graph", run_id, actor_id, background_tasks=background_tasks)
    return "graph"


def needs_human_for_gates(gate_scores: dict) -> bool:
    """Gate 결과 때문에 통과해도 사람 결재가 필요한가 — 두 실행 엔진 공통."""
    return bool(
        # 외부 데이터를 읽은 실행에서 쓰기 도구가 막혔으면 사람이 확인(2026-11-26, 개선 계획 1-3)
        (gate_scores.get("external_data") or {}).get("blocked")
        # 점검기와 검토 판정이 다르면 사람이 확인(2026-11-27, 개선 계획 2-4 후반)
        or (gate_scores.get("checker_crosscheck") or {}).get("disagree")
        # 사람 확인 도구의 실행 요청이 기다리고 있으면(2026-11-29)
        or (gate_scores.get("tool_requests") or {}).get("pending")
    )

def resolve_stage_decision(
    conn: sqlite3.Connection,
    actor_id: int,
    pipeline_run_stage_id: int,
    approved: bool,
    reason: str | None = None,
) -> int:
    """`app.py`의 `decide_approval()`이 `subject_type == 'pipeline_run_stage'`
    일 때 호출한다. 반환값은 `run_id` — 호출자가 승인(다음 단계 실행)이면
    `background_tasks.add_task(run_pipeline_stage_job, conn, run_id, actor_id)`
    로 이어서 돌려야 한다(이 함수 자체는 DB 상태만 바꾸고 LLM을 호출하지
    않는다 — 결재 요청·응답 자체는 빠르게 끝나야 한다)."""
    run_stage = conn.execute(
        "SELECT * FROM pipeline_run_stages WHERE id = ?", (pipeline_run_stage_id,)
    ).fetchone()
    if run_stage is None:
        raise ValueError("pipeline_run_stage_not_found")
    run = conn.execute(
        "SELECT * FROM pipeline_runs WHERE id = ?", (run_stage["pipeline_run_id"],)
    ).fetchone()
    assert run is not None
    stage = conn.execute(
        "SELECT * FROM pipeline_stages WHERE id = ?", (run_stage["stage_id"],)
    ).fetchone()
    assert stage is not None
    run_id = run["id"]
    # 결정 대상 확인(2026-11-22, "모든 파이프라인 점검" 실측) — 지금까지는 아무 단계 행이나 받아,
    # 5단계가 사람 검토로 넘어간(escalated) 실행에서 이미 끝난 4단계 행을 승인하자 5단계를 건너뛰고
    # 6단계로 진행됐다. 실행이 승인 대기 중이고, 그 행이 지금 단계의 결정 대기 행일 때만 받는다.
    if (
        run["status"] != "paused_for_approval"
        or run_stage["status"] not in ("passed", "escalated")
        or stage["seq_order"] != run["current_stage_seq"]
    ):
        raise ValueError("pipeline_run_stage_not_awaiting_decision")

    if approved:
        conn.execute(
            "UPDATE pipeline_run_stages SET status = 'approved' WHERE id = ?",
            (pipeline_run_stage_id,),
        )
        # 실측 버그(2026-10-19, 사용자 보고 — "내게 필요한 조치"에 같은
        # 업무가 중복 표시됨): 여기서 `pipeline_run_stages.status`만
        # 'approved'로 바꾸고 그 단계가 만든 `deliverables.status`는
        # 그대로 'pending_review'에 남겨뒀었다 — Gate 경고가 있는 채로
        # 사람 승인까지 끝난 단계인데도 `inbox.get_inbox()`의
        # `low_gate_score` 항목(판정 기준: status=='pending_review' +
        # 낮은 Gate)이 계속 그 deliverable을 "아직 조치 필요"로 집어
        # 올렸다. 같은 task가 파이프라인을 여러 번 돌리면(재시도 등)
        # 회차마다 다른 deliverable_id가 남아, 화면엔 똑같은 문구의
        # 카드가 회차 수만큼 중복으로 보였다. 사람 승인 자체가 그
        # deliverable에 대한 최종 결정이므로, 파이프라인 단계 결정을
        # deliverable 상태에도 그대로 반영한다.
        if run_stage["deliverable_id"] is not None:
            deliverables.resolve_deliverable_decision(
                conn, run_stage["deliverable_id"], True
            )
        next_seq = run["current_stage_seq"] + 1
        has_next = conn.execute(
            "SELECT 1 FROM pipeline_stages WHERE pipeline_template_id = ? AND seq_order = ?",
            (run["pipeline_template_id"], next_seq),
        ).fetchone()
        if has_next is None:
            conn.execute(
                "UPDATE pipeline_runs SET status = 'completed', finished_at = datetime('now') "
                "WHERE id = ?",
                (run_id,),
            )
        else:
            conn.execute(
                "UPDATE pipeline_runs SET status = 'running', current_stage_seq = ? WHERE id = ?",
                (next_seq, run_id),
            )
        audit.record(
            conn,
            actor_id,
            "pipeline_stage_approved",
            "pipeline_run_stage",
            pipeline_run_stage_id,
            after={"reason": reason},
        )
    else:
        # 반려 = "다시 해와"(기존 승인루프 스킬 안내와 일치) —
        # max_retry를 아직 안 넘었으면 사유를 피드백으로 반영해 같은
        # 단계를 재시도시킨다. 이미 다 썼으면 파이프라인을 종료한다.
        # `reason`을 `decision_reason`에 저장해두면(2026-10-28, 사용자
        # 요청 "반려 사유를 재시도 지시문에 직접 끼워 넣는 식으로
        # 개선") 재시도 시 `_execute_stage_attempt()`가 그대로 읽어
        # 다음 시도의 프롬프트에 끼워 넣는다 — 여기서 비워뒀으면 그냥
        # `audit_log`에만 남고 끝(기존 동작과 동일).
        conn.execute(
            "UPDATE pipeline_run_stages SET status = 'rejected', decision_reason = ? "
            "WHERE id = ?",
            (reason, pipeline_run_stage_id),
        )
        if run_stage["deliverable_id"] is not None:
            deliverables.resolve_deliverable_decision(
                conn, run_stage["deliverable_id"], False
            )
        if run_stage["attempt"] < stage["max_retry"]:
            conn.execute(
                "UPDATE pipeline_runs SET status = 'running' WHERE id = ?", (run_id,)
            )
        else:
            conn.execute(
                "UPDATE pipeline_runs SET status = 'failed', finished_at = datetime('now') "
                "WHERE id = ?",
                (run_id,),
            )
        audit.record(
            conn,
            actor_id,
            "pipeline_stage_rejected",
            "pipeline_run_stage",
            pipeline_run_stage_id,
            after={"reason": reason},
        )
    conn.commit()
    return run_id


def _deadline(conn: sqlite3.Connection, run_id: int) -> dict | None:
    from hair_platform import run_deadline

    return run_deadline.assess(conn, run_id)


def _feedback_fields(conn: sqlite3.Connection, run_id: int) -> dict:
    from hair_platform import run_outcomes

    actor, requester, _status = run_outcomes.raters(conn, run_id)
    return {"feedback_rater_ids": [u for u in (actor, requester) if u], "feedback": run_outcomes.feedback_for_run(conn, run_id)}


def _settings_changed(conn: sqlite3.Connection, run_id: int) -> list[str]:
    from hair_platform import run_versions

    return run_versions.changed_since_start(conn, run_id)


def _human_files(conn: sqlite3.Connection, run_id: int) -> list[dict]:
    from hair_platform import human_steps

    return human_steps.files_for_run(conn, run_id)


def _pending_human_step(conn: sqlite3.Connection, run_id: int) -> dict | None:
    from hair_platform import inbox

    return inbox._human_step_brief(conn, run_id)


def _run_progress_fields(conn: sqlite3.Connection, run: sqlite3.Row) -> dict:
    stages = conn.execute(
        "SELECT seq_order, name FROM pipeline_stages WHERE pipeline_template_id = ? ORDER BY seq_order",
        (run["pipeline_template_id"],),
    ).fetchall()
    current = next((s for s in stages if s["seq_order"] == run["current_stage_seq"]), None)
    keys = run.keys()
    return {
        "total_stages": len(stages),
        "current_stage_index": (stages.index(current) + 1) if current else None,
        "current_stage_name": current["name"] if current else None,
        "progress": run["progress"] if "progress" in keys else None,
        "progress_at": run["progress_at"] if "progress_at" in keys else None,
        "stage_started_at": run["stage_started_at"] if "stage_started_at" in keys else None,
        "partial_output": run["partial_output"] if "partial_output" in keys else None,
        "eta": estimate_remaining(conn, run) if "stage_started_at" in keys else None,
    }


def run_quality(stage_results) -> dict | None:
    """실행 하나의 품질 판정 — 평가 도구 `pipeline_runs.evaluate_run`(2026-12-09). 단계마다 이 플랫폼과 같은 규칙
    (`_gate_pass_ratio` — 단계의 `gate_ids`·통과 비율)으로 시도별 통과를 보고, 실행 전체로 `passed`(단계마다 마지막 시도가
    통과), `first_failing_stage`(처음 시도에서 미달한 가장 앞 단계 — 문제가 시작된 곳), `still_failing`, `reworks`를 낸다.
    점수가 없는 시도(사람 작업 단계·실행 중)는 빼고, 하나도 없으면 None."""
    from agent_evaluator.pipeline_runs import StageResult, evaluate_run

    stages = []
    for sr in stage_results:
        if not sr["gate_scores"]:
            continue
        try:
            checks = json.loads(sr["gate_scores"])
            include = json.loads(sr["stage_gate_ids"]) if sr["stage_gate_ids"] else None
        except ValueError:
            continue
        if not isinstance(checks, dict):
            continue
        stages.append(StageResult(name=sr["stage_name"], checks=checks, include=include or None,
                                  threshold=float(sr["stage_min_ratio"] or 0.0), attempt=int(sr["attempt"] or 1)))
    if not stages:
        return None
    result = evaluate_run(stages)
    quality = {k: result[k] for k in ("passed", "first_failing_stage", "still_failing", "reworks")}
    # 플랫폼이 실제로 내린 단계 판정과 맞춘다(2026-12-17, QA 실측) — 검토 단계는 Gate 비율이 아니라 검토 판정·요구사항
    # 추적성으로 통과를 정한다(A는 참고). 그래서 "내용 검증"이 두 번째 시도에서 승인(approved)됐는데도 이 요약은
    # `passed: false, still_failing: ['내용 검증']`으로 남아, 완료된 실행이 화면에 "아직 기준 미달"로 보였다. 단계의 마지막
    # 시도가 통과·승인이면 그 단계는 미달이 아니다(상태가 없는 행은 예전처럼 Gate 규칙만 본다).
    last_status: dict[str, str] = {}
    for sr in stage_results:
        if sr["gate_scores"] and "status" in sr.keys():
            last_status[sr["stage_name"]] = sr["status"]
    if last_status:
        quality["still_failing"] = [n for n in quality["still_failing"]
                                    if last_status.get(n) not in _STAGE_PASSED_STATUSES]
        quality["passed"] = not quality["still_failing"] and all(
            st not in _STAGE_FAILED_STATUSES for st in last_status.values())
    return quality


_STAGE_PASSED_STATUSES = frozenset({"passed", "approved"})
_STAGE_FAILED_STATUSES = frozenset({"failed", "rejected"})


def list_pipeline_runs_for_task(conn: sqlite3.Connection, task_id: int) -> list[dict]:
    """Task 협업 워크스페이스 진행상황 카드가 폴링한다."""
    from hair_platform import stage_checks, tool_audit

    runs = conn.execute(
        "SELECT * FROM pipeline_runs WHERE task_id = ? ORDER BY id DESC", (task_id,)
    ).fetchall()
    result = []
    for run in runs:
        template = conn.execute(
            "SELECT name FROM pipeline_templates WHERE id = ?",
            (run["pipeline_template_id"],),
        ).fetchone()
        stage_results = conn.execute(
            "SELECT prs.*, ps.name AS stage_name, ps.seq_order AS stage_seq_order, "
            "ps.is_primary_deliverable AS stage_is_primary_deliverable, "
            "ps.gate_ids AS stage_gate_ids, ps.min_gate_pass_ratio AS stage_min_ratio "
            "FROM pipeline_run_stages prs "
            "JOIN pipeline_stages ps ON ps.id = prs.stage_id "
            "WHERE prs.pipeline_run_id = ? ORDER BY ps.seq_order, prs.attempt",
            (run["id"],),
        ).fetchall()
        usage = llm_usage.usage_by_stage_attempt(conn, run["id"])  # 실행 추적(2026-11-29) — 단계·시도별 모델 사용
        result.append(
            {
                "id": run["id"],
                "pipeline_template_id": run["pipeline_template_id"],
                "pipeline_template_name": template["name"] if template else None,
                "status": run["status"],
                # 1단계에서 AI가 물은 것(2026-12-10) — 결재자뿐 아니라 요청한 사람도 진행 화면에서 답한다
                "open_questions": stage_checks.pending_questions(conn, run["id"]) if run["status"] == "paused_for_approval" else None,
                "current_stage_seq": run["current_stage_seq"],
                "cancel_requested": bool(run["cancel_requested"]),
                # 사용자 요청(2026-11-18, "다음 개선 진행해줘") — 이 run이
                # 기존 엔진인지 신규 LangGraph 엔진(`execution_graph.py`)
                # 인지 화면에서 구분할 수 있게 노출한다(`run["engine"]`,
                # 기본 `'legacy'`).
                "engine": run["engine"],
                "created_at": run["created_at"],
                "finished_at": run["finished_at"],
                # 서버 재시작으로 중단됨(2026-11-25, P1-6) — 화면이 "이어서 실행" 버튼을 보여 준다.
                "interrupted_at": run["interrupted_at"] if "interrupted_at" in run.keys() else None,
                # 진행률(2026-11-24, P0-2) — 실행 중인 단계의 이름·지금 하는 일·시작 시각·작성 중 미리보기.
                **_run_progress_fields(conn, run),
                # 사람 작업 단계에서 기다리는 중이면(2026-11-29, `human_steps`) — 누가·무슨 단계·기한
                "human_step": _pending_human_step(conn, run["id"]) if run["status"] == "paused_for_approval" else None,
                "human_files": _human_files(conn, run["id"]),  # 사람 작업 단계에 올린 파일(2026-11-29)
                # 쓸 만했나(2026-11-30, `run_outcomes`) — 답할 수 있는 사람(시작한 사람·요청한 사람)과 답
                **_feedback_fields(conn, run["id"]),
                # 기한 안에 끝날까(2026-11-30, `run_deadline`) — 진행 중일 때만
                "deadline": _deadline(conn, run["id"]) if run["status"] in ("running", "paused_for_approval") else None,
                # 이 실행이 시작한 뒤 설정이 바뀐 단계(2026-11-30) — 이 실행은 시작할 때 설정으로 끝까지 돈다
                "settings_changed": _settings_changed(conn, run["id"]) if run["status"] in ("running", "paused_for_approval") else [],
                # 실행 전체 품질 판정(2026-12-09) — 처음 문제가 생긴 단계·아직 미달인 단계·다시 한 횟수(평가 도구 `evaluate_run`)
                "quality": run_quality(stage_results),
                "stage_results": [
                    {
                        "id": sr["id"],
                        "stage_name": sr["stage_name"],
                        "stage_seq_order": sr["stage_seq_order"],
                        "attempt": sr["attempt"],
                        "status": sr["status"],
                        "gate_scores": (
                            json.loads(sr["gate_scores"]) if sr["gate_scores"] else None
                        ),
                        "tcr": sr["tcr"],
                        "deliverable_id": sr["deliverable_id"],
                        "is_primary_deliverable": bool(
                            sr["stage_is_primary_deliverable"]
                        ),
                        # 이 시도에서 실제로 부른 도구(2026-11-26, 개선 계획 1-1 — `tool_audit`).
                        "tools": tool_audit.summary(
                            tool_audit.for_stage_attempt(conn, run["id"], sr["stage_id"], sr["attempt"])
                        ),
                        "usage": usage.get((sr["stage_id"], sr["attempt"])),
                    }
                    for sr in stage_results
                ],
            }
        )
    return result
