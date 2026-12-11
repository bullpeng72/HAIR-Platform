"""Phase 52 — "자율 개발 크루"를 파이프라인 기반 실행으로 재구성(사용자
요청, 2026-10-28, "팀 관리의 '#3 자율 개발 크루'의 경우 파이프라인을
참조해 실제 개발 품질을 보장하며 수행될 수 있도록 재구성해줘").

**배경**: "@자율 개발 크루"로 만든 Breakout 게임이 "Gate 1/5 통과"에도
동작하지 않는 코드였다 — 원인은 (1) 전 멤버가 약한 로컬 모델, (2) Gate가
코드 실행 검증 없는 휴리스틱, (3) 위임 결과 병합이 매니저 LLM 혼자만의
자유 서술. 이미 있던 "소프트웨어 개발 파이프라인"(코드 검증/QA/품질
관리 전용 단계 + Gate 기준 자동 재시도/승인 에스컬레이션 엔진)에 이
팀을 연결해(`teams.pipeline_template_id`), `@자율 개발 크루` 멘션이
단발 실행 대신 그 엔진을 타게 한다.

**비용/네트워크 발생 방지**(test_phase48/test_phase31과 같은 원칙):
`crew_runtime.run_crew` 그 자체만 patch한다.
"""

from __future__ import annotations

from unittest.mock import patch

from hair_platform import reference_pipeline_seeds


def _login(client, username="admin1", password="adminpass"):
    resp = client.post("/login", json={"username": username, "password": password})
    assert resp.status_code == 200, resp.text
    return resp


def _good_run_crew(gate_scores=None, tcr=90.0):
    """`pipeline_runtime._execute_stage_attempt()`가 쓰는 호출 모양에
    맞춘 side_effect — test_phase48의 `_good_run_crew()`와 동일 패턴."""
    gate_scores = gate_scores or {
        "A": {"score": 0.9, "passed": True},
        "B": {"not_measured": True},
    }

    def _fn(
        conn,
        agent_ids,
        task_descriptions,
        actor_id,
        process="sequential",
        provider=None,
        model=None,
        manager_agent_id=None,
        expected_outputs=None,
        self_review=False,
        memory=True,
        **_kwargs,
    ):
        return {
            "final_output": "단계 산출물\n\n## 판정\n승인 — 기준 충족",
            "agents": [
                {
                    "agent_id": aid,
                    "role_name": "role",
                    "name": None,
                    "output": f"output-{aid}\n\n## 판정\n승인 — 기준 충족",
                }
                for aid in agent_ids
            ],
            "gate_scores": gate_scores,
            "tcr": tcr,
            # 로드맵 "구현 단계 위임 확인"(2026-11-06) — parallel_delegated
            # 모드(매니저 지정)에서는 실제 위임이 있었던 것처럼 흉내내야
            # delegation_check 가드가 "구현" 단계를 늘 실패시키지 않는다.
            "delegations": (
                [{"tool": "Delegate work to coworker", "to_agent_role": "role"}]
                if manager_agent_id is not None
                else []
            ),
            "resolved_provider": "anthropic",
            "resolved_model": "claude-sonnet-5",
        }

    return _fn


def _dev_crew_team_id(conn):
    """2026-11-02 — 사용자 요청("기존 대화, 업무 요청, 팀 관리 내용을
    모두 초기화해줘" — "자율 개발 크루"도 포함)으로 `reference_
    pipeline_seeds.seed()`가 이 팀을 더는 자동 생성하지 않는다. 이
    파일의 테스트들은 "파이프라인에 연결된 팀"의 동작을 확인하는 게
    목적이라, 없으면 옛 시드와 같은 모양으로 직접 만든다."""
    row = conn.execute(
        "SELECT id FROM teams WHERE name = ?",
        (reference_pipeline_seeds.DEV_CREW_TEAM_NAME,),
    ).fetchone()
    if row is not None:
        return row["id"]

    template = conn.execute(
        "SELECT id FROM pipeline_templates WHERE name = ?",
        (reference_pipeline_seeds.DEV_PIPELINE_NAME,),
    ).fetchone()
    assert template is not None
    cur = conn.execute(
        "INSERT INTO teams (name, description, is_active, status, pipeline_template_id) "
        "VALUES (?, ?, 1, 'active', ?)",
        (
            reference_pipeline_seeds.DEV_CREW_TEAM_NAME,
            reference_pipeline_seeds.DEV_CREW_TEAM_DESCRIPTION,
            template["id"],
        ),
    )
    team_id = cur.lastrowid
    for role_name, role_label in reference_pipeline_seeds.DEV_CREW_TEAM_MEMBER_SPECS:
        agent_row = conn.execute(
            "SELECT id FROM agent_pool WHERE role_name = ?", (role_name,)
        ).fetchone()
        if agent_row is None:
            continue
        conn.execute(
            "INSERT OR IGNORE INTO team_members "
            "(team_id, member_type, member_id, role_label) "
            "VALUES (?, 'agent', ?, ?)",
            (team_id, agent_row["id"], role_label),
        )
    conn.commit()
    return team_id


def test_gc_dev_crew_mention_without_linked_task_creates_synthetic_task_and_pauses_for_approval(
    client_and_conn,
):
    client, conn = client_and_conn
    team_id = _dev_crew_team_id(conn)
    tasks_before = conn.execute("SELECT COUNT(*) AS c FROM tasks").fetchone()["c"]

    _login(client, "member1", "memberpass")
    conv_id = client.post("/api/conversations", json={"title": "게임 개발 방"}).json()[
        "id"
    ]
    resp = client.post(
        f"/api/conversations/{conv_id}/participants",
        json={"participant_type": "team", "participant_id": team_id},
    )
    assert resp.status_code == 201, resp.text

    # 사용자 보고(2026-10-29, "브레이크 아웃 게임 생성 대화에서...
    # 생성된 코드가 제시안된 원인") 재현/수정 확인 — 1단계 프롬프트가
    # 팀 이름("자율 개발 크루")이 아니라 실제 대화 내용을 받아야 한다.
    # `crew_runtime.run_crew`에 실제로 넘어가는 task_description을
    # 추적해 확인한다.
    captured_descriptions = []

    def _tracking_run_crew(
        conn,
        agent_ids,
        task_descriptions,
        actor_id,
        process="sequential",
        provider=None,
        model=None,
        manager_agent_id=None,
        expected_outputs=None,
        self_review=False,
        memory=True,
        **_kwargs,
    ):
        captured_descriptions.append(task_descriptions[0])
        return _good_run_crew()(
            conn,
            agent_ids,
            task_descriptions,
            actor_id,
            process,
            provider,
            model,
            manager_agent_id,
            expected_outputs,
            self_review,
        )

    with patch("hair_platform.team_runtime.run", side_effect=_tracking_run_crew):
        resp = client.post(
            f"/api/conversations/{conv_id}/messages",
            json={"content": "@자율 개발 크루 벽돌깨기 게임을 만들어줘"},
        )
        assert resp.status_code == 201, resp.text

    assert captured_descriptions
    assert "벽돌깨기 게임을 만들어줘" in captured_descriptions[0]

    # 새 task가 하나 생겼어야 한다(synthetic) — Task Board 구분을 위해
    # notes에 대화 출처가 남는다. role_name은 더 이상 팀 이름이 아니라
    # 대화 제목이어야 한다(팀 이름이 그대로 1단계 프롬프트에 박혀
    # 실제 요청이 안 들어가던 버그 수정).
    tasks_after = conn.execute("SELECT COUNT(*) AS c FROM tasks").fetchone()["c"]
    assert tasks_after == tasks_before + 1
    new_task = conn.execute("SELECT * FROM tasks ORDER BY id DESC LIMIT 1").fetchone()
    assert "대화" in new_task["notes"]
    assert "자율 개발 크루" in new_task["notes"]
    assert new_task["role_name"] == "게임 개발 방"

    # 대화 전사록이 "사람이 작성한 deliverable"로 심어져 있어야
    # `_stage_initial_input()`의 기존 폴백이 집어간다.
    seed_deliverable = conn.execute(
        "SELECT * FROM deliverables WHERE task_id = ? AND author_type = 'human' "
        "ORDER BY id DESC LIMIT 1",
        (new_task["id"],),
    ).fetchone()
    assert seed_deliverable is not None
    assert "벽돌깨기 게임을 만들어줘" in seed_deliverable["content"]

    run = conn.execute(
        "SELECT * FROM pipeline_runs WHERE task_id = ?", (new_task["id"],)
    ).fetchone()
    assert run is not None
    assert run["source_conversation_id"] == conv_id
    # 1단계("요구분석/계획 확정")는 설계상 항상 사람 승인 대기.
    assert run["status"] == "paused_for_approval"

    # 멘션 Job은 승인 대기 상태에서도 바로 마감돼야 한다(무기한 폴링
    # 방지) — 폴링 엔드포인트로 확인.
    jobs = client.get(f"/api/conversations/{conv_id}/jobs").json()
    assert jobs and all(j["status"] == "succeeded" for j in jobs)

    messages = client.get(f"/api/conversations/{conv_id}/messages").json()
    agent_messages = [m for m in messages if m["author_type"] == "agent"]
    assert len(agent_messages) == 1
    assert "승인" in agent_messages[0]["content"]


def test_gc_dev_crew_mention_with_linked_task_reuses_it(client_and_conn):
    client, conn = client_and_conn
    team_id = _dev_crew_team_id(conn)

    _login(client, "member1", "memberpass")
    brief_id = client.post("/api/briefs", json={"raw_text": "벽돌깨기"}).json()["id"]
    _login(client, "manager1", "managerpass")
    resp = client.post(
        f"/api/briefs/{brief_id}/tasks",
        json={"tasks": [{"role_name": "자율 개발 크루", "required_skills": []}]},
    )
    assert resp.status_code == 201, resp.text
    linked_task_id = resp.json()["tasks"][0]["id"]
    tasks_before = conn.execute("SELECT COUNT(*) AS c FROM tasks").fetchone()["c"]

    # `POST /api/conversations`의 `linked_task_id`는 호출자가 그 Task의
    # confirmed 배정 참가자여야 한다(`task_participant_relationship()`)
    # — 이 테스트의 관심사는 그 권한 체크가 아니라 "linked_task_id가
    # 있으면 synthetic task를 또 만들지 않는지"이므로, 그 전제 조건
    # 설정은 직접 INSERT로 간단히 둔다(다른 테스트 파일들도 이 패턴을
    # 쓴다 — 예: test_phase48의 `_make_task()`).
    member1_id = conn.execute(
        "SELECT id FROM users WHERE username = 'member1'"
    ).fetchone()["id"]
    conv_cur = conn.execute(
        "INSERT INTO conversations (created_by, title, linked_task_id) VALUES (?, ?, ?)",
        (member1_id, "업무 전용 방", linked_task_id),
    )
    conv_id = conv_cur.lastrowid
    conn.execute(
        "INSERT INTO conversation_participants (conversation_id, participant_type, "
        "participant_id, invited_by) VALUES (?, 'human', ?, ?)",
        (conv_id, member1_id, member1_id),
    )
    conn.commit()

    _login(client, "member1", "memberpass")
    resp = client.post(
        f"/api/conversations/{conv_id}/participants",
        json={"participant_type": "team", "participant_id": team_id},
    )
    assert resp.status_code == 201, resp.text

    with patch("hair_platform.team_runtime.run", side_effect=_good_run_crew()):
        resp = client.post(
            f"/api/conversations/{conv_id}/messages",
            json={"content": "@자율 개발 크루 진행해줘"},
        )
        assert resp.status_code == 201, resp.text

    # linked_task_id가 있으므로 synthetic task를 새로 만들지 않아야 한다.
    tasks_after = conn.execute("SELECT COUNT(*) AS c FROM tasks").fetchone()["c"]
    assert tasks_after == tasks_before

    run = conn.execute(
        "SELECT * FROM pipeline_runs WHERE task_id = ?", (linked_task_id,)
    ).fetchone()
    assert run is not None
    assert run["source_conversation_id"] == conv_id


def test_gc_dev_crew_approval_resume_posts_followup_message_to_conversation(
    client_and_conn,
):
    """1단계 승인 → 나머지 단계(2~7단계, 전부 승인 불필요)가 자동으로
    이어서 진행되고, 그 결과가 같은 대화에 단계별로 매번 진행
    메시지로 올라오는지 확인한다(`app.py`의 `decide_approval()` →
    `conversation_jobs.run_pipeline_stage_job_and_notify()` 경로).

    사용자 보고(2026-10-28, "결재 승인 되었으나, 대화창의 경우 이후
    진행 확인되지 않음") 수정 확인 — 예전엔 전체가 다 끝난 뒤 메시지
    하나만 올라와서, 승인 불필요 단계가 연달아 넘어가는 긴 시간 동안
    대화창에 아무 신호가 없었다. 이제 `pipeline_runtime.run_pipeline_
    stage_job()`의 `on_stage_resolved` 콜백으로 단계가 resolve될
    때마다(이 테스트는 전부 통과하는 mock이라 2~7단계가 한 번의
    승인으로 전부 자동 완주한다) 매번 메시지가 올라와야 한다."""
    client, conn = client_and_conn
    team_id = _dev_crew_team_id(conn)

    _login(client, "member1", "memberpass")
    conv_id = client.post("/api/conversations", json={"title": "승인 흐름 방"}).json()[
        "id"
    ]
    client.post(
        f"/api/conversations/{conv_id}/participants",
        json={"participant_type": "team", "participant_id": team_id},
    )
    with patch("hair_platform.team_runtime.run", side_effect=_good_run_crew()):
        client.post(
            f"/api/conversations/{conv_id}/messages",
            json={"content": "@자율 개발 크루 진행해줘"},
        )

    messages_before = client.get(f"/api/conversations/{conv_id}/messages").json()
    assert len([m for m in messages_before if m["author_type"] == "agent"]) == 1

    # admin1이 결재자로 승인한다(요청자는 member1이라 self-approval
    # 제약에 안 걸림).
    _login(client, "admin1", "adminpass")
    approval = conn.execute(
        "SELECT id FROM approvals WHERE subject_type = 'pipeline_run_stage' "
        "ORDER BY id DESC LIMIT 1"
    ).fetchone()
    assert approval is not None

    # 2026-11-21 A안 — "코드 검증" 단계는 요구사항 추적성까지 통과해야 넘어간다. 추적성은
    # 실제 LLM 판정이라(이 테스트는 crew만 mock) 통과로 고정한다.
    full_coverage = {
        "score": 1.0, "status": "pass", "not_measured": False, "passed": True,
        "total_requirements": 3, "covered": 3, "missing": [],
    }
    # 2026-11-22 C안 — "구현" 단계는 실행 가능성 Gate를 통과해야 한다. 이 테스트의 crew mock
    # 산출물은 진짜 앱이 아니라(대화 진행 메시지 흐름만 본다) 통과로 고정한다.
    runnable = {"score": 1.0, "status": "pass", "not_measured": False, "passed": True, "reasons": []}
    with patch("hair_platform.team_runtime.run", side_effect=_good_run_crew()), patch(
        "hair_platform.requirements_traceability_llm.assess_traceability",
        return_value=full_coverage,
    ), patch(
        "hair_platform.agent_evaluation.compute_deliverable_runnable", return_value=runnable
    ):
        resp = client.post(
            f"/api/approvals/{approval['id']}/decide", json={"approve": True}
        )
        assert resp.status_code == 200, resp.text

    _login(client, "member1", "memberpass")
    messages_after = client.get(f"/api/conversations/{conv_id}/messages").json()
    agent_messages_after = [m for m in messages_after if m["author_type"] == "agent"]
    # 1단계 승인 전 1건(요구분석/계획 확정 통과 + 승인 대기) +
    # 2~7단계가 각각 resolve될 때마다 1건씩(전부 자동 통과하는 mock
    # 이라 승인 한 번으로 끝까지 완주) — 최소 2건(진짜로 더 올라옴)
    # 이상이어야 "끝날 때 한 번만"이 아니라 "단계마다"임을 증명한다.
    assert len(agent_messages_after) > 2
    assert "완료" in agent_messages_after[-1]["content"]
    # 사용자 요청(2026-10-28, "승인자가 누구인지 표시되도록 개선") —
    # 1단계를 승인한 admin1의 이름이 진행 메시지에 나와야 한다.
    assert "결재: admin1" in agent_messages_after[-1]["content"]


def test_gc_team_without_pipeline_link_still_uses_legacy_single_shot_crew(
    client_and_conn,
):
    """파이프라인에 연결 안 된(`pipeline_template_id IS NULL`) 일반
    팀은 기존처럼 `crew_runtime.run_crew()`를 한 번만 호출해 워커별
    메시지를 바로 올려야 한다 — 이번 재구성이 다른 팀에 영향을 주지
    않는지 확인하는 회귀 테스트."""
    client, conn = client_and_conn
    _login(client, "admin1", "adminpass")
    cur = conn.execute(
        "INSERT INTO agent_pool (role_name, skill_tags, status) VALUES (?, '[]', 'active')",
        ("일반워커",),
    )
    agent_id = cur.lastrowid
    cur = conn.execute("INSERT INTO teams (name) VALUES ('일반팀')")
    team_id = cur.lastrowid
    conn.execute(
        "INSERT INTO team_members (team_id, member_type, member_id) VALUES (?, 'agent', ?)",
        (team_id, agent_id),
    )
    conn.commit()
    assert (
        conn.execute(
            "SELECT pipeline_template_id FROM teams WHERE id = ?", (team_id,)
        ).fetchone()["pipeline_template_id"]
        is None
    )

    _login(client, "member1", "memberpass")
    conv_id = client.post("/api/conversations", json={"title": "일반 방"}).json()["id"]
    client.post(
        f"/api/conversations/{conv_id}/participants",
        json={"participant_type": "team", "participant_id": team_id},
    )
    crew_result = {
        "agents": [{"agent_id": agent_id, "role_name": "일반워커", "output": "답변"}],
        "token_usage": {},
        "delegation_count": 0,
    }
    with patch(
        "hair_platform.team_runtime.run", return_value=crew_result
    ) as mock_crew:
        resp = client.post(
            f"/api/conversations/{conv_id}/messages",
            json={"content": "@일반팀 검토해줘"},
        )
        assert resp.status_code == 201, resp.text
        mock_crew.assert_called_once()

    assert (
        conn.execute(
            "SELECT COUNT(*) AS c FROM pipeline_runs WHERE source_conversation_id = ?",
            (conv_id,),
        ).fetchone()["c"]
        == 0
    )
    messages = client.get(f"/api/conversations/{conv_id}/messages").json()
    agent_messages = [m for m in messages if m["author_type"] == "agent"]
    assert len(agent_messages) == 1
    assert agent_messages[0]["content"] == "답변"


# ---------- 사용자 요청(2026-11-10, "대화... 등에서 생성한 최종결과물
# (필요시 지정한 결과물)이 갤러리에 가도록") ----------


def test_gc_second_team_mention_reuses_same_synthetic_task(client_and_conn):
    """실측으로 발견한 버그 수정 — 이전엔 `conversations.linked_task_id`
    를 갱신하지 않아, 같은 대화에서 파이프라인 연결 팀을 두 번째
    멘션하면 Task/Brief가 매번 새로 생겨 결과물이 흩어졌다."""
    client, conn = client_and_conn
    team_id = _dev_crew_team_id(conn)
    tasks_before = conn.execute("SELECT COUNT(*) AS c FROM tasks").fetchone()["c"]

    _login(client, "member1", "memberpass")
    conv_id = client.post("/api/conversations", json={"title": "재사용 확인방"}).json()[
        "id"
    ]
    client.post(
        f"/api/conversations/{conv_id}/participants",
        json={"participant_type": "team", "participant_id": team_id},
    )

    with patch("hair_platform.team_runtime.run", side_effect=_good_run_crew()):
        resp = client.post(
            f"/api/conversations/{conv_id}/messages",
            json={"content": "@자율 개발 크루 1차 요청"},
        )
        assert resp.status_code == 201, resp.text

    tasks_after_first = conn.execute("SELECT COUNT(*) AS c FROM tasks").fetchone()["c"]
    assert tasks_after_first == tasks_before + 1
    conv = conn.execute(
        "SELECT linked_task_id FROM conversations WHERE id = ?", (conv_id,)
    ).fetchone()
    assert conv["linked_task_id"] is not None
    first_task_id = conv["linked_task_id"]

    with patch("hair_platform.team_runtime.run", side_effect=_good_run_crew()):
        resp = client.post(
            f"/api/conversations/{conv_id}/messages",
            json={"content": "@자율 개발 크루 2차 요청"},
        )
        assert resp.status_code == 201, resp.text

    # 두 번째 멘션도 같은 task를 재사용해야 한다 — 새 task가 또 생기면
    # 안 됨(이게 이번에 고친 버그의 핵심). 다만 `pipeline_runtime.
    # start_pipeline_run()`은 같은 task에 이미 진행 중(paused_for_
    # approval 포함)인 실행이 있으면 새로 시작하지 않는 기존 가드가
    # 있어(LookupError), 1차 실행이 아직 승인 대기 중이라 2차 실행
    # 자체는 시작되지 않는다 — 그래도 Task/Brief가 재사용됐다는
    # 사실(이번 수정의 목적)은 그대로 성립한다.
    tasks_after_second = conn.execute("SELECT COUNT(*) AS c FROM tasks").fetchone()[
        "c"
    ]
    assert tasks_after_second == tasks_after_first
    run_count = conn.execute(
        "SELECT COUNT(*) AS c FROM pipeline_runs WHERE task_id = ?", (first_task_id,)
    ).fetchone()["c"]
    assert run_count == 1
    jobs = client.get(f"/api/conversations/{conv_id}/jobs").json()
    failed_jobs = [j for j in jobs if j["status"] == "failed"]
    assert any("pipeline_already_running_for_task" in (j["error"] or "") for j in failed_jobs)


def test_gc_member_sees_own_conversation_triggered_deliverable_in_gallery(
    client_and_conn,
):
    """실측으로 발견한 갭 수정 — synthetic task엔 confirmed 배정이
    전혀 안 걸려서, 본인이 대화로 직접 만든 결과물인데도 본인 갤러리
    에서는 안 보이던 문제(admin/manager만 보임)."""
    client, conn = client_and_conn
    team_id = _dev_crew_team_id(conn)

    _login(client, "member1", "memberpass")
    conv_id = client.post(
        "/api/conversations", json={"title": "갤러리 가시성 확인방"}
    ).json()["id"]
    client.post(
        f"/api/conversations/{conv_id}/participants",
        json={"participant_type": "team", "participant_id": team_id},
    )

    with patch("hair_platform.team_runtime.run", side_effect=_good_run_crew()):
        resp = client.post(
            f"/api/conversations/{conv_id}/messages",
            json={"content": "@자율 개발 크루 갤러리 확인용"},
        )
        assert resp.status_code == 201, resp.text

    conv = conn.execute(
        "SELECT linked_task_id FROM conversations WHERE id = ?", (conv_id,)
    ).fetchone()
    task_id = conv["linked_task_id"]
    seed_deliverable = conn.execute(
        "SELECT id FROM deliverables WHERE task_id = ? AND author_type = 'human' "
        "ORDER BY id DESC LIMIT 1",
        (task_id,),
    ).fetchone()
    assert seed_deliverable is not None

    # 2026-12-10부터 실행하면 배정도 확정된다 — 배정을 취소한 뒤에도 보여야 하므로 그 상태로 만든다.
    conn.execute("UPDATE assignments SET status = 'cancelled' WHERE task_id = ?", (task_id,))
    conn.commit()
    # 이 task엔 confirmed 배정이 없음을 먼저 확인(회귀 가드 — 전제 자체가
    # 깨지면 이 테스트의 의미가 없어진다).
    assert (
        conn.execute(
            "SELECT COUNT(*) AS c FROM assignments WHERE task_id = ? "
            "AND status = 'confirmed'",
            (task_id,),
        ).fetchone()["c"]
        == 0
    )

    gallery = client.get("/api/deliverables").json()["items"]
    assert any(d["id"] == seed_deliverable["id"] for d in gallery)


def test_gc_save_message_as_deliverable_creates_approved_entry(client_and_conn):
    client, conn = client_and_conn
    _login(client, "member1", "memberpass")
    conv_id = client.post(
        "/api/conversations", json={"title": "메시지 저장 확인방"}
    ).json()["id"]
    msg = client.post(
        f"/api/conversations/{conv_id}/messages",
        json={"content": "이건 남겨둘 만한 메모입니다"},
    ).json()
    message_id = msg["id"]

    resp = client.post(
        f"/api/conversations/{conv_id}/messages/{message_id}/save-as-deliverable"
    )
    assert resp.status_code == 201, resp.text
    deliverable_id = resp.json()["deliverable_id"]

    row = conn.execute(
        "SELECT * FROM deliverables WHERE id = ?", (deliverable_id,)
    ).fetchone()
    assert row["author_type"] == "human"
    assert row["content"] == "이건 남겨둘 만한 메모입니다"
    assert row["status"] == "approved"

    # 저장한 본인의 갤러리에도 바로 떠야 한다.
    gallery = client.get("/api/deliverables").json()["items"]
    assert any(d["id"] == deliverable_id for d in gallery)


def test_gc_save_message_as_deliverable_detects_full_html_document(client_and_conn):
    """사용자 보고(2026-11-16, "갤러리 미리보기에서 HTML 소스로 보임,
    새탭에서 보기에서도 소스로 보임") — 대화 메시지가 완전한 HTML
    문서(펜스로 감싸져 있어도)일 때, 갤러리로 보내면 content_type이
    항상 'text'로 고정돼 펜스가 그대로 노출되던 버그의 회귀 가드."""
    client, conn = client_and_conn
    _login(client, "member1", "memberpass")
    conv_id = client.post(
        "/api/conversations", json={"title": "HTML 메시지 저장방"}
    ).json()["id"]
    html_content = (
        "```html\n<!DOCTYPE html>\n<html lang=\"ko\"><head><title>t</title></head>"
        "<body>안녕</body></html>\n```"
    )
    msg = client.post(
        f"/api/conversations/{conv_id}/messages", json={"content": html_content}
    ).json()

    resp = client.post(
        f"/api/conversations/{conv_id}/messages/{msg['id']}/save-as-deliverable"
    )
    assert resp.status_code == 201, resp.text
    deliverable_id = resp.json()["deliverable_id"]

    row = conn.execute(
        "SELECT content_type FROM deliverables WHERE id = ?", (deliverable_id,)
    ).fetchone()
    assert row["content_type"] == "html"


def test_gc_save_message_as_deliverable_second_call_reuses_linked_task(
    client_and_conn,
):
    client, conn = client_and_conn
    _login(client, "member1", "memberpass")
    conv_id = client.post(
        "/api/conversations", json={"title": "재사용 메시지 저장방"}
    ).json()["id"]
    msg1 = client.post(
        f"/api/conversations/{conv_id}/messages", json={"content": "첫 번째 메모"}
    ).json()
    msg2 = client.post(
        f"/api/conversations/{conv_id}/messages", json={"content": "두 번째 메모"}
    ).json()

    client.post(
        f"/api/conversations/{conv_id}/messages/{msg1['id']}/save-as-deliverable"
    )
    client.post(
        f"/api/conversations/{conv_id}/messages/{msg2['id']}/save-as-deliverable"
    )

    tasks = conn.execute(
        "SELECT DISTINCT task_id FROM deliverables d "
        "JOIN conversations c ON c.linked_task_id = d.task_id "
        "WHERE c.id = ?",
        (conv_id,),
    ).fetchall()
    assert len(tasks) == 1  # 같은 대화의 두 번째 저장도 같은 task를 재사용


def test_gc_save_message_as_deliverable_rbac_blocks_non_participant(client_and_conn):
    client, _conn = client_and_conn
    _login(client, "member1", "memberpass")
    conv_id = client.post(
        "/api/conversations", json={"title": "비참가자 확인방"}
    ).json()["id"]
    msg = client.post(
        f"/api/conversations/{conv_id}/messages", json={"content": "메모"}
    ).json()

    _login(client, "viewer1", "viewerpass")
    resp = client.post(
        f"/api/conversations/{conv_id}/messages/{msg['id']}/save-as-deliverable"
    )
    assert resp.status_code == 403


def test_gc_save_message_as_deliverable_404_for_missing_message(client_and_conn):
    client, _conn = client_and_conn
    _login(client, "member1", "memberpass")
    conv_id = client.post(
        "/api/conversations", json={"title": "없는 메시지 확인방"}
    ).json()["id"]
    resp = client.post(
        f"/api/conversations/{conv_id}/messages/999999/save-as-deliverable"
    )
    assert resp.status_code == 404


def _fake_embed(text, provider=None, model=None):
    return (provider or "openai", model or "text-embedding-3-small", [0.1, 0.2, 0.3])


def test_gc_save_message_as_knowledge_by_admin_registers_immediately(client_and_conn):
    """사용자 요청(2026-11-10, "대화에서 생성된 결과물을 지식으로 보내는
    경로가 없음")으로 생긴 경로 — 2026-11-20 지식베이스 등록 체계 개편 후엔
    `knowledge_submissions.submit()`의 별칭이다. admin 본인 제출은 결재
    없이 바로 등록된다(경로 A와 같은 권한)."""
    client, conn = client_and_conn
    _login(client, "admin1", "adminpass")
    conv_id = client.post(
        "/api/conversations", json={"title": "지식베이스 저장 확인방"}
    ).json()["id"]
    msg = client.post(
        f"/api/conversations/{conv_id}/messages",
        json={"content": "이 내용은 지식베이스에 남길 만합니다"},
    ).json()

    with patch("hair_platform.vectorstore.embed_text", side_effect=_fake_embed):
        resp = client.post(
            f"/api/conversations/{conv_id}/messages/{msg['id']}/save-as-knowledge"
        )
    assert resp.status_code == 201, resp.text
    submission_id = resp.json()["id"]

    sub = conn.execute(
        "SELECT status, document_id FROM knowledge_submissions WHERE id = ?",
        (submission_id,),
    ).fetchone()
    assert sub["status"] == "registered"
    row = conn.execute(
        "SELECT * FROM knowledge_chunks WHERE source_document_id = ?",
        (sub["document_id"],),
    ).fetchone()
    assert row["text"] == "이 내용은 지식베이스에 남길 만합니다"
    assert row["source_agent_id"] is None


def test_gc_save_message_as_knowledge_by_member_needs_admin_approval(client_and_conn):
    """개편 전엔 member가 403이었다(admin/manager 즉시 색인 전용). 이제
    참여자면 누구나 제출할 수 있고, 결재 전까지는 아무것도 색인되지 않는다.
    참여자가 아니거나 열람 전용이면 여전히 막힌다."""
    client, conn = client_and_conn
    _login(client, "member1", "memberpass")
    conv_id = client.post(
        "/api/conversations", json={"title": "member 지식베이스 시도방"}
    ).json()["id"]
    msg = client.post(
        f"/api/conversations/{conv_id}/messages", json={"content": "메모"}
    ).json()

    resp = client.post(
        f"/api/conversations/{conv_id}/messages/{msg['id']}/save-as-knowledge"
    )
    assert resp.status_code == 201, resp.text
    assert resp.json()["status"] == "pending"
    assert conn.execute("SELECT COUNT(*) AS c FROM knowledge_chunks").fetchone()["c"] == 0

    _login(client, "viewer1", "viewerpass")
    resp = client.post(
        f"/api/conversations/{conv_id}/messages/{msg['id']}/save-as-knowledge"
    )
    assert resp.status_code == 403


def test_gc_save_message_as_knowledge_404_for_missing_message(client_and_conn):
    client, _conn = client_and_conn
    _login(client, "manager1", "managerpass")
    conv_id = client.post(
        "/api/conversations", json={"title": "없는 메시지 지식베이스 확인방"}
    ).json()["id"]
    resp = client.post(
        f"/api/conversations/{conv_id}/messages/999999/save-as-knowledge"
    )
    assert resp.status_code == 404
