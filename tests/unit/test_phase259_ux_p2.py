"""(2026-12-07, 사용자 요청 "P2 개선 아이템 우선순위대로") — UX 개선 P2.

- P2-10 디자인 시스템: 인라인 style은 늘지 않는다(줄기만 — 줄이면 상한도 낮춘다), 화면이 쓰는 u-* 클래스는 모두 정의돼 있다.
- P2-11 접근성: 브라우저 `prompt()`를 쓰지 않는다(이름 붙은 입력 창 `textInputModal`).
- P2-12 역할별 첫날 점검표: 매니저·관리자 할 일이 기록으로 체크된다.
- P2-13 사용 경험 지표: 첫 결과까지·결재 대기·재작업률·화면 사용(날·화면·역할 합계만).
"""

from __future__ import annotations

import pathlib
import re

from hair_platform import onboarding, ux_metrics

ASSETS = pathlib.Path(__file__).resolve().parents[2] / "src/hair_platform/webui_assets"
JS = "\n".join(p.read_text() for p in sorted((ASSETS / "js").glob("*.js")))
CSS = (ASSETS / "app.css").read_text()
INLINE_STYLE_CEILING = 113  # 2026-12-07: 415 → 184, 2026-12-09: → 114, 2026-12-29: → 113. 더 줄이면 이 값도 낮춘다(늘리지 않는다).


def _uid(conn, name):
    return conn.execute("SELECT id FROM users WHERE username = ?", (name,)).fetchone()[0]


def test_inline_styles_only_go_down():
    count = JS.count('style="')
    assert count <= INLINE_STYLE_CEILING, f"인라인 style {count}개 — u-* 클래스나 app.css를 쓰세요"


def test_every_utility_class_used_is_defined():
    used = {c for attr in re.findall(r'class="([^"]*)"', JS) for c in attr.split() if c.startswith("u-")}
    defined = set(re.findall(r"\.(u-[a-z0-9-]+)\s*\{", CSS))
    assert used and used <= defined, sorted(used - defined)


def test_utilities_never_beat_hiding():
    """화면 탭·JS가 숨긴 것은 숨은 채로(2026-12-07 — u-grid의 !important가 숨긴 구역을 다시 보이게 했다): 표시 유틸리티는
    !important 없이, hidden·.section-off 규칙은 유틸리티보다 뒤에."""
    assert re.search(r"\.u-block \{ display: block; \}", CSS) and re.search(r"\.u-grid \{ display: grid; \}", CSS)
    last_utility = max(m.start() for m in re.finditer(r"\n\.u-[a-z0-9-]+ \{", CSS))
    assert CSS.rindex("[hidden], .section-off { display: none !important; }") > last_utility


def test_no_browser_prompt_dialogs():
    code = "\n".join(ln for ln in JS.splitlines() if not ln.lstrip().startswith("//"))
    assert not re.search(r"(?<![A-Za-z_.])(?:window\.)?prompt\(\s*[\"']", code)
    assert "function textInputModal" in JS and 'role="dialog"' in JS


def test_role_steps_tick_from_records(client_and_conn):
    _client, conn = client_and_conn
    manager, admin, member = _uid(conn, "manager1"), _uid(conn, "admin1"), _uid(conn, "member1")
    assert onboarding.role_steps(conn, member, "member") == []
    steps = {s["key"]: s for s in onboarding.role_steps(conn, manager, "manager")}
    assert set(steps) == {"team", "assign", "approve", "pipeline"} and not steps["approve"]["done"]
    conn.execute("INSERT INTO approvals (requested_by, subject_type, subject_id, status, approved_by) "
                 "VALUES (?, 'deliverable', 1, 'approved', ?)", (member, manager))
    conn.commit()
    assert {s["key"]: s for s in onboarding.role_steps(conn, manager, "manager")}["approve"]["done"]
    admin_steps = {s["key"] for s in onboarding.role_steps(conn, admin, "admin")}
    assert admin_steps == {"model", "users", "policy", "notify"}
    assert all(s["go"] for s in onboarding.role_steps(conn, admin, "admin"))


def test_getting_started_api_returns_role_steps(client_and_conn):
    client, _conn = client_and_conn
    assert client.post("/login", json={"username": "manager1", "password": "managerpass"}).status_code == 200
    body = client.get("/api/me/getting-started").json()
    assert {"asked", "delegated", "steps"} <= set(body) and len(body["steps"]) == 4
    assert client.post("/login", json={"username": "member1", "password": "memberpass"}).status_code == 200
    assert "steps" not in client.get("/api/me/getting-started").json()


def test_ux_metrics_first_result_approval_wait_and_rework(client_and_conn):
    _client, conn = client_and_conn
    member, admin = _uid(conn, "member1"), _uid(conn, "admin1")
    bid = conn.execute("INSERT INTO briefs (submitted_by, raw_text, created_at) VALUES (?, 'UX 지표', datetime('now', '-3 hours'))",
                       (member,)).lastrowid
    t = conn.execute("INSERT INTO tasks (brief_id, role_name) VALUES (?, '보고서')", (bid,)).lastrowid
    conn.execute("INSERT INTO deliverables (task_id, author_type, author_id, content, status, created_at) "
                 "VALUES (?, 'agent', 1, '초안', 'rejected', datetime('now', '-1 hours'))", (t,))
    a = conn.execute("INSERT INTO approvals (requested_by, subject_type, subject_id, status, approved_by, pending_since) "
                     "VALUES (?, 'deliverable', 1, 'rejected', ?, datetime('now', '-4 hours'))", (member, admin)).lastrowid
    conn.execute("INSERT INTO audit_log (actor_id, action, subject_type, subject_id) VALUES (?, 'approval_rejected', 'approval', ?)",
                 (admin, a))
    conn.execute("INSERT INTO approvals (requested_by, subject_type, subject_id, status, pending_since) "
                 "VALUES (?, 'deliverable', 2, 'pending', datetime('now', '-3 days'))", (member,))
    conn.commit()
    r = ux_metrics.report(conn, 30)
    assert r["first_result"]["n"] >= 1 and 1.5 <= r["first_result"]["median_hours"] <= 2.5
    assert r["approval"]["n"] >= 1 and r["approval"]["waiting_over_2_days"] >= 1
    assert r["rework"]["rejected"] >= 1 and r["rework"]["rate"] > 0


def test_screen_views_keep_only_counts_and_api_is_guarded(client_and_conn):
    client, conn = client_and_conn
    assert client.post("/login", json={"username": "member1", "password": "memberpass"}).status_code == 200
    assert client.post("/api/ux/screen-view", json={"screen": "home"}).status_code == 204
    assert client.post("/api/ux/screen-view", json={"screen": "home"}).status_code == 204
    assert client.post("/api/ux/screen-view", json={"screen": "<script>"}).status_code == 204  # 버려진다
    assert client.get("/api/admin/ux-metrics").status_code == 403
    cols = [r[1] for r in conn.execute("PRAGMA table_info(ui_screen_views)")]
    assert "user_id" not in cols  # 누가 열었는지는 남기지 않는다
    assert conn.execute("SELECT views FROM ui_screen_views WHERE screen = 'home' AND role = 'member'").fetchone()[0] == 2
    assert conn.execute("SELECT COUNT(*) FROM ui_screen_views WHERE screen LIKE '%script%'").fetchone()[0] == 0
    assert client.post("/login", json={"username": "admin1", "password": "adminpass"}).status_code == 200
    screens = {s["screen"]: s for s in client.get("/api/admin/ux-metrics").json()["screens"]}
    assert screens["home"]["member"] == 2
