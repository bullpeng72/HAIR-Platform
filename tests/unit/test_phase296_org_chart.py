"""조직도(2026-12-11) — 배정 그림이 아니라 부서·사람·소속 에이전트. 모두가 보므로 민감한 것은 넣지 않는다."""

from __future__ import annotations

import json

import pytest

from tests.unit.test_phase293_org_structure import _login, _person, _uid, org  # noqa: F401 — 픽스처


def _chart(w, who="admin1", pw=None):
    _login(w["client"], who, pw)
    return w["client"].get("/api/org-structure").json()


def _unit(chart, name):
    return next(u for u in chart["units"] if u["name"] == name)


def test_everyone_is_where_they_belong(org):  # noqa: F811
    conn = org["conn"]
    _person(conn, "나간 사람", org_unit_id=org["team"], availability="offboarded")
    titles = {r["name"]: r["id"] for r in conn.execute("SELECT id, name FROM job_levels")}
    senior = _person(conn, "하 과장", org_unit_id=org["team"], grade_id=titles["과장"])
    conn.execute("UPDATE human_pool SET grade_id = ? WHERE id = ?", (titles["사원"], org["member"]))
    conn.execute("INSERT INTO org_concurrent (human_id, unit_id) VALUES (?, ?)", (org["hr"], org["team"]))
    conn.commit()
    d = _chart(org)
    team = _unit(d, "영업1팀")
    assert [(m["name"], m["is_head"], m["concurrent"]) for m in team["members"]] == [
        ("팀장", True, False), ("하 과장", False, False), ("사원", False, False), ("인사", False, True)]  # 부서장 → 직급순 → 겸직
    assert team["parent_id"] == _unit(d, "영업본부")["id"] and senior
    assert sorted(p["name"] for p in d["unplaced"]) == ["대표", "인사"]
    assert d["counts"]["people"] == 6 and d["counts"]["units"] == 2


def test_a_head_from_another_unit_still_shows(org):  # noqa: F811
    org["conn"].execute("UPDATE org_units SET head_human_id = ? WHERE id = ?", (org["m1"], org["team"]))
    org["conn"].commit()
    team = _unit(_chart(org), "영업1팀")["members"]
    assert (team[0]["name"], team[0]["is_head"], team[0]["concurrent"]) == ("본부장", True, True)


def test_agents_sit_with_their_unit_and_owner(org):  # noqa: F811
    conn = org["conn"]
    conn.execute("INSERT INTO agent_pool (role_name, skill_tags, status, org_unit_id, owner_user_id) VALUES ('팀 비서', '[]', 'active', ?, ?)", (org["team"], _uid(conn, "manager2")))
    conn.execute("INSERT INTO agent_pool (role_name, skill_tags, status, org_unit_id) VALUES ('없어진 부서 비서', '[]', 'active', 9999)")
    conn.execute("INSERT INTO agent_pool (role_name, skill_tags, status, org_unit_id) VALUES ('쉬는 비서', '[]', 'deprecated', ?)", (org["team"],))
    conn.commit()
    d = _chart(org)
    assert _unit(d, "영업1팀")["agents"] == [{"name": "팀 비서", "owner": "팀장"}]
    assert "없어진 부서 비서" in [a["name"] for a in d["shared_agents"]]  # 어디에도 안 나오는 일은 없다
    assert len(d["shared_agents"]) + 1 == d["counts"]["agents"]


@pytest.mark.parametrize("who, pw", [("member1", "memberpass"), ("viewer1", "viewerpass")])
def test_anyone_may_look_but_nothing_private_is_there(org, who, pw):  # noqa: F811
    org["conn"].execute("UPDATE human_pool SET cost_estimate = 777, performance_score = 0.777, hourly_rate = 777, employee_id = '777' || id")
    org["conn"].commit()
    d = _chart(org, who, pw)
    assert "777" not in json.dumps(d)
    if who == "member1":
        assert d["me"] == {"unit": "영업본부/영업1팀", "boss": "팀장"} and [m["name"] for m in _unit(d, "영업1팀")["members"] if m["is_me"]] == ["사원"]
    else:
        assert d["me"] is None
    org["client"].post("/logout")
    assert org["client"].get("/api/org-structure").status_code == 401


def test_finished_work_leaves_the_assignment_map(org):  # noqa: F811
    c, conn = org["client"], org["conn"]
    me = _uid(conn, "admin1")
    b = conn.execute("INSERT INTO briefs (submitted_by, raw_text) VALUES (?, 'x')", (me,)).lastrowid
    for role, status in (("끝난 일", "done"), ("하는 일", "in_progress")):
        t = conn.execute("INSERT INTO tasks (brief_id, role_name, status) VALUES (?, ?, ?)", (b, role, status)).lastrowid
        conn.execute("INSERT INTO assignments (task_id, resource_type, resource_id, requested_by, status) VALUES (?, 'human', ?, ?, 'confirmed')", (t, org["member"], me))
    conn.commit()
    assert [r["role_name"] for x in c.get("/api/org-chart").json() for r in x["reports"]] == ["하는 일"]


def test_making_someone_the_head_places_them_if_they_have_no_unit(org):  # noqa: F811
    c, conn = org["client"], org["conn"]
    conn.execute("UPDATE users SET is_hr = 0")
    conn.commit()
    unit = lambda who: conn.execute("SELECT org_unit_id, department FROM human_pool WHERE id = ?", (org[who],)).fetchone()[:]  # noqa: E731
    new = c.post("/api/org-units", json={"name": "인사팀", "parent_id": org["top"]}).json()["id"]
    c.patch(f"/api/org-units/{new}", json={"head_human_id": org["hr"]})
    assert unit("hr") == (new, "영업본부/인사팀")
    assert conn.execute("SELECT manager_id FROM users WHERE username = 'hr1'").fetchone()[0] == _uid(conn, "manager1")  # 상사도 정해진다
    c.patch(f"/api/org-units/{new}", json={"head_human_id": org["m2"], "reason": "겸임"})
    assert unit("m2")[0] == org["team"]  # 이미 부서가 있으면 옮기지 않는다
    assert unit("hr")[0] == new  # 부서장에서 물러나도 부서는 그대로
    assert [p["name"] for p in _chart(org)["unplaced"]] == ["대표"]


def test_an_hr_manager_cannot_place_themselves_this_way(org):  # noqa: F811
    c, conn = org["client"], org["conn"]
    new = c.post("/api/org-units", json={"name": "인사팀"}).json()["id"]
    _login(c, "hr1", "hrpass")
    assert c.patch(f"/api/org-units/{new}", json={"head_human_id": org["hr"]}).json()["order"]["status"] == "waiting"
    assert conn.execute("SELECT org_unit_id FROM human_pool WHERE id = ?", (org["hr"],)).fetchone()[0] is None
