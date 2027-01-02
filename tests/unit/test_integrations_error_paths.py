"""연동 설정 API(`routes_integrations.py`)의 예외 → HTTP 상태코드 매핑 분기 + 관리자 전용 조회 엔드포인트 — 기술 부채
우선순위 분석(2026-12-14)에서 실측 커버리지로 확인한, 한 번도 admin으로 호출되거나 실패 경로를 거친 적 없는 지점들.

`/api/inbound/{trigger_id}`(외부 웹훅 수신)의 413/400/429 분기는 raw 커버리지에선 미실행으로 보이지만
`test_phase162_capacity_inbound_actions.py`가 이미 상태 코드를 직접 단언하며 실행시킨다 — `await
run_in_threadpool(...)`를 쓰는 async 엔드포인트라 coverage.py가 그 실행을 추적하지 못하는 계측 사각지대일 뿐이다
(이 세션에서 `browser_play.py`의 서브프로세스 격리와 같은 종류로 확인). 그래서 여기서는 다시 테스트하지 않는다."""

from __future__ import annotations

from unittest.mock import patch

import pytest

from hair_platform import calendar_feeds


def _login(client, username, password):
    r = client.post("/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    return r


def _uid(conn, name):
    return conn.execute("SELECT id FROM users WHERE username = ?", (name,)).fetchone()[0]


# ------------------------------------------------------------------ admin 전용 단순 조회 — 한 번도 admin으로 호출된 적 없음


def test_admin_only_read_endpoints_work_for_admin(client_and_conn):
    client, _conn = client_and_conn
    _login(client, "admin1", "adminpass")
    for path in (
        "/api/data-connections",
        "/api/calendar-feeds",
        "/api/admin/connection-status",
        "/api/admin/system-status",
        "/api/admin/code-run-status",
        "/api/admin/worker-status",
        "/api/admin/config-check",
        "/api/integrations/notify",
        "/api/pipeline-schedules",
    ):
        assert client.get(path).status_code == 200, path


def test_config_check_apply_works_for_admin(client_and_conn):
    client, _conn = client_and_conn
    _login(client, "admin1", "adminpass")
    assert client.post("/api/admin/config-check/apply", json={"item_ids": []}).status_code == 200


# ------------------------------------------------------------------ API 키


def test_create_api_key_empty_name(client_and_conn):
    client, _conn = client_and_conn
    _login(client, "member1", "memberpass")
    r = client.post("/api/api-keys", json={"name": "  "})
    assert r.status_code == 400
    assert r.json()["detail"] == "키 이름을 입력하세요"


def test_revoke_api_key_not_found(client_and_conn):
    client, _conn = client_and_conn
    _login(client, "member1", "memberpass")
    assert client.delete("/api/api-keys/999999").status_code == 404


# ------------------------------------------------------------------ 코드 저장소


def test_set_code_repository_active_not_found(client_and_conn):
    client, _conn = client_and_conn
    _login(client, "admin1", "adminpass")
    assert client.patch("/api/code-repositories/999999", json={"is_active": False}).status_code == 404


# ------------------------------------------------------------------ 사내 DB 조회 연동


def test_register_data_connection_invalid_name(client_and_conn):
    client, _conn = client_and_conn
    _login(client, "admin1", "adminpass")
    r = client.post("/api/data-connections", json={"name": "!!!", "kind": "sqlite", "target": "x.db"})
    assert r.status_code == 400


def test_set_data_connection_active_not_found(client_and_conn):
    client, _conn = client_and_conn
    _login(client, "admin1", "adminpass")
    assert client.patch("/api/data-connections/999999", json={"is_active": False}).status_code == 404


# ------------------------------------------------------------------ 메일 수신함


def test_register_mail_inbox_invalid_name(client_and_conn):
    client, _conn = client_and_conn
    _login(client, "admin1", "adminpass")
    r = client.post("/api/mail-inboxes", json={"name": "!!!", "host": "imap.example.com",
                                                "username": "a", "password_env": "HAIR_MAIL_X_PASSWORD"})
    assert r.status_code == 400


def test_update_mail_inbox_not_found(client_and_conn):
    client, _conn = client_and_conn
    _login(client, "admin1", "adminpass")
    assert client.patch("/api/mail-inboxes/999999", json={"is_active": False}).status_code == 404


# ------------------------------------------------------------------ 캘린더 읽기


@pytest.fixture
def ics_file(tmp_path):
    p = tmp_path / "team.ics"
    p.write_text("\r\n".join(["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//test//KO", "END:VCALENDAR", ""]),
                 encoding="utf-8")
    return str(p)


def test_register_calendar_feed_invalid_name(client_and_conn, ics_file):
    client, _conn = client_and_conn
    _login(client, "admin1", "adminpass")
    r = client.post("/api/calendar-feeds", json={"name": "!!!", "source_kind": "file", "source": ics_file})
    assert r.status_code == 400


def test_update_calendar_feed_not_found(client_and_conn):
    client, _conn = client_and_conn
    _login(client, "admin1", "adminpass")
    assert client.patch("/api/calendar-feeds/999999", json={"is_active": False}).status_code == 404


def test_update_calendar_feed_invalid_visibility(client_and_conn, ics_file):
    client, conn = client_and_conn
    calendar_feeds.ensure_schema(conn)
    fid = calendar_feeds.register(conn, _uid(conn, "admin1"), "team", "file", ics_file)["id"]
    _login(client, "admin1", "adminpass")
    r = client.patch(f"/api/calendar-feeds/{fid}", json={"visibility": "nobody"})
    assert r.status_code == 400


# ------------------------------------------------------------------ 외부 알림 — 테스트 발송 엔드포인트(한 번도 호출된 적 없음)


def test_notify_test_without_config_rejected(client_and_conn):
    client, _conn = client_and_conn
    _login(client, "admin1", "adminpass")
    r = client.post("/api/integrations/notify/test")
    assert r.status_code == 400
    assert r.json()["detail"] == "먼저 웹훅 URL이나 메일 수신자를 저장하세요"


def test_notify_test_sends_to_configured_webhook_and_email(client_and_conn):
    client, conn = client_and_conn
    _login(client, "admin1", "adminpass")
    assert client.put("/api/integrations/notify", json={
        "webhook_url": "https://hooks.example.com/x", "events": [], "emails": ["a@example.com"],
    }).status_code == 200
    from hair_platform import integrations

    with patch.object(integrations, "send_webhook", return_value=(True, None)) as wh, \
         patch.object(integrations, "send_email", return_value=(True, None)) as em:
        r = client.post("/api/integrations/notify/test")
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is True and body["channels"] == {"webhook": True, "email": True}
    assert wh.call_count == 1 and em.call_count == 1


def test_notify_test_reports_channel_failure(client_and_conn):
    client, _conn = client_and_conn
    _login(client, "admin1", "adminpass")
    client.put("/api/integrations/notify", json={"webhook_url": "https://hooks.example.com/x", "events": [], "emails": []})
    from hair_platform import integrations

    with patch.object(integrations, "send_webhook", return_value=(False, "연결 거부")):
        r = client.post("/api/integrations/notify/test")
    assert r.status_code == 200
    assert r.json()["ok"] is False and "웹훅: 연결 거부" in r.json()["error"]


# ------------------------------------------------------------------ 웹훅 SSRF(실측 보안 리뷰, 2027-01-02)
# 저장 시점엔 리터럴 IP만 막는다(도메인 이름의 실제 DNS 판정은 발송 직전에만 — 테스트에선 항상 mock돼
# 실행 안 됨, `integrations.py`의 `_is_ssrf_unsafe_host` 주석 참고).


@pytest.mark.parametrize("bad_url", [
    "http://169.254.169.254/latest/meta-data/iam/security-credentials/",  # 클라우드 메타데이터
    "http://127.0.0.1:8000/admin",  # 루프백
    "http://10.0.0.5/internal",  # 사설망
    "http://[::1]/x",  # IPv6 루프백
])
def test_notify_webhook_rejects_literal_private_ip(client_and_conn, bad_url):
    client, _conn = client_and_conn
    _login(client, "admin1", "adminpass")
    r = client.put("/api/integrations/notify", json={"webhook_url": bad_url, "events": [], "emails": []})
    assert r.status_code == 400, r.text
    assert "사설망" in r.json()["detail"]


def test_notify_webhook_accepts_public_looking_domain(client_and_conn):
    """도메인 이름은 저장 시점엔 DNS를 하지 않으므로(테스트 환경이 외부 네트워크에 의존하지
    않게) 리터럴 IP가 아니면 그대로 저장된다 — 실제 위험 판정은 발송 시점(`send_webhook`)의 몫."""
    client, _conn = client_and_conn
    _login(client, "admin1", "adminpass")
    r = client.put("/api/integrations/notify", json={"webhook_url": "https://hooks.example.com/x", "events": [], "emails": []})
    assert r.status_code == 200, r.text


def test_send_webhook_refuses_when_host_resolves_to_private_ip(monkeypatch):
    """도메인이 사설 IP로 풀리면(DNS rebinding 포함) 실제 발송을 막는다 — httpx.post는 아예 불리지
    않아야 한다."""
    from hair_platform import integrations

    monkeypatch.setattr(
        "socket.getaddrinfo",
        lambda host, *a, **kw: [(2, 1, 6, "", ("169.254.169.254", 0))],
    )

    def _must_not_call(*a, **kw):
        raise AssertionError("사설 IP로 풀렸는데도 httpx.post가 호출됐다")

    monkeypatch.setattr("httpx.post", _must_not_call)
    ok, err = integrations.send_webhook("https://attacker-controlled.example/x", "hello")
    assert ok is False
    assert err == "허용되지 않는 주소입니다"


# ------------------------------------------------------------------ 정기 실행·이벤트 트리거 — 존재하지 않는 id


def test_toggle_pipeline_schedule_not_found(client_and_conn):
    client, _conn = client_and_conn
    _login(client, "admin1", "adminpass")
    assert client.patch("/api/pipeline-schedules/999999", json={"active": True}).status_code == 404


def test_delete_pipeline_schedule_not_found(client_and_conn):
    client, _conn = client_and_conn
    _login(client, "admin1", "adminpass")
    assert client.delete("/api/pipeline-schedules/999999").status_code == 404


def test_toggle_automation_trigger_not_found(client_and_conn):
    client, _conn = client_and_conn
    _login(client, "admin1", "adminpass")
    assert client.patch("/api/automation-triggers/999999", json={"active": True}).status_code == 404


def test_delete_automation_trigger_not_found(client_and_conn):
    client, _conn = client_and_conn
    _login(client, "admin1", "adminpass")
    assert client.delete("/api/automation-triggers/999999").status_code == 404


def test_toggle_inbound_trigger_not_found(client_and_conn):
    client, _conn = client_and_conn
    _login(client, "admin1", "adminpass")
    assert client.patch("/api/inbound-triggers/999999", json={"active": True}).status_code == 404


def test_delete_inbound_trigger_not_found(client_and_conn):
    client, _conn = client_and_conn
    _login(client, "admin1", "adminpass")
    assert client.delete("/api/inbound-triggers/999999").status_code == 404


# ------------------------------------------------------------------ 결재 후 실행 동작


def test_put_stage_action_stage_not_found(client_and_conn):
    client, _conn = client_and_conn
    _login(client, "admin1", "adminpass")
    r = client.put("/api/pipeline-stages/999999/action", json={"kind": "email", "config": {}})
    assert r.status_code == 404


def test_delete_stage_action_not_found(client_and_conn):
    client, _conn = client_and_conn
    _login(client, "admin1", "adminpass")
    assert client.delete("/api/pipeline-stages/999999/action").status_code == 404
