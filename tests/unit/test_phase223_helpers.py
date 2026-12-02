"""내 도우미(2026-12-01, AI Native Phase N — 5번)."""

from __future__ import annotations

from unittest.mock import patch

from hair_platform import conversation_jobs
from hair_platform import conversations, data_admin, inbox


def _uid(conn, name):
    return conn.execute("SELECT id FROM users WHERE username = ?", (name,)).fetchone()[0]


def _login(client, name, pw):
    client.post("/logout")
    assert client.post("/login", json={"username": name, "password": pw}).status_code == 200


def _make(client, name="회의록 정리"):
    r = client.post("/api/my-helpers", json={"name": name, "instructions": "결정·할 일·담당자로 표를 만든다"})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def test_helpers_are_private_to_their_owner(client_and_conn):
    client, conn = client_and_conn
    _login(client, "member1", "memberpass")
    hid = _make(client)
    assert [h["id"] for h in client.get("/api/my-helpers").json()] == [hid]
    assert client.post("/api/my-helpers", json={"name": "", "instructions": "x"}).status_code == 400
    _login(client, "manager1", "managerpass")
    assert client.get("/api/my-helpers").json() == []  # 남의 도우미는 목록에 없다
    for call in (lambda: client.put(f"/api/my-helpers/{hid}", json={"name": "x", "instructions": "y"}),
                 lambda: client.delete(f"/api/my-helpers/{hid}"),
                 lambda: client.post(f"/api/my-helpers/{hid}/share")):
        assert call().status_code == 404  # 있는지조차 알리지 않는다
    _login(client, "viewer1", "viewerpass")
    assert client.post("/api/my-helpers", json={"name": "x", "instructions": "y"}).status_code == 403


def test_default_ai_uses_only_the_authors_helper(client_and_conn):
    client, conn = client_and_conn
    member = _uid(conn, "member1")
    _login(client, "member1", "memberpass")
    hid = _make(client)
    conv_id = conversations.create_conversation(conn, member, "도우미 대화")["id"]
    _login(client, "manager1", "managerpass")
    other = _make(client, "남의 도우미")
    try:
        conversations.create_message(conn, conv_id, member, "정리해줘", helper_id=other)
        raise AssertionError("남의 도우미 번호는 거부")
    except ValueError as exc:
        assert str(exc) == "helper_not_found"

    def run(helper_id):
        conversations.create_message(conn, conv_id, member, "이 회의록 정리해줘", helper_id=helper_id)
        job_id = conversation_jobs.start_default_ai_job(conn, conv_id, member)
        with patch("hair_platform.llm.call_llm", return_value="답") as plain, \
                patch("hair_platform.llm.call_llm_with_tools", return_value="답") as tools:
            conversation_jobs.run_default_ai_job(conn, job_id, conv_id, member)
        return (plain if plain.call_count else tools).call_args[0][2]

    assert "[내 도우미 「회의록 정리」" in run(hid) and "결정·할 일·담당자" in run(hid)
    assert "[내 도우미" not in run(None)


def test_share_request_promote_and_reset(client_and_conn):
    client, conn = client_and_conn
    _login(client, "member1", "memberpass")
    hid = _make(client)
    assert client.post(f"/api/my-helpers/{hid}/share").status_code == 200
    admin, member = _uid(conn, "admin1"), _uid(conn, "member1")
    assert [i for i in inbox.get_inbox(conn, admin, "admin") if i["type"] == "helper_share_request"]
    assert not [i for i in inbox.get_inbox(conn, member, "member") if i["type"] == "helper_share_request"]
    assert client.post(f"/api/helpers/{hid}/promote").status_code == 403  # admin만
    _login(client, "admin1", "adminpass")
    r = client.post(f"/api/helpers/{hid}/promote")
    assert r.status_code == 200
    agent = conn.execute("SELECT role_name, status FROM agent_pool WHERE id = ?", (r.json()["agent_id"],)).fetchone()
    assert agent["role_name"] == "회의록 정리" and agent["status"] == "pending_onboarding"
    assert client.post(f"/api/helpers/{hid}/promote").status_code == 400  # 이미 만들었다
    data_admin.reset_to_factory_state(conn)
    assert conn.execute("SELECT COUNT(*) FROM personal_helpers").fetchone()[0] == 0
