"""백서 부합도 개선 2차(2026-12-19) — 지나친 것을 던다: 폐지 조항 제거, 차단을 알림으로, 설정 네 가지, 에이전트 카드 묶음."""

from __future__ import annotations

import pytest

from hair_platform import approval_assist, goals, governance, inbox, operating_review, org_policy
from hair_platform import pipeline_runtime as pr
from tests.unit.test_phase293_org_structure import _login, _uid


def test_retired_matrix_is_gone_but_old_records_stay(client_and_conn):
    client, conn = client_and_conn
    conn.execute("INSERT INTO decision_rights (decision, cell, user_ids) VALUES ('deploy', 'A', '[1]')")
    conn.commit()
    governance.ensure_schema(conn)
    _login(client, "admin1")
    assert client.get("/api/decision-rights").status_code == 404
    assert conn.execute("SELECT COUNT(*) FROM decision_rights").fetchone()[0] == 1


def test_oversight_settings_have_defaults_limits_and_a_record(client_and_conn):
    client, conn = client_and_conn
    assert org_policy.oversight(conn) == {"supervision_cap_pct": 30, "sample_rate_pct": 10}
    _login(client, "manager1")
    assert client.put("/api/org-policy/oversight", json={"supervision_cap_pct": 40}).status_code == 403
    _login(client, "admin1")
    for bad in ({"supervision_cap_pct": 5}, {"sample_rate_pct": 101}, {"sample_rate_pct": "많이"}, {"sample_rate_pct": True}):
        assert client.put("/api/org-policy/oversight", json=bad).status_code == 400
    assert client.put("/api/org-policy/oversight", json={"supervision_cap_pct": 40}).json() == {"supervision_cap_pct": 40, "sample_rate_pct": 10}
    assert client.get("/api/org-policy").json()["oversight"]["supervision_cap_pct"] == 40
    assert operating_review.supervision_load(conn)["cap"] == 0.4
    assert conn.execute("SELECT COUNT(*) FROM audit_log WHERE action = 'org_policy_oversight_changed'").fetchone()[0] == 1
    client.put("/api/org-policy/retention", json={"days": 730})  # 같은 행의 다른 설정을 지우지 않는다
    assert org_policy.oversight(conn)["supervision_cap_pct"] == 40 and org_policy.retention_days(conn) == 730


@pytest.mark.parametrize(("rate", "start", "bad"), [(20, 5, 3), (10, 10, 3), (5, 20, 3), (100, 1, 1)])
def test_sample_rate_sets_the_starting_interval(client_and_conn, rate, start, bad):
    _client, conn = client_and_conn
    admin = _uid(conn, "admin1")
    tid = pr.create_pipeline_template(conn, admin, "보고")
    org_policy.set_oversight(conn, admin, {"sample_rate_pct": rate})
    assert approval_assist.sample_every(conn, tid)["every"] == start
    conn.execute("PRAGMA foreign_keys = OFF")

    def decide(n, decided, base):
        conn.executemany("INSERT INTO approval_recommendations (run_stage_id, template_id, stage_id, risk_level, risk_score, recommended, "
                         "sampled, decided) VALUES (?, ?, 1, 'low', 0, 'approve', 1, ?)", [(base + i, tid, decided) for i in range(n)])
    decide(20, "approved", 1000)
    assert approval_assist.sample_every(conn, tid)["every"] == start  # 두 분기가 지나야 줄인다
    decide(5, "rejected", 2000)
    assert approval_assist.sample_every(conn, tid)["every"] == bad


def test_red_line_targets_are_chosen_by_name(client_and_conn):
    client, conn = client_and_conn
    tid = conn.execute("INSERT INTO tool_pool (name, kind) VALUES ('거래처 송금', 'custom_python')").lastrowid
    conn.commit()
    _login(client, "manager1")
    assert client.get("/api/red-lines/targets").status_code == 403
    _login(client, "admin1")
    r = client.get("/api/red-lines/targets").json()
    assert {"kind": "tool", "kind_label": "사람 승인 필수 도구", "ref_id": tid, "name": "거래처 송금"} in r["targets"]
    assert [s["label"] for s in r["starters"]] == ["지급", "계약", "채용·해고", "고객에게 나가는 확정 안내", "개인정보"]
    pay = r["starters"][0]
    assert tid in [c["ref_id"] for c in pay["candidates"]] and pay["set"] == 0
    assert conn.execute("SELECT COUNT(*) FROM red_lines").fetchone()[0] == 0  # 저절로 올리지 않는다
    client.post("/api/red-lines", json={"kind": "tool", "ref_id": tid, "note": "지급은 사람이 확인"})
    r = client.get("/api/red-lines/targets").json()
    assert tid not in [t["ref_id"] for t in r["targets"] if t["kind"] == "tool"] and r["starters"][0]["set"] == 1


def test_goal_with_empty_card_shows_in_portfolio(client_and_conn):
    _client, conn = client_and_conn
    admin = _uid(conn, "admin1")
    role = conn.execute("SELECT sa.role_name, s.pipeline_template_id FROM pipeline_stage_agents sa JOIN pipeline_stages s ON s.id = sa.stage_id "
                        "JOIN agent_pool a ON a.role_name = sa.role_name WHERE a.status = 'active' LIMIT 1").fetchone()
    aid = conn.execute("SELECT id FROM agent_pool WHERE role_name = ? AND status = 'active'", (role[0],)).fetchone()[0]
    risk_texts = lambda: [r["text"] for r in operating_review.portfolio(conn, 30, aid)["agents"][0]["risks"]]  # noqa: E731
    assert "목표에 이었는데 가치 카드가 빔" not in risk_texts()
    assert "손절 기준" in goals.set_template_goal(conn, admin, role[1], goals.create_goal(conn, admin, "시간 단축")["id"])
    assert "목표에 이었는데 가치 카드가 빔" in risk_texts()


def test_portfolio_risks_carry_a_kind_for_screen_filtering(client_and_conn):
    """2026-12-27, 관제 개선 — 예전엔 화면이 리스크 문구를 보고 드리프트·보안·품질을 추정했다(휴리스틱). 지금은
    `operating_review.portfolio()`가 직접 분류해 준다 — 정지됨·책임자 없음 같은 운영/거버넌스 신호는 "other"."""
    _client, conn = client_and_conn
    aid = conn.execute("SELECT id FROM agent_pool WHERE status = 'active' LIMIT 1").fetchone()[0]
    conn.execute("UPDATE agent_pool SET status = 'halted', owner_user_id = NULL WHERE id = ?", (aid,))
    conn.commit()
    risks = operating_review.portfolio(conn, 30, aid)["agents"][0]["risks"]
    by_text = {r["text"]: r["kind"] for r in risks}
    assert by_text["정지됨"] == "other"
    assert by_text["책임자 없음"] == "other"


def test_every_agent_card_belongs_to_one_group(client_and_conn):
    _client, conn = client_and_conn
    agent_types = {t for t in inbox._ORDER if t.startswith(("agent_", "incident_"))}
    assert agent_types == set(inbox.AGENT_GROUPS) and set(inbox.AGENT_GROUPS.values()) == {"sign", "stopped", "watch"}
    item = next(i for i in inbox.get_inbox(conn, _uid(conn, "admin1"), "admin") if i["type"] == "agent_owner_unassigned")
    assert item["agent_group"] == "watch"
