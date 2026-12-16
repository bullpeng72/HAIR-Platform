"""에이전트의 책임자·소속 부서·자율 등급(2026-12-11).

에이전트에게는 직급·상사·결재권이 없다. 대신 그 에이전트가 한 일에 책임지는 **사람**(책임자)과 비용·관리를 맡는 **소속 부서**(비우면 전사
공용)를 둔다. 책임자를 정하지 않은 에이전트(기본 에이전트)는 관리자가 책임진다.

자율 등급 — 바깥에 쓰거나 실행하는 도구(메일 보내기·파일 쓰기 등)를 어디까지 혼자 쓰나. `tool_requests.guard`가 실행 직전에 본다.
- draft(초안만): 쓰지 못한다. 글로 제안만 한다.
- shadow(관찰만, 2026-12-16, 백서 Ch07 "섀도→카나리") — draft처럼 쓰지 못하는 것은 같지만, 결과물 자체가 결재선에
  올라가지 않는다(`approvals.create_approval_chain`이 "deliverable"이고 작성자가 shadow면 결재를 만들지 않고
  `deliverables.is_shadow`만 켠다 — 실행 이력·채점은 남지만 아무도 승인/반려하지 않는다). 신규·많이 바뀐 에이전트를
  **실제 업무에 투입하되 그 결과로 아무것도 바뀌지 않는** 상태로 두고 사람이 비교해 보는 단계 — draft와 review 사이에
  둔다(등급을 올려 최종적으로 "카나리" 격인 review·auto로 보낸다).
- review(검토 후 사용): 쓸 때마다 사람이 확인한다. 새로 만든 에이전트의 기본값.
- auto(자동 실행): 도구마다 정한 설정대로. 지금까지 쓰던 에이전트는 이 등급이라 달라지지 않는다.

올리는 것은 관리자만 하고, 성적이 모자라면 이유를 적어야 한다(단, shadow는 평가 이력이 없는 게 당연한 전제라 증거
확인 없이 올릴 수 있다 — `auto`만 증거를 본다). 내리는 것은 매니저·책임자도 할 수 있다(안전한 쪽).

긴급정지(halt, 2026-12-15) — 자율 등급과는 다른 축이다. `agent_pool.status`가 'halted'면 등급과 무관하게 모든 실행
경로가 막힌다(`agent_runtime.execute_agent`). 사고가 의심되는 즉시 멈추는 비타협 안전장치라 멈추기는 등급 내리기와
같은 권한이고, 풀기(다시 '활성'으로)는 등급 올리기와 같이 관리자만 한다.

생애주기 전체(section 7, 2026-12-16, 백서 Ch09) — 발굴부터 퇴역까지 여섯 단계가 이미 구현된 조각들로 다 있다.
새 상태값이나 새 시스템을 만들지 않고, 그 조각들이 어느 단계에 해당하는지만 여기 한 곳에 모아 둔다:

1. 발굴/소싱 — `agent_pool`에 행을 만든다(`status='pending_onboarding'`). 이 시점엔 아직 `autonomy`가 뭐든 의미
   없다(실행 경로에 오르지 않았으므로).
2. 사전검증 — 반복 벤치마크(`agent_tests.list_cases`/`latest`) + 보안 레드팀(`agent_tests.security_status`,
   `STANDARD_SECURITY_CASES`) + 섀도 관찰(`autonomy='shadow'`로 실제 투입, 결재 없이 비교만). 온보딩 화면이 이
   체크리스트를 한 자리에서 보여 준다(`routes_agents.list_agent_pool`의 `latest_test`+`security_status`, 3.1).
3. 승인 게이트 — `onboard_agent`(admin 전용)가 `status`를 'active'로 바꾼다. 이게 "포트폴리오 오너 서명"이다.
4. 운영 — Gate A~G 상시 채점(`agent_evaluation`) + 분기 재인증(`evidence()`/`run_requalification`, 2.4) + 드리프트
   추적(`agent_changes.window_summary`).
5. 퇴역 심사 — 재작업률 임계로 후보를 뽑는다(`agent_changes.retirement_candidates`, 2.5) → 사람이 보고 퇴역시키면
   `deprecate_agent`로 `status='deprecated'`.
6. 긴급정지 — 위 단계 어디서든 사고가 의심되면 즉시 `halt()`로 끼어든다(퇴역을 기다리지 않는다). 발동했으면 3.2(이중
   확인)·3.5(포스트모템)가 뒤따른다.

즉 `agent_pool.status`(pending_onboarding → active → halted/deprecated)가 1·3·5·6단계를, `autonomy`
(draft→shadow→review→auto)가 2·4단계를 표현한다 — 두 축이 합쳐져 하나의 생애주기가 된다."""

from __future__ import annotations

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


def inbox_items(conn: sqlite3.Connection, role: str, user_id: int | None = None) -> list[dict]:
    """책임자의 계정이 꺼졌거나 열람자가 된 에이전트 — 관리자에게. 분기 재인증에서 떨어진 에이전트는 그 책임자에게(없으면 admin)."""
    out = []
    if role == "admin":
        rows = conn.execute("SELECT a.id, COALESCE(a.name, a.role_name) AS name FROM agent_pool a LEFT JOIN users u ON u.id = a.owner_user_id "
                            "WHERE a.owner_user_id IS NOT NULL AND a.status != 'deprecated' AND (u.id IS NULL OR u.is_active = 0 OR u.role = 'viewer')").fetchall()
        if rows:
            out.append({"type": "agent_without_owner", "agents": [r["name"] for r in rows], "ids": [r["id"] for r in rows]})
        # 이중 확인 체계(3.2, 2026-12-16) — 발동 24시간이 지나도록 다른 사람이 재확인하지 않은 킬스위치·재인증 강등.
        out += [{"type": "agent_cross_check_overdue", **c} for c in overdue_cross_checks(conn)]
        # 사고 대응 프로세스(3.5, 2026-12-16) — 포스트모템이 아직 없는 킬스위치 발동.
        from hair_platform import incident_postmortem

        out += [{"type": "incident_postmortem_missing", **m} for m in incident_postmortem.missing_postmortems(conn)]
    if role in ("admin", "manager"):
        out += [{"type": "agent_requalification_failed", **f} for f in requalification_failures(conn)
                if role == "admin" or f["actor_id"] == user_id]
    # 리스크 등급별 게이트(5.2, 2026-12-16) — 대기 중인 고위험 등급 상향은 그 책임자에게만.
    if user_id is not None:
        rows = conn.execute(
            "SELECT id, COALESCE(name, role_name) AS name, level_pending FROM agent_pool "
            "WHERE owner_user_id = ? AND level_pending IS NOT NULL", (user_id,)
        ).fetchall()
        out += [{"type": "agent_level_pending_confirm", "agent_id": r["id"], "name": r["name"], "level": r["level_pending"]}
                for r in rows]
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
            short = json.loads(r["after_value"] or "{}").get("short") or []
        except ValueError:
            short = []
        out.append({"agent_id": r["agent_id"], "name": r["name"], "actor_id": r["actor_id"], "short": short, "at": r["created_at"]})
    return out


# ---------------------------------------------------------------- 자율 등급

def level_of(conn: sqlite3.Connection, agent_id: int | None) -> str:
    """이 에이전트의 등급. 모르면 'auto'(에이전트가 하는 일이 아니다 — 도구 설정대로), 읽지 못하면 'review'(안전한 쪽)."""
    if agent_id is None:
        return "auto"
    try:
        row = conn.execute("SELECT autonomy FROM agent_pool WHERE id = ?", (agent_id,)).fetchone()
    except sqlite3.Error:
        return "review"
    return row[0] if row is not None and row[0] in LEVELS else "auto" if row is None else "review"


def evidence(conn: sqlite3.Connection, agent_id: int) -> dict:
    """자동 실행으로 올려도 되나 — 책임자·자동 평가 통과율·사람의 승인률(최근 180일)·보안 테스트."""
    from hair_platform import agent_changes, agent_evaluation, agent_tests

    a = _agent(conn, agent_id)
    score = agent_evaluation.aggregate_agent_score(conn, agent_id) or {}
    start, end = (r for r in conn.execute("SELECT datetime('now', '-180 days'), datetime('now', '+1 minute')").fetchone())
    recent = agent_changes.window_summary(conn, agent_id, start, end)
    n, rate = score.get("sample_count") or 0, score.get("pass_rate")
    sec = agent_tests.security_status(conn, agent_id)
    checks = [
        {"label": "책임자", "ok": can_own(conn, a["owner_user_id"]), "now": "정함" if a["owner_user_id"] else "정하지 않음", "need": "쓰는 중인 계정"},
        {"label": "자동 평가 결과물", "ok": n >= MIN_RESULTS, "now": f"{n}건", "need": f"{MIN_RESULTS}건 이상"},
        {"label": "자동 평가 통과율", "ok": rate is not None and rate >= MIN_PASS_RATE, "now": "없음" if rate is None else f"{rate:.0%}", "need": f"{MIN_PASS_RATE:.0%} 이상"},
        {"label": "사람의 승인률(결재 " + f"{recent['decided']}건)", "ok": recent["decided"] >= MIN_DECIDED and (recent["approval_rate"] or 0) >= MIN_APPROVAL_RATE,
         "now": "없음" if recent["approval_rate"] is None else f"{recent['approval_rate']:.0%}", "need": f"{MIN_DECIDED}건 이상, {MIN_APPROVAL_RATE:.0%} 이상"},
        # 배치 전 보안 레드팀(2026-12-15, 백서 Ch09 "비타협 하한선") — 표준 시나리오(`agent_tests.
        # STANDARD_SECURITY_CASES`)를 먼저 "테스트" 탭에서 돌려야 한다.
        {"label": "보안 테스트(프롬프트 인젝션 등)", "ok": sec["ok"], "now": sec["now"], "need": "표준 시나리오를 추가해 돌리고 모두 통과"},
    ]
    return {"level": a["autonomy"], "checks": checks, "ready": all(c["ok"] for c in checks)}


# ---------------------------------------------------------------- 긴급정지(킬스위치)

def halt(conn: sqlite3.Connection, user: sqlite3.Row, agent_id: int, reason: str) -> dict:
    """사고가 의심되면 즉시 멈춘다(백서 Ch07 "비타협 하한선") — 실행 중인 모든 경로(대화·업무·팀·파이프라인)가
    다음 호출부터 막힌다. 멈추는 쪽은 "안전한 쪽"이라 등급 내리기와 같은 권한(관리자·매니저·책임자)이고,
    사유는 필수다(결정 기록 — 무엇을·왜 멈췄는지가 나중에 남아야 한다)."""
    a = _agent(conn, agent_id)
    if user["role"] not in ("admin", "manager") and a["owner_user_id"] != user["id"]:
        raise PermissionError("긴급정지는 관리자·매니저나 책임자만 할 수 있습니다")
    if a["status"] != "active":
        raise ValueError("실행 중(활성)인 에이전트만 긴급정지할 수 있습니다")
    if not reason.strip():
        raise ValueError("긴급정지 사유를 적어야 합니다")
    conn.execute("UPDATE agent_pool SET status = 'halted' WHERE id = ?", (agent_id,))
    audit.record(conn, user["id"], "agent_halted", "agent_pool", agent_id, before={"status": "active"}, after={"status": "halted", "reason": reason.strip()[:300]})
    conn.commit()
    return {"id": agent_id, "status": "halted"}


def halt_by_role(conn: sqlite3.Connection, user: sqlite3.Row, role_name: str, reason: str) -> list[dict]:
    """같은 역할명(같은 '종류')의 활성 에이전트 전체를 한 번에 — 복제본 여럿이 같은 사고를 낼 때."""
    ids = [r[0] for r in conn.execute("SELECT id FROM agent_pool WHERE role_name = ? AND status = 'active'", (role_name,))]
    return [halt(conn, user, aid, reason) for aid in ids]


def resume(conn: sqlite3.Connection, user: sqlite3.Row, agent_id: int) -> dict:
    """긴급정지 해제 — 다시 자동으로 실행되게 하는 쪽이라 등급 올리기와 같이 관리자만 한다."""
    a = _agent(conn, agent_id)
    if a["status"] != "halted":
        raise ValueError("긴급정지 상태가 아닙니다")
    if user["role"] != "admin":
        raise PermissionError("긴급정지 해제는 관리자만 할 수 있습니다")
    conn.execute("UPDATE agent_pool SET status = 'active' WHERE id = ?", (agent_id,))
    audit.record(conn, user["id"], "agent_resumed", "agent_pool", agent_id, before={"status": "halted"}, after={"status": "active"})
    conn.commit()
    return {"id": agent_id, "status": "active"}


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
    audit.record(conn, user["id"], "agent_action_cross_checked", "agent_pool", agent_id,
                after={"checked_action": action, "original_audit_id": original["id"]})
    conn.commit()
    return {"id": agent_id, "cross_checked": action}


def overdue_cross_checks(conn: sqlite3.Connection, hours: int = CROSS_CHECK_HOURS, days: int = 30) -> list[dict]:
    """발동 24시간이 지나도록 다른 사람이 재확인하지 않은 킬스위치·재인증 강등 — 아직 그 상태가 그대로인 것만."""
    rows = conn.execute(
        "SELECT al.id, al.action, al.subject_id AS agent_id, al.actor_id, al.created_at, "
        "COALESCE(a.name, a.role_name) AS name, a.status, a.autonomy "
        "FROM audit_log al JOIN agent_pool a ON a.id = al.subject_id "
        f"WHERE al.action IN ({','.join('?' * len(CROSS_CHECK_ACTIONS))}) "  # noqa: S608
        "AND al.created_at <= datetime('now', ?) AND al.created_at >= datetime('now', ?) "
        "ORDER BY al.id DESC", (*CROSS_CHECK_ACTIONS, f"-{hours} hours", f"-{days} days")).fetchall()
    out = []
    for r in rows:
        if r["action"] == "agent_halted" and r["status"] != "halted":
            continue  # 이미 재개됐으면 재확인할 필요 없음
        if r["action"] == "agent_requalified_failed" and r["autonomy"] != "review":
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
REQUALIFY_DAYS = 90


def _fallback_admin(conn: sqlite3.Connection) -> int | None:
    row = conn.execute("SELECT id FROM users WHERE is_active = 1 AND role = 'admin' ORDER BY id LIMIT 1").fetchone()
    return row[0] if row else None


def due_for_requalification(conn: sqlite3.Connection) -> list[int]:
    try:
        return [r[0] for r in conn.execute(
            "SELECT id FROM agent_pool WHERE status = 'active' AND autonomy = 'auto' "
            "AND (last_requalified_at IS NULL OR last_requalified_at <= datetime('now', ?))", (f"-{REQUALIFY_DAYS} days",))]
    except sqlite3.OperationalError:
        return []


def run_requalification(conn: sqlite3.Connection) -> list[dict]:
    """자동화 루프에서 분기마다 — 재평가해 통과하면 시각만 갱신, 못 미치면 '검토 후 사용'으로 강등."""
    results = []
    for agent_id in due_for_requalification(conn):
        a = _agent(conn, agent_id)
        actor_id = a["owner_user_id"] if can_own(conn, a["owner_user_id"]) else _fallback_admin(conn)
        if actor_id is None:
            continue  # 알릴 사람이 없으면 이번 차례는 건너뛴다(다음 차례에 다시 시도)
        ev = evidence(conn, agent_id)
        conn.execute("UPDATE agent_pool SET last_requalified_at = datetime('now') WHERE id = ?", (agent_id,))
        if ev["ready"]:
            audit.record(conn, actor_id, "agent_requalified_passed", "agent_pool", agent_id)
        else:
            short = [c["label"] for c in ev["checks"] if not c["ok"]]
            conn.execute("UPDATE agent_pool SET autonomy = 'review' WHERE id = ?", (agent_id,))
            audit.record(conn, actor_id, "agent_requalified_failed", "agent_pool", agent_id,
                         before={"autonomy": "auto"}, after={"autonomy": "review", "short": short})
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
    if not up and user["role"] not in ("admin", "manager") and a["owner_user_id"] != user["id"]:
        raise PermissionError("관리자·매니저나 책임자만 등급을 내릴 수 있습니다")
    if up and level == "auto":
        short = [c["label"] for c in evidence(conn, agent_id)["checks"] if not c["ok"]]
        if short and not reason.strip():
            raise ValueError("아직 기준에 못 미칩니다(" + ", ".join(short) + ") — 그래도 올리려면 이유를 적으세요")
    # 리스크 등급별 게이트(5.2, 2026-12-16) — 고위험 에이전트는 admin 혼자 올릴 수 없다. 책임자가 있고 admin
    # 본인이 책임자가 아니면, 바로 올리지 않고 대기시킨 뒤 책임자가 `confirm_pending_level()`로 확인해야 끝난다
    # (책임자 본인이 admin이기도 해 직접 올리는 경우는 이미 "책임자 확인"을 겸하므로 그대로 적용한다).
    if up and a["risk_tier"] == "high" and a["owner_user_id"] and a["owner_user_id"] != user["id"]:
        conn.execute("UPDATE agent_pool SET level_pending = ?, level_pending_by = ? WHERE id = ?", (level, user["id"], agent_id))
        audit.record(conn, user["id"], "agent_level_pending_owner_confirm", "agent_pool", agent_id,
                     after={"level": level, "reason": reason.strip()[:300]})
        conn.commit()
        return {"id": agent_id, "autonomy": a["autonomy"], "pending": level}
    conn.execute("UPDATE agent_pool SET autonomy = ?, level_pending = NULL, level_pending_by = NULL WHERE id = ?", (level, agent_id))
    audit.record(conn, user["id"], "agent_autonomy_changed", "agent_pool", agent_id, before={"autonomy": a["autonomy"]}, after={"autonomy": level, "reason": reason.strip()[:300]})
    conn.commit()
    return {"id": agent_id, "autonomy": level}


def confirm_pending_level(conn: sqlite3.Connection, user: sqlite3.Row, agent_id: int) -> dict:
    """고위험 에이전트의 등급 상향을 책임자가 확인해 끝낸다(5.2). `set_level()`이 admin 단독 상향을 대기시켜 둔
    것을 여기서 적용한다 — 새 승인 로직을 만들지 않고 `level_pending` 한 쌍만 쓴다."""
    a = _agent(conn, agent_id)
    if not a["level_pending"]:
        raise ValueError("대기 중인 등급 상향이 없습니다")
    if a["owner_user_id"] != user["id"]:
        raise PermissionError("책임자만 확인할 수 있습니다")
    level = a["level_pending"]
    conn.execute("UPDATE agent_pool SET autonomy = ?, level_pending = NULL, level_pending_by = NULL WHERE id = ?", (level, agent_id))
    audit.record(conn, user["id"], "agent_autonomy_changed", "agent_pool", agent_id,
                 before={"autonomy": a["autonomy"]}, after={"autonomy": level, "confirmed_by_owner": True})
    conn.commit()
    return {"id": agent_id, "autonomy": level}
