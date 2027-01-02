"""배정 요청·승인 확정 처리(3중 기록 트랜잭션 원자성).

`assignments`·`assignment_history`·`approvals`(다단계 결재라인, `approvals.py`)는
이 모듈이 하나의 트랜잭션으로 묶는다(commit은 호출자가 한다 — decide_approval에서
audit_log 기록까지 같은 트랜잭션으로 커밋).

조직도·배분은 이 모듈이 공유하는 `assignments` 테이블 하나를 통해서만
데이터를 주고받는다(이중 쓰기 방지).
"""

from __future__ import annotations

import sqlite3

from hair_platform import approvals as approvals_mod
from hair_platform import audit, db


def confirmed_count(
    conn: sqlite3.Connection, resource_type: str, resource_id: int
) -> int:
    row = conn.execute(
        "SELECT COUNT(*) AS c FROM assignments "
        "WHERE resource_type = ? AND resource_id = ? AND status = 'confirmed'",
        (resource_type, resource_id),
    ).fetchone()
    return row["c"]


def _record_history(
    conn: sqlite3.Connection,
    assignment_id: int,
    from_status: str | None,
    to_status: str,
    changed_by: int,
    reason: str | None = None,
) -> None:
    conn.execute(
        "INSERT INTO assignment_history "
        "(assignment_id, from_status, to_status, changed_by, reason) VALUES (?, ?, ?, ?, ?)",
        (assignment_id, from_status, to_status, changed_by, reason),
    )


def create_assignment_request(
    conn: sqlite3.Connection,
    task_id: int,
    resource_type: str,
    resource_id: int,
    requested_by: int,
    team_leader_id: int | None = None,
    replaces_assignment_id: int | None = None,
) -> dict:
    """배정 요청(assignments.status='requested') + 결재라인(approvals) + 이력을 커밋한다.

    결재라인은 요청자의 조직도 매니저 체인을 따라 다단계로 구성된다.
    반환하는 `approval_id`는 체인의 1단계(즉시 결정 가능한 단계) id다 — 하위 호환용.

    사용자 요청(2026-10-06, 다자간 팀 협업 기획 Phase 1+2) —
    `resource_type="team"`
    이면 `resource_id`는 `teams.id`이고, 결재라인은 **팀 리더**(`team_
    leader_id`, 비워두면 `requested_by`가 기본값)의 매니저 체인을 따른다
    — "팀의 승인 주체는 팀 리더"라는 사용자 결정을 그대로 반영한다
    (요청을 대신 제출한 관리자가 아니라 리더의 조직도 위치가 결재
    경로를 결정). `replaces_assignment_id`를 주면 그 배정이 같은
    `task_id`를 가리키는지 미리 검증한다 — 승인 시점에야 틀렸다는 걸
    알면 되돌리기 번거롭기 때문에 요청 시점에 막는다."""
    if resource_type == "team":
        team = conn.execute(
            "SELECT id FROM teams WHERE id = ?", (resource_id,)
        ).fetchone()
        if team is None:
            raise ValueError("team_not_found")
        if team_leader_id is None:
            team_leader_id = requested_by
    if resource_type == "pipeline":
        # 사용자 요청(2026-10-29, "파이프라인을 assignments.resource_type에
        # 추가") — 승인 확정 시점에 `pipeline_runtime.start_pipeline_run()`
        # 이 똑같은 존재/활성 여부를 다시 확인하지만, 여기서 먼저
        # 검증해두면 "요청" 시점에 바로 400으로 피드백할 수 있다
        # (`deliverables.py`의 "some_agents_not_active" 동기 사전 체크와
        # 같은 이유).
        template = conn.execute(
            "SELECT id, is_active FROM pipeline_templates WHERE id = ?",
            (resource_id,),
        ).fetchone()
        if template is None:
            raise ValueError("pipeline_template_not_found")
        if not template["is_active"]:
            raise ValueError("pipeline_template_inactive")
    if replaces_assignment_id is not None:
        target = conn.execute(
            "SELECT task_id FROM assignments WHERE id = ?", (replaces_assignment_id,)
        ).fetchone()
        if target is None:
            raise ValueError("replaces_assignment_not_found")
        if target["task_id"] != task_id:
            raise ValueError("replaces_assignment_task_mismatch")

    _refuse_duplicate(conn, task_id, resource_type, resource_id, replaces_assignment_id)

    # 누구의 상사가 결재하나 — 팀은 팀 리더, 사람은 맡을 사람의 상사(2026-12-10 — 예전엔 요청자의 상사라, 남의 부하에게 일을
    # 맡기는데 그 부하의 상사는 몰랐다). 맡을 사람에게 상사가 없으면 요청자의 상사.
    line_of: int | None = team_leader_id if resource_type == "team" else None
    assigned_by_boss = False
    if resource_type == "human":
        who = conn.execute("SELECT user_id FROM human_pool WHERE id = ?", (resource_id,)).fetchone()
        boss = approvals_mod.direct_boss(conn, who["user_id"]) if who is not None and who["user_id"] is not None else None
        if boss is not None:
            line_of = who["user_id"]
            assigned_by_boss = boss == requested_by  # 내 부하에게 맡긴다 — 결재할 사람이 나다

    # 사용자 요청(2026-11-05, 로드맵 7번 "셀프배정 결재 단순화") — 요청자가
    # 곧 배정 대상 본인(resource_type='human'이고 그 human_pool 레코드의
    # user_id가 requested_by와 같음)이면, 결재 체인이 보호하려는 "타인
    # 자원 배분 통제"라는 목적 자체가 성립하지 않는다(본인 시간만 쓸 뿐
    # 아무도 커밋당하지 않음) — `create_delegation()`(Agent 위임 전용,
    # 결재 없이 즉시 confirmed)과 같은 논리를 사람 셀프배정에도 적용한다.
    # 역할(member/manager/admin)과 무관하게 "요청자==배정 대상 본인"
    # 관계 하나로만 판단한다.
    is_self_assignment = resource_type == "human" and (
        conn.execute(
            "SELECT 1 FROM human_pool WHERE id = ? AND user_id = ?",
            (resource_id, requested_by),
        ).fetchone()
        is not None
    )

    # AI 배정 결재 정책(2026-12-07, UX 개선 P0-3) — admin이 "결과물 결재 한 번"으로 정했으면 AI 에이전트·파이프라인 배정은
    # 셀프배정처럼 바로 확정한다(사람의 판단은 결과물 결재에서). 사람·팀 배정은 그대로 결재를 거친다.
    from hair_platform import org_policy

    confirmed_by_policy = resource_type in ("agent", "pipeline") and org_policy.ai_assignment_approval() == "skip"

    with db.transaction(conn):  # 함께 확정·함께 취소(2026-12-01, P0-1)
        # 실측 버그(2027-01-02, 직접 동시 테스트 — 15회 중 14회 재현) — 위 `_refuse_duplicate()`는 이
        # 트랜잭션(BEGIN IMMEDIATE, 쓰기 잠금) 밖이라, 거의 동시에 들어온 두 요청이 둘 다 중복이 없는
        # 상태를 보고 통과해 같은 task에 같은 자원이 두 번 배정됐다. 쓰기 잠금을 잡은 뒤 다시 한번
        # 확인한다 — 먼저 들어온 다른 요청이 그사이 커밋했으면(BEGIN IMMEDIATE가 직렬화) 여기서 잡힌다.
        _refuse_duplicate(conn, task_id, resource_type, resource_id, replaces_assignment_id)
        cur = conn.execute(
            "INSERT INTO assignments "
            "(task_id, resource_type, resource_id, requested_by, status, "
            "team_leader_id, replaces_assignment_id) "
            "VALUES (?, ?, ?, ?, 'requested', ?, ?)",
            (
                task_id,
                resource_type,
                resource_id,
                requested_by,
                team_leader_id,
                replaces_assignment_id,
            ),
        )
        assignment_id = cur.lastrowid
        assert assignment_id is not None
        _record_history(conn, assignment_id, None, "requested", requested_by)

        if is_self_assignment or confirmed_by_policy or assigned_by_boss:
            # 결재 체인을 만들지 않고 즉시 확정한다. `resolve_assignment_
            # decision()`을 그대로 재사용해 `replaces_assignment_id`의
            # supersede 로직·`requested→confirmed` 히스토리 기록까지
            # 코드 중복 없이 그대로 적용받는다. `approval_id`는 결재
            # 체인 자체가 없으므로 NULL로 남는다(delegation과 동일).
            resolve_assignment_decision(conn, assignment_id, True, requested_by)
            result = {
                "assignment_id": assignment_id,
                "approval_id": None,
                "approval_ids": [],
                "status": "confirmed",
            }
            if confirmed_by_policy:
                result["confirmed_by"] = "policy"
            audit.record(
                conn,
                requested_by,
                "assignment_confirmed_by_policy" if confirmed_by_policy
                else "assignment_self_confirmed" if is_self_assignment else "assignment_confirmed_by_boss",
                "assignment",
                assignment_id,
                after=result,
            )
        else:
            approval_ids = approvals_mod.create_approval_chain(
                conn, requested_by, "assignment", assignment_id, line_of=line_of
            )
            conn.execute(
                "UPDATE assignments SET approval_id = ? WHERE id = ?",
                (approval_ids[0], assignment_id),
            )
            result = {
                "assignment_id": assignment_id,
                "approval_id": approval_ids[0],
                "approval_ids": approval_ids,
                "status": "requested",
            }
            audit.record(
                conn,
                requested_by,
                "assignment_requested",
                "assignment",
                assignment_id,
                after=result,
            )
    return result


def _refuse_duplicate(conn: sqlite3.Connection, task_id: int, resource_type: str, resource_id: int,
                      replaces_assignment_id: int | None = None) -> None:
    """같은 할 일에 같은 대상을 또 배정하지 않는다(2026-12-10 — 같은 AI를 몇 번이고 배정할 수 있었다)."""
    if conn.execute("SELECT 1 FROM assignments WHERE task_id = ? AND resource_type = ? AND resource_id = ? "
                    "AND status IN ('requested', 'confirmed') AND id IS NOT ?",
                    (task_id, resource_type, resource_id, replaces_assignment_id)).fetchone():
        raise ValueError("already_assigned")


def decline_assignment(conn: sqlite3.Connection, user_id: int, assignment_id: int, reason: str) -> None:
    """맡은 사람이 사유를 적어 일을 돌려준다(2026-12-10) — 배정을 취소하고, 맡긴 사람의 인박스에 사유가 뜬다."""
    row = conn.execute("SELECT a.status, hp.user_id FROM assignments a JOIN human_pool hp ON hp.id = a.resource_id "
                       "WHERE a.id = ? AND a.resource_type = 'human'", (assignment_id,)).fetchone()
    if row is None or row["user_id"] != user_id:
        raise PermissionError("내가 맡은 일만 돌려줄 수 있습니다")
    if row["status"] != "confirmed":
        raise ValueError("이미 끝났거나 취소된 배정입니다")
    if not reason.strip():
        raise ValueError("맡기 어려운 사유를 적어 주세요 — 맡긴 사람에게 전달됩니다")
    conn.execute("UPDATE assignments SET status = 'cancelled' WHERE id = ?", (assignment_id,))
    _record_history(conn, assignment_id, "confirmed", "cancelled", user_id, reason="declined: " + reason.strip()[:1000])
    audit.record(conn, user_id, "assignment_declined", "assignment", assignment_id, after={"reason": reason.strip()[:1000]})
    conn.commit()


def create_delegation(
    conn: sqlite3.Connection, task_id: int, agent_id: int, delegated_by: int
) -> dict:
    """사용자 요청(2026-10-12, "Task 카드에 위임/
    배정 버튼 분리") — Linear의 "위임(delegation)"/"배정(ownership)" 분리,
    Devin의 Ask/Agent 모드 착안. `create_assignment_request()`("배정",
    결재 체인 필수)와 달리 **결재 없이 즉시 `status='confirmed'`로
    만든다** — `approval_id`는 NULL로 남는다(결재 체인 자체가 없다).

    사용자 결정(2026-10-12, "위임은 Gate A-G 그대로 타고, audit_log에도
    남겨줘"): ① Gate A-G는 이 함수가 신경 쓸 필요가 없다 — `agent_
    evaluation.run_and_score()`가 Deliverable 생성 시점에 무조건
    적용되는 로직이라, `status='confirmed'`로만 만들어두면 이후
    `execute-agent`가 평소처럼 그 Deliverable을 만들고 자동으로 Gate가
    매겨진다(코드 변경 불필요 — 이미 그렇게 동작한다). ② `audit.record()`
    를 `"agent_delegated"`라는 별도 action으로 남겨 일반
    `"assignment_confirmed"`(결재를 거친 확정)와 구분한다 — 나중에
    "이 배정이 결재를 거쳤는지 위임으로 바로 됐는지"를 감사로그만 보고
    알 수 있어야 한다.

    agent 전용이다(resource_type='human'/'team'은 이 경량 경로를 쓸
    이유가 없다 — 사람/팀은 원래부터 배정·결재가 "무겁다"는
    불만의 대상이 아니었다, "Linear 위임/배정 분리"도 AI
    Agent 전용 개념이다). self-approval 방지는 적용하지
    않는다 — 승인 단계 자체가 없어 "누가 승인하는지"가 성립하지 않는다
    (위임은 요청자 본인이 즉시 확정한다는 게 설계 그 자체)."""
    task = conn.execute("SELECT id FROM tasks WHERE id = ?", (task_id,)).fetchone()
    if task is None:
        raise ValueError("task_not_found")
    agent = conn.execute(
        "SELECT id, status FROM agent_pool WHERE id = ?", (agent_id,)
    ).fetchone()
    if agent is None:
        raise ValueError("agent_not_found")
    if agent["status"] != "active":
        raise ValueError("agent_not_active")
    _refuse_duplicate(conn, task_id, "agent", agent_id)

    with db.transaction(conn):  # 함께 확정·함께 취소(2026-12-01, P0-1)
        cur = conn.execute(
            "INSERT INTO assignments "
            "(task_id, resource_type, resource_id, requested_by, status) "
            "VALUES (?, 'agent', ?, ?, 'confirmed')",
            (task_id, agent_id, delegated_by),
        )
        assignment_id = cur.lastrowid
        assert assignment_id is not None
        _record_history(
            conn, assignment_id, None, "confirmed", delegated_by, reason="delegated"
        )
        result = {"assignment_id": assignment_id, "status": "confirmed"}
        audit.record(
            conn,
            delegated_by,
            "agent_delegated",
            "assignment",
            assignment_id,
            after={"task_id": task_id, "agent_id": agent_id, **result},
        )
    return result


def ensure_pipeline_assignment(conn: sqlite3.Connection, task_id: int, template_id: int, user_id: int) -> int | None:
    """파이프라인을 실행하면 그 할 일의 담당 배정도 확정한다(2026-12-10, 사용자 보고 — 홈에서 추천받아 실행했는데 "내 업무"에
    없고 업무 요청에는 "배정 안 됨 · 실행 중"이라, 이미 도는 파이프라인을 다시 배정하고 결재까지 받아야 보였다).

    실행이 곧 "이 파이프라인에 맡긴다"는 결정이라 결재를 더 받지 않는다(실행 권한은 부르는 쪽이 이미 확인했다). 확정된 배정이
    있으면 그대로 두고, 결재를 기다리던 같은 배정이 있으면 그것을 확정하고 남은 결재를 닫는다(나중에 승인하면 또 실행되지 않게).
    새로 확정한 배정 id를 돌려준다(커밋은 호출자)."""
    rows = conn.execute("SELECT id, status FROM assignments WHERE task_id = ? AND resource_type = 'pipeline' AND resource_id = ? "
                        "AND status IN ('confirmed', 'requested') ORDER BY id", (task_id, template_id)).fetchall()
    if any(r["status"] == "confirmed" for r in rows):
        return None
    if rows:
        assignment_id = rows[-1]["id"]
        resolve_assignment_decision(conn, assignment_id, True, user_id)
        conn.execute("UPDATE approvals SET status = 'skipped' WHERE subject_type = 'assignment' AND subject_id = ? "
                     "AND status IN ('pending', 'waiting')", (assignment_id,))
    else:
        assignment_id = conn.execute(
            "INSERT INTO assignments (task_id, resource_type, resource_id, requested_by, status) "
            "VALUES (?, 'pipeline', ?, ?, 'confirmed')", (task_id, template_id, user_id)).lastrowid
        assert assignment_id is not None
        _record_history(conn, assignment_id, None, "confirmed", user_id, reason="pipeline_run")
    audit.record(conn, user_id, "assignment_confirmed_by_run", "assignment", assignment_id,
                 after={"task_id": task_id, "pipeline_template_id": template_id})
    return assignment_id


def resolve_assignment_decision(
    conn: sqlite3.Connection, assignment_id: int, approve: bool, decided_by: int
) -> dict:
    """승인/반려 결과를 assignments·assignment_history에 반영한다(커밋은 호출자 책임).

    **정정(2026-10-06, 사용자 요청 — "다중 confirmed 허용의 경우 개별
    배정에도")**: 2026-09-28 수정까지는 "같은 task·같은 resource_type에
    이미 confirmed인 배정이 있으면 자동으로 superseded"였다(재배치
    전제) — 다자간 팀 협업 기획 Phase 1+2로
    "복수의 사람 + 복수의 Agent가 한 task에 동시에 confirmed"를 정식
    지원하면서 이 자동 supersede를 **완전히 없앴다**. 이제 승인은
    기본적으로 아무것도 밀어내지 않고 기존 confirmed 배정들과 공존한다
    — "교체"하고 싶으면 요청 시점에 `AssignmentRequest.replaces_
    assignment_id`를 명시해야 한다(`create_assignment_request()`가 그
    값을 이 배정 행에 저장해두고, 여기서는 그 값이 가리키는 **그
    배정 하나만** confirmed였다면 superseded로 바꾼다 — "같은 task·
    같은 resource_type이면 전부"가 아니라 "명시적으로 지목한 것 하나만"
    이라 다른 resource_type을 건드리던 과거 버그(2026-09-28 수정 사유)
    가 애초에 재발할 수 없는 구조다)."""
    assignment = conn.execute(
        "SELECT * FROM assignments WHERE id = ?", (assignment_id,)
    ).fetchone()
    if assignment is None:
        raise ValueError("assignment_not_found")

    if approve:
        if assignment["replaces_assignment_id"] is not None:
            prev = conn.execute(
                "SELECT id FROM assignments WHERE id = ? AND status = 'confirmed'",
                (assignment["replaces_assignment_id"],),
            ).fetchone()
            if prev is not None:
                conn.execute(
                    "UPDATE assignments SET status = 'superseded' WHERE id = ?",
                    (prev["id"],),
                )
                _record_history(
                    conn,
                    prev["id"],
                    "confirmed",
                    "superseded",
                    decided_by,
                    reason="reassigned",
                )
        new_status = "confirmed"
    else:
        new_status = "rejected"

    conn.execute(
        "UPDATE assignments SET status = ? WHERE id = ?", (new_status, assignment_id)
    )
    _record_history(conn, assignment_id, assignment["status"], new_status, decided_by)
    return {"assignment_id": assignment_id, "status": new_status}


def cancel_assignment(
    conn: sqlite3.Connection,
    actor_id: int,
    assignment_id: int,
    reason: str | None = None,
) -> dict:
    """사용자 보고(2026-10-19, "업무 요청 삭제가 '확정된 배정이 있어
    삭제할 수 없습니다 — 먼저 정리하세요'로 막히는데, 정리할 방법(배정
    취소)이 화면 어디에도 없다") — 지금까지 에러 메시지만 "먼저
    정리하세요"라 안내하고 실제로 정리할 기능이 없었다. `requested`
    (아직 결재 중)·`confirmed`(이미 확정) 배정을 `cancelled`로 되돌린다
    — task/brief/deliverable은 건드리지 않는다(배정 취소와 산출물
    삭제는 별개 결정이라, 산출물이 이미 있으면 관리자가 brief/task
    삭제 시점에 그 사실을 보고 따로 판단하게 둔다).

    `requested` 상태를 취소할 때는 아직 열려 있는 결재 체인 단계
    (`pending`/`waiting`)도 함께 닫는다 — 안 닫으면 승인권자가 뒤늦게
    그 결재를 승인했을 때 `resolve_assignment_decision()`이 이미
    취소된 배정을 다시 `confirmed`로 되돌려버리는 경합이 생긴다."""
    assignment = conn.execute(
        "SELECT * FROM assignments WHERE id = ?", (assignment_id,)
    ).fetchone()
    if assignment is None:
        raise ValueError("assignment_not_found")
    if assignment["status"] not in ("requested", "confirmed"):
        raise ValueError("assignment_not_cancellable")

    conn.execute(
        "UPDATE assignments SET status = 'cancelled' WHERE id = ?", (assignment_id,)
    )
    conn.execute(
        "UPDATE approvals SET status = 'skipped' WHERE subject_type = 'assignment' "
        "AND subject_id = ? AND status IN ('pending', 'waiting')",
        (assignment_id,),
    )
    _record_history(
        conn, assignment_id, assignment["status"], "cancelled", actor_id, reason=reason
    )
    result = {"assignment_id": assignment_id, "status": "cancelled"}
    audit.record(
        conn,
        actor_id,
        "assignment_cancelled",
        "assignment",
        assignment_id,
        before={"status": assignment["status"]},
        after=result,
    )
    conn.commit()
    return result


def update_team_leader(
    conn: sqlite3.Connection, actor_id: int, assignment_id: int, new_leader_id: int
) -> None:
    """사용자 결정(2026-10-06, "팀 리더는 배정 요청자가 기본값, 변경
    가능") — 팀 배정의 `team_leader_id`를 바꾼다. **`status='requested'`
    일 때만 허용한다**(`confirmed` 이후로는 이미 그 리더 기준으로 결재
    체인이 만들어져 있어, 바꾸면 "누가 승인해야 하는지"와 실제 결재
    체인이 어긋난다 — 재배정하려면 새로 배정 요청을 하는 게 더 정직한
    경로다)."""
    assignment = conn.execute(
        "SELECT * FROM assignments WHERE id = ?", (assignment_id,)
    ).fetchone()
    if assignment is None:
        raise ValueError("assignment_not_found")
    if assignment["resource_type"] != "team":
        raise ValueError("not_a_team_assignment")
    if assignment["status"] != "requested":
        raise ValueError("team_leader_only_changeable_while_requested")
    new_leader = conn.execute(
        "SELECT id FROM users WHERE id = ?", (new_leader_id,)
    ).fetchone()
    if new_leader is None:
        raise ValueError("user_not_found")
    conn.execute(
        "UPDATE assignments SET team_leader_id = ? WHERE id = ?",
        (new_leader_id, assignment_id),
    )
    audit.record(
        conn,
        actor_id,
        "team_leader_changed",
        "assignment",
        assignment_id,
        before={"team_leader_id": assignment["team_leader_id"]},
        after={"team_leader_id": new_leader_id},
    )
    conn.commit()
