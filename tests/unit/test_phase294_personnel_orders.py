"""인사 발령(2026-12-11) — 발령일에 적용되고, 큰 일은 두 사람이 확인하고, 퇴사는 한 번에 정리된다."""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from hair_platform import inbox, personnel_orders
from hair_platform.auth import Role, create_user
from tests.unit.test_phase293_org_structure import _boss, _login, _person, _uid, org  # noqa: F401 — 픽스처

TODAY, LATER = date.today().isoformat(), (date.today() + timedelta(days=10)).isoformat()


@pytest.fixture
def w(org):  # noqa: F811
    """org + 두 번째 관리자(admin2). 지금 로그인은 admin1."""
    create_user(org["conn"], "admin2", "admin2pass", Role.ADMIN)

    def order(**body):
        return org["client"].post("/api/personnel-orders", json=body)

    return {**org, "order": order}


def _row(w, who):
    return w["conn"].execute("SELECT * FROM human_pool WHERE id = ?", (w[who],)).fetchone()


def _level(w, name):
    return w["conn"].execute("SELECT id FROM job_levels WHERE name = ?", (name,)).fetchone()[0]


def test_a_future_order_waits_for_its_day(w, monkeypatch):
    r = w["order"](kind="place", human_id=w["member"], org_unit_id=w["top"], grade_id=_level(w, "대리"), effective_on=LATER, reason="정기 인사").json()
    assert r["status"] == "scheduled" and "대리" in r["summary"] and _row(w, "member")["org_unit_id"] == w["team"]
    assert personnel_orders.apply_due(w["conn"]) == 0
    monkeypatch.setattr(personnel_orders, "_today", lambda: date.today() + timedelta(days=10))
    assert personnel_orders.apply_due(w["conn"]) == 1 and personnel_orders.apply_due(w["conn"]) == 0
    assert _row(w, "member")["org_unit_id"] == w["top"] and _boss(w["conn"], "member1") == _uid(w["conn"], "manager1")


def test_cancel_before_and_correct_after(w):
    later = w["order"](kind="place", human_id=w["member"], grade_id=_level(w, "대리"), effective_on=LATER).json()["id"]
    c = w["client"]
    assert c.post(f"/api/personnel-orders/{later}/cancel").json()["status"] == "cancelled"
    now = w["order"](kind="place", human_id=w["member"], org_unit_id=w["top"]).json()
    assert now["status"] == "applied" and c.post(f"/api/personnel-orders/{now['id']}/cancel").status_code == 400
    assert c.post(f"/api/personnel-orders/{now['id']}/reverse").json()["status"] == "applied"
    assert _row(w, "member")["org_unit_id"] == w["team"]
    assert len(c.get("/api/personnel-orders").json()) >= 3  # 기록은 지워지지 않는다


@pytest.mark.parametrize("body, code", [
    ({"kind": "place"}, 400), ({"kind": "없음"}, 400), ({"kind": "place", "effective_on": "내일"}, 400), ({"kind": "leave"}, 400),
    ({"kind": "leave", "until": "2020-01-01"}, 400), ({"kind": "place", "grade_id": 99999}, 400), ({"kind": "head"}, 400),
    ({"kind": "place", "org_unit_id": "x"}, 400), ({"kind": "place", "grade_id": 1, "effective_on": "2099-01-01"}, 400),
])
def test_bad_orders_leave_nothing_behind(w, body, code):
    n = w["conn"].execute("SELECT COUNT(*) FROM personnel_orders").fetchone()[0]
    assert w["order"](human_id=w["member"], **body).status_code == code
    assert w["conn"].execute("SELECT COUNT(*) FROM personnel_orders").fetchone()[0] == n


# ---------------------------------------------------------------- 두 사람 확인

def test_replacing_a_head_needs_a_second_person(w):
    c, conn = w["client"], w["conn"]
    oid = w["order"](kind="head", unit_id=w["team"], head_human_id=w["m1"]).json()
    assert oid["status"] == "waiting" and conn.execute("SELECT head_human_id FROM org_units WHERE id = ?", (w["team"],)).fetchone()[0] == w["m2"]
    assert c.post(f"/api/personnel-orders/{oid['id']}/decide", json={"approve": True}).status_code == 403  # 낸 사람 본인
    items = lambda n: [i for i in inbox.get_inbox(conn, _uid(conn, n), "admin" if n.startswith("admin") else "member") if i["type"] == "personnel_confirm"]  # noqa: E731
    assert items("hr1") and items("admin2") and not items("admin1")
    _login(c, "hr1", "hrpass")
    assert c.post(f"/api/personnel-orders/{oid['id']}/decide", json={"approve": True}).json()["status"] == "applied"
    assert conn.execute("SELECT head_human_id FROM org_units WHERE id = ?", (w["team"],)).fetchone()[0] == w["m1"]
    assert c.post(f"/api/personnel-orders/{oid['id']}/decide", json={"approve": True}).status_code == 400


def test_an_order_about_the_hr_manager_goes_through_someone_else(w):
    c = w["client"]
    _login(c, "hr1", "hrpass")
    mine = c.put(f"/api/human-pool/{w['hr']}/placement", json={"org_unit_id": w["top"]}).json()["order"]
    boss = c.put(f"/api/human-pool/{w['admin']}/placement", json={"org_unit_id": w["top"]}).json()["order"]
    assert mine["status"] == boss["status"] == "waiting"
    _login(c, "admin1")
    assert c.post(f"/api/personnel-orders/{mine['id']}/decide", json={"approve": True}).json()["status"] == "applied"
    assert c.post(f"/api/personnel-orders/{boss['id']}/decide", json={"approve": True}).status_code == 403  # admin1 본인에 대한 것
    assert _row(w, "hr")["org_unit_id"] == w["top"]
    _login(c, "admin2", "admin2pass")
    assert c.post(f"/api/personnel-orders/{boss['id']}/decide", json={"approve": True}).json()["status"] == "applied"


def test_another_hr_manager_cannot_wave_through_an_admins_order(w):
    c, conn = w["client"], w["conn"]
    create_user(conn, "hr2", "hr2pass", Role.MEMBER)
    conn.execute("UPDATE users SET is_hr = 1 WHERE username = 'hr2'")
    conn.commit()
    _login(c, "hr1", "hrpass")
    oid = c.put(f"/api/human-pool/{w['admin']}/placement", json={"org_unit_id": w["top"]}).json()["order"]["id"]
    _login(c, "hr2", "hr2pass")
    assert c.post(f"/api/personnel-orders/{oid}/decide", json={"approve": True}).status_code == 403
    assert conn.execute("SELECT status FROM personnel_orders WHERE id = ?", (oid,)).fetchone()[0] == "waiting"  # 처리 표시도 되돌렸다


def test_a_manager_asks_and_hr_decides(w):
    c = w["client"]
    _login(c, "manager2", "manager2pass")
    r = w["order"](kind="place", human_id=w["member"], grade_id=_level(w, "대리"), reason="승진 추천").json()
    assert r["status"] == "waiting" and [o["id"] for o in c.get("/api/personnel-orders").json()][0] == r["id"]
    assert w["order"](kind="place", human_id=w["m1"], grade_id=_level(w, "대리")).status_code == 403  # 윗부서 사람
    assert w["order"](kind="close", unit_id=w["team"]).status_code == 403
    assert c.post(f"/api/personnel-orders/{r['id']}/decide", json={"approve": True}).status_code == 403
    _login(c, "hr1", "hrpass")
    assert c.post(f"/api/personnel-orders/{r['id']}/decide", json={"approve": True}).json()["status"] == "applied"
    _login(c, "member1")
    assert c.get("/api/personnel-orders").status_code == 403 and w["order"](kind="place", human_id=w["member"], grade_id=1).status_code == 403


def test_the_only_one_must_say_why(client_and_conn):
    client, conn = client_and_conn
    hid = _person(conn, "사원", _uid(conn, "member1"))
    _login(client, "admin1")
    body = {"kind": "retire", "human_id": hid}
    r = client.post("/api/personnel-orders", json=body)
    assert r.status_code == 400 and "사유" in r.json()["detail"]
    assert client.post("/api/personnel-orders", json={**body, "reason": "자진 퇴사"}).json()["status"] == "applied"


# ---------------------------------------------------------------- 퇴사·휴직·겸직

def _retire(w, who, requester="admin1", pw=None, confirmer="admin2", cpw="admin2pass", **extra):
    c = w["client"]
    _login(c, requester, pw)
    oid = w["order"](kind="retire", human_id=w[who], reason="퇴사", **extra).json()["id"]
    _login(c, confirmer, cpw)
    return c.post(f"/api/personnel-orders/{oid}/decide", json={"approve": True})


def test_leaving_the_company_tidies_everything(w):
    c, conn = w["client"], w["conn"]
    m1, m2, member = (_uid(conn, n) for n in ("manager1", "manager2", "member1"))
    conn.execute("INSERT INTO approvals (subject_type, subject_id, requested_by, approver_id, step, status) VALUES ('assignment', 1, ?, ?, 1, 'pending')", (member, m2))
    special = _person(conn, "따로 정한 사람", boss_user_id=m2)
    future = w["order"](kind="place", human_id=w["m2"], grade_id=_level(w, "부장"), effective_on=LATER).json()["id"]
    w["order"](kind="concurrent", human_id=w["m2"], unit_id=w["top"])
    assert _retire(w, "m2").json()["status"] == "applied"
    assert _row(w, "m2")["availability"] == "offboarded"
    assert conn.execute("SELECT head_human_id FROM org_units WHERE id = ?", (w["team"],)).fetchone()[0] is None
    assert _boss(conn, "member1") == m1  # 윗부서장이 이어받는다
    assert conn.execute("SELECT approver_id FROM approvals").fetchone()[0] == m1
    assert conn.execute("SELECT boss_user_id FROM human_pool WHERE id = ?", (special,)).fetchone()[0] is None
    assert conn.execute("SELECT status FROM personnel_orders WHERE id = ?", (future,)).fetchone()[0] == "cancelled"
    assert conn.execute("SELECT COUNT(*) FROM org_concurrent").fetchone()[0] == 0
    assert conn.execute("SELECT is_active FROM users WHERE id = ?", (m2,)).fetchone()[0] == 0  # 관리자가 함께한 발령
    assert c.post("/login", json={"username": "manager2", "password": "manager2pass"}).status_code == 401
    assert w["order"](kind="place", human_id=w["m2"], grade_id=1).status_code == 400  # 이미 퇴사했다


def test_hr_managers_alone_do_not_switch_accounts_off(w):
    conn = w["conn"]
    create_user(conn, "hr2", "hr2pass", Role.MEMBER)
    conn.execute("UPDATE users SET is_hr = 1 WHERE username = 'hr2'")
    conn.commit()
    assert _retire(w, "member", "hr1", "hrpass", "hr2", "hr2pass").json()["status"] == "applied"
    member = _uid(conn, "member1")
    assert conn.execute("SELECT is_active FROM users WHERE id = ?", (member,)).fetchone()[0] == 1
    found = [i for i in inbox.get_inbox(conn, _uid(conn, "admin1"), "admin") if i["type"] == "retired_account"]
    assert [i["target_user_id"] for i in found] == [member]


def test_the_last_admin_cannot_be_retired(w):
    conn = w["conn"]
    c = w["client"]
    _login(c, "hr1", "hrpass")
    oid = w["order"](kind="retire", human_id=w["admin"], reason="x").json()["id"]
    conn.execute("UPDATE users SET role = 'manager', is_hr = 1 WHERE username = 'admin2'")
    conn.commit()
    _login(c, "admin2", "admin2pass")
    assert c.post(f"/api/personnel-orders/{oid}/decide", json={"approve": True}).status_code in (400, 403)
    assert _row(w, "admin")["availability"] == "available"


def test_leave_and_concurrent_posts(w):
    conn, c = w["conn"], w["client"]
    assert w["order"](kind="leave", human_id=w["member"], until=LATER).json()["status"] == "applied"
    row = conn.execute("SELECT starts_on, ends_on, reason FROM resource_absences WHERE resource_id = ?", (w["member"],)).fetchone()
    assert tuple(row) == (TODAY, LATER, "휴직")
    w["order"](kind="concurrent", human_id=w["member"], unit_id=w["top"])
    units = {u["id"]: u for u in c.get("/api/org-units").json()}
    assert units[w["top"]]["concurrent"] == ["사원"] and units[w["top"]]["members"] == 1
    w["order"](kind="concurrent", human_id=w["member"], unit_id=w["top"], on=False)
    assert {u["id"]: u for u in c.get("/api/org-units").json()}[w["top"]]["concurrent"] == []


# ---------------------------------------------------------------- 그날이 됐는데 적용할 수 없으면

@pytest.mark.parametrize("spoil, why", [
    ("UPDATE org_units SET is_active = 0 WHERE name = '새 부서'", "부서를 찾을 수 없습니다"),
    ("UPDATE users SET is_hr = 0 WHERE username = 'hr1'", "권한이 없습니다"),
    ("UPDATE human_pool SET availability = 'offboarded' WHERE name = '사원'", "이미 퇴사"),
])
def test_an_order_that_no_longer_makes_sense_is_reported(w, monkeypatch, spoil, why):
    conn, c = w["conn"], w["client"]
    unit = c.post("/api/org-units", json={"name": "새 부서"}).json()["id"]
    _login(c, "hr1", "hrpass")
    oid = w["order"](kind="place", human_id=w["member"], org_unit_id=unit, effective_on=LATER).json()["id"]
    conn.execute(spoil)
    conn.commit()
    monkeypatch.setattr(personnel_orders, "_today", lambda: date.today() + timedelta(days=10))
    assert personnel_orders.apply_due(conn) == 0
    row = conn.execute("SELECT status, error FROM personnel_orders WHERE id = ?", (oid,)).fetchone()
    assert row["status"] == "failed" and why in row["error"] and _row(w, "member")["org_unit_id"] == w["team"]
    assert [i for i in inbox.get_inbox(conn, _uid(conn, "admin1"), "admin") if i["type"] == "personnel_failed"]


def test_a_head_without_the_right_account_type_is_pointed_out(w):
    conn, c = w["conn"], w["client"]
    unit = c.post("/api/org-units", json={"name": "새 부서"}).json()["id"]
    w["order"](kind="head", unit_id=unit, head_human_id=w["member"])
    seen = lambda: [i["target_user_id"] for i in inbox.get_inbox(conn, _uid(conn, "admin1"), "admin") if i["type"] == "head_without_role"]  # noqa: E731
    assert seen() == [_uid(conn, "member1")]
    c.patch(f"/api/users/{_uid(conn, 'member1')}/role", json={"role": "manager"})
    assert seen() == []
