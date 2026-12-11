"""파이프라인 설계 점검(2026-12-10, 파이프라인 품질 4차) — 돌려 보기 전에 설정만 보고 품질 문제를 찾는다(AI를 부르지 않는다).

지금까지 겪은 문제는 대부분 설정에서 이미 보였다: 최종 결과물 단계가 없어 검토 의견이 결과물이 됐고(초안 기능), 최종 판정이 되돌릴
곳이 없어 고칠 사람에게 가지 못했고(#22), 문서를 쓰는 단계의 담당자가 "HTML 슬라이드로 작성"하게 돼 있었다.

- `block` — 이대로는 제대로 된 결과가 나오지 않는다. 새 파이프라인은 이것을 고쳐야 시운전할 수 있다(`pipeline_release`).
- `warn` — 돌아가지만 품질이 떨어질 수 있다.

`auto`가 True인 것은 `fix()`가 고친다(지시문·담당자는 사람이 정할 일이라 고치지 않는다)."""

from __future__ import annotations

import json
import re
import sqlite3

from hair_platform import pipeline_runtime as pr

_REWRITE_RE = re.compile(r"(?:최종본|완성본|고친\s*(?:글|문서|결과물))[^.\n]{0,12}(?:내세요|작성|출력|제출)|다시\s*(?:쓰세요|작성하세요)")
_HTML_RE = re.compile(r"HTML|슬라이드|발표자료", re.IGNORECASE)


def _rows(conn: sqlite3.Connection, template_id: int) -> list[sqlite3.Row]:
    return conn.execute("SELECT * FROM pipeline_stages WHERE pipeline_template_id = ? ORDER BY seq_order, id", (template_id,)).fetchall()


def _roles(conn: sqlite3.Connection, stage_id: int) -> list[str]:
    return [r[0] for r in conn.execute("SELECT role_name FROM pipeline_stage_agents WHERE stage_id = ? ORDER BY seq_order, id", (stage_id,))]


def _names(raw: str | None) -> list[str]:
    try:
        return [str(x) for x in json.loads(raw or "[]")]
    except ValueError:
        return []


def check(conn: sqlite3.Connection, template_id: int) -> list[dict]:
    """설계 문제들 — [{level, code, stage_id, stage_name, text, auto}]. 막는 것 먼저."""
    stages = _rows(conn, template_id)
    out: list[dict] = []

    def add(level: str, code: str, text: str, stage=None, auto: bool = False) -> None:
        out.append({"level": level, "code": code, "stage_id": stage["id"] if stage is not None else None,
                    "stage_name": stage["name"] if stage is not None else None, "text": text, "auto": auto})

    if not stages:
        add("block", "no_stages", "단계가 없습니다 — 단계를 추가하세요")
        return out
    agents = {r["role_name"]: r for r in conn.execute("SELECT role_name, expected_output FROM agent_pool WHERE status = 'active'")}
    tools = {r[0] for r in conn.execute("SELECT name FROM tool_pool WHERE is_active = 1")}
    review = [s for s in stages if s["mode"] != "human" and pr.is_review_stage(s)]
    reviewed = {s["id"] for s in review}
    making = [s for s in stages if s["mode"] != "human" and s["id"] not in reviewed]
    final = [s for s in stages if s["is_primary_deliverable"]]
    by_id = {s["id"]: s for s in stages}

    if not final:
        add("block", "no_final", "최종 결과물을 만드는 단계가 정해지지 않았습니다 — 마지막 단계의 글(검토 의견일 수 있음)이 결과물이 됩니다",
            auto=bool(making))
    for s in final:
        if s["id"] in reviewed:
            add("block", "final_is_review", "검토·판정 단계가 최종 결과물로 표시돼 있습니다 — 검토 의견이 결과물이 됩니다", s, auto=len(making) > 0)
    if not any(s["requires_human_approval"] or s["mode"] == "human" for s in stages):
        add("block", "no_human", "사람이 확인하는 단계가 없습니다 — 마지막 단계에 '사람 승인'을 켜세요", auto=True)
    for s in stages:
        if s["mode"] == "human":
            continue
        for role in _roles(conn, s["id"]):
            if role not in agents:
                add("block", "unknown_role", f"담당 에이전트 '{role}'이(가) 없거나 꺼져 있습니다", s)
        for tool in _names(s["required_tools"]):
            if tool not in tools:
                add("block", "unknown_tool", f"필수 도구 '{tool}'이(가) 없거나 꺼져 있습니다", s)
        if len((s["instructions"] or "").strip()) < 10:
            add("block", "no_instructions", "지시문이 없거나 너무 짧습니다 — 무엇을 받아 무엇을 내야 하는지 적으세요", s)
        target = by_id.get(s["on_fail_return_stage_id"]) if s["on_fail_return_stage_id"] else None
        if s["on_fail_return_stage_id"] and (target is None or target["seq_order"] >= s["seq_order"]):
            add("block", "bad_return", "되돌릴 단계가 없거나 이 단계보다 뒤에 있습니다", s)
        elif target is not None and target["id"] in reviewed:
            add("warn", "return_to_review", f"검토에 걸리면 검토 단계('{target['name']}')로 되돌립니다 — 만드는 단계로 되돌려야 고쳐집니다", s)

    first_final = min((s["seq_order"] for s in final if s["id"] not in reviewed), default=None)
    if first_final is not None:
        after = [s for s in review if s["seq_order"] > first_final]
        if not after:
            add("warn", "no_review", "최종 결과물을 검토하는 단계가 없습니다 — 작성자와 다른 역할이 검토하게 하면 품질이 좋아집니다")
        for s in after:
            if not s["on_fail_return_stage_id"]:
                add("warn", "review_no_return", "검토에 걸려도 고칠 단계로 되돌아가지 않습니다", s, auto=True)
            if not s["checks_requirements_traceability"] and s is after[0]:
                add("warn", "no_traceability", "요구사항을 빠짐없이 반영했는지 확인하지 않습니다", s, auto=True)
            if _REWRITE_RE.search(s["instructions"] or ""):
                add("warn", "review_rewrites", "검토 지시에 '다시 작성'이 섞여 있습니다 — 검토는 판정과 고칠 곳만 쓰게 하세요", s)
        writers = {r for s in final for r in _roles(conn, s["id"])}
        for s in after:
            same = writers & set(_roles(conn, s["id"]))
            if same:
                add("warn", "self_review", f"'{', '.join(sorted(same))}'이(가) 자기가 쓴 것을 검토합니다 — 다른 역할에 맡기세요", s)
    for s in final:
        if s["output_content_type"] not in ("text", "markdown"):
            continue
        for role in _roles(conn, s["id"]):
            form = agents[role]["expected_output"] if role in agents else ""
            if form and _HTML_RE.search(form) and not form.startswith("요청이나 단계 지시가"):
                add("warn", "format_conflict", f"이 단계는 문서를 만드는데 '{role}'은 발표자료(HTML)를 쓰게 설정돼 있습니다", s)
    out.sort(key=lambda p: p["level"] != "block")
    return out


def blockers(problems: list[dict]) -> list[dict]:
    return [p for p in problems if p["level"] == "block"]


def _final_candidate(stages: list, reviewed: set[int]):
    """최종 결과물 단계로 삼을 것 — 검토가 되돌리는 단계, 없으면 마지막 만드는 단계."""
    making = [s for s in stages if s["mode"] != "human" and s["id"] not in reviewed]
    targets = {s["on_fail_return_stage_id"] for s in stages if s["on_fail_return_stage_id"]}
    pointed = [s for s in making if s["id"] in targets]
    return (pointed or making or [None])[-1]


def fix(conn: sqlite3.Connection, actor_id: int, template_id: int) -> list[str]:
    """고칠 수 있는 것을 고친다 → 고친 것의 설명."""
    done: list[str] = []
    for _ in range(3):  # 하나를 고치면 다음 문제가 드러나기도 한다(최종 결과물을 정하면 검토 점검이 시작된다)
        problems = [p for p in check(conn, template_id) if p["auto"]]
        if not problems:
            break
        stages = _rows(conn, template_id)
        reviewed = {s["id"] for s in stages if s["mode"] != "human" and pr.is_review_stage(s)}
        candidate = _final_candidate(stages, reviewed)
        for p in problems:
            if p["code"] == "no_final" and candidate is not None:
                pr.update_stage(conn, actor_id, candidate["id"], is_primary_deliverable=True)
                done.append(f"'{candidate['name']}'을(를) 최종 결과물 단계로 정했습니다")
            elif p["code"] == "final_is_review":
                pr.update_stage(conn, actor_id, p["stage_id"], is_primary_deliverable=False)
                done.append(f"'{p['stage_name']}'의 최종 결과물 표시를 뺐습니다")
            elif p["code"] == "no_human":
                pr.update_stage(conn, actor_id, stages[-1]["id"], requires_human_approval=True)
                done.append(f"'{stages[-1]['name']}'에 사람 승인을 켰습니다")
            elif p["code"] == "review_no_return" and candidate is not None:
                pr.update_stage(conn, actor_id, p["stage_id"], on_fail_return_stage_id=candidate["id"])
                done.append(f"'{p['stage_name']}'에 걸리면 '{candidate['name']}'(으)로 되돌리게 했습니다")
            elif p["code"] == "no_traceability":
                pr.update_stage(conn, actor_id, p["stage_id"], checks_requirements_traceability=True)
                done.append(f"'{p['stage_name']}'에서 요구사항 반영을 확인하게 했습니다")
    return done
