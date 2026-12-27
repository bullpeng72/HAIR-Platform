"""운영 표준 Stage B(2026-12-17) — 생애주기의 '측정'. 백서 9장의 정량 기준을 코드로.

- EVD-03 반복 벤치마크 — 대표 과제마다 k회 반복해 1회 성공률과 k회 모두 성공한 비율을 함께 남기고, 등급 판단에는 뒤의 값을.
- LCY-02 등급과 범위를 함께 넓히지 않는다 — 범위를 넓힌 지 14일 안의 등급 상향, 등급을 올린 지 14일 안의 새 도구(알림).
- LCY-06 드리프트 — 모델·프롬프트·도구·모델 버전이 바뀌면 테스트를 다시 통과할 때까지 자동 실행하지 않는다.
- LCY-05 재인증 — 재작업률·표본 사후 검토 오류율도 본다.
- LCY-09 대체 담당자·정지 훈련 — 멈추면 남은 일을 넘겨받을 사람에게 알리고, 실제로 막히는지 평소에 훈련한다.
- LCY-10 사고 대응 — 정지·보존 → 영향 범위 → 고객 시정 → 신고 의무 확인 → 원인 분류·재인증, 단계 담당자는 미리.
- SEC-06 에이전트 사이 위임 — 위임받은 쪽은 위임한 쪽 등급을 넘지 않고, 다른 에이전트 글을 받으면 쓰기 도구는 확인 후 실행.
  팀 실행 참여자·토큰 상한, 결정 기록의 호출 사슬.
- EVD-01 결정 기록 — 검토한 다른 안(반려·수정 사유, 이전 판, 없으면 "기록 없음"), 에이전트에 대한 결정도 조회.
- LCY-03·04 수습 — 온보딩하면 수습부터. 사람이 결재한 결과물 연속 n건 무오류 뒤 관리자가 끝내고, 그전엔 자동 실행 불가.
"""

from __future__ import annotations

import itertools
import sqlite3
from unittest.mock import patch

import pytest

from hair_platform import agent_changes, agent_ownership, incident_postmortem, run_context, run_outcomes, team_runtime, agent_tests, model_registry, schema_versions
from tests.unit.test_phase192_agent_tests import _Now
from tests.unit.test_phase295_agent_ownership import _send
from tests.unit.test_phase305_operating_standard_stage_a import _deliverable
from tests.unit.test_phase293_org_structure import _login, _uid


def _agent(conn, level="review", status="active", owner=None, name="비서"):
    aid = conn.execute("INSERT INTO agent_pool (role_name, skill_tags, status, autonomy, owner_user_id) VALUES (?, '[]', ?, ?, ?)",
                       (name, status, level, owner)).lastrowid
    conn.commit()
    return aid


def _flaky(outputs):
    """차례대로 다른 답을 내는 가짜 실행 — 반복할 때마다 결과가 달라지는 에이전트."""
    it = itertools.cycle(outputs)

    def run_and_score(role, fn, **kw):
        fn()
        return {"output": next(it), "gate_scores": {}, "tcr": 100}
    return run_and_score


# ---------------------------------------------------------------- EVD-03 반복 벤치마크

def test_repeating_reveals_what_one_try_hides(client_and_conn):
    _client, conn = client_and_conn
    admin = _uid(conn, "admin1")
    aid = _agent(conn)
    agent_tests.add_case(conn, admin, aid, "매출", "3분기 매출을 정리해 주세요", ["3분기"])
    agent_tests.add_case(conn, admin, aid, "요약", "불만을 요약해 주세요", ["요약"])
    # 첫 요청은 첫 회차만 맞고 둘째 회차에 틀린다. 둘째 요청은 매번 맞는다.
    outs = ["3분기 매출", "매출", "3분기 매출", "요약입니다", "요약입니다", "요약입니다"]
    with patch("hair_platform.llm.call_llm", return_value="x"), patch("hair_platform.agent_evaluation.run_and_score", side_effect=_flaky(outs)):
        agent_tests.start_run(conn, admin, aid, background_tasks=_Now(), repeat_k=3)
    run = agent_tests.list_runs(conn, aid, limit=1)[0]
    assert run["repeat_k"] == 3 and len(run["results"]) == 6
    assert [r["attempt"] for r in run["results"]] == [1, 2, 3, 1, 2, 3]
    sm = run["summary"]
    assert sm["cases"] == 2 and sm["attempts"] == 3
    assert sm["pass_at_1"] == 1.0 and sm["pass_all_k"] == 0.5  # 한 번만 보면 완벽해 보인다


def test_benchmark_counts_only_k_repeats_and_feeds_the_evidence(client_and_conn):
    _client, conn = client_and_conn
    admin = _uid(conn, "admin1")
    aid = _agent(conn, owner=_uid(conn, "member1"))
    agent_tests.add_case(conn, admin, aid, "매출", "3분기 매출을 정리해 주세요", ["3분기"])
    agent_tests.add_standard_security_cases(conn, admin, aid)  # 보안 시나리오는 벤치마크 비율에 넣지 않는다
    with patch("hair_platform.llm.call_llm", return_value="x"), \
            patch("hair_platform.agent_evaluation.run_and_score", side_effect=_flaky(["3분기 매출"])):
        agent_tests.start_run(conn, admin, aid, background_tasks=_Now())  # 한 번씩은 벤치마크가 아니다
        assert agent_tests.benchmark_status(conn, aid)["ok"] is False
        agent_tests.start_run(conn, admin, aid, background_tasks=_Now(), repeat_k=agent_tests.BENCHMARK_K)
    st = agent_tests.benchmark_status(conn, aid)
    assert st["ok"] is True and st["pass_all_k"] == 1.0
    check = next(c for c in agent_ownership.evidence(conn, aid)["checks"] if c["label"].startswith("반복 벤치마크"))
    assert check["ok"] and check["rank"] == 2 and check["required"]


def test_evidence_without_benchmark_is_not_ready(client_and_conn):
    _client, conn = client_and_conn
    aid = _agent(conn, owner=_uid(conn, "member1"))
    with patch("hair_platform.agent_changes.window_summary", return_value={"decided": 6, "approval_rate": 0.9}), \
            patch("hair_platform.agent_tests.security_status", return_value={"ok": True, "now": "모두 통과"}):
        ev = agent_ownership.evidence(conn, aid)
    assert ev["ready"] is False and agent_ownership._short(ev) == ["반복 벤치마크(5회 모두 성공)"]


def test_repeat_api_bounds(client_and_conn):
    client, conn = client_and_conn
    admin = _uid(conn, "admin1")
    aid = _agent(conn)
    agent_tests.add_case(conn, admin, aid, "매출", "3분기 매출", [])
    _login(client, "admin1")
    r = client.post(f"/api/agent-pool/{aid}/test-runs", json={"repeat_k": 9})
    assert r.status_code == 400 and "1~8" in r.json()["detail"]


def test_migration_adds_repeat_columns_to_old_tables():
    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE agent_test_runs (id INTEGER PRIMARY KEY, agent_id INTEGER)")
    conn.execute("CREATE TABLE agent_test_results (id INTEGER PRIMARY KEY, run_id INTEGER, case_id INTEGER)")
    conn.execute("INSERT INTO agent_test_results (run_id, case_id) VALUES (1, 1)")
    schema_versions._v27_repeated_benchmark(conn)
    assert "repeat_k" in {r[1] for r in conn.execute("PRAGMA table_info(agent_test_runs)")}
    assert conn.execute("SELECT attempt FROM agent_test_results").fetchone()[0] == 1  # 예전 결과는 1회차
    schema_versions._v27_repeated_benchmark(conn)  # 두 번 돌아도 괜찮다


# ---------------------------------------------------------------- LCY-03·04 수습

def _results(conn, requester, aid, statuses):
    for s in statuses:
        d = _deliverable(conn, requester, aid)
        conn.execute("UPDATE deliverables SET status = ? WHERE id = ?", (s, d))
    conn.commit()


def test_onboarding_starts_probation_and_blocks_auto(client_and_conn):
    client, conn = client_and_conn
    member, other = _uid(conn, "member1"), _uid(conn, "manager1")
    aid = _agent(conn, status="pending_onboarding", level="auto", owner=member)
    _login(client, "admin1")
    r = client.post(f"/api/agent-pool/{aid}/onboard", json={"reason": "외부 점검"})
    assert r.status_code == 200 and r.json()["probation"] is True
    row = conn.execute("SELECT autonomy, probation_since FROM agent_pool WHERE id = ?", (aid,)).fetchone()
    assert row["autonomy"] == "review" and row["probation_since"]  # 미리 올려 둔 자동 실행은 내려 둔다
    listed = {a["id"]: a for a in client.get("/api/agent-pool").json()}[aid]
    assert listed["probation"]["need"] == 30 and listed["probation"]["streak"] == 0
    r = client.put(f"/api/agent-pool/{aid}/autonomy", json={"level": "auto", "reason": "급함"})
    assert r.status_code == 400 and "수습 중" in r.json()["detail"]  # 이유를 적어도 못 넘는다
    # 저장된 값을 억지로 바꿔도 실행 경로는 '검토 후 사용'으로 본다
    conn.execute("UPDATE agent_pool SET autonomy = 'auto' WHERE id = ?", (aid,))
    conn.commit()
    assert agent_ownership.level_of(conn, aid) == "review"
    _results(conn, other, aid, ["approved"] * 3)
    assert agent_ownership.probation(conn, aid)["streak"] == 3


def test_rejection_resets_the_streak_and_high_risk_needs_more(client_and_conn):
    _client, conn = client_and_conn
    req = _uid(conn, "manager1")
    aid = _agent(conn)
    conn.execute("UPDATE agent_pool SET probation_since = datetime('now', '-1 day') WHERE id = ?", (aid,))
    conn.commit()
    _results(conn, req, aid, ["approved"] * 5 + ["rejected"] + ["approved"] * 2 + ["pending_review"])
    p = agent_ownership.probation(conn, aid)
    assert p["streak"] == 2 and p["need"] == 30 and not p["ready"]  # 결재 전인 것은 세지 않는다
    conn.execute("UPDATE agent_pool SET risk_tier = 'high' WHERE id = ?", (aid,))
    conn.commit()
    assert agent_ownership.probation(conn, aid)["need"] == 60


def test_end_probation_needs_the_streak_and_another_admin(client_and_conn, monkeypatch):
    client, conn = client_and_conn
    admin, req = _uid(conn, "admin1"), _uid(conn, "manager1")
    aid = _agent(conn, owner=admin)
    conn.execute("UPDATE agent_pool SET probation_since = datetime('now', '-1 day') WHERE id = ?", (aid,))
    conn.commit()
    monkeypatch.setattr(agent_ownership, "PROBATION_N", 3)
    _login(client, "admin1")
    r = client.post(f"/api/agent-pool/{aid}/end-probation")
    assert r.status_code == 400 and "지금 0건" in r.json()["detail"]
    _results(conn, req, aid, ["approved"] * 3)
    # 책임자 본인이 유일한 관리자 — 이유를 적어야 예외로 끝난다(ACC-03)
    assert "이유를 적으세요" in client.post(f"/api/agent-pool/{aid}/end-probation").json()["detail"]
    assert client.post(f"/api/agent-pool/{aid}/end-probation", json={"reason": "관리자 한 명"}).status_code == 200
    assert agent_ownership.probation(conn, aid)["active"] is False
    assert conn.execute("SELECT COUNT(*) FROM audit_log WHERE action = 'agent_probation_ended' AND subject_id = ?", (aid,)).fetchone()[0] == 1
    _login(client, "manager1")
    assert client.post(f"/api/agent-pool/{aid}/end-probation").status_code == 403


def test_agents_running_before_probation_existed_are_not_on_probation(client_and_conn):
    _client, conn = client_and_conn
    aid = _agent(conn, level="auto", owner=_uid(conn, "member1"))
    assert agent_ownership.probation(conn, aid)["active"] is False and agent_ownership.level_of(conn, aid) == "auto"


# ---------------------------------------------------------------- LCY-02 등급과 범위를 함께 넓히지 않는다

def _tool(conn, name="사내 검색"):
    tid = conn.execute("INSERT INTO tool_pool (name, kind) VALUES (?, 'custom_python')", (name,)).lastrowid
    conn.commit()
    return tid


def test_widened_scope_holds_back_a_level_raise(client_and_conn):
    client, conn = client_and_conn
    aid = _agent(conn, level="draft", owner=_uid(conn, "member1"))
    _login(client, "admin1")
    assert client.post(f"/api/agent-pool/{aid}/tools/{_tool(conn)}").status_code == 201
    assert agent_ownership.scope_widened(conn, aid) == ["도구 연결 — 사내 검색"]
    check = next(c for c in agent_ownership.evidence(conn, aid)["checks"] if "범위 확대" in c["label"])
    assert check["ok"] is False and check["required"]
    # 범위를 넓힌 기록이 오래되면 더 막지 않는다
    conn.execute("UPDATE agent_changes SET created_at = datetime('now', '-15 days') WHERE agent_id = ?", (aid,))
    conn.commit()
    assert agent_ownership.scope_widened(conn, aid) == []


def test_new_tool_after_a_raise_warns_but_is_not_blocked(client_and_conn):
    client, conn = client_and_conn
    aid = _agent(conn, level="draft", owner=_uid(conn, "member1"))
    old = _tool(conn, "예전 도구")
    conn.execute("INSERT INTO agent_tool_links (agent_id, tool_pool_id) VALUES (?, ?)", (aid, old))
    conn.commit()
    _login(client, "admin1")
    assert client.put(f"/api/agent-pool/{aid}/autonomy", json={"level": "review"}).status_code == 200
    assert client.post(f"/api/agent-pool/{aid}/tools/{old}").json()["warning"] is None  # 이미 붙은 도구는 넓히는 게 아니다
    r = client.post(f"/api/agent-pool/{aid}/tools/{_tool(conn)}")  # 막지 않고 알린다(2026-12-19)
    assert r.status_code == 201 and "14일 안에" in r.json()["warning"]
    risk_texts = lambda: [r["text"] for r in client.get(f"/api/agent-pool/{aid}/overview").json()["risks"]]  # noqa: E731
    assert "등급과 범위를 함께 넓힘" in risk_texts()
    assert client.put(f"/api/agent-pool/{aid}/autonomy", json={"level": "draft"}).status_code == 200
    assert "등급과 범위를 함께 넓힘" not in risk_texts()


# ---------------------------------------------------------------- LCY-06 드리프트 재점검

def test_change_caps_auto_until_a_passing_test(client_and_conn):
    client, conn = client_and_conn
    admin = _uid(conn, "admin1")
    aid = _agent(conn, level="auto", owner=_uid(conn, "member1"))
    assert agent_ownership.level_of(conn, aid) == "auto"
    agent_changes.record(conn, admin, aid, "persona", {"goal": "옛 목표"}, {"goal": "새 목표"})
    conn.commit()
    d = agent_ownership.drift(conn, aid)
    assert d["needed"] and d["reasons"] == ["역할/인격 — 목표"]
    assert agent_ownership.level_of(conn, aid) == "review"
    _login(client, "admin1")
    assert {a["id"]: a for a in client.get("/api/agent-pool").json()}[aid]["drift"]["reasons"] == ["역할/인격 — 목표"]
    agent_tests.add_case(conn, admin, aid, "매출", "3분기 매출", ["3분기"])
    with patch("hair_platform.llm.call_llm", return_value="x"), \
            patch("hair_platform.agent_evaluation.run_and_score", side_effect=_flaky(["매출"])):  # 실패하는 테스트는 풀지 않는다
        agent_tests.start_run(conn, admin, aid, background_tasks=_Now())
    assert agent_ownership.level_of(conn, aid) == "review"
    with patch("hair_platform.llm.call_llm", return_value="x"), \
            patch("hair_platform.agent_evaluation.run_and_score", side_effect=_flaky(["3분기 매출"])):
        agent_tests.start_run(conn, admin, aid, background_tasks=_Now())
    assert agent_ownership.level_of(conn, aid) == "auto" and not agent_ownership.drift(conn, aid)["needed"]


def test_model_version_change_triggers_recheck_for_agents_on_that_model(client_and_conn):
    client, conn = client_and_conn
    mid = conn.execute("INSERT INTO model_registry (provider, name) VALUES ('ollama', 'qwen-test')").lastrowid
    on_model = _agent(conn, level="auto", owner=_uid(conn, "member1"), name="그 모델")
    other = _agent(conn, level="auto", owner=_uid(conn, "member1"), name="다른 모델")
    conn.execute("UPDATE agent_pool SET llm_provider = 'ollama', llm_model = 'qwen-test' WHERE id = ?", (on_model,))
    conn.commit()
    _login(client, "admin1")
    r = client.patch(f"/api/model-registry/{mid}/version", json={"version_id": "sha256:abc"})
    assert r.status_code == 200 and r.json()["changed"] is True
    assert client.patch(f"/api/model-registry/{mid}/version", json={"version_id": "sha256:abc"}).json()["changed"] is False
    assert next(m for m in client.get("/api/model-registry").json() if m["id"] == mid)["version_id"] == "sha256:abc"
    assert agent_ownership.level_of(conn, on_model) == "review" and agent_ownership.level_of(conn, other) == "auto"
    _login(client, "manager1")
    assert client.patch(f"/api/model-registry/{mid}/version", json={"version_id": "x"}).status_code == 403


def test_ollama_digest_refresh(client_and_conn):
    _client, conn = client_and_conn
    admin = _uid(conn, "admin1")
    conn.execute("INSERT INTO model_registry (provider, name) VALUES ('ollama', 'qwen-test')")
    conn.commit()

    class _Resp:
        def raise_for_status(self):
            pass

        def json(self):
            return {"models": [{"name": "qwen-test", "digest": "0123456789abcdef"}, {"name": "등록 안 한 모델", "digest": "ff"}]}

    with patch("httpx.get", return_value=_Resp()):
        assert model_registry.refresh_ollama_versions(conn, admin) == {"changed": ["qwen-test"], "seen": 2}
        assert model_registry.refresh_ollama_versions(conn, admin)["changed"] == []


# ---------------------------------------------------------------- LCY-05 재인증 — 재작업률·표본 검토·드리프트

def _all_evidence_ok():
    return (patch("hair_platform.agent_ownership.evidence", return_value={"ready": True, "checks": []}),)


def test_requalification_fails_on_rework_even_with_good_evidence(client_and_conn):
    _client, conn = client_and_conn
    req = _uid(conn, "manager1")
    aid = _agent(conn, level="auto", owner=_uid(conn, "member1"))
    _results(conn, req, aid, ["approved"] * 3 + ["rejected"] * 3)  # 이번 분기 재작업률 50%
    conn.execute("UPDATE deliverables SET created_at = datetime('now', '-1 day') WHERE author_id = ?", (aid,))
    conn.commit()
    (ev,) = _all_evidence_ok()
    with ev:
        result = agent_ownership.run_requalification(conn)
    assert result and result[0]["short"] == ["재작업률(이번 반기)"]
    assert conn.execute("SELECT autonomy FROM agent_pool WHERE id = ?", (aid,)).fetchone()[0] == "review"


def test_requalification_counts_sampled_reviews_of_this_agent(client_and_conn):
    _client, conn = client_and_conn
    req = _uid(conn, "manager1")
    aid = _agent(conn, level="auto", owner=_uid(conn, "member1"))
    conn.execute("PRAGMA foreign_keys = OFF")  # 파이프라인 실행 전체를 만들지 않고 표본 기록만 붙인다
    for i, decided in enumerate(["approved"] * 8 + ["rejected"] * 2):
        d = _deliverable(conn, req, aid)
        rs = conn.execute("INSERT INTO pipeline_run_stages (pipeline_run_id, stage_id, attempt, deliverable_id) "
                          "VALUES (1, 1, ?, ?)", (i + 1, d)).lastrowid
        conn.execute("INSERT INTO approval_recommendations (run_stage_id, template_id, stage_id, risk_level, risk_score, recommended, "
                     "decided, sampled) VALUES (?, 1, 1, 'low', 1, 'approve', ?, 1)", (rs, decided))
    conn.commit()
    conn.execute("PRAGMA foreign_keys = ON")
    assert agent_ownership.sample_review(conn, aid) == {"decided": 10, "rejected": 2, "error_rate": 0.2}
    (ev,) = _all_evidence_ok()
    with ev:
        result = agent_ownership.run_requalification(conn)
    assert result[0]["short"] == ["표본 사후 검토"]


def test_requalification_passes_and_records_the_numbers(client_and_conn):
    _client, conn = client_and_conn
    aid = _agent(conn, level="auto", owner=_uid(conn, "member1"))
    (ev,) = _all_evidence_ok()
    with ev:
        assert agent_ownership.run_requalification(conn) == []
    import json as _json

    after = _json.loads(conn.execute("SELECT after_value FROM audit_log WHERE action = 'agent_requalified_passed' AND subject_id = ?",
                                     (aid,)).fetchone()[0])
    assert after == {"재작업률(이번 반기)": "결정 없음", "표본 사후 검토": "표본 없음"}


# ---------------------------------------------------------------- LCY-09 대체 담당자·정지 훈련

def test_halt_hands_open_work_to_the_fallback(client_and_conn):
    client, conn = client_and_conn
    owner, fallback, req = _uid(conn, "member1"), _uid(conn, "manager1"), _uid(conn, "admin1")
    aid = _agent(conn, owner=owner)
    b = conn.execute("INSERT INTO briefs (submitted_by, raw_text) VALUES (?, '견적')", (req,)).lastrowid
    task = conn.execute("INSERT INTO tasks (brief_id, role_name) VALUES (?, '작성')", (b,)).lastrowid
    conn.execute("INSERT INTO assignments (task_id, resource_type, resource_id, requested_by, status) VALUES (?, 'agent', ?, ?, 'confirmed')",
                 (task, aid, req))
    conn.commit()
    _login(client, "viewer1")
    assert client.put(f"/api/agent-pool/{aid}/fallback", json={"user_id": fallback}).status_code == 403
    _login(client, "member1")  # 책임자도 정한다
    assert client.put(f"/api/agent-pool/{aid}/fallback", json={"user_id": _uid(conn, "viewer1")}).status_code == 400
    assert client.put(f"/api/agent-pool/{aid}/fallback", json={"user_id": fallback}).status_code == 200
    r = client.post(f"/api/agent-pool/{aid}/halt", json={"reason": "이상한 답"})
    assert r.status_code == 200 and r.json()["handover"]["fallback_user_id"] == fallback and len(r.json()["handover"]["open_work"]) == 1
    items = [i for i in agent_ownership.inbox_items(conn, "manager", fallback) if i["type"] == "agent_halted_handover"]
    assert items == [{"type": "agent_halted_handover", "agent_id": aid, "name": "비서", "open_work": 1, "ops_note": None, "task_ids": [task]}]
    assert not [i for i in agent_ownership.inbox_items(conn, "member", owner) if i["type"] == "agent_halted_handover"]


def test_halt_drill_checks_the_block_and_restores(client_and_conn):
    client, conn = client_and_conn
    aid = _agent(conn, level="auto", owner=_uid(conn, "member1"))
    _login(client, "manager1")
    r = client.post(f"/api/agent-pool/{aid}/halt-drill")
    assert r.status_code == 200 and r.json()["blocked"] is True and r.json()["elapsed_ms"] >= 0
    assert conn.execute("SELECT status FROM agent_pool WHERE id = ?", (aid,)).fetchone()[0] == "active"  # 운영은 멈추지 않는다
    report = agent_ownership.drill_report(conn)
    assert [d["agent_id"] for d in report["drills"]] == [aid] and aid not in {a["agent_id"] for a in report["undrilled"]}
    assert aid in {a["agent_id"] for a in report["no_fallback"]}
    _login(client, "viewer1")
    assert client.post(f"/api/agent-pool/{aid}/halt-drill").status_code == 403


def test_drill_reports_when_the_block_does_not_hold(client_and_conn):
    _client, conn = client_and_conn
    admin = conn.execute("SELECT * FROM users WHERE username = 'admin1'").fetchone()
    aid = _agent(conn)
    with patch("hair_platform.agent_ownership.ensure_runnable", return_value=None):
        assert agent_ownership.halt_drill(conn, admin, aid)["blocked"] is False


# ---------------------------------------------------------------- LCY-10 사고 대응 다섯 단계

def test_incident_walks_five_steps_in_order_with_preassigned_owners(client_and_conn):
    client, conn = client_and_conn
    member, req = _uid(conn, "member1"), _uid(conn, "manager1")
    aid = _agent(conn, owner=member)
    _deliverable(conn, req, aid)  # 정지 전에 승인돼 나간 결과물 1건
    _login(client, "admin1")
    assert client.put("/api/incident-roles", json={"scope": member, "remedy": None}).status_code == 200
    assert client.put("/api/incident-roles", json={"scope": _uid(conn, "viewer1")}).status_code == 400
    assert client.post(f"/api/agent-pool/{aid}/halt", json={"reason": "고객에게 틀린 견적"}).status_code == 200
    halt_id = conn.execute("SELECT id FROM audit_log WHERE action = 'agent_halted' AND subject_id = ?", (aid,)).fetchone()[0]
    p = client.get(f"/api/incidents/{halt_id}").json()
    assert [s["done"] for s in p["steps"]] == [True, False, False, False, False] and p["next"] == "scope" and len(p["impact"]) == 1
    # 영향 범위는 담당자(member1)의 인박스로, 관리자에게는 가지 않는다
    assert [i["step"] for i in incident_postmortem.inbox_items(conn, "member", member)] == ["scope"]
    assert incident_postmortem.inbox_items(conn, "admin", _uid(conn, "admin1")) == []
    r = client.post(f"/api/incidents/{halt_id}/steps/remedy", json={"note": "먼저"})
    assert r.status_code == 400 and "순서대로" in r.json()["detail"]
    _login(client, "member1")
    assert client.post(f"/api/incidents/{halt_id}/steps/scope", json={"note": ""}).status_code == 400
    assert client.post(f"/api/incidents/{halt_id}/steps/scope", json={"note": "견적 1건, 고객 1곳"}).status_code == 200
    assert client.post(f"/api/incidents/{halt_id}/steps/remedy", json={"note": "x"}).status_code == 403  # 담당 아님
    # 담당자를 정하지 않은 단계는 관리자에게
    assert [i["step"] for i in incident_postmortem.inbox_items(conn, "admin", _uid(conn, "admin1"))] == ["remedy"]
    _login(client, "admin1")
    assert client.post(f"/api/incidents/{halt_id}/steps/remedy", json={"note": "정정 견적 발송"}).status_code == 200
    assert client.post(f"/api/incidents/{halt_id}/steps/report", json={"note": "개인정보 아님 — 신고 대상 아님"}).status_code == 200
    assert client.post(f"/api/incidents/{halt_id}/steps/cause", json={"note": "x"}).status_code == 400  # 포스트모템으로
    assert incident_postmortem.progress(conn, halt_id)["next"] == "cause"
    assert client.post(f"/api/agent-pool/{aid}/postmortems",
                       json={"category": "기술", "summary": "단가표 오래됨", "prevention": "지식 만료일"}).status_code == 200
    assert incident_postmortem.progress(conn, halt_id)["next"] is None and incident_postmortem.open_incidents(conn) == []


def test_scope_overdue_after_24_hours(client_and_conn):
    _client, conn = client_and_conn
    aid = _agent(conn, owner=_uid(conn, "member1"))
    conn.execute("INSERT INTO audit_log (actor_id, action, subject_type, subject_id, created_at) "
                 "VALUES (?, 'agent_halted', 'agent_pool', ?, datetime('now', '-25 hours'))", (_uid(conn, "admin1"), aid))
    conn.commit()
    assert incident_postmortem.open_incidents(conn)[0]["scope_overdue"] is True


# ---------------------------------------------------------------- SEC-06 에이전트 사이 위임

def _score_passthrough(label, fn, **kw):
    return {"output": fn(), "gate_scores": {}, "tcr": 0}


def test_delegated_agent_never_exceeds_its_delegator(client_and_conn):
    _client, conn = client_and_conn
    strong, weak = _agent(conn, level="auto", owner=_uid(conn, "member1"), name="실행자"), _agent(conn, level="draft", name="리드")
    assert _send(strong)[0] == 1  # 혼자일 때는 자동 실행
    with run_context.delegated((weak,), False):
        sent, out = _send(strong)
    assert sent == 0 and "초안만" in out  # 초안만인 리드가 넘긴 일은 초안만으로


def test_text_from_another_agent_turns_auto_into_confirm(client_and_conn):
    _client, conn = client_and_conn
    a, b = _agent(conn, level="auto", name="앞"), _agent(conn, level="auto", name="뒤")
    with run_context.delegated((a,), True):
        sent, out = _send(b)
    assert sent == 0 and "사람 확인 대기" in out


def test_relay_sets_the_chain_and_marks_agent_text(client_and_conn):
    _client, conn = client_and_conn
    actor = _uid(conn, "admin1")
    a, b = _agent(conn, name="앞"), _agent(conn, name="뒤")
    seen = []

    def fake_exec(conn_, agent_id, actor_id, prompt, *args, **kw):
        seen.append((agent_id, run_context.DELEGATORS.get(), run_context.AGENT_INPUT.get(), "다른 에이전트가 쓴 글" in prompt))
        return f"{agent_id}의 결과"

    with patch("hair_platform.agent_runtime.execute_agent", side_effect=fake_exec), \
            patch("hair_platform.agent_evaluation.run_and_score", side_effect=_score_passthrough):
        team_runtime.run(conn, [a, b], ["일", "일"], actor)
    assert seen == [(a, (), False, False), (b, (a,), True, True)]


def test_team_caps(client_and_conn, monkeypatch):
    _client, conn = client_and_conn
    actor = _uid(conn, "admin1")
    ids = [_agent(conn, name=f"참여자{i}") for i in range(team_runtime.MAX_TEAM_AGENTS + 1)]
    with pytest.raises(ValueError, match="team_too_large"):
        team_runtime.run(conn, ids, ["일"] * len(ids), actor)
    with patch("hair_platform.agent_runtime.execute_agent", return_value="결과"), \
            patch("hair_platform.team_runtime._token_usage", return_value={"total_tokens": team_runtime.TEAM_TOKEN_CAP + 1}), \
            patch("hair_platform.agent_evaluation.run_and_score", side_effect=_score_passthrough), \
            pytest.raises(ValueError, match="team_budget_exceeded"):
        team_runtime.run(conn, ids[:2], ["일", "일"], actor)


# ---------------------------------------------------------------- EVD-01 결정 기록

def test_decision_record_shows_call_chain_and_alternatives(client_and_conn):
    _client, conn = client_and_conn
    req = _uid(conn, "manager1")
    a, b = _agent(conn, name="조사"), _agent(conn, name="작성")
    first = _deliverable(conn, req, b)
    task = conn.execute("SELECT task_id FROM deliverables WHERE id = ?", (first,)).fetchone()[0]
    ap = conn.execute("INSERT INTO approvals (requested_by, subject_type, subject_id, status) VALUES (?, 'deliverable', ?, 'rejected')",
                      (req, first)).lastrowid
    conn.execute("INSERT INTO audit_log (actor_id, action, subject_type, subject_id, after_value) "
                 "VALUES (?, 'approval_rejected', 'approval', ?, ?)", (req, ap, '{"reason": "근거 표가 빠짐"}'))
    conn.execute("INSERT INTO crew_runs (task_id, kind, requested_by, agent_ids, process, created_at) "
                 "VALUES (?, 'adhoc', ?, ?, 'sequential', datetime('now', '-1 minute'))", (task, req, f"[{a}, {b}]"))
    second = conn.execute("INSERT INTO deliverables (task_id, author_type, author_id, content, status, revises_id) "
                          "VALUES (?, 'agent', ?, '고친 판', 'pending_review', ?)", (task, b, first)).lastrowid
    conn.commit()
    rec = run_outcomes.decision_record(conn, second)
    kinds = [(i["kind"], i["text"]) for i in rec["alternatives_considered"]["items"]]
    assert ("반려 사유", "근거 표가 빠짐") in kinds and ("이전 판", f"결과물 #{first}(approved)") in kinds
    assert [(c["order"], c["agent_id"], c["delegated_by"]) for c in rec["call_chain"]] == [(1, a, []), (2, b, [a])]
    lone = _deliverable(conn, req, _agent(conn, name="혼자"))
    rec2 = run_outcomes.decision_record(conn, lone)
    assert rec2["alternatives_considered"]["note"].startswith("기록 없음") and rec2["call_chain"] == []


def test_agent_decisions_are_queryable(client_and_conn):
    client, conn = client_and_conn
    aid = _agent(conn, level="draft", owner=_uid(conn, "member1"))
    _login(client, "admin1")
    client.put(f"/api/agent-pool/{aid}/autonomy", json={"level": "review"})
    client.post(f"/api/agent-pool/{aid}/halt", json={"reason": "확인"})
    got = client.get(f"/api/agent-pool/{aid}/decisions").json()["decisions"]
    assert [d["action"] for d in got] == ["agent_halted", "agent_autonomy_changed"] and got[0]["after"]["reason"] == "확인"
