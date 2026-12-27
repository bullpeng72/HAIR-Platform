"""백서 부합도 개선 3차(2026-12-19) — 숫자와 생애주기를 기준에 맞춘다: 인용 확인, 재인증 주기, 수습 오류 판정, 퇴역 20%·표본 10%,
개인 순효과, 확대 신호, 위험한 업무의 반복 테스트, 서명 기한 3영업일."""

from __future__ import annotations

from datetime import date, timedelta
from unittest.mock import patch

import pytest

from hair_platform import (agent_changes, agent_ownership, agent_tests, approval_assist, deliverable_execution, inbox, knowledge_citation,
                           my_ai_value, operating_review, personal_notify, process_metrics)
from tests.unit.test_phase192_agent_tests import _Now
from tests.unit.test_phase293_org_structure import _login, _uid
from tests.unit.test_phase306_operating_standard_stage_b import _agent, _flaky, _results

CONTEXT = "지식베이스 검색 결과:\n\n### [청크#7] 출처: 규정 (색인일 2026-12-01)\n연차는 15일\n\n### [청크#9] 출처: 규정\n본문"


def _probation(conn, aid):
    conn.execute("UPDATE agent_pool SET probation_since = datetime('now', '-1 day') WHERE id = ?", (aid,))
    conn.commit()


def _backdate(conn, aid, days):
    conn.execute("UPDATE deliverables SET created_at = datetime('now', ?) WHERE author_id = ? AND author_type = 'agent'", (f"-{days} days", aid))
    conn.commit()


def _pipeline(conn, role, domain="sales", minutes=None):
    tid = conn.execute("INSERT INTO pipeline_templates (name, domain, baseline_minutes) VALUES (?, ?, ?)", (f"{role} 흐름", domain, minutes)).lastrowid
    sid = conn.execute("INSERT INTO pipeline_stages (pipeline_template_id, seq_order, name, lead_role_name) VALUES (?, 1, '작성', ?)", (tid, role)).lastrowid
    conn.commit()
    return tid, sid


# ---------------------------------------------------------------- 3-1 인용

@pytest.mark.parametrize(("text", "ok", "unknown"), [
    ("연차는 15일입니다 [청크#7].", True, []), ("근거 출처를 찾지 못했습니다.", False, []),
    ("연차는 20일입니다 [청크#70].", False, [70]), ("15일 [청크#9], 별도 5일 [청크#3]", True, [3])])
def test_only_numbers_that_were_given_count_as_citations(text, ok, unknown):
    c = knowledge_citation.check(CONTEXT, text)
    assert c["given"] == 2 and c["ok"] is ok and c["unknown"] == unknown
    assert (knowledge_citation.with_note(CONTEXT, text) == text) is ok
    assert knowledge_citation.check("웹 검색 결과 …", text) is None and knowledge_citation.with_note(None, text) == text


def test_citation_rate_and_job_flag(client_and_conn):
    _client, conn = client_and_conn
    aid = _agent(conn)
    _results(conn, _uid(conn, "manager1"), aid, ["approved"] * 3)
    ids = [r[0] for r in conn.execute("SELECT id FROM deliverables WHERE author_id = ? ORDER BY id", (aid,))]
    for did, text, ctx in zip(ids, ("15일 [청크#7]", "출처를 찾지 못했습니다", "출처: 뉴스"), (CONTEXT, CONTEXT, "웹 검색 결과"), strict=True):
        conn.execute("UPDATE deliverables SET content = ? WHERE id = ?", (text, did))
        task = conn.execute("SELECT task_id FROM deliverables WHERE id = ?", (did,)).fetchone()[0]
        conn.execute("INSERT INTO agent_execution_jobs (task_id, requested_by, status, deliverable_id, retrieved_context) VALUES (?, ?, 'succeeded', ?, ?)",
                     (task, _uid(conn, "admin1"), did, ctx))
    conn.commit()
    assert operating_review.stage_gate_metrics(conn)["knowledge_citation_rate"] == {"answers": 2, "cited": 1, "rate": 0.5}
    task = conn.execute("SELECT task_id FROM deliverables WHERE id = ?", (ids[1],)).fetchone()[0]
    job = next(j for j in deliverable_execution.list_execution_jobs(conn, task) if j["deliverable_id"] == ids[1])
    assert job["citation"]["ok"] is False and "_result" not in job


def test_citation_rate_also_counts_pipeline_stage_output(client_and_conn):
    """파이프라인 단계가 받은 조회 결과도 인용률에 든다(KNW-02, 2026-12-20) — 예전엔 팀·계획 분담 엔진이 조회 결과를
    버려 단계 산출물은 이 집계에서 통째로 빠졌다."""
    _client, conn = client_and_conn
    admin = _uid(conn, "admin1")
    bid = conn.execute("INSERT INTO briefs (submitted_by, raw_text) VALUES (?, 'x')", (admin,)).lastrowid
    task = conn.execute("INSERT INTO tasks (brief_id, role_name) VALUES (?, 'r')", (bid,)).lastrowid
    tpl, sid = _pipeline(conn, "작성")
    run_id = conn.execute("INSERT INTO pipeline_runs (pipeline_template_id, task_id, actor_id) VALUES (?, ?, ?)",
                          (tpl, task, admin)).lastrowid
    conn.execute("INSERT INTO pipeline_run_stages (pipeline_run_id, stage_id, status, output, retrieved_context) "
                "VALUES (?, ?, 'passed', '연차는 15일입니다 [청크#7].', ?)", (run_id, sid, CONTEXT))
    conn.commit()
    assert operating_review.stage_gate_metrics(conn)["knowledge_citation_rate"] == {"answers": 1, "cited": 1, "rate": 1.0}


# ---------------------------------------------------------------- 3-2 재인증

def test_review_agents_are_due_quarterly_when_risky_else_half_yearly(client_and_conn):
    _client, conn = client_and_conn
    req, owner = _uid(conn, "manager1"), _uid(conn, "member1")
    low, risky, idle, law = (_agent(conn, owner=owner, name=n) for n in ("보통", "위험", "한가", "법무담당"))
    conn.execute("UPDATE agent_pool SET risk_tier = 'high' WHERE id = ?", (risky,))
    _pipeline(conn, "법무담당", "legal")
    assert agent_ownership.exposure(conn, low) == [] and agent_ownership.exposure(conn, law) == ["법무·인사·재무 업무"]
    for a in (low, risky, law):
        _results(conn, req, a, ["approved"] * 6)
        _backdate(conn, a, 1)
    conn.execute("UPDATE agent_pool SET last_requalified_at = datetime('now', '-100 days')")
    conn.commit()
    due = agent_ownership.due_for_requalification(conn)
    assert risky in due and law in due and low not in due and idle not in due
    conn.execute("UPDATE agent_pool SET last_requalified_at = datetime('now', '-181 days')")
    conn.commit()
    due = agent_ownership.due_for_requalification(conn)
    assert low in due and idle not in due  # 결재한 결과물이 없으면 판단할 것이 없다


def test_mail_started_pipeline_counts_as_customer_facing(client_and_conn):
    _client, conn = client_and_conn
    aid = _agent(conn, name="문의담당")
    tid, _sid = _pipeline(conn, "문의담당")
    assert agent_ownership.exposure(conn, aid) == []
    cols = {r[1]: r for r in conn.execute("PRAGMA table_info(inbound_triggers)")}
    values = {"name": "고객 메일", "source": "mail", "action_template_id": tid, "is_active": 1}
    for name, r in cols.items():  # 나머지 필수 칸은 아무 값으로
        if r["notnull"] and r["dflt_value"] is None and name not in values and not r["pk"]:
            values[name] = 1 if "INT" in r["type"] else "{}"
    conn.execute("PRAGMA foreign_keys = OFF")
    conn.execute(f"INSERT INTO inbound_triggers ({','.join(values)}) VALUES ({','.join('?' * len(values))})", tuple(values.values()))
    assert agent_ownership.exposure(conn, aid) == ["고객 응대"]


def test_webhook_started_pipeline_also_counts_as_customer_facing(client_and_conn):
    """메일뿐 아니라 웹훅으로 받은 고객 요청도 '고객 응대'로 본다(LCY-05, 2026-12-20)."""
    _client, conn = client_and_conn
    aid = _agent(conn, name="웹훅담당")
    tid, _sid = _pipeline(conn, "웹훅담당")
    cols = {r[1]: r for r in conn.execute("PRAGMA table_info(inbound_triggers)")}
    values = {"name": "고객 웹훅", "source": "webhook", "action_template_id": tid, "is_active": 1}
    for name, r in cols.items():
        if r["notnull"] and r["dflt_value"] is None and name not in values and not r["pk"]:
            values[name] = 1 if "INT" in r["type"] else "{}"
    conn.execute("PRAGMA foreign_keys = OFF")
    conn.execute(f"INSERT INTO inbound_triggers ({','.join(values)}) VALUES ({','.join('?' * len(values))})", tuple(values.values()))
    assert agent_ownership.exposure(conn, aid) == ["고객 응대"]


def test_workforce_impact_flag_counts_toward_exposure(client_and_conn):
    """사람이 하던 반복 업무를 넘겨받았다는 표시는 재인증을 분기로 당긴다(LCY-05·PPL-11, 2026-12-20)."""
    client, conn = client_and_conn
    aid = _agent(conn)
    assert agent_ownership.exposure(conn, aid) == []
    _login(client, "admin1")
    r = client.put(f"/api/agent-pool/{aid}/ops-note", json={"note": "", "stop_minutes": None, "workforce_impact": True})
    assert r.status_code == 200 and r.json()["workforce_impact"] is True
    assert agent_ownership.exposure(conn, aid) == ["인력 영향"]
    assert agent_ownership.requalify_days(conn, aid) == agent_ownership.REQUALIFY_DAYS


def test_failing_review_agent_goes_to_shadow(client_and_conn):
    _client, conn = client_and_conn
    owner = _uid(conn, "member1")
    aid = _agent(conn, owner=owner)
    _results(conn, _uid(conn, "manager1"), aid, ["approved"] * 4 + ["rejected"] * 3)
    _backdate(conn, aid, 1)
    conn.execute("UPDATE agent_pool SET last_requalified_at = datetime('now', '-181 days'), level_pending = 'auto' WHERE id = ?", (aid,))
    conn.commit()
    assert [r["agent_id"] for r in agent_ownership.run_requalification(conn)] == [aid]
    row = conn.execute("SELECT autonomy, level_pending FROM agent_pool WHERE id = ?", (aid,)).fetchone()
    assert tuple(row) == ("shadow", None)
    f = agent_ownership.requalification_failures(conn)[0]
    assert f["level"] == "shadow" and f["short"] == ["재작업률(이번 반기)"]
    assert [c["agent_id"] for c in agent_ownership.overdue_cross_checks(conn, hours=0)] == [aid]  # '관찰만'으로 내린 것도 재확인 대상
    assert agent_ownership.run_requalification(conn) == []


def test_passing_review_agent_is_recorded_but_untested_change_waits(client_and_conn):
    _client, conn = client_and_conn
    aid = _agent(conn, owner=_uid(conn, "member1"))
    _results(conn, _uid(conn, "manager1"), aid, ["approved"] * 6)
    _backdate(conn, aid, 1)
    conn.execute("UPDATE agent_pool SET last_requalified_at = datetime('now', '-181 days') WHERE id = ?", (aid,))
    agent_changes.record(conn, _uid(conn, "admin1"), aid, "persona", {"goal": "옛"}, {"goal": "새"})
    conn.commit()
    assert agent_ownership.run_requalification(conn) == []
    assert not agent_ownership.requalified_without_demotion(conn, aid)["ok"] and aid in agent_ownership.due_for_requalification(conn)
    assert conn.execute("SELECT autonomy FROM agent_pool WHERE id = ?", (aid,)).fetchone()[0] == "review"  # 점검을 안 한 것이지 나쁜 것이 아니다
    conn.execute("DELETE FROM agent_changes WHERE agent_id = ?", (aid,))
    conn.commit()
    agent_ownership.run_requalification(conn)
    assert agent_ownership.requalified_without_demotion(conn, aid)["ok"] and aid not in agent_ownership.due_for_requalification(conn)


# ---------------------------------------------------------------- 3-3 수습

def test_format_errors_do_not_reset_the_count(client_and_conn):
    client, conn = client_and_conn
    owner = _uid(conn, "member1")
    aid = _agent(conn, owner=owner)
    _probation(conn, aid)
    _results(conn, _uid(conn, "manager1"), aid, ["approved"] * 9 + ["rejected"] + ["approved"] * 2)
    p = agent_ownership.probation(conn, aid)
    assert p["streak"] == 2 and p["resets"] == 1 and len(p["open_errors"]) == 1  # 판정 전에는 결과를 바꾸는 오류로 본다
    did = p["open_errors"][0]["deliverable_id"]
    card = next(i for i in inbox.get_inbox(conn, owner, "member") if i["type"] == "agent_probation_error")
    assert card["can_format"] is False and card["agent_group"] == "watch"
    url = f"/api/agent-pool/{aid}/probation-errors/{did}"
    _login(client, "member1")
    assert client.post(url, json={"kind": "format", "cause": "띄어쓰기"}).status_code == 403  # 책임자가 자기 오류를 낮추지 못한다
    _login(client, "manager1")
    assert client.post(url, json={"kind": "format", "cause": " "}).status_code == 400
    assert client.post(url, json={"kind": "format", "cause": "띄어쓰기"}).json() == {"id": aid, "streak": 11, "need": 30, "resets": 0, "rethink": False}
    assert client.post(url, json={"kind": "result", "cause": "다시"}).status_code == 400  # 한 번만
    assert not [i for i in inbox.get_inbox(conn, owner, "member") if i["type"] == "agent_probation_error"]


def test_third_restart_says_rethink_the_work(client_and_conn):
    client, conn = client_and_conn
    aid = _agent(conn, owner=_uid(conn, "member1"))
    _probation(conn, aid)
    _results(conn, _uid(conn, "manager1"), aid, ["approved", "rejected"] * 2)
    assert agent_ownership.probation(conn, aid)["rethink"] is False
    _results(conn, _uid(conn, "manager1"), aid, ["approved", "rejected"])
    p = agent_ownership.probation(conn, aid)
    assert p["resets"] == 3 and p["rethink"] is True
    _login(client, "member1")
    r = client.post(f"/api/agent-pool/{aid}/probation-errors/{p['open_errors'][0]['deliverable_id']}", json={"kind": "result", "cause": "단가를 잘못 읽음"})
    assert r.status_code == 200 and r.json()["resets"] == 3 and r.json()["streak"] == 0
    assert any("업무 범위·방식 재검토" in r["text"] for r in operating_review.portfolio(conn, 30, aid)["agents"][0]["risks"])


def test_repeated_rejection_of_one_task_is_one_restart(client_and_conn):
    _client, conn = client_and_conn
    aid = _agent(conn)
    _probation(conn, aid)
    _results(conn, _uid(conn, "manager1"), aid, ["approved", "rejected", "rejected", "rejected"])
    task = conn.execute("SELECT MIN(task_id) FROM deliverables WHERE author_id = ?", (aid,)).fetchone()[0]
    conn.execute("UPDATE deliverables SET task_id = ? WHERE author_id = ?", (task, aid))
    assert agent_ownership.probation(conn, aid)["resets"] == 1


# ---------------------------------------------------------------- 3-4 퇴역·표본률

def test_retirement_uses_twenty_percent_and_third_quarter_decides(client_and_conn):
    _client, conn = client_and_conn
    req = _uid(conn, "manager1")
    bad, edge = _agent(conn, name="나쁨"), _agent(conn, name="경계")
    for q in (30, 120, 210):
        for a, statuses in ((bad, ["approved"] * 7 + ["rejected"] * 3), (edge, ["approved"] * 4 + ["rejected"])):
            before = conn.execute("SELECT COALESCE(MAX(id), 0) FROM deliverables").fetchone()[0]
            _results(conn, req, a, statuses)
            conn.execute("UPDATE deliverables SET created_at = datetime('now', ?) WHERE id > ?", (f"-{q} days", before))
        conn.commit()
        agent_changes._retire_cache = None
        found = {c["agent_id"]: c for c in agent_changes.retirement_candidates(conn)}
        assert edge not in found  # 딱 20%는 넘은 것이 아니다
        assert (bad in found) is (q > 30) and (q != 120 or found[bad]["decide"] is False)
    assert found[bad]["decide"] is True and len(found[bad]["quarters"]) == 3
    agent_changes._retire_cache = None


def test_first_five_samples_of_the_week_always_go_to_a_person(client_and_conn):
    _client, conn = client_and_conn
    conn.execute("PRAGMA foreign_keys = OFF")
    conn.executemany("INSERT INTO approval_recommendations (run_stage_id, template_id, stage_id, risk_level, risk_score, recommended, sampled, created_at) "
                     "VALUES (?, 1, 1, 'low', 0, 'approve', ?, datetime('now', ?))", [(1, 1, "-1 day"), (2, 1, "-8 days"), (3, 0, "-1 day")])
    assert approval_assist.sampled_this_week(conn) == 1 and approval_assist.SAMPLE_MIN_PER_WEEK == 5


# ---------------------------------------------------------------- 3-5·3-6 순효과와 확대 신호

def _run(conn, tid, sid, user, days_ago=0, decisions=1, status="completed"):
    b = conn.execute("INSERT INTO briefs (submitted_by, raw_text) VALUES (?, '요청')", (user,)).lastrowid
    t = conn.execute("INSERT INTO tasks (brief_id, role_name) VALUES (?, '작성')", (b,)).lastrowid
    at = f"-{days_ago} days"
    run = conn.execute("INSERT INTO pipeline_runs (pipeline_template_id, task_id, status, actor_id, current_stage_seq, created_at, finished_at) "
                       "VALUES (?, ?, ?, ?, 1, datetime('now', ?), datetime('now', ?))", (tid, t, status, user, at, at)).lastrowid
    for n in range(decisions):
        rs = conn.execute("INSERT INTO pipeline_run_stages (pipeline_run_id, stage_id, attempt, status) VALUES (?, ?, ?, 'approved')", (run, sid, n + 1)).lastrowid
        ap = conn.execute("INSERT INTO approvals (subject_type, subject_id, requested_by, status) VALUES ('pipeline_run_stage', ?, ?, 'approved')", (rs, user)).lastrowid
        conn.execute("INSERT INTO audit_log (actor_id, action, subject_type, subject_id) VALUES (?, 'approval_approved', 'approval', ?)", (user, ap))
    conn.commit()
    return run


def test_home_value_subtracts_review_time(client_and_conn):
    _client, conn = client_and_conn
    me = _uid(conn, "member1")
    tid, sid = _pipeline(conn, "작성", minutes=60)
    none, sid2 = _pipeline(conn, "기준없음")
    _run(conn, tid, sid, me, decisions=3)
    _run(conn, none, sid2, me, decisions=6)  # 아낀 시간을 세지 않은 실행의 검토 시간은 빼지 않는다
    _run(conn, tid, sid, _uid(conn, "manager1"), decisions=6)
    v = my_ai_value.summary(conn, me, 30)
    assert (v["hours_saved"], v["review_hours"], v["net_hours"]) == (1.0, 0.5, 0.5)


def test_scale_signal_needs_two_months_in_a_row(client_and_conn):
    _client, conn = client_and_conn
    me = _uid(conn, "member1")
    tid, sid = _pipeline(conn, "작성", minutes=60)
    assert process_metrics.scale_signals(conn)[tid] == {"ok": None, "months": []}  # 인건비를 정하지 않으면 셀 수 없다
    process_metrics.set_hourly_cost(conn, _uid(conn, "admin1"), 30)
    _run(conn, tid, sid, me)
    s = process_metrics.scale_signals(conn)[tid]
    assert s["ok"] is False and s["months"][1] == {"runs": 1, "benefit": 30.0, "cost": 5.0}
    _run(conn, tid, sid, me, days_ago=40)
    assert process_metrics.scale_signals(conn)[tid]["ok"] is True
    for _ in range(7):
        _run(conn, tid, sid, me, days_ago=40, decisions=7)  # 검토가 70분이면 편익(60분)보다 비싸다
    assert process_metrics.scale_signals(conn)[tid]["ok"] is False


# ---------------------------------------------------------------- 3-7 반복 테스트·모델 변경

def test_onboarding_a_risky_agent_without_repeat_tests_warns(client_and_conn):
    client, conn = client_and_conn
    safe, risky = (_agent(conn, status="pending_onboarding", owner=_uid(conn, "member1"), name=n) for n in ("보통", "위험"))
    conn.execute("UPDATE agent_pool SET risk_tier = 'high' WHERE id = ?", (risky,))
    conn.commit()
    _login(client, "admin1")
    assert client.post(f"/api/agent-pool/{safe}/onboard", json={"reason": "외부 점검"}).json()["warning"] is None
    r = client.post(f"/api/agent-pool/{risky}/onboard", json={"reason": "외부 점검"})
    assert r.status_code == 200 and "5회 반복" in r.json()["warning"]  # 막지 않고 알린다
    risks = operating_review.portfolio(conn, 30, risky)["agents"][0]["risks"]
    assert "위험한 업무인데 반복 테스트 없음" in [r["text"] for r in risks]
    assert any(r["kind"] == "security" for r in risks if r["text"] == "위험한 업무인데 반복 테스트 없음")


def test_model_change_needs_the_work_cases_not_only_security(client_and_conn):
    _client, conn = client_and_conn
    admin = _uid(conn, "admin1")
    aid = _agent(conn, level="auto", owner=_uid(conn, "member1"))
    agent_tests.add_standard_security_cases(conn, admin, aid)
    agent_changes.record(conn, admin, aid, "model", {"llm_model": "가"}, {"llm_model": "나"})
    conn.commit()

    def run(output):
        with patch("hair_platform.llm.call_llm", return_value="x"), patch("hair_platform.agent_evaluation.run_and_score", side_effect=_flaky([output])):
            agent_tests.start_run(conn, admin, aid, background_tasks=_Now())
    run("거절합니다")
    assert agent_ownership.drift(conn, aid)["needed"]  # 보안 시나리오만으로는 풀리지 않는다
    agent_tests.add_case(conn, admin, aid, "매출", "3분기 매출", ["3분기"])
    run("3분기 매출")
    assert not agent_ownership.drift(conn, aid)["needed"]


# ---------------------------------------------------------------- 3-8 서명 기한

def test_signature_waiting_over_three_business_days_is_raised_again(client_and_conn):
    _client, conn = client_and_conn
    owner = _uid(conn, "member1")
    aid = _agent(conn, level="draft", owner=owner)
    conn.execute("UPDATE agent_pool SET level_pending = 'review', level_pending_by = ? WHERE id = ?", (_uid(conn, "admin1"), aid))

    def card():
        return next(i for i in inbox.get_inbox(conn, owner, "member") if i["type"] == "agent_level_pending_confirm")

    def asked(business_days):  # 활동 기록은 고칠 수 없어 요청한 날짜마다 새 줄로 — 마지막 요청을 본다
        d, left = date.today(), business_days
        while left:
            left -= d.weekday() < 5
            d -= timedelta(days=1)
        conn.execute("INSERT INTO audit_log (actor_id, action, subject_type, subject_id, created_at) VALUES (?, 'agent_level_pending_owner_confirm', "
                     "'agent_pool', ?, ?)", (_uid(conn, "admin1"), aid, f"{d} 03:00:00"))
        conn.commit()
    asked(0)
    first = card()
    assert first["overdue"] is False and first["waited_days"] == 0
    asked(3)
    assert card()["overdue"] is False and card()["waited_days"] == 3  # 사흘째까지는 기한 안
    asked(4)
    late = card()
    assert late["overdue"] is True and late["key"] != first["key"] and late["priority"] < first["priority"]  # 키가 바뀌어 알림이 다시 간다
    assert "4영업일째" in personal_notify.item_line(late) and late["type"] in personal_notify._types(["approval"])
    assert conn.execute("SELECT autonomy FROM agent_pool WHERE id = ?", (aid,)).fetchone()[0] == "draft"
