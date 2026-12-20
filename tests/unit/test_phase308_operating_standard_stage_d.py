"""운영 표준 Stage D(2026-12-17) — 경영 화면(GOV-01·02·03, PPL-08, EVD-08)·결정권 매트릭스(ACC-05·06)·금지선(GOV-04)·
자동 채점 보정과 표본률(EVD-04·06)·도구 출처와 벤더 계약(SEC-04, GOV-05)."""

from __future__ import annotations

import pytest

from tests.unit.test_phase293_org_structure import _login, _uid


# ---------------------------------------------------------------- PPL-08 감독 부하

def test_supervision_load_flags_over_cap(client_and_conn):
    from hair_platform import operating_review

    _client, conn = client_and_conn
    mgr = _uid(conn, "manager1")
    for _ in range(80):  # 80건 × 10분 = 13.3시간 > 40시간의 30%(12시간)
        conn.execute("INSERT INTO audit_log (actor_id, action, subject_type, subject_id) VALUES (?, 'approval_approved', 'approval', 1)", (mgr,))
    conn.commit()
    s = operating_review.supervision_load(conn)
    row = next(x for x in s["supervisors"] if x["user_id"] == mgr)
    assert row["decisions"] == 80 and row["available_hours"] == 40.0 and row["over_cap"] and "감독자를 늘리세요" in row["advice"]
    assert s["over_cap"] == 1 and s["cap"] == 0.3
    h = conn.execute("INSERT INTO human_pool (name, role, user_id, weekly_hours) VALUES ('매니저', '팀장', ?, 60)", (mgr,)).lastrowid
    conn.commit()
    assert h and not next(x for x in operating_review.supervision_load(conn)["supervisors"] if x["user_id"] == mgr)["over_cap"]


# ---------------------------------------------------------------- GOV-03 다섯 지표·GOV-02 6개 축·GOV-01 포트폴리오

def test_stage_gate_six_axes_and_portfolio(client_and_conn):
    client, conn = client_and_conn
    _login(client, "manager1")
    g = client.get("/api/operating-review/stage-gate").json()
    assert set(g) == {"days", "owner_rate", "decision_record_rate", "strong_evidence_rate", "knowledge_citation_rate", "supervision_load"}
    assert g["owner_rate"]["active"] >= 0 and "rate" in g["knowledge_citation_rate"]
    axes = client.get("/api/operating-review/six-axes").json()
    assert {"throughput", "quality", "speed", "cost", "risk", "morale", "business"} <= set(axes)
    p = client.get("/api/operating-review/portfolio").json()
    assert p["month"] and isinstance(p["agents"], list)
    aid = conn.execute("SELECT id FROM agent_pool LIMIT 1").fetchone()[0]
    assert client.put(f"/api/operating-review/portfolio/{aid}", json={"decision": ""}).status_code == 400
    assert client.put(f"/api/operating-review/portfolio/{aid}", json={"decision": "유지 — 다음 달 재인증 결과 보고 확대"}).status_code == 200
    row = next(a for a in client.get("/api/operating-review/portfolio").json()["agents"] if a["agent_id"] == aid)
    assert row["decision"]["decision"].startswith("유지") and row["decision"]["decided_by_name"] == "manager1"
    _login(client, "member1")
    assert client.get("/api/operating-review/stage-gate").status_code == 403


def test_decision_record_rate_counts_complete_records(client_and_conn):
    from hair_platform import operating_review
    from tests.unit.test_phase305_operating_standard_stage_a import _deliverable

    _client, conn = client_and_conn
    mgr = _uid(conn, "manager1")
    aid = conn.execute("INSERT INTO agent_pool (role_name, skill_tags, status, owner_user_id) VALUES ('작성', '[]', 'active', ?)", (mgr,)).lastrowid
    full, bare = _deliverable(conn, mgr, aid), _deliverable(conn, mgr, aid)
    conn.execute("INSERT INTO agent_evaluations (deliverable_id, gate_scores) VALUES (?, '{}')", (full,))
    conn.execute("INSERT INTO approvals (requested_by, subject_type, subject_id, status, approved_by) VALUES (?, 'deliverable', ?, 'approved', ?)",
                 (mgr, full, mgr))
    conn.commit()
    r = operating_review._decision_record_rate(conn, 90)
    assert r["complete"] >= 1 and r["deliverables"] >= 2 and bare


# ---------------------------------------------------------------- GOV-04 금지선

def test_red_lines_lock_and_require_explicit_removal(client_and_conn):
    client, conn = client_and_conn
    tool = conn.execute("SELECT id FROM tool_pool LIMIT 1").fetchone()[0]
    aid = conn.execute("SELECT id FROM agent_pool LIMIT 1").fetchone()[0]
    doc = conn.execute("INSERT INTO documents (filename, uploaded_by) VALUES ('규정.md', ?)", (_uid(conn, "admin1"),)).lastrowid
    conn.commit()
    _login(client, "admin1")
    assert client.post("/api/red-lines", json={"kind": "tool", "ref_id": tool, "note": ""}).status_code == 400
    for kind, ref in (("tool", tool), ("agent", aid), ("document", doc)):
        assert client.post("/api/red-lines", json={"kind": kind, "ref_id": ref, "note": "카운슬 12월 결정"}).status_code == 200
    assert conn.execute("SELECT approval FROM tool_pool WHERE id = ?", (tool,)).fetchone()[0] == "ask"  # 바로 적용
    assert conn.execute("SELECT risk_tier FROM agent_pool WHERE id = ?", (aid,)).fetchone()[0] == "high"
    assert conn.execute("SELECT local_only FROM documents WHERE id = ?", (doc,)).fetchone()[0] == 1
    # 금지선에 오른 것은 설정 화면에서 풀 수 없다(관리자라도)
    assert client.put(f"/api/tool-pool/{tool}/approval", json={"approval": "auto"}).json()["detail"] == "red_line_locked"
    assert client.put(f"/api/agent-pool/{aid}/risk-tier", json={"risk_tier": "low"}).json()["detail"] == "red_line_locked"
    assert client.put(f"/api/data-sources/document/{doc}/local-only", json={"local_only": False}).json()["detail"] == "red_line_locked"
    _login(client, "manager1")
    assert client.post(f"/api/red-lines/tool/{tool}/remove", json={"reason": "카운슬 재검토 결과 해제"}).status_code == 403
    _login(client, "admin1")
    assert client.post(f"/api/red-lines/tool/{tool}/remove", json={"reason": "짧음"}).status_code == 400
    assert client.post(f"/api/red-lines/tool/{tool}/remove", json={"reason": "카운슬 1월 재검토 결과 해제"}).status_code == 200
    assert client.put(f"/api/tool-pool/{tool}/approval", json={"approval": "auto"}).status_code == 200
    assert conn.execute("SELECT COUNT(*) FROM audit_log WHERE action IN ('red_line_added', 'red_line_removed')").fetchone()[0] == 4


def test_gov04_org_check_tracks_red_line_candidate_review(client_and_conn):
    """추천 금지선 후보가 있는데 하나도 안 보면 확인할 때, 후보마다 하나씩 보면 끝났다로 본다(GOV-04, 2026-12-20)."""
    from hair_platform import governance

    client, conn = client_and_conn
    _login(client, "admin1")
    starters = governance.red_line_starters(conn)
    assert any(s["candidates"] for s in starters)  # 기본 시드에 계약·채용 등 이름이 걸리는 후보가 있다
    checks = {c["key"]: c for c in client.get("/api/org-checks").json()}
    assert checks["gov04_red_lines"]["status"] is None and checks["gov04_red_lines"]["clause"] == "GOV-04"
    for s in starters:
        if s["candidates"]:
            c = s["candidates"][0]
            assert client.post("/api/red-lines", json={"kind": c["kind"], "ref_id": c["ref_id"], "note": "검토 완료"}).status_code == 200
    checks = {c["key"]: c for c in client.get("/api/org-checks").json()}
    assert checks["gov04_red_lines"]["status"] == "done" and checks["gov04_red_lines"]["auto"]


# ---------------------------------------------------------------- EVD-04 보정·EVD-06 표본률

def test_sample_rate_follows_error_rate(client_and_conn):
    from hair_platform import approval_assist

    _client, conn = client_and_conn
    tid = conn.execute("INSERT INTO pipeline_templates (name) VALUES ('견적')").lastrowid
    conn.execute("PRAGMA foreign_keys = OFF")

    def sampled(n, rejected, start):
        for i in range(n):
            conn.execute("INSERT INTO approval_recommendations (run_stage_id, template_id, stage_id, risk_level, risk_score, recommended, "
                         "sampled, decided) VALUES (?, ?, 1, 'low', 0.1, 'approve', 1, ?)",
                         (start + i, tid, "rejected" if i < rejected else "approved"))
        conn.commit()

    assert approval_assist.sample_every(conn, tid)["every"] == approval_assist.SAMPLE_EVERY  # 표본 부족
    sampled(20, 0, 1000)
    assert approval_assist.sample_every(conn, tid)["every"] == 10  # 두 분기가 지나기 전에는 줄이지 않는다
    conn.execute("INSERT INTO approval_recommendations (run_stage_id, template_id, stage_id, risk_level, risk_score, recommended, sampled, "
                 "decided, created_at) VALUES (900, ?, 1, 'low', 0.1, 'approve', 1, 'approved', datetime('now', '-200 days'))", (tid,))
    assert approval_assist.sample_every(conn, tid)["every"] == 20  # 두 분기 동안 오류 없음 → 절반(5%)
    sampled(1, 1, 1900)
    assert approval_assist.sample_every(conn, tid)["every"] == 10  # 오류가 나오면 설정값으로
    sampled(4, 4, 2000)
    r = approval_assist.sample_every(conn, tid)
    assert r["every"] == 3 and r["error_rate"] == 0.2  # 오류 잦음 → 자주


def test_uncalibrated_auto_eval_is_excluded_from_evidence(client_and_conn, monkeypatch):
    from hair_platform import agent_ownership, evaluation_calibration

    _client, conn = client_and_conn
    aid = conn.execute("SELECT id FROM agent_pool LIMIT 1").fetchone()[0]
    monkeypatch.setattr(evaluation_calibration, "trust", lambda c, days=90: {"overall_ok": False})
    ev = agent_ownership.evidence(conn, aid)
    aux = [c for c in ev["checks"] if c["rank"] == 5]
    assert aux and all(c.get("excluded") and not c["ok"] and "일치도 미달" in c["now"] for c in aux)


def test_calibration_trust_needs_enough_samples(client_and_conn):
    from hair_platform import evaluation_calibration

    _client, conn = client_and_conn
    evaluation_calibration._trust_cache.clear()
    t = evaluation_calibration.trust(conn)
    assert t["overall_ok"] is None and t["excluded"] == [] and t["kappa_min"] == 0.6


# ---------------------------------------------------------------- SEC-04 도구 출처·GOV-05 벤더 계약

def test_tool_provenance_and_vendor_risks(client_and_conn):
    from hair_platform import quarterly_review

    client, conn = client_and_conn
    tool = conn.execute("INSERT INTO tool_pool (name, kind, config) VALUES ('외부 MCP', 'mcp_remote', '{}')").lastrowid
    conn.execute("INSERT INTO model_registry (provider, name) VALUES ('openai', 'gpt-x')")
    conn.commit()
    q = quarterly_review.overview(conn)
    assert tool in [t["id"] for t in q["unreviewed_tools"]]
    assert {r["provider"] for r in q["vendor_risks"]} >= {"openai"}
    _login(client, "admin1")
    assert client.put(f"/api/tool-pool/{tool}/provenance", json={"source_ref": ""}).status_code == 400
    assert client.put(f"/api/tool-pool/{tool}/provenance", json={"source_ref": "https://github.com/x/mcp"}).status_code == 200
    v = client.put("/api/vendor-contracts/openai", json={"checked": ["liability", "log_access", "change_notice", "data_processing",
                                                                     "incident_notice", "exit", "subprocessors", "bogus"],
                                                         "non_negotiable": ["liability"]}).json()
    assert [r for r in v["risks"] if r["provider"] == "openai"] == [{"provider": "openai", "item": "책임·면책 범위", "why": "협상할 수 없음"}]
    q = quarterly_review.overview(conn)
    assert tool not in [t["id"] for t in q["unreviewed_tools"]]


@pytest.mark.parametrize("path", ["/api/red-lines", "/api/vendor-contracts", "/api/tool-provenance"])
def test_member_cannot_read_governance(client_and_conn, path):
    client, _conn = client_and_conn
    _login(client, "member1")
    assert client.get(path).status_code == 403


# ---------------------------------------------------------------- 조직이 확인할 몫(SEC-07, PPL-02·03·10, GOV-05)

def test_org_checks_manual_and_auto(client_and_conn):
    from hair_platform import quarterly_review

    client, conn = client_and_conn
    _login(client, "admin1")
    checks = {c["key"]: c for c in client.get("/api/org-checks").json()}
    assert set(checks) == {"sec07", "ppl03", "ppl02", "ppl10", "gov05", "gov05_privacy", "ppl04", "ppl11", "lcy11", "gov06", "gov04_red_lines"} and \
        checks["ppl03"]["clause"] == "PPL-03"
    assert checks["ppl03"]["status"] is None
    assert client.put("/api/org-checks/ppl03", json={"status": "done", "note": ""}).status_code == 400
    assert client.put("/api/org-checks/nope", json={"status": "done", "note": "확인했습니다"}).status_code == 400
    r = client.put("/api/org-checks/ppl03", json={"status": "not_applicable", "note": "상시 근로자 20명"}).json()
    c = next(x for x in r if x["key"] == "ppl03")
    assert c["status"] == "not_applicable" and c["checked_by_name"] == "admin1"
    open_keys = {c["key"] for c in quarterly_review.overview(conn)["org_checks_open"]}
    assert "ppl03" not in open_keys and "sec07" in open_keys
    # GOV-05는 벤더 계약 기록에서 저절로 — 외부 공급자의 일곱 항목을 다 확인하면 '확인함'
    conn.execute("DELETE FROM model_registry WHERE provider != 'ollama'")
    conn.execute("INSERT INTO model_registry (provider, name) VALUES ('anthropic', 'm')")
    conn.commit()
    assert next(x for x in client.get("/api/org-checks").json() if x["key"] == "gov05")["status"] is None
    client.put("/api/vendor-contracts/anthropic", json={"checked": ["liability", "log_access", "change_notice", "data_processing",
                                                                   "incident_notice", "exit", "subprocessors"]})
    g = next(x for x in client.get("/api/org-checks").json() if x["key"] == "gov05")
    assert g["status"] == "done" and g["auto"] is True
    assert client.put("/api/org-checks/ppl03", json={"status": "clear"}).status_code == 200
    _login(client, "manager1")
    assert client.put("/api/org-checks/sec07", json={"status": "done", "note": "확인했습니다"}).status_code == 403


def test_factory_reset_clears_people_and_data_red_lines(client_and_conn):
    """초기화는 계정을 다 지우므로 사람을 가리키는 결정권 칸·대체 담당자와, 지워지는 자료에 걸린 금지선을 함께 비운다."""
    from hair_platform import data_admin, governance

    _client, conn = client_and_conn
    admin, member = _uid(conn, "admin1"), _uid(conn, "member1")
    agent = conn.execute("SELECT id FROM agent_pool ORDER BY id LIMIT 1").fetchone()[0]
    tool = conn.execute("SELECT id FROM tool_pool ORDER BY id LIMIT 1").fetchone()[0]
    doc = conn.execute("INSERT INTO documents (filename, uploaded_by) VALUES ('규정.md', ?)", (admin,)).lastrowid
    conn.execute("UPDATE agent_pool SET fallback_user_id = ? WHERE id = ?", (member, agent))
    conn.commit()
    conn.execute("INSERT INTO decision_rights (decision, cell, user_ids) VALUES ('deploy', 'A', ?)", (f"[{admin}]",))  # 예전에 적은 자료
    governance.add_red_line(conn, admin, "tool", tool, "카운슬 결정")
    governance.add_red_line(conn, admin, "document", doc, "카운슬 결정")
    data_admin.reset_to_factory_state(conn)
    assert conn.execute("SELECT COUNT(*) FROM decision_rights").fetchone()[0] == 0
    assert conn.execute("SELECT fallback_user_id FROM agent_pool WHERE id = ?", (agent,)).fetchone()[0] is None
    assert [r[0] for r in conn.execute("SELECT kind FROM red_lines")] == ["tool"]


def test_member_sees_halt_button_on_agent_deliverable_and_can_halt(client_and_conn):
    """구성원용 긴급정지(ACC-04) — 결과물을 받는 사람(요청자)의 워크스페이스 카드에 버튼이 보이고, 실제로 멈출 수 있다.
    관련 없는 구성원·열람자에게는 보이지 않는다(서버가 같은 판단 함수를 쓴다)."""
    from tests.unit.test_phase305_operating_standard_stage_a import _deliverable

    client, conn = client_and_conn
    member = _uid(conn, "member1")
    agent = conn.execute("SELECT id FROM agent_pool WHERE status = 'active' ORDER BY id LIMIT 1").fetchone()[0]
    did = _deliverable(conn, member, agent)
    task = conn.execute("SELECT task_id FROM deliverables WHERE id = ?", (did,)).fetchone()[0]
    _login(client, "member1")
    items = client.get(f"/api/tasks/{task}/deliverables").json()
    assert items[0]["author_halt"] == {"agent_id": agent, "status": "active", "can_halt": True, "can_lower": False}
    assert client.post(f"/api/agent-pool/{agent}/halt", json={"reason": "엉뚱한 금액을 계속 씀"}).status_code == 200
    assert client.get(f"/api/tasks/{task}/deliverables").json()[0]["author_halt"]["status"] == "halted"
    # 결과물을 받은 적 없는 사람 — 구성원은 멈출 수 있고 열람자는 안 된다
    agent2 = conn.execute("SELECT id FROM agent_pool WHERE status = 'active' AND id != ? ORDER BY id LIMIT 1", (agent,)).fetchone()[0]
    did2 = _deliverable(conn, _uid(conn, "admin1"), agent2)
    task2 = conn.execute("SELECT task_id FROM deliverables WHERE id = ?", (did2,)).fetchone()[0]
    from hair_platform import agent_ownership

    viewer = conn.execute("SELECT * FROM users WHERE username = 'viewer1'").fetchone()
    other = conn.execute("SELECT * FROM users WHERE username = 'member1'").fetchone()
    a2 = conn.execute("SELECT * FROM agent_pool WHERE id = ?", (agent2,)).fetchone()
    assert agent_ownership.can_halt(conn, viewer, a2) is False and agent_ownership.can_halt(conn, other, a2) is True  # 열람자만 빼고 누구나(2026-12-19)
    assert task2


def test_member_can_object_from_deliverable_card(client_and_conn):
    """자동화된 결정의 거부·설명 요구(PPL-05) — 결재 화면에 오지 않는 요청자(대상자)도 워크스페이스 결과물 카드에서 넣는다."""
    from tests.unit.test_phase307_operating_standard_stage_c import _pipeline_deliverable

    client, conn = client_and_conn
    member = _uid(conn, "member1")
    tid, d = _pipeline_deliverable(conn, member)
    task = conn.execute("SELECT task_id FROM deliverables WHERE id = ?", (d,)).fetchone()[0]
    _login(client, "member1")
    card = next(x for x in client.get(f"/api/tasks/{task}/deliverables").json() if x["id"] == d)
    assert "automated_decision" not in card  # 표시 전에는 없다
    _login(client, "admin1")
    assert client.put(f"/api/pipeline-templates/{tid}/automated-decision", json={"on": True}).status_code == 200
    _login(client, "member1")
    card = next(x for x in client.get(f"/api/tasks/{task}/deliverables").json() if x["id"] == d)
    assert card["automated_decision"]["automated"] is True and card["automated_decision"]["objections"] == []
    r = client.post(f"/api/deliverables/{d}/objection", json={"kind": "explain", "reason": "탈락 이유를 알고 싶습니다"})
    assert r.status_code == 201 and r.json()["due_at"]
    card = next(x for x in client.get(f"/api/tasks/{task}/deliverables").json() if x["id"] == d)
    assert [o["kind"] for o in card["automated_decision"]["objections"]] == ["explain"]
