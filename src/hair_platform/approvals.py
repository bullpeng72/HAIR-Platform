"""다단계 결재라인(조직도 매니저 관계 기반 자동 라우팅).

`users.manager_id` 체인을 따라 승인 단계를 구성한다. 매니저 체인이 없으면(예: Admin
본인 요청) 단일 단계로 폴백하고 그 단계는 특정 승인자를 지정하지 않는다
(`approver_id=NULL`) — v0/v2의 단일 승인자 동작과 동일하게 유지된다.
"""

from __future__ import annotations

import sqlite3


def build_manager_chain(
    conn: sqlite3.Connection, user_id: int, max_depth: int = 10
) -> list[int]:
    """user_id의 상사 → 그 상사의 상사 … 순서로 매니저 id 체인을 반환한다(순환 방지)."""
    chain: list[int] = []
    seen = {user_id}
    row = conn.execute(
        "SELECT manager_id FROM users WHERE id = ?", (user_id,)
    ).fetchone()
    depth = 0
    while row and row["manager_id"] is not None and depth < max_depth:
        manager_id = row["manager_id"]
        if manager_id in seen:
            break
        chain.append(manager_id)
        seen.add(manager_id)
        row = conn.execute(
            "SELECT manager_id FROM users WHERE id = ?", (manager_id,)
        ).fetchone()
        depth += 1
    return chain


def can_decide(conn: sqlite3.Connection, user_id: int) -> bool:
    """켜진 admin·manager인가(결재를 결정할 수 있는 사람)."""
    r = conn.execute("SELECT role, is_active FROM users WHERE id = ?", (user_id,)).fetchone()
    return r is not None and bool(r["is_active"]) and r["role"] in ("admin", "manager")


def direct_boss(conn: sqlite3.Connection, user_id: int) -> int | None:
    """결재할 수 있는 가장 가까운 상사."""
    return next((m for m in build_manager_chain(conn, user_id) if can_decide(conn, m)), None)


def needs_full_line(conn: sqlite3.Connection, subject_type: str, subject_id: int) -> bool:
    """이 건이 윗선 전체의 결재를 받아야 하나 — admin·manager가 그 할 일에 켠 경우만(`tasks.full_approval_line`)."""
    task_sql = {"assignment": "SELECT task_id FROM assignments WHERE id = ?", "deliverable": "SELECT task_id FROM deliverables WHERE id = ?",
                "pipeline_run_stage": "SELECT r.task_id FROM pipeline_run_stages s JOIN pipeline_runs r ON r.id = s.pipeline_run_id WHERE s.id = ?"}
    if subject_type not in task_sql:
        return False
    row = conn.execute(f"SELECT full_approval_line FROM tasks WHERE id = ({task_sql[subject_type]})", (subject_id,)).fetchone()
    return bool(row and row[0])


def _is_shadow_author(conn: sqlite3.Connection, deliverable_id: int) -> bool:
    row = conn.execute(
        "SELECT d.author_type AS author_type, a.autonomy AS autonomy FROM deliverables d "
        "LEFT JOIN agent_pool a ON a.id = d.author_id WHERE d.id = ?",
        (deliverable_id,),
    ).fetchone()
    return bool(row) and row["author_type"] == "agent" and row["autonomy"] == "shadow"


def create_approval_chain(
    conn: sqlite3.Connection, requested_by: int, subject_type: str, subject_id: int, line_of: int | None = None
) -> list[int]:
    """승인 단계 행을 생성한다. 1단계만 즉시 `pending`, 나머지는 `waiting`.

    결재는 **직속 상사 한 명**이 한다(2026-12-10, 사용자 결정 — 예전엔 조직도 끝까지 모두 승인해야 해, 상사가 셋이면 결과물 하나에
    결재가 세 번이었다). 중요한 업무만 윗선 전체를 거친다(`needs_full_line`). `line_of` — 요청자가 아니라 이 사람의 상사에게 간다
    (사람·팀 배정은 맡을 사람의 상사가 정한다). 요청자 본인은 늘 결재선에서 빠진다.

    결정할 수 없는 상사는 건너뛴다(2026-11-28) — 계정이 꺼졌거나 admin·manager가 아닌 상사(`decide`는 admin·manager만)를
    지정 승인자로 넣으면 그 단계는 아무도 처리하지 못하고(admin 대리 결정 외) 멈춰 있었다. 건너뛴 사람의 상사는 그대로
    체인에 남고, 남는 사람이 없으면 다른 요청처럼 admin·manager 누구나 단계 하나가 된다.

    섀도 모드(2.2, 2026-12-16) — `subject_type`이 "deliverable"이고 그 작성자(Agent)의 자율 등급이 'shadow'면
    결재 자체를 만들지 않는다(`deliverables.status`를 'draft'로 되돌리고 `is_shadow`만 켠다) — 신규·변경
    에이전트의 결과를 실제로 쓰지 않고 비교만 하는 단계라 결재선에 아무도 올릴 필요가 없다."""
    if subject_type == "deliverable" and _is_shadow_author(conn, subject_id):
        conn.execute(
            "UPDATE deliverables SET status = 'draft', is_shadow = 1 WHERE id = ?", (subject_id,)
        )
        return []
    chain = [m for m in build_manager_chain(conn, requested_by if line_of is None else line_of)
             if can_decide(conn, m) and m != requested_by]
    if not needs_full_line(conn, subject_type, subject_id):
        chain = chain[:1]
    approver_ids: list[int | None] = list(chain) if chain else [None]

    approval_ids: list[int] = []
    for step, approver_id in enumerate(approver_ids, start=1):
        cur = conn.execute(
            "INSERT INTO approvals "
            "(requested_by, subject_type, subject_id, step, approver_id, status) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (
                requested_by,
                subject_type,
                subject_id,
                step,
                approver_id,
                "pending" if step == 1 else "waiting",
            ),
        )
        assert cur.lastrowid is not None
        approval_ids.append(cur.lastrowid)
        if step == 1:
            _mark_pending_since(conn, cur.lastrowid)
    return approval_ids


def activate_next_step(
    conn: sqlite3.Connection, subject_type: str, subject_id: int, current_step: int
) -> bool:
    """다음 단계를 `pending`으로 활성화한다. 다음 단계가 없으면 False(체인 종료)."""
    next_row = conn.execute(
        "SELECT id FROM approvals WHERE subject_type = ? AND subject_id = ? AND step = ?",
        (subject_type, subject_id, current_step + 1),
    ).fetchone()
    if next_row is None:
        return False
    conn.execute(
        "UPDATE approvals SET status = 'pending' WHERE id = ?", (next_row["id"],)
    )
    _mark_pending_since(conn, next_row["id"])
    return True


def _mark_pending_since(conn: sqlite3.Connection, approval_id: int) -> None:
    """그 단계가 지정 승인자 앞에 놓인 시각(2026-11-27, Resource Management Phase C — 에스컬레이션 기준)."""
    try:
        conn.execute("UPDATE approvals SET pending_since = datetime('now') WHERE id = ?", (approval_id,))
    except sqlite3.OperationalError:  # 마이그레이션 전
        pass


def skip_remaining_steps(
    conn: sqlite3.Connection, subject_type: str, subject_id: int, from_step: int
) -> None:
    """반려 시 아직 결정되지 않은 나머지 단계를 전부 `skipped`로 닫는다."""
    conn.execute(
        "UPDATE approvals SET status = 'skipped' "
        "WHERE subject_type = ? AND subject_id = ? AND step > ? "
        "AND status IN ('pending', 'waiting')",
        (subject_type, subject_id, from_step),
    )


def describe_subject(conn: sqlite3.Connection, subject_type: str, subject_id: int) -> dict:
    """결재 대상 설명(`_describe`)에 업무 제목·번호와 "무엇을 승인하는지"를 붙인다(2026-12-10 — 1단계 계획 승인과 담당 배정
    승인이 목록에서 똑같이 "결재"로만 보여, 무엇을 승인했는지 알 수 없었다)."""
    from hair_platform import work_titles

    out = dict(_describe(conn, subject_type, subject_id))
    names = work_titles.for_task(conn, out.get("task_id"))
    out["brief_title"], out["brief_id"] = names.get("title"), names.get("brief_id")
    out["subject_label"] = _subject_label(subject_type, out)
    return out


def _subject_label(subject_type: str, info: dict) -> str | None:
    if subject_type == "assignment":
        kind = {"human": "사람", "agent": "AI 에이전트", "team": "팀", "pipeline": "파이프라인"}.get(info.get("resource_type") or "")
        return f"담당 배정 승인({kind})" if kind else None
    if subject_type == "pipeline_run_stage" and info.get("stage_name"):
        return f"{info['stage_seq']}단계 결과 승인 — {info['stage_name']}"
    return "결과물 승인" if subject_type == "deliverable" and info.get("task_id") else None


def _describe(
    conn: sqlite3.Connection, subject_type: str, subject_id: int
) -> dict:
    """결재 대상을 사람이 알아볼 수 있는 정보로 풀어준다.

    사용자 보고(2026-10-13, "에이전트 ID만 노출되고 사람이름이나
    에이전트명이 표시되지 않는 경우도 있어... 사람이 활용하는 관점으로
    개선") — `approvals.subject_type`/`subject_id`는 `assignments.id`
    또는 `deliverables.id`일 뿐이라(그 자체로는 사람이 읽을 수 없는
    내부 FK), 승인권자가 "결재 대기 #12"만 보고는 무엇을 승인하는지
    전혀 알 수 없었다 — 다른 탭을 또 열어 역추적해야 했다. `assignments`/
    `deliverables`를 각각 `tasks`+사람/Agent 이름까지 조인해, "무슨
    업무에 누구를/누가 쓴 결과물을" 즉시 보여준다.

    대상이 이미 지워졌으면(브리프 삭제 등) 전부 `None`으로 돌아간다 —
    존재하지 않는 레코드를 에러로 막지 않고 화면에서 "정보 없음"으로
    자연스럽게 떨어지게 한다."""
    empty = {
        "task_id": None,
        "task_role_name": None,
        "resource_type": None,
        "resource_name": None,
    }
    if subject_type == "assignment":
        row = conn.execute(
            """
            SELECT a.task_id, a.resource_type, a.resource_id, t.role_name,
                   hp.name AS human_name,
                   COALESCE(ap.name, ap.role_name) AS agent_role_name,
                   tm.name AS team_name,
                   pt.name AS pipeline_name
            FROM assignments a
            JOIN tasks t ON t.id = a.task_id
            LEFT JOIN human_pool hp ON hp.id = a.resource_id AND a.resource_type = 'human'
            LEFT JOIN agent_pool ap ON ap.id = a.resource_id AND a.resource_type = 'agent'
            LEFT JOIN teams tm ON tm.id = a.resource_id AND a.resource_type = 'team'
            LEFT JOIN pipeline_templates pt ON pt.id = a.resource_id AND a.resource_type = 'pipeline'
            WHERE a.id = ?
            """,
            (subject_id,),
        ).fetchone()
        if row is None:
            return empty
        resource_names = {
            "human": row["human_name"],
            "agent": row["agent_role_name"],
            "team": row["team_name"],
            "pipeline": row["pipeline_name"],
        }
        return {
            "task_id": row["task_id"],
            "task_role_name": row["role_name"],
            "resource_type": row["resource_type"],
            "resource_name": resource_names.get(row["resource_type"]),
        }
    if subject_type == "deliverable":
        # `content`/`content_type`(2026-10-28, 사용자 보고 "결재에서
        # 승인을 요청하고 있으나, 해당 컨텐츠를 검토할 수 있는 UI가
        # 없어") — 지금까지 결재자는 "누가 어느 업무에 낸 산출물인지"
        # 만 알고, 실제 내용은 다른 탭(Task 협업 워크스페이스)을 또
        # 열어야만 볼 수 있었다. 결재함 화면이 바로 보여줄 수 있게
        # 내용 자체도 같이 내려준다.
        row = conn.execute(
            """
            SELECT d.task_id, d.author_type, d.author_id, d.content, d.content_type,
                   t.role_name, u.username AS human_username,
                   COALESCE(ap.name, ap.role_name) AS agent_role_name
            FROM deliverables d
            JOIN tasks t ON t.id = d.task_id
            LEFT JOIN users u ON u.id = d.author_id AND d.author_type = 'human'
            LEFT JOIN agent_pool ap ON ap.id = d.author_id AND d.author_type = 'agent'
            WHERE d.id = ?
            """,
            (subject_id,),
        ).fetchone()
        if row is None:
            return empty
        resource_names = {
            "human": row["human_username"],
            "agent": row["agent_role_name"],
        }
        return {
            "task_id": row["task_id"],
            "task_role_name": row["role_name"],
            "resource_type": row["author_type"],
            "resource_name": resource_names.get(row["author_type"]),
            "content": row["content"],
            "content_type": row["content_type"],
        }
    if subject_type == "pipeline_run_stage":
        # 사용자 요청(2026-10-18, "최소 HITL/HOTL" 파이프라인) — 결재함에
        # "어느 할 일의 몇 번째 단계(파이프라인 이름)"가 떠야 결재자가
        # 무엇을 보는지 알 수 있다(assignment/deliverable과 같은 원칙).
        #
        # `content`(2026-10-28, 사용자 보고 "결재에서 승인을 요청하고
        # 있으나, 해당 컨텐츠를 검토할 수 있는 UI가 없어") — 이
        # 단계의 실제 산출물은 `pipeline_run_stages.output`에 그대로
        # 있는데 결재함은 그걸 전혀 안 보여줬다. `content_type`은
        # 고정 "markdown"(파이프라인 엔진이 만드는 산출물은 LLM이
        # 쓴 마크다운 텍스트이기 때문 — `_execute_stage_attempt()`가
        # `deliverables.content_type`에 쓰는 'text'보다 실제 내용에
        # 더 맞게 렌더링된다).
        row = conn.execute(
            """
            SELECT pr.task_id, t.role_name, pt.name AS pipeline_name,
                   ps.name AS stage_name, ps.seq_order AS stage_seq_order,
                   prs.output
            FROM pipeline_run_stages prs
            JOIN pipeline_runs pr ON pr.id = prs.pipeline_run_id
            JOIN pipeline_templates pt ON pt.id = pr.pipeline_template_id
            JOIN pipeline_stages ps ON ps.id = prs.stage_id
            JOIN tasks t ON t.id = pr.task_id
            WHERE prs.id = ?
            """,
            (subject_id,),
        ).fetchone()
        if row is None:
            return empty
        return {
            "task_id": row["task_id"],
            "task_role_name": row["role_name"],
            "resource_type": "pipeline_run_stage",
            "resource_name": f"{row['pipeline_name']} — {row['stage_seq_order']}단계 "
            f"({row['stage_name']})",
            "stage_seq": row["stage_seq_order"],
            "stage_name": row["stage_name"],
            "content": row["output"],
            "content_type": "markdown",
        }
    if subject_type == "knowledge_submission":
        # 지식베이스 등록 결재(2026-11-20) — 지연 import: knowledge_submissions
        # → deliverables → approvals 순환을 피한다.
        from hair_platform import knowledge_submissions

        return knowledge_submissions.describe_for_approval(conn, subject_id) or empty
    return empty


def could_decide(user, approval) -> bool:
    """이 사람(켜진 계정)이 이 결재를 결정할 자격이 있나 — 요청자 여부는 따지지 않는다."""
    if not user or not user["is_active"]:
        return False
    if user["role"] == "admin":
        return True
    if user["role"] != "manager" or approval["subject_type"] == "knowledge_submission":
        return False
    return approval["approver_id"] is None or approval["approver_id"] == user["id"]


def sole_approver(conn: sqlite3.Connection, approval) -> bool:
    """요청자가 이 결재를 결정할 수 있는 유일한 사람인가(2026-12-03, 사용자 보고 — admin 한 명뿐인 설치에서 admin이
    낸 파이프라인·배정 요청이 "내가 요청한 건"에 대기로만 남고 아무도 결정할 수 없었다).

    자기 승인 금지는 "다른 사람이 확인한다"가 목적인데, 결정할 수 있는 다른 사람이 아예 없으면 그 일이 영영 멈춘다.
    그때만 요청자 본인이 결정하게 하고(활동 기록 `approval_self_decided_sole_approver`), 결정할 수 있는 다른 켜진
    admin·manager가 한 명이라도 있으면 예전처럼 막는다."""
    requester = conn.execute("SELECT id, role, is_active FROM users WHERE id = ?",
                             (approval["requested_by"],)).fetchone()
    if not could_decide(requester, approval):
        return False
    others = conn.execute("SELECT id, role, is_active FROM users WHERE is_active = 1 AND id != ? "
                          "AND role IN ('admin', 'manager')", (approval["requested_by"],)).fetchall()
    return not any(could_decide(u, approval) for u in others)


def list_inbox(conn: sqlite3.Connection, user_id: int, role: str) -> list[dict]:
    """Phase 5(통합 인박스)를 위해
    `app.py`의 `GET /api/approvals?scope=inbox`에 있던 로직을 재사용
    가능하게 뽑아냈다(동작 변경 없음, 순수 추출) — "내가 지금 결정할 수
    있는 건"만 보여준다: 아직 `pending`이고, 내가 요청자가 아니며
    (self-approval 제외), Admin이면 전부, 매니저면 승인자
    미지정이거나 나로 지정된 건만. Admin/매니저가 아니면 빈 리스트.

    사용자 요청(2026-11-03, "결재 내 승인 대기의 경우 요청자가, 내가
    요청한 건의 경우 결재권자가 표시되도록") — `requested_by`/
    `approver_id`/`approved_by`는 전부 숫자 user id뿐이라 화면에
    이름을 못 보여줬다. `users`를 세 번 조인해 세 이름을 전부
    내려준다(어느 화면이 어떤 열을 쓸지는 `webui.py`가 고른다 —
    `scope=mine`도 같은 모양으로 맞춘다, `app.py` `list_approvals`
    참고)."""
    base_select = (
        "SELECT a.*, "
        "ru.username AS requested_by_username, "
        "apv.username AS approver_username, "
        "adu.username AS approved_by_username "
        "FROM approvals a "
        "LEFT JOIN users ru ON ru.id = a.requested_by "
        "LEFT JOIN users apv ON apv.id = a.approver_id "
        "LEFT JOIN users adu ON adu.id = a.approved_by "
    )
    if role == "admin":
        rows = conn.execute(
            base_select
            + "WHERE a.status = 'pending' AND a.requested_by != ? ORDER BY a.id ASC",
            (user_id,),
        ).fetchall()
    elif role == "manager":
        # 지식베이스 등록 결재(`knowledge_submission`, 2026-11-20)는 admin
        # 전용이다 — approver_id가 비어 있어도 매니저에겐 안 보인다.
        # 결재 위임(2026-11-27, Resource Management Phase C) — 오늘 나에게 결재를 맡긴 사람 몫도 보인다.
        from hair_platform import resource_lifecycle

        delegators = resource_lifecycle.delegators_for(conn, user_id)
        marks = ",".join("?" * len(delegators)) or "NULL"
        rows = conn.execute(
            base_select
            + "WHERE a.status = 'pending' AND a.requested_by != ? "
            f"AND (a.approver_id IS NULL OR a.approver_id = ? OR a.approver_id IN ({marks})) "  # noqa: S608 — 자리표시자만
            "AND a.subject_type != 'knowledge_submission' ORDER BY a.id ASC",
            (user_id, user_id, *delegators),
        ).fetchall()
    else:
        return []
    out = [dict(row) for row in rows]
    # 결정할 다른 사람이 없는 내 요청(2026-12-03) — 본인이 결정하도록 보여 준다(`sole_approver`).
    own = conn.execute(base_select + "WHERE a.status = 'pending' AND a.requested_by = ? ORDER BY a.id ASC",
                       (user_id,)).fetchall()
    for row in own:
        if sole_approver(conn, row):
            out.append({**dict(row), "sole_approver": True})
    out.sort(key=lambda r: r["id"])
    if role == "manager":
        for r in out:
            r["on_behalf_of"] = r["approver_username"] if r["approver_id"] not in (None, user_id) else None
    return out
