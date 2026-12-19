"""운영 표준 Stage C(2026-12-17) — 가치·지식·사람.

- VAL-01·03 가치 가설 카드 — 목표에 이을 때 빈칸을 알리고 자동 승인을 켜기 전에는 다 채워야 하며, 손절 기준을 바꾸면 이력이 남는다.
"""

from __future__ import annotations

from hair_platform import approval_assist, goals, value_hypothesis
from hair_platform import pipeline_runtime as pr
from tests.unit.test_phase293_org_structure import _login, _uid

CARD = {"value_source": "검토 시간 단축", "metric": "건당 처리 시간", "baseline": "3시간", "target": "1시간",
        "deadline": "2027-03-31", "stop_rule": "기한까지 2시간 못 내리면 중단", "rollback": "자동 승인 끄기"}


# ---------------------------------------------------------------- VAL-01·03 가치 가설 카드

def test_linking_a_goal_reports_an_incomplete_value_card(client_and_conn):
    client, conn = client_and_conn
    admin = _uid(conn, "admin1")
    tid = pr.create_pipeline_template(conn, admin, "견적 자동화")
    g = goals.create_goal(conn, admin, "견적 시간 단축")
    _login(client, "manager1")
    r = client.put(f"/api/pipeline-templates/{tid}/goal", json={"goal_id": g["id"]})
    assert r.status_code == 200 and "손절 기준" in r.json()["value_card_missing"]  # 막지 않고 알린다(2026-12-19)
    half = client.put(f"/api/pipeline-templates/{tid}/value-hypothesis", json={"value_source": "시간", "metric": "건당 시간"}).json()
    assert not half["complete"] and "기준선" in half["missing"]
    assert client.put(f"/api/pipeline-templates/{tid}/value-hypothesis", json=CARD).json()["complete"] is True
    assert client.put(f"/api/pipeline-templates/{tid}/goal", json={"goal_id": g["id"]}).json()["value_card_missing"] == []
    assert client.put(f"/api/pipeline-templates/{tid}/goal", json={"goal_id": None}).status_code == 200  # 끊기는 언제나


def test_auto_approval_needs_the_card(client_and_conn):
    _client, conn = client_and_conn
    admin = _uid(conn, "admin1")
    tid = pr.create_pipeline_template(conn, admin, "보고")
    from unittest.mock import patch

    with patch("hair_platform.approval_assist.agreement", return_value={"eligible": True}):
        try:
            approval_assist.set_policy(conn, admin, tid, True)
            raise AssertionError("카드 없이 켜졌다")
        except ValueError as exc:
            assert "자동 승인" in str(exc)
        value_hypothesis.save(conn, admin, tid, CARD)
        approval_assist.set_policy(conn, admin, tid, True)


def test_stop_rule_changes_leave_a_trail(client_and_conn):
    client, conn = client_and_conn
    admin = _uid(conn, "admin1")
    tid = pr.create_pipeline_template(conn, admin, "보고")
    value_hypothesis.save(conn, admin, tid, CARD)
    value_hypothesis.save(conn, admin, tid, {"target": "1.5시간"})  # 손절 기준과 무관한 변경
    value_hypothesis.save(conn, admin, tid, {"stop_rule": "기한까지 2.5시간 못 내리면 중단"})
    hist = value_hypothesis.get(conn, tid)["stop_rule_history"]
    assert [h["after"] for h in hist] == ["기한까지 2시간 못 내리면 중단", "기한까지 2.5시간 못 내리면 중단"]
    assert hist[1]["before"] == "기한까지 2시간 못 내리면 중단"
    _login(client, "member1")
    assert client.get(f"/api/pipeline-templates/{tid}/value-hypothesis").status_code == 403


# ---------------------------------------------------------------- EVD-07·VAL-04 순효과

def _run(decisions=1, rejected=0, human_work=0.0):
    m = {"lead_seconds": 600.0, "ai_seconds": 300.0, "wait_seconds": 60.0, "human_work_seconds": human_work, "other_seconds": 0.0,
         "rework": rejected, "rejected": rejected, "escalated": 0, "first_pass": rejected == 0, "passed_steps": 2,
         "automated_steps": 1, "human_decisions": decisions}
    return {"status": "completed", "m": m, "tokens": 0, "cost": 0.0, "cost_partial": False}


def test_net_effect_subtracts_review_and_rework():
    from hair_platform import process_metrics as pm

    runs = [_run(decisions=1), _run(decisions=2, rejected=1), _run(decisions=1, human_work=1800)]
    s = pm._summarize(runs, baseline_minutes=60, hourly_cost=50.0)
    # 아낀 3시간 − 검토(결재 4건 × 10분 + 사람 작업 30분 = 70분) − 재작업(반려 1건 × 10분)
    assert s["baseline_hours_covered"] == 3.0
    assert s["review_hours"] == round(70 / 60, 2) and s["rework_hours"] == round(10 / 60, 2)
    assert s["net_hours"] == round(3 - 70 / 60 - 10 / 60, 2)
    assert abs(s["net_value"] - (150.0 - (80 / 60) * 50.0)) < 1e-9
    assert not [x for x in s["signals"] if x["kind"] == "supervision_heavy"]


def test_heavy_supervision_raises_a_stop_review_signal():
    from hair_platform import process_metrics as pm

    s = pm._summarize([_run(decisions=3, rejected=1)] * 3, baseline_minutes=30, hourly_cost=None)
    assert s["supervision_ratio"] >= pm.SUPERVISION_STOP_RATIO and s["net_value"] is None
    assert any(x["kind"] == "supervision_heavy" and "멈춤 검토" in x["text"] for x in s["signals"])


# ---------------------------------------------------------------- VAL-05 작업당 총비용

def test_cost_per_task_counts_rework_and_review(client_and_conn):
    from hair_platform import llm_usage, process_metrics

    _client, conn = client_and_conn
    admin, req = _uid(conn, "admin1"), _uid(conn, "manager1")
    conn.execute("INSERT INTO model_registry (provider, name, price_input_per_1m, price_output_per_1m) VALUES ('openai', 'cheap', 1.0, 1.0)")
    aid = conn.execute("INSERT INTO agent_pool (role_name, skill_tags, status, llm_provider, llm_model) "
                       "VALUES ('작성', '[]', 'active', 'openai', 'cheap')").lastrowid
    from tests.unit.test_phase305_operating_standard_stage_a import _deliverable

    tasks = []
    for status in ("approved", "rejected"):
        d = _deliverable(conn, req, aid)
        conn.execute("UPDATE deliverables SET status = ? WHERE id = ?", (status, d))
        tasks.append(conn.execute("SELECT task_id FROM deliverables WHERE id = ?", (d,)).fetchone()[0])
    for t in tasks:  # 작업마다 100만 토큰 → 토큰 비용 1.0
        conn.execute("INSERT INTO llm_usage (provider, model, prompt_tokens, completion_tokens, task_id) VALUES ('openai', 'cheap', 500000, 500000, ?)", (t,))
    conn.commit()
    process_metrics.set_hourly_cost(conn, admin, 60.0)
    row = next(m for m in llm_usage.report(conn, 30)["models"] if m["model"] == "cheap")
    assert row["tasks"] == 2 and row["rework_rate"] == 0.5 and row["token_cost_per_task"] == 1.0
    assert row["total_cost_per_task"] == 1.0 * 1.5 + process_metrics.REVIEW_MINUTES  # 검토 10분 × 시간당 60


# ---------------------------------------------------------------- VAL-06 통째로 내보내기

def test_export_all_is_open_and_complete(client_and_conn):
    import io
    import json
    import zipfile

    client, conn = client_and_conn
    _login(client, "manager1")
    assert client.get("/api/admin/export-all").status_code == 403
    _login(client, "admin1")
    r = client.get("/api/admin/export-all")
    assert r.status_code == 200 and r.headers["content-type"] == "application/zip"
    z = zipfile.ZipFile(io.BytesIO(r.content))
    names = set(z.namelist())
    for must in ("README.md", "agents.jsonl", "audit_log.jsonl", "decision_records.jsonl", "knowledge_documents.jsonl", "users.jsonl",
                 "agent_decisions.jsonl"):
        assert must in names, must
    assert any(n.startswith("skills/") for n in names)
    users = [json.loads(line) for line in z.read("users.jsonl").decode().splitlines()]
    assert users and set(users[0]) == {"id", "username", "role", "is_active"}  # 비밀번호 해시는 없다
    blob = b"".join(z.read(n) for n in names)
    assert b"password" not in blob.lower() or b"password_hash" not in blob
    assert conn.execute("SELECT COUNT(*) FROM audit_log WHERE action = 'data_exported_all'").fetchone()[0] == 1


def test_export_all_cli(tmp_path, client_and_conn):
    from hair_platform import cli

    _client, conn = client_and_conn
    path = conn.execute("PRAGMA database_list").fetchone()[2]
    out = tmp_path / "x.zip"
    assert cli.main(["export-all", "-d", path, "--out", str(out)]) == 0 and out.stat().st_size > 0


# ---------------------------------------------------------------- KNW-01 출처·검증자 / KNW-06 티어별 보존기한

def _doc(conn, uid, tier="short", days_ago=0):
    did = conn.execute("INSERT INTO documents (filename, uploaded_by, tier, created_at) VALUES (?, ?, ?, datetime('now', ?))",
                       (f"d-{tier}-{days_ago}.md", uid, tier, f"-{days_ago} days")).lastrowid
    conn.execute("INSERT INTO knowledge_chunks (text, embedding, embedding_provider, embedding_model, source_document_id) "
                 "VALUES ('x', '[]', 'hash', 'h', ?)", (did,))
    conn.commit()
    return did


def test_source_and_verifier_are_recorded(client_and_conn):
    client, conn = client_and_conn
    _login(client, "manager1")
    did = _doc(conn, _uid(conn, "admin1"))
    assert client.put(f"/api/documents/{did}/source", json={"source_ref": "https://intra/rules/42"}).status_code == 200
    assert client.post(f"/api/documents/{did}/review").status_code == 200
    _login(client, "admin1")
    d = next(x for x in client.get("/api/documents").json() if x["id"] == did)
    assert d["source_ref"] == "https://intra/rules/42" and d["last_verified_by_username"] == "manager1"


def test_tier_retention_expires_short_and_asks_review_for_long(client_and_conn):
    from hair_platform import knowledge_freshness

    client, conn = client_and_conn
    admin = _uid(conn, "admin1")
    old_short, new_short, old_long = _doc(conn, admin, "short", 40), _doc(conn, admin, "short", 1), _doc(conn, admin, "long", 400)
    _login(client, "admin1")
    r = client.put("/api/knowledge-retention", json={"days": {"short": 30, "long": 365}, "jurisdiction_note": ""})
    assert r.status_code == 400  # 법역 기준을 확인한 내용 없이는 못 정한다
    r = client.put("/api/knowledge-retention", json={"days": {"short": 30, "long": 365}, "jurisdiction_note": "개인정보보호법 — 목적 달성 후 파기"})
    assert r.status_code == 200 and r.json()["days"] == {"short": 30, "medium": None, "long": 365}
    due = {d["document_id"]: d["action"] for d in client.get("/api/knowledge-retention").json()["due"]}
    assert due == {old_short: "expire", old_long: "review"}
    items = [i for i in knowledge_freshness.inbox_items(conn, admin, "admin") if i["type"] == "knowledge_review_due"]
    assert any(d["document_id"] == old_long and d.get("retention_days") == 365 for i in items for d in i["documents"])
    out = knowledge_freshness.apply_retention(conn)
    assert out == {"expired": [old_short], "review": [old_long]}
    assert conn.execute("SELECT COUNT(*) FROM documents WHERE id = ?", (old_short,)).fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM knowledge_chunks WHERE source_document_id = ?", (old_short,)).fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM documents WHERE id IN (?, ?)", (new_short, old_long)).fetchone()[0] == 2
    knowledge_freshness.mark_reviewed(conn, admin, old_long)  # 검토하면 장기 보존기한은 다시 센다
    assert knowledge_freshness.retention_due(conn) == []


# ---------------------------------------------------------------- KNW-07 목적 고지·개인 특성·퇴사자 지식

def test_personal_traits_block_submission(client_and_conn):
    from hair_platform import knowledge_submissions

    _client, conn = client_and_conn
    import pytest

    with pytest.raises(ValueError, match="personal_traits_included"):
        knowledge_submissions.submit(conn, _uid(conn, "member1"), "member", "deliverable", 1, contains_personal_traits=True)


def test_leaver_policy_review_and_delete(client_and_conn):
    from hair_platform import knowledge_freshness

    client, conn = client_and_conn
    admin, mgr = _uid(conn, "admin1"), _uid(conn, "manager1")
    kept = _doc(conn, admin)
    gone = _doc(conn, mgr)
    conn.execute("UPDATE documents SET review_owner_id = ?, reviewed_at = datetime('now') WHERE id = ?", (mgr, gone))
    conn.commit()
    _login(client, "admin1")
    assert client.put("/api/knowledge-retention", json={"leaver_policy": "nope"}).status_code == 400
    assert client.get("/api/knowledge-retention").json()["leaver_policy"] == "review"  # 기본은 재검토
    assert client.patch(f"/api/users/{mgr}/status", json={"is_active": False}).status_code == 200
    row = conn.execute("SELECT review_owner_id, reviewed_at FROM documents WHERE id = ?", (gone,)).fetchone()
    assert row["review_owner_id"] is None and row["reviewed_at"].startswith("1970")
    assert any(d["document_id"] == gone for i in knowledge_freshness.inbox_items(conn, admin, "admin")
               if i["type"] == "knowledge_review_due" for d in i["documents"])
    # 삭제 기준이면 지운다(조각까지)
    assert client.put("/api/knowledge-retention", json={"leaver_policy": "delete"}).status_code == 200
    out = knowledge_freshness.apply_leaver_policy(conn, admin, mgr)
    assert out == {"policy": "delete", "documents": [gone]}
    assert conn.execute("SELECT COUNT(*) FROM documents WHERE id = ?", (gone,)).fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM documents WHERE id = ?", (kept,)).fetchone()[0] == 1


# ---------------------------------------------------------------- KNW-04 지식 네 지표

def test_knowledge_metrics(client_and_conn):
    import json

    from hair_platform import knowledge_freshness

    client, conn = client_and_conn
    admin, mgr = _uid(conn, "admin1"), _uid(conn, "manager1")
    fresh = _doc(conn, admin)
    old = _doc(conn, mgr, days_ago=400)  # 기본 180일 주기 → 만료
    d = conn.execute("SELECT id FROM deliverables LIMIT 1").fetchone()
    if d is None:
        from tests.unit.test_phase305_operating_standard_stage_a import _deliverable

        aid = conn.execute("SELECT id FROM agent_pool LIMIT 1").fetchone()[0]
        d = (_deliverable(conn, mgr, aid),)
    scores = {"quote_grounding": {"not_measured": False, "checked": 3, "unsupported": ["x"]},
              "numeric_grounding": {"not_measured": False, "checked": 1, "unsupported": []},
              "term_consistency": {"not_measured": True, "checked": 0}}
    conn.execute("INSERT INTO agent_evaluations (deliverable_id, gate_scores) VALUES (?, ?)", (d[0], json.dumps(scores)))
    conn.commit()
    knowledge_freshness.apply_leaver_policy(conn, admin, mgr)  # 기본 '재검토' → 인수인계 대기 1건
    m = knowledge_freshness.metrics(conn)
    assert m["citation"] == {"checked": 4, "supported": 3, "rate": 0.75}
    assert m["expiry"]["stale"] >= 1 and m["expiry"]["documents"] >= 2
    assert m["handover"] == {"done": 0, "pending": 1, "median_days": None}
    knowledge_freshness.mark_reviewed(conn, admin, old)
    assert knowledge_freshness.metrics(conn)["handover"]["done"] == 1
    assert set(m["repeat"]) == {"requests", "repeated", "rate"}
    _login(client, "manager1")
    assert client.get("/api/knowledge-metrics").status_code == 200
    assert fresh


# ---------------------------------------------------------------- PPL-05 자동화된 결정 거부·설명 요구

def _pipeline_deliverable(conn, requester):
    from tests.unit.test_phase305_operating_standard_stage_a import _deliverable

    aid = conn.execute("SELECT id FROM agent_pool LIMIT 1").fetchone()[0]
    d = _deliverable(conn, requester, aid)
    task = conn.execute("SELECT task_id FROM deliverables WHERE id = ?", (d,)).fetchone()[0]
    tid = conn.execute("INSERT INTO pipeline_templates (name, owner_id) VALUES ('서류 선별', ?)", (_uid(conn, "manager1"),)).lastrowid
    conn.execute("INSERT INTO pipeline_runs (pipeline_template_id, task_id, actor_id, status) VALUES (?, ?, ?, 'completed')",
                 (tid, task, requester))
    conn.commit()
    return tid, d


def test_automated_decision_objection_flow(client_and_conn):
    from hair_platform import automated_decisions

    client, conn = client_and_conn
    member, mgr = _uid(conn, "member1"), _uid(conn, "manager1")
    tid, d = _pipeline_deliverable(conn, member)
    _login(client, "admin1")
    assert client.post(f"/api/deliverables/{d}/objection", json={"kind": "object", "reason": "x"}).status_code == 400  # 표시 전
    _login(client, "manager1")
    assert client.put(f"/api/pipeline-templates/{tid}/automated-decision", json={"on": True}).status_code == 403  # admin만
    _login(client, "admin1")
    assert client.put(f"/api/pipeline-templates/{tid}/automated-decision", json={"on": True}).status_code == 200
    rec = client.get(f"/api/deliverables/{d}/decision-record").json()["automated_decision"]
    assert rec["automated"] is True and rec["template_id"] == tid and rec["objections"] == []
    oid = automated_decisions.file(conn, member, d, "explain", "왜 탈락했는지 알려 주세요")["id"]
    items = automated_decisions.inbox_items(conn, mgr, "manager")
    assert [i["objection_id"] for i in items] == [oid] and items[0]["overdue"] is False
    import pytest

    with pytest.raises(PermissionError):
        automated_decisions.answer(conn, member, oid, "제가 답할게요 열 자 이상")
    with pytest.raises(ValueError, match="objection_response_too_short"):
        automated_decisions.answer(conn, mgr, oid, "짧음")
    _login(client, "manager1")
    r = client.post(f"/api/decision-objections/{oid}/answer", json={"response": "경력 요건(3년)과 자격증 항목 점수가 기준에 못 미쳤습니다"})
    assert r.status_code == 200
    assert automated_decisions.inbox_items(conn, mgr, "manager") == []
    o = automated_decisions.for_deliverable(conn, d)["objections"][0]
    assert o["status"] == "answered" and o["answered_by_name"] == "manager1"
    assert conn.execute("SELECT COUNT(*) FROM audit_log WHERE action LIKE 'decision_objection_%'").fetchone()[0] == 2


# ---------------------------------------------------------------- PPL-07 사기 점검 — 팀 집계·본인/점검자만

def test_morale_individual_results_only_for_self_and_checker(client_and_conn):
    from hair_platform import resource_insights

    client, conn = client_and_conn
    admin, mgr, member = _uid(conn, "admin1"), _uid(conn, "manager1"), _uid(conn, "member1")
    hs = [conn.execute("INSERT INTO human_pool (name, role, user_id) VALUES (?, '번역가', ?)", (f"사람{i}", member if i == 0 else None)).lastrowid
          for i in range(4)]
    team = conn.execute("INSERT INTO teams (name) VALUES ('번역팀')").lastrowid
    for h in hs:
        conn.execute("INSERT INTO team_members (team_id, member_type, member_id) VALUES (?, 'human', ?)", (team, h))
    conn.commit()
    resource_insights.record_morale_check(conn, mgr, hs[0], True, False)
    resource_insights.record_morale_check(conn, mgr, hs[1], False, True)
    # admin이 봐도 manager가 적은 개인 결과는 가린다
    ov = resource_insights.morale_overview(conn, admin)
    people = {p["human_id"]: p for p in ov["people"]}
    assert people[hs[0]]["restricted"] and people[hs[0]]["burnout_signs"] is None and people[hs[0]]["last_checked_at"]
    assert resource_insights.morale_history(conn, hs[0], admin) == []
    # 점검자·본인은 본다
    assert resource_insights.morale_overview(conn, mgr)["people"][0]["restricted"] is False
    assert len(resource_insights.morale_history(conn, hs[0], member)) == 1
    # 팀 집계 — 점검 2명(3명 미만)이면 숫자를 감춘다
    t = next(x for x in ov["teams"] if x["team_id"] == team)
    assert t == {"team_id": team, "name": "번역팀", "members": 4, "checked": 2, "burnout_signs": None, "failed_random_check": None,
                 "suppressed": True}
    resource_insights.record_morale_check(conn, mgr, hs[2], True, None)
    t = next(x for x in resource_insights.morale_overview(conn, admin)["teams"] if x["team_id"] == team)
    assert t["checked"] == 3 and t["burnout_signs"] == 2 and t["failed_random_check"] == 1 and not t["suppressed"]
    assert "인사평가에 쓰지 않습니다" in ov["purpose"]
    _login(client, "admin1")
    assert client.get(f"/api/human-pool/{hs[0]}/morale-history").json() == []


# ---------------------------------------------------------------- PPL-01 업무 변경·감축 전 재인증

def test_work_reduction_requires_requalified_agent(client_and_conn):
    from datetime import date, timedelta

    from hair_platform import agent_ownership, audit

    client, conn = client_and_conn
    admin = _uid(conn, "admin1")
    h = conn.execute("INSERT INTO human_pool (name, role) VALUES ('박번역', '번역 담당')").lastrowid
    aid = conn.execute("INSERT INTO agent_pool (role_name, skill_tags, status) VALUES ('번역 담당', '[]', 'active')").lastrowid
    conn.commit()
    _login(client, "admin1")
    until = (date.today() + timedelta(days=30)).isoformat()
    body = {"kind": "leave", "human_id": h, "until": until, "work_reduction": True}
    r = client.post("/api/personnel-orders", json=body)
    assert r.status_code == 400 and "재인증" in r.json()["detail"]  # 재인증 기록 없음
    assert agent_ownership.requalified_without_demotion(conn, aid) == {"passed": 0, "ok": False, "last_at": None}
    r = client.post("/api/personnel-orders", json={**body, "reduction_override_reason": "계약 종료로 일정 조정이 불가피함"})
    assert r.status_code in (200, 201) and "재인증 미충족" in r.json()["summary"]
    assert conn.execute("SELECT COUNT(*) FROM audit_log WHERE action = 'personnel_reduction_before_requalification'").fetchone()[0] == 1
    # 통과 → 떨어짐이면 미충족, 다시 통과하면 충족
    audit.record(conn, admin, "agent_requalified_passed", "agent_pool", aid)
    audit.record(conn, admin, "agent_requalified_failed", "agent_pool", aid)
    conn.commit()
    assert agent_ownership.requalified_without_demotion(conn, aid)["ok"] is False
    audit.record(conn, admin, "agent_requalified_passed", "agent_pool", aid)
    conn.commit()
    assert agent_ownership.requalified_without_demotion(conn, aid) == {"passed": 2, "ok": True, "last_at": agent_ownership.requalified_without_demotion(conn, aid)["last_at"]}
    h2 = conn.execute("INSERT INTO human_pool (name, role) VALUES ('김번역', '번역 담당')").lastrowid
    conn.commit()
    r = client.post("/api/personnel-orders", json={**body, "human_id": h2})
    assert r.status_code in (200, 201) and "재인증 충족" in r.json()["summary"]


# ---------------------------------------------------------------- VAL-08 고객 쪽 지표

def test_inbound_customer_metrics(client_and_conn):
    import json

    from hair_platform import audit, inbound

    client, conn = client_and_conn
    admin = _uid(conn, "admin1")
    tpl = conn.execute("INSERT INTO pipeline_templates (name) VALUES ('문의 응대')").lastrowid
    trig = conn.execute("INSERT INTO inbound_triggers (name, source, action_template_id, role_name, brief_text, created_by) "
                        "VALUES ('고객 메일', 'mail', ?, '응대', '', ?)", (tpl, admin)).lastrowid
    conn.execute("PRAGMA foreign_keys = OFF")

    def event(i, sender, status, hours_ago):
        task = conn.execute("INSERT INTO tasks (brief_id, role_name) VALUES (?, '응대')",
                            (conn.execute("INSERT INTO briefs (submitted_by, raw_text) VALUES (?, 'q')", (admin,)).lastrowid,)).lastrowid
        run = conn.execute("INSERT INTO pipeline_runs (pipeline_template_id, task_id, actor_id, status, finished_at) "
                           "VALUES (?, ?, ?, ?, CASE WHEN ? != 'running' THEN datetime('now') END)", (tpl, task, admin, status, status)).lastrowid
        conn.execute("INSERT INTO inbound_events (trigger_id, event_key, payload, status, run_id, received_at) "
                     "VALUES (?, ?, ?, 'started', ?, datetime('now', ?))",
                     (trig, f"k{i}", json.dumps({"from": sender}), run, f"-{hours_ago} hours"))
        return task

    event(1, "a@x.com", "completed", 72)
    event(2, "A@x.com", "completed", 24)  # 같은 사람이 3일 안에 다시 → 재문의
    t3 = event(3, "b@x.com", "failed", 10)
    event(4, "c@x.com", "running", 1)  # 아직 안 끝남 — 해결률 분모에서 뺀다
    t5 = event(5, "d@x.com", "completed", 5)
    conn.execute("INSERT INTO audit_log (actor_id, action, subject_type, subject_id, created_at) "
                 "VALUES (?, 'inbound_human_handoff_detected', 'tasks', ?, datetime('now', '-2 hours'))", (admin, t5))
    audit.record(conn, admin, "inbound_human_handoff_detected", "tasks", t3)
    conn.commit()
    m = inbound.metrics(conn, trig)
    assert m["started"] == 5 and m["ended"] == 4 and m["resolution_rate"] == 0.75
    assert m["reinquiry_rate"] == 0.2  # 5건 중 1건
    assert m["handoffs"] == 2 and m["handoff_rate"] == 0.4
    assert m["handoff_resolution_hours"] == 2.0  # 끝난 전환 건만(t5)
    _login(client, "manager1")
    assert client.get(f"/api/inbound-triggers/{trig}/metrics").json()["resolution_rate"] == 0.75
