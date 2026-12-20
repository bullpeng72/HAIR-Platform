"""통합 인박스 — "내게 필요한 조치"를 한 화면에(사용자 요청, 2026-09-28,
Phase 5 — "결재 대기·내 업무
응답 대기·낮은 Gate 점수 경고를 한 곳에"). 이미 Phase 1-4가 만든 데이터
(`agent_execution_jobs`, `agent_evaluations`, `approvals`)를 그대로
조회해 조합할 뿐, 새 상태를 만들지 않는다.

**4종 항목**:
- `approval_pending` — `approvals.list_inbox()` 그대로(Admin/매니저 전용,
  자기승인 방지 포함).
- `execution_failed` — 내 "내 업무" task 중 가장 최근 Agent 실행이
  실패로 끝난 것(`agent_execution_jobs`/친절한 에러
  메시지를 그대로 재사용).
- `low_gate_score` — 내 "내 업무" task 안에서 아직 `pending_review`인
  deliverable 중 Gate A-G 하나라도 `passed: false`인 것(`agent_evaluations`를
  그대로 재사용). 이미 승인/반려된 건 "조치가 끝난
  일"이라 제외한다.
- `completed`(사용자 요청, 2026-11-12, "업무를 요청하고... 진행과정과
  결과물 확인이 어려워") — 결재가 필요 없는 성공 완료는 지금까지
  인박스 어디에도 안 뜨고 조용히 묻혔다(승인 대기함은 결재권자에게만,
  요청한 사람 본인은 알 길이 없었음). `deliverables.task_completion_
  summary()`가 이미 내려주는 `has_final_result`/`latest_deliverable_at`
  을 그대로 재사용한다(새 쿼리 없음) — `execution_failed`/`low_gate_
  score`와 달리 "승인됨" 상태는 번복될 일이 없어 시간 조건 없이
  두면 한 번 끝난 업무가 영원히 인박스에 남는다. 그래서 유일하게 이
  항목만 최근 24시간 이내로 좁힌다(완전한 "읽음" 추적 기능이 없는
  현재 구조에서 가장 단순하게 "새로 끝난 것"을 흉내내는 방법).

**정직한 한계**: `approvals` 테이블엔 `created_at`이 없어(설계 당시
부터) 4종을 하나의 타임스탬프로 완전히 통합 정렬할 수 없다 — 타입별로
묶어서 반환하고(결재 → 실행 실패 → 낮은 Gate → 완료 순), 각 타입 내부는
최신순으로 정렬한다. 완전한 시간순 통합이 필요해지면 `approvals`에
`created_at` 컬럼을 추가하는 마이그레이션이 먼저 필요하다."""

from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime, timedelta

from hair_platform import deliverable_execution
from hair_platform import agent_evaluation, brief_flow, deliverables, work_titles
from hair_platform import approvals as approvals_mod

_COMPLETED_WINDOW_HOURS = 24
# 새로 맡은 일·기한(2026-11-28, 신입·일반 사용자 관점) — 일이 내게 배정돼도, 기한이 다가와도 인박스에 아무것도 안 떠
# 홈을 열어 봐야만 알았다. 사람 당사자(내가 할 일)만 — 내가 Agent에게 맡긴 일은 기한 알림 대상이 아니다.
_ASSIGNED_WINDOW_HOURS = 72
_DUE_SOON_DAYS = 1


def _human_step_brief(conn: sqlite3.Connection, run_id: int) -> dict | None:
    """결재가 아니라 사람 작업 단계에서 멈춘 실행이면 — 누가 무슨 단계를 하는지(2026-11-29, `human_steps`)."""
    from hair_platform import human_steps

    t = human_steps.pending_task(conn, run_id)
    if t is None:
        return None
    who = conn.execute("SELECT username FROM users WHERE id = ?", (t["assignee_user_id"],)).fetchone()
    stage = conn.execute("SELECT name FROM pipeline_stages WHERE id = ?", (t["stage_id"],)).fetchone()
    return {"assignee": who[0] if who else None, "stage_name": stage[0] if stage else None, "due_at": t["due_at"]}


def _requested_work(conn: sqlite3.Connection, user_id: int, known: set[int]) -> list[dict]:
    """내가 요청했지만 내가 맡지도 실행하지도 않은 할 일(2026-12-10) — 매니저가 대신 실행하면 요청한 사람은 끝나도 몰랐다."""
    rows = conn.execute("SELECT t.id, t.role_name, t.brief_id, b.raw_text FROM tasks t JOIN briefs b ON b.id = t.brief_id WHERE b.submitted_by = ? "
                        "AND b.status NOT IN ('withdrawn', 'declined', 'done') ORDER BY t.id DESC LIMIT 50", (user_id,)).fetchall()
    return [{"task_id": r["id"], "role_name": r["role_name"], "brief_id": r["brief_id"], "my_relationship": "brief_requester",
             "brief_title": work_titles.short(r["raw_text"]),  # 실패 카드에도 무슨 일인지(2026-12-18)
             **deliverables.task_completion_summary(conn, r["id"])} for r in rows if r["id"] not in known]


def _run_failure_reason(conn: sqlite3.Connection, run: sqlite3.Row) -> str:
    """파이프라인이 왜 멈췄는지 한 줄(2026-12-18, UX 개선 P1-5) — 실패 카드가 "실행 실패 · 7단계"만 보여 줘 업무를 열어 봐야 알았다.
    실패 사유를 따로 저장하지 않으므로 남아 있는 상태(중단 표시·마지막 단계 판정·진행 문구)로 짐작한다."""
    seq = run["current_stage_seq"]
    if run["interrupted_at"]:
        return "서버가 다시 시작되며 중단됐습니다 — 이어서 실행하면 끝난 단계는 건너뜁니다."
    last = conn.execute("SELECT status FROM pipeline_run_stages WHERE pipeline_run_id = ? ORDER BY id DESC LIMIT 1", (run["id"],)).fetchone()
    if last is not None and last["status"] == "escalated":
        return f"{seq}단계 결과가 품질 기준을 여러 번 넘지 못했습니다."
    progress = run["progress"] if "progress" in run.keys() else None
    return f"{seq}단계" + (f"({progress}) 중에" if progress else "에서") + " 멈췄습니다 — 이어서 실행하면 그 단계부터 다시 합니다."


def _confirmable(conn: sqlite3.Connection, brief_id: int | None, user_id: int) -> int | None:
    """내가 낸 업무 요청이고 결과가 다 나왔으면 그 번호 — "확인했습니다" 단추를 보인다."""
    if brief_id is None or conn.execute("SELECT 1 FROM briefs WHERE id = ? AND submitted_by = ?", (brief_id, user_id)).fetchone() is None:
        return None
    return brief_id if brief_flow.progress(conn, brief_id) == "confirm" else None


def _requester_notices(conn: sqlite3.Connection, user_id: int) -> list[dict]:
    """내 요청이 돌아온 것(2026-12-10, 최근 7일) — 업무 요청을 돌려보냄·결재 반려·맡은 사람이 돌려줌."""
    out: list[dict] = []
    for r in conn.execute("SELECT b.id, b.raw_text, b.status_note, l.created_at FROM briefs b JOIN audit_log l ON l.action = 'brief_declined' "
                          "AND l.subject_type = 'briefs' AND l.subject_id = b.id WHERE b.submitted_by = ? AND b.status = 'declined' "
                          "AND l.created_at >= datetime('now', '-7 days') ORDER BY l.id DESC LIMIT 20", (user_id,)):
        out.append({"type": "returned", "kind": "brief", "id": f"b{r['id']}", "title": r["raw_text"][:80], "reason": r["status_note"],
                    "at": r["created_at"]})
    for r in conn.execute("SELECT a.id, a.subject_type, a.subject_id, l.after_value, l.created_at FROM approvals a JOIN audit_log l "
                          "ON l.action = 'approval_rejected' AND l.subject_type = 'approval' AND l.subject_id = a.id "
                          "WHERE a.requested_by = ? AND a.status = 'rejected' AND a.subject_type != 'knowledge_submission' "
                          "AND l.created_at >= datetime('now', '-7 days') ORDER BY l.id DESC LIMIT 20", (user_id,)):
        info = approvals_mod.describe_subject(conn, r["subject_type"], r["subject_id"])
        try:
            reason = json.loads(r["after_value"] or "{}").get("reason")
        except ValueError:
            reason = None
        out.append({"type": "returned", "kind": "approval", "id": f"a{r['id']}", "task_id": info.get("task_id"), "reason": reason,
                    "title": " — ".join(x for x in (info.get("brief_title"), info.get("subject_label")) if x), "at": r["created_at"]})
    for r in conn.execute("SELECT h.id, h.reason, h.changed_at, a.task_id, hp.name, t.role_name FROM assignment_history h "
                          "JOIN assignments a ON a.id = h.assignment_id JOIN human_pool hp ON hp.id = a.resource_id JOIN tasks t ON t.id = a.task_id "
                          "WHERE a.requested_by = ? AND a.resource_type = 'human' AND h.to_status = 'cancelled' AND h.reason LIKE 'declined: %' "
                          "AND h.changed_at >= datetime('now', '-7 days') ORDER BY h.id DESC LIMIT 20", (user_id,)):
        out.append({"type": "returned", "kind": "assignment", "id": f"h{r['id']}", "task_id": r["task_id"],
                    "title": f"{r['name']} — {r['role_name']}", "reason": r["reason"][len("declined: "):], "at": r["changed_at"]})
    return out


def _collect(conn: sqlite3.Connection, user_id: int, role: str) -> list[dict]:
    """`GET /api/inbox` — 로그인한 사용자 기준으로 조치가 필요한 항목을
    모아 반환한다. Admin/매니저는 결재 대기함도 함께 보고, 그 외 role은
    자신이 참가자인 "내 업무" 기반 항목만 본다(둘 다 해당하는 계정은
    둘 다 나온다)."""
    items: list[dict] = []

    for a in approvals_mod.list_inbox(conn, user_id, role):
        items.append(
            {
                "type": "approval_pending",
                "approval_id": a["id"],
                "subject_type": a["subject_type"],
                "subject_id": a["subject_id"],
                # 사용자 보고(2026-10-13, "에이전트 ID만 노출되고 사람이름이나
                # 에이전트명이 표시되지 않는 경우도 있어") — approvals_mod.
                # describe_subject()와 같은 이유로 추가(결재 화면과 동일한
                # 보강을 인박스에도 적용).
                **approvals_mod.describe_subject(
                    conn, a["subject_type"], a["subject_id"]
                ),
            }
        )

    if role in ("admin", "manager"):  # 구성원이 올린 새 업무 요청(2026-12-10) — 예전엔 올려도 아무에게도 알리지 않았다
        items.extend({"type": "brief_new", **b} for b in brief_flow.new_for(conn, user_id))
    if role == "admin":  # 쓰는 중인 에이전트에 도구·MCP를 붙이는 요청(2026-12-11)
        from hair_platform import agent_change_requests

        items.extend({"type": "agent_change_request", "request_id": q["id"], **{k: q[k] for k in ("agent_id", "agent_name", "requester", "summary", "created_at")}}
                     for q in agent_change_requests.pending(conn))
    from hair_platform import personnel_orders  # 인사 발령(2026-12-11)

    items.extend(personnel_orders.inbox_items(conn, user_id))
    from hair_platform import agent_ownership  # 책임자가 없어진 에이전트(2026-12-11)

    items.extend(agent_ownership.inbox_items(conn, role, user_id))
    from hair_platform import inbound  # 메일로 들어온 "사람과 통화" 요청 감지(2.6, 2026-12-16)

    items.extend({"type": "inbound_human_handoff", **h} for h in inbound.handoff_items(conn, user_id))
    # 결과 확인은 요청한 사람의 차례다(2026-12-11) — 예전엔 알림으로만 떠 "지금 할 일 0건"이었다. 고쳐 달라는 요청도.
    confirming = brief_flow.to_confirm(conn, user_id)
    items.extend({"type": "result_confirm", **c} for c in confirming)
    items.extend({"type": "change_requested", **c} for c in brief_flow.to_redo(conn, user_id))
    items.extend(_requester_notices(conn, user_id))

    completed_cutoff = (
        datetime.now(UTC) - timedelta(hours=_COMPLETED_WINDOW_HOURS)
    ).strftime("%Y-%m-%d %H:%M:%S")

    my_work = deliverables.list_my_work(conn, user_id, limit=200)
    assigned_cutoff = (datetime.now(UTC) - timedelta(hours=_ASSIGNED_WINDOW_HOURS)).strftime("%Y-%m-%d %H:%M:%S")
    # 기한은 달력 날짜(사용자가 고른 그 지역 날짜) — UTC 날짜로 비교하면 한국 0~9시엔 "내일 기한"이 이틀 뒤로 보여 빠졌다
    # (2026-11-30 실측). 대시보드·자원 분석처럼 서버 지역 날짜로 비교한다.
    local_today = datetime.now().date()
    due_limit = (local_today + timedelta(days=_DUE_SOON_DAYS)).isoformat()
    today = local_today.isoformat()
    assigned: list[dict] = []
    due: list[dict] = []
    for w in my_work:
        # 승인된 최종 결과가 있으면 끝난 일(2026-11-28 — 상태는 자동으로 '완료'가 되지 않아 끝난 일이 기한 지남으로 남았다)
        if w.get("my_relationship") != "assignee" or w.get("task_status") == "done" or w.get("has_final_result"):
            continue
        if w.get("due_date") and w["due_date"] <= due_limit:
            due.append({"type": "due_soon", "task_id": w["task_id"], "role_name": w["role_name"], "due_date": w["due_date"],
                        "overdue": w["due_date"] < today})
        confirmed = conn.execute(
            "SELECT MAX(changed_at) FROM assignment_history WHERE assignment_id = ? AND to_status = 'confirmed'",
            (w.get("assignment_id"),)).fetchone()[0]
        if confirmed and confirmed > assigned_cutoff:
            assigned.append({"type": "assigned_to_me", "assignment_id": w.get("assignment_id"), "task_id": w["task_id"], "role_name": w["role_name"],
                             "assigned_at": confirmed, "due_date": w.get("due_date")})
    due.sort(key=lambda x: x["due_date"])
    execution_failed: list[dict] = []
    low_gate_score: list[dict] = []
    completed: list[dict] = []
    pipeline_failed: list[dict] = []
    pipeline_done: list[dict] = []
    pipeline_waiting: list[dict] = []
    for w in [*my_work, *_requested_work(conn, user_id, {w["task_id"] for w in my_work})]:
        task_id = w["task_id"]
        requested_only = w.get("my_relationship") == "brief_requester"  # 내가 요청했고 남이 처리하는 일(2026-12-10)
        # 파이프라인 실행 실패·재시작 중단(2026-11-25, P2-15 — P1-6 "이어서 실행"과 함께). 그 업무의 가장 최근 실행만.
        try:
            last_run = conn.execute(
                "SELECT r.id, r.status, r.current_stage_seq, r.finished_at, r.interrupted_at, r.progress, t.name AS template_name "
                "FROM pipeline_runs r JOIN pipeline_templates t ON t.id = r.pipeline_template_id "
                "WHERE r.task_id = ? ORDER BY r.id DESC LIMIT 1",
                (task_id,),
            ).fetchone()
        except sqlite3.OperationalError:  # interrupted_at 열이 생기기 전
            last_run = None
        # 파이프라인 완료·결재 대기(2026-11-28, 개발 신입 관점 Phase D) — 8~34분 걸리는 실행이 끝나거나 사람 결재에서 멈춰도
        # 인박스에 아무것도 뜨지 않았다(실패만 떴다). 완료는 다른 완료처럼 최근 24시간만.
        if last_run is not None and last_run["status"] == "completed" and (last_run["finished_at"] or "") > completed_cutoff:
            pipeline_done.append({"type": "pipeline_completed", "task_id": task_id, "role_name": w["role_name"],
                                  "run_id": last_run["id"], "template_name": last_run["template_name"],
                                  "completed_at": last_run["finished_at"],
                                  "confirm_brief_id": _confirmable(conn, w.get("brief_id"), user_id)})
        if last_run is not None and last_run["status"] == "paused_for_approval":
            waiting = conn.execute(
                "SELECT u.username FROM pipeline_run_stages s JOIN approvals a ON a.subject_type = 'pipeline_run_stage' "
                "AND a.subject_id = s.id AND a.status = 'pending' LEFT JOIN users u ON u.id = a.approver_id "
                "WHERE s.pipeline_run_id = ? ORDER BY a.id DESC LIMIT 1", (last_run["id"],)).fetchone()
            from hair_platform import stage_checks

            asked = stage_checks.pending_questions(conn, last_run["id"])
            if asked:  # 1단계에서 AI가 물은 것(2026-12-10) — 답을 아는 사람은 결재자보다 요청한 사람이다
                items.append({"type": "answer_needed", "task_id": task_id, "role_name": w["role_name"], "run_id": last_run["id"],
                              "template_name": last_run["template_name"], **asked})
            pipeline_waiting.append({"type": "pipeline_waiting", "task_id": task_id, "role_name": w["role_name"],
                                     "run_id": last_run["id"], "template_name": last_run["template_name"],
                                     "stage_seq": last_run["current_stage_seq"],
                                     "approver": (waiting["username"] if waiting and waiting["username"] else None),
                                     "human_step": _human_step_brief(conn, last_run["id"])})
        if last_run is not None and last_run["status"] == "failed":
            pipeline_failed.append(
                {
                    "type": "pipeline_failed",
                    "task_id": task_id,
                    "role_name": w["role_name"],
                    "brief_title": w.get("brief_title"),
                    "reason": _run_failure_reason(conn, last_run),  # 왜 멈췄나 한 줄(2026-12-18, UX 개선 P1-5)
                    "run_id": last_run["id"],
                    "template_name": last_run["template_name"],
                    "stage_seq": last_run["current_stage_seq"],
                    "interrupted": bool(last_run["interrupted_at"]),
                    "failed_at": last_run["finished_at"],
                }
            )
        jobs = [] if requested_only else deliverable_execution.list_execution_jobs(conn, task_id)
        if jobs and jobs[0]["status"] == "failed":
            execution_failed.append(
                {
                    "type": "execution_failed",
                    "task_id": task_id,
                    "role_name": w["role_name"],
                    "job_id": jobs[0]["id"],
                    "error": jobs[0]["error"],
                }
            )
        for d in [] if requested_only else deliverables.list_deliverables(conn, task_id):
            if (
                d["status"] == "pending_review"
                and d["evaluation"] is not None
                and agent_evaluation.has_failing_gate(d["evaluation"]["gate_scores"])
            ):
                low_gate_score.append(
                    {
                        "type": "low_gate_score",
                        "task_id": task_id,
                        "role_name": w["role_name"],
                        "deliverable_id": d["id"],
                    }
                )
        # 사용자 요청(2026-11-12) — 결재가 필요 없는 성공 완료를 요청한
        # 사람 본인도 알 수 있게 한다. `has_final_result`/`latest_
        # deliverable_at`은 `list_my_work()`가 `task_completion_summary()`
        # 로 이미 계산해 내려준 값이라 추가 쿼리가 없다. 24시간이 지난
        # 완료는 "새로 끝난 것"이 아니라고 보고 뺀다(위 모듈 docstring
        # 참고 — 번복될 일이 없는 상태라 시간 조건 없이는 영원히 남는다).
        if (
            w["has_final_result"]
            and w["latest_deliverable_at"]
            and w["latest_deliverable_at"] > completed_cutoff
        ):
            completed.append(
                {
                    "type": "completed",
                    "task_id": task_id,
                    "role_name": w["role_name"],
                    "completed_at": w["latest_deliverable_at"],
                    "confirm_brief_id": _confirmable(conn, w.get("brief_id"), user_id),
                }
            )

    # list_my_work()가 이미 최근 배정순(id DESC)으로 주므로 그 순서를
    # 그대로 따른다 — 뒤집지 않는다(실측으로 발견한 버그: 처음엔
    # reversed()를 잘못 넣어 오래된 task가 먼저 나왔었다).
    items.extend(due)  # 기한 지남·임박이 결재 다음으로 급하다
    items.extend(assigned)
    items.extend(execution_failed)
    items.extend(pipeline_failed)
    items.extend(pipeline_waiting)
    items.extend(low_gate_score)
    # 같은 일을 두 번 알리지 않는다(2026-12-11) — 확인할 차례인 것은 위 "결과 확인"이 대신한다
    items.extend(x for x in pipeline_done if x["confirm_brief_id"] is None)
    items.extend(x for x in completed if x["confirm_brief_id"] is None)
    # 내가 책임자인 프로세스(2026-11-29, AI Native 프로세스 혁신 Phase A — `process_owners`)
    from hair_platform import process_owners

    items.extend(process_owners.inbox_items(conn, user_id))
    # 비교 실행 판정·주간 요약·업무 안내서 바뀜(2026-11-29 — `process_notices`)
    from hair_platform import process_notices

    items.extend(process_notices.inbox_items(conn, user_id))
    # 기한 안에 못 끝날 수 있는 실행(2026-11-30 — `run_deadline`)
    from hair_platform import run_deadline

    items.extend(run_deadline.inbox_items(conn, user_id))
    # 아직 답하지 않은 끝난 실행(2026-11-30 — `run_outcomes`) — 쓸 만했나 답이 모여야 프로세스를 고칠 수 있다
    from hair_platform import run_outcomes

    items.extend(run_outcomes.pending_item(conn, user_id))
    # 바꾼 뒤 나빠진 에이전트(2026-12-01, AI Native Phase M — `agent_changes`)
    from hair_platform import agent_changes

    items.extend(agent_changes.inbox_items(conn, user_id, role))
    # 품질이 흔들린 정기 실행(2026-12-09, 평가 개선 H9 — `schedule_quality`)
    from hair_platform import schedule_quality

    items.extend(schedule_quality.inbox_items(conn, user_id, role))
    # 함께 쓰자고 요청한 내 도우미(2026-12-01, AI Native Phase N — `helpers`) — admin만
    from hair_platform import helpers

    items.extend(helpers.inbox_items(conn, role))
    # 검토할 때가 된 지식 문서(2026-12-01, AI Native Phase O — `knowledge_freshness`)
    from hair_platform import knowledge_freshness

    items.extend(knowledge_freshness.inbox_items(conn, user_id, role))
    # 끝난 결과를 지식 후보로(2026-12-01, AI Native Phase P — `knowledge_candidates`)
    from hair_platform import knowledge_candidates

    items.extend(knowledge_candidates.inbox_items(conn, user_id, role))
    from hair_platform import value_hypothesis  # 처음 쓴 파이프라인의 빈 가치 카드(VAL-01, 2026-12-19)

    items.extend(value_hypothesis.inbox_items(conn, user_id, role))
    # 자동화된 결정에 대한 거부·설명 요구(2026-12-17, PPL-05 — `automated_decisions`)
    from hair_platform import automated_decisions

    items.extend(automated_decisions.inbox_items(conn, user_id, role))
    # 내가 맡은 사람 작업 단계(2026-11-29, AI Native 프로세스 혁신 Phase B — `human_steps`) — 가장 먼저 보이게 앞에 둔다
    from hair_platform import human_steps

    return human_steps.for_user(conn, user_id, role) + items


# ================================================================== 구역·순서·확인(2026-11-30, 사용성 Phase B)
# 인박스가 25가지 카드를 한 줄로 늘어놓아 "지금 내가 할 일"이 알림·요약에 묻혔다. 항목마다 구역(할 일·기다리는 중·알림)과
# 순서를 붙이고, 알림성 카드는 "확인"으로 숨긴다 — 숨김은 항목 키(브라우저·메일 알림과 같은 기준)로 남겨, 상태가 바뀌면
# (예: 실행이 다시 실패, 기한 지남) 키가 바뀌어 다시 뜬다. 숨긴 항목은 개인 메일 알림에도 가지 않는다(같은 `get_inbox`).
SECTIONS = ("act", "wait", "info")
_ORDER = {
    "inbound_human_handoff": ("act", -1), "human_step_escalated": ("act", 0), "human_step": ("act", 1), "answer_needed": ("act", 1.5), "approval_pending": ("act", 2),
    "brief_new": ("act", 2.5), "result_confirm": ("act", 1.8), "change_requested": ("act", 1.9), "returned": ("act", 2.7), "experiment_ready": ("act", 3),
    "run_deadline_risk": ("act", 4), "due_soon": ("act", 7),
    # 실패는 결과 확인보다 먼저(2026-12-18, UX 개선 P1-5 — 실패 카드가 확인 카드 여덟 장 뒤에 묻혀 홈의 "지금 내가 할 일" 다섯 칸에 들지 못했다)
    "pipeline_failed": ("act", 1.6), "execution_failed": ("act", 1.65),
    "assigned_to_me": ("act", 8), "low_gate_score": ("act", 9), "agent_change_worse": ("act", 10), "helper_share_request": ("act", 11), "agent_change_request": ("act", 2.9), "personnel_confirm": ("act", 2.91), "personnel_failed": ("act", 2.92), "head_without_role": ("act", 2.93), "retired_account": ("act", 2.94), "agent_without_owner": ("act", 2.95), "agent_owner_unassigned": ("act", 2.96), "agent_security_unchecked": ("act", 2.97), "agent_halt_reason_needed": ("act", 10.035), "knowledge_review_due": ("act", 12), "knowledge_candidates": ("act", 13),
    "agent_requalification_failed": ("act", 10.1), "agent_retirement_review": ("act", 10.2), "knowledge_tier_promotion_due": ("act", 12.5),
    "agent_level_pending_confirm": ("act", 10.3), "agent_cross_check_overdue": ("act", 10.4),
    "agent_level_pending_second_sign": ("act", 10.31), "agent_security_downgraded": ("act", 10.05), "agent_probation_error": ("act", 10.15),
    "value_card_empty": ("info", 33.5), "agent_level_lowered_by_other": ("info", 10.07),
    "agent_halted_handover": ("act", 10.06), "incident_step_due": ("act", 10.04),
    "incident_postmortem_missing": ("act", 10.5), "decision_objection": ("act", 10.03),
    "pipeline_waiting": ("wait", 20),
    "feedback_pending": ("info", 30), "pipeline_completed": ("info", 31), "completed": ("info", 32),
    "process_attention": ("info", 33), "process_weekly": ("info", 34), "guide_changed": ("info", 35),
}
# 에이전트 관련 카드의 묶음(2026-12-19, 부합도 개선 2-4) — 14종이 흩어져 있어 화면이 세 묶음으로 모으고, 같은 에이전트 것은 카드 하나로
# 합친다. 항목 자체(종류·키·순서)는 그대로라 메일·브라우저 알림은 달라지지 않는다.
AGENT_GROUPS = {
    "agent_level_pending_confirm": "sign", "agent_level_pending_second_sign": "sign", "agent_change_request": "sign",
    "agent_security_downgraded": "stopped", "agent_halted_handover": "stopped", "incident_step_due": "stopped",
    "agent_halt_reason_needed": "stopped", "agent_requalification_failed": "stopped", "agent_cross_check_overdue": "stopped",
    "agent_level_lowered_by_other": "watch",
    "incident_postmortem_missing": "stopped",
    "agent_change_worse": "watch", "agent_probation_error": "watch", "agent_retirement_review": "watch", "agent_without_owner": "watch", "agent_owner_unassigned": "watch",
    "agent_security_unchecked": "watch",
}
# "확인"으로 숨길 수 있는 것 — 결재·사람 작업·판정처럼 해야 할 일은 숨기지 않는다(주간 요약·안내서 바뀜은 원래 확인 버튼이 있다)
DISMISSABLE = {"returned", "pipeline_completed", "completed", "process_attention", "low_gate_score", "run_deadline_risk", "pipeline_waiting",
               "feedback_pending", "value_card_empty", "agent_level_lowered_by_other"}
_DISMISS_SCHEMA = """
CREATE TABLE IF NOT EXISTS inbox_dismissals (
    user_id INTEGER NOT NULL REFERENCES users(id),
    item_key TEXT NOT NULL,
    dismissed_at TEXT NOT NULL DEFAULT (datetime('now')),
    PRIMARY KEY (user_id, item_key)
);
"""


def ensure_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(_DISMISS_SCHEMA)


def dismiss(conn: sqlite3.Connection, user_id: int, key: str) -> None:
    conn.execute("INSERT OR IGNORE INTO inbox_dismissals (user_id, item_key) VALUES (?, ?)", (user_id, key[:300]))
    conn.commit()


def get_inbox(conn: sqlite3.Connection, user_id: int, role: str) -> list[dict]:

    items = _collect(conn, user_id, role)
    try:
        hidden = {r[0] for r in conn.execute("SELECT item_key FROM inbox_dismissals WHERE user_id = ?", (user_id,))}
    except sqlite3.OperationalError:
        hidden = set()
    out = []
    for i in items:
        key = item_key(i)
        t = i.get("type", "")
        if t in DISMISSABLE and key in hidden:
            continue
        section, rank = _ORDER.get(t, ("info", 50))
        late = bool(i.get("overdue"))
        if late and t in ("agent_level_pending_confirm", "agent_level_pending_second_sign"):
            rank = 2.4  # 서명 기한(3영업일)을 넘긴 요청은 결재 대기 바로 뒤로 올린다(ACC-03, 2026-12-19)
        out.append({**i, "key": key, "section": section, "priority": rank - (0.5 if late else 0), "dismissable": t in DISMISSABLE,
                    **({"agent_group": AGENT_GROUPS[t]} if t in AGENT_GROUPS else {})})
    out.sort(key=lambda x: (SECTIONS.index(x["section"]), x["priority"]))  # 같은 순위 안에서는 원래 순서(안정 정렬)
    return out


# 알림 키 — `personal_notify`에서 옮겨 왔다(2026-12-02, 계층 정리 #4 2단계 — 서로 부르던 두 모듈의 순환 제거).
def item_key(i: dict) -> str:
    """인박스 항목의 알림 키 — 브라우저 알림(`02-conversations.js`)과 같은 기준."""
    t = i.get("type", "")
    if t == "human_step":
        return f"{t}:{i.get('human_step_id')}:{'late' if i.get('overdue') else ''}"
    if t == "human_step_escalated":
        return f"{t}:{i.get('human_step_id')}:{i.get('escalated_at') or ''}"
    if t == "approval_pending":
        return f"{t}:{i.get('approval_id')}"
    if t in ("pipeline_completed", "pipeline_failed", "pipeline_waiting"):
        return f"{t}:{i.get('run_id')}:{i.get('stage_seq') or ''}"
    if t in ("assigned_to_me", "due_soon"):
        return f"{t}:{i.get('task_id')}:{i.get('due_date') or ''}:{'late' if i.get('overdue') else ''}"
    if t == "experiment_ready":
        return f"{t}:{i.get('experiment_id')}:{i.get('verdict_state')}"
    if t == "run_deadline_risk":
        return f"{t}:{i.get('run_id')}:{'over' if i.get('overdue') else 'risk'}"
    if t == "low_gate_score":  # 인박스 "확인"으로 숨기는 키이기도 하다(2026-11-30) — 결과물마다
        return f"{t}:{i.get('task_id')}:{i.get('deliverable_id')}"
    if t == "completed":
        return f"{t}:{i.get('task_id')}:{i.get('completed_at')}"
    if t == "agent_change_worse":
        return f"{t}:{i.get('change_id')}"
    if t == "agent_requalification_failed":
        return f"{t}:{i.get('agent_id')}:{i.get('at')}"
    if t == "agent_retirement_review":
        return f"{t}:{i.get('agent_id')}"
    if t in ("agent_level_pending_confirm", "agent_level_pending_second_sign"):
        return f"{t}:{i.get('agent_id')}:{i.get('level')}" + (":self" if i.get("self_recheck") else "") + (":late" if i.get("overdue") else "")
    if t == "agent_probation_error":
        return f"{t}:{i.get('agent_id')}:" + ",".join(str(e["deliverable_id"]) for e in i.get("errors") or [])
    if t == "incident_step_due":
        return f"{t}:{i.get('halt_audit_id')}:{i.get('step')}"
    if t == "decision_objection":
        return f"{t}:{i.get('objection_id')}"
    if t == "agent_halted_handover":
        return f"{t}:{i.get('agent_id')}"
    if t == "agent_security_downgraded":
        return f"{t}:{i.get('agent_id')}:{i.get('created_at')}"
    if t == "inbound_human_handoff":
        return f"{t}:{i.get('task_id')}"
    if t == "agent_cross_check_overdue":
        return f"{t}:{i.get('audit_id')}"
    if t == "incident_postmortem_missing":
        return f"{t}:{i.get('halt_audit_id')}"
    if t == "knowledge_tier_promotion_due":
        return f"{t}:" + ",".join(str(d.get("document_id")) for d in i.get("documents") or [])
    if t in ("personnel_confirm", "personnel_failed"):
        return f"{t}:{i.get('order_id')}"
    if t == "result_confirm":
        return f"{t}:{i.get('brief_id')}:{i.get('run_id') or ''}"
    if t == "change_requested":
        return f"{t}:{i.get('task_id')}:{i.get('reason') or ''}"[:200]
    if t == "agent_halt_reason_needed":
        return f"{t}:{i.get('halt_audit_id')}"
    if t == "agent_level_lowered_by_other":
        return f"{t}:{i.get('agent_id')}:{i.get('at')}"
    if t in ("agent_without_owner", "agent_owner_unassigned", "agent_security_unchecked"):
        return f"{t}:" + ",".join(str(x) for x in i.get("ids") or [])
    if t in ("head_without_role", "retired_account"):
        return f"{t}:{i.get('target_user_id')}"
    if t == "agent_change_request":
        return f"{t}:{i.get('request_id')}"
    if t == "brief_new":
        return f"{t}:{i.get('brief_id')}"
    if t == "answer_needed":
        return f"{t}:{i.get('approval_id')}"
    if t == "returned":
        return f"{t}:{i.get('id')}"
    if t == "helper_share_request":
        return f"{t}:{i.get('helper_id')}"
    if t == "value_card_empty":
        return f"{t}:{i.get('template_id')}"
    if t == "knowledge_candidates":
        return f"{t}:" + ",".join(str(c.get("id")) for c in i.get("candidates") or [])
    if t == "knowledge_review_due":  # 묶음이 바뀌면(새로 기한이 지난 문서) 다시
        return f"{t}:" + ",".join(str(d.get("document_id")) for d in i.get("documents") or [])
    if t == "feedback_pending":  # 기다리는 실행 묶음이 바뀌면 다시
        return f"{t}:" + ",".join(str(r.get("run_id")) for r in i.get("runs") or [])
    if t == "process_weekly":
        return f"{t}:{i.get('week')}"
    if t == "guide_changed":
        return f"{t}:{i.get('template_id')}:{i.get('changed_at')}"
    if t == "process_attention":
        return f"{t}:{i.get('template_id')}:{len(i.get('signals') or [])}:{i.get('lesson_candidates')}:{i.get('review_due')}"
    return f"{t}:{i.get('task_id') or i.get('id') or ''}"
