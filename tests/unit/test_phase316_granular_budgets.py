"""에이전트별·파이프라인 실행별 AI 비용 한도(2026-12-29, 경쟁 제품 벤치마크 — `ai_budget.py`, 스키마 버전 42)."""

from __future__ import annotations

import pytest

from hair_platform import ai_budget, llm_usage


def _ids(conn):
    return {r["username"]: r["id"] for r in conn.execute("SELECT id, username FROM users")}


def _priced_agent_usage(conn, agent_id, usd):
    """단가 $1/1M 입력 토큰인 모델로 그 에이전트 몫 사용 기록."""
    conn.execute("INSERT OR IGNORE INTO model_registry (provider, name, price_input_per_1m, price_output_per_1m) "
                 "VALUES ('openai', 'budget-model', 1.0, 0.0)")
    conn.execute("INSERT INTO llm_usage (provider, model, prompt_tokens, completion_tokens, agent_id) "
                 "VALUES ('openai', 'budget-model', ?, 0, ?)", (int(usd * 1_000_000), agent_id))
    conn.commit()


def _priced_run_usage(conn, pipeline_run_id, usd):
    conn.execute("INSERT OR IGNORE INTO model_registry (provider, name, price_input_per_1m, price_output_per_1m) "
                 "VALUES ('openai', 'budget-model', 1.0, 0.0)")
    conn.execute("INSERT INTO llm_usage (provider, model, prompt_tokens, completion_tokens, pipeline_run_id) "
                 "VALUES ('openai', 'budget-model', ?, 0, ?)", (int(usd * 1_000_000), pipeline_run_id))
    conn.commit()


def _two_agents(conn):
    return [r[0] for r in conn.execute("SELECT id FROM agent_pool ORDER BY id LIMIT 2")]


def _two_runs_of_same_template(conn):
    admin = _ids(conn)["admin1"]
    tpl = conn.execute("SELECT id FROM pipeline_templates LIMIT 1").fetchone()[0]
    brief = conn.execute("INSERT INTO briefs (submitted_by, raw_text) VALUES (?, '요청')", (admin,)).lastrowid
    task = conn.execute("INSERT INTO tasks (brief_id, role_name) VALUES (?, '담당')", (brief,)).lastrowid
    runs = [
        conn.execute(
            "INSERT INTO pipeline_runs (pipeline_template_id, task_id, actor_id, status) VALUES (?, ?, ?, 'running')",
            (tpl, task, admin),
        ).lastrowid
        for _ in range(2)
    ]
    conn.commit()
    return tpl, runs


def test_agent_budget_blocks_only_that_agent(client_and_conn):
    _client, conn = client_and_conn
    admin = _ids(conn)["admin1"]
    a1, a2 = _two_agents(conn)

    ai_budget.set_agent_budget(conn, admin, a1, 5.0)
    _priced_agent_usage(conn, a1, 6)
    _priced_agent_usage(conn, a2, 6)  # a2는 한도가 없으니 얼마를 써도 안 막힘

    with pytest.raises(ai_budget.BudgetExceeded, match="에이전트의 이번 달 AI 비용 한도"):
        ai_budget.check(user_id=admin, agent_id=a1)
    ai_budget.check(user_id=admin, agent_id=a2)  # 다른 에이전트는 영향 없음
    ai_budget.check(user_id=admin)  # agent_id 없이 부르면(예: 대화) 에이전트 한도가 안 걸림


def test_run_budget_blocks_only_that_run_even_across_retries(client_and_conn):
    _client, conn = client_and_conn
    admin = _ids(conn)["admin1"]
    tpl, (run_a, run_b) = _two_runs_of_same_template(conn)

    ai_budget.set_run_budget(conn, admin, tpl, 2.0)
    _priced_run_usage(conn, run_a, 1.0)
    _priced_run_usage(conn, run_a, 1.5)  # 재시도로 두 번째 호출 — 누적이 한도를 넘음
    _priced_run_usage(conn, run_b, 1.0)  # 다른 실행은 그대로 한도 안

    with pytest.raises(ai_budget.BudgetExceeded, match="파이프라인 실행의 전체 비용 한도"):
        ai_budget.check(user_id=admin, pipeline_run_id=run_a)
    ai_budget.check(user_id=admin, pipeline_run_id=run_b)


def test_check_reads_agent_and_run_id_from_scope_when_not_passed(client_and_conn):
    """`llm.py`가 매번 agent_id·pipeline_run_id를 직접 안 넘겨도, 실행 맥락(`llm_usage.scope`)에서 가져온다."""
    _client, conn = client_and_conn
    admin = _ids(conn)["admin1"]
    a1, _a2 = _two_agents(conn)
    ai_budget.set_agent_budget(conn, admin, a1, 1.0)
    _priced_agent_usage(conn, a1, 2.0)

    with llm_usage.scope(agent_id=a1), pytest.raises(ai_budget.BudgetExceeded, match="에이전트의 이번 달"):
        ai_budget.check(user_id=admin)


def test_set_agent_budget_validates_range_and_unknown_agent(client_and_conn):
    _client, conn = client_and_conn
    admin = _ids(conn)["admin1"]
    a1, _a2 = _two_agents(conn)

    with pytest.raises(LookupError):
        ai_budget.set_agent_budget(conn, admin, 999999, 10)
    with pytest.raises(ValueError):
        ai_budget.set_agent_budget(conn, admin, a1, -1)

    result = ai_budget.set_agent_budget(conn, admin, a1, 12.5)
    assert result == {"agent_id": a1, "monthly_budget_usd": 12.5}
    row = conn.execute("SELECT action FROM audit_log WHERE subject_type = 'agent_pool' AND subject_id = ? "
                        "AND action = 'agent_budget_set'", (a1,)).fetchone()
    assert row is not None

    cleared = ai_budget.set_agent_budget(conn, admin, a1, None)
    assert cleared == {"agent_id": a1, "monthly_budget_usd": None}


def test_set_run_budget_validates_range_and_unknown_template(client_and_conn):
    _client, conn = client_and_conn
    admin = _ids(conn)["admin1"]
    tpl = conn.execute("SELECT id FROM pipeline_templates LIMIT 1").fetchone()[0]

    with pytest.raises(LookupError):
        ai_budget.set_run_budget(conn, admin, 999999, 10)
    with pytest.raises(ValueError):
        ai_budget.set_run_budget(conn, admin, tpl, -1)

    result = ai_budget.set_run_budget(conn, admin, tpl, 3.0)
    assert result == {"template_id": tpl, "run_budget_usd": 3.0}


def test_agent_budget_api_requires_admin(client_and_conn):
    client, conn = client_and_conn
    a1, _a2 = _two_agents(conn)

    assert client.post("/login", json={"username": "manager1", "password": "managerpass"}).status_code == 200
    assert client.put(f"/api/agent-pool/{a1}/budget", json={"monthly_budget_usd": 1}).status_code == 403

    assert client.post("/login", json={"username": "admin1", "password": "adminpass"}).status_code == 200
    body = client.put(f"/api/agent-pool/{a1}/budget", json={"monthly_budget_usd": 1}).json()
    assert body == {"agent_id": a1, "monthly_budget_usd": 1.0}
    assert client.put("/api/agent-pool/999999/budget", json={"monthly_budget_usd": 1}).status_code == 404


def test_pipeline_run_budget_api_requires_admin(client_and_conn):
    client, conn = client_and_conn
    tpl = conn.execute("SELECT id FROM pipeline_templates LIMIT 1").fetchone()[0]

    assert client.post("/login", json={"username": "manager1", "password": "managerpass"}).status_code == 200
    assert client.put(f"/api/process-metrics/templates/{tpl}/budget", json={"run_budget_usd": 1}).status_code == 403

    assert client.post("/login", json={"username": "admin1", "password": "adminpass"}).status_code == 200
    body = client.put(f"/api/process-metrics/templates/{tpl}/budget", json={"run_budget_usd": 4.5}).json()
    assert body == {"template_id": tpl, "run_budget_usd": 4.5}
    assert client.put("/api/process-metrics/templates/999999/budget", json={"run_budget_usd": 1}).status_code == 404
