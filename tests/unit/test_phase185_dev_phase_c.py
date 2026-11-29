"""개발 신입 관점 Phase C(2026-11-28) — 개발 요청은 의도별 개발 Agent를 먼저(분명한 개발 신호가 있을 때만), 코드·에러 첨부
안내, 개발 Agent의 "하는 일"은 대표 스킬로(일반 업무 Agent는 그대로), 개발 역할이면 is_developer."""

from __future__ import annotations

from hair_platform import pool_catalog, wizard


def _agents(r):
    return [x["role_name"] for x in r["recommendations"] if x["kind"] == "agent"]


def test_dev_requests_get_matching_dev_agents_first(client_and_conn):
    _, conn = client_and_conn
    assert "백엔드 개발자" in _agents(wizard.recommend(conn, "로그인 API에 비밀번호 재설정 기능을 추가해 줘", "member"))  # "API에"(한글 붙음)
    assert _agents(wizard.recommend(conn, "PR 리뷰 부탁해요", "member"))[0] == "코드 검증가"
    assert _agents(wizard.recommend(conn, "주문 목록 화면을 React 컴포넌트로 만들어 줘", "member"))[0] == "프론트엔드 개발자"
    r = wizard.recommend(conn, "이 함수에서 왜 KeyError가 나는지 봐 줘", "member")
    assert "코드베이스 분석가" in _agents(r) and "에러" in r["tip"]


def test_office_requests_do_not_get_dev_agents(client_and_conn):
    _, conn = client_and_conn
    dev_roles = {"백엔드 개발자", "프론트엔드 개발자", "코드 검증가", "코드베이스 분석가", "테스트 계획 수립가", "AA"}
    for text in ("사업 구조 설계 보고서 써 줘", "고객 만족도 설문 화면 캡처를 정리해 줘", "신제품 시장 테스트 결과를 요약해 줘"):
        assert not dev_roles & set(_agents(wizard.recommend(conn, text, "member"))), text


def test_representative_skill_for_dev_agents_only():
    assert pool_catalog._representative_skill("백엔드 개발자", ["tdd-ai-workflow-checklist", "커밋메시지작성", "백엔드구현"]) == "백엔드구현"
    assert pool_catalog._representative_skill("코드 검증가", ["harness-gate-ci", "코드리뷰체크리스트", "장애회고"]) == "코드리뷰체크리스트"
    # 첫 스킬이 업무 스킬이면 그대로(일반 업무 Agent 설명이 바뀌지 않게)
    assert pool_catalog._representative_skill("실적 보고서 작성자", ["실적서작성", "경영보고서작성"]) == "실적서작성"


def test_is_developer_from_human_role(client_and_conn):
    client, conn = client_and_conn
    member = conn.execute("SELECT id FROM users WHERE username = 'member1'").fetchone()[0]
    client.post("/login", json={"username": "member1", "password": "memberpass"})
    assert client.get("/api/human-pool/me").json() == {"id": None, "is_developer": False}
    h = conn.execute("INSERT INTO human_pool (name, role, skill_tags, user_id) VALUES ('개발', '백엔드 개발자', '[]', ?)", (member,)).lastrowid
    conn.commit()
    assert client.get("/api/human-pool/me").json()["is_developer"] is True
    conn.execute("UPDATE human_pool SET role = '영업 지원' WHERE id = ?", (h,))
    conn.commit()
    assert client.get("/api/human-pool/me").json()["is_developer"] is False
