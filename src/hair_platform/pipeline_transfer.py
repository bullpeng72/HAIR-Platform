"""파이프라인 내보내기·가져오기(2026-12-01, AI Native Phase M — 4번).

잘 다듬은 프로세스(단계·지시문·사람 작업 입력 칸·품질 점검 설정)를 다른 팀이나 다른 HAIR 설치가 쓰려면 화면에서 하나씩 다시
만들어야 했다(내보내기·가져오기 API가 없었다). 파이프라인 하나를 JSON 파일로 내보내고, 그 파일로 새 파이프라인을 만든다.

- 가져오기는 화면이 쓰는 함수(`pipeline_runtime.create_pipeline_template`·`add_stage`·`update_stage`)를 그대로 불러 같은 검사를
  거친다. 언제나 **새** 파이프라인을 만든다(이름이 겹치면 "(가져옴)"을 붙인다) — 있는 것을 덮어쓰지 않는다.
- 설치마다 다른 것은 옮기지 않는다: 맡을 사람 계정(`human_assignee_user_id` — 역할 이름은 옮긴다), 책임자, 성과 기록.
- 이 설치에 없는 에이전트 역할·도구는 결과에 알려 준다. 역할은 단계에 그대로 두고(그 역할의 에이전트를 만들면 바로 쓰인다),
  도구는 빼고 알린다(모르는 도구 이름은 단계가 거부한다).
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from typing import Any

FORMAT = "hair-pipeline"
VERSION = 1
_STAGE_FIELDS = ("instructions", "min_gate_pass_ratio", "max_retry", "requires_human_approval", "is_primary_deliverable",
                 "checks_requirements_traceability", "is_requirements_source", "output_content_type", "expected_output",
                 "strict_review", "llm_provider", "llm_model", "human_assignee_role", "human_due_hours")


def _loads(v: str | None) -> Any:
    try:
        return json.loads(v) if v else None
    except (TypeError, ValueError):
        return None


def export_template(conn: sqlite3.Connection, template_id: int) -> dict:
    from hair_platform import human_steps

    t = conn.execute("SELECT * FROM pipeline_templates WHERE id = ?", (template_id,)).fetchone()
    if t is None:
        raise LookupError("pipeline_template_not_found")
    stages = conn.execute("SELECT * FROM pipeline_stages WHERE pipeline_template_id = ? ORDER BY seq_order", (template_id,)).fetchall()
    seq_of = {s["id"]: i for i, s in enumerate(stages)}
    out_stages = []
    for s in stages:
        agents = conn.execute("SELECT role_name, instructions FROM pipeline_stage_agents WHERE stage_id = ? ORDER BY seq_order",
                              (s["id"],)).fetchall()
        form = _loads(s["human_form"])
        stage = {
            "name": s["name"], "mode": s["mode"], "lead_role_name": s["lead_role_name"],
            "agents": [{"role_name": a["role_name"], "instructions": a["instructions"] or ""} for a in agents],
            "gate_ids": _loads(s["gate_ids"]) or [],
            "required_tools": _loads(s["required_tools"]) or [],
            "human_form": human_steps.form_spec_text(form) if form else "",
            # 실패 시 돌아갈 단계 — 번호 대신 몇 번째 단계인지(설치마다 번호가 다르다)
            "on_fail_return_stage_index": seq_of.get(s["on_fail_return_stage_id"]) if s["on_fail_return_stage_id"] else None,
        }
        stage.update({k: s[k] for k in _STAGE_FIELDS})
        out_stages.append(stage)
    return {
        "format": FORMAT, "version": VERSION,
        "exported_at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S"),
        "template": {"name": t["name"], "description": t["description"] or "", "domain": t["domain"] or "general",
                     "target_minutes": t["target_minutes"], "baseline_minutes": t["baseline_minutes"]},
        "stages": out_stages,
    }


def _unique_name(conn: sqlite3.Connection, name: str) -> str:
    if not conn.execute("SELECT 1 FROM pipeline_templates WHERE name = ?", (name,)).fetchone():
        return name
    n = 1
    while True:
        cand = f"{name} (가져옴{'' if n == 1 else ' ' + str(n)})"
        if not conn.execute("SELECT 1 FROM pipeline_templates WHERE name = ?", (cand,)).fetchone():
            return cand
        n += 1


def import_template(conn: sqlite3.Connection, actor_id: int, data: Any) -> dict:
    """내보낸 파일 내용(dict) → 새 파이프라인. 형식이 틀리면 ValueError("invalid_pipeline_file:<이유>")."""
    from hair_platform import pipeline_runtime as pr

    if not isinstance(data, dict) or data.get("format") != FORMAT:
        raise ValueError("invalid_pipeline_file:HAIR 파이프라인 내보내기 파일이 아닙니다")
    if int(data.get("version") or 0) > VERSION:
        raise ValueError("invalid_pipeline_file:더 새 버전의 HAIR에서 내보낸 파일입니다 — HAIR를 업데이트한 뒤 가져오세요")
    tpl, stages = data.get("template") or {}, data.get("stages") or []
    if not isinstance(tpl, dict) or not str(tpl.get("name") or "").strip() or not isinstance(stages, list) or not stages:
        raise ValueError("invalid_pipeline_file:이름이나 단계가 없습니다")
    if len(stages) > 30:
        raise ValueError("invalid_pipeline_file:단계가 너무 많습니다(30개까지)")
    known_roles = {r[0] for r in conn.execute("SELECT role_name FROM agent_pool WHERE status != 'deprecated'")}
    known_tools = {r[0] for r in conn.execute("SELECT name FROM tool_pool")}
    missing_roles: set[str] = set()
    dropped_tools: set[str] = set()
    name = _unique_name(conn, str(tpl["name"]).strip()[:120])
    template_id = pr.create_pipeline_template(conn, actor_id, name, str(tpl.get("description") or "")[:2000],
                                              str(tpl.get("domain") or "general"))
    created: list[int] = []
    try:
        for st in stages:
            if not isinstance(st, dict):
                raise ValueError("invalid_pipeline_file:단계 형식이 틀렸습니다")
            agents = [(str(a.get("role_name") or "").strip(), str(a.get("instructions") or ""))
                      for a in (st.get("agents") or []) if isinstance(a, dict) and str(a.get("role_name") or "").strip()]
            missing_roles.update(r for r, _ in agents if r not in known_roles)
            sid = pr.add_stage(conn, actor_id, template_id, str(st.get("name") or ""), str(st.get("mode") or ""), agents,
                               lead_role_name=st.get("lead_role_name") or None)
            created.append(sid)
            fields: dict[str, Any] = {k: st[k] for k in _STAGE_FIELDS if k in st and st[k] is not None}
            if st.get("gate_ids"):
                fields["gate_ids"] = [str(g) for g in st["gate_ids"]]
            tools = [str(t) for t in (st.get("required_tools") or [])]
            dropped_tools.update(t for t in tools if t not in known_tools)
            if [t for t in tools if t in known_tools]:
                fields["required_tools"] = [t for t in tools if t in known_tools]
            if st.get("human_form"):
                fields["human_form"] = str(st["human_form"])
            if fields:
                pr.update_stage(conn, actor_id, sid, **fields)
        for st, sid in zip(stages, created, strict=True):  # 돌아갈 단계는 모두 만든 뒤 위치로 잇는다
            idx = st.get("on_fail_return_stage_index")
            if isinstance(idx, int) and 0 <= idx < len(created) and created[idx] != sid:
                pr.update_stage(conn, actor_id, sid, on_fail_return_stage_id=created[idx])
        for key in ("target_minutes", "baseline_minutes"):
            if isinstance(tpl.get(key), int) and tpl[key] > 0:
                conn.execute(f"UPDATE pipeline_templates SET {key} = ? WHERE id = ?", (tpl[key], template_id))  # noqa: S608 — 고정 열
        conn.commit()
    except Exception:
        # 반쯤 만든 파이프라인을 남기지 않는다
        conn.rollback()
        for sid in created:
            conn.execute("DELETE FROM pipeline_stage_agents WHERE stage_id = ?", (sid,))
            conn.execute("DELETE FROM pipeline_stages WHERE id = ?", (sid,))
        conn.execute("DELETE FROM pipeline_templates WHERE id = ?", (template_id,))
        conn.commit()
        raise
    from hair_platform import audit

    audit.record(conn, actor_id, "pipeline_imported", "pipeline_template", template_id,
                 after={"name": name, "stages": len(created), "missing_roles": sorted(missing_roles)})
    conn.commit()
    return {"template_id": template_id, "name": name, "stages": len(created),
            "missing_roles": sorted(missing_roles), "dropped_tools": sorted(dropped_tools)}
