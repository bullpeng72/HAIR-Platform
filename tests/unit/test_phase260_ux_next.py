"""(2026-12-07, 사용자 요청 "다음 개선 아이템 우선순위대로") — P0 남은 부분.

- P0-2b 맡기기: 원하는 결과(빠른 답·초안 / 검토받을 결과 / 정해진 절차대로)로 추천 순서가 바뀐다.
- 저위험 한꺼번에 승인·홈의 "결과 적기"·한 번에 나누기는 화면 동작이라 e2e(`tests/e2e/test_ux_next.py`)가 본다.
"""

from __future__ import annotations

from hair_platform import wizard

TEXT = "3분기 영업 실적을 분석해서 경영진 보고서를 써 줘"


def _kinds(conn, intent):
    return [r["kind"] for r in wizard.recommend(conn, TEXT, "manager", intent)["recommendations"]]


def test_intent_reorders_methods(client_and_conn):
    _client, conn = client_and_conn
    assert _kinds(conn, "quick")[0] in ("chat", "agent")
    assert _kinds(conn, "reviewed")[0] == "brief"
    process = _kinds(conn, "process")
    assert process[0] == "pipeline" or "pipeline" not in process  # 맞는 템플릿이 있으면 파이프라인이 먼저
    assert "brief" not in _kinds(conn, None) and "brief" not in _kinds(conn, "quick")


def test_viewer_cannot_start_formal_request(client_and_conn):
    _client, conn = client_and_conn
    brief = next(r for r in wizard.recommend(conn, TEXT, "viewer", "reviewed")["recommendations"] if r["kind"] == "brief")
    assert brief["allowed"] is False


def test_api_accepts_intent_and_rejects_unknown(client_and_conn):
    client, _conn = client_and_conn
    assert client.post("/login", json={"username": "member1", "password": "memberpass"}).status_code == 200
    r = client.post("/api/wizard/recommend", json={"text": TEXT, "intent": "reviewed"})
    assert r.status_code == 200 and r.json()["intent"] == "reviewed" and r.json()["recommendations"][0]["kind"] == "brief"
    assert client.post("/api/wizard/recommend", json={"text": TEXT, "intent": "fast"}).status_code == 422
    assert client.post("/api/wizard/recommend", json={"text": TEXT}).json()["intent"] is None
