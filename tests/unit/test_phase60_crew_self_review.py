"""Phase 60 — Crew 빌더 Agent 자기검토(self_review, 사용자 요청,
2026-11-04, "업무 배정, 파이프라인, crew 팀 구성 등을 이용해 로드러너
수준의 게임... 개선 계획을 수립해줘" → "2번(Agent 자가비평)...
설계 들어가줘").

실시간 데모(park_member 계정, 로드러너 게임 웹 구현)에서 Crew 재시도를
거듭할 때마다 새 기능(중력/사다리)을 추가하면서 이전에 되던 기능(금
수집/점수)이 조용히 퇴행하는 "두더지 잡기" 문제를 3라운드 수동 피드백
으로 직접 겪었다 — `self_review=True`면 각 worker의 초안 뒤에 같은
Agent의 검토 Task를 추가해, Agent 스스로 원 요구사항과 대조해 고치되
기존에 되던 기능은 보존하도록 유도한다.

**비용/네트워크 발생 방지**: `test_phase24_team_crew_bridge.py`와 같은
`patch("crewai.Crew.kickoff", new=...)` 패턴(진짜 LLM 호출 없음)."""

from __future__ import annotations


from tests.unit.team_engine_fake import fake_engine


def _login(client, username, password):
    resp = client.post("/login", json={"username": username, "password": password})
    assert resp.status_code == 200, resp.text
    return resp


def _make_active_agent(conn, role_name):
    cur = conn.execute(
        "INSERT INTO agent_pool (role_name, skill_tags, status) VALUES (?, '[]', 'active')",
        (role_name,),
    )
    conn.commit()
    return cur.lastrowid


def _make_task(client, role_name="로드러너 게임 웹 구현"):
    resp = client.post("/api/briefs", json={"raw_text": role_name})
    brief_id = resp.json()["id"]
    resp = client.post(
        f"/api/briefs/{brief_id}/tasks",
        json={"tasks": [{"role_name": role_name, "required_skills": []}]},
    )
    return resp.json()["tasks"][0]["id"]


def _make_member_task_participant(conn, task_id, user_id, agent_id):
    """`task_participant_relationship()`의 "requester"(Agent 배정 요청자)
    경로로 참가자 자격을 준다 — member가 API를 통해 직접 Agent 배정을
    요청할 순 없지만(본인 human_pool만 가능), 여기선 그 RBAC와 무관한
    "이미 확정된 배정이 있는 상태"를 테스트 셋업으로 직접 만든다."""
    conn.execute(
        "INSERT INTO assignments (task_id, resource_type, resource_id, requested_by, status) "
        "VALUES (?, 'agent', ?, ?, 'confirmed')",
        (task_id, agent_id, user_id),
    )
    conn.commit()


# ---------- run_crew() — Task 생성/체이닝 단위 테스트 ----------


# ---------- API 엔드포인트 ----------


def test_execute_adhoc_crew_endpoint_accepts_self_review_from_member(client_and_conn):
    client, conn = client_and_conn
    member_id = conn.execute(
        "SELECT id FROM users WHERE username='member1'"
    ).fetchone()["id"]
    _login(client, "admin1", "adminpass")
    task_id = _make_task(client)
    agent_id = _make_active_agent(conn, "백엔드 개발자")
    _make_member_task_participant(conn, task_id, member_id, agent_id)

    _login(client, "member1", "memberpass")
    resp = client.post(
        f"/api/tasks/{task_id}/execute-adhoc-crew",
        json={
            "agent_ids": [agent_id],
            "task_descriptions": ["작업을 하세요"],
            "process": "sequential",
            "self_review": True,
        },
    )
    assert resp.status_code == 202, resp.text


def test_execute_adhoc_crew_endpoint_rejects_self_review_with_hierarchical_process(
    client_and_conn,
):
    client, conn = client_and_conn
    _login(client, "manager1", "managerpass")
    task_id = _make_task(client)
    agent_id = _make_active_agent(conn, "백엔드 개발자")
    resp = client.post(
        f"/api/tasks/{task_id}/execute-adhoc-crew",
        json={
            "agent_ids": [agent_id],
            "task_descriptions": ["작업을 하세요"],
            "process": "hierarchical",
            "manager_agent_id": agent_id,
            "self_review": True,
        },
    )
    assert resp.status_code == 400


# ---------- hierarchical_with_manager — job 생성 버그 수정(사용자
# 요청, 2026-11-04, "지금 바로 고쳐줘" — 파이프라인 "구현" 단계 합성
# 로직 수정 작업 중 라이브 스모크 테스트로 재현한 별개 버그) ----------


def test_start_adhoc_crew_execution_creates_job_for_manager_not_workers(
    client_and_conn,
):
    """`manager_agent_id`가 있으면 결과물을 내는 주체가 매니저 1명뿐
    이므로(`crew_runtime.run_crew()`의 hierarchical_with_manager 분기),
    job도 매니저 앞으로 1개만 생겨야 한다 — 고치기 전엔 반대로 코워커
    들에게만 job이 생겨 결과물이 하나도 안 만들어졌다."""
    client, conn = client_and_conn
    _login(client, "admin1", "adminpass")
    admin_id = conn.execute(
        "SELECT id FROM users WHERE username='admin1'"
    ).fetchone()["id"]
    task_id = _make_task(client)
    manager = _make_active_agent(conn, "개발 계획 수립가")
    worker1 = _make_active_agent(conn, "백엔드 개발자")
    worker2 = _make_active_agent(conn, "프론트엔드 개발자")

    from hair_platform import deliverable_execution

    job = deliverable_execution.start_adhoc_crew_execution(
        conn,
        task_id,
        admin_id,
        [manager, worker1, worker2],
        manager_agent_id=manager,
        allow_supervisor_override=True,
    )
    assert job["job_by_agent_id"] == {manager: job["job_by_agent_id"][manager]}
    assert worker1 not in job["job_by_agent_id"]
    assert worker2 not in job["job_by_agent_id"]


def test_run_adhoc_crew_job_hierarchical_with_manager_creates_exactly_one_deliverable(
    client_and_conn,
):
    """종단 테스트 — 수정 전엔 이 조합(hierarchical + manager_agent_id)
    에서 결과물이 0건 생겼다(라이브로 재현). 수정 후엔 매니저의
    (합성된) 결과물이 정확히 1건 생겨야 한다."""
    client, conn = client_and_conn
    _login(client, "admin1", "adminpass")
    admin_id = conn.execute(
        "SELECT id FROM users WHERE username='admin1'"
    ).fetchone()["id"]
    task_id = _make_task(client)
    manager = _make_active_agent(conn, "개발 계획 수립가")
    worker1 = _make_active_agent(conn, "백엔드 개발자")

    from hair_platform import deliverable_execution

    job = deliverable_execution.start_adhoc_crew_execution(
        conn,
        task_id,
        admin_id,
        [manager, worker1],
        manager_agent_id=manager,
        allow_supervisor_override=True,
    )

    # 계획 분담(2026-12-02, #14 E2): 리드 계획 → 팀원 수행 → 리드 병합. 결과물은 병합본 하나.
    with fake_engine(['[{"role": "백엔드 개발자", "task": "API 구현"}]', "백엔드 결과", "매니저가 통합한 최종 산출물"]):
        deliverable_execution.run_adhoc_crew_job(
            conn,
            job["job_by_agent_id"],
            task_id,
            admin_id,
            [manager, worker1],
            ["위임하세요", "작업하세요"],
            "hierarchical",
            None,
            None,
            manager,
        )

    rows = conn.execute(
        "SELECT author_id, content FROM deliverables WHERE task_id = ?", (task_id,)
    ).fetchall()
    assert len(rows) == 1
    assert rows[0]["author_id"] == manager
    assert rows[0]["content"] == "매니저가 통합한 최종 산출물"


# ---------- run_adhoc_crew_job() 종단 테스트 ----------


def test_run_adhoc_crew_job_creates_only_one_deliverable_per_agent_when_self_review(
    client_and_conn,
):
    client, conn = client_and_conn
    _login(client, "admin1", "adminpass")
    admin_id = conn.execute(
        "SELECT id FROM users WHERE username='admin1'"
    ).fetchone()["id"]
    task_id = _make_task(client)
    agent1 = _make_active_agent(conn, "백엔드 개발자")
    agent2 = _make_active_agent(conn, "프론트엔드 개발자")

    from hair_platform import crew_history, deliverable_execution

    job = deliverable_execution.start_adhoc_crew_execution(
        conn, task_id, admin_id, [agent1, agent2], allow_supervisor_override=True
    )

    # 직접 호출 엔진(2026-12-02, #14 E2): 참여자마다 초안 호출 → 자기 검토 호출, 차례대로.
    with fake_engine(["agent1-draft", "agent1-review", "agent2-draft", "agent2-review"]):
        deliverable_execution.run_adhoc_crew_job(
            conn,
            job["job_by_agent_id"],
            task_id,
            admin_id,
            [agent1, agent2],
            ["작업1", "작업2"],
            "sequential",
            None,
            None,
            None,
            self_review=True,
        )

    rows = conn.execute(
        "SELECT author_id, content FROM deliverables WHERE task_id = ? ORDER BY author_id",
        (task_id,),
    ).fetchall()
    assert len(rows) == 2  # 초안 아닌 최종본만, agent당 1개
    by_agent = {r["author_id"]: r["content"] for r in rows}
    assert by_agent[agent1] == "agent1-review"
    assert by_agent[agent2] == "agent2-review"

    # 초안은 결재 큐(deliverables)엔 안 올라가지만 실행 이력 자체에는
    # 여전히 남아있어야 한다(투명성 유지) — `crew_history.complete_run()`
    # 이 `result` 전체(초안 포함)를 저장한다. `on_task_complete`로
    # 실시간 집계되는 `progress` 로그는 CrewAI의 실제 task_callback
    # 메커니즘이 호출해야 쌓이는데, 이 테스트는 `Crew.kickoff` 자체를
    # 완전히 모킹해(진짜 LLM 호출 없음) 그 내부 콜백 루프가 안 도므로
    # 여기서는 검증 대상이 아니다 — `agent_outputs`(저장된 최종 result)
    # 쪽으로 투명성을 확인한다.
    run = crew_history.list_runs_for_task(conn, task_id)[0]
    full = crew_history.get_run(conn, run["id"])
    assert full is not None  # 방금 목록에서 찾은 실행이라 단건 조회도 있어야 한다
    stages = [a["stage"] for a in full["agents"]]
    assert stages == ["draft", "final", "draft", "final"]
