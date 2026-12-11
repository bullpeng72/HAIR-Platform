"""협업 워크스페이스 권한 정리(2026-12-06, 사용자 요청 "메모·대화·결과물 작성·AI 에이전트 실행·여러 에이전트·파이프라인
실행 각각의 동작·노출·입력 권한 점검" → 권장안대로).

- 업무 요청을 낸 사람: 자기 요청의 할 일을 **읽기만** 한다(요청 내용·진행·결과물·이력) + 대화 참여. 작성·실행·메모 수정은 못 한다.
- 이 일을 맡은 사람(assignee): 단일 AI 에이전트도 실행한다.
- 화면용 판정(`execution-permission`)이 서버와 같은 기준(`can_write`·`view_only`)을 준다.
"""

from __future__ import annotations

from unittest.mock import patch

import pytest

from hair_platform.auth import Role, create_user
from tests.unit.test_phase17_collab_workspace import _login


@pytest.fixture
def task_setup(client_and_conn):
    client, conn = client_and_conn
    create_user(conn, "assignee2", "pw12345678", Role.MEMBER)
    create_user(conn, "outsider2", "pw12345678", Role.MEMBER)
    uid = {r["username"]: r["id"] for r in conn.execute("SELECT id, username FROM users")}
    agent = conn.execute("INSERT INTO agent_pool (role_name, skill_tags, status) VALUES ('작성자', '[]', 'active')").lastrowid
    bid = conn.execute("INSERT INTO briefs (submitted_by, raw_text) VALUES (?, '분기 보고서를 만들어 주세요')", (uid["member1"],)).lastrowid
    tid = conn.execute("INSERT INTO tasks (brief_id, role_name) VALUES (?, '작성')", (bid,)).lastrowid
    hp = conn.execute("INSERT INTO human_pool (name, role, user_id) VALUES ('담당자', '작성', ?)", (uid["assignee2"],)).lastrowid
    conn.execute("INSERT INTO assignments (task_id, resource_type, resource_id, requested_by, status) "
                 "VALUES (?, 'human', ?, ?, 'confirmed')", (tid, hp, uid["manager1"]))
    conn.execute("INSERT INTO assignments (task_id, resource_type, resource_id, requested_by, status) "
                 "VALUES (?, 'agent', ?, ?, 'confirmed')", (tid, agent, uid["manager1"]))
    did = conn.execute("INSERT INTO deliverables (task_id, author_type, author_id, content, status) "
                       "VALUES (?, 'human', ?, '초안', 'pending_review')", (tid, uid["assignee2"])).lastrowid
    tpl = conn.execute("SELECT id FROM pipeline_templates WHERE is_active = 1 ORDER BY id LIMIT 1").fetchone()[0]
    conn.commit()
    return client, conn, {"task": tid, "brief": bid, "agent": agent, "deliverable": did, "template": tpl}


READS = ["/api/tasks/{t}", "/api/tasks/{t}/deliverables", "/api/tasks/{t}/activity", "/api/tasks/{t}/dependencies",
         "/api/tasks/{t}/pipeline-runs", "/api/tasks/{t}/agent-execution-jobs", "/api/tasks/{t}/crew-runs",
         "/api/tasks/{t}/schedule", "/api/deliverables/{d}", "/api/deliverables/{d}/comments"]


def test_brief_requester_reads_and_runs_pipelines_but_cannot_write(task_setup):
    client, _conn, ids = task_setup
    _login(client, "member1", "memberpass")  # 업무 요청을 낸 사람(이 일을 맡지 않음)
    for path in READS:
        r = client.get(path.format(t=ids["task"], d=ids["deliverable"]))
        assert r.status_code == 200, (path, r.status_code, r.text[:120])
    perm = client.get(f"/api/tasks/{ids['task']}/execution-permission").json()
    assert perm["relationship"] == "brief_requester" and perm["view_only"] is True and perm["can_write"] is False
    assert perm["eligible"] is False and perm["pipeline"] is True and perm["adhoc_crew"] is False
    # 대화는 참여한다
    assert client.post("/api/conversations", json={"title": "", "linked_task_id": ids["task"]}).status_code == 201
    # 작성·실행·메모 수정은 못 한다
    with patch("hair_platform.job_queue.enqueue", return_value=1):
        assert client.patch(f"/api/tasks/{ids['task']}/notes", json={"notes": "x"}).status_code == 403
        assert client.post(f"/api/tasks/{ids['task']}/deliverables", json={"content": "x"}).status_code == 403
        assert client.post(f"/api/tasks/{ids['task']}/execute-agent", json={}).status_code == 403
        assert client.post(f"/api/tasks/{ids['task']}/execute-adhoc-crew",
                           json={"agent_ids": [ids["agent"]], "task_descriptions": ["작성"]}).status_code == 403
        assert client.post(f"/api/deliverables/{ids['deliverable']}/comments", json={"content": "x"}).status_code == 403
        # 파이프라인은 실행한다(2026-12-10, 사용자 결정) — 실행하면 참가자가 되므로 맨 나중에 본다
        assert client.post(f"/api/tasks/{ids['task']}/execute-pipeline",
                           json={"pipeline_template_id": ids["template"]}).status_code == 202


def test_brief_requester_can_open_workspace_from_request_list(task_setup):
    client, _conn, ids = task_setup
    _login(client, "member1", "memberpass")
    rows = client.get(f"/api/briefs/{ids['brief']}/tasks").json()
    assert [r["can_open_workspace"] for r in rows if r["id"] == ids["task"]] == [True]


def test_outsider_still_has_no_access(task_setup):
    client, _conn, ids = task_setup
    _login(client, "outsider2", "pw12345678")
    for path in READS:
        assert client.get(path.format(t=ids["task"], d=ids["deliverable"])).status_code == 403, path
    assert client.post("/api/conversations", json={"title": "", "linked_task_id": ids["task"]}).status_code == 403


def test_assignee_runs_single_agent_and_writes(task_setup):
    client, _conn, ids = task_setup
    _login(client, "assignee2", "pw12345678")
    perm = client.get(f"/api/tasks/{ids['task']}/execution-permission").json()
    assert perm["eligible"] is True and perm["can_write"] is True and perm["view_only"] is False
    with patch("hair_platform.job_queue.enqueue", return_value=1):
        assert client.post(f"/api/tasks/{ids['task']}/execute-agent", json={}).status_code == 202


def test_supervisor_flags_for_screen(task_setup):
    """admin·manager는 작성 대상이 아니다(대리 작성 금지) — 화면이 결과물 작성 칸 대신 안내를 보이게."""
    client, _conn, ids = task_setup
    _login(client, "admin1", "adminpass")  # 이 할 일에 배정·요청이 없는 감독자
    perm = client.get(f"/api/tasks/{ids['task']}/execution-permission").json()
    assert perm["can_write"] is False and perm["view_only"] is False and perm["eligible"] is True
    assert client.post(f"/api/tasks/{ids['task']}/deliverables", json={"content": "x"}).status_code == 403
