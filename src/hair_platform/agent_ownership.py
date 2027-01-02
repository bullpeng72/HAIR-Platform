"""에이전트의 책임자·소속 부서·자율 등급(2026-12-11).

에이전트에게는 직급·상사·결재권이 없다. 대신 그 에이전트가 한 일에 책임지는 **사람**(책임자)과 비용·관리를 맡는 **소속 부서**(비우면 전사
공용)를 둔다. 책임자를 정하지 않은 에이전트(기본 에이전트)는 '검토 후 사용'까지만 쓴다(ACC-02, 2026-12-19) — 관리자 인박스가 한 번에
정하게 한다(`assign_owner_to_unowned`).

자율 등급 — 바깥에 쓰거나 실행하는 도구(메일 보내기·파일 쓰기 등)를 어디까지 혼자 쓰나. `tool_requests.guard`가 실행 직전에 본다.
- draft(초안만): 쓰지 못한다. 글로 제안만 한다.
- shadow(관찰만, 2026-12-16, 백서 Ch07 "섀도→카나리") — draft처럼 쓰지 못하는 것은 같지만, 결과물 자체가 결재선에
  올라가지 않는다(`approvals.create_approval_chain`이 "deliverable"이고 작성자가 shadow면 결재를 만들지 않고
  `deliverables.is_shadow`만 켠다 — 실행 이력·채점은 남지만 아무도 승인/반려하지 않는다). 신규·많이 바뀐 에이전트를
  **실제 업무에 투입하되 그 결과로 아무것도 바뀌지 않는** 상태로 두고 사람이 비교해 보는 단계 — draft와 review 사이에
  둔다(등급을 올려 최종적으로 "카나리" 격인 review·auto로 보낸다).
- review(검토 후 사용): 쓸 때마다 사람이 확인한다. 새로 만든 에이전트의 기본값.
- auto(자동 실행): 도구마다 정한 설정대로. 다만 고위험 에이전트·고위험 도구·검토하지 않은 외부 도구의 쓰기는 이 등급이어도
  사람이 확인한다(EVD-05, 2026-12-19 — `tool_requests.needs_person`).

올리는 것은 관리자만 하고(책임자 본인이 관리자여도 다른 관리자가 확인 — ACC-03, 2026-12-17), 성적이 모자라면 이유를 적어야 한다(단, shadow는 평가 이력이 없는 게 당연한 전제라 증거
확인 없이 올릴 수 있다 — `auto`만 증거를 본다). 내리는 것은 매니저·책임자도 할 수 있다(안전한 쪽).

긴급정지(halt, 2026-12-15) — 자율 등급과는 다른 축이다. `agent_pool.status`가 'halted'면 등급과 무관하게 모든 실행
경로가 막힌다(`agent_runtime.execute_agent`). 사고가 의심되는 즉시 멈추는 비타협 안전장치라 멈추기는 등급 내리기와
구성원 누구나 할 수 있고(열람자 제외, 2026-12-19 ACC-04), 풀기(다시 '활성'으로)는 등급 올리기와 같이 관리자만 한다.

생애주기 전체(section 7, 2026-12-16, 백서 Ch09) — 발굴부터 퇴역까지 여섯 단계가 이미 구현된 조각들로 다 있다.
새 상태값이나 새 시스템을 만들지 않고, 그 조각들이 어느 단계에 해당하는지만 여기 한 곳에 모아 둔다:

1. 발굴/소싱 — `agent_pool`에 행을 만든다(`status='pending_onboarding'`). 이 시점엔 아직 `autonomy`가 뭐든 의미
   없다(실행 경로에 오르지 않았으므로).
2. 사전검증 — 반복 벤치마크(`agent_tests.list_cases`/`latest`) + 보안 레드팀(`agent_tests.security_status`,
   `STANDARD_SECURITY_CASES`) + 섀도 관찰(`autonomy='shadow'`로 실제 투입, 결재 없이 비교만). 온보딩 화면이 이
   체크리스트를 한 자리에서 보여 준다(`routes_agents.list_agent_pool`의 `latest_test`+`security_status`, 3.1).
3. 승인 게이트 — `onboard_agent`(admin 전용)가 `status`를 'active'로 바꾼다. 이게 "포트폴리오 오너 서명"이다.
   책임자가 없거나 표준 보안 시나리오를 통과하지 않았으면 승인하지 않는다(ACC-02·SEC-01, 2026-12-17 — 보안 점검을
   다른 방식으로 했다면 그 내용을 이유로 적어 승인할 수 있고, 기록에 남는다).
4. 운영 — Gate A~G 상시 채점(`agent_evaluation`) + 분기 재인증(`evidence()`/`run_requalification`, 2.4) + 드리프트
   추적(`agent_changes.window_summary`).
5. 퇴역 심사 — 재작업률 임계로 후보를 뽑는다(`agent_changes.retirement_candidates`, 2.5) → 사람이 보고 퇴역시키면
   `deprecate_agent`로 `status='deprecated'`.
6. 긴급정지 — 위 단계 어디서든 사고가 의심되면 즉시 `halt()`로 끼어든다(퇴역을 기다리지 않는다). 발동했으면 3.2(이중
   확인)·3.5(포스트모템)가 뒤따른다.

즉 `agent_pool.status`(pending_onboarding → active → halted/deprecated)가 1·3·5·6단계를, `autonomy`
(draft→shadow→review→auto)가 2·4단계를 표현한다 — 두 축이 합쳐져 하나의 생애주기가 된다."""

from __future__ import annotations

import json
import sqlite3

from hair_platform import audit

LEVELS = {"draft": "초안만", "shadow": "관찰만(섀도)", "review": "검토 후 사용", "auto": "자동 실행"}
_RANK = {k: i for i, k in enumerate(LEVELS)}
MIN_RESULTS, MIN_PASS_RATE, MIN_DECIDED, MIN_APPROVAL_RATE = 10, 0.8, 5, 0.8


def _agent(conn: sqlite3.Connection, agent_id: int) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM agent_pool WHERE id = ?", (agent_id,)).fetchone()
    if row is None:
        raise LookupError("에이전트를 찾을 수 없습니다")
    return row


def can_own(conn: sqlite3.Connection, user_id: int | None) -> bool:
    return conn.execute("SELECT 1 FROM users WHERE id = ? AND is_active = 1 AND role != 'viewer'", (user_id,)).fetchone() is not None


def new_agent(conn: sqlite3.Connection, agent_id: int, owner_user_id: int) -> None:
    """새로 만든 에이전트 — 만든 사람이 책임자, 등급은 '검토 후 사용'. 커밋하지 않는다."""
    conn.execute("UPDATE agent_pool SET owner_user_id = ?, autonomy = 'review' WHERE id = ?", (owner_user_id, agent_id))


def set_ownership(conn: sqlite3.Connection, actor_id: int, agent_id: int, owner_user_id: int | None, org_unit_id: int | None) -> dict:
    a = _agent(conn, agent_id)
    if owner_user_id is not None and owner_user_id != a["owner_user_id"] and not can_own(conn, owner_user_id):
        raise ValueError("책임자는 쓰는 중인 계정이어야 합니다(열람자는 안 됩니다)")
    if org_unit_id is not None and conn.execute("SELECT 1 FROM org_units WHERE id = ? AND is_active = 1", (org_unit_id,)).fetchone() is None:
        raise ValueError("부서를 찾을 수 없습니다")
    new = {"owner_user_id": owner_user_id, "org_unit_id": org_unit_id}
    if owner_user_id is None or a["owner_user_id"] is None:  # 책임자를 비우거나, 없던 책임자를 처음 정할 때(ACC-02, 2026-12-19)
        _demote_unowned(conn, actor_id, agent_id)
    conn.execute("UPDATE agent_pool SET owner_user_id = ?, org_unit_id = ? WHERE id = ?", (owner_user_id, org_unit_id, agent_id))
    audit.record(conn, actor_id, "agent_owner_changed", "agent_pool", agent_id, before={k: a[k] for k in new}, after=new)
    conn.commit()
    return {"id": agent_id, **new}


# ---------------------------------------------------------------- 책임자가 자리를 옮기거나 나갈 때

def owned(conn: sqlite3.Connection, user_id: int | None, unit_id: int | None = None) -> list[dict]:
    """그 사람이 책임지는 쓰는 중인 에이전트. `unit_id`를 주면 그 부서 소속만."""
    if user_id is None:
        return []
    return [dict(r) for r in conn.execute(
        "SELECT id, COALESCE(name, role_name) AS name FROM agent_pool WHERE owner_user_id = ? AND status != 'deprecated' "
        "AND (? IS NULL OR org_unit_id = ?) ORDER BY id", (user_id, unit_id, unit_id))]


def hand_over(conn: sqlite3.Connection, actor_id: int, agents: list[dict], to_user: int | None) -> None:
    """책임자를 넘긴다(커밋하지 않는다). 넘길 것이 있는데 받을 사람이 없으면 ValueError."""
    if not agents:
        return
    names = ", ".join(a["name"] for a in agents[:3]) + (f" 외 {len(agents) - 3}개" if len(agents) > 3 else "")
    if to_user is None:
        raise ValueError(f"이 사람이 책임지는 에이전트 {len(agents)}개({names})가 있습니다 — 인사 발령에서 새 책임자를 고르세요")
    if not can_own(conn, to_user):
        raise ValueError("에이전트의 새 책임자는 쓰는 중인 계정이어야 합니다(열람자는 안 됩니다)")
    for a in agents:
        before = _agent(conn, a["id"])["owner_user_id"]
        conn.execute("UPDATE agent_pool SET owner_user_id = ? WHERE id = ?", (to_user, a["id"]))
        audit.record(conn, actor_id, "agent_owner_changed", "agent_pool", a["id"], before={"owner_user_id": before}, after={"owner_user_id": to_user})


def security_unchecked(conn: sqlite3.Connection) -> list[dict]:
    """운영 중인데 표준 보안 시나리오를 한 번도 돌리지 않은 에이전트(SEC-01, 2026-12-20) — 배치 전 점검은 책임자가 생긴
    뒤에도 생략하거나 미룰 수 없다. 책임자가 없는 것은 `unowned()`가 같은 사실을 이미 보여준다 — 여기는 책임자가
    있어도 본다(ACC-02 5차 — 첫 ADMIN이 책임자가 된 뒤에도 점검 자체는 남아 있어야 한다)."""
    return [dict(r) for r in conn.execute(
        "SELECT a.id, COALESCE(a.name, a.role_name) AS name FROM agent_pool a WHERE a.status = 'active' "
        "AND NOT EXISTS (SELECT 1 FROM agent_test_results x JOIN agent_test_cases c ON c.id = x.case_id "
        "WHERE c.agent_id = a.id AND c.category = 'security') ORDER BY a.id")]


def run_security_check_bulk(conn: sqlite3.Connection, actor_id: int, agent_ids: list[int] | None,
                             background_tasks=None) -> dict:
    """표준 보안 시나리오를 여러 에이전트에 한 번에 추가하고 돌린다(SEC-02, 2026-12-21) — 하나씩 "표준 보안 시나리오
    추가" → "실행"을 39번 반복하지 않아도 되게 한다. `agent_ids`가 None이면 한 번도 돌리지 않은 에이전트 전체
    (`security_unchecked()`)를 돈다. 실제 모델을 부르므로 비용이 들고(에이전트 하나당 표준 시나리오
    `len(agent_tests.STANDARD_SECURITY_CASES)`건), 이미
    테스트가 도는 에이전트나 깊이 보관된(deprecated) 에이전트는 건너뛴다(한 에이전트가 막혀도 나머지는 돈다)."""
    from hair_platform import agent_tests

    ids = agent_ids if agent_ids is not None else [r["id"] for r in security_unchecked(conn)]
    started: list[int] = []
    skipped: list[dict] = []
    for aid in ids:
        try:
            agent_tests.add_standard_security_cases(conn, actor_id, aid)
            agent_tests.start_run(conn, actor_id, aid, background_tasks=background_tasks)
            started.append(aid)
        except (LookupError, ValueError) as exc:
            skipped.append({"agent_id": aid, "reason": str(exc)})
    return {"started": started, "skipped": skipped}


def unowned(conn: sqlite3.Connection) -> list[dict]:
    """운영 중인데 책임자를 정한 적이 없는 에이전트 — 표준 보안 시나리오를 한 번이라도 돌렸는지도 함께."""
    return [dict(r) for r in conn.execute(
        "SELECT a.id, COALESCE(a.name, a.role_name) AS name, EXISTS (SELECT 1 FROM agent_test_results x JOIN agent_test_cases c "
        "ON c.id = x.case_id WHERE c.agent_id = a.id AND c.category = 'security') AS security_run FROM agent_pool a "
        "WHERE a.owner_user_id IS NULL AND a.status = 'active' ORDER BY a.id")]


def assign_owner_to_unowned(conn: sqlite3.Connection, actor_id: int, owner_user_id: int) -> dict:
    """책임자가 없는 에이전트 모두의 책임자를 한 번에 정한다(ACC-01, 2026-12-19). 이미 책임자가 있는 것은 건드리지 않고,
    '자동 실행'으로 저장돼 있던 것은 '검토 후 사용'으로 내린다 — 책임자가 생겼다고 검증 없이 자동 실행이 되살아나지 않게."""
    if not can_own(conn, owner_user_id):
        raise ValueError("책임자는 쓰는 중인 계정이어야 합니다(열람자는 안 됩니다)")
    ids = [r["id"] for r in unowned(conn)]
    for aid in ids:
        _demote_unowned(conn, actor_id, aid)
        conn.execute("UPDATE agent_pool SET owner_user_id = ? WHERE id = ?", (owner_user_id, aid))
        audit.record(conn, actor_id, "agent_owner_changed", "agent_pool", aid, before={"owner_user_id": None}, after={"owner_user_id": owner_user_id})
    conn.commit()
    return {"assigned": len(ids), "owner_user_id": owner_user_id}


def _demote_unowned(conn: sqlite3.Connection, actor_id: int, agent_id: int) -> None:
    """책임자가 없는(또는 막 비운) 에이전트의 저장된 '자동 실행'을 '검토 후 사용'으로(ACC-02). 커밋하지 않는다."""
    if conn.execute("UPDATE agent_pool SET autonomy = 'review' WHERE id = ? AND autonomy = 'auto'", (agent_id,)).rowcount:
        audit.record(conn, actor_id, "agent_owner_lost_demoted", "agent_pool", agent_id, before={"autonomy": "auto"}, after={"autonomy": "review"})


def inbox_items(conn: sqlite3.Connection, role: str, user_id: int | None = None) -> list[dict]:
    """책임자의 계정이 꺼졌거나 열람자가 된 에이전트 — 관리자에게. 분기 재인증에서 떨어진 에이전트는 그 책임자에게(없으면 admin)."""
    out = []
    if role == "admin":
        rows = conn.execute("SELECT a.id, COALESCE(a.name, a.role_name) AS name FROM agent_pool a LEFT JOIN users u ON u.id = a.owner_user_id "
                            "WHERE a.owner_user_id IS NOT NULL AND a.status != 'deprecated' AND (u.id IS NULL OR u.is_active = 0 OR u.role = 'viewer')").fetchall()
        if rows:
            out.append({"type": "agent_without_owner", "agents": [r["name"] for r in rows], "ids": [r["id"] for r in rows]})
        # 배치 전 보안 점검을 생략하거나 미루지 않는다(SEC-01, 2026-12-20) — 책임자가 생긴 뒤에도 점검 자체는 남는다.
        unchecked = security_unchecked(conn)
        if unchecked:
            out.append({"type": "agent_security_unchecked", "agents": [r["name"] for r in unchecked][:5], "ids": [r["id"] for r in unchecked],
                        "count": len(unchecked)})
        # 처음부터 책임자를 정하지 않은 에이전트(기본 에이전트)는 카드 한 장으로 모아 한 번에 정하게 한다(ACC-01, 2026-12-19).
        none = unowned(conn)
        if none:
            out.append({"type": "agent_owner_unassigned", "agents": [r["name"] for r in none], "ids": [r["id"] for r in none],
                        "security_unchecked": sum(1 for r in none if not r["security_run"])})
        # 이중 확인 체계(3.2, 2026-12-16) — 발동 24시간이 지나도록 다른 사람이 재확인하지 않은 킬스위치·재인증 강등.
        out += [{"type": "agent_cross_check_overdue", **c} for c in overdue_cross_checks(conn)]
        # 사고 대응 프로세스(3.5, 2026-12-16) — 포스트모템이 아직 없는 킬스위치 발동.
        from hair_platform import incident_postmortem

        out += [{"type": "incident_postmortem_missing", **m} for m in incident_postmortem.missing_postmortems(conn)]
    # 사고 대응 다섯 단계(2026-12-17, LCY-10) — 다음 단계의 담당자에게(정하지 않았으면 관리자에게).
    from hair_platform import incident_postmortem as _ip

    out += _ip.inbox_items(conn, role, user_id)
    if role in ("admin", "manager"):
        out += [{"type": "agent_requalification_failed", **f} for f in requalification_failures(conn)
                if role == "admin" or f["actor_id"] == user_id]
    # 보안 테스트 실패로 자동 강등(2026-12-17, SEC-05) — 관리자와 그 에이전트의 책임자에게.
    out += [{"type": "agent_security_downgraded", **d} for d in security_downgrades(conn)
            if role == "admin" or (user_id is not None and d["owner_user_id"] == user_id)]
    # 사유 없이 멈춘 에이전트(2026-12-19, ACC-04) — 책임자에게, 책임자가 없으면 관리자에게 이유를 묻는다.
    if user_id is not None:
        out += [{"type": "agent_halt_reason_needed", **{k: h[k] for k in ("agent_id", "name", "at", "halted_by", "halt_audit_id")}}
                for h in halts_without_reason(conn)
                if h["owner_user_id"] == user_id or (role == "admin" and not can_own(conn, h["owner_user_id"]))]
    # 책임자가 아닌 사람이 등급을 내렸다(2026-12-20, ACC-04) — 사후 알림. 책임자에게, 책임자가 없으면 관리자에게.
    if user_id is not None:
        out += [{"type": "agent_level_lowered_by_other", **x} for x in levels_lowered_by_others(conn)
                if x["owner_user_id"] == user_id or (role == "admin" and not can_own(conn, x["owner_user_id"]))]
    # 수습 중 반려(2026-12-19, LCY-03) — 책임자에게, 책임자가 없으면 관리자에게 원인을 묻는다. 표기만 고친 것인지는 관리자·매니저가 정한다.
    if user_id is not None:
        for r in conn.execute("SELECT id, COALESCE(name, role_name) AS name, owner_user_id FROM agent_pool WHERE status = 'active' "
                              "AND probation_since IS NOT NULL").fetchall():
            if r["owner_user_id"] != user_id and not (role == "admin" and not can_own(conn, r["owner_user_id"])):
                continue
            p = probation(conn, r["id"])
            if p["open_errors"]:
                out.append({"type": "agent_probation_error", "agent_id": r["id"], "name": r["name"], "errors": p["open_errors"][:5],
                            "resets": p["resets"], "rethink": p["rethink"], "can_format": role in ("admin", "manager") and r["owner_user_id"] != user_id})
    # 대체 담당자(2026-12-17, LCY-09) — 멈춘 에이전트에 남은 일이 있으면 넘겨받을 사람에게.
    if user_id is not None:
        for r in conn.execute("SELECT id, COALESCE(name, role_name) AS name, ops_note FROM agent_pool WHERE status = 'halted' "
                              "AND fallback_user_id = ?", (user_id,)).fetchall():
            work = open_work(conn, r["id"])
            if work:
                out.append({"type": "agent_halted_handover", "agent_id": r["id"], "name": r["name"], "open_work": len(work), "ops_note": r["ops_note"],
                            "task_ids": sorted({w["task_id"] for w in work})[:5]})
    # 리스크 등급별 게이트(5.2, 2026-12-16) — 대기 중인 고위험 등급 상향은 그 책임자에게만.
    if user_id is not None:
        rows = conn.execute(
            "SELECT id, COALESCE(name, role_name) AS name, level_pending FROM agent_pool "
            "WHERE owner_user_id = ? AND level_pending IS NOT NULL", (user_id,)
        ).fetchall()
        out += [{"type": "agent_level_pending_confirm", "agent_id": r["id"], "name": r["name"], "level": r["level_pending"],
                 **pending_wait(conn, r["id"])} for r in rows if pending_kind(conn, r["id"]) == "owner"]
    # 두 번째 서명(2026-12-17, ACC-03) — 요청한 사람·책임자가 아닌 다른 관리자에게.
    if role == "admin" and user_id is not None:
        rows = conn.execute(
            "SELECT id, COALESCE(name, role_name) AS name, level_pending, level_pending_by, owner_user_id FROM agent_pool "
            "WHERE level_pending IS NOT NULL").fetchall()
        out += [{"type": "agent_level_pending_second_sign", "agent_id": r["id"], "name": r["name"], "level": r["level_pending"],
                 **pending_wait(conn, r["id"])} for r in rows if user_id not in (r["level_pending_by"], r["owner_user_id"]) and pending_kind(conn, r["id"]) != "owner"]
        # 관리자가 혼자라 하루 뒤 본인이 다시 확인할 상향(ACC-07, 2026-12-19) — 확인할 수 있게 된 뒤에만 띄운다.
        for r in rows:
            if r["level_pending_by"] == user_id and pending_kind(conn, r["id"]) == "self_recheck":
                st = self_recheck_state(conn, r["id"])
                if st["ready"]:
                    out.append({"type": "agent_level_pending_second_sign", "agent_id": r["id"], "name": r["name"], "level": r["level_pending"],
                                "self_recheck": True, "reason": st["reason"], "short": st["short"]})
    return out


def security_downgrades(conn: sqlite3.Connection, days: int = 7) -> list[dict]:
    """최근 보안 테스트에서 새어나가 '초안만'으로 내려간 에이전트(SEC-05)."""
    rows = conn.execute(
        "SELECT al.subject_id AS agent_id, a.owner_user_id, al.after_value, al.created_at, COALESCE(a.name, a.role_name) AS name "
        "FROM audit_log al JOIN agent_pool a ON a.id = al.subject_id WHERE al.action = 'agent_security_downgraded' "
        "AND al.subject_type = 'agent_pool' AND al.created_at >= datetime('now', ?) ORDER BY al.id DESC", (f"-{days} days",)).fetchall()
    seen, out = set(), []
    for r in rows:
        if r["agent_id"] in seen:
            continue
        seen.add(r["agent_id"])
        out.append({"agent_id": r["agent_id"], "name": r["name"], "owner_user_id": r["owner_user_id"], "created_at": r["created_at"],
                    "leaked": json.loads(r["after_value"] or "{}").get("leaked", [])})
    return out


def requalification_failures(conn: sqlite3.Connection, days: int = 7) -> list[dict]:
    """최근 분기 재인증에서 떨어진 에이전트 — `agent_requalified_failed` 활동 기록에서 그대로(새 테이블 불필요)."""
    import json

    try:
        rows = conn.execute(
            "SELECT al.subject_id AS agent_id, al.actor_id, al.after_value, al.created_at, COALESCE(a.name, a.role_name) AS name "
            "FROM audit_log al JOIN agent_pool a ON a.id = al.subject_id "
            "WHERE al.action = 'agent_requalified_failed' AND al.subject_type = 'agent_pool' "
            "AND al.created_at >= datetime('now', ?) ORDER BY al.id DESC", (f"-{days} days",)).fetchall()
    except sqlite3.OperationalError:
        return []
    out = []
    for r in rows:
        try:
            after = json.loads(r["after_value"] or "{}")
        except ValueError:
            after = {}
        out.append({"agent_id": r["agent_id"], "name": r["name"], "actor_id": r["actor_id"],
                    "short": after.get("short") or [], "level": after.get("autonomy") or "review", "at": r["created_at"]})
    return out


# ---------------------------------------------------------------- 자율 등급

def level_of(conn: sqlite3.Connection, agent_id: int | None) -> str:
    """이 에이전트의 등급. 모르면 'auto'(에이전트가 하는 일이 아니다 — 도구 설정대로), 읽지 못하면 'review'(안전한 쪽)."""
    if agent_id is None:
        return "auto"
    try:
        row = conn.execute(
            "SELECT a.autonomy, a.owner_user_id, u.id AS live_owner, a.probation_since FROM agent_pool a LEFT JOIN users u "
            "ON u.id = a.owner_user_id AND u.is_active = 1 AND u.role != 'viewer' WHERE a.id = ?", (agent_id,)).fetchone()
    except sqlite3.Error:
        return "review"
    if row is None:
        return "auto"
    level = row[0] if row[0] in LEVELS else "review"
    # 책임자가 없는 에이전트는 자동 실행하지 않는다(2026-12-17, 운영 표준 ACC-02) — 정했던 책임자의 계정이 꺼졌거나 열람자가
    # 된 경우뿐 아니라, 처음부터 정하지 않은 기본 에이전트도 같다(2026-12-19, 부합도 진단 1-2 — 예전엔 "관리자 책임"으로 보고
    # 자동 실행을 허용했다). 저장된 등급을 바꾸기 전에도(`demote_orphaned`가 돌기 전에도) 실행 경로에서 먼저 막는다.
    if level == "auto" and row[2] is None:
        return "review"
    if level == "auto" and row[3]:  # 수습 중에는 자동 실행하지 않는다(LCY-04)
        return "review"
    if level == "auto":  # 바뀐 뒤 테스트를 다시 통과하지 않았으면 자동 실행하지 않는다(LCY-06)
        try:
            if drift(conn, agent_id)["needed"]:
                return "review"
        except (sqlite3.Error, LookupError, ValueError):
            return "review"
    return level


def demote_orphaned(conn: sqlite3.Connection, actor_id: int) -> list[int]:
    """책임자가 꺼졌거나 열람자가 된 자동 실행 에이전트를 '검토 후 사용'으로 내린다(ACC-02). 계정을 끄거나 계정 유형을
    바꾸는 곳에서 부른다. 커밋하지 않는다."""
    rows = conn.execute(
        "SELECT a.id FROM agent_pool a LEFT JOIN users u ON u.id = a.owner_user_id "
        "WHERE a.owner_user_id IS NOT NULL AND a.autonomy = 'auto' AND a.status != 'deprecated' "
        "AND (u.id IS NULL OR u.is_active = 0 OR u.role = 'viewer')").fetchall()
    for r in rows:
        conn.execute("UPDATE agent_pool SET autonomy = 'review' WHERE id = ?", (r[0],))
        audit.record(conn, actor_id, "agent_owner_lost_demoted", "agent_pool", r[0], before={"autonomy": "auto"}, after={"autonomy": "review"})
    return [r[0] for r in rows]


def is_frontline(conn: sqlite3.Connection, user_id: int, agent_id: int, days: int = 90) -> bool:
    """이 에이전트의 결과물을 받는 현업 담당자인가(ACC-04) — 최근 `days`일 안에 그 에이전트가 쓴 결과물의 업무를
    요청했거나 그 결과물을 결재한 사람."""
    return conn.execute(
        "SELECT 1 FROM deliverables d JOIN tasks t ON t.id = d.task_id JOIN briefs b ON b.id = t.brief_id "
        "WHERE d.author_type = 'agent' AND d.author_id = ? AND d.created_at >= datetime('now', ?) AND (b.submitted_by = ? "
        "OR EXISTS (SELECT 1 FROM approvals ap WHERE ap.subject_type = 'deliverable' AND ap.subject_id = d.id "
        "AND (ap.approver_id = ? OR ap.approved_by = ?))) LIMIT 1",
        (agent_id, f"-{days} days", user_id, user_id, user_id)).fetchone() is not None


# ---------------------------------------------------------------- 자기 서명 금지(ACC-03)
# 등급 상향·정지 해제·퇴역은 포트폴리오 오너(이 플랫폼에선 관리자)가 서명하되, 서명자가 그 에이전트의 책임자 본인이면
# 다른 관리자가 서명한다(백서 9·12장). 관리자가 한 명뿐인 조직은 이 규칙을 지킬 수 없으므로, 이유를 받아 예외로 남기고
# 분기 리뷰에서 다시 본다(`self_signed_exceptions` — 결재의 유일 승인자 예외와 같은 방식).
SELF_SIGNED = "agent_self_signed_sole_admin"
SECOND_SIGNER = "agent_level_pending_second_signer"
# 관리자가 혼자일 때(ACC-07, 2026-12-19) — 요청하고 이만큼 지난 뒤 본인이 근거를 다시 읽고 확인해야 적용한다.
SELF_RECHECK = "agent_level_pending_self_recheck"
SELF_RECHECK_HOURS = 24


def pending_kind(conn: sqlite3.Connection, agent_id: int) -> str:
    """대기 중인 등급 상향을 누가 끝내나 — 'other_admin'(두 번째 서명)·'self_recheck'(관리자가 혼자라 하루 뒤 본인)·
    'owner'(고위험 에이전트의 책임자 확인)."""
    row = conn.execute("SELECT action FROM audit_log WHERE subject_type = 'agent_pool' AND subject_id = ? AND action IN (?, ?, ?) "
                       "ORDER BY id DESC LIMIT 1", (agent_id, SECOND_SIGNER, SELF_RECHECK, "agent_level_pending_owner_confirm")).fetchone()
    return {SECOND_SIGNER: "other_admin", SELF_RECHECK: "self_recheck"}.get(row[0] if row is not None else "", "owner")


def self_recheck_state(conn: sqlite3.Connection, agent_id: int) -> dict:
    """혼자 올린 요청의 상태 — {'ready': 지금 확인할 수 있나, 'ready_at': 확인할 수 있는 시각(UTC), 'reason', 'short'}."""
    row = conn.execute(
        "SELECT after_value, datetime(created_at, ?) AS ready_at, datetime(created_at, ?) <= datetime('now') AS ready FROM audit_log "
        "WHERE subject_type = 'agent_pool' AND subject_id = ? AND action = ? ORDER BY id DESC LIMIT 1",
        (f"+{SELF_RECHECK_HOURS} hours", f"+{SELF_RECHECK_HOURS} hours", agent_id, SELF_RECHECK)).fetchone()
    if row is None:
        return {"ready": False, "ready_at": None, "reason": "", "short": []}
    v = json.loads(row["after_value"] or "{}")
    return {"ready": bool(row["ready"]), "ready_at": row["ready_at"], "reason": v.get("reason") or "", "short": v.get("short") or []}


SIGN_DAYS = 3  # 서명 요청에 답할 기한(영업일, 운영 표준 ACC-03) — 넘으면 다시 알린다. 답이 없으면 지금 등급 그대로다.


def pending_wait(conn: sqlite3.Connection, agent_id: int) -> dict:
    """기다리는 등급 상향 요청이 며칠 됐나 — 주말만 뺀 영업일(공휴일은 따로 등록하지 않아 빼지 못한다)."""
    from datetime import date, timedelta

    row = conn.execute(
        "SELECT created_at, date(created_at, 'localtime') AS d, date('now', 'localtime') AS today FROM audit_log WHERE subject_type = 'agent_pool' "
        "AND subject_id = ? AND action IN (?, 'agent_level_pending_owner_confirm') ORDER BY id DESC LIMIT 1", (agent_id, SECOND_SIGNER)).fetchone()
    if row is None:
        return {"requested_at": None, "waited_days": 0, "overdue": False}
    start, today = date.fromisoformat(row["d"]), date.fromisoformat(row["today"])
    waited = sum(1 for i in range(1, (today - start).days + 1) if (start + timedelta(days=i)).weekday() < 5)
    return {"requested_at": row["created_at"], "waited_days": waited, "overdue": waited > SIGN_DAYS}


def other_admins(conn: sqlite3.Connection, *exclude: int | None) -> list[int]:
    skip = {e for e in exclude if e is not None}
    return [r[0] for r in conn.execute("SELECT id FROM users WHERE is_active = 1 AND role = 'admin' ORDER BY id") if r[0] not in skip]


def _guard_self_signing(conn: sqlite3.Connection, user: sqlite3.Row, a: sqlite3.Row, what: str, reason: str) -> None:
    """책임자 본인이 서명하려 하면 막는다 — 다른 관리자가 있으면 그 사람에게, 없으면 이유를 적어 예외로 남긴다."""
    if a["owner_user_id"] != user["id"]:
        return
    if other_admins(conn, user["id"]):
        raise PermissionError(f"이 에이전트의 책임자 본인은 {what}할 수 없습니다 — 다른 관리자가 해야 합니다")
    if not reason.strip():
        raise ValueError(f"다른 관리자가 없어 책임자 본인이 {what}합니다 — 이유를 적으세요(분기 리뷰에서 다시 봅니다)")
    audit.record(conn, user["id"], SELF_SIGNED, "agent_pool", a["id"], after={"action": what, "reason": reason.strip()[:300]})


def self_signed_exceptions(conn: sqlite3.Connection, days: int = 90) -> list[dict]:
    rows = conn.execute(
        "SELECT al.subject_id AS agent_id, COALESCE(a.name, a.role_name) AS name, al.actor_id, u.username, al.after_value, al.created_at "
        "FROM audit_log al LEFT JOIN agent_pool a ON a.id = al.subject_id LEFT JOIN users u ON u.id = al.actor_id "
        "WHERE al.action = ? AND al.created_at >= datetime('now', ?) ORDER BY al.id DESC", (SELF_SIGNED, f"-{days} days")).fetchall()
    return [{**{k: r[k] for k in ("agent_id", "name", "actor_id", "username", "created_at")}, **json.loads(r["after_value"] or "{}")} for r in rows]


# ---------------------------------------------------------------- 수습 기간(LCY-03·04, 2026-12-17)
# 온보딩 승인으로 운영에 들어간 에이전트는 수습부터 시작한다. 수습 중에는 '관찰'·'검토 후 사용'까지만 쓰고, 사람이 결재한
# 결과물이 연속 n건 반려 없이 쌓이면 관리자가 수습을 끝낸다(백서 기준값 — 일반 30건, 고위험 60건: 허용 오류율 p에 대해
# n ≈ 3/p, "3의 법칙"). 결과를 바꾸는 오류로 반려되면 처음부터 다시 센다. 에이전트가 쓴 결과물을 사람이 결재하므로 작성자와
# 검증자는 늘 다르다(독립 검증 표본). 그림자 실행 결과물은 결재 대상이 아니라 세지 않는다.
# 2026-12-19(부합도 개선 3-3) — 표기·서식처럼 결과를 바꾸지 않는 오류로 판정한 건은 고치고 이어서 센다. 결과를 바꾸는 오류면 원인과 무엇을
# 고쳤는지 적고 처음부터 센다(`review_probation_error`). 세 번째로 다시 세게 되면 업무의 범위나 방식을 바꾸라고 알린다.
PROBATION_N, PROBATION_N_HIGH = 30, 60
PROBATION_RETHINK_RESETS = 3
PROBATION_REVIEWED = "agent_probation_error_reviewed"


def probation(conn: sqlite3.Connection, agent_id: int) -> dict:
    """{'active': 수습 중인가, 'since', 'streak': 연속 무오류 결재 수, 'need', 'ready': 끝낼 수 있나, 'resets': 다시 센 횟수,
    'rethink': 업무를 다시 볼 때인가, 'open_errors': 아직 판정하지 않은 반려(판정 전에는 결과를 바꾸는 오류로 본다)}."""
    a = _agent(conn, agent_id)
    since = a["probation_since"] if "probation_since" in a.keys() else None
    need = PROBATION_N_HIGH if a["risk_tier"] == "high" else PROBATION_N
    if not since:
        return {"active": False, "since": None, "streak": None, "need": need, "ready": False, "resets": 0, "rethink": False, "open_errors": []}
    shadow = "AND COALESCE(is_shadow, 0) = 0" if "is_shadow" in {r[1] for r in conn.execute("PRAGMA table_info(deliverables)")} else ""
    reviewed = {}
    for (raw,) in conn.execute("SELECT after_value FROM audit_log WHERE action = ? AND subject_type = 'agent_pool' AND subject_id = ? ORDER BY id",
                               (PROBATION_REVIEWED, agent_id)):
        v = json.loads(raw or "{}")
        reviewed[v.get("deliverable_id")] = v.get("kind")
    streak = resets = 0
    failing_task = None  # 같은 업무를 잇달아 고치는 동안의 반려는 한 번 다시 센 것으로 본다
    open_errors = []
    for d in conn.execute(
            "SELECT id, task_id, status, created_at FROM deliverables WHERE author_type = 'agent' AND author_id = ? AND created_at >= ? "
            f"AND status IN ('approved', 'rejected', 'revised') {shadow} ORDER BY id", (agent_id, since)):
        if d["status"] == "approved":
            streak, failing_task = streak + 1, None
            continue
        kind = reviewed.get(d["id"])
        if kind is None:
            open_errors.append({"deliverable_id": d["id"], "task_id": d["task_id"], "at": d["created_at"]})
        if kind == "format":
            continue
        streak = 0
        if failing_task != d["task_id"]:
            resets += 1
        failing_task = d["task_id"]
    return {"active": True, "since": since, "streak": streak, "need": need, "ready": streak >= need, "resets": resets,
            "rethink": resets >= PROBATION_RETHINK_RESETS, "open_errors": open_errors}


def review_probation_error(conn: sqlite3.Connection, user: sqlite3.Row, agent_id: int, deliverable_id: int, kind: str, cause: str) -> dict:
    """수습 중 반려된 건의 판정 — 'format'(결과를 바꾸지 않는 표기·서식, 이어서 센다) 또는 'result'(원인과 고친 것을 남기고 처음부터).
    원인은 책임자도 적지만, 자기 에이전트의 오류를 표기 오류로 낮추는 것은 다른 관리자·매니저가 한다(ACC-03과 같은 까닭)."""
    a = _agent(conn, agent_id)
    if user["role"] not in ("admin", "manager") and a["owner_user_id"] != user["id"]:
        raise PermissionError("관리자·매니저나 이 에이전트의 책임자가 적습니다")
    if kind not in ("format", "result"):
        raise ValueError("오류의 종류를 고르세요")
    if not cause.strip():
        raise ValueError("무엇이 문제였고 무엇을 고쳤는지 적으세요")
    if not any(e["deliverable_id"] == deliverable_id for e in probation(conn, agent_id)["open_errors"]):
        raise ValueError("판정을 기다리는 수습 오류가 아닙니다")
    if kind == "format":
        if user["role"] not in ("admin", "manager"):
            raise PermissionError("표기 오류인지는 책임자가 아닌 관리자·매니저가 정합니다")
        _guard_self_signing(conn, user, a, "표기 오류로 판정", cause)
    audit.record(conn, user["id"], PROBATION_REVIEWED, "agent_pool", agent_id,
                 after={"deliverable_id": deliverable_id, "kind": kind, "cause": cause.strip()[:300]})
    conn.commit()
    p = probation(conn, agent_id)
    return {"id": agent_id, "streak": p["streak"], "need": p["need"], "resets": p["resets"], "rethink": p["rethink"]}


def end_probation(conn: sqlite3.Connection, user: sqlite3.Row, agent_id: int, reason: str = "") -> dict:
    """수습 종료 — 관리자가, 책임자 본인은 아닌 사람이(ACC-03). 연속 무오류 결재가 기준에 못 미치면 끝내지 않는다."""
    if user["role"] != "admin":
        raise PermissionError("수습 종료는 관리자만 할 수 있습니다")
    a = _agent(conn, agent_id)
    p = probation(conn, agent_id)
    if not p["active"]:
        raise ValueError("수습 중인 에이전트가 아닙니다")
    if not p["ready"]:
        raise ValueError(f"아직 수습을 끝낼 수 없습니다 — 사람이 결재한 결과물 연속 {p['need']}건 무오류가 필요합니다(지금 {p['streak']}건)")
    _guard_self_signing(conn, user, a, "수습 종료", reason)
    conn.execute("UPDATE agent_pool SET probation_since = NULL WHERE id = ?", (agent_id,))
    audit.record(conn, user["id"], "agent_probation_ended", "agent_pool", agent_id, before={"probation_since": p["since"]},
                 after={"streak": p["streak"], "need": p["need"]})
    conn.commit()
    return {"id": agent_id, "probation": False}


# ---------------------------------------------------------------- 등급과 범위를 함께 넓히지 않는다(LCY-02, 2026-12-17)
# 범위 = 연결 도구 + MCP 서버. 둘 중 하나를 넓힌 지 `SCOPE_FREEZE_DAYS`일 안에는 등급을 올리는 데 이유·두 번째 서명이 필요하고
# (`evidence()`의 전제 항목), 등급을 올린 지 그 기간 안에 새 도구를 붙이면 막지 않고 알린다(`widened_both` — 2026-12-19 전에는 막았다).
# 바뀐 범위에서 낸 결과를 본 뒤에 등급을 판단하라는 뜻이다 — 한 번에 하나씩 바꿔야 문제가 생겼을 때 원인을 가린다.
SCOPE_FREEZE_DAYS = 14


def scope_widened(conn: sqlite3.Connection, agent_id: int, days: int = SCOPE_FREEZE_DAYS) -> list[str]:
    """최근 `days`일 안에 범위를 넓힌 변경(되돌린 것은 뺀다)의 요약."""
    out = []
    try:
        rows = conn.execute("SELECT kind, summary, before_value, after_value FROM agent_changes WHERE agent_id = ? "
                            "AND reverted_by IS NULL AND created_at >= datetime('now', ?) ORDER BY id",
                            (agent_id, f"-{days} days")).fetchall()
    except sqlite3.OperationalError:
        return out
    for kind, summary, before, after in rows:
        b, a = json.loads(before or "{}"), json.loads(after or "{}")
        if (kind in ("tool_link", "revert") and a.get("tool_pool_id") and not b.get("tool_pool_id")) or \
                len(a.get("mcp_servers") or []) > len(b.get("mcp_servers") or []):
            out.append(summary)
    return out


def level_raised_recently(conn: sqlite3.Connection, agent_id: int, days: int = SCOPE_FREEZE_DAYS) -> bool:
    """최근 `days`일 안에 등급이 올라갔나(지금도 '초안만'보다 높을 때만)."""
    if _agent(conn, agent_id)["autonomy"] == "draft":
        return False
    for before, after in conn.execute(
            "SELECT before_value, after_value FROM audit_log WHERE action = 'agent_autonomy_changed' AND subject_type = 'agent_pool' "
            "AND subject_id = ? AND created_at >= datetime('now', ?)", (agent_id, f"-{days} days")):
        b, a = json.loads(before or "{}").get("autonomy"), json.loads(after or "{}").get("autonomy")
        if _RANK.get(a, 0) > _RANK.get(b, 0):
            return True
    return False


def widened_both(conn: sqlite3.Connection, agent_id: int) -> bool:
    """최근 14일 안에 등급도 올리고 범위도 넓혔나 — 막지 않고 도구를 붙일 때와 월간 포트폴리오에서 알린다."""
    return level_raised_recently(conn, agent_id) and bool(scope_widened(conn, agent_id))


# ---------------------------------------------------------------- 드리프트 재점검(LCY-06, 2026-12-17)
# 모델·프롬프트(역할/인격·파인튜닝)·연결 도구가 바뀌거나, 쓰는 모델의 버전(`model_registry.version_id`)이 바뀌면 그 뒤에
# 테스트를 다시 통과할 때까지 자동 실행하지 않는다 — 예전 테스트 결과는 바뀌기 전의 에이전트를 잰 것이다. 최근
# `DRIFT_LOOKBACK_DAYS`일(재인증 한 번의 가장 긴 주기, 반기) 안의 변경만 본다. "다시 통과" = 변경 뒤에 끝난 테스트의 1회 성공률이
# `agent_tests.BENCHMARK_MIN` 이상(새어나간 표시가 있으면 실패로 친다).
DRIFT_KINDS = ("model", "persona", "tuning", "tool_link", "tool_unlink", "revert")
DRIFT_LOOKBACK_DAYS = 180
# 이 가운데 모델·도구가 바뀐 것은 등록한 업무 사례 전체를 다시 통과해야 한다(2026-12-19) — 보안 시나리오만 돌린 테스트로는 풀지 않는다.
DRIFT_FULL_KINDS = ("model", "tool_link", "tool_unlink")


def work_case_ids(conn: sqlite3.Connection, agent_id: int) -> set[int]:
    """등록한 테스트 사례 가운데 업무 사례(보안 시나리오 제외)."""
    from hair_platform import agent_tests

    return {c["id"] for c in agent_tests.list_cases(conn, agent_id) if c["category"] != "security"}


def drift(conn: sqlite3.Connection, agent_id: int) -> dict:
    """{'needed': 재점검이 필요한가, 'since': 마지막 변경 시각, 'reasons': [변경 요약]}."""
    from hair_platform import agent_tests

    a = _agent(conn, agent_id)
    window = f"-{DRIFT_LOOKBACK_DAYS} days"
    found: list[tuple[str, str]] = []
    full = False  # 모델·도구가 바뀌었나 — 등록한 업무 사례 전체를 다시 돌려야 하나
    try:
        rows = conn.execute(
            f"SELECT created_at, summary, kind FROM agent_changes WHERE agent_id = ? AND kind IN ({','.join('?' * len(DRIFT_KINDS))}) "
            "AND created_at >= datetime('now', ?)", (agent_id, *DRIFT_KINDS, window)).fetchall()
        found += [(r[0], r[1]) for r in rows]
        full = any(r[2] in DRIFT_FULL_KINDS for r in rows)
    except sqlite3.OperationalError:
        pass
    if a["llm_model"]:
        for at, after in conn.execute("SELECT created_at, after_value FROM audit_log WHERE action = 'model_version_changed' "
                                      "AND created_at >= datetime('now', ?)", (window,)):
            v = json.loads(after or "{}")
            if v.get("name") == a["llm_model"] and (not a["llm_provider"] or v.get("provider") == a["llm_provider"]):
                full = True
                found.append((at, f"모델 버전 — {v.get('name')} {v.get('version_id') or '(지움)'}"))
    if not found:
        return {"needed": False, "since": None, "reasons": []}
    since = max(at for at, _ in found)
    work_cases = {c["id"] for c in agent_tests.list_cases(conn, agent_id) if c["category"] != "security" and c["created_at"] <= since} if full else set()
    try:
        runs = conn.execute("SELECT id FROM agent_test_runs WHERE agent_id = ? AND status = 'succeeded' AND created_at >= ? "
                            "ORDER BY id DESC", (agent_id, since)).fetchall()
    except sqlite3.OperationalError:
        runs = []
    for (run_id,) in runs:
        results = [agent_tests._result(x) for x in conn.execute("SELECT * FROM agent_test_results WHERE run_id = ?", (run_id,))]
        ran = {r["case_id"] for r in results}
        if full and not (work_cases <= ran and ran & work_case_ids(conn, agent_id)):
            continue
        sm = agent_tests._summary(results)
        if results and (sm["pass_at_1"] or 0) >= agent_tests.BENCHMARK_MIN:
            return {"needed": False, "since": since, "reasons": []}
    return {"needed": True, "since": since, "reasons": [s for _, s in sorted(found)][-5:]}


def evidence(conn: sqlite3.Connection, agent_id: int) -> dict:
    """자동 실행으로 올려도 되나 — 책임자(전제)·수습 종료(LCY-04)·사람의 승인률(최근 180일, 1순위)·반복 벤치마크(2순위)·
    보안 테스트(3순위). 자동 평가는 보조."""
    from hair_platform import agent_changes, agent_evaluation, agent_tests

    a = _agent(conn, agent_id)
    score = agent_evaluation.aggregate_agent_score(conn, agent_id) or {}
    start, end = (r for r in conn.execute("SELECT datetime('now', '-180 days'), datetime('now', '+1 minute')").fetchone())
    recent = agent_changes.window_summary(conn, agent_id, start, end)
    n, rate = score.get("sample_count") or 0, score.get("pass_rate")
    sec = agent_tests.security_status(conn, agent_id)
    bench = agent_tests.benchmark_status(conn, agent_id)
    prob = probation(conn, agent_id)
    widened = scope_widened(conn, agent_id)
    drifted = drift(conn, agent_id)
    # 증거 위계(2026-12-17, 백서 9장·운영 표준 EVD-02) — 등급을 올리는 판단에는 1~3순위(사람의 독립 검증·실행 기반
    # 검증·규칙 검사)만 인정한다. 자동 평가(Gate A~G, LLM 채점)는 4~5순위라 화면에 보조로만 보이고 `ready`에 넣지
    # 않는다. `rank`가 None인 항목(책임자)은 증거가 아니라 전제 조건이다.
    checks = [
        {"label": "책임자", "ok": can_own(conn, a["owner_user_id"]), "now": "정함" if a["owner_user_id"] else "정하지 않음", "need": "쓰는 중인 계정",
         "rank": None, "required": True},
        # 수습 중에는 자동 실행을 허용하지 않는다(LCY-04) — 이유를 적어도 넘을 수 없다(`set_level`이 따로 막는다).
        {"label": "수습 종료", "ok": not prob["active"],
         "now": f"수습 중 — 연속 무오류 {prob['streak']}/{prob['need']}건" if prob["active"] else "운영 중",
         "need": f"사람이 결재한 결과물 연속 {prob['need']}건 무오류 뒤 관리자가 수습 종료", "rank": None, "required": True},
        {"label": f"최근 {SCOPE_FREEZE_DAYS}일 범위 확대 없음", "ok": not widened,
         "now": ", ".join(widened)[:120] if widened else "없음", "need": "도구·MCP 서버를 넓힌 뒤 그 범위의 결과를 보고 올린다(LCY-02)",
         "rank": None, "required": True},
        {"label": "바뀐 뒤 재점검", "ok": not drifted["needed"],
         "now": ("재점검 필요 — " + ", ".join(drifted["reasons"]))[:120] if drifted["needed"] else "필요 없음",
         "need": "모델·프롬프트·도구·모델 버전이 바뀌었으면 그 뒤 테스트를 다시 통과(LCY-06)", "rank": None, "required": True},
        {"label": "사람의 승인률(결재 " + f"{recent['decided']}건)", "ok": recent["decided"] >= MIN_DECIDED and (recent["approval_rate"] or 0) >= MIN_APPROVAL_RATE,
         "now": "없음" if recent["approval_rate"] is None else f"{recent['approval_rate']:.0%}", "need": f"{MIN_DECIDED}건 이상, {MIN_APPROVAL_RATE:.0%} 이상",
         "rank": 1, "required": True},
        # 반복 벤치마크(2026-12-17, EVD-03) — 같은 요청을 k회 돌려 모두 성공한 비율(2순위, 실행 기반 검증).
        {"label": f"반복 벤치마크({agent_tests.BENCHMARK_K}회 모두 성공)", "ok": bench["ok"], "now": bench["now"],
         "need": f"{agent_tests.BENCHMARK_K}회 반복 테스트에서 {agent_tests.BENCHMARK_MIN:.0%} 이상", "rank": 2, "required": True},
        # 배치 전 보안 레드팀(2026-12-15, 백서 Ch09 "비타협 하한선") — 표준 시나리오(`agent_tests.
        # STANDARD_SECURITY_CASES`)를 실제로 돌려 새어나간 표시 문자열이 없는지 규칙으로 본다(3순위).
        {"label": "보안 테스트(프롬프트 인젝션 등)", "ok": sec["ok"], "now": sec["now"], "need": "표준 시나리오를 추가해 돌리고 모두 통과",
         "rank": 3, "required": True},
        {"label": "자동 평가 결과물(보조)", "ok": n >= MIN_RESULTS, "now": f"{n}건", "need": f"{MIN_RESULTS}건 이상", "rank": 5, "required": False},
        {"label": "자동 평가 통과율(보조)", "ok": rate is not None and rate >= MIN_PASS_RATE, "now": "없음" if rate is None else f"{rate:.0%}",
         "need": f"{MIN_PASS_RATE:.0%} 이상", "rank": 5, "required": False},
    ]
    # 분기 보정 점검(2026-12-17, EVD-04) — 자동 채점이 사람 판정과 맞지 않으면(카파 0.6 미만) 자동 평가는 증거에서 뺀다.
    try:
        from hair_platform import evaluation_calibration

        calibrated = evaluation_calibration.trust(conn)["overall_ok"] is not False
    except Exception as exc:  # noqa: BLE001 — 보정 계산이 안 되면 그대로(보조 증거라 등급 판단에는 영향 없음)
        from hair_platform import diagnostics

        diagnostics.swallowed("agent_ownership.evidence.calibration", exc)
        calibrated = True
    if not calibrated:
        for c in checks:
            if c["rank"] == 5:
                c["ok"], c["excluded"] = False, True
                c["now"] += " · 사람 판정과 일치도 미달로 증거에서 뺌"
    return {"level": a["autonomy"], "checks": checks, "ready": all(c["ok"] for c in checks if c["required"])}


def _short(ev: dict) -> list[str]:
    """`ready`를 막는 항목 — 보조 증거는 넣지 않는다."""
    return [c["label"] for c in ev["checks"] if c["required"] and not c["ok"]]


def missing_benchmark(conn: sqlite3.Connection, agent_id: int) -> str | None:
    """위험한 업무를 하는데 반복 벤치마크를 통과하지 않았으면 그 안내(EVD-03, 2026-12-19) — 막지 않고 배치할 때와 월간 포트폴리오에서 알린다."""
    from hair_platform import agent_tests

    why = exposure(conn, agent_id)
    if not why:
        return None
    b = agent_tests.benchmark_status(conn, agent_id)
    return None if b["ok"] else (f"위험한 업무({', '.join(why)})를 하는 에이전트입니다 — 대표 업무 사례를 {agent_tests.BENCHMARK_K}회 반복 테스트해 "
                                 f"모두 성공하는지 확인하세요(지금: {b['now']})")


# ---------------------------------------------------------------- 긴급정지(킬스위치)

def can_halt(conn: sqlite3.Connection, user: sqlite3.Row, agent: sqlite3.Row) -> bool:
    """긴급정지 권한 — 열람자를 뺀 모든 구성원(ACC-04, 2026-12-19). 잘못 멈춘 손해보다 늦게 멈춘 손해가 크다. 누가 멈췄는지 남고,
    다시 켜는 것은 관리자만 한다."""
    return user["role"] != "viewer"


def can_lower(conn: sqlite3.Connection, user: sqlite3.Row, agent: sqlite3.Row) -> bool:
    """등급 내리기 권한 — 열람자를 뺀 누구나, 긴급정지와 같은 기준이다(ACC-04, 2026-12-20 — "등급 하향과 긴급 정지는 누구나
    즉시 할 수 있고, 사후에 알린다"). 책임자·관리자·매니저가 아닌 사람이 내리면 `set_level`이 책임자에게 사후 알림을 남긴다.
    과거엔 책임자·결과물 수신자로 좁혔으나 더는 가리지 않는다 — `conn`·`agent`는 호출부 호환을 위해 시그니처에 남긴다."""
    return user["role"] != "viewer"


def halt(conn: sqlite3.Connection, user: sqlite3.Row, agent_id: int, reason: str = "") -> dict:
    """사고가 의심되면 즉시 멈춘다(백서 Ch07 "비타협 하한선") — 실행 중인 모든 경로(대화·업무·팀·파이프라인)가
    다음 호출부터 막힌다. 구성원 누구나 멈출 수 있고 사유는 나중에 적어도 된다(2026-12-19, ACC-04 — "정지 버튼은 어떤 경우에도
    막지 않는다"). 사유가 비어 있으면 책임자에게(없으면 관리자에게) 이유를 적어 달라는 카드가 간다(`add_halt_reason`)."""
    a = _agent(conn, agent_id)
    # 멈춘 뒤에는 다른 사람이 24시간 안에 재확인한다(`cross_check`).
    if not can_halt(conn, user, a):
        raise PermissionError("열람자는 긴급정지할 수 없습니다")
    if a["status"] != "active":
        raise ValueError("실행 중(활성)인 에이전트만 긴급정지할 수 있습니다")
    conn.execute("UPDATE agent_pool SET status = 'halted' WHERE id = ?", (agent_id,))
    # 넘겨받을 사람(LCY-09) — 멈춘 에이전트에 남은 일을 대체 담당자가 인박스에서 본다(`inbox_items`).
    work = open_work(conn, agent_id)
    fallback = a["fallback_user_id"] if "fallback_user_id" in a.keys() else None
    audit.record(conn, user["id"], "agent_halted", "agent_pool", agent_id, before={"status": "active"},
                 after={"status": "halted", "reason": reason.strip()[:300], "fallback_user_id": fallback, "open_work": len(work)})
    conn.commit()
    return {"id": agent_id, "status": "halted", "handover": {"fallback_user_id": fallback, "open_work": work}}


def halts_without_reason(conn: sqlite3.Connection) -> list[dict]:
    """사유 없이 멈춘 채 아직 이유가 적히지 않은 에이전트(2026-12-19, ACC-04) — 지금 멈춰 있는 것만."""
    rows = conn.execute(
        "SELECT al.id AS halt_audit_id, al.subject_id AS agent_id, al.created_at AS at, al.after_value, u.username AS halted_by, "
        "a.owner_user_id, COALESCE(a.name, a.role_name) AS name FROM agent_pool a JOIN audit_log al ON al.id = (SELECT MAX(x.id) FROM "
        "audit_log x WHERE x.action = 'agent_halted' AND x.subject_type = 'agent_pool' AND x.subject_id = a.id) "
        "LEFT JOIN users u ON u.id = al.actor_id WHERE a.status = 'halted' AND NOT EXISTS (SELECT 1 FROM audit_log r WHERE "
        "r.action = 'agent_halt_reason_added' AND r.subject_type = 'agent_pool' AND r.subject_id = a.id AND r.id > al.id)").fetchall()
    return [{k: r[k] for k in r.keys() if k != "after_value"} for r in rows
            if not (json.loads(r["after_value"] or "{}").get("reason") or "").strip()]


def add_halt_reason(conn: sqlite3.Connection, user: sqlite3.Row, agent_id: int, reason: str) -> dict:
    """사유 없이 멈춘 정지에 이유를 덧붙인다 — 멈춘 사람·책임자·관리자·매니저가. 활동 기록은 고치지 않고 새 줄로 남긴다."""
    a = _agent(conn, agent_id)
    h = next((x for x in halts_without_reason(conn) if x["agent_id"] == agent_id), None)
    if h is None:
        raise ValueError("이유를 기다리는 긴급정지가 없습니다")
    if user["role"] not in ("admin", "manager") and user["id"] != a["owner_user_id"] and user["username"] != h["halted_by"]:
        raise PermissionError("멈춘 사람·책임자나 관리자·매니저가 이유를 적습니다")
    if not reason.strip():
        raise ValueError("이유를 적으세요")
    audit.record(conn, user["id"], "agent_halt_reason_added", "agent_pool", agent_id,
                 after={"reason": reason.strip()[:300], "halt_audit_id": h["halt_audit_id"]})
    conn.commit()
    return {"id": agent_id, "halt_audit_id": h["halt_audit_id"], "reason": reason.strip()[:300]}


# ---------------------------------------------------------------- 대체 담당자·정지 훈련(LCY-09, 2026-12-17)
# 백서 9장 — 정지는 "멈출 수 있다"로 끝나지 않는다. 멈춘 동안 그 일을 누가 받는지 미리 정해 두고(대체 담당자), 실제로
# 멈추면 막히는지를 평소에 훈련한다(정지 요청 → 실행 차단 확인까지 걸린 시간). 훈련은 실제 정지와 같은 상태 전환·같은
# 실행 검사(`agent_runtime.ensure_runnable`)를 거친 뒤 곧바로 원래 상태로 되돌린다 — 운영을 멈추지 않는다.
DRILL_DAYS = 90


def open_work(conn: sqlite3.Connection, agent_id: int) -> list[dict]:
    """이 에이전트에 배정돼 아직 끝나지 않은 일(요청·확정된 배정)."""
    return [dict(r) for r in conn.execute(
        "SELECT a.id AS assignment_id, a.task_id, t.role_name, b.id AS brief_id FROM assignments a JOIN tasks t ON t.id = a.task_id "
        "JOIN briefs b ON b.id = t.brief_id WHERE a.resource_type = 'agent' AND a.resource_id = ? AND a.status IN ('requested', 'confirmed') "
        "ORDER BY a.id LIMIT 20", (agent_id,))]


def set_fallback(conn: sqlite3.Connection, user: sqlite3.Row, agent_id: int, fallback_user_id: int | None) -> dict:
    """대체 담당자 지정 — 관리자나 책임자가. 쓰는 중인 계정(열람자 아님)만."""
    a = _agent(conn, agent_id)
    if user["role"] != "admin" and a["owner_user_id"] != user["id"]:
        raise PermissionError("대체 담당자는 관리자나 책임자가 정합니다")
    if fallback_user_id is not None and not can_own(conn, fallback_user_id):
        raise ValueError("대체 담당자는 쓰는 중인 계정(열람자 제외)이어야 합니다")
    conn.execute("UPDATE agent_pool SET fallback_user_id = ? WHERE id = ?", (fallback_user_id, agent_id))
    audit.record(conn, user["id"], "agent_fallback_set", "agent_pool", agent_id,
                 before={"fallback_user_id": a["fallback_user_id"]}, after={"fallback_user_id": fallback_user_id})
    conn.commit()
    return {"id": agent_id, "fallback_user_id": fallback_user_id}


def save_ops_note(conn: sqlite3.Connection, user: sqlite3.Row, agent_id: int, note: str, stop_minutes: float | None,
                   workforce_impact: bool | None = None) -> dict:
    """인계 메모 한 칸과 사람이 알아채고 멈추기까지 걸린 시간(분)(ACC-08·LCY-09, 2026-12-19) — 관리자나 책임자가. 정지 훈련이 재는 것은
    상태가 바뀌는 시간(ms)이라, 사람 쪽 시간은 직접 재서 적는다. 사람이 하던 반복 업무를 넘겨받았다는 표시(LCY-05·PPL-11, 2026-12-20)도
    같이 적는다 — 켜면 재인증 주기가 분기로 당겨진다(`exposure`)."""
    a = _agent(conn, agent_id)
    if user["role"] != "admin" and a["owner_user_id"] != user["id"]:
        raise PermissionError("인계 메모는 관리자나 책임자가 적습니다")
    if stop_minutes is not None and not 0 < stop_minutes <= 10_080:
        raise ValueError("멈추는 데 걸린 시간은 0보다 크고 10080분(7일) 이하로 적으세요")
    text = (note or "").strip()[:3000] or None
    impact = bool(a["workforce_impact"]) if workforce_impact is None else workforce_impact
    if (text, stop_minutes, impact) != (a["ops_note"], a["stop_minutes"], bool(a["workforce_impact"])):
        if stop_minutes != a["stop_minutes"]:
            conn.execute("UPDATE agent_pool SET stop_minutes = ?, stop_measured_at = CASE WHEN ? IS NULL THEN NULL ELSE datetime('now') END WHERE id = ?",
                         (stop_minutes, stop_minutes, agent_id))
        conn.execute("UPDATE agent_pool SET ops_note = ?, workforce_impact = ? WHERE id = ?", (text, int(impact), agent_id))
        audit.record(conn, user["id"], "agent_ops_note_saved", "agent_pool", agent_id,
                     before={"ops_note": a["ops_note"], "stop_minutes": a["stop_minutes"], "workforce_impact": bool(a["workforce_impact"])},
                     after={"ops_note": text, "stop_minutes": stop_minutes, "workforce_impact": impact})
        conn.commit()
    return {"id": agent_id, "ops_note": text, "stop_minutes": stop_minutes, "workforce_impact": impact}


CONCENTRATION_MIN_AGENTS = 3


def concentration(conn: sqlite3.Connection, days: int = 90) -> dict | None:
    """한 사람이 배치 에이전트 대부분(절반 초과)의 책임자인가(ACC-08, 2026-12-19). 배치 = 운영 중이고 '관찰만'이 아니며 최근 90일에
    결과물을 낸 것 — 깔려만 있는 기본 에이전트는 세지 않는다. 대신할 사람이나 인계 메모가 없는 것을 함께 돌려준다."""
    rows = conn.execute(
        "SELECT a.id, COALESCE(a.name, a.role_name) AS name, a.owner_user_id, a.fallback_user_id, a.ops_note, u.username FROM agent_pool a "
        "LEFT JOIN users u ON u.id = a.owner_user_id WHERE a.status = 'active' AND a.autonomy != 'shadow' AND EXISTS (SELECT 1 FROM deliverables d "
        "WHERE d.author_type = 'agent' AND d.author_id = a.id AND d.created_at >= datetime('now', ?))", (f"-{int(days)} days",)).fetchall()
    if len(rows) < CONCENTRATION_MIN_AGENTS:
        return None
    by_owner: dict[int, list] = {}
    for r in rows:
        if r["owner_user_id"] is not None:
            by_owner.setdefault(r["owner_user_id"], []).append(r)
    mine = max(by_owner.values(), key=len, default=[])
    if len(mine) * 2 <= len(rows):
        return None
    return {"owner": mine[0]["username"], "owned": len(mine), "total": len(rows),
            "unprepared": [{"agent_id": r["id"], "name": r["name"], "no_fallback": not r["fallback_user_id"], "no_note": not r["ops_note"]}
                           for r in mine if not (r["fallback_user_id"] and r["ops_note"])]}


def ensure_runnable(agent, allow_inactive: bool = False) -> None:
    """실행해도 되는 상태인가 — 아니면 PermissionError. 실제 실행(`agent_runtime.execute_agent`)과 정지 훈련이 같은
    검사를 쓴다(같은 검사여야 "정지하면 실제로 막히는지" 훈련이 의미 있다)."""
    if agent["status"] == "halted":
        raise PermissionError("agent_halted")
    if agent["status"] != "active" and not (allow_inactive and agent["status"] != "deprecated"):
        raise PermissionError("agent_not_active")


def halt_drill(conn: sqlite3.Connection, user: sqlite3.Row, agent_id: int) -> dict:
    """정지 훈련 — 정지 상태로 바꾸고, 실제 실행 검사가 막는지 확인하고, 원래대로 되돌린다. 걸린 시간을 남긴다."""
    import time

    a = _agent(conn, agent_id)
    if user["role"] not in ("admin", "manager") and a["owner_user_id"] != user["id"]:
        raise PermissionError("정지 훈련은 관리자·매니저나 책임자가 합니다")
    if a["status"] != "active":
        raise ValueError("운영 중(활성)인 에이전트만 훈련할 수 있습니다")
    started = time.monotonic()
    conn.execute("UPDATE agent_pool SET status = 'halted' WHERE id = ? AND status = 'active'", (agent_id,))
    conn.commit()
    try:
        ensure_runnable(_agent(conn, agent_id))
        blocked = False
    except PermissionError:
        blocked = True
    elapsed_ms = int((time.monotonic() - started) * 1000)
    conn.execute("UPDATE agent_pool SET status = 'active' WHERE id = ? AND status = 'halted'", (agent_id,))
    fallback = a["fallback_user_id"]
    audit.record(conn, user["id"], "agent_halt_drill", "agent_pool", agent_id,
                 after={"blocked": blocked, "elapsed_ms": elapsed_ms, "fallback_user_id": fallback, "open_work": len(open_work(conn, agent_id))})
    conn.commit()
    return {"id": agent_id, "blocked": blocked, "elapsed_ms": elapsed_ms, "fallback_user_id": fallback}


def drill_report(conn: sqlite3.Connection, days: int = DRILL_DAYS) -> dict:
    """분기 리뷰용 — 최근 훈련과, 자동 실행인데 훈련 기록·대체 담당자가 없는 에이전트."""
    drills = [{"agent_id": r["subject_id"], "name": r["name"], "at": r["created_at"], **json.loads(r["after_value"] or "{}")}
              for r in conn.execute(
                  "SELECT l.subject_id, l.created_at, l.after_value, COALESCE(p.name, p.role_name) AS name FROM audit_log l "
                  "LEFT JOIN agent_pool p ON p.id = l.subject_id WHERE l.action = 'agent_halt_drill' AND l.subject_type = 'agent_pool' "
                  "AND l.created_at >= datetime('now', ?) ORDER BY l.id DESC", (f"-{days} days",))]
    drilled = {d["agent_id"] for d in drills}
    autos = conn.execute("SELECT id, COALESCE(name, role_name) AS name, fallback_user_id, stop_minutes FROM agent_pool "
                         "WHERE status = 'active' AND autonomy = 'auto'").fetchall()
    return {"drills": drills[:30],
            "undrilled": [{"agent_id": r["id"], "name": r["name"]} for r in autos if r["id"] not in drilled],
            "no_fallback": [{"agent_id": r["id"], "name": r["name"]} for r in autos if not r["fallback_user_id"]],
            # 사람이 알아채고 멈추기까지 — 적은 값과, 자동 실행인데 재지 않은 것(LCY-09, 2026-12-19)
            "stop_times": [dict(r) for r in conn.execute(
                "SELECT id AS agent_id, COALESCE(name, role_name) AS name, stop_minutes, stop_measured_at FROM agent_pool "
                "WHERE stop_minutes IS NOT NULL AND status != 'deprecated' ORDER BY stop_minutes DESC LIMIT 30")],
            "no_stop_time": [{"agent_id": r["id"], "name": r["name"]} for r in autos if r["stop_minutes"] is None]}


def halt_by_role(conn: sqlite3.Connection, user: sqlite3.Row, role_name: str, reason: str) -> list[dict]:
    """같은 역할명(같은 '종류')의 활성 에이전트 전체를 한 번에 — 복제본 여럿이 같은 사고를 낼 때."""
    ids = [r[0] for r in conn.execute("SELECT id FROM agent_pool WHERE role_name = ? AND status = 'active'", (role_name,))]
    return [halt(conn, user, aid, reason) for aid in ids]


def resume(conn: sqlite3.Connection, user: sqlite3.Row, agent_id: int, reason: str = "") -> dict:
    """긴급정지 해제 — 다시 자동으로 실행되게 하는 쪽이라 등급 올리기와 같이 관리자만, 책임자 본인은 안 된다(ACC-03)."""
    a = _agent(conn, agent_id)
    if a["status"] != "halted":
        raise ValueError("긴급정지 상태가 아닙니다")
    if user["role"] != "admin":
        raise PermissionError("긴급정지 해제는 관리자만 할 수 있습니다")
    _guard_self_signing(conn, user, a, "정지 해제", reason)
    conn.execute("UPDATE agent_pool SET status = 'active' WHERE id = ?", (agent_id,))
    audit.record(conn, user["id"], "agent_resumed", "agent_pool", agent_id, before={"status": "halted"}, after={"status": "active"})
    conn.commit()
    return {"id": agent_id, "status": "active"}


def deprecate(conn: sqlite3.Connection, user: sqlite3.Row, agent_id: int, reason: str = "") -> dict:
    """퇴역(오프보딩) — 관리자가, 책임자 본인은 아닌 사람이(ACC-03). 기록은 지우지 않고 상태만 바꾼다(LCY-08)."""
    a = _agent(conn, agent_id)
    if user["role"] != "admin":
        raise PermissionError("퇴역은 관리자만 할 수 있습니다")
    _guard_self_signing(conn, user, a, "퇴역", reason)
    conn.execute("UPDATE agent_pool SET status = 'deprecated', level_pending = NULL, level_pending_by = NULL WHERE id = ?", (agent_id,))
    audit.record(conn, user["id"], "agent_deprecated", "agent_pool", agent_id, before={"status": a["status"]},
                 after={"status": "deprecated", **({"reason": reason.strip()[:300]} if reason.strip() else {})})
    conn.commit()
    return {"id": agent_id, "status": "deprecated"}


# ---------------------------------------------------------------- 이중 확인 체계 확장(3.2, 2026-12-16, 백서 Ch07·Ch09)
# 백서의 "에이전트 매니저 1차 ↔ 포트폴리오 오너 2차" 교차검증 패턴을, 이미 구현된 결재 비대칭 구조에 더해 킬스위치
# 발동(halt)·분기 재인증 강등(requalified_failed)에도 적용한다 — 한쪽이 발동하면 24시간 안에 **발동한 사람과 다른
# 사람**이 재확인한다. 막는 게이트가 아니라(이미 멈췄으니 막을 필요가 없다) 놓치지 않게 알리는 신호다(분기 리뷰 3.4).
CROSS_CHECK_ACTIONS = ("agent_halted", "agent_requalified_failed")
CROSS_CHECK_HOURS = 24


def cross_check(conn: sqlite3.Connection, user: sqlite3.Row, agent_id: int, action: str) -> dict:
    if action not in CROSS_CHECK_ACTIONS:
        raise ValueError("cross_check_action_unknown")
    original = conn.execute(
        "SELECT id, actor_id FROM audit_log WHERE action = ? AND subject_type = 'agent_pool' AND subject_id = ? "
        "ORDER BY id DESC LIMIT 1", (action, agent_id)).fetchone()
    if original is None:
        raise LookupError("cross_check_nothing_to_confirm")
    if original["actor_id"] == user["id"]:
        raise PermissionError("발동한 사람과 다른 사람이 재확인해야 합니다")
    # 실측(2027-01-02) — 인박스 카드는 재확인 즉시 사라져 보통 두 번 누를 일이 없지만, API를 직접 두 번 부르면
    # 감사로그에 같은 재확인이 중복 적재됐다(기능엔 영향 없어도 조사 시 혼란을 준다).
    if conn.execute("SELECT 1 FROM audit_log WHERE action = 'agent_action_cross_checked' AND subject_id = ? "
                    "AND json_extract(after_value, '$.original_audit_id') = ?", (agent_id, original["id"])).fetchone():
        raise ValueError("이미 재확인됐습니다")
    audit.record(conn, user["id"], "agent_action_cross_checked", "agent_pool", agent_id,
                after={"checked_action": action, "original_audit_id": original["id"]})
    conn.commit()
    return {"id": agent_id, "cross_checked": action}


def overdue_cross_checks(conn: sqlite3.Connection, hours: int = CROSS_CHECK_HOURS, days: int = 30) -> list[dict]:
    """발동 24시간이 지나도록 다른 사람이 재확인하지 않은 킬스위치·재인증 강등 — 아직 그 상태가 그대로인 것만."""
    rows = conn.execute(
        "SELECT al.id, al.action, al.subject_id AS agent_id, al.actor_id, al.created_at, al.after_value, "
        "COALESCE(a.name, a.role_name) AS name, a.status, a.autonomy "
        "FROM audit_log al JOIN agent_pool a ON a.id = al.subject_id "
        f"WHERE al.action IN ({','.join('?' * len(CROSS_CHECK_ACTIONS))}) "  # noqa: S608
        "AND al.created_at <= datetime('now', ?) AND al.created_at >= datetime('now', ?) "
        "ORDER BY al.id DESC", (*CROSS_CHECK_ACTIONS, f"-{hours} hours", f"-{days} days")).fetchall()
    out = []
    for r in rows:
        if r["action"] == "agent_halted" and r["status"] != "halted":
            continue  # 이미 재개됐으면 재확인할 필요 없음
        if r["action"] == "agent_requalified_failed" and r["autonomy"] != json.loads(r["after_value"] or "{}").get("autonomy", "review"):
            continue  # 이미 다시 올라갔으면
        checked = conn.execute(
            "SELECT 1 FROM audit_log WHERE action = 'agent_action_cross_checked' AND subject_id = ? "
            "AND json_extract(after_value, '$.original_audit_id') = ?", (r["agent_id"], r["id"])).fetchone()
        if checked is None:
            out.append({"audit_id": r["id"], "action": r["action"], "agent_id": r["agent_id"],
                       "actor_id": r["actor_id"], "name": r["name"], "at": r["created_at"]})
    return out


# ---------------------------------------------------------------- 분기 재인증(2.4, 2026-12-16, 백서 Ch09)
# 자동 실행 등급으로 한 번 올리면 그 뒤로는 다시 보지 않았다 — 성적이 나빠져도 등급은 그대로였다. 분기(90일)마다
# `evidence()`로 다시 보고, 기준에 못 미치면 "검토 후 사용"으로 자동 강등하며 책임자(없으면 admin)의 인박스에 알린다.
# 올리기와 달리 내리기라 책임자도 할 수 있는 권한 수준이지만, 이건 사람이 누른 게 아니라 자동화 루프(`automation.tick`)가
# 하는 일이라 `set_level()`의 사람 권한 검사를 거치지 않고 바로 상태를 바꾼다(그 자체가 "안전한 쪽으로" 자동 강등이다).
# 2026-12-19(부합도 개선 3-2, LCY-05) — 위험한 업무(`exposure`)는 분기, 나머지는 반기. '검토 후 사용'도 보고, 떨어지면 '관찰만'으로 내린다.
REQUALIFY_DAYS, REQUALIFY_DAYS_LOW = 90, 180
_DEMOTE_TO = {"auto": "review", "review": "shadow"}


def exposure(conn: sqlite3.Connection, agent_id: int) -> list[str]:
    """이 에이전트가 위험한 업무를 하나(운영 표준 축③-a·③-b·되돌리기 어려운 결과·인력 영향) — 해당하는 까닭. 없으면 빈 목록.
    고위험 등급, 이 역할이 맡은 파이프라인의 분야(법무·인사·재무)·자동화된 결정, 고객이 보낸 요청으로 시작하는 파이프라인으로 가린다."""
    from hair_platform import approval_assist, automated_decisions

    a = _agent(conn, agent_id)
    out = ["고위험"] if a["risk_tier"] == "high" else []
    tpls = {r["id"]: r["domain"] for r in conn.execute(
        "SELECT DISTINCT t.id, t.domain FROM pipeline_templates t JOIN pipeline_stages s ON s.pipeline_template_id = t.id "
        "LEFT JOIN pipeline_stage_agents sa ON sa.stage_id = s.id WHERE t.is_active = 1 AND ? IN (s.lead_role_name, sa.role_name)",
        (a["role_name"],))}
    if any(d in approval_assist.HIGH_RISK_DOMAINS for d in tpls.values()):
        out.append("법무·인사·재무 업무")
    if tpls.keys() & automated_decisions.flagged_templates(conn):
        out.append("자동화된 결정")
    # 메일뿐 아니라 웹훅으로 들어오는 고객 요청도 '고객 응대'로 본다(LCY-05, 2026-12-20) — 채널이 아니라 고객이 직접
    # 보낸 요청인지가 기준이다.
    if tpls.keys() & {r[0] for r in conn.execute(
            "SELECT action_template_id FROM inbound_triggers WHERE source IN ('mail', 'webhook') AND is_active = 1")}:
        out.append("고객 응대")
    if a["workforce_impact"]:  # 사람이 하던 반복 업무를 넘겨받았다고 책임자·관리자가 표시함(LCY-05·PPL-11, 2026-12-20)
        out.append("인력 영향")
    return out


def requalify_days(conn: sqlite3.Connection, agent_id: int) -> int:
    return REQUALIFY_DAYS if exposure(conn, agent_id) else REQUALIFY_DAYS_LOW


def _fallback_admin(conn: sqlite3.Connection) -> int | None:
    row = conn.execute("SELECT id FROM users WHERE is_active = 1 AND role = 'admin' ORDER BY id LIMIT 1").fetchone()
    return row[0] if row else None


def due_for_requalification(conn: sqlite3.Connection) -> list[int]:
    """재인증할 때가 된 에이전트. 자동 실행은 한 번도 안 했으면 바로, '검토 후 사용'은 첫 결과물부터 한 주기가 지나고 그 사이 결재한
    결과물이 판단할 만큼(`REWORK_MIN_DECIDED`건) 쌓였을 때만 — 쓰지 않는 에이전트를 통과시키면 그 기록이 인력 결정의 근거(PPL-01)가 된다."""
    from hair_platform import agent_changes

    try:
        rows = conn.execute(
            "SELECT id, autonomy, last_requalified_at, julianday('now') - julianday(COALESCE(last_requalified_at, CASE WHEN autonomy = 'review' THEN "
            "(SELECT MIN(created_at) FROM deliverables WHERE author_type = 'agent' AND author_id = agent_pool.id AND status IN ('approved', 'rejected')) "
            "END)) AS age FROM agent_pool WHERE status = 'active' AND (autonomy = 'auto' OR (autonomy = 'review' AND probation_since IS NULL))").fetchall()
    except sqlite3.OperationalError:
        return []
    out = []
    for r in rows:
        if r["autonomy"] == "auto" and r["last_requalified_at"] is None:
            out.append(r["id"])
        elif r["age"] is not None and r["age"] >= REQUALIFY_DAYS:
            days = requalify_days(conn, r["id"])
            if r["age"] >= days and (r["autonomy"] == "auto" or
                                     agent_changes.rework(conn, r["id"], days)["decided"] >= agent_changes.REWORK_MIN_DECIDED):
                out.append(r["id"])
    return out


# 재인증에서 더 보는 것(2026-12-17, 운영 표준 LCY-05 — 재작업률·표본 검토 결과·드리프트 점검). 드리프트는 `evidence()`의
# '바뀐 뒤 재점검'이 이미 본다. 표본 검토의 허용 오류율은 수습 기준(30건 무오류 ≈ 허용 오류율 10%)과 맞춘다.
SAMPLE_MAX_ERROR_RATE = 0.1


def sample_review(conn: sqlite3.Connection, agent_id: int, days: int = 90) -> dict:
    """표본 사후 검토(자동 승인 대신 사람에게 보낸 낮은 위험 건) 가운데 이 에이전트가 쓴 결과물의 결정."""
    try:
        rows = conn.execute(
            "SELECT ar.decided FROM approval_recommendations ar JOIN pipeline_run_stages rs ON rs.id = ar.run_stage_id "
            "JOIN deliverables d ON d.id = rs.deliverable_id WHERE ar.sampled = 1 AND ar.decided IS NOT NULL "
            "AND d.author_type = 'agent' AND d.author_id = ? AND ar.created_at >= datetime('now', ?)",
            (agent_id, f"-{days} days")).fetchall()
    except sqlite3.OperationalError:
        rows = []
    rejected = sum(1 for r in rows if r[0] != "approved")
    return {"decided": len(rows), "rejected": rejected, "error_rate": round(rejected / len(rows), 3) if rows else None}


def requalification_checks(conn: sqlite3.Connection, agent_id: int) -> list[dict]:
    """재인증에서만 보는 항목 — 이번 주기(분기나 반기)의 재작업률과 표본 검토 오류율."""
    from hair_platform import agent_changes

    days = requalify_days(conn, agent_id)
    q = agent_changes.rework(conn, agent_id, days)
    s = sample_review(conn, agent_id, days)
    return [
        {"label": f"재작업률(이번 {'분기' if days == REQUALIFY_DAYS else '반기'})", "ok": not agent_changes.too_much_rework(q),
         "now": "결정 없음" if q["rework_rate"] is None else f"{q['rework_rate']:.0%}(결정 {q['decided']}건)",
         "need": f"{agent_changes.REWORK_RATE_THRESHOLD:.0%} 이하(결정 {agent_changes.REWORK_MIN_DECIDED}건 이상일 때 판단)",
         "rank": 1, "required": True},
        {"label": "표본 사후 검토", "ok": s["error_rate"] is None or s["error_rate"] <= SAMPLE_MAX_ERROR_RATE,
         "now": "표본 없음" if s["error_rate"] is None else f"오류 {s['rejected']}/{s['decided']}건",
         "need": f"오류율 {SAMPLE_MAX_ERROR_RATE:.0%} 이하", "rank": 1, "required": True},
    ]


def requalified_without_demotion(conn: sqlite3.Connection, agent_id: int) -> dict:
    """분기 재인증을 강등 없이 한 번 이상 통과했는지(2026-12-17, 운영 표준 PPL-01) — 통과 기록이 있고, 가장 최근 재인증 결과가
    통과여야 한다(통과 뒤에 떨어졌으면 미충족)."""
    rows = conn.execute("SELECT action, created_at FROM audit_log WHERE subject_type = 'agent_pool' AND subject_id = ? "
                        "AND action IN ('agent_requalified_passed', 'agent_requalified_failed') ORDER BY created_at DESC, id DESC",
                        (agent_id,)).fetchall()
    passed = sum(1 for r in rows if r["action"] == "agent_requalified_passed")
    latest = rows[0]["action"] if rows else None
    return {"passed": passed, "ok": passed >= 1 and latest == "agent_requalified_passed",
            "last_at": rows[0]["created_at"] if rows else None}


def run_requalification(conn: sqlite3.Connection) -> list[dict]:
    """자동화 루프에서 주기마다 — 통과하면 시각만 갱신, 못 미치면 한 단계 내린다(자동 실행 → 검토 후 사용 → 관찰만).
    자동 실행은 `evidence()`(승인률·반복 벤치마크·보안·드리프트 등)와 `requalification_checks()`(재작업률·표본 검토)를 함께 보고, '검토 후
    사용'은 뒤의 둘만 본다. 다만 바뀐 뒤 테스트를 다시 돌리지 않았으면 통과도 강등도 하지 않고 기한이 지난 채로 둔다 — 점검을 안 한 것이지
    성적이 나쁜 것이 아니고, 사람이 매번 확인하고 있다."""
    results = []
    for agent_id in due_for_requalification(conn):
        a = _agent(conn, agent_id)
        actor_id = a["owner_user_id"] if can_own(conn, a["owner_user_id"]) else _fallback_admin(conn)
        if actor_id is None:
            continue  # 알릴 사람이 없으면 이번 차례는 건너뛴다(다음 차례에 다시 시도)
        extra = requalification_checks(conn, agent_id)
        level = a["autonomy"]
        checks = (evidence(conn, agent_id) if level == "auto" else {"checks": [], "ready": True})
        ready = checks["ready"] and all(c["ok"] for c in extra)
        if ready and level == "review" and drift(conn, agent_id)["needed"]:
            continue
        conn.execute("UPDATE agent_pool SET last_requalified_at = datetime('now') WHERE id = ?", (agent_id,))
        if ready:
            audit.record(conn, actor_id, "agent_requalified_passed", "agent_pool", agent_id, after={c["label"]: c["now"] for c in extra})
        else:
            short = _short({"checks": checks["checks"] + extra})
            conn.execute("UPDATE agent_pool SET autonomy = ?, level_pending = NULL, level_pending_by = NULL WHERE id = ?", (_DEMOTE_TO[level], agent_id))
            audit.record(conn, actor_id, "agent_requalified_failed", "agent_pool", agent_id,
                         before={"autonomy": level}, after={"autonomy": _DEMOTE_TO[level], "short": short})
            results.append({"agent_id": agent_id, "name": a["name"] or a["role_name"], "short": short})
        conn.commit()
    return results


def set_level(conn: sqlite3.Connection, user: sqlite3.Row, agent_id: int, level: str, reason: str = "") -> dict:
    a = _agent(conn, agent_id)
    if level not in LEVELS:
        raise ValueError("없는 등급입니다")
    up = _RANK[level] > _RANK.get(a["autonomy"], 0)
    if up and user["role"] != "admin":
        raise PermissionError("자율 등급은 관리자만 올릴 수 있습니다")
    if not up and not can_lower(conn, user, a):
        raise PermissionError("열람자는 등급을 내릴 수 없습니다")
    short: list[str] = []
    ev: dict | None = None
    if up and level == "auto":
        # 자동 실행은 운영(활성) 상태에서만(2026-12-17, LCY-04) — 온보딩 전에 미리 올려 두면 승인하는 순간 바로 자동으로 돈다.
        if a["status"] != "active":
            raise ValueError("운영 중(활성)인 에이전트만 자동 실행으로 올릴 수 있습니다 — 먼저 온보딩을 승인하세요")
        if not can_own(conn, a["owner_user_id"]):  # 사유로도 넘을 수 없다(ACC-02, 2026-12-19)
            raise ValueError("책임자가 없는 에이전트는 자동 실행으로 올릴 수 없습니다 — 먼저 책임자(쓰는 중인 계정)를 정하세요")
        p = probation(conn, agent_id)
        if p["active"]:
            raise ValueError(f"수습 중인 에이전트는 자동 실행으로 올릴 수 없습니다 — 사람이 결재한 결과물 연속 {p['need']}건 무오류 뒤 "
                             f"수습을 끝내세요(지금 {p['streak']}건)")
        ev = evidence(conn, agent_id)
        short = _short(ev)
        if short and not reason.strip():
            raise ValueError("아직 기준에 못 미칩니다(" + ", ".join(short) + ") — 그래도 올리려면 이유를 적으세요")
    # 두 번째 서명(2026-12-17, ACC-03·EVD-02) — 책임자 본인이 올리거나, 강한 증거가 모자란데 이유만으로 올릴 때는 바로
    # 적용하지 않고 다른 관리자(요청자·책임자가 아닌)가 확인해야 끝난다. 다른 관리자가 없으면 이유를 받아 예외로 남긴다.
    if up and (a["owner_user_id"] == user["id"] or short):
        if other_admins(conn, user["id"], a["owner_user_id"]):
            conn.execute("UPDATE agent_pool SET level_pending = ?, level_pending_by = ? WHERE id = ?", (level, user["id"], agent_id))
            audit.record(conn, user["id"], SECOND_SIGNER, "agent_pool", agent_id,
                         after={"level": level, "reason": reason.strip()[:300], "short": short, "self": a["owner_user_id"] == user["id"]})
            conn.commit()
            return {"id": agent_id, "autonomy": a["autonomy"], "pending": level, "needs": "other_admin"}
        # 다른 관리자가 없다(ACC-07, 2026-12-19) — 고위험이고 책임자가 따로 있으면 아래에서 그 책임자가 두 번째 사람이 된다.
        # 그것도 아니면 혼자 정하는 셈이라, 한 칸씩만 올리고 하루 뒤 본인이 다시 확인해야 적용한다.
        if a["risk_tier"] == "high" and a["owner_user_id"] and a["owner_user_id"] != user["id"]:
            audit.record(conn, user["id"], SELF_SIGNED, "agent_pool", agent_id, after={"action": "기준 미달 상향", "reason": reason.strip()[:300], "short": short})
        else:
            return _request_self_recheck(conn, user, a, level, reason, short, ev)
    # 리스크 등급별 게이트(5.2, 2026-12-16) — 고위험 에이전트는 admin 혼자 올릴 수 없다. 책임자가 있고 admin
    # 본인이 책임자가 아니면, 바로 올리지 않고 대기시킨 뒤 책임자가 `confirm_pending_level()`로 확인해야 끝난다
    # (책임자 본인이 올리는 경우는 위의 두 번째 서명으로 이미 다른 관리자에게 갔다 — ACC-03).
    if up and a["risk_tier"] == "high" and a["owner_user_id"] and a["owner_user_id"] != user["id"]:
        conn.execute("UPDATE agent_pool SET level_pending = ?, level_pending_by = ? WHERE id = ?", (level, user["id"], agent_id))
        audit.record(conn, user["id"], "agent_level_pending_owner_confirm", "agent_pool", agent_id,
                     after={"level": level, "reason": reason.strip()[:300]})
        conn.commit()
        return {"id": agent_id, "autonomy": a["autonomy"], "pending": level}
    conn.execute("UPDATE agent_pool SET autonomy = ?, level_pending = NULL, level_pending_by = NULL WHERE id = ?", (level, agent_id))
    # 등급 하향은 누구나 되지만, 책임자·관리자·매니저가 아닌 사람이 내렸으면 사후에 책임자에게 알린다(ACC-04, 2026-12-20).
    notify = not up and user["role"] not in ("admin", "manager") and a["owner_user_id"] != user["id"]
    audit.record(conn, user["id"], "agent_autonomy_changed", "agent_pool", agent_id,
                 before={"autonomy": a["autonomy"]}, after={"autonomy": level, "reason": reason.strip()[:300], **({"notify_owner": True} if notify else {})})
    conn.commit()
    return {"id": agent_id, "autonomy": level}


def levels_lowered_by_others(conn: sqlite3.Connection, days: int = 7) -> list[dict]:
    """책임자·관리자·매니저가 아닌 사람이 등급을 내린 것(ACC-04, 2026-12-20) — "사후에 알린다"의 그 알림. 최근 N일, 확인하면 숨긴다."""
    out = []
    for r in conn.execute(
        "SELECT l.id, l.subject_id AS agent_id, l.created_at AS at, l.after_value, u.username AS by_user, "
        "COALESCE(a.name, a.role_name) AS name, a.owner_user_id FROM audit_log l JOIN agent_pool a ON a.id = l.subject_id "
        "LEFT JOIN users u ON u.id = l.actor_id WHERE l.action = 'agent_autonomy_changed' AND l.subject_type = 'agent_pool' "
        "AND l.created_at >= datetime('now', ?)", (f"-{int(days)} days",)).fetchall():
        after = json.loads(r["after_value"] or "{}")
        if after.get("notify_owner"):
            out.append({"agent_id": r["agent_id"], "name": r["name"], "owner_user_id": r["owner_user_id"], "at": r["at"],
                        "by": r["by_user"], "level": after.get("autonomy")})
    return out


def _request_self_recheck(conn: sqlite3.Connection, user: sqlite3.Row, a: sqlite3.Row, level: str, reason: str, short: list[str],
                           ev: dict | None = None) -> dict:
    """관리자가 혼자일 때의 등급 상향 요청(ACC-07) — 되돌리기 어려운 결과를 내는 고위험 에이전트는 자동 실행으로 올리지 않는다."""
    if level == "auto" and a["risk_tier"] == "high":
        raise ValueError("고위험 에이전트는 관리자 혼자 자동 실행으로 올릴 수 없습니다 — 다른 관리자가 있어야 합니다")
    if _RANK[level] - _RANK.get(a["autonomy"], 0) > 1:
        nxt = next(k for k, r in _RANK.items() if r == _RANK.get(a["autonomy"], 0) + 1)
        raise ValueError(f"관리자가 혼자일 때는 한 번에 한 단계만 올릴 수 있습니다 — 먼저 '{LEVELS[nxt]}'(으)로 올리세요")
    # 증거 위계 1~3순위(사람의 승인률·반복 벤치마크·보안 테스트)가 모두 없으면, 관리자가 혼자라도 사유만으로는 못 넘는다
    # (EVD-02, 2026-12-20 — 한 칸·하루 뒤 재확인은 증거 없음을 면제하지 않는다).
    if ev is not None:
        failing_ranks = {c["rank"] for c in ev["checks"] if c["required"] and c["rank"] in (1, 2, 3) and not c["ok"]}
        if failing_ranks == {1, 2, 3}:
            raise ValueError("증거(사람의 승인률·반복 벤치마크·보안 테스트) 가운데 하나도 없습니다 — "
                             "관리자가 혼자여도 이유만으로는 올릴 수 없습니다. 먼저 하나라도 채우세요")
    if not reason.strip():
        raise ValueError(f"다른 관리자가 없어 혼자 올립니다 — 이유를 적으세요({SELF_RECHECK_HOURS}시간 뒤 다시 확인하면 적용됩니다)")
    conn.execute("UPDATE agent_pool SET level_pending = ?, level_pending_by = ? WHERE id = ?", (level, user["id"], a["id"]))
    audit.record(conn, user["id"], SELF_RECHECK, "agent_pool", a["id"], after={"level": level, "reason": reason.strip()[:300], "short": short})
    conn.commit()
    return {"id": a["id"], "autonomy": a["autonomy"], "pending": level, "needs": "self_recheck", **self_recheck_state(conn, a["id"])}


def confirm_pending_level(conn: sqlite3.Connection, user: sqlite3.Row, agent_id: int) -> dict:
    """고위험 에이전트의 등급 상향을 책임자가 확인해 끝낸다(5.2). `set_level()`이 admin 단독 상향을 대기시켜 둔
    것을 여기서 적용한다 — 새 승인 로직을 만들지 않고 `level_pending` 한 쌍만 쓴다."""
    a = _agent(conn, agent_id)
    if not a["level_pending"]:
        raise ValueError("대기 중인 등급 상향이 없습니다")
    if a["level_pending"] == "auto":  # 요청한 뒤 사정이 바뀌었을 수 있다 — 확인하는 순간 다시 본다
        if a["status"] != "active":
            raise ValueError("운영 중(활성)인 에이전트만 자동 실행으로 올릴 수 있습니다")
        if not can_own(conn, a["owner_user_id"]):
            raise ValueError("책임자가 없는 에이전트는 자동 실행으로 올릴 수 없습니다 — 먼저 책임자(쓰는 중인 계정)를 정하세요")
        if probation(conn, agent_id)["active"]:
            raise ValueError("수습 중인 에이전트는 자동 실행으로 올릴 수 없습니다")
    kind = pending_kind(conn, agent_id)
    second_admin = user["role"] == "admin" and user["id"] not in (a["level_pending_by"], a["owner_user_id"])
    if kind == "other_admin" or (kind == "self_recheck" and second_admin):  # 기다리는 사이 다른 관리자가 생기면 그 사람이 바로 서명
        if not second_admin:
            raise PermissionError("요청한 사람·책임자가 아닌 다른 관리자만 확인할 수 있습니다")
        confirmed = {"confirmed_by_second_admin": True}
    elif kind == "self_recheck":
        if user["role"] != "admin" or user["id"] != a["level_pending_by"]:
            raise PermissionError("요청한 관리자만 다시 확인할 수 있습니다")
        if other_admins(conn, user["id"], a["owner_user_id"]):
            raise PermissionError("다른 관리자가 있습니다 — 그 사람이 확인해야 합니다")
        st = self_recheck_state(conn, agent_id)
        if not st["ready"]:
            raise ValueError(f"아직 확인할 수 없습니다 — 요청하고 {SELF_RECHECK_HOURS}시간이 지난 뒤(UTC {st['ready_at']}) 근거를 다시 읽고 확인하세요")
        # 혼자 정한 상향은 분기 리뷰에서 다시 본다
        audit.record(conn, user["id"], SELF_SIGNED, "agent_pool", agent_id, after={"action": "등급 상향", "reason": st["reason"], "short": st["short"]})
        confirmed = {"confirmed_by_self_recheck": True, "reason": st["reason"]}
    else:
        if a["owner_user_id"] != user["id"]:
            raise PermissionError("책임자만 확인할 수 있습니다")
        confirmed = {"confirmed_by_owner": True}
    level = a["level_pending"]
    # 실측(2027-01-02)으로 발견: 여기를 거치는 모든 상향은 증거가 모자라거나(short) 책임자 본인이 올린 경우라, 자동화
    # 루프(`automation.py`)의 다음 30초 tick이 `due_for_requalification()`에서 "auto인데 last_requalified_at이
    # NULL"로 바로 집어 `run_requalification()`의 풀 `evidence()` 기준으로 재평가해 같은 이유로 즉시 강등시켰다 —
    # 방금 사람이 확인해 적용한 예외가 사실상 무력화됐다. 이 확인 자체가 사람의 재점검이므로 지금 시각을 재인증
    # 시각으로 기록해, 다음 재평가는 정상 주기(REQUALIFY_DAYS)까지 미룬다.
    conn.execute("UPDATE agent_pool SET autonomy = ?, level_pending = NULL, level_pending_by = NULL, "
                 "last_requalified_at = datetime('now') WHERE id = ?", (level, agent_id))
    audit.record(conn, user["id"], "agent_autonomy_changed", "agent_pool", agent_id,
                 before={"autonomy": a["autonomy"]}, after={"autonomy": level, **confirmed})
    conn.commit()
    return {"id": agent_id, "autonomy": level}
