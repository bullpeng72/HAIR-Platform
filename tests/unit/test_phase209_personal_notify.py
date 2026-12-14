"""개인 알림 — 내 인박스의 일을 내 메일로(2026-11-30, AI Native 재분석 Phase B)."""

from __future__ import annotations

from datetime import datetime
from unittest.mock import patch

import pytest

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


@pytest.mark.parametrize(
    "item,expected",
    [
        ({"type": "human_step", "template_name": "현장 확인", "stage_name": "접수"},
         ["👤 내가 할 단계: 현장 확인 · 접수"]),
        ({"type": "human_step", "template_name": "현장 확인", "stage_name": "접수", "overdue": True, "due_at": "2026-01-01"},
         ["👤 내가 할 단계: 현장 확인 · 접수", "기한 지남(2026-01-01)"]),
        ({"type": "human_step_escalated", "template_name": "현장 확인", "stage_name": "접수", "assignee_name": "김철수"},
         ["⏰", "현장 확인 · 접수", "김철수님 작업"]),
        ({"type": "approval_pending", "role_name": "번역"}, ["✋ 결재 대기: 번역"]),
        ({"type": "pipeline_completed", "template_name": "번역 파이프라인", "role_name": "번역"},
         ["✅ 실행 완료: 번역 파이프라인 · 번역"]),
        ({"type": "pipeline_failed", "template_name": "번역 파이프라인", "role_name": "번역"},
         ["❌ 실행 실패: 번역 파이프라인 · 번역"]),
        ({"type": "execution_failed", "template_name": "번역 파이프라인", "role_name": "번역"},
         ["❌ 실행 실패: 번역 파이프라인 · 번역"]),
        ({"type": "pipeline_waiting", "template_name": "번역 파이프라인", "role_name": "번역"},
         ["🕐 사람 단계 대기: 번역 파이프라인 · 번역"]),
        ({"type": "assigned_to_me", "role_name": "번역"}, ["📌 새로 맡은 일: 번역"]),
        ({"type": "due_soon", "role_name": "번역", "due_date": "2026-01-05"},
         ["📅 기한 다가옴: 번역 (2026-01-05)"]),
        ({"type": "due_soon", "role_name": "번역", "due_date": "2026-01-05", "overdue": True},
         ["📅 기한 지남: 번역 (2026-01-05)"]),
        ({"type": "knowledge_candidates", "count": 2, "candidates": [{"template_name": "T1"}, {"template_name": "T2"}]},
         ["💡 지식으로 남길 만한 결과 2건", "T1, T2"]),
        ({"type": "knowledge_review_due", "count": 1, "documents": [{"filename": "doc.pdf"}]},
         ["📚 검토할 때가 된 지식 문서 1건", "doc.pdf"]),
        ({"type": "helper_share_request", "name": "요약 도우미", "owner_name": "박영희"},
         ["🤝 함께 쓰자는 도우미: 요약 도우미", "박영희님"]),
        ({"type": "personnel_confirm", "kind_label": "부서 이동", "target": "김철수", "requester": "박영희"},
         ["🪪 확인할 인사 발령: 부서 이동", "김철수(박영희님)"]),
        ({"type": "personnel_failed", "kind_label": "부서 이동", "target": "김철수"},
         ["⚠️ 적용하지 못한 인사 발령: 부서 이동", "김철수"]),
        ({"type": "head_without_role", "person": "김철수", "unit": "영업팀"},
         ["🪪 결재 권한이 없는 부서장: 김철수(영업팀)"]),
        ({"type": "result_confirm", "brief_title": "분기 보고서"},
         ["✅ 결과가 나왔습니다 — 확인해 주세요: 분기 보고서"]),
        ({"type": "change_requested", "role_name": "번역", "reason": "용어 통일 필요"},
         ["↩ 고쳐 달라는 요청: 번역", "용어 통일 필요"]),
        ({"type": "agent_without_owner", "agents": ["교정-1", "교정-2"]},
         ["🤖 책임자가 없어진 에이전트:", "교정-1, 교정-2"]),
        ({"type": "retired_account", "person": "김철수"},
         ["🔒 퇴사했는데 켜져 있는 계정: 김철수"]),
        ({"type": "agent_change_request", "agent_name": "교정-1", "summary": "도구 추가", "requester": "박영희"},
         ["🔐 에이전트 변경 확인: 교정-1", "도구 추가", "박영희님 요청"]),
        ({"type": "agent_change_worse", "role_name": "교정-1", "kind_label": "자율 등급", "note": "오류 증가"},
         ["📉 바꾼 뒤 나빠진 에이전트: 교정-1", "자율 등급 변경(오류 증가)"]),
        ({"type": "experiment_ready", "template_name": "A/B 비교", "verdict": "B안 채택"},
         ["🧪 비교 실행 판정: A/B 비교", "B안 채택"]),
        ({"type": "run_deadline_risk", "template_name": "분기 보고", "role_name": "집계",
          "deadline_kind": "목표일", "deadline": "2026-01-10"},
         ["⏳ 기한 안에 못 끝날 수 있음: 분기 보고 · 집계", "목표일 2026-01-10"]),
        ({"type": "run_deadline_risk", "template_name": "분기 보고", "role_name": "집계",
          "deadline_kind": "목표일", "deadline": "2026-01-10", "overdue": True, "expected_finish": "2026-01-12"},
         ["⏳ 기한 지남: 분기 보고 · 집계", "예상 완료 2026-01-12"]),
        ({"type": "process_weekly", "week": "2026-W01", "processes": ["P1", "P2"]},
         ["📊 이번 주 프로세스 요약(2026-W01)", "맡은 프로세스 2개"]),
        ({"type": "guide_changed", "template_name": "번역 안내서"},
         ["📘 업무 안내서 바뀜: 번역 안내서"]),
        ({"type": "process_attention", "template_name": "번역 프로세스"},
         ["🧭 내가 맡은 프로세스 확인: 번역 프로세스"]),
        ({"type": "mystery_type_xyz"}, ["• mystery_type_xyz"]),
    ],
)
def test_item_line_covers_every_notification_type(item, expected):
    """`item_line()`의 27개 분기 전부 — 실제 알림 발생까지 기다리지 않고 각 타입의 필드 이름·문구를 직접 검증한다
    (2026-12-14 — 실측 커버리지에서 절반 가까이가 어떤 테스트에서도 실행된 적이 없었던 게 드러남)."""
    line = personal_notify.item_line(item)
    for s in expected:
        assert s in line
