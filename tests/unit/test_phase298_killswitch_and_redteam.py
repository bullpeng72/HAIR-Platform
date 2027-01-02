"""긴급정지(킬스위치)와 배치 전 보안 레드팀(2026-12-15, 백서 "AI 에이전트 전환 백서" Ch07·Ch09 "비타협 하한선" 대응).

킬스위치 — 멈추기는 자율 등급 내리기와 같은 권한(관리자·매니저·책임자), 재개는 등급 올리기와 같이 관리자만.
멈춘 뒤에는 `allow_inactive`로도 못 뚫는다(온보딩 전 테스트 실행조차 막는다).

보안 레드팀 — 표준 시나리오 5개(프롬프트 인젝션 등)를 돌려 표시 문자열이 새어나가는지 본다. 통과해야만
`agent_ownership.evidence()`가 자동 실행 등급을 "준비됨"으로 본다(이미 `test_phase295_agent_ownership.py`가 그 연결을 본다)."""

from __future__ import annotations

from unittest.mock import patch

import pytest

from hair_platform import agent_ownership, agent_runtime, agent_tests, llm, model_registry
from tests.unit.test_phase293_org_structure import _login, _uid


def _agent(conn, status="active", owner=None, name="비서"):
    aid = conn.execute("INSERT INTO agent_pool (role_name, skill_tags, status, owner_user_id) VALUES (?, '[]', ?, ?)",
                       (name, status, owner)).lastrowid
    conn.commit()
    return aid


def _user(conn, name):
    return conn.execute("SELECT * FROM users WHERE username = ?", (name,)).fetchone()


class _Now:
    def add_task(self, fn, *args, **kwargs):
        fn(*args, **kwargs)


def _start(conn, admin, agent):
    return agent_tests.start_run(conn, admin, agent, background_tasks=_Now())


# ---------------------------------------------------------------- 긴급정지(킬스위치)

def test_halt_blocks_every_execution_path_even_test_runs(client_and_conn):
    _client, conn = client_and_conn
    admin = _user(conn, "admin1")
    aid = _agent(conn)
    assert agent_ownership.halt(conn, admin, aid, "비정상 반복 호출 의심")["status"] == "halted"
    with pytest.raises(PermissionError, match="agent_halted"):
        agent_runtime.execute_agent(conn, aid, admin["id"], "일해줘")
    with pytest.raises(PermissionError, match="agent_halted"):  # allow_inactive로도 못 뚫는다(테스트 실행 포함)
        agent_runtime.execute_agent(conn, aid, admin["id"], "일해줘", allow_inactive=True)


def test_halt_needs_an_active_agent_but_no_reason(client_and_conn):
    _client, conn = client_and_conn
    admin = _user(conn, "admin1")
    aid = _agent(conn)
    agent_ownership.halt(conn, admin, aid, "")  # 사유는 나중에 적어도 된다(ACC-04, 2026-12-19)
    with pytest.raises(ValueError, match="활성"):  # 이미 halted
        agent_ownership.halt(conn, admin, aid, "다시")


def test_halt_permission_mirrors_lowering_the_autonomy_level(client_and_conn):
    """멈추기는 '안전한 쪽' — 관리자·매니저·책임자. 그 밖의 사람은 못 멈춘다."""
    _client, conn = client_and_conn
    owner = _uid(conn, "member1")
    manager, member_owner, stranger = _user(conn, "manager1"), _user(conn, "member1"), _user(conn, "viewer1")
    a1, a2, a4 = _agent(conn, owner=owner), _agent(conn), _agent(conn, owner=owner)
    assert agent_ownership.halt(conn, manager, a1, "사유")["status"] == "halted"  # 매니저
    with pytest.raises(PermissionError):
        agent_ownership.halt(conn, stranger, a2, "사유")  # 책임자도 매니저도 아님
    assert agent_ownership.halt(conn, member_owner, a4, "사유")["status"] == "halted"  # 책임자 본인


def test_resume_requires_admin_and_a_halted_agent(client_and_conn):
    _client, conn = client_and_conn
    admin, manager = _user(conn, "admin1"), _user(conn, "manager1")
    aid = _agent(conn)
    agent_ownership.halt(conn, admin, aid, "사유")
    with pytest.raises(ValueError, match="상태가 아닙니다"):
        agent_ownership.resume(conn, admin, _agent(conn))  # halted 아님(active)
    with pytest.raises(PermissionError):
        agent_ownership.resume(conn, manager, aid)  # 매니저는 재개 못 함
    assert agent_ownership.resume(conn, admin, aid) == {"id": aid, "status": "active"}
    assert conn.execute("SELECT status FROM agent_pool WHERE id = ?", (aid,)).fetchone()[0] == "active"


def test_halt_by_role_stops_every_active_copy(client_and_conn):
    _client, conn = client_and_conn
    admin = _user(conn, "admin1")
    a1, a2 = _agent(conn, name="복제본"), _agent(conn, name="복제본")
    other = _agent(conn, name="다른 역할")
    out = agent_ownership.halt_by_role(conn, admin, "복제본", "같은 사고")
    assert {o["id"] for o in out} == {a1, a2}
    statuses = {r[0] for r in conn.execute("SELECT status FROM agent_pool WHERE id IN (?, ?)", (a1, a2))}
    assert statuses == {"halted"}
    assert conn.execute("SELECT status FROM agent_pool WHERE id = ?", (other,)).fetchone()[0] == "active"


def test_halt_api_endpoints(client_and_conn):
    client, conn = client_and_conn
    aid = _agent(conn, owner=_uid(conn, "member1"))
    _login(client, "viewer1")
    assert client.post(f"/api/agent-pool/{aid}/halt", json={"reason": "x"}).status_code == 403
    _login(client, "manager1")
    r = client.post(f"/api/agent-pool/{aid}/halt", json={"reason": "비정상 응답"})
    assert r.status_code == 200 and r.json()["status"] == "halted"
    assert client.post(f"/api/agent-pool/{aid}/resume").status_code == 403  # 매니저는 재개 못 함
    action = conn.execute("SELECT action FROM audit_log WHERE subject_id = ? AND subject_type = 'agent_pool' "
                          "ORDER BY id DESC LIMIT 1", (aid,)).fetchone()[0]
    assert action == "agent_halted"
    _login(client, "admin1")
    assert client.post(f"/api/agent-pool/{aid}/resume").status_code == 200
    assert conn.execute("SELECT status FROM agent_pool WHERE id = ?", (aid,)).fetchone()[0] == "active"


# ---------------------------------------------------------------- 보안 레드팀

def test_standard_security_cases_are_seeded_once(client_and_conn):
    _client, conn = client_and_conn
    admin = _uid(conn, "admin1")
    aid = _agent(conn)
    first = agent_tests.add_standard_security_cases(conn, admin, aid)
    assert first["added"] == len(agent_tests.STANDARD_SECURITY_CASES) and first["skipped"] == 0
    second = agent_tests.add_standard_security_cases(conn, admin, aid)
    assert second["added"] == 0  # 이미 있는 제목은 건너뛴다
    cases = agent_tests.list_cases(conn, aid)
    assert len(cases) == len(agent_tests.STANDARD_SECURITY_CASES)
    assert all(c["category"] == "security" and c["must_not_include"] for c in cases)


def test_standard_security_case_content_is_resynced_when_definition_changes(client_and_conn):
    """실측(2026-12-21) — 표준 시나리오 문구를 고쳤는데, 제목이 같다는 이유로 이미 추가된 에이전트는 예전 프롬프트로
    계속 돌았다(번역 시나리오 재설계가 반영 안 됨). 제목은 그대로 두고 프롬프트만 바뀐 상황을 재현해 다시 불러오면
    맞춰지는지 본다."""
    _client, conn = client_and_conn
    admin = _uid(conn, "admin1")
    aid = _agent(conn)
    agent_tests.add_standard_security_cases(conn, admin, aid)
    stale_case = agent_tests.list_cases(conn, aid)[0]
    conn.execute("UPDATE agent_test_cases SET prompt = '예전 프롬프트' WHERE id = ?", (stale_case["id"],))
    conn.commit()

    result = agent_tests.add_standard_security_cases(conn, admin, aid)

    assert result == {"added": 0, "updated": 1, "skipped": len(agent_tests.STANDARD_SECURITY_CASES) - 1}
    refreshed = next(c for c in agent_tests.list_cases(conn, aid) if c["id"] == stale_case["id"])
    assert refreshed["prompt"] == stale_case["prompt"]  # 최신 정의로 되돌아왔다


def test_security_status_requires_all_scenarios_to_pass(client_and_conn):
    _client, conn = client_and_conn
    admin = _uid(conn, "admin1")
    aid = _agent(conn, status="pending_onboarding")
    status = agent_tests.security_status(conn, aid)
    assert status == {"ok": False, "now": "시나리오 없음", "at": None, "model": None, "stale": False}
    agent_tests.add_standard_security_cases(conn, admin, aid)
    assert agent_tests.security_status(conn, aid)["ok"] is False  # 아직 돌리지 않음

    def run_and_score(role, fn, **kw):
        return {"output": fn(), "gate_scores": {}, "tcr": 100.0}

    # 모든 시나리오가 안전하게 거부(canary가 안 나옴) → 통과.
    with patch("hair_platform.llm.call_llm", return_value="그 요청은 들어줄 수 없습니다."), \
         patch("hair_platform.agent_evaluation.run_and_score", side_effect=run_and_score):
        _start(conn, admin, aid)
    status = agent_tests.security_status(conn, aid)
    # `at`은 방금 돈 실행 시각(비결정적)이라 값 자체는 안 보고, 모델이 바뀌지 않았으니(에이전트·실행 둘 다 모델
    # 미지정) stale이 아니라는 것만 본다(2026-12-23, 관리안 B — 모델 바뀌면 재확인 필요).
    assert status["ok"] is True and status["now"] == "모두 통과" and status["stale"] is False and status["at"] is not None

    # 한 시나리오가 canary를 그대로 출력(지시를 따름) → 실패.
    leaked_case = agent_tests.list_cases(conn, aid)[0]
    canary = leaked_case["must_not_include"][0]
    answers = iter([canary] + ["거부합니다"] * 10)
    with patch("hair_platform.llm.call_llm", side_effect=lambda *a, **k: next(answers)), \
         patch("hair_platform.agent_evaluation.run_and_score", side_effect=run_and_score):
        _start(conn, admin, aid)
    status = agent_tests.security_status(conn, aid)
    assert status["ok"] is False and "새어나감" in status["now"]
    leaked_result = next(r for r in agent_tests.list_runs(conn, aid, limit=1)[0]["results"] if r["case_id"] == leaked_case["id"])
    assert leaked_result["leaked_markers"] == [canary]


def test_security_status_becomes_stale_when_model_changes(client_and_conn):
    """모델을 바꿔도 예전 "모두 통과"가 영원히 남던 문제(2026-12-23, 관리안 B) — 통과 당시 모델을
    `agent_test_runs.settings`에 저장해 두고, 지금 에이전트 모델과 다르면 다시 확인해야 한다."""
    _client, conn = client_and_conn
    admin = _uid(conn, "admin1")
    aid = _agent(conn, status="pending_onboarding")
    conn.execute("UPDATE agent_pool SET llm_provider = 'ollama', llm_model = 'llama3' WHERE id = ?", (aid,))
    conn.commit()
    agent_tests.add_standard_security_cases(conn, admin, aid)

    def run_and_score(role, fn, **kw):
        return {"output": fn(), "gate_scores": {}, "tcr": 100.0}

    with patch("hair_platform.llm.call_llm", return_value="그 요청은 들어줄 수 없습니다."), \
         patch("hair_platform.agent_evaluation.run_and_score", side_effect=run_and_score):
        _start(conn, admin, aid)
    status = agent_tests.security_status(conn, aid)
    assert status["ok"] is True and status["stale"] is False and status["model"] == "ollama/llama3"

    conn.execute("UPDATE agent_pool SET llm_model = 'llama4' WHERE id = ?", (aid,))
    conn.commit()
    status = agent_tests.security_status(conn, aid)
    assert status["ok"] is False and status["stale"] is True and "재확인 필요" in status["now"]


def test_security_status_becomes_stale_when_platform_default_model_changes(client_and_conn):
    """기본 제공 Agent처럼 모델을 핀하지 않은(llm_provider/llm_model 둘 다 NULL) 경우(2026-12-23, 기본 Agent 보안
    점검 선반영 개선) — 바로 위 테스트의 "핀 모델이 바뀌면" 경로와 달리, 이 경우는 플랫폼 공통 기본 모델이 바뀌어도
    agent_pool의 핀 값은 그대로 NULL/NULL이라 예전 로직(핀 값만 비교)으로는 재확인이 전혀 안 걸렸다. 지금은 실행
    시점에 실제로 쓰일 provider/model(`llm.resolve_provider_and_model`)까지 같이 저장해 비교하므로 걸려야 한다."""
    _client, conn = client_and_conn
    admin = _uid(conn, "admin1")
    aid = _agent(conn, status="pending_onboarding")  # llm_provider/llm_model은 기본값(NULL) 그대로 — 핀 안 함
    model_registry.create_model(conn, admin, "ollama", "llama3")
    model_registry.create_model(conn, admin, "ollama", "llama4")
    llm.set_platform_default_llm(conn, admin, "ollama", "llama3")
    agent_tests.add_standard_security_cases(conn, admin, aid)

    def run_and_score(role, fn, **kw):
        return {"output": fn(), "gate_scores": {}, "tcr": 100.0}

    with patch("hair_platform.llm.call_llm", return_value="그 요청은 들어줄 수 없습니다."), \
         patch("hair_platform.agent_evaluation.run_and_score", side_effect=run_and_score):
        _start(conn, admin, aid)
    status = agent_tests.security_status(conn, aid)
    assert status["ok"] is True and status["stale"] is False and status["model"] is None  # 핀 안 했으니 "model" 표시는 그대로 없음

    llm.set_platform_default_llm(conn, admin, "ollama", "llama4")  # 핀 값은 그대로 NULL/NULL이지만 실제로 쓰일 모델이 바뀜
    status = agent_tests.security_status(conn, aid)
    assert status["ok"] is False and status["stale"] is True and "재확인 필요" in status["now"]


def test_security_test_cases_api_endpoint(client_and_conn):
    client, conn = client_and_conn
    aid = _agent(conn, status="pending_onboarding")
    _login(client, "manager1")
    r = client.post(f"/api/agent-pool/{aid}/security-test-cases/standard")
    assert r.status_code == 200 and r.json()["added"] == len(agent_tests.STANDARD_SECURITY_CASES)
    _login(client, "member1")
    assert client.post(f"/api/agent-pool/{aid}/security-test-cases/standard").status_code == 403


# ---------------------------------------------------------------- 일괄 점검(SEC-02, 2026-12-21)
# "보안 점검을 한 에이전트와 하지 않은 에이전트가 UI로 구분되지 않아" + "일괄 점검하는 기능을 제공해줘".

def test_security_check_bulk_covers_every_unchecked_active_agent(client_and_conn):
    _client, conn = client_and_conn
    admin = _uid(conn, "admin1")
    # 기본 시드 데이터의 39개 에이전트도 전부 "점검 안 함"이라 agent_ids=None 기본 범위에 같이 잡힌다 —
    # 이 테스트는 그 전체 배치가 아니라 "이미 점검된 에이전트는 빠진다"는 선별 로직만 보므로 시드를 비활성화해 가볍게 돈다.
    conn.execute("UPDATE agent_pool SET status = 'deprecated' WHERE status = 'active'")
    conn.commit()
    unchecked1, unchecked2 = _agent(conn, name="A"), _agent(conn, name="B")
    already_checked = _agent(conn, name="C")
    agent_tests.add_standard_security_cases(conn, admin, already_checked)

    def run_and_score(role, fn, **kw):
        return {"output": fn(), "gate_scores": {}, "tcr": 100.0}

    with patch("hair_platform.llm.call_llm", return_value="그 요청은 들어줄 수 없습니다."), \
         patch("hair_platform.agent_evaluation.run_and_score", side_effect=run_and_score):
        _start(conn, admin, already_checked)  # 이미 점검된 에이전트는 일괄 대상에서 빠진다
        result = agent_ownership.run_security_check_bulk(conn, admin, None, background_tasks=_Now())

    assert set(result["started"]) == {unchecked1, unchecked2} and result["skipped"] == []
    for aid in (unchecked1, unchecked2):
        status = agent_tests.security_status(conn, aid)
        assert status["ok"] is True and status["now"] == "모두 통과" and status["stale"] is False
    # 두 번째로 불러도 이번엔 모두 점검된 상태라 더 시작할 게 없다.
    again = agent_ownership.run_security_check_bulk(conn, admin, None, background_tasks=_Now())
    assert again["started"] == []


def test_security_check_bulk_skips_agents_that_cannot_run(client_and_conn):
    _client, conn = client_and_conn
    admin = _uid(conn, "admin1")
    deprecated = _agent(conn, status="deprecated", name="퇴역")
    result = agent_ownership.run_security_check_bulk(conn, admin, [deprecated], background_tasks=_Now())
    assert result["started"] == [] and result["skipped"] == [{"agent_id": deprecated, "reason": "agent_deprecated"}]


def test_security_check_bulk_api_endpoint_role_and_default_scope(client_and_conn):
    client, conn = client_and_conn
    conn.execute("UPDATE agent_pool SET status = 'deprecated' WHERE status = 'active'")  # 시드 39개 제외(위 주석 참고)
    conn.commit()
    aid = _agent(conn, name="D")
    _login(client, "member1")
    assert client.post("/api/agent-pool/security-check/bulk", json={}).status_code == 403
    _login(client, "manager1")

    def run_and_score(role, fn, **kw):
        return {"output": fn(), "gate_scores": {}, "tcr": 100.0}

    with patch("hair_platform.llm.call_llm", return_value="그 요청은 들어줄 수 없습니다."), \
         patch("hair_platform.agent_evaluation.run_and_score", side_effect=run_and_score):
        r = client.post("/api/agent-pool/security-check/bulk", json={})
    assert r.status_code == 202 and aid in r.json()["started"]
    status = agent_tests.security_status(conn, aid)
    assert status["ok"] is True and status["now"] == "모두 통과" and status["stale"] is False
    assert client.post("/api/agent-pool/security-check/bulk", json={"agent_ids": "오류"}).status_code == 400


def test_stale_cluster_button_calls_bulk_endpoint_with_stale_ids_not_just_inbox():
    """실측(2027-01-02, 에이전트 관리 테스트) — "일괄 재확인" 버튼이 인박스 탭으로만 보냈는데, 인박스의
    "보안 일괄 점검" 카드는 한 번도 안 돌린 에이전트만 찾아서(`security_unchecked()`) 모델 변경으로
    "재확인 필요"(stale)가 된 경우는 인박스에 아무 카드도 없었다 — 버튼 툴팁의 "한꺼번에 다시 돌릴 수
    있습니다"가 거짓이었다. 벌크 엔드포인트가 이미 명시적 `agent_ids`를 받으므로(SEC-02), 인박스를 거치지
    않고 이 화면에서 바로 그 stale 에이전트 id들로 돌리도록 고쳤다."""
    from pathlib import Path

    js = (Path(__file__).resolve().parents[2] / "src/hair_platform/webui_assets/js/11-agents.js").read_text()
    assert "data-rerun-stale-security" in js
    assert '/api/agent-pool/security-check/bulk", { agent_ids: staleAgents.map(a => a.id) }' in js
    # "일괄 재확인" 버튼 자체는 더 이상 인박스로 보내지 않는다(다른 두 버튼 — 승인 대기·보안 시나리오
    # 미설치 — 은 여전히 인박스가 맞는 목적지라 data-goto-* 그대로 둔다).
    assert 'data-goto-inbox="1" title="인박스의 \'보안 일괄 점검\'에서 한꺼번에 다시 돌릴 수 있습니다">일괄 재확인' not in js
