"""인사 발령(2026-12-11) — 부서 이동·승진·상사 변경·겸직·휴직·퇴사와 부서장 변경·부서 폐지를 발령일·사유와 함께 남기고 그날 적용한다.

- 발령일이 오늘이거나 지났으면 바로, 앞날이면 그날 자동으로(`apply_due` — 자동화 루프와 발령 화면이 부른다).
- **다른 사람의 확인**이 필요한 것: 매니저의 요청, 부서장 교체·부서 폐지·퇴사, 인사 관리자가 본인이나 관리자를 대상으로 낸 것.
  확인할 다른 관리자·인사 관리자가 없으면 사유를 적고 진행한다.
- 적용한 발령은 지우지 않는다. 잘못 냈으면 정정 발령(`reverse`)을 낸다.
- 적용할 때마다 인사 관리자의 한계(`org_structure.check_allowed`)를 다시 확인한다. 어긋나면 아무것도 바꾸지 않고 "적용 못 함"으로 남긴다."""

from __future__ import annotations

import json
import sqlite3
import time
from datetime import date, timedelta

from hair_platform import agent_ownership, approvals, audit, db, org_structure
from hair_platform.auth import is_hr_manager

KINDS = {"place": "부서·직급", "concurrent": "겸직", "leave": "휴직", "retire": "퇴사", "head": "부서장 변경", "close": "부서 폐지"}
STATUS = {"waiting": "확인 대기", "scheduled": "예약", "applied": "적용", "cancelled": "취소", "rejected": "반려", "failed": "적용 못 함"}
PLACE_KEYS = ("org_unit_id", "grade_id", "title_id", "boss_user_id")
MAX_AHEAD_DAYS, MAX_REASON = 366, 300


def _today() -> date:
    return date.today()


def _get(conn: sqlite3.Connection, order_id: int) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM personnel_orders WHERE id = ?", (order_id,)).fetchone()
    if row is None:
        raise LookupError("발령을 찾을 수 없습니다")
    return row


def _user(conn: sqlite3.Connection, user_id: int | None) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM users WHERE id = ? AND is_active = 1", (user_id,)).fetchone()


def _others(conn: sqlite3.Connection, user_id: int) -> bool:
    """확인해 줄 다른 관리자·인사 관리자가 있나."""
    return conn.execute("SELECT 1 FROM users WHERE is_active = 1 AND id != ? AND (role = 'admin' OR (is_hr = 1 AND role != 'viewer'))",
                        (user_id,)).fetchone() is not None


def _int(payload: dict, key: str) -> int | None:
    v = payload.get(key)
    if v is not None and (isinstance(v, bool) or not isinstance(v, int)):
        raise org_structure.OrgError(f"{key}는 숫자여야 합니다")
    return v


def _clean(conn: sqlite3.Connection, kind: str, body: dict) -> tuple[int | None, int | None, dict, date]:
    """(사람, 부서, 내용, 발령일) — 잘못됐으면 OrgError·LookupError."""
    err = org_structure.OrgError
    if kind not in KINDS:
        raise err("없는 발령 종류입니다")
    try:
        day = date.fromisoformat(str(body.get("effective_on") or _today().isoformat()))
    except ValueError as exc:
        raise err("발령일은 2026-12-31처럼 적으세요") from exc
    if day > _today() + timedelta(days=MAX_AHEAD_DAYS):
        raise err("발령일은 1년 안이어야 합니다")
    human_id, unit_id = _int(body, "human_id"), _int(body, "unit_id")
    if kind in ("head", "close", "concurrent"):
        if unit_id is None:
            raise err("부서를 고르세요")
        org_structure.get_unit(conn, unit_id)
    else:
        unit_id = None
    if kind in ("place", "concurrent", "leave", "retire"):
        person = conn.execute("SELECT availability FROM human_pool WHERE id = ?", (human_id,)).fetchone()
        if person is None:
            raise LookupError("사람을 찾을 수 없습니다")
        if person["availability"] == "offboarded":
            raise err("이미 퇴사 처리된 사람입니다")
    else:
        human_id = None
    if kind == "place":
        payload: dict = {k: _int(body, k) for k in PLACE_KEYS if k in body}
        if not payload:
            raise err("바꿀 것을 고르세요")
        if payload.get("org_unit_id") is not None:
            org_structure.get_unit(conn, payload["org_unit_id"])
        if "org_unit_id" in payload:
            payload["agents_to"] = _int(body, "agents_to")
    elif kind == "head":
        payload = {"head_human_id": _int(body, "head_human_id")}
        org_structure.check_head(conn, payload["head_human_id"])
    elif kind == "close":
        payload = {"move_to": _int(body, "move_to")}
    elif kind == "concurrent":
        payload = {"on": body.get("on") is not False}
    elif kind == "leave":
        try:
            until = date.fromisoformat(str(body.get("until") or ""))
        except ValueError as exc:
            raise err("휴직이 끝나는 날을 적으세요") from exc
        if not day <= until <= day + timedelta(days=366):
            raise err("휴직은 시작한 날부터 1년까지입니다")
        payload = {"until": until.isoformat()}
    else:
        payload = {"handover_to": _int(body, "handover_to"), "agents_to": _int(body, "agents_to")}
    if kind in ("place", "leave", "retire") and body.get("work_reduction"):
        payload["work_reduction"] = _reduction_check(conn, human_id, body)
    if human_id is not None and payload.get("agents_to") is None and _agents(conn, human_id, kind, payload):
        agent_ownership.hand_over(conn, 0, _agents(conn, human_id, kind, payload), None)  # 새 책임자를 고르라는 오류
    return human_id, unit_id, payload, day


REDUCTION_REASON_MIN = 10


def _reduction_check(conn: sqlite3.Connection, human_id: int, body: dict) -> dict:
    """업무 변경·감축(2026-12-17, 운영 표준 PPL-01) — 사람의 일을 에이전트가 넘겨받는다면, 그 에이전트가 분기 재인증을 강등 없이
    한 번 이상 통과한 뒤여야 한다. 관련 에이전트 = 직접 고른 것(`agent_ids`) + 그 사람과 같은 역할 이름의 운영 중 에이전트.
    못 미치면 사유(10자 이상)를 적어야 진행되고, 그 사실이 발령 내용·활동 기록에 남는다."""
    role = conn.execute("SELECT role FROM human_pool WHERE id = ?", (human_id,)).fetchone()
    ids = [int(x) for x in (body.get("agent_ids") or []) if isinstance(x, int) and not isinstance(x, bool)]
    if role is not None:
        ids += [r[0] for r in conn.execute("SELECT id FROM agent_pool WHERE status = 'active' AND lower(role_name) = lower(?)", (role[0],))]
    agents = []
    for aid in dict.fromkeys(ids):
        a = conn.execute("SELECT id, COALESCE(name, role_name) AS name FROM agent_pool WHERE id = ?", (aid,)).fetchone()
        if a is not None:
            agents.append({"agent_id": a["id"], "name": a["name"], **agent_ownership.requalified_without_demotion(conn, a["id"])})
    ok = bool(agents) and all(a["ok"] for a in agents)
    out: dict = {"agents": agents, "ok": ok}
    if not ok:
        reason = str(body.get("reduction_override_reason") or "").strip()[:MAX_REASON]
        if len(reason) < REDUCTION_REASON_MIN:
            short = ", ".join(a["name"] for a in agents if not a["ok"]) or "관련 에이전트 없음"
            raise org_structure.OrgError(f"업무 변경·감축은 일을 넘겨받을 에이전트가 분기 재인증을 강등 없이 한 번 이상 통과한 뒤에 하세요"
                                         f"(미충족: {short}). 그래도 진행하려면 그 사유를 {REDUCTION_REASON_MIN}자 이상 적으세요")
        out["override_reason"] = reason
    return out


def _agents(conn: sqlite3.Connection, human_id: int, kind: str, payload: dict) -> list[dict]:
    """이 발령으로 책임자를 다시 정해야 하는 에이전트 — 퇴사면 모두, 부서를 옮기면 옛 부서 소속인 것."""
    h = conn.execute("SELECT user_id, org_unit_id FROM human_pool WHERE id = ?", (human_id,)).fetchone()
    if h is None:
        return []
    if kind == "retire":
        return agent_ownership.owned(conn, h["user_id"])
    if kind == "place" and "org_unit_id" in payload and h["org_unit_id"] is not None and payload["org_unit_id"] != h["org_unit_id"]:
        return agent_ownership.owned(conn, h["user_id"], h["org_unit_id"])
    return []


def _needs_confirm(conn: sqlite3.Connection, user: sqlite3.Row, kind: str, human_id: int | None, unit_id: int | None, payload: dict, reason: str) -> bool:
    if not is_hr_manager(user):
        return True  # 매니저의 요청
    if user["role"] != "admin":
        target = conn.execute("SELECT u.id, u.role FROM human_pool h JOIN users u ON u.id = h.user_id WHERE h.id = ?",
                              (payload.get("head_human_id") or human_id,)).fetchone()
        if target is not None and (target["id"] == user["id"] or (target["role"] == "admin" and kind != "head")):
            return True  # 본인이나 관리자를 대상으로 낸 것
    heavy = kind in ("close", "retire")
    if kind == "head" and unit_id is not None:  # 처음 정하는 것은 바로, 바꾸거나 비우는 것은 확인
        heavy = org_structure.get_unit(conn, unit_id)["head_human_id"] not in (None, payload["head_human_id"])
    if not heavy:
        return False
    if _others(conn, user["id"]):
        return True
    if not reason:
        raise org_structure.OrgError("확인해 줄 다른 관리자·인사 관리자가 없습니다 — 사유를 적으면 진행할 수 있습니다")
    return False


def create(conn: sqlite3.Connection, user: sqlite3.Row, kind: str, body: dict) -> dict:
    """발령을 낸다(매니저는 요청). 확인이 필요 없고 발령일이 됐으면 바로 적용한다 — 그때 어긋나면 아무것도 남기지 않고 오류."""
    human_id, unit_id, payload, day = _clean(conn, kind, body)
    reason = str(body.get("reason") or "").strip()[:MAX_REASON]
    if not is_hr_manager(user) and not (user["role"] == "manager" and human_id is not None and org_structure.manages(conn, user, human_id)):
        raise PermissionError("자기 부서 사람의 발령만 요청할 수 있습니다")
    wait = _needs_confirm(conn, user, kind, human_id, unit_id, payload, reason)
    with db.transaction(conn):
        new_id = conn.execute(
            "INSERT INTO personnel_orders (kind, human_id, unit_id, payload, effective_on, reason, status, requested_by) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (kind, human_id, unit_id, json.dumps(payload), day.isoformat(), reason, "waiting" if wait else "scheduled", user["id"])).lastrowid
        assert new_id is not None
        audit.record(conn, user["id"], "personnel_order_created", "personnel_order", new_id, after={"kind": kind, "human_id": human_id, "unit_id": unit_id, **payload})
        wr = payload.get("work_reduction")
        if wr and not wr["ok"]:  # PPL-01 — 재인증 전에 낸 업무 감축은 따로 남긴다(분기 점검·감사가 찾는다)
            audit.record(conn, user["id"], "personnel_reduction_before_requalification", "personnel_order", new_id,
                         after={"agents": [a["agent_id"] for a in wr["agents"] if not a["ok"]], "reason": wr.get("override_reason")})
        if not wait and day <= _today():
            _apply(conn, _get(conn, new_id), user)
    return describe(conn, _get(conn, new_id))


def decide(conn: sqlite3.Connection, user: sqlite3.Row, order_id: int, approve: bool) -> dict:
    row = _get(conn, order_id)
    if row["requested_by"] == user["id"]:
        raise PermissionError("본인이 낸 발령은 다른 사람이 확인해야 합니다")
    mine = conn.execute("SELECT id FROM human_pool WHERE user_id = ?", (user["id"],)).fetchone()
    if mine is not None and mine[0] in (row["human_id"], json.loads(row["payload"]).get("head_human_id")):
        raise PermissionError("본인에 대한 발령은 다른 사람이 확인해야 합니다")
    with db.transaction(conn):
        done = conn.execute("UPDATE personnel_orders SET status = ?, confirmed_by = ?, confirmed_at = datetime('now') WHERE id = ? AND status = 'waiting'",
                            ("scheduled" if approve else "rejected", user["id"], order_id))
        if not done.rowcount:
            raise org_structure.OrgError("이미 처리한 발령입니다")
        audit.record(conn, user["id"], "personnel_order_confirmed" if approve else "personnel_order_rejected", "personnel_order", order_id)
        if approve and row["effective_on"] <= _today().isoformat():
            fresh = _get(conn, order_id)
            _apply(conn, fresh, _actor(conn, fresh) or user)
    return describe(conn, _get(conn, order_id))


def cancel(conn: sqlite3.Connection, user: sqlite3.Row, order_id: int) -> dict:
    row = _get(conn, order_id)
    if not is_hr_manager(user) and row["requested_by"] != user["id"]:
        raise PermissionError("본인이 요청한 발령만 취소할 수 있습니다")
    with db.transaction(conn):
        if not conn.execute("UPDATE personnel_orders SET status = 'cancelled' WHERE id = ? AND status IN ('waiting', 'scheduled', 'failed')", (order_id,)).rowcount:
            raise org_structure.OrgError("적용하기 전의 발령만 취소할 수 있습니다 — 이미 적용했으면 정정 발령을 내세요")
        audit.record(conn, user["id"], "personnel_order_cancelled", "personnel_order", order_id)
    return describe(conn, _get(conn, order_id))


def reverse(conn: sqlite3.Connection, user: sqlite3.Row, order_id: int) -> dict:
    """정정 발령 — 바꾸기 전 값으로 되돌리는 발령을 오늘 날짜로 낸다."""
    row = _get(conn, order_id)
    if row["status"] != "applied" or row["kind"] not in ("place", "head"):
        raise org_structure.OrgError("적용한 부서·직급 발령과 부서장 변경만 정정할 수 있습니다")
    before = json.loads(row["before_value"] or "{}")
    return create(conn, user, row["kind"], {"human_id": row["human_id"], "unit_id": row["unit_id"], **before, "reason": f"발령 #{order_id} 정정"})


def apply_due(conn: sqlite3.Connection) -> int:
    """발령일이 된 예약 발령을 적용한다. 적용한 수."""
    n = 0
    for row in conn.execute("SELECT * FROM personnel_orders WHERE status = 'scheduled' AND effective_on <= ? ORDER BY effective_on, id",
                            (_today().isoformat(),)).fetchall():
        try:
            with db.transaction(conn):
                actor = _actor(conn, row)
                if actor is None:
                    raise PermissionError("발령을 낸 사람에게 이제 권한이 없습니다")
                n += _apply(conn, row, actor)
        except (PermissionError, LookupError, ValueError) as exc:
            conn.execute("UPDATE personnel_orders SET status = 'failed', error = ? WHERE id = ? AND status = 'scheduled'", (str(exc), row["id"]))
            conn.commit()
    return n


def _actor(conn: sqlite3.Connection, row: sqlite3.Row) -> sqlite3.Row | None:
    """누구의 권한으로 적용하나 — 확인한 사람, 없으면 낸 사람. 둘 중 하나라도 관리자면 관리자의 권한으로."""
    found = [u for u in (_user(conn, row["confirmed_by"]), _user(conn, row["requested_by"])) if u is not None and is_hr_manager(u)]
    return next((u for u in found if u["role"] == "admin"), found[0] if found else None)


# ---------------------------------------------------------------- 적용

def _apply(conn: sqlite3.Connection, row: sqlite3.Row, actor: sqlite3.Row) -> int:
    """묶음(`db.transaction`) 안에서 부른다."""
    if not conn.execute("UPDATE personnel_orders SET status = 'applied', applied_at = datetime('now'), error = NULL WHERE id = ? AND status = 'scheduled'",
                        (row["id"],)).rowcount:
        return 0  # 다른 곳에서 이미 적용했다
    payload, hid, unit, kind = json.loads(row["payload"]), row["human_id"], row["unit_id"], row["kind"]
    snapshot = org_structure.snapshot(conn)
    before: dict = {}
    if hid is not None:
        h = conn.execute("SELECT * FROM human_pool WHERE id = ?", (hid,)).fetchone()
        if h is None or h["availability"] == "offboarded":
            raise org_structure.OrgError("이미 퇴사했거나 지워진 사람입니다")
        before = {k: h[k] for k in payload if k in PLACE_KEYS}
        agent_ownership.hand_over(conn, actor["id"], _agents(conn, hid, kind, payload), payload.get("agents_to"))
    if kind == "place":
        org_structure.place(conn, hid, {k: v for k, v in payload.items() if k in PLACE_KEYS})
    elif kind == "head":
        before = {"head_human_id": org_structure.get_unit(conn, unit)["head_human_id"]}
        org_structure.update_unit(conn, unit, payload)
    elif kind == "close":
        before = {"name": org_structure.get_unit(conn, unit)["name"]}
        org_structure.close_unit(conn, unit, payload["move_to"])
        conn.execute("DELETE FROM org_concurrent WHERE unit_id = ?", (unit,))
    elif kind == "concurrent":
        org_structure.get_unit(conn, unit)
        if payload["on"]:
            conn.execute("INSERT OR IGNORE INTO org_concurrent (human_id, unit_id) VALUES (?, ?)", (hid, unit))
        else:
            conn.execute("DELETE FROM org_concurrent WHERE human_id = ? AND unit_id = ?", (hid, unit))
    elif kind == "leave":
        from hair_platform import resource_capacity

        resource_capacity.add_absence(conn, actor["id"], hid, row["effective_on"], payload["until"], "휴직")
    else:
        before = _retire(conn, actor, hid, payload.get("handover_to"))
    org_structure.check_allowed(conn, actor, snapshot)
    conn.execute("UPDATE personnel_orders SET before_value = ? WHERE id = ?", (json.dumps(before), row["id"]))
    audit.record(conn, actor["id"], "personnel_order_applied", "personnel_order", row["id"], before=before, after=payload)
    return 1


def _retire(conn: sqlite3.Connection, actor: sqlite3.Row, human_id: int, handover_to: int | None) -> dict:
    """배정 후보에서 빼고, 부서장·상사 자리를 비우고, 기다리는 결재와 자동화를 넘기고, 관리자가 함께한 발령이면 계정도 끈다."""
    from hair_platform import automation_owner, resource_lifecycle

    h = conn.execute("SELECT * FROM human_pool WHERE id = ?", (human_id,)).fetchone()
    uid = h["user_id"]
    if uid is not None and uid == actor["id"]:
        raise org_structure.OrgError("본인을 퇴사 처리할 수 없습니다")
    account = conn.execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone() if uid is not None else None
    if account is not None and account["role"] == "admin" and conn.execute(
            "SELECT COUNT(*) FROM users WHERE role = 'admin' AND is_active = 1 AND id != ?", (uid,)).fetchone()[0] == 0:
        raise org_structure.OrgError("마지막 관리자는 퇴사 처리할 수 없습니다 — 다른 관리자를 먼저 정하세요")
    conn.execute("UPDATE human_pool SET availability = 'offboarded' WHERE id = ?", (human_id,))
    conn.execute("UPDATE org_units SET head_human_id = NULL WHERE head_human_id = ?", (human_id,))
    conn.execute("DELETE FROM org_concurrent WHERE human_id = ?", (human_id,))
    conn.execute("UPDATE personnel_orders SET status = 'cancelled' WHERE human_id = ? AND status IN ('waiting', 'scheduled')", (human_id,))
    touched: set[int] = set()
    if account is not None:
        touched = {r[0] for r in conn.execute("SELECT id FROM human_pool WHERE boss_user_id = ?", (uid,))}
        conn.execute("UPDATE human_pool SET boss_user_id = NULL WHERE boss_user_id = ?", (uid,))
        to = next((u for u in (handover_to, account["manager_id"]) if u is not None and u != uid and approvals.can_decide(conn, u)), None)
        resource_lifecycle.transfer_approvals(conn, actor["id"], uid, to)
        if to is not None:
            automation_owner.transfer(conn, actor["id"], uid, to)
        conn.execute("UPDATE users SET is_hr = 0 WHERE id = ?", (uid,))
        if actor["role"] == "admin":
            conn.execute("UPDATE users SET is_active = 0 WHERE id = ?", (uid,))
            # `user_sessions.revoke_all`은 다른 잠금을 잡는다 — DB 쓰기 잠금을 쥔 채 부르면 서로 기다릴 수 있어 여기서 바로 끊는다
            conn.execute("UPDATE user_sessions SET revoked_at = ?, revoked_reason = 'deactivated' WHERE user_id = ? AND revoked_at IS NULL",
                         (time.time(), uid))
            audit.record(conn, actor["id"], "user_status_updated", "user", uid, before={"is_active": bool(account["is_active"])}, after={"is_active": False})
            from hair_platform import agent_ownership

            agent_ownership.demote_orphaned(conn, actor["id"])  # ACC-02 — 인계가 빠진 에이전트가 있으면
            from hair_platform import knowledge_freshness

            knowledge_freshness.apply_leaver_policy(conn, actor["id"], uid)  # 떠난 사람이 남긴 지식(KNW-07)
    org_structure.refresh(conn, touched)
    return {"availability": h["availability"]}


# ---------------------------------------------------------------- 보여 주기

_FIELDS = (("org_unit_id", "부서", "SELECT name FROM org_units WHERE id = ?"), ("grade_id", "직급", "SELECT name FROM job_levels WHERE id = ?"),
           ("title_id", "직책", "SELECT name FROM job_levels WHERE id = ?"), ("boss_user_id", "상사", "SELECT username FROM users WHERE id = ?"),
           ("head_human_id", "부서장", "SELECT name FROM human_pool WHERE id = ?"), ("move_to", "옮길 부서", "SELECT name FROM org_units WHERE id = ?"),
           ("handover_to", "넘겨받을 사람", "SELECT username FROM users WHERE id = ?"), ("agents_to", "에이전트 새 책임자", "SELECT username FROM users WHERE id = ?"))


def _summary(conn: sqlite3.Connection, payload: dict) -> str:
    out = []
    for key, label, sql in _FIELDS:
        if key not in payload or (key in ("handover_to", "move_to", "agents_to") and payload[key] is None):
            continue
        row = conn.execute(sql, (payload[key],)).fetchone() if payload[key] is not None else None
        out.append(f"{label} " + (row[0] if row else "부서장을 따름" if key == "boss_user_id" else "없음" if payload[key] is None else "(지워짐)"))
    if "until" in payload:
        out.append(f"{payload['until']}까지")
    if payload.get("on") is False:
        out.append("해제")
    wr = payload.get("work_reduction")
    if wr:
        out.append("업무 변경·감축 — " + ("관련 에이전트 재인증 충족" if wr["ok"] else f"⚠ 재인증 미충족(사유: {wr.get('override_reason') or ''})"))
    return ", ".join(out)


def describe(conn: sqlite3.Connection, row: sqlite3.Row) -> dict:
    person = conn.execute("SELECT name FROM human_pool WHERE id = ?", (row["human_id"],)).fetchone()
    unit = conn.execute("SELECT name FROM org_units WHERE id = ?", (row["unit_id"],)).fetchone()
    by = {r["id"]: r["username"] for r in conn.execute("SELECT id, username FROM users WHERE id IN (?, ?)", (row["requested_by"], row["confirmed_by"]))}
    return {"id": row["id"], "kind": row["kind"], "kind_label": KINDS[row["kind"]], "human_id": row["human_id"],
            "target": " · ".join(x for x in (person[0] if person else "", unit[0] if unit else "") if x), "summary": _summary(conn, json.loads(row["payload"])),
            "effective_on": row["effective_on"], "reason": row["reason"], "status": row["status"], "status_label": STATUS[row["status"]],
            "error": row["error"], "requested_by": row["requested_by"], "requester": by.get(row["requested_by"]), "confirmer": by.get(row["confirmed_by"]),
            "reversible": row["status"] == "applied" and row["kind"] in ("place", "head")}


def listing(conn: sqlite3.Connection, user: sqlite3.Row, limit: int = 200) -> list[dict]:
    """관리자·인사 관리자는 모두, 매니저는 자기가 요청했거나 자기 부서 사람의 것."""
    rows = conn.execute("SELECT * FROM personnel_orders ORDER BY CASE status WHEN 'waiting' THEN 0 WHEN 'failed' THEN 1 WHEN 'scheduled' THEN 2 ELSE 3 END, "
                        "effective_on DESC, id DESC LIMIT ?", (limit,)).fetchall()
    hr = is_hr_manager(user)
    return [describe(conn, r) for r in rows
            if hr or r["requested_by"] == user["id"] or (r["human_id"] is not None and org_structure.manages(conn, user, r["human_id"]))]


def inbox_items(conn: sqlite3.Connection, user_id: int) -> list[dict]:
    """확인할 발령·적용하지 못한 발령(관리자·인사 관리자), 결재 권한이 없는 부서장·퇴사했는데 켜진 계정(관리자)."""
    user = _user(conn, user_id)
    if user is None or not is_hr_manager(user):
        return []
    out: list[dict] = []
    for r in conn.execute("SELECT * FROM personnel_orders WHERE status IN ('waiting', 'failed') ORDER BY id").fetchall():
        if r["status"] == "failed" or r["requested_by"] != user_id:
            d = describe(conn, r)
            out.append({"type": "personnel_confirm" if r["status"] == "waiting" else "personnel_failed", "order_id": r["id"],
                        **{k: d[k] for k in ("kind_label", "target", "summary", "effective_on", "reason", "requester", "error")}})
    if user["role"] == "admin":
        for r in conn.execute("SELECT o.name AS unit, h.name AS person, u.id AS uid FROM org_units o JOIN human_pool h ON h.id = o.head_human_id "
                              "JOIN users u ON u.id = h.user_id WHERE o.is_active = 1 AND u.is_active = 1 AND u.role NOT IN ('admin', 'manager')"):
            out.append({"type": "head_without_role", "unit": r["unit"], "person": r["person"], "target_user_id": r["uid"]})
        for r in conn.execute("SELECT DISTINCT h.name AS person, u.id AS uid FROM personnel_orders p JOIN human_pool h ON h.id = p.human_id "
                              "JOIN users u ON u.id = h.user_id WHERE p.kind = 'retire' AND p.status = 'applied' AND h.availability = 'offboarded' AND u.is_active = 1"):
            out.append({"type": "retired_account", "person": r["person"], "target_user_id": r["uid"]})
    return out
