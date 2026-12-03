"""개인 알림 — 내 인박스의 일을 내 메일로(2026-11-30, AI Native 재분석 Phase B)."""

from __future__ import annotations

from datetime import datetime
from unittest.mock import patch

from hair_platform import personal_notify, execution_graph
from hair_platform import pipeline_runtime as pr

SMTP = {"host": "smtp.example.com", "port": 587, "ssl": False, "user": "", "password": "", "sender": "hair@example.com"}


def _uid(conn, name):
    return conn.execute("SELECT id FROM users WHERE username = ?", (name,)).fetchone()[0]


def _human_step(conn, assignee):
    admin = _uid(conn, "admin1")
    tid = pr.create_pipeline_template(conn, admin, "개인 알림 프로세스")
    hs = pr.add_stage(conn, admin, tid, "현장 확인", "human", [])
    pr.update_stage(conn, admin, hs, instructions="비밀 지시문 — 메일에 나오면 안 됨", human_assignee_user_id=assignee)
    b = conn.execute("INSERT INTO briefs (submitted_by, raw_text) VALUES (?, '알림 요청')", (admin,)).lastrowid
    task = conn.execute("INSERT INTO tasks (brief_id, role_name) VALUES (?, '확인')", (b,)).lastrowid
    conn.commit()
    run_id = pr.start_pipeline_run(conn, admin, tid, task)
    execution_graph.continue_pipeline_graph_job(conn, run_id, admin)
    return conn.execute("SELECT id FROM human_step_tasks WHERE pipeline_run_id = ?", (run_id,)).fetchone()[0]


def test_settings_validation_and_privacy(client_and_conn):
    client, conn = client_and_conn
    client.post("/login", json={"username": "member1", "password": "memberpass"})
    p = client.get("/api/me/notifications").json()
    assert p["mode"] == "off" and p["email"] == "" and "human_step" in p["available"]
    bad = [({"email": "not-an-email", "mode": "instant", "categories": ["human_step"]}, "메일 주소 형식"),
           ({"email": "", "mode": "instant", "categories": ["human_step"]}, "메일 주소가 필요"),
           ({"email": "m1@example.com", "mode": "instant", "categories": []}, "하나 이상"),
           ({"email": "m1@example.com", "mode": "weekly", "categories": ["human_step"]}, "받는 방식")]
    for body, text in bad:
        r = client.put("/api/me/notifications", json=body)
        assert r.status_code == 400 and text in r.json()["detail"], body
    r = client.put("/api/me/notifications", json={"email": " m1@example.com ", "mode": "instant", "categories": ["human_step", "nope"]})
    assert r.status_code == 200 and r.json()["categories"] == ["human_step"] and r.json()["email"] == "m1@example.com"
    client.post("/login", json={"username": "manager1", "password": "managerpass"})
    users = client.get("/api/users").json()
    assert all("email" not in u for u in users)  # 다른 사람에게 메일 주소가 보이지 않는다
    assert client.get("/api/me/notifications").json()["email"] == ""  # 본인 것만


def test_instant_mail_once_per_new_item_without_backlog(client_and_conn):
    client, conn = client_and_conn
    member = _uid(conn, "member1")
    first = _human_step(conn, member)  # 켜기 전부터 있던 일 — 보내지 않는다
    client.post("/login", json={"username": "member1", "password": "memberpass"})
    assert client.put("/api/me/notifications", json={"email": "m1@example.com", "mode": "instant",
                                                     "categories": ["human_step"]}).status_code == 200
    sent: list[tuple] = []
    with patch("hair_platform.integrations.smtp_settings", return_value=SMTP), \
         patch("hair_platform.integrations.send_email", side_effect=lambda to, subj, body: (sent.append((to, subj, body)), (True, None))[1]):
        assert personal_notify.run(conn) == 0  # 밀린 알림 없음
        second = _human_step(conn, member)
        assert personal_notify.run(conn) == 1
        assert personal_notify.run(conn) == 0  # 같은 일은 한 번만
        to, subj, body = sent[-1]
        assert to == ["m1@example.com"] and "내가 할 단계" in subj and "현장 확인" in body
        assert "비밀 지시문" not in body  # 지시문·결과물은 메일에 넣지 않는다
        conn.execute("UPDATE human_step_tasks SET due_at = datetime('now', '-1 hour') WHERE id = ?", (second,))
        conn.commit()
        assert personal_notify.run(conn) == 1 and "기한 지남" in sent[-1][2]  # 기한이 지나면 다시
    assert first != second
    assert client.get("/api/me/notifications").json()["last_sent_at"]


def test_daily_digest_once_after_8am_and_nothing_without_smtp(client_and_conn):
    client, conn = client_and_conn
    member = _uid(conn, "member1")
    _human_step(conn, member)
    client.post("/login", json={"username": "member1", "password": "memberpass"})
    client.put("/api/me/notifications", json={"email": "m1@example.com", "mode": "daily", "categories": ["human_step"]})
    sent: list[tuple] = []
    fake = lambda to, subj, body: (sent.append((to, subj, body)), (True, None))[1]  # noqa: E731
    assert personal_notify.run(conn) == 0  # SMTP 설정이 없으면 아무것도 안 한다
    with patch("hair_platform.integrations.smtp_settings", return_value=SMTP), patch("hair_platform.integrations.send_email", side_effect=fake):
        assert personal_notify.run(conn, now=datetime(2026, 12, 1, 7, 30)) == 0  # 8시 전
        assert personal_notify.run(conn, now=datetime(2026, 12, 1, 8, 5)) == 1  # 지금 남은 일 요약(켜기 전 일도 포함)
        assert "오늘 확인할 일 1건" in sent[-1][1]
        assert personal_notify.run(conn, now=datetime(2026, 12, 1, 15, 0)) == 0  # 하루 한 번
        assert personal_notify.run(conn, now=datetime(2026, 12, 2, 8, 0)) == 1
    with patch("hair_platform.integrations.smtp_settings", return_value=SMTP), \
         patch("hair_platform.integrations.send_email", return_value=(False, "연결 거부")):
        assert client.post("/api/me/notifications/test").status_code == 400
        personal_notify.run(conn, now=datetime(2026, 12, 3, 9, 0))
    assert client.get("/api/me/notifications").json()["last_error"] == "연결 거부"  # 실패하면 설정 화면에 보인다
    assert client.put("/api/me/notifications", json={"email": "m1@example.com", "mode": "off", "categories": []}).status_code == 200
    with patch("hair_platform.integrations.smtp_settings", return_value=SMTP), patch("hair_platform.integrations.send_email", side_effect=fake):
        assert personal_notify.run(conn, now=datetime(2026, 12, 4, 9, 0)) == 0  # 끄면 안 보낸다
