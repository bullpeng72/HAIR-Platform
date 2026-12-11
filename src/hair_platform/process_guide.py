"""업무 안내서 — 파이프라인 설정에서 바로 만드는 "이 프로세스에서 누가 무엇을 하나" 안내(2026-11-29, AI Native 프로세스 혁신
분석 Phase D — 6번).

일하는 방식을 AI 중심으로 바꿔도, 그 프로세스에 참여하는 사람(요청하는 사람·결재하는 사람·사람 작업 단계를 맡은 사람)에게
"AI가 어디까지 하고, 언제 무엇이 내게 오며, 무엇을 확인하고, 미달이면 어떻게 되는지"를 알려 주는 것이 없었다. 이 안내서는
모델을 부르지 않고 **지금 설정 그대로**(단계·Agent·사람 작업·품질 기준·재시도·되돌림·결재·결재 뒤 동작·배운 점·자동 시작·
비교 실행)에서 만든다 — 설정이 바뀌면 다음에 열 때 바로 바뀐다(따로 고칠 문서가 없다).

보는 사람에 맞춘 부분(`my_part`): 내가 맡은 사람 작업 단계(계정 지정 또는 내 사람 인력 역할), 내가 요청하면 결재가 누구에게 가는지.
결재 뒤 동작은 종류만 보여 준다(받는 주소·웹훅 주소는 설정 화면에만).
"""

from __future__ import annotations

import json
import sqlite3

from hair_platform import approvals, process_experiments, stage_actions
from hair_platform.approval_assist import CHECK_LABELS

MODE_TEXT = {
    "single": "AI 에이전트 한 명이 작성",
    "sequential_relay": "AI 에이전트 여러 명이 차례로 이어받아 작성",
    "plan_merge": "리드 에이전트가 일을 나눠 맡기고 결과를 하나로 합침",
    "human": "사람이 직접 하고 결과를 적음",
}
_TRIM = 600


def _trim(text: str | None, n: int = _TRIM) -> str:
    t = (text or "").strip()
    return t if len(t) <= n else t[:n].rstrip() + "…"


def _name(conn: sqlite3.Connection, user_id) -> str | None:
    if not user_id:
        return None
    r = conn.execute("SELECT username FROM users WHERE id = ?", (user_id,)).fetchone()
    return r[0] if r else None


def _my_roles(conn: sqlite3.Connection, user_id: int) -> set[str]:
    return {r[0] for r in conn.execute("SELECT role FROM human_pool WHERE user_id = ? AND COALESCE(availability, '') != 'offboarded'",
                                       (user_id,))}


def build(conn: sqlite3.Connection, template_id: int, viewer_id: int) -> dict | None:
    t = conn.execute("SELECT * FROM pipeline_templates WHERE id = ?", (template_id,)).fetchone()
    if t is None:
        return None
    keys = t.keys()
    stages = conn.execute("SELECT * FROM pipeline_stages WHERE pipeline_template_id = ? ORDER BY seq_order", (template_id,)).fetchall()
    by_id = {s["id"]: s for s in stages}
    my_roles = _my_roles(conn, viewer_id)
    exp = process_experiments.active(conn, template_id)
    steps, my_steps = [], []
    for s in stages:
        sk = s.keys()
        agents = conn.execute("SELECT role_name FROM pipeline_stage_agents WHERE stage_id = ? ORDER BY seq_order, id",
                              (s["id"],)).fetchall() if s["mode"] != "human" else []
        roles = [a[0] for a in agents]
        step: dict = {"seq": s["seq_order"], "name": s["name"], "mode": s["mode"], "how": MODE_TEXT.get(s["mode"], s["mode"]),
                      "instructions": _trim(s["instructions"]), "expected_output": _trim(s["expected_output"] if "expected_output" in sk else ""),
                      "is_primary": bool(s["is_primary_deliverable"])}
        if s["mode"] == "human":
            uid = s["human_assignee_user_id"] if "human_assignee_user_id" in sk else None
            role = s["human_assignee_role"] if "human_assignee_role" in sk else None
            step["who"] = (_name(conn, uid) or f"#{uid}") if uid else (f"“{role}” 역할 중 맡은 일이 적은 사람" if role else "실행을 시작한 사람")
            step["due_hours"] = s["human_due_hours"] if "human_due_hours" in sk else None
            mine = (uid == viewer_id) or (not uid and role and role in my_roles) or (not uid and not role)
            if mine:
                my_steps.append({"seq": s["seq_order"], "name": s["name"],
                                 "why": "내 계정이 지정됨" if uid == viewer_id else (f"내 역할 “{role}”" if role else "내가 실행을 시작하면 내가 맡음")})
        else:
            lead = s["lead_role_name"]
            step["who"] = ", ".join(r + (" (리드)" if r == lead else "") for r in roles) or "—"
            try:
                gates = json.loads(s["gate_ids"] or "[]")
            except (TypeError, ValueError):
                gates = []
            checks = [CHECK_LABELS.get(g, g) for g in gates]
            if s["checks_requirements_traceability"]:
                checks.append("요구사항 추적성")
            step["checks"] = checks
            step["pass_ratio"] = s["min_gate_pass_ratio"]
            ret = by_id.get(s["on_fail_return_stage_id"]) if "on_fail_return_stage_id" in sk and s["on_fail_return_stage_id"] else None
            step["on_fail"] = (f"미달이면 {ret['seq_order']}단계 “{ret['name']}”로 되돌아가 검토 의견을 반영해 다시 씁니다"
                               if ret else "미달이면 부족한 점을 반영해 자동으로 다시 씁니다") + \
                f"(최대 {s['max_retry']}번). 그래도 미달이면 사람 결재로 넘어갑니다."
            if "strict_review" in sk and s["strict_review"]:
                step["on_fail"] += " 엄격 검토: 조건부 승인도 되돌립니다."
        step["requires_approval"] = bool(s["requires_human_approval"])
        step["lessons"] = [_trim(r[0], 200) for r in conn.execute(
            "SELECT text FROM stage_lessons WHERE stage_id = ? AND status = 'active' ORDER BY id", (s["id"],))]
        try:
            acts = conn.execute("SELECT kind FROM stage_actions WHERE stage_id = ? AND is_active = 1 ORDER BY id", (s["id"],)).fetchall()
        except sqlite3.OperationalError:
            acts = []
        step["actions"] = [stage_actions.KINDS.get(a[0], a[0]) for a in acts]
        if exp and exp["stage_id"] == s["id"]:
            step["experiment"] = f"비교 실행 중 — 실행의 약 {exp['share']}%는 바뀐 {process_experiments.FIELDS.get(exp['field'], exp['field'])}(으)로 돕니다."
        steps.append(step)
    boss = approvals.direct_boss(conn, viewer_id)  # 결재는 직속 상사 한 명(2026-12-10)
    chain = [boss] if boss is not None else []
    approvers = [_name(conn, m) or f"#{m}" for m in chain]
    starts = [r[0] for r in conn.execute("SELECT name FROM automation_triggers WHERE action_template_id = ? AND is_active = 1", (template_id,))]
    try:
        starts += [r[0] for r in conn.execute("SELECT name FROM inbound_triggers WHERE action_template_id = ? AND is_active = 1", (template_id,))]
    except sqlite3.OperationalError:
        pass
    try:
        changed = conn.execute("SELECT MAX(created_at) FROM process_changes WHERE template_id = ?", (template_id,)).fetchone()[0]
    except sqlite3.OperationalError:
        changed = None
    approval_steps = [st["seq"] for st in steps if st["requires_approval"]]
    return {
        "template_id": template_id, "name": t["name"], "description": t["description"] or "", "is_active": bool(t["is_active"]),
        "owner": _name(conn, t["owner_id"]) if "owner_id" in keys else None,
        "reviewed_at": t["reviewed_at"] if "reviewed_at" in keys else None, "last_changed_at": changed,
        "auto_approve_low_risk": bool(t["auto_approve_low_risk"]) if "auto_approve_low_risk" in keys else False,
        "baseline_minutes": t["baseline_minutes"] if "baseline_minutes" in keys else None,
        "steps": steps, "auto_starts": starts,
        "my_part": {"human_steps": my_steps, "approval_steps": approval_steps,
                    "approvers": approvers, "approver_fallback": not approvers},
    }
