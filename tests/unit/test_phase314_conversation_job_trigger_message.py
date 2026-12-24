"""Phase 314 — 대화 job이 자신을 일으킨 메시지에 답하는지(2026-12-24 버그 수정).

사용자 보고(83개 스킬을 대화에서 전수 테스트하던 중 실측) — "회의록정리" 스킬로 보낸 메시지의 답인데
내용은 전혀 다른 "API설계" 요청에 대한 것이었다(스킬 이름표는 원래 것 그대로 붙은 채). 원인: 느린 로컬
모델 환경에서 `MAX_CONCURRENT`(`job_queue.py`)로 여러 job이 동시에 돌 때, 먼저 생성된 job이 실제로 LLM을
부르는 시점엔 이미 다음 메시지가 들어와 있었는데, `_run_default_ai_job`/`_run_agent_mention_job`/
`run_team_mention_job`이 전부 "이 대화에서 지금 가장 최근인 사람 메시지"(`context_policy.
latest_human_message()`)를 다시 찾아 그 **나중** 메시지에 답해버렸다 — `_build_transcript()`도 호출
시점 기준 최신 메시지까지 그대로 담아 같은 문제를 안고 있었다.

수정: `conversation_jobs` 테이블에 `trigger_message_id`를 추가해 job 생성 시점에 그 job을 일으킨 바로 그
메시지의 id를 고정해 두고(버전 40 마이그레이션, `schema_versions.py`), 실행 시 "최신"이 아니라 그 id로
메시지를 찾는다(`context_policy.trigger_message()`) + `_build_transcript(up_to_message_id=...)`로 그
경계 뒤 메시지는 대화록에서도 뺀다. 이 테스트는 job 생성 직후(아직 실행 전) 다음 메시지가 들어오는 상황을
그대로 재현해, 고쳐진 코드가 원래 메시지에만 답하는지 확인한다.
"""

from __future__ import annotations

from unittest.mock import patch

from hair_platform import conversation_jobs, conversations


def _admin_id(conn):
    return conn.execute("SELECT id FROM users WHERE username = 'admin1'").fetchone()["id"]


def test_default_ai_job_answers_its_trigger_message_not_a_later_one(client_and_conn):
    _client, conn = client_and_conn
    admin_id = _admin_id(conn)
    conv_id = conversations.create_conversation(conn, admin_id, "race repro")["id"]

    first = conversations.create_message(conn, conv_id, admin_id, "회의록정리 요청: 1분기 실적 회의 정리해줘")
    job_id = conversation_jobs.start_default_ai_job(conn, conv_id, admin_id, None, first["id"])

    # job이 실제로 LLM을 부르기 전에(동시 실행 중이던 다른 job이 더 빨리 끝나 사용자가 바로 다음 메시지를
    # 보낸 상황을 흉내낸다) 두 번째 메시지가 들어온다.
    conversations.create_message(conn, conv_id, admin_id, "API설계 요청: 사용자 프로필 조회 API 설계해줘")

    with patch("hair_platform.llm.call_llm", return_value="답변") as mock_call:
        conversation_jobs.run_default_ai_job(conn, job_id, conv_id, admin_id, skill=None)

    transcript = mock_call.call_args[0][3]
    assert "회의록정리 요청" in transcript
    assert "API설계 요청" not in transcript


def test_agent_mention_job_answers_its_trigger_message_not_a_later_one(client_and_conn):
    _client, conn = client_and_conn
    admin_id = _admin_id(conn)
    conv_id = conversations.create_conversation(conn, admin_id, "race repro agent")["id"]
    agent_id = conn.execute(
        "INSERT INTO agent_pool (role_name, skill_tags, status) VALUES (?, '[]', 'active')",
        ("정책 Agent",),
    ).lastrowid
    conn.execute(
        "INSERT OR IGNORE INTO conversation_participants (conversation_id, "
        "participant_type, participant_id, invited_by) VALUES (?, 'agent', ?, ?)",
        (conv_id, agent_id, admin_id),
    )
    conn.commit()

    first = conversations.create_message(conn, conv_id, admin_id, "회의록정리 요청: 1분기 실적 회의 정리해줘")
    job_id = conversation_jobs.start_agent_mention_job(conn, conv_id, agent_id, admin_id, first["id"])

    conversations.create_message(conn, conv_id, admin_id, "API설계 요청: 사용자 프로필 조회 API 설계해줘")

    with patch("hair_platform.agent_runtime.execute_agent", return_value="답변") as mock_exec:
        conversation_jobs.run_agent_mention_job(conn, job_id, conv_id, agent_id, admin_id)

    transcript = mock_exec.call_args[0][3]
    assert "회의록정리 요청" in transcript
    assert "API설계 요청" not in transcript


def test_trigger_message_id_survives_message_delete_via_set_null(client_and_conn):
    """새 FK(`ON DELETE SET NULL`)가 메시지 삭제를 막지 않는지 — 2026-12-24 수정 중 실측(FK
    제약으로 기존 메시지 삭제 테스트가 깨짐, `ON DELETE SET NULL`로 교체해 해결)."""
    _client, conn = client_and_conn
    admin_id = _admin_id(conn)
    conv_id = conversations.create_conversation(conn, admin_id, "fk check")["id"]
    msg = conversations.create_message(conn, conv_id, admin_id, "질문")
    job_id = conversation_jobs.start_default_ai_job(conn, conv_id, admin_id, None, msg["id"])

    conn.execute("DELETE FROM conversation_messages WHERE id = ?", (msg["id"],))
    conn.commit()

    row = conn.execute(
        "SELECT trigger_message_id FROM conversation_jobs WHERE id = ?", (job_id,)
    ).fetchone()
    assert row["trigger_message_id"] is None
