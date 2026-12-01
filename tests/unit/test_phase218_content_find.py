"""내용으로 찾기(/api/find, 2026-11-30) — 각 목록과 같은 권한 안에서만 찾는다(rbac-permission-audit).

대화는 참가한 것만, 업무 요청은 admin·manager 전체·그 밖은 내가 냈거나 배정으로 이어진 것만, 결과물은 갤러리와 같은 기준.
"""

from __future__ import annotations

from hair_platform import conversations

WORD = "블루베리계획"


def _uid(conn, name):
    return conn.execute("SELECT id FROM users WHERE username = ?", (name,)).fetchone()[0]


def _login(client, name, pw):
    client.post("/logout")
    assert client.post("/login", json={"username": name, "password": pw}).status_code == 200


def _seed(conn):
    admin, member = _uid(conn, "admin1"), _uid(conn, "member1")
    mine = conversations.create_conversation(conn, member, "멤버 대화")["id"]
    other = conversations.create_conversation(conn, admin, "관리자 대화")["id"]
    for cid, who in ((mine, member), (other, admin)):
        conn.execute("INSERT INTO conversation_messages (conversation_id, author_type, author_id, content) VALUES (?, 'human', ?, ?)",
                     (cid, who, f"{WORD} 회의 메모 #{cid}"))
    b_member = conn.execute("INSERT INTO briefs (submitted_by, raw_text) VALUES (?, ?)", (member, f"멤버 요청 {WORD}")).lastrowid
    b_admin = conn.execute("INSERT INTO briefs (submitted_by, raw_text) VALUES (?, ?)", (admin, f"관리자 요청 {WORD}")).lastrowid
    t_admin = conn.execute("INSERT INTO tasks (brief_id, role_name) VALUES (?, '보고서 작성')", (b_admin,)).lastrowid
    conn.execute("INSERT INTO deliverables (task_id, author_type, author_id, content) VALUES (?, 'human', ?, ?)",
                 (t_admin, admin, f"결과 본문 {WORD} 끝"))
    conn.commit()
    return mine, other, b_member, b_admin


def test_member_finds_only_what_their_lists_show(client_and_conn):
    client, conn = client_and_conn
    mine, other, b_member, b_admin = _seed(conn)
    _login(client, "member1", "memberpass")
    r = client.get("/api/find", params={"q": WORD})
    assert r.status_code == 200
    d = r.json()
    assert [c["id"] for c in d["conversations"]] == [mine]  # 남의 대화는 없다
    assert [b["id"] for b in d["briefs"]] == [b_member]  # 관리자 요청은 배정으로 이어지지 않아 없다
    assert d["deliverables"] == []  # 참가하지 않은 할 일의 결과물은 없다
    assert WORD in d["conversations"][0]["snippet"]


def test_admin_finds_org_wide_briefs_and_deliverables(client_and_conn):
    client, conn = client_and_conn
    mine, other, b_member, b_admin = _seed(conn)
    _login(client, "admin1", "adminpass")
    d = client.get("/api/find", params={"q": WORD}).json()
    assert {b["id"] for b in d["briefs"]} == {b_member, b_admin}
    assert len(d["deliverables"]) == 1 and WORD in d["deliverables"][0]["snippet"]
    assert [c["id"] for c in d["conversations"]] == [other]  # 대화는 admin도 참가한 것만(대화 목록과 같다)


def test_viewer_can_search_and_short_or_wildcard_queries_match_nothing(client_and_conn):
    client, conn = client_and_conn
    _seed(conn)
    _login(client, "viewer1", "viewerpass")
    assert client.get("/api/find", params={"q": WORD}).status_code == 200
    _login(client, "admin1", "adminpass")
    short = client.get("/api/find", params={"q": "블"}).json()
    assert short["conversations"] == short["briefs"] == short["deliverables"] == []
    wild = client.get("/api/find", params={"q": "%%"}).json()  # %·_는 글자 그대로 — 전부 맞지 않는다
    assert wild["briefs"] == [] and wild["deliverables"] == []


def test_requires_login(client_and_conn):
    client, _ = client_and_conn
    client.post("/logout")
    assert client.get("/api/find", params={"q": WORD}).status_code == 401
