"""Slack 양방향 결재(2027-01-01, 사용성 개선 제안) — `slack_approvals.py` 토큰 발급/검증 +
`/api/integrations/slack/interactive` 콜백이 실제 결재 API(`/api/approvals/{id}/decide`)를
그대로 거쳐 처리하는지."""

from __future__ import annotations

import hashlib
import hmac
import json
import time

import pytest

from hair_platform import integrations, slack_approvals

SECRET = "test-signing-secret"


def _login(client, username, password):
    r = client.post("/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text


def _sign(body: bytes, timestamp: str) -> str:
    basestring = b"v0:" + timestamp.encode() + b":" + body
    return "v0=" + hmac.new(SECRET.encode(), basestring, hashlib.sha256).hexdigest()


def _slack_body(token: str) -> bytes:
    payload = json.dumps({"actions": [{"value": token}]})
    return ("payload=" + payload.replace(" ", "+")).encode()


def _pending_deliverable_approval(conn, requester_id: int, approver_id: int) -> tuple[int, int]:
    """경량 결재 건 — 매니저 체인 계산 없이 바로 `approver_id`를 지정한다(단위 테스트용 단축)."""
    brief = conn.execute("INSERT INTO briefs (submitted_by, raw_text) VALUES (?, '슬랙 결재 확인')", (requester_id,)).lastrowid
    task = conn.execute("INSERT INTO tasks (brief_id, role_name) VALUES (?, '슬랙 결재 확인')", (brief,)).lastrowid
    did = conn.execute(
        "INSERT INTO deliverables (task_id, author_type, author_id, content, status) "
        "VALUES (?, 'agent', 1, '결재 확인용 산출물', 'pending_review')", (task,)
    ).lastrowid
    aid = conn.execute(
        "INSERT INTO approvals (requested_by, subject_type, subject_id, step, approver_id, status) "
        "VALUES (?, 'deliverable', ?, 1, ?, 'pending')", (requester_id, did, approver_id)
    ).lastrowid
    conn.commit()
    return aid, did


# ---------- 토큰 발급/소비 ----------

def test_token_is_single_use_and_expires(client_and_conn):
    _client, conn = client_and_conn
    token = slack_approvals.issue_token(conn, 1, 42, "approved", ttl_seconds=3600)
    claim = slack_approvals.consume_token(conn, token)
    assert claim == {"approval_id": 1, "actor_id": 42, "decision": "approved"}
    assert slack_approvals.consume_token(conn, token) is None  # 두 번째는 이미 없다
    assert slack_approvals.consume_token(conn, "없는-토큰") is None


def test_expired_token_is_rejected(client_and_conn):
    _client, conn = client_and_conn
    token = slack_approvals.issue_token(conn, 1, 42, "rejected", ttl_seconds=-1)  # 발급 즉시 만료
    assert slack_approvals.consume_token(conn, token) is None


def test_issue_token_rejects_unknown_decision(client_and_conn):
    _client, conn = client_and_conn
    with pytest.raises(ValueError):
        slack_approvals.issue_token(conn, 1, 42, "maybe")


def test_purge_expired_removes_only_expired(client_and_conn):
    _client, conn = client_and_conn
    live = slack_approvals.issue_token(conn, 1, 42, "approved", ttl_seconds=3600)
    dead = slack_approvals.issue_token(conn, 1, 42, "rejected", ttl_seconds=-1)
    assert slack_approvals.purge_expired(conn) == 1
    assert slack_approvals.consume_token(conn, live) is not None
    assert slack_approvals.consume_token(conn, dead) is None


# ---------- Slack 서명 검증 ----------

def test_signature_roundtrip_and_tamper_detection():
    body = b"payload=%7B%7D"
    ts = str(int(time.time()))
    good_sig = "v0=" + hmac.new(SECRET.encode(), b"v0:" + ts.encode() + b":" + body, hashlib.sha256).hexdigest()
    assert slack_approvals.verify_signature(SECRET, ts, body, good_sig) is True
    assert slack_approvals.verify_signature(SECRET, ts, body + b"x", good_sig) is False  # 본문이 바뀜
    assert slack_approvals.verify_signature("다른-비밀", ts, body, good_sig) is False
    assert slack_approvals.verify_signature(SECRET, ts, body, "v0=deadbeef") is False


def test_signature_rejects_old_timestamp():
    body = b"payload=%7B%7D"
    old_ts = str(int(time.time()) - 600)  # 10분 전(허용 5분 초과)
    sig = "v0=" + hmac.new(SECRET.encode(), b"v0:" + old_ts.encode() + b":" + body, hashlib.sha256).hexdigest()
    assert slack_approvals.verify_signature(SECRET, old_ts, body, sig) is False


def test_signature_rejects_missing_pieces():
    assert slack_approvals.verify_signature("", "123", b"x", "v0=abc") is False
    assert slack_approvals.verify_signature("secret", "", b"x", "v0=abc") is False
    assert slack_approvals.verify_signature("secret", "123", b"x", "") is False


# ---------- admin 설정 화면 API ----------

def test_slack_signing_secret_admin_only_and_never_echoed_back(client_and_conn):
    client, conn = client_and_conn
    _login(client, "member1", "memberpass")
    assert client.put("/api/integrations/slack-signing-secret", json={"secret": SECRET}).status_code == 403
    _login(client, "admin1", "adminpass")
    r = client.put("/api/integrations/slack-signing-secret", json={"secret": SECRET})
    assert r.status_code == 200 and r.json() == {"configured": True}
    g = client.get("/api/integrations/slack")
    assert g.status_code == 200 and g.json()["configured"] is True
    assert SECRET not in g.text  # 원문 비밀은 다시 내려주지 않는다
    r2 = client.put("/api/integrations/slack-signing-secret", json={"secret": ""})
    assert r2.json() == {"configured": False}


# ---------- 콜백 엔드포인트(실제 결재 API를 그대로 통과) ----------

def test_interactive_callback_approves_through_real_decide_route(client_and_conn):
    client, conn = client_and_conn
    _login(client, "admin1", "adminpass")
    integrations.set_slack_signing_secret(conn, 1, SECRET)
    member = conn.execute("SELECT id FROM users WHERE username = 'member1'").fetchone()[0]
    admin = conn.execute("SELECT id FROM users WHERE username = 'admin1'").fetchone()[0]
    aid, did = _pending_deliverable_approval(conn, member, admin)
    token = slack_approvals.issue_token(conn, aid, admin, "approved")
    body = _slack_body(token)
    ts = str(int(time.time()))
    resp = client.post(
        "/api/integrations/slack/interactive",
        content=body,
        headers={"content-type": "application/x-www-form-urlencoded",
                 "x-slack-request-timestamp": ts, "x-slack-signature": _sign(body, ts)},
    )
    assert resp.status_code == 200, resp.text
    assert "승인했습니다" in resp.json()["text"]
    assert conn.execute("SELECT status FROM approvals WHERE id = ?", (aid,)).fetchone()[0] == "approved"
    assert conn.execute("SELECT status FROM deliverables WHERE id = ?", (did,)).fetchone()[0] == "approved"


def test_interactive_callback_rejects_through_real_decide_route(client_and_conn):
    client, conn = client_and_conn
    _login(client, "admin1", "adminpass")
    integrations.set_slack_signing_secret(conn, 1, SECRET)
    member = conn.execute("SELECT id FROM users WHERE username = 'member1'").fetchone()[0]
    admin = conn.execute("SELECT id FROM users WHERE username = 'admin1'").fetchone()[0]
    aid, _did = _pending_deliverable_approval(conn, member, admin)
    token = slack_approvals.issue_token(conn, aid, admin, "rejected")
    body = _slack_body(token)
    ts = str(int(time.time()))
    resp = client.post(
        "/api/integrations/slack/interactive", content=body,
        headers={"content-type": "application/x-www-form-urlencoded",
                 "x-slack-request-timestamp": ts, "x-slack-signature": _sign(body, ts)},
    )
    assert resp.status_code == 200, resp.text
    assert "반려했습니다" in resp.json()["text"]
    assert conn.execute("SELECT status FROM approvals WHERE id = ?", (aid,)).fetchone()[0] == "rejected"


def test_interactive_callback_rejects_bad_signature(client_and_conn):
    client, conn = client_and_conn
    _login(client, "admin1", "adminpass")
    integrations.set_slack_signing_secret(conn, 1, SECRET)
    member = conn.execute("SELECT id FROM users WHERE username = 'member1'").fetchone()[0]
    admin = conn.execute("SELECT id FROM users WHERE username = 'admin1'").fetchone()[0]
    aid, _did = _pending_deliverable_approval(conn, member, admin)
    token = slack_approvals.issue_token(conn, aid, admin, "approved")
    body = _slack_body(token)
    resp = client.post(
        "/api/integrations/slack/interactive", content=body,
        headers={"content-type": "application/x-www-form-urlencoded",
                 "x-slack-request-timestamp": str(int(time.time())), "x-slack-signature": "v0=wrong"},
    )
    assert resp.status_code == 401
    # 서명이 틀려 거부됐으니 토큰은 아직 살아 있다.
    assert conn.execute("SELECT status FROM approvals WHERE id = ?", (aid,)).fetchone()[0] == "pending"


def test_interactive_callback_without_signing_secret_configured_is_404(client_and_conn):
    client, _conn = client_and_conn
    body = _slack_body("아무-토큰")
    resp = client.post(
        "/api/integrations/slack/interactive", content=body,
        headers={"content-type": "application/x-www-form-urlencoded",
                 "x-slack-request-timestamp": str(int(time.time())), "x-slack-signature": "v0=x"},
    )
    assert resp.status_code == 404


def test_interactive_callback_reused_token_tells_user_already_handled(client_and_conn):
    client, conn = client_and_conn
    _login(client, "admin1", "adminpass")
    integrations.set_slack_signing_secret(conn, 1, SECRET)
    member = conn.execute("SELECT id FROM users WHERE username = 'member1'").fetchone()[0]
    admin = conn.execute("SELECT id FROM users WHERE username = 'admin1'").fetchone()[0]
    aid, _did = _pending_deliverable_approval(conn, member, admin)
    token = slack_approvals.issue_token(conn, aid, admin, "approved")
    body = _slack_body(token)
    ts = str(int(time.time()))
    headers = {"content-type": "application/x-www-form-urlencoded",
               "x-slack-request-timestamp": ts, "x-slack-signature": _sign(body, ts)}
    first = client.post("/api/integrations/slack/interactive", content=body, headers=headers)
    assert first.status_code == 200 and "승인했습니다" in first.json()["text"]
    second = client.post("/api/integrations/slack/interactive", content=body, headers=headers)
    assert second.status_code == 200
    assert "이미 처리됐거나" in second.json()["text"]


def test_interactive_callback_honours_self_approval_ban(client_and_conn):
    """토큰이 자기 자신을 승인자로 지정해도, 실제 결재 API의 자기 승인 금지 검사가 그대로 적용된다."""
    client, conn = client_and_conn
    _login(client, "admin1", "adminpass")
    integrations.set_slack_signing_secret(conn, 1, SECRET)
    admin = conn.execute("SELECT id FROM users WHERE username = 'admin1'").fetchone()[0]
    manager = conn.execute("SELECT id FROM users WHERE username = 'manager1'").fetchone()[0]
    # admin 스스로가 요청자 — 승인자가 특정되지 않은("admin/manager 누구나") 결재라, 결정할 수 있는
    # 다른 사람(manager1)이 있으니 자기 승인은 막힌다(`sole_approver`는 승인자가 없을 때만 본다).
    assert manager  # manager1이 실제로 있어야 "다른 사람"이 된다
    aid, _did = _pending_deliverable_approval(conn, admin, admin)
    conn.execute("UPDATE approvals SET approver_id = NULL WHERE id = ?", (aid,))
    conn.commit()
    token = slack_approvals.issue_token(conn, aid, admin, "approved")
    body = _slack_body(token)
    ts = str(int(time.time()))
    resp = client.post(
        "/api/integrations/slack/interactive", content=body,
        headers={"content-type": "application/x-www-form-urlencoded",
                 "x-slack-request-timestamp": ts, "x-slack-signature": _sign(body, ts)},
    )
    assert resp.status_code == 200
    assert "처리하지 못했습니다" in resp.json()["text"]
    assert conn.execute("SELECT status FROM approvals WHERE id = ?", (aid,)).fetchone()[0] == "pending"


# ---------- 알림 발송 경로에서 Slack 블록을 붙이는 조건 ----------

def test_notification_attaches_blocks_only_for_slack_with_secret_and_named_approver(client_and_conn):
    _client, conn = client_and_conn
    admin = conn.execute("SELECT id FROM users WHERE username = 'admin1'").fetchone()[0]
    member = conn.execute("SELECT id FROM users WHERE username = 'member1'").fetchone()[0]
    aid, _did = _pending_deliverable_approval(conn, member, admin)
    key = f"approval:{aid}"
    # 시크릿이 없으면 아직 아무 버튼도 안 붙는다.
    assert integrations._slack_approval_blocks(conn, "https://hooks.slack.com/services/x", key, "approval_pending", "t") is None
    integrations.set_slack_signing_secret(conn, 1, SECRET)
    # Teams(Slack이 아님)면 시크릿이 있어도 안 붙는다.
    assert integrations._slack_approval_blocks(conn, "https://outlook.office.com/webhook/x", key, "approval_pending", "t") is None
    blocks = integrations._slack_approval_blocks(conn, "https://hooks.slack.com/services/x", key, "approval_pending", "t")
    assert blocks is not None and blocks[1]["elements"][0]["action_id"] == "hair_approve"
    # 승인자가 특정 한 명이 아니면("admin/manager 누구나") 버튼을 못 붙인다.
    conn.execute("UPDATE approvals SET approver_id = NULL WHERE id = ?", (aid,))
    conn.commit()
    assert integrations._slack_approval_blocks(conn, "https://hooks.slack.com/services/x", key, "approval_pending", "t") is None
