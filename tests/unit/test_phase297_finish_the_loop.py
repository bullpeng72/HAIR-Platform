"""업무 흐름이 끊기던 곳(2026-12-11) — 확인은 요청한 사람의 할 일, 고쳐 달라고 하기, 에이전트는 배정하면 바로 시작."""

from __future__ import annotations

from unittest.mock import patch

import pytest

from hair_platform import agent_start, brief_flow, inbox, org_policy, pool_catalog, wizard
from tests.unit.test_phase293_org_structure import _login, _person, _uid


def _types(conn, name, role="member"):
    return [i["type"] for i in inbox.get_inbox(conn, _uid(conn, name), role)]


@pytest.fixture
def w(client_and_conn):
    """member1이 요청하고 manager1이 worker에게 맡긴 일 하나."""
    from hair_platform.auth import Role, create_user

    client, conn = client_and_conn
    worker = create_user(conn, "worker", "workerpass", Role.MEMBER)
    human = _person(conn, "담당", worker)
    b = conn.execute("INSERT INTO briefs (submitted_by, raw_text, created_at) VALUES (?, '안내문을 써 줘', datetime('now'))", (_uid(conn, "member1"),)).lastrowid
    t = conn.execute("INSERT INTO tasks (brief_id, role_name) VALUES (?, '안내문')", (b,)).lastrowid
    conn.execute("INSERT INTO assignments (task_id, resource_type, resource_id, requested_by, status) VALUES (?, 'human', ?, ?, 'confirmed')",
                 (t, human, _uid(conn, "manager1")))
    conn.commit()

    def result(when="-1 hour"):
        conn.execute("INSERT INTO deliverables (task_id, author_type, author_id, content, status, created_at) VALUES (?, 'human', ?, '결과', 'approved', datetime('now', ?))",
                     (t, worker, when))
        conn.commit()

    return {"client": client, "conn": conn, "brief": b, "task": t, "result": result}


def test_the_requesters_confirmation_is_their_task(w):
    conn = w["conn"]
    assert "result_confirm" not in _types(conn, "member1")
    w["result"]()
    items = inbox.get_inbox(conn, _uid(conn, "member1"), "member")
    assert [(i["type"], i["section"]) for i in items] == [("result_confirm", "act")]  # 같은 완료를 두 번 알리지 않는다
    assert "result_confirm" not in _types(conn, "worker") and "result_confirm" not in _types(conn, "manager1", "manager")
    _login(w["client"], "member1")
    d = w["client"].get(f"/api/tasks/{w['task']}").json()
    assert (d["brief_progress"], d["can_confirm"], d["is_requester"], d["result_ready"]) == ("confirm", True, True, True)
    _login(w["client"], "worker", "workerpass")
    assert w["client"].get(f"/api/tasks/{w['task']}").json()["can_confirm"] is False
    _login(w["client"], "member1")
    assert w["client"].post(f"/api/briefs/{w['brief']}/confirm").status_code == 200
    assert "result_confirm" not in _types(conn, "member1")


def test_asking_for_changes_goes_back_to_the_worker_until_a_new_result(w):
    c, conn = w["client"], w["conn"]
    path = f"/api/tasks/{w['task']}/request-changes"
    _login(c, "member1")
    assert c.post(path, json={"reason": "더 짧게"}).status_code == 409  # 아직 결과가 없다
    w["result"]()
    assert c.post(path, json={"reason": " "}).status_code == 409
    _login(c, "worker", "workerpass")
    assert c.post(path, json={"reason": "x"}).status_code == 403
    _login(c, "member1")
    assert c.post(path, json={"reason": "더 짧게 써 주세요"}).status_code == 200
    assert brief_flow.progress(conn, w["brief"]) == "in_progress" and "result_confirm" not in _types(conn, "member1")
    item = next(i for i in inbox.get_inbox(conn, _uid(conn, "worker"), "member") if i["type"] == "change_requested")
    assert item["reason"] == "더 짧게 써 주세요" and item["section"] == "act"
    assert c.get(f"/api/tasks/{w['task']}").json()["change_request"] == "더 짧게 써 주세요"
    assert c.post(path, json={"reason": "또"}).status_code == 409  # 새 결과가 나오기 전
    w["result"]("+1 minute")
    assert brief_flow.progress(conn, w["brief"]) == "confirm"
    assert "change_requested" not in _types(conn, "worker") and "result_confirm" in _types(conn, "member1")
    assert c.get(f"/api/tasks/{w['task']}").json()["change_request"] is None


def test_changes_can_be_asked_for_even_after_closing(w):
    c, conn = w["client"], w["conn"]
    w["result"]()
    _login(c, "member1")
    c.post(f"/api/briefs/{w['brief']}/confirm")
    assert c.post(f"/api/tasks/{w['task']}/request-changes", json={"reason": "다시 보니 숫자가 틀렸어요"}).status_code == 200
    assert brief_flow.progress(conn, w["brief"]) == "in_progress" and "change_requested" in _types(conn, "worker")


# ---------------------------------------------------------------- 에이전트 배정

def _assign(w, **extra):
    agent = w["conn"].execute("SELECT id FROM agent_pool WHERE status = 'active' LIMIT 1").fetchone()[0]
    return w["client"].post(f"/api/tasks/{w['task']}/assignments", json={"resource_type": "agent", "resource_id": agent, **extra})


def r_agent(conn, task):
    return conn.execute("SELECT resource_id FROM assignments WHERE task_id = ? AND resource_type = 'agent'", (task,)).fetchone()[0]


def test_an_agent_starts_when_it_is_given_the_work(w):
    conn = w["conn"]
    _login(w["client"], "manager1")
    with patch("hair_platform.job_queue.enqueue") as q:
        r = _assign(w, start=True).json()
    assert r["status"] == "confirmed" and r["job_id"] and q.call_args.args[1] == "deliverable.agent_execution"
    assert conn.execute("SELECT status FROM agent_execution_jobs WHERE id = ?", (r["job_id"],)).fetchone()[0] == "running"
    assert conn.execute("SELECT status FROM tasks WHERE id = ?", (w["task"],)).fetchone()[0] == "in_progress"
    assert "아직 돌고" in agent_start.start(conn, w["task"], _uid(conn, "manager1"), r_agent(conn, w["task"]))["start_error"]  # 하나만 돈다


def test_assigning_without_starting_still_works(w):
    _login(w["client"], "manager1")
    with patch("hair_platform.job_queue.enqueue") as q:
        r = _assign(w).json()
    assert r["status"] == "confirmed" and "job_id" not in r and not q.called


def test_where_approval_is_required_it_starts_on_approval(w, monkeypatch):
    conn, c = w["conn"], w["client"]
    monkeypatch.setitem(org_policy._STATE, "ai_assignment_approval", "required")
    _login(c, "manager1")
    with patch("hair_platform.job_queue.enqueue") as q:
        r = _assign(w, start=True).json()
        assert r["status"] == "requested" and not q.called
        _login(c, "admin1")
        assert c.post(f"/api/approvals/{r['approval_id']}/decide", json={"approve": True}).status_code == 200
        assert [x.args[1] for x in q.call_args_list] == ["deliverable.agent_execution"]
        assert q.call_args.args[5] == _uid(conn, "manager1")  # 승인한 사람이 아니라 맡긴 사람의 이름으로


def test_candidates_say_what_pressing_the_button_does(w):
    c, conn = w["client"], w["conn"]
    worker = _uid(conn, "worker")
    conn.execute("UPDATE human_pool SET role = '안내문' WHERE user_id = ?", (worker,))
    conn.commit()
    _login(c, "manager1")
    top = lambda: c.post(f"/api/tasks/{w['task']}/match").json()["top"][0]  # noqa: E731
    assert top()["direct"] is False
    conn.execute("UPDATE users SET manager_id = ? WHERE id = ?", (_uid(conn, "manager1"), worker))
    conn.commit()
    assert top()["direct"] is True  # 내 부하 — 바로 확정된다


def test_one_shared_word_is_not_a_recommendation(client_and_conn):
    _client, conn = client_and_conn
    weak = "신입 사원용 사내 보안 교육 안내문을 만들어 줘. 비밀번호·출입증·메일 주의사항을 포함해서 A4 한 장으로."
    assert pool_catalog.suggest_roles_explained(conn, weak)  # 낱말은 겹치지만
    roles = lambda t: [r["role_name"] for r in wizard.recommend(conn, t, "member")["recommendations"] if r["kind"] == "agent"]  # noqa: E731
    assert roles(weak) == []
    assert "계약서 검토자" in roles("유지보수 계약서 손해배상 조항 검토") and "재무 검토자" not in roles("유지보수 계약서 손해배상 조항 검토")


# ---------------------------------------------------------------- 누구에게 맡길까(한 목록)

def test_one_list_holds_everyone_with_recommendations_first(w):
    from hair_platform import pipeline_runtime as pr

    c, conn = w["client"], w["conn"]
    admin = _uid(conn, "admin1")
    tpl = pr.create_pipeline_template(conn, admin, "안내문 절차")
    pr.add_stage(conn, admin, tpl, "요구", "single", [("기획서 작성자", "")], is_requirements_source=True)
    pr.create_pipeline_template(conn, admin, "빈 절차")  # 단계가 없으면 맡길 수 없다
    conn.execute("UPDATE human_pool SET role = '안내문' WHERE user_id = ?", (_uid(conn, "worker"),))
    conn.commit()
    _login(c, "member1")
    assert c.get(f"/api/tasks/{w['task']}/assign-options").status_code == 403
    assert c.get(f"/api/briefs/{w['brief']}/assign-options").status_code == 403
    _login(c, "manager1")
    assert c.get("/api/tasks/99999/assign-options").status_code == 404 and c.get("/api/briefs/99999/assign-options").status_code == 404
    items = c.get(f"/api/tasks/{w['task']}/assign-options").json()["items"]
    assert {i["type"] for i in items} >= {"human", "agent", "pipeline"}
    assert items[0]["state"] == "confirmed" and items[0]["name"] == "담당"  # 이미 맡은 사람이 맨 앞
    assert "안내문 절차" in [i["name"] for i in items] and "빈 절차" not in [i["name"] for i in items]
    rest = [i["recommended"] for i in items if not i["state"]]
    assert rest == sorted(rest, reverse=True)
    d = c.get(f"/api/briefs/{w['brief']}/assign-options").json()
    assert d["title"] == "안내문을 써 줘" and not any(i["state"] for i in d["items"])
    human = next(i for i in d["items"] if i["type"] == "human" and i["name"] == "담당")
    assert human["effect"] == "맡을 사람의 상사 결재" and human["recommended"] is True  # 역할이 요청에 나온다
    conn.execute("UPDATE users SET manager_id = ? WHERE id = ?", (_uid(conn, "manager1"), _uid(conn, "worker")))
    conn.commit()
    human = next(i for i in c.get(f"/api/briefs/{w['brief']}/assign-options").json()["items"] if i["type"] == "human" and i["name"] == "담당")
    assert human["effect"] == "바로 확정"


def test_the_button_says_when_ai_needs_approval(w, monkeypatch):
    _login(w["client"], "manager1")
    effects = lambda: {i["effect"] for i in w["client"].get(f"/api/tasks/{w['task']}/assign-options").json()["items"] if i["type"] == "agent"}  # noqa: E731
    assert effects() == {"바로 시작"}
    monkeypatch.setitem(org_policy._STATE, "ai_assignment_approval", "required")
    assert effects() == {"결재 뒤 시작"}


def test_reset_forgets_who_owned_the_agents(w):
    """초기화는 사람·부서를 지우므로 에이전트의 책임자·소속도 비운다 — 다음에 만든 사람이 책임자로 잘못 이어지지 않게(2026-12-11)."""
    from hair_platform import data_admin

    conn = w["conn"]
    conn.execute("UPDATE agent_pool SET owner_user_id = ?, org_unit_id = 1", (_uid(conn, "worker"),))
    conn.commit()
    data_admin.reset_to_factory_state(conn)
    assert conn.execute("SELECT COUNT(*) FROM agent_pool WHERE owner_user_id IS NOT NULL OR org_unit_id IS NOT NULL").fetchone()[0] == 0


# ---------------------------------------------------------------- AI가 무엇을 받나

def _prompt(w):
    from hair_platform import deliverable_execution

    conn = w["conn"]
    conn.execute("UPDATE agent_execution_jobs SET status = 'succeeded'")
    agent = conn.execute("SELECT id FROM agent_pool WHERE status = 'active' LIMIT 1").fetchone()[0]
    if not conn.execute("SELECT 1 FROM assignments WHERE resource_type = 'agent'").fetchone():
        conn.execute("INSERT INTO assignments (task_id, resource_type, resource_id, requested_by, status) VALUES (?, 'agent', ?, ?, 'confirmed')",
                     (w["task"], agent, _uid(conn, "manager1")))
    return deliverable_execution.start_agent_execution(conn, w["task"], _uid(conn, "manager1"), allow_supervisor_override=True, agent_id=agent)["prompt"]


def test_the_agent_is_told_what_was_asked(w):
    from hair_platform import deliverables, team_runtime

    assert "안내문을 써 줘" in _prompt(w)  # 예전엔 역할 이름만 받았다
    assert "안내문을 써 줘" in team_runtime.describe_for_team_task(w["conn"], w["task"], "text", deliverables._CONTENT_TYPE_INSTRUCTIONS)
    w["conn"].execute("INSERT INTO tasks (brief_id, role_name) VALUES (?, '번역')", (w["brief"],))
    assert "당신이 맡은 일은 '안내문'" in _prompt(w)


def test_the_reason_for_changes_reaches_the_ai(w):
    from hair_platform import pipeline_runtime as pr

    conn = w["conn"]
    w["result"]()
    conn.execute("INSERT INTO deliverables (task_id, author_type, author_id, content, status, created_at) VALUES (?, 'agent', 1, '첫 판 본문', 'approved', datetime('now', '-30 minutes'))", (w["task"],))
    conn.commit()
    _login(w["client"], "member1")
    assert "첫 판 본문" not in _prompt(w)
    assert w["client"].post(f"/api/tasks/{w['task']}/request-changes", json={"reason": "절반으로 줄여 주세요"}).status_code == 200
    prompt = _prompt(w)
    assert "절반으로 줄여 주세요" in prompt and prompt.endswith("첫 판 본문")  # 고칠 점과 고칠 글
    assert "절반으로 줄여 주세요" in pr._stage_initial_input(conn, w["task"])
    tpl = pr.create_pipeline_template(conn, _uid(conn, "admin1"), "절차")
    st = pr.add_stage(conn, _uid(conn, "admin1"), tpl, "작성", "single", [("기획서 작성자", "")], is_requirements_source=True)
    run = conn.execute("INSERT INTO pipeline_runs (pipeline_template_id, task_id, actor_id, status, current_stage_seq, finished_at) VALUES (?, ?, ?, 'completed', 1, datetime('now', '-1 hour'))",
                       (tpl, w["task"], _uid(conn, "manager1"))).lastrowid
    conn.commit()
    pr.restart_from_stage(conn, _uid(conn, "manager1"), run, st, "")
    assert "절반으로 줄여 주세요" in conn.execute("SELECT return_note FROM pipeline_runs WHERE id = ?", (run,)).fetchone()[0]


def test_important_work_gets_a_final_approval(w, monkeypatch):
    """중요한 업무로 정하면 파이프라인 마지막 단계도 사람의 결재를 기다린다."""
    from hair_platform import execution_graph as eg
    from hair_platform import pipeline_runtime as pr

    conn = w["conn"]
    admin = _uid(conn, "admin1")
    tpl = pr.create_pipeline_template(conn, admin, "한 단계 절차")
    st = pr.add_stage(conn, admin, tpl, "작성", "single", [("기획서 작성자", "")], is_requirements_source=True)
    conn.execute("UPDATE pipeline_stages SET requires_human_approval = 0 WHERE id = ?", (st,))
    conn.commit()

    def fake(conn_, agent_ids, descriptions, actor_id, **kw):
        out = "# 안내문\n\n" + "신입 사원이 지킬 일을 적은 안내문입니다. " * 20
        return {"final_output": out, "agents": [{"agent_id": agent_ids[-1], "role_name": "작성자", "name": None, "output": out}],
                "gate_scores": {"A": {"score": 0.9, "passed": True}}, "tcr": 90.0, "delegations": []}

    def run(important):
        t = conn.execute("INSERT INTO tasks (brief_id, role_name, full_approval_line) VALUES (?, '안내문', ?)", (w["brief"], important)).lastrowid
        conn.commit()
        rid = pr.start_pipeline_run(conn, _uid(conn, "member1"), tpl, t)
        monkeypatch.setattr(pr, "score_stage_output", lambda *a, **k: ({"A": {"score": 0.9, "passed": True}}, True))
        with patch("hair_platform.team_runtime.run", side_effect=fake), patch("hair_platform.llm.call_llm", side_effect=RuntimeError("없음")):
            eg.run_pipeline_graph(conn, rid, _uid(conn, "member1"), eg_checkpointer())
        return conn.execute("SELECT status FROM pipeline_runs WHERE id = ?", (rid,)).fetchone()[0]

    assert run(0) == "completed"
    assert run(1) == "paused_for_approval"


def eg_checkpointer():
    from langgraph.checkpoint.memory import InMemorySaver

    return InMemorySaver()


# ---------------------------------------------------------------- 이어지는 일

def _dep(w, role="번역"):
    """w의 할 일이 끝나야 시작하는 다음 할 일."""
    conn = w["conn"]
    t = conn.execute("INSERT INTO tasks (brief_id, role_name) VALUES (?, ?)", (w["brief"], role)).lastrowid
    conn.execute("INSERT INTO task_dependencies (task_id, depends_on_task_id) VALUES (?, ?)", (t, w["task"]))
    conn.commit()
    return t


def test_the_reason_for_rejection_reaches_the_ai(w):
    c, conn = w["client"], w["conn"]
    d = conn.execute("INSERT INTO deliverables (task_id, author_type, author_id, content, status) VALUES (?, 'agent', 1, '반려된 본문', 'pending_review')", (w["task"],)).lastrowid
    conn.execute("INSERT INTO approvals (requested_by, subject_type, subject_id, step, status) VALUES (?, 'deliverable', ?, 1, 'pending')", (_uid(conn, "worker"), d))
    conn.commit()
    _login(c, "manager1")
    a = conn.execute("SELECT id FROM approvals WHERE subject_id = ? AND subject_type = 'deliverable'", (d,)).fetchone()[0]
    assert c.post(f"/api/approvals/{a}/decide", json={"approve": False, "reason": "표로 정리하세요"}).status_code == 200
    prompt = _prompt(w)
    assert "표로 정리하세요" in prompt and prompt.endswith("반려된 본문")
    w["result"]("+1 minute")
    assert "표로 정리하세요" not in _prompt(w)  # 새 결과가 승인되면 지난 사유는 끝


def test_the_next_task_waits_for_the_one_before_it(w):
    c, conn = w["client"], w["conn"]
    nxt = _dep(w)
    agent = conn.execute("SELECT id FROM agent_pool WHERE status = 'active' LIMIT 1").fetchone()[0]
    _login(c, "manager1")
    items = c.get(f"/api/tasks/{nxt}/assign-options").json()["items"]
    assert {i["effect"] for i in items if i["type"] == "agent"} == {"앞선 할 일이 끝나면 시작"}
    with patch("hair_platform.job_queue.enqueue") as q:
        r = c.post(f"/api/tasks/{nxt}/assignments", json={"resource_type": "agent", "resource_id": agent, "start": True}).json()
        assert r["status"] == "confirmed" and r["waiting_for"] == ["안내문"] and not q.called
        assert c.get(f"/api/tasks/{nxt}").json()["waiting_for"] == ["안내문"]
        assert agent_start.start_ready(conn) == 0  # 아직
        w["result"]()
        assert agent_start.start_ready(conn) == 1 and q.call_args.args[1] == "deliverable.agent_execution"
        assert "앞선 할 일 '안내문'의 결과" in q.call_args.args[7]  # 앞 결과를 이어받는다
        assert agent_start.start_ready(conn) == 0  # 한 번만
    assert c.get(f"/api/tasks/{nxt}").json()["waiting_for"] == []


def test_approving_the_first_result_starts_the_next(w):
    from hair_platform import pipeline_runtime as pr

    c, conn = w["client"], w["conn"]
    admin = _uid(conn, "admin1")
    nxt = _dep(w)
    tpl = pr.create_pipeline_template(conn, admin, "다음 절차")
    pr.add_stage(conn, admin, tpl, "작성", "single", [("기획서 작성자", "")], is_requirements_source=True)
    _login(c, "manager1")
    with patch("hair_platform.job_queue.enqueue") as q:
        r = c.post(f"/api/tasks/{nxt}/assignments", json={"resource_type": "pipeline", "resource_id": tpl}).json()
        assert r["waiting_for"] == ["안내문"] and not q.called
        d = conn.execute("INSERT INTO deliverables (task_id, author_type, author_id, content, status) VALUES (?, 'human', ?, '첫 결과', 'pending_review')",
                         (w["task"], _uid(conn, "worker"))).lastrowid
        a = conn.execute("INSERT INTO approvals (requested_by, subject_type, subject_id, step, status) VALUES (?, 'deliverable', ?, 1, 'pending')",
                         (_uid(conn, "worker"), d)).lastrowid
        conn.commit()
        assert c.post(f"/api/approvals/{a}/decide", json={"approve": True}).status_code == 200
        assert [x.args[1] for x in q.call_args_list] == ["pipeline.stage"]
    assert conn.execute("SELECT status FROM pipeline_runs WHERE task_id = ?", (nxt,)).fetchone()[0] == "running"
    assert "첫 결과" in pr._stage_initial_input(conn, nxt)


def test_a_quick_team_is_told_what_was_asked(w):
    c, conn = w["client"], w["conn"]
    agent = conn.execute("SELECT id FROM agent_pool WHERE status = 'active' LIMIT 1").fetchone()[0]
    _login(c, "manager1")
    with patch("hair_platform.job_queue.enqueue") as q:
        assert c.post(f"/api/tasks/{w['task']}/execute-adhoc-crew", json={"agent_ids": [agent], "task_descriptions": ["초안만 쓰세요"]}).status_code == 202
    described = q.call_args.args[6]
    assert described[0].startswith("초안만 쓰세요") and "안내문을 써 줘" in described[0]


@pytest.mark.parametrize("important", [0, 1])
def test_important_work_ending_with_a_person_is_also_approved(w, important):
    from hair_platform import pipeline_runtime as pr

    c, conn = w["client"], w["conn"]
    admin, member, boss = _uid(conn, "admin1"), _uid(conn, "member1"), _uid(conn, "manager1")
    conn.execute("UPDATE users SET manager_id = ? WHERE id = ?", (boss, member))
    tpl = pr.create_pipeline_template(conn, admin, "사람이 끝내는 절차")
    st = pr.add_stage(conn, admin, tpl, "현장 확인", "human", [])
    pr.update_stage(conn, admin, st, instructions="확인", human_assignee_user_id=_uid(conn, "worker"))
    t = conn.execute("INSERT INTO tasks (brief_id, role_name, full_approval_line) VALUES (?, '점검', ?)", (w["brief"], important)).lastrowid
    conn.commit()
    _login(c, "member1")
    b = conn.execute("UPDATE briefs SET submitted_by = ? WHERE id = ?", (member, w["brief"])) and t
    assert c.post(f"/api/tasks/{b}/execute-pipeline", json={"pipeline_template_id": tpl}).status_code == 202
    _login(c, "worker", "workerpass")
    step = conn.execute("SELECT id FROM human_step_tasks ORDER BY id DESC LIMIT 1").fetchone()[0]
    assert c.post(f"/api/human-steps/{step}/complete", json={"output": "현장 이상 없음"}).status_code == 200
    status = lambda: conn.execute("SELECT status FROM pipeline_runs WHERE task_id = ?", (t,)).fetchone()[0]  # noqa: E731
    if not important:
        assert status() == "completed"
        return
    assert status() == "paused_for_approval" and not brief_flow.finished(conn, t)
    _login(c, "manager1")
    a = conn.execute("SELECT id FROM approvals WHERE subject_type = 'pipeline_run_stage' AND status = 'pending'").fetchone()[0]
    assert c.post(f"/api/approvals/{a}/decide", json={"approve": True}).status_code == 200
    assert status() == "completed" and brief_flow.finished(conn, t)


def test_the_assign_queue_lists_only_work_without_anyone(w):
    c, conn = w["client"], w["conn"]
    empty = conn.execute("INSERT INTO briefs (submitted_by, raw_text) VALUES (?, '아직 아무도')", (_uid(conn, "member1"),)).lastrowid
    open_task = conn.execute("INSERT INTO tasks (brief_id, role_name) VALUES (?, '번역')", (w["brief"],)).lastrowid
    conn.commit()
    _login(c, "member1")
    assert c.get("/api/assign-queue").status_code == 403
    _login(c, "manager1")
    got = {(q["brief_id"], q["task_id"]) for q in c.get("/api/assign-queue").json()}
    assert (empty, None) in got and (w["brief"], open_task) in got
    assert (w["brief"], w["task"]) not in got  # 이미 맡은 사람이 있다
