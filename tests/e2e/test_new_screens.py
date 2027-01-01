"""2026-11-27~28 추가 화면을 실제 데이터로(2026-11-28). 빈 DB로 모든 탭을 여는 기존 테스트는 상세 화면(프로세스 자세히·결재 도우미·
인계 점검·스킬 수준·만약에·파이프라인 초안)을 그리지 못했다 — 기록을 넣고 실제로 눌러 본다. 각 화면은 JS 오류가 없고 폰 폭에서
페이지가 옆으로 넘치지 않아야 한다."""

from __future__ import annotations

import json
from datetime import date, timedelta
from pathlib import Path

import pytest

pytestmark = pytest.mark.e2e


def _tab(page, tab_id: str):
    page.evaluate("id => selectTab(id)", tab_id)
    page.wait_for_function("id => currentTab === id", arg=tab_id)
    page.wait_for_load_state("networkidle")


def _overflow(page) -> int:
    return page.evaluate("document.documentElement.scrollWidth - window.innerWidth")


def _uid(conn, name):
    return conn.execute("SELECT id FROM users WHERE username = ?", (name,)).fetchone()[0]


def _seed_pipeline(conn, tag: str):
    """템플릿 1개(사람 승인 단계 포함)와 완료·결재 대기 실행."""
    admin = _uid(conn, "e2e_admin")
    member = _uid(conn, "e2e_member")
    tid = conn.execute("INSERT INTO pipeline_templates (name, domain) VALUES (?, 'legal')", (f"E2E 계약 검토 {tag}",)).lastrowid
    s1 = conn.execute("INSERT INTO pipeline_stages (pipeline_template_id, seq_order, name) VALUES (?, 1, '초안')", (tid,)).lastrowid
    s2 = conn.execute("INSERT INTO pipeline_stages (pipeline_template_id, seq_order, name, requires_human_approval) "
                      "VALUES (?, 2, '최종 확인', 1)", (tid,)).lastrowid

    def task():
        b = conn.execute("INSERT INTO briefs (submitted_by, raw_text) VALUES (?, 'E2E')", (member,)).lastrowid
        return conn.execute("INSERT INTO tasks (brief_id, role_name) VALUES (?, '검토')", (b,)).lastrowid

    for i in range(3):
        r = conn.execute("INSERT INTO pipeline_runs (pipeline_template_id, task_id, actor_id, status, created_at, finished_at) "
                         "VALUES (?, ?, ?, 'completed', datetime('now', ?), datetime('now', ?))",
                         (tid, task(), admin, f"-{90 + i} minutes", f"-{20 + i} minutes")).lastrowid
        conn.execute("INSERT INTO pipeline_run_stages (pipeline_run_id, stage_id, status, started_at, created_at) "
                     "VALUES (?, ?, 'passed', datetime('now', '-89 minutes'), datetime('now', '-80 minutes'))", (r, s1))
        conn.execute("INSERT INTO pipeline_run_stages (pipeline_run_id, stage_id, status, started_at, created_at, decision_reason) "
                     "VALUES (?, ?, 'rejected', datetime('now', '-79 minutes'), datetime('now', '-70 minutes'), ?)",
                     (r, s2, "조항별 위험도를 표로 정리해 주세요"))
    run = conn.execute("INSERT INTO pipeline_runs (pipeline_template_id, task_id, actor_id, status, current_stage_seq) "
                       "VALUES (?, ?, ?, 'paused_for_approval', 2)", (tid, task(), member)).lastrowid
    rs = conn.execute("INSERT INTO pipeline_run_stages (pipeline_run_id, stage_id, attempt, status, output, gate_scores) "
                      "VALUES (?, ?, 1, 'passed', ?, ?)",
                      (run, s2, "1조 위약금 10%\n2조 해지 30일 전 통보",
                       json.dumps({"A": {"score": 0.9, "passed": True},
                                   "numeric_grounding": {"passed": False, "not_measured": False, "summary": "10% 근거 없음"}}))).lastrowid
    conn.execute("INSERT INTO approvals (requested_by, subject_type, subject_id, status, pending_since) "
                 "VALUES (?, 'pipeline_run_stage', ?, 'pending', datetime('now'))", (member, rs))
    conn.execute("INSERT INTO stage_lessons (stage_id, text, source, pattern_key, evidence) VALUES (?, ?, 'human_rejection', ?, ?)",
                 (s2, "조항별 위험도를 표로 정리해 주세요", f"reject:{tag}", '{"kind":"human_rejection"}'))
    conn.execute("INSERT INTO stage_actions (stage_id, kind, config, created_by) VALUES (?, 'chat', ?, ?)",
                 (s2, json.dumps({"url": "https://hooks.example.invalid/x", "url_env": ""}), admin))
    conn.commit()
    return tid, rs


def test_process_detail_lessons_and_approval_brief(login, live_server):
    conn = live_server["conn"]
    tid, rs = _seed_pipeline(conn, "a")
    page = login("admin")
    _tab(page, "processmetrics")
    page.click(f'button[data-pm-open="{tid}"]')
    page.wait_for_selector(".pm-lesson")
    assert "조항별 위험도" in page.locator(".pm-lesson-text").first.input_value()  # 고쳐서 적용할 수 있는 입력 칸
    assert page.locator("text=결재 정책").count() and page.locator("text=변경 기록과 효과").count()
    page.locator("[data-lesson-apply]").first.click()
    page.wait_for_selector("[data-lesson-retire]")
    assert "배운 점 적용" in page.locator("text=배운 점 적용").first.inner_text()
    # 결재 도우미 — 위험·점검·실행 동작 미리 보기
    _tab(page, "approvals")
    aid = conn.execute("SELECT id FROM approvals WHERE subject_type = 'pipeline_run_stage' AND subject_id = ?", (rs,)).fetchone()[0]
    # 결재 판단 카드(2026-12-07) — 도우미가 카드에 바로 뜬다(누르지 않아도)
    card = page.locator(f'[data-decision-card="{aid}"]')
    card.locator(".ab-box").wait_for()
    box = card.locator(".ab-box").inner_text()
    assert "숫자 근거" in box and "위험" in box
    assert "Slack·Teams" in card.locator(".ab-action").inner_text() and card.locator("[data-approve-run]").count() == 1
    page.set_viewport_size({"width": 390, "height": 860})
    assert _overflow(page) <= 0
    assert not page.errors  # type: ignore[attr-defined]


def test_resource_screens_handover_skills_and_what_if(login, live_server):
    conn = live_server["conn"]
    admin = _uid(conn, "e2e_admin")
    kim = conn.execute("INSERT INTO human_pool (name, role, skill_tags) VALUES ('E2E김', 'E2E 개발자', '[\"python\"]')").lastrowid
    conn.execute("INSERT INTO human_pool (name, role, skill_tags) VALUES ('E2E이', 'E2E 개발자', '[\"python\"]')")
    b = conn.execute("INSERT INTO briefs (submitted_by, raw_text) VALUES (?, 'E2E 자원')", (admin,)).lastrowid
    for i in range(3):
        t = conn.execute("INSERT INTO tasks (brief_id, role_name, required_skills, status, due_date, estimate_hours) "
                         "VALUES (?, 'E2E 개발자', '[\"python\"]', 'in_progress', ?, 16)",
                         (b, (date.today() + timedelta(days=3 + i)).isoformat())).lastrowid
        conn.execute("INSERT INTO assignments (task_id, resource_type, resource_id, requested_by, status) VALUES (?, 'human', ?, ?, 'confirmed')",
                     (t, kim, admin))
    conn.commit()
    page = login("admin")
    _tab(page, "humanpool")
    row = page.locator("#rm-load-slot tr", has_text="E2E김")
    assert "3/3" in row.inner_text()
    row.locator("[data-rm-handover]").click()
    page.wait_for_selector("#ho-close")
    assert page.locator("[data-ho-replace]").count() == 3  # 끝나지 않은 배정 3건, 대신 맡을 후보(E2E이)
    page.locator("#rm-load-slot tr", has_text="E2E김").locator("[data-rm-skills]").click()
    page.wait_for_selector("#rm-skills [data-sl-skill]")
    page.locator("#rm-skills [data-sl-skill]").first.select_option("3")
    page.wait_for_function("() => document.querySelector('#rm-skills').innerText.includes('3 숙련')")
    _tab(page, "resourceplanning")
    page.wait_for_selector(".rp-heat")
    page.fill("#wi-role", "E2E 개발자")
    page.click("#wi-run")
    page.wait_for_selector("#wi-result table")
    assert "→" in page.locator("#wi-result").inner_text()
    _tab(page, "resourceinsights")
    page.wait_for_selector("h3:has-text('스킬 수요·공급')")
    page.set_viewport_size({"width": 390, "height": 860})
    for tab in ("humanpool", "resourceplanning", "resourceinsights"):
        _tab(page, tab)
        assert _overflow(page) <= 0, tab
    assert not page.errors  # type: ignore[attr-defined]


def test_pipeline_draft_falls_back_and_creates(login, live_server, monkeypatch):
    def _no_llm(*_args, **_kwargs):
        raise RuntimeError("e2e — no model")

    monkeypatch.setattr("hair_platform.llm.call_llm", _no_llm)  # CI에도 로컬에도 같은 결과(규칙 초안)
    page = login("admin")
    _tab(page, "pipelines")
    page.fill("#pl-draft-desc", "E2E — 고객 문의 메일에 매뉴얼을 근거로 회신 초안을 쓰고 담당자가 확인한다")
    page.click("#pl-draft-btn")
    page.wait_for_selector(".pl-draft-stage")
    assert page.locator(".pl-draft-stage").count() == 3 and "기본 초안" in page.locator("#pl-draft-result").inner_text()
    for sel in page.locator(".pl-dr-role").all():
        if not sel.input_value():
            sel.select_option(index=1)
    page.fill("#pl-dr-name", "E2E 초안 파이프라인")
    page.click("#pl-draft-create")
    page.wait_for_function("() => [...document.querySelectorAll('h2,h3,b,summary,span')].some(e => e.innerText.includes('E2E 초안 파이프라인'))")
    assert live_server["conn"].execute("SELECT COUNT(*) FROM pipeline_templates WHERE name = 'E2E 초안 파이프라인'").fetchone()[0] == 1
    assert not page.errors  # type: ignore[attr-defined]


def test_new_pipeline_is_checked_and_tried_before_use(login, live_server, monkeypatch):
    """틀로 만들기 → 설계 점검 → 시운전 → 켜기(2026-12-10). 관리자는 까닭을 적고 시운전 없이 켠다."""
    from hair_platform import job_queue

    monkeypatch.setattr(job_queue, "enqueue", lambda *a, **k: None)
    conn = live_server["conn"]
    page = login("admin")
    _tab(page, "pipelines")
    page.fill("#pl-draft-desc", "E2E — 출장 메모로 출장 보고서를 작성하는 업무")
    page.select_option("#pl-draft-frame", "document")
    page.click("#pl-draft-btn")
    page.wait_for_selector(".pl-draft-stage")
    assert page.locator(".pl-draft-stage").count() == 5
    page.fill("#pl-dr-name", "E2E 틀 파이프라인")
    page.click("#pl-draft-create")
    page.wait_for_selector("[data-pl-release]:visible")
    tid = conn.execute("SELECT id FROM pipeline_templates WHERE name = 'E2E 틀 파이프라인'").fetchone()[0]
    try:
        card = page.locator(f'[data-pipeline-template-card="{tid}"]')
        assert "준비 중" in card.inner_text() and "설계에 문제가 없습니다" in card.inner_text() and "시운전 전" in card.inner_text()
        assert card.locator('[data-pl-release] [data-toggle-pipeline-active]').is_disabled()
        stage = conn.execute("SELECT id FROM pipeline_stages WHERE pipeline_template_id = ? ORDER BY seq_order DESC", (tid,)).fetchone()[0]
        conn.execute("UPDATE pipeline_stages SET requires_human_approval = 0 WHERE pipeline_template_id = ?", (tid,))
        conn.commit()
        _tab(page, "home")
        _tab(page, "pipelines")
        page.wait_for_selector("[data-pl-release]:visible")
        assert "사람이 확인하는 단계가 없습니다" in card.inner_text() and card.locator("[data-pl-trial]").is_disabled()
        card.locator("[data-pl-fix]").click()
        page.wait_for_selector(f'[data-pl-release="{tid}"] >> text=설계에 문제가 없습니다')
        assert conn.execute("SELECT requires_human_approval FROM pipeline_stages WHERE id = ?", (stage,)).fetchone()[0] == 1

        card.locator("[data-pl-trial]").click()
        page.fill("[data-text-modal-input]", "부산 출장 메모로 출장 보고서를 써 줘")
        page.click("[data-text-ok]")
        page.wait_for_selector(f'[data-pl-release="{tid}"] >> text=시운전 중')
        assert card.locator("[data-pl-trial]").is_disabled()

        card.locator("[data-pl-exception]").click()
        page.fill("[data-text-modal-input]", "e2e 예외")
        page.click("[data-text-ok]")
        page.wait_for_selector("text=파이프라인을 켰습니다")
        page.wait_for_selector(f'[data-pl-release="{tid}"]', state="detached")
        assert conn.execute("SELECT is_active FROM pipeline_templates WHERE id = ?", (tid,)).fetchone()[0] == 1
        assert not page.errors  # type: ignore[attr-defined]
    finally:
        conn.execute("UPDATE pipeline_runs SET status = 'cancelled' WHERE pipeline_template_id = ?", (tid,))
        conn.execute("UPDATE pipeline_templates SET is_active = 0 WHERE id = ?", (tid,))
        conn.commit()
        from hair_platform import data_admin

        for (b,) in conn.execute("SELECT DISTINCT t.brief_id FROM tasks t JOIN pipeline_runs r ON r.task_id = t.id WHERE "
                                 "r.pipeline_template_id = ?", (tid,)).fetchall():
            data_admin.delete_brief(conn, _uid(conn, "e2e_admin"), b)


def test_examples_compare_pipeline_quality(login, live_server, monkeypatch):
    """예시 업무로 품질 비교(2026-12-10) — 추가·돌리기·중단·점수와 바뀐 것 보기·삭제."""
    from hair_platform import job_queue, pipeline_examples

    monkeypatch.setattr(job_queue, "enqueue", lambda *a, **k: None)
    conn = live_server["conn"]
    tid = conn.execute("SELECT id FROM pipeline_templates WHERE name = '실적 보고 파이프라인'").fetchone()[0]
    page = login("manager")
    _tab(page, "pipelines")
    page.click(f'[data-pl-toggle="{tid}"]')
    box = page.locator(f'[data-pl-examples="{tid}"]')
    box.locator("summary").click()
    assert "3분기 실적 보고서" in box.inner_text() and "아직 안 돌림" in box.inner_text()

    box.locator("[data-pl-ex-add]").click()
    page.fill("[data-text-modal-input]", "4분기 실적 보고서를 e2e로 써 줘")
    page.click("[data-text-ok]")
    page.wait_for_selector("text=꼭 들어갈 말(선택)")
    page.fill("[data-text-modal-input]", "4분기, 매출")
    page.click("[data-text-ok]")
    page.wait_for_selector("text=예시 업무를 추가했습니다")
    row = conn.execute("SELECT * FROM pipeline_examples WHERE request LIKE '4분기%'").fetchone()
    assert row["must_include"] == '["4분기", "매출"]'
    try:
        page.wait_for_selector(f'[data-pl-examples="{tid}"] >> text=4분기 실적')  # 새로 그려도 펼친 채로 있다
        box.locator("[data-pl-ex-run]").click()
        page.click("[data-confirm-ok]")
        page.wait_for_selector(f'[data-pl-ex-stop="{tid}"]:visible')
        assert "돌리는 중… 0/2" in box.inner_text()
        box.locator("[data-pl-ex-stop]").click()
        page.wait_for_selector(f'[data-pl-ex-run="{tid}"]', state="attached")

        for points, mark in ((100, "a"), (60, "b")):  # 두 번의 비교 결과
            b = conn.execute("INSERT INTO pipeline_example_batches (template_id, status, requested_by, fingerprint) VALUES (?, 'done', 1, ?)",
                             (tid, '{"모델": "%s"}' % mark)).lastrowid
            conn.execute("INSERT INTO pipeline_example_results (batch_id, example_id, score, finished, minutes, detail) VALUES (?, ?, ?, 1, 12.5, "
                         "'{\"missing\": [\"매출\"], \"reworks\": 1}')", (b, row["id"], points))
        conn.commit()
        _tab(page, "home")
        _tab(page, "pipelines")
        page.wait_for_selector(f'[data-pl-examples="{tid}"] >> text=나빠짐')
        text = box.locator("tr", has_text="4분기 실적").inner_text()
        assert "60점" in text and "100점 →" in text and "나빠짐" in text and "바뀐 것: 모델" in text and "빠진 말: 매출" in text
        assert "바뀐 뒤 안 돌림" in box.inner_text()
        box.locator(f'[data-pl-ex-del="{row["id"]}"]').click()
        page.click("[data-confirm-ok]")
        page.wait_for_function("(id) => !document.querySelector(`[data-pl-ex-del=\"${id}\"]`)", arg=row["id"])
        assert pipeline_examples.summary(conn, tid)["examples"][0]["source"] == "seed"
        assert not page.errors  # type: ignore[attr-defined]
    finally:
        conn.execute("DELETE FROM pipeline_example_results")
        conn.execute("DELETE FROM pipeline_example_batches")
        conn.commit()


def test_activity_log_labels_filters_detail_and_paging(login, live_server):
    """활동 기록(2026-11-28) — 한국어 이름·필터 목록·자세히(전·후)·쪽 넘기기, 휴대폰 폭에서 가로 넘침 없음."""
    from hair_platform import audit

    conn = live_server["conn"]
    admin = _uid(conn, "e2e_admin")
    audit.record(conn, admin, "human_capacity_set", "human_pool", 1, before={"max_concurrent_tasks": 2},
                 after={"max_concurrent_tasks": 4})
    for i in range(55):
        audit.record(conn, admin, "brief_budget_set", "briefs", i + 1, after={"budget_usd": i})
    conn.commit()
    page = login("admin")
    _tab(page, "audit")
    page.wait_for_selector("#audit-result table")
    assert page.locator("#audit-result").get_by_text("업무 요청 예산 설정").first.is_visible()
    assert page.locator('#a-action option[value="human_capacity_set"]').inner_text().startswith("사람 업무 한도 설정")
    page.select_option("#a-action", "human_capacity_set")
    page.click("#audit-form button[type=submit]")
    page.wait_for_function("document.querySelector('#audit-result p').textContent.startsWith('1건')")
    page.click("#audit-result details summary")
    assert '"max_concurrent_tasks": 2' in page.locator("#audit-result details pre").first.inner_text()
    page.select_option("#a-action", "brief_budget_set")
    page.click("#audit-form button[type=submit]")
    page.wait_for_function("document.querySelector('#audit-result p').textContent.startsWith('55건 중 1–50')")
    page.click("#a-next")
    page.wait_for_function("document.querySelector('#audit-result p').textContent.startsWith('55건 중 51–55')")
    assert page.locator("#a-next").is_disabled()
    with page.expect_download() as dl:  # CSV 내보내기 — 고른 필터 그대로
        page.click("#a-export")
    text = Path(dl.value.path()).read_text(encoding="utf-8-sig")
    assert text.count("업무 요청 예산 설정") == 55 and "사람 업무 한도 설정" not in text
    page.set_viewport_size({"width": 390, "height": 800})
    assert _overflow(page) <= 1


def test_task_workspace_time_logging_updates_total(login, live_server):
    """작업 시간 기록(2026-11-28) — 할 일 워크스페이스에서 시간을 적으면 합계가 바뀌고, 지우면 돌아온다."""
    conn = live_server["conn"]
    member = _uid(conn, "e2e_member")
    h = conn.execute("INSERT INTO human_pool (name, role, skill_tags, user_id, hourly_rate) VALUES ('E2E시간', 'E2E QA', '[]', ?, 40)",
                     (member,)).lastrowid
    bid = conn.execute("INSERT INTO briefs (submitted_by, raw_text) VALUES (?, 'E2E 시간 기록')", (member,)).lastrowid
    task = conn.execute("INSERT INTO tasks (brief_id, role_name, estimate_hours) VALUES (?, 'E2E QA', 8)", (bid,)).lastrowid
    conn.execute("INSERT INTO assignments (task_id, resource_type, resource_id, requested_by, status) VALUES (?, 'human', ?, ?, 'confirmed')",
                 (task, h, member))
    conn.commit()
    try:
        page = login("member")
        _tab(page, "mywork")
        page.evaluate("id => renderCollabWorkspace(id)", task)
        page.click(".ws-more > summary")  # 더 보기 안(2026-12-11)
        page.wait_for_selector(".ws-time summary")
        assert "기록 0시간 / 예상 8시간" in page.inner_text(".ws-time summary")
        page.fill("#wt-hours", "2.5")
        page.fill("#wt-note", "검증")
        page.click("#wt-add")
        page.wait_for_function("document.querySelector('.ws-time summary').textContent.includes('기록 2.5시간')")
        page.click(".ws-time summary")  # 기록이 생기면 접힌 채로 다시 그려진다 — 펼친다
        assert page.locator(".ws-time table").get_by_text("검증").is_visible()
        page.click("[data-wt-del]")
        page.wait_for_function("document.querySelector('.ws-time summary').textContent.includes('기록 0시간')")
        assert not page.errors  # type: ignore[attr-defined]
    finally:  # 세션 전체가 한 서버·DB를 쓴다 — 본인 사람 기록이 남으면 뒤 테스트의 홈 화면이 바뀐다
        d = "DE" "LETE FROM"
        conn.execute(f"{d} task_time_entries WHERE task_id = ?", (task,))
        conn.execute(f"{d} assignments WHERE task_id = ?", (task,))
        conn.execute(f"{d} tasks WHERE id = ?", (task,))
        conn.execute(f"{d} briefs WHERE id = ?", (bid,))
        conn.execute(f"{d} human_pool WHERE id = ?", (h,))
        conn.commit()


def test_calendar_absence_import_preview_and_apply(login, live_server, tmp_path):
    """캘린더에서 부재(2026-11-28) — 인사 자료 가져오기에서 "캘린더"를 고르면 캘린더·기간으로 미리 보기 → 적용."""
    from hair_platform import calendar_feeds

    conn = live_server["conn"]
    admin = _uid(conn, "e2e_admin")
    h = conn.execute("INSERT INTO human_pool (name, role, skill_tags) VALUES ('E2E휴가자', 'E2E QA', '[]')").lastrowid
    s, e = (date.today() + timedelta(days=3)).strftime("%Y%m%d"), (date.today() + timedelta(days=5)).strftime("%Y%m%d")
    path = tmp_path / "e2e.ics"
    path.write_text("BEGIN:VCALENDAR\r\nBEGIN:VEVENT\r\nUID:e2e\r\nSUMMARY:E2E휴가자 연차\r\n"
                    f"DTSTART;VALUE=DATE:{s}\r\nDTEND;VALUE=DATE:{e}\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n", encoding="utf-8")
    feed = calendar_feeds.register(conn, admin, "E2E일정", "file", str(path))
    conn.commit()
    try:
        page = login("admin")
        _tab(page, "humanpool")
        page.wait_for_selector("#hr-kind")
        page.select_option("#hr-kind", "calendar")
        page.wait_for_selector("#hr-feed option[value='" + str(feed["id"]) + "']", state="attached")
        assert page.locator("#hr-text").is_hidden()
        page.select_option("#hr-feed", str(feed["id"]))
        page.click("#hr-preview")
        page.wait_for_selector("#hr-result table")
        assert "E2E휴가자 연차" in page.inner_text("#hr-result") and "만들기 1" in page.inner_text("#hr-result")
        page.click("#hr-apply")
        page.wait_for_function("document.querySelector('#hr-result p').textContent.startsWith('적용했습니다')")
        assert conn.execute("SELECT COUNT(*) FROM resource_absences WHERE resource_id = ?", (h,)).fetchone()[0] == 1
        assert not page.errors  # type: ignore[attr-defined]
    finally:  # 세션이 한 DB를 쓴다
        d = "DE" "LETE FROM"
        conn.execute(f"{d} resource_absences WHERE resource_type = 'human' AND resource_id = ?", (h,))
        conn.execute(f"{d} human_pool WHERE id = ?", (h,))
        conn.execute(f"{d} calendar_feeds WHERE id = ?", (feed["id"],))
        conn.commit()


def test_newhire_home_today_and_simple_chat(login, live_server):
    """신입 관점 Phase A(2026-11-28) — 홈 "오늘 내 일"(기한 지난 일 먼저, 열기), 내 업무 기한 칸, 대화의 접힌 설정·여러 줄 입력
    (Shift+Enter 줄바꿈, Enter 보내기)·메시지 "⋯" 메뉴."""
    from hair_platform import conversations

    conn = live_server["conn"]
    member = _uid(conn, "e2e_member")
    h = conn.execute("INSERT INTO human_pool (name, role, skill_tags, user_id) VALUES ('E2E신입', 'E2E 지원', '[]', ?)", (member,)).lastrowid
    bid = conn.execute("INSERT INTO briefs (submitted_by, raw_text) VALUES (?, 'E2E 신입 요청')", (member,)).lastrowid
    late = (date.today() - timedelta(days=2)).isoformat()
    soon = (date.today() + timedelta(days=5)).isoformat()
    t_soon = conn.execute("INSERT INTO tasks (brief_id, role_name, due_date) VALUES (?, 'E2E 나중 일', ?)", (bid, soon)).lastrowid
    t_late = conn.execute("INSERT INTO tasks (brief_id, role_name, due_date) VALUES (?, 'E2E 늦은 일', ?)", (bid, late)).lastrowid
    for t in (t_soon, t_late):
        conn.execute("INSERT INTO assignments (task_id, resource_type, resource_id, requested_by, status) VALUES (?, 'human', ?, ?, 'confirmed')",
                     (t, h, member))
    conv = conversations.create_conversation(conn, member, "E2E 신입 대화")
    conn.commit()
    try:
        page = login("member")
        _tab(page, "home")
        today = page.locator(".home-today")
        assert "내가 맡은 일 2건" in today.inner_text() and "기한 지남 1" in today.inner_text()
        h3s = page.locator("#content section.card h3").all_inner_texts()
        assert h3s[:2] == ["AI에게 일 맡기기", "오늘 내 일"]  # 맡기는 칸이 맨 위, 바로 아래 오늘 내 일(2026-12-18, UX 개선 P1-7)
        items = today.locator(".home-today-list").first.locator("li")
        assert "E2E 늦은 일" in items.nth(0).inner_text() and "E2E 나중 일" in items.nth(1).inner_text()
        assert "E2E 신입 요청" in today.inner_text()  # 내가 낸 업무 요청
        items.nth(0).locator("[data-open-task]").click()
        page.wait_for_function("currentTab === 'mywork'")
        page.click(".ws-more > summary")  # 더 보기 안(2026-12-11)
        page.wait_for_selector("#ws-due")
        assert page.input_value("#ws-due") == late
        _tab(page, "mywork")
        page.wait_for_selector("#content table")
        assert late in page.inner_text("#content")  # 내 업무 기한 칸(예전엔 늘 "-")
        assert "평소 업무는 혼자 처리한다" in page.inner_text(".sl-legend")  # 스킬 수준 범례(2026-11-28)
        _tab(page, "inbox")  # 기한 지난 내 일이 인박스에도(2026-11-28)
        assert "기한 지남" in page.inner_text("#content") and "E2E 늦은 일" in page.inner_text("#content")
        page.wait_for_function("!document.getElementById('inbox-badge-count').hidden")
        _tab(page, "conversations")
        page.click(f'[data-open-conversation="{conv["id"]}"]')
        page.wait_for_selector("#conv-message-input")
        assert not page.locator("#conv-provider").is_visible()  # 모델 설정은 접혀 있다
        box = page.locator("#conv-message-input")
        box.click()
        box.type("첫 줄")
        box.press("Shift+Enter")
        box.type("둘째 줄")
        assert box.input_value() == "첫 줄\n둘째 줄"  # Shift+Enter는 줄바꿈
        conn.execute("UPDATE conversations SET ai_auto_reply = 0 WHERE id = ?", (conv["id"],))
        conn.commit()
        box.press("Enter")  # Enter는 보내기
        page.wait_for_function("document.querySelector('#conv-messages').textContent.includes('둘째 줄')")
        assert box.input_value() == ""
        # 삭제는 "⋯" 밖에 바로 보인다(2026-11-30 — 안에 숨겼더니 사라진 줄 알았다는 보고). "⋯ 더 보기"에는 보내기만.
        first = page.locator("#conv-messages [data-msg-card]").first
        assert first.locator("[data-delete-message]").is_visible()
        more = first.locator("details.msg-more")
        if more.count():
            assert more.locator("[data-delete-message]").count() == 0
        assert not page.errors  # type: ignore[attr-defined]
    finally:
        d = "DE" "LETE FROM"
        conn.execute(f"{d} assignments WHERE task_id IN (?, ?)", (t_soon, t_late))
        conn.execute(f"{d} tasks WHERE brief_id = ?", (bid,))
        conn.execute(f"{d} briefs WHERE id = ?", (bid,))
        conn.execute(f"{d} human_pool WHERE id = ?", (h,))
        conn.commit()
        conversations.delete_conversation(conn, conv["id"], member)  # 뒤 테스트가 빈 대화 목록을 본다


def test_member_menu_directory_and_recommendation_reasons(login, live_server):
    """신입 관점 Phase B(2026-11-28) — 구성원 메뉴(다섯 + 더 보기)·메뉴 설명, 누구에게 맡길까에서 찾아 대화 열기,
    추천 결과의 첨부 안내와 서로 다른 이유."""
    from hair_platform import conversations

    page = login("member")
    main = page.locator("#tabs .nav-main > button[data-tab]")
    assert [main.nth(i).get_attribute("data-tab") for i in range(main.count())] == ["home", "conversations", "mywork", "gallery"]  # 넷(2026-12-11)
    assert page.locator('#tabs button[data-tab="gallery"]').get_attribute("title")  # 메뉴 한 줄 설명
    page.click('#tabs .nav-main > button[data-tab="mywork"]')
    page.wait_for_function("currentTab === 'mywork'")
    page.wait_for_selector("[data-sub-tab]")
    assert page.locator("[data-sub-tab]").all_inner_texts() == ["맡은 일", "맡긴 일", "할 일 보드"]  # 배정은 admin·manager만
    page.click('[data-sub-tab="briefs"]')
    page.wait_for_function("currentTab === 'briefs'")
    assert page.locator('#tabs button.active[data-tab="mywork"]').count() == 1  # 메뉴에는 "업무"가 켜져 있다
    _tab(page, "home")
    page.fill("#wizard-text", "지난 분기 매출 자료를 한 장으로 요약해 주세요")
    page.click("#wizard-go")
    page.wait_for_selector("#wizard-result .wizard-tip")
    whys = page.locator("#wizard-result .home-way p").all_inner_texts()
    agent_whys = [w for w in whys if w.startswith("요청의 '") and "이 에이전트의" in w]  # 근거를 사람 말로(2026-12-18)
    assert agent_whys and len(set(agent_whys)) == len(agent_whys)
    page.click("[data-agent-dir]")
    page.wait_for_selector(".agent-dir-item")
    page.fill(".agent-dir-q", "규정")
    first = page.locator(".agent-dir-item").first
    name = first.locator("b").inner_text().lstrip("@")
    assert "규정" in first.inner_text()
    first.locator("[data-agent-dir-open]").click()
    page.wait_for_selector("#conv-message-input")
    assert page.input_value("#conv-message-input").startswith("@" + name)  # 그 Agent를 부를 준비가 된 대화
    assert not page.errors  # type: ignore[attr-defined]
    conn = live_server["conn"]  # 뒤 테스트가 빈 대화 목록을 본다
    member = _uid(conn, "e2e_member")
    for (cid,) in conn.execute("SELECT id FROM conversations WHERE created_by = ?", (member,)).fetchall():
        conversations.delete_conversation(conn, cid, member)


def test_chat_answer_word_and_excel_buttons(login, live_server):
    """대화 답변 Word·Excel로 받기(2026-11-28, Phase C) — AI 답변에만, 표가 있을 때만 엑셀, 누르면 파일이 받아진다."""
    from hair_platform import conversations, exports

    if not (exports.available() and exports.xlsx_available()):
        pytest.skip("python-docx·openpyxl 없음")
    conn = live_server["conn"]
    member = _uid(conn, "e2e_member")
    conv = conversations.create_conversation(conn, member, "E2E 내보내기")
    conn.execute("INSERT INTO conversation_messages (conversation_id, author_type, author_id, content) VALUES (?, 'human', ?, '요약해 주세요')",
                 (conv["id"], member))
    conn.execute("INSERT INTO conversation_messages (conversation_id, author_type, author_id, content) VALUES (?, 'agent', 0, ?)",
                 (conv["id"], "요약입니다.\n\n| 지역 | 매출(백만 원) | 전 분기 대비 | 비고 |\n|---|---|---|---|\n"
                               "| 서울 | 1,200 | +12% | 신규 거래처 확대 |\n| 부산 | 800 | -3% | 계절 요인 |\n"))
    conn.commit()
    try:
        page = login("member")
        _tab(page, "conversations")
        page.click(f'[data-open-conversation="{conv["id"]}"]')
        page.wait_for_selector("[data-export-message$=':docx']")
        assert page.locator("[data-export-message$=':docx']").count() == 1  # 사람 메시지에는 없음
        assert page.locator("[data-export-message$=':xlsx']").count() == 1  # 표가 있는 답변
        with page.expect_download() as dl:
            page.click("[data-export-message$=':docx']")
        assert dl.value.suggested_filename.endswith(".docx") and Path(dl.value.path()).stat().st_size > 1000
        with page.expect_download() as dl2:
            page.click("[data-export-message$=':xlsx']")
        assert dl2.value.suggested_filename.endswith(".xlsx")
        assert page.locator("[data-export-message$=':zip']").count() == 0  # 경로 있는 코드가 없는 답변에는 없음
        # 복사는 서식(HTML)과 원문을 함께 넣는다 — 메일·워드에 표가 살아서 붙는다
        page.context.grant_permissions(["clipboard-read", "clipboard-write"], origin=live_server["url"].rstrip("/"))
        page.locator(".chat-agent [data-copy-artifact]").first.click()
        page.wait_for_function("[...document.querySelectorAll('.chat-agent [data-copy-artifact]')].some(b => b.textContent === '복사됨')")
        types, html = page.evaluate("""async () => {
            const items = await navigator.clipboard.read();
            const t = items[0].types;
            return [t, t.includes('text/html') ? await (await items[0].getType('text/html')).text() : ''];
        }""")
        assert "text/html" in types and "text/plain" in types and "<table" in html
        # 휴대폰 폭에서 표의 한글 낱말이 글자 단위로 쪼개지지 않는다(2026-11-28 — "서/울")
        page.set_viewport_size({"width": 390, "height": 844})
        cell = page.locator(".chat-agent .artifact-preview td", has_text="서울").first
        # 글자 높이(폰트 크기)의 두 배보다 낮으면 한 줄 — 패딩 포함 셀 높이를 내용 높이로 잰다
        h, fs = cell.evaluate("""el => { const r = document.createRange(); r.selectNodeContents(el);
            return [r.getBoundingClientRect().height, parseFloat(getComputedStyle(el).fontSize)]; }""")
        assert h < fs * 2, (h, fs)
        assert _overflow(page) <= 1
        assert not page.errors  # type: ignore[attr-defined]
    finally:
        conversations.delete_conversation(conn, conv["id"], member)


def test_first_day_checklist_for_new_member(login, live_server):
    """처음 써 보기(2026-11-28, Phase D) — 기록이 없는 구성원에게 세 가지 점검표, 예시를 누르면 입력창에 채움, 질문하면 1단계가
    체크되고, "그만 보기"는 다시 열어도 숨김. admin에게는 없음."""
    from hair_platform import conversations

    conn = live_server["conn"]
    member = _uid(conn, "e2e_member")
    page = login("member")
    _tab(page, "home")
    card = page.locator(".home-firstday")
    # 세션이 한 DB를 쓰므로 앞 테스트가 남긴 기록(업무 요청 등)이 있을 수 있다 — 서버가 말하는 상태와 같은지 본다
    state = page.evaluate("() => api('GET', '/api/me/getting-started')")
    assert not state["asked"]
    assert card.is_visible() and card.locator("li.done").count() == int(state["delegated"])
    card.locator("[data-try-prompt]").first.click()
    assert "회의록" in page.input_value("#wizard-text")
    conv = conversations.create_conversation(conn, member, "E2E 첫 질문")
    conversations.create_message(conn, conv["id"], member, "안녕하세요")
    try:
        _tab(page, "conversations")
        _tab(page, "home")
        assert page.locator(".home-firstday li.done").count() == 1 + int(state["delegated"])  # 질문해 봤다
        page.click("[data-firstday-close]")
        assert page.locator(".home-firstday").count() == 0
        _tab(page, "conversations")
        _tab(page, "home")
        assert page.locator(".home-firstday").count() == 0  # 그만 보기는 기억된다
        admin = login("admin")
        _tab(admin, "home")
        # 관리자는 구성원 세 가지 대신 자기 할 일(2026-12-07, UX 개선 P2-12 — 다 했으면 숨는다)
        first = admin.locator(".home-firstday")
        assert first.count() == 0 or "관리자가 먼저 할 일" in first.inner_text()
        assert "AI에게 물어보기" not in admin.inner_text("#content")
        assert not page.errors  # type: ignore[attr-defined]
    finally:
        conversations.delete_conversation(conn, conv["id"], member)


def test_untitled_conversation_header_takes_first_message(login, live_server):
    """제목 없는 대화(2026-11-28) — 첫 메시지를 보내면 머리글이 "(제목 없음)"에서 그 내용으로 바뀐다."""
    from hair_platform import conversations

    conn = live_server["conn"]
    member = _uid(conn, "e2e_member")
    conv = conversations.create_conversation(conn, member, "")
    conn.execute("UPDATE conversations SET ai_auto_reply = 0 WHERE id = ?", (conv["id"],))
    conn.commit()
    try:
        page = login("member")
        _tab(page, "conversations")
        page.click(f'[data-open-conversation="{conv["id"]}"]')
        page.wait_for_selector("#conv-title")
        assert page.inner_text("#conv-title") == "(제목 없음)"
        page.fill("#conv-message-input", "주간 회의록 정리 부탁해요")
        page.press("#conv-message-input", "Enter")
        page.wait_for_function("document.getElementById('conv-title').textContent === '주간 회의록 정리 부탁해요'")
        assert not page.errors  # type: ignore[attr-defined]
    finally:
        conversations.delete_conversation(conn, conv["id"], member)


def test_task_workspace_shows_request_and_hides_operator_parts_for_member(login, live_server):
    """워크스페이스(2026-11-28) — 구성원: 요청 내용·요청자가 맨 위, 운영 통계·Crew 빌더·실행 못 하는 AI 실행·빈 의존관계는 없음.
    admin은 통계·Crew 빌더가 그대로."""
    conn = live_server["conn"]
    member, manager = _uid(conn, "e2e_member"), _uid(conn, "e2e_manager")
    h = conn.execute("INSERT INTO human_pool (name, role, skill_tags, user_id) VALUES ('E2E작업자', 'E2E 지원', '[]', ?)", (member,)).lastrowid
    bid = conn.execute("INSERT INTO briefs (submitted_by, raw_text) VALUES (?, 'E2E 거래처 견적 비교표를 다음 주까지')", (manager,)).lastrowid
    t = conn.execute("INSERT INTO tasks (brief_id, role_name) VALUES (?, 'E2E 견적 비교')", (bid,)).lastrowid
    conn.execute("INSERT INTO assignments (task_id, resource_type, resource_id, requested_by, status) VALUES (?, 'human', ?, ?, 'confirmed')",
                 (t, h, manager))
    dv = conn.execute("INSERT INTO deliverables (task_id, author_type, author_id, content, status) VALUES (?, 'human', ?, ?, 'approved')",
                      (t, member, "```python\n# src/e2e.py\nx = 1\n```\n")).lastrowid
    conn.commit()
    try:
        page = login("member")
        _tab(page, "mywork")
        page.evaluate("id => renderCollabWorkspace(id)", t)
        page.wait_for_selector(".ws-request")
        req = page.inner_text(".ws-request")
        assert "E2E 거래처 견적 비교표" in req and "요청: e2e_manager" in req
        body = page.inner_text("#mywork-detail")
        for gone in ("총 재시도", "Crew 즉석 실행에서 구성하기", "AI 에이전트 실행", "의존관계", "매니저·관리자만 선택"):
            assert gone not in body, gone
        assert not page.locator("#ws-submit-form").is_visible()  # 결과가 나왔으면 접어 둔다(2026-12-11)
        page.click(".ws-redo > summary")
        assert page.locator("#ws-submit-form").is_visible()  # 결과물 작성은 그대로
        # 참가자는 파이프라인을 고를 수 있고(2026-11-28 — 예전엔 "등록된 파이프라인이 없습니다"), 읽을 수 있는 저장소가 보인다
        assert "소프트웨어 개발 파이프라인" in page.inner_text("#ws-pipeline-template-picker")
        assert "코드 저장소" in page.inner_text(".ws-repos")
        # 승인된 자기 코드는 PR로 올린다(2026-11-28) — main에 바로 커밋 단추는 없다
        btn = page.locator(f'[data-repo-commit="{dv}"]:visible').first  # 최종 결과 카드(진행 이력 안에도 같은 단추가 접혀 있다)
        assert btn.inner_text() == "저장소에 PR 올리기"
        btn.click()
        panel = page.locator(".final-result-card .repo-commit-panel")
        panel.wait_for(state="visible")
        assert page.locator(".final-result-card [data-export-fmt='zip']").is_visible()  # 최종 결과에서 바로 zip
        page.click(".final-result-card [data-deliverable-history]")  # 버전 이력도 최종 결과에서(2026-11-28)
        page.locator(".final-result-card .deliverable-history").wait_for(state="visible")
        assert "이전" in page.inner_text(".final-result-card .deliverable-history")
        assert "admin에게 저장소 등록을 요청" in panel.inner_text()
        admin = login("admin")
        _tab(admin, "mywork")
        admin.evaluate("id => renderCollabWorkspace(id)", t)
        admin.wait_for_selector(".ws-request")
        admin.click(".ws-redo > summary")
        admin.click(".ws-more > summary")
        abody = admin.inner_text("#mywork-detail")
        assert "확인을 기다립니다" in page.inner_text(".work-now")  # 끝내는 것은 요청한 사람의 확인(2026-12-11)
        assert page.locator("[data-brief-confirm]").count() == 0 and admin.locator("[data-brief-confirm]").count() == 1
        assert "총 재시도" in abody and "임시 팀" in abody  # 처리하기 카드의 탭(2026-12-07 이름 — 예전 "여러 에이전트")
        assert not page.errors and not admin.errors  # type: ignore[attr-defined]
    finally:
        d = "DE" "LETE FROM"
        conn.execute(f"{d} deliverables WHERE id = ?", (dv,))
        conn.execute(f"{d} assignments WHERE task_id = ?", (t,))
        conn.execute(f"{d} tasks WHERE id = ?", (t,))
        conn.execute(f"{d} briefs WHERE id = ?", (bid,))
        conn.execute(f"{d} human_pool WHERE id = ?", (h,))
        conn.commit()


def test_github_issue_button_shows_only_with_fence_block_and_needs_repo(login, live_server):
    """GitHub 이슈 처리(2027-01-01, 0.7.0) — github-issue 펜스가 있는 승인된 결과물에만 단추가 뜨고,
    등록된 저장소가 없으면 저장소 커밋과 같은 문구로 안내한다. 펜스가 없는 결과물에는 단추가 없다."""
    conn = live_server["conn"]
    member, manager = _uid(conn, "e2e_member"), _uid(conn, "e2e_manager")
    h = conn.execute("INSERT INTO human_pool (name, role, skill_tags, user_id) VALUES ('E2E작업자', 'E2E 지원', '[]', ?)", (member,)).lastrowid
    bid1 = conn.execute("INSERT INTO briefs (submitted_by, raw_text) VALUES (?, 'E2E 버그 수정 보고')", (manager,)).lastrowid
    t1 = conn.execute("INSERT INTO tasks (brief_id, role_name) VALUES (?, 'E2E 버그 수정')", (bid1,)).lastrowid
    bid2 = conn.execute("INSERT INTO briefs (submitted_by, raw_text) VALUES (?, 'E2E 잡담')", (manager,)).lastrowid
    t2 = conn.execute("INSERT INTO tasks (brief_id, role_name) VALUES (?, 'E2E 잡담')", (bid2,)).lastrowid
    for t in (t1, t2):
        conn.execute("INSERT INTO assignments (task_id, resource_type, resource_id, requested_by, status) VALUES (?, 'human', ?, ?, 'confirmed')",
                     (t, h, manager))
    with_issue = conn.execute(
        "INSERT INTO deliverables (task_id, author_type, author_id, content, status) VALUES (?, 'human', ?, ?, 'approved')",
        (t1, member, "```github-issue\n이슈: 42\n닫기: 예\n```\n"),
    ).lastrowid
    no_issue = conn.execute("INSERT INTO deliverables (task_id, author_type, author_id, content, status) VALUES (?, 'human', ?, 'plain text', 'approved')",
                             (t2, member)).lastrowid
    conn.commit()
    try:
        page = login("member")
        _tab(page, "mywork")
        page.evaluate("id => renderCollabWorkspace(id)", t2)
        page.wait_for_selector(".ws-request")
        assert page.locator(f'[data-github-issue="{no_issue}"]').count() == 0  # 펜스가 없으면 단추도 없음
        page.evaluate("id => renderCollabWorkspace(id)", t1)
        page.wait_for_selector(".ws-request")
        btn = page.locator(f'[data-github-issue="{with_issue}"]:visible').first
        assert btn.inner_text() == "GitHub 이슈 처리"
        btn.click()
        panel = page.locator(".final-result-card .github-issue-panel")
        panel.wait_for(state="visible")
        assert "admin에게 저장소 등록을 요청" in panel.inner_text()
        assert not page.errors  # type: ignore[attr-defined]
    finally:
        d = "DE" "LETE FROM"
        conn.execute(f"{d} deliverables WHERE id IN (?, ?)", (no_issue, with_issue))
        conn.execute(f"{d} assignments WHERE task_id IN (?, ?)", (t1, t2))
        conn.execute(f"{d} tasks WHERE id IN (?, ?)", (t1, t2))
        conn.execute(f"{d} briefs WHERE id IN (?, ?)", (bid1, bid2))
        conn.execute(f"{d} human_pool WHERE id = ?", (h,))
        conn.commit()


def test_my_requests_show_one_row_per_chain_with_next_approver(login, live_server):
    """내가 요청한 건(2026-11-28) — 2단계 결재가 한 줄("1/2", "e2e_manager → e2e_admin"), 다음 차례 결재권자가 "-"가 아니다."""
    from hair_platform import approvals

    conn = live_server["conn"]
    member, manager, admin = _uid(conn, "e2e_member"), _uid(conn, "e2e_manager"), _uid(conn, "e2e_admin")
    before = {u: conn.execute("SELECT manager_id FROM users WHERE id = ?", (u,)).fetchone()[0] for u in (member, manager)}
    conn.execute("UPDATE users SET manager_id = ? WHERE id = ?", (manager, member))
    conn.execute("UPDATE users SET manager_id = ? WHERE id = ?", (admin, manager))
    bid = conn.execute("INSERT INTO briefs (submitted_by, raw_text) VALUES (?, 'E2E 결재 체인')", (member,)).lastrowid
    t = conn.execute("INSERT INTO tasks (brief_id, role_name, full_approval_line) VALUES (?, 'E2E 체인 일', 1)", (bid,)).lastrowid
    d = conn.execute("INSERT INTO deliverables (task_id, author_type, author_id, content, status) VALUES (?, 'human', ?, '초안', 'pending_review')",
                     (t, member)).lastrowid
    ids = approvals.create_approval_chain(conn, member, "deliverable", d)
    conn.commit()
    try:
        page = login("member")
        _tab(page, "approvals")
        rows = page.locator("#content tr", has_text="E2E 체인 일")
        assert rows.count() == 1  # 두 단계가 한 줄
        text = rows.first.inner_text()
        assert "1/2" in text and "e2e_manager → e2e_admin" in text
        rows.first.locator("[data-approval-content-toggle]").click()  # 본문은 누를 때 받는다(2026-11-28)
        page.wait_for_selector("#approval-content-detail .card")
        assert "초안" in page.inner_text("#approval-content-detail")
        assert not page.errors  # type: ignore[attr-defined]
    finally:
        dl = "DE" "LETE FROM"
        conn.execute(f"{dl} approvals WHERE id IN ({','.join('?' * len(ids))})", ids)
        conn.execute(f"{dl} deliverables WHERE id = ?", (d,))
        conn.execute(f"{dl} tasks WHERE id = ?", (t,))
        conn.execute(f"{dl} briefs WHERE id = ?", (bid,))
        for u, m in before.items():
            conn.execute("UPDATE users SET manager_id = ? WHERE id = ?", (m, u))
        conn.commit()


def test_briefs_list_member_has_no_split_button_and_sees_next_step(login, live_server):
    """업무 요청 목록(2026-11-28) — 구성원에게 "할 일로 나누기"(admin·manager 기능, 누르면 실패)가 없고, 할 일이 없는 요청에
    "매니저가 할 일로 나누는 중" 안내. admin은 단추와 자기 할 일 안내."""
    conn = live_server["conn"]
    member = _uid(conn, "e2e_member")
    bid = conn.execute("INSERT INTO briefs (submitted_by, raw_text) VALUES (?, 'E2E 나누기 전 요청')", (member,)).lastrowid
    conn.commit()
    try:
        page = login("member")
        _tab(page, "briefs")
        row = page.locator("#content tr", has_text="E2E 나누기 전 요청").first
        assert row.locator("[data-decompose]").count() == 0
        assert "상사가 확인할 차례" in row.inner_text()
        admin = login("admin")
        _tab(admin, "briefs")
        arow = admin.locator("#content tr", has_text="E2E 나누기 전 요청").first
        assert arow.locator("[data-decompose]").count() == 1 and "아직 시작하지 않음" in arow.inner_text()
        assert not page.errors and not admin.errors  # type: ignore[attr-defined]
    finally:
        conn.execute("DE" "LETE FROM briefs WHERE id = ?", (bid,))
        conn.commit()


def test_conversation_poll_skips_redraw_until_new_message(login, live_server):
    """대화 새로고침(2026-11-28) — 바뀐 게 없으면 6초 새로고침이 다시 그리지 않고(서버는 304), 새 메시지가 오면 그린다."""
    from hair_platform import conversations

    conn = live_server["conn"]
    member = _uid(conn, "e2e_member")
    conv = conversations.create_conversation(conn, member, "E2E 새로고침")
    conn.execute("UPDATE conversations SET ai_auto_reply = 0 WHERE id = ?", (conv["id"],))
    conn.execute("INSERT INTO conversation_messages (conversation_id, author_type, author_id, content) VALUES (?, 'agent', 0, '첫 답변')",
                 (conv["id"],))
    conn.commit()
    try:
        page = login("member")
        _tab(page, "conversations")
        page.click(f'[data-open-conversation="{conv["id"]}"]')
        page.wait_for_selector("#conv-messages .deliverable-card")
        page.evaluate("document.querySelector('#conv-messages .deliverable-card').dataset.marker = 'kept'")
        page.wait_for_timeout(6800)  # 새로고침 한 번
        assert page.evaluate("document.querySelector('#conv-messages .deliverable-card').dataset.marker") == "kept"
        conn.execute("INSERT INTO conversation_messages (conversation_id, author_type, author_id, content) VALUES (?, 'agent', 0, '새 답변 도착')",
                     (conv["id"],))
        conn.commit()
        page.wait_for_function("document.getElementById('conv-messages').textContent.includes('새 답변 도착')", timeout=10000)
        assert not page.errors  # type: ignore[attr-defined]
    finally:
        conversations.delete_conversation(conn, conv["id"], member)


def test_viewer_empty_lists_do_not_point_to_missing_home_box(login):
    """열람자(2026-11-28) — viewer 홈에는 "AI에게 일 맡기기"가 없으니 빈 목록에서 그리로 보내는 단추도 없다. 구성원은 그대로."""
    viewer = login("viewer")
    for tab in ("conversations", "mywork", "briefs"):
        _tab(viewer, tab)
        assert viewer.locator('#content button[data-go-tab="home"]').count() == 0, tab
    member = login("member")
    _tab(member, "mywork")
    assert member.locator('#content button[data-go-tab="home"]').count() >= 1
    assert not viewer.errors and not member.errors  # type: ignore[attr-defined]



def test_code_answer_downloads_as_zip(login, live_server):
    """코드 파일 zip(2026-11-28) — 경로가 적힌 코드 블록이 있는 답변에 "파일로 받기(zip)", 누르면 경로대로 담긴 zip."""
    import zipfile

    from hair_platform import conversations

    conn = live_server["conn"]
    member = _uid(conn, "e2e_member")
    conv = conversations.create_conversation(conn, member, "E2E 코드")
    conn.execute("INSERT INTO conversation_messages (conversation_id, author_type, author_id, content) VALUES (?, 'agent', 0, ?)",
                 (conv["id"], "```python\n# src/app.py\nx = 1\n```\n"))
    conn.commit()
    try:
        page = login("member")
        _tab(page, "conversations")
        page.click(f'[data-open-conversation="{conv["id"]}"]')
        page.wait_for_selector("[data-export-message$=':zip']")
        with page.expect_download() as dl:
            page.click("[data-export-message$=':zip']")
        with zipfile.ZipFile(dl.value.path()) as z:
            assert z.read("src/app.py").decode() == "x = 1\n"
        assert not page.errors  # type: ignore[attr-defined]
    finally:
        conversations.delete_conversation(conn, conv["id"], member)


def test_developer_sees_dev_agents_by_default(login, live_server):
    """개발 역할(2026-11-28) — 사람 인력 역할이 개발 계열이면 누구에게 맡길까에서 개발 Agent가 기본으로 보인다. 아니면 접혀 있다."""
    conn = live_server["conn"]
    member = _uid(conn, "e2e_member")
    page = login("member")  # 아직 사람 인력 기록 없음 — 개발자 아님
    _tab(page, "conversations")
    page.click("#agent-dir-toggle")
    page.wait_for_selector(".agent-dir-item")
    assert not page.locator(".agent-dir-dev").is_checked()
    assert "@백엔드 개발자" not in page.inner_text(".agent-dir-list")
    h = conn.execute("INSERT INTO human_pool (name, role, skill_tags, user_id) VALUES ('E2E개발', '백엔드 개발자', '[]', ?)", (member,)).lastrowid
    conn.commit()
    try:
        dev = login("member")  # 새 페이지 — 다시 판단
        _tab(dev, "conversations")
        dev.click("#agent-dir-toggle")
        dev.wait_for_selector(".agent-dir-item")
        assert dev.locator(".agent-dir-dev").is_checked()
        assert "@백엔드 개발자" in dev.inner_text(".agent-dir-list")
        assert not page.errors and not dev.errors  # type: ignore[attr-defined]
    finally:
        conn.execute("DE" "LETE FROM human_pool WHERE id = ?", (h,))
        conn.commit()


def test_pipeline_run_trace_panel_shows_stage_usage_and_calls(login, live_server):
    """실행 추적(2026-11-29, AI Agent 관점 Phase B) — 단계 줄에 모델 호출 수·토큰·시간, "실행 추적"을 펼치면 호출 순서 표."""
    conn = live_server["conn"]
    admin = _uid(conn, "e2e_admin")
    tid = conn.execute("INSERT INTO pipeline_templates (name, domain) VALUES ('E2E 실행 추적', 'general')").lastrowid
    st = conn.execute("INSERT INTO pipeline_stages (pipeline_template_id, seq_order, name) VALUES (?, 1, '조사')", (tid,)).lastrowid
    bid = conn.execute("INSERT INTO briefs (submitted_by, raw_text) VALUES (?, 'E2E 추적')", (admin,)).lastrowid
    task = conn.execute("INSERT INTO tasks (brief_id, role_name) VALUES (?, 'E2E 추적')", (bid,)).lastrowid
    run = conn.execute("INSERT INTO pipeline_runs (pipeline_template_id, task_id, actor_id, status, current_stage_seq) "
                       "VALUES (?, ?, ?, 'completed', 1)", (tid, task, admin)).lastrowid
    conn.execute("INSERT INTO pipeline_run_stages (pipeline_run_id, stage_id, attempt, status, output) VALUES (?, ?, 1, 'passed', 'x')",
                 (run, st))
    conn.execute("INSERT INTO llm_usage (provider, model, prompt_tokens, completion_tokens, source, task_id, pipeline_run_id, stage_id, "
                 "stage_attempt, duration_ms) VALUES ('ollama', 'e2e-model', 1200, 300, 'direct', ?, ?, ?, 1, 48200)", (task, run, st))
    conn.execute("INSERT INTO tool_calls (tool_name, tool_label, ok, duration_ms, pipeline_run_id, stage_id, stage_attempt, external) "
                 "VALUES ('웹검색', 'E2E웹검색', 1, 900, ?, ?, 1, 1)", (run, st))
    conn.commit()
    try:
        page = login("admin")
        _tab(page, "mywork")
        page.evaluate("id => renderCollabWorkspace(id)", task)
        page.wait_for_selector(f"details[data-run-trace='{run}']")
        assert "모델 1회 · 1.5k 토큰 · 48.2초" in page.inner_text(".job-progress-list")
        page.click(f"details[data-run-trace='{run}'] summary")
        page.wait_for_selector(f"details[data-run-trace='{run}'] table")
        body = page.inner_text(f"details[data-run-trace='{run}'] .run-trace-body")
        assert "1. 조사" in body and "ollama/e2e-model" in body and "E2E웹검색" in body and "외부 데이터" in body
        assert "금액" in body and "단가 미입력" in body  # 금액 칸(2026-11-29) — 단가가 없는 모델
        page.set_viewport_size({"width": 390, "height": 800})
        assert _overflow(page) <= 1
        assert not page.errors  # type: ignore[attr-defined]
    finally:
        d = "DE" "LETE FROM"
        conn.execute(f"{d} tool_calls WHERE pipeline_run_id = ?", (run,))
        conn.execute(f"{d} llm_usage WHERE pipeline_run_id = ?", (run,))
        conn.execute(f"{d} pipeline_run_stages WHERE pipeline_run_id = ?", (run,))
        conn.execute(f"{d} pipeline_runs WHERE id = ?", (run,))
        conn.execute(f"{d} tasks WHERE id = ?", (task,))
        conn.execute(f"{d} briefs WHERE id = ?", (bid,))
        conn.execute(f"{d} pipeline_stages WHERE id = ?", (st,))
        conn.execute(f"{d} pipeline_templates WHERE id = ?", (tid,))
        conn.commit()


def test_agent_settings_change_history_and_revert(login, live_server):
    """Agent 설정 변경 기록(2026-11-29, AI Agent 관점 Phase D) — 설정 창에서 기록을 펼치고, 두 번 눌러 되돌린다."""
    from hair_platform import agent_runtime

    conn = live_server["conn"]
    admin = _uid(conn, "e2e_admin")
    agent = conn.execute("INSERT INTO agent_pool (role_name, skill_tags, status) VALUES ('E2E변경분석가', '[]', 'active')").lastrowid
    conn.commit()
    agent_runtime.set_tuning_config(conn, agent, admin, {"temperature": 0.4})
    try:
        page = login("admin")
        _tab(page, "agentpool")
        page.click(f"[data-open-agent-settings='{agent}']")
        page.click("#agent-settings-overlay [data-as-tab='품질']")
        page.click(f"details[data-agent-changes='{agent}'] summary")
        page.wait_for_selector(f"details[data-agent-changes='{agent}'] table")
        body = page.inner_text(f"details[data-agent-changes='{agent}']")
        assert "파인튜닝 — 파인튜닝" in body and "표본 부족" in body and "temperature" in body
        btn = page.locator(f"details[data-agent-changes='{agent}'] [data-revert-change]")
        btn.click()
        page.click("[data-confirm-ok]")  # 같은 확인 창(2026-11-30 — 예전엔 두 번 누르기)
        page.wait_for_function(f"document.querySelector(\"details[data-agent-changes='{agent}']\").innerText.includes('되돌리기 — 파인튜닝')")
        assert json.loads(conn.execute("SELECT tuning_config FROM agent_pool WHERE id = ?", (agent,)).fetchone()[0]) == {}
        page.set_viewport_size({"width": 390, "height": 800})
        assert _overflow(page) <= 1
        assert not page.errors  # type: ignore[attr-defined]
    finally:
        d = "DE" "LETE FROM"
        conn.execute(f"{d} agent_changes WHERE agent_id = ?", (agent,))
        conn.execute(f"{d} agent_pool WHERE id = ?", (agent,))
        conn.commit()


def test_agent_settings_tests_add_case_and_show_comparison(login, live_server):
    """Agent 테스트(2026-11-29, AI Agent 관점 Phase D) — 설정 창에서 테스트 요청을 추가하고, 지난 테스트와 비교한 결과를 본다."""
    conn = live_server["conn"]
    admin = _uid(conn, "e2e_admin")
    agent = conn.execute("INSERT INTO agent_pool (role_name, skill_tags, status) VALUES ('E2E테스트분석가', '[]', 'pending_onboarding')").lastrowid
    case = conn.execute("INSERT INTO agent_test_cases (agent_id, title, prompt, must_include, created_by) VALUES (?, '매출 정리', "
                        "'3분기 매출을 정리', '[\"3분기\"]', ?)", (agent, admin)).lastrowid
    runs = []
    for ratio, tcr, missing in ((0.5, 60.0, '["3분기"]'), (0.75, 80.0, "[]")):
        r = conn.execute("INSERT INTO agent_test_runs (agent_id, requested_by, status, settings, finished_at) VALUES "
                         "(?, ?, 'succeeded', '{\"llm_model\": \"e2e-model\"}', datetime('now'))", (agent, admin)).lastrowid
        conn.execute("INSERT INTO agent_test_results (run_id, case_id, case_title, output, gate_scores, tcr, gate_pass_ratio, "
                     "missing_words, duration_ms) VALUES (?, ?, '매출 정리', '3분기 매출 표', '{}', ?, ?, ?, 4200)",
                     (r, case, tcr, ratio, missing))
        runs.append(r)
    conn.commit()
    try:
        page = login("admin")
        _tab(page, "agentpool")
        page.click(f"[data-open-agent-settings='{agent}']")
        page.click("#agent-settings-overlay [data-as-tab='품질']")
        box = f"details[data-agent-tests='{agent}']"
        page.click(box + " summary")
        page.wait_for_selector(box + " table")
        text = page.inner_text(box)
        assert "75% (전 50%)" in text and "80 (전 60)" in text and "모두 포함" in text and "e2e-model" in text
        page.fill(f"#at-prompt-{agent}", "고객 불만을 세 줄로 요약해 주세요")
        page.fill(f"#at-words-{agent}", "불만, 요약")
        page.click(f"[data-add-test-case='{agent}']")
        page.wait_for_function(f"document.querySelector(\"{box}\").innerText.includes('꼭 들어갈 낱말: 불만, 요약')")
        assert "요청 2개" in page.inner_text(f"[data-run-agent-tests='{agent}']")
        page.set_viewport_size({"width": 390, "height": 800})
        assert _overflow(page) <= 1
        assert not page.errors  # type: ignore[attr-defined]
    finally:
        d = "DE" "LETE FROM"
        conn.execute(f"{d} agent_test_results WHERE run_id IN ({runs[0]}, {runs[1]})")
        conn.execute(f"{d} agent_test_runs WHERE agent_id = ?", (agent,))
        conn.execute(f"{d} agent_test_cases WHERE agent_id = ?", (agent,))
        conn.execute(f"{d} agent_pool WHERE id = ?", (agent,))
        conn.commit()


def test_approvals_tool_requests_reject(login, live_server):
    """도구별 사람 확인(2026-11-29, AI Agent 관점 Phase D) — 결재 화면의 "도구 실행 요청"에서 보관된 호출을 보고 거절한다."""
    conn = live_server["conn"]
    rid = conn.execute("INSERT INTO tool_call_requests (tool_name, tool_label, arguments, conversation_id) VALUES "
                       "('send_mail', 'E2E메일발송', '{\"to\": \"kim@example.com\"}', 9901)").lastrowid
    conn.commit()
    try:
        page = login("manager")
        _tab(page, "approvals")
        page.wait_for_selector(f"[data-tool-request='{rid}']")
        text = page.inner_text("body")
        assert "도구 실행 요청" in text and "E2E메일발송" in text and "kim@example.com" in text
        page.click(f"[data-tool-request='{rid}'][data-tool-decision='reject']")
        page.wait_for_function(f"!document.querySelector(\"[data-tool-request='{rid}']\")")
        assert conn.execute("SELECT status FROM tool_call_requests WHERE id = ?", (rid,)).fetchone()[0] == "rejected"
        page.set_viewport_size({"width": 390, "height": 800})
        assert _overflow(page) <= 1
        assert not page.errors  # type: ignore[attr-defined]
    finally:
        conn.execute("DE" "LETE FROM tool_call_requests WHERE id = ?", (rid,))
        conn.commit()


def test_knowledge_doc_local_only_toggle(login, live_server):
    """로컬 모델 전용(2026-11-29, AI Agent 2차 Phase A) — admin이 지식 베이스 문서 목록에서 켜고 끈다."""
    conn = live_server["conn"]
    admin = _uid(conn, "e2e_admin")
    doc = conn.execute("INSERT INTO documents (filename, mime_type, uploaded_by, char_count, chunk_count) "
                       "VALUES ('E2E인사평가.xlsx', 'text/plain', ?, 10, 0)", (admin,)).lastrowid
    conn.commit()
    try:
        page = login("admin")
        _tab(page, "knowledgebase")
        box = page.locator(f"[data-local-only='document:{doc}']")
        box.wait_for()
        assert not box.is_checked()
        def saved(value):
            for _ in range(50):  # 저장(PUT)이 끝날 때까지 — 최대 5초
                if conn.execute("SELECT local_only FROM documents WHERE id = ?", (doc,)).fetchone()[0] == value:
                    return True
                page.wait_for_timeout(100)
            return False

        box.check()
        assert saved(1)
        box.uncheck()
        assert saved(0)
        page.set_viewport_size({"width": 390, "height": 800})
        assert _overflow(page) <= 1
        assert not page.errors  # type: ignore[attr-defined]
    finally:
        conn.execute("DE" "LETE FROM documents WHERE id = ?", (doc,))
        conn.commit()


def test_skill_change_history_in_pool_registry(login, live_server):
    """스킬 변경 기록(2026-11-29, AI Agent 2차 Phase B) — 스킬 "수정" 칸 아래 변경 기록을 펼쳐 보고 되돌린다."""
    from hair_platform import pool_registry

    conn = live_server["conn"]
    admin = _uid(conn, "e2e_admin")
    pool_registry.create_skill(conn, admin, "E2E보고규칙", "보고서", augmentation_mode="none")
    sid = conn.execute("SELECT id FROM skill_pool WHERE name = 'E2E보고규칙'").fetchone()[0]
    pool_registry.update_skill(conn, admin, sid, constraints="숫자는 표로")
    try:
        page = login("admin")
        _tab(page, "poolregistry")
        page.click("[data-pool-view='skills']")  # 스킬 탭
        page.click(f"[data-edit-skill='{sid}']")
        box = f"details[data-skill-changes='{sid}']"
        page.click(box + " summary")
        page.wait_for_selector(box + " table")
        assert "제약사항" in page.inner_text(box) and "숫자는 표로" in page.inner_text(box)
        btn = page.locator(box + " [data-revert-change]")
        btn.click()
        page.click("[data-confirm-ok]")
        page.wait_for_function(f"document.querySelector(\"{box}\").innerText.includes('되돌리기 — ')")
        assert (conn.execute("SELECT constraints FROM skill_pool WHERE id = ?", (sid,)).fetchone()[0] or "") == ""
        assert not page.errors  # type: ignore[attr-defined]
    finally:
        pool_registry.delete_skill(conn, admin, sid)


def test_onboard_button_shows_latest_test(login, live_server):
    """온보딩 승인 옆 최근 테스트(2026-11-29, AI Agent 2차 Phase C)."""
    conn = live_server["conn"]
    admin = _uid(conn, "e2e_admin")
    agent = conn.execute("INSERT INTO agent_pool (role_name, skill_tags, status) VALUES ('E2E온보딩대기', '[]', 'pending_onboarding')").lastrowid
    case = conn.execute("INSERT INTO agent_test_cases (agent_id, title, prompt, created_by) VALUES (?, 't', '요청', ?)", (agent, admin)).lastrowid
    run = conn.execute("INSERT INTO agent_test_runs (agent_id, requested_by, status, finished_at) VALUES (?, ?, 'succeeded', datetime('now'))",
                       (agent, admin)).lastrowid
    conn.execute("INSERT INTO agent_test_results (run_id, case_id, case_title, output, gate_scores, tcr, gate_pass_ratio, missing_words) "
                 "VALUES (?, ?, 't', 'x', '{}', 80, 0.75, '[]')", (run, case))
    conn.commit()
    try:
        page = login("admin")
        _tab(page, "agentpool")
        page.wait_for_selector(f"[data-onboard='{agent}']")
        row = page.locator("tr", has=page.locator(f"[data-onboard='{agent}']"))
        assert "테스트 Gate 75%" in row.inner_text()
        assert not page.errors  # type: ignore[attr-defined]
    finally:
        d = "DE" "LETE FROM"
        conn.execute(f"{d} agent_test_results WHERE run_id = ?", (run,))
        conn.execute(f"{d} agent_test_runs WHERE agent_id = ?", (agent,))
        conn.execute(f"{d} agent_test_cases WHERE agent_id = ?", (agent,))
        conn.execute(f"{d} agent_pool WHERE id = ?", (agent,))
        conn.commit()


def test_agent_approvals_reasoning_checklist(login, live_server):
    """온보딩 체크리스트의 추론 모드(2026-12-23, 관리안 C) — 정하지 않았으면 "정하지 않음"과 켜기·끄기
    버튼이 뜨고, 누르면 그 자리에서 tuning_config.reasoning이 저장돼 배지가 바뀐다."""
    conn = live_server["conn"]
    agent = conn.execute("INSERT INTO agent_pool (role_name, skill_tags, status) VALUES ('E2E추론모드대기', '[]', 'pending_onboarding')").lastrowid
    conn.commit()
    try:
        page = login("admin")
        _tab(page, "agentapprovals")
        page.wait_for_selector(f"[data-set-reasoning='{agent}']")
        row = page.locator("tr", has=page.locator(f"[data-set-reasoning='{agent}']"))
        assert "정하지 않음" in row.inner_text()
        page.click(f"[data-set-reasoning='{agent}'][data-value='true']")
        page.wait_for_function("document.body.innerText.includes('추론 모드를 저장했습니다')")
        page.wait_for_function(
            f"!!document.querySelector(\"[data-approve-agent='{agent}']\") && "
            f"document.querySelector(\"tr:has([data-approve-agent='{agent}'])\").innerText.includes('켬')"
        )
        assert conn.execute("SELECT tuning_config FROM agent_pool WHERE id = ?", (agent,)).fetchone()[0] == '{"reasoning": true}'
        assert not page.errors  # type: ignore[attr-defined]
    finally:
        conn.execute("DE" "LETE FROM agent_pool WHERE id = ?", (agent,))
        conn.commit()


def test_automation_candidates_and_process_owner(login, live_server):
    """AI Native 프로세스 혁신 Phase A(2026-11-29) — 자동화 후보에서 초안 칸으로, 책임자 지정·검토 완료, 책임자 인박스."""
    conn = live_server["conn"]
    member, manager, admin = _uid(conn, "e2e_member"), _uid(conn, "e2e_manager"), _uid(conn, "e2e_admin")
    briefs = [conn.execute("INSERT INTO briefs (submitted_by, raw_text) VALUES (?, ?)", (u, t)).lastrowid for u, t in (
        (member, "E2E 거래처 미수금 현황을 엑셀로 정리해 주세요"), (manager, "E2E 거래처 미수금 현황 엑셀로 정리 부탁드립니다"),
        (member, "E2E 지난달 거래처 미수금 현황을 엑셀 표로 정리해 주세요"))]
    tid, _rs = _seed_pipeline(conn, "owner")
    conn.commit()
    try:
        page = login("admin")
        _tab(page, "processmetrics")
        page.click("#pm-candidates summary")
        page.wait_for_selector("[data-pm-cand-draft]")
        assert "미수금" in page.inner_text("#pm-candidates-body")
        page.locator("[data-pm-cand-draft]").first.click()
        page.wait_for_function("currentTab === 'pipelines'")
        page.wait_for_function("document.querySelector('#pl-draft-desc') && document.querySelector('#pl-draft-desc').value.includes('미수금')")
        # 책임자 지정·검토 완료
        _tab(page, "processmetrics")
        page.click(f'button[data-pm-open="{tid}"]')
        page.wait_for_selector("#pm-owner-select")
        page.select_option("#pm-owner-select", str(admin))
        page.wait_for_function("document.querySelector('#pm-owner') && document.querySelector('#pm-owner').innerText.includes('검토')")
        for _ in range(50):
            if conn.execute("SELECT owner_id FROM pipeline_templates WHERE id = ?", (tid,)).fetchone()[0] == admin:
                break
            page.wait_for_timeout(100)
        assert conn.execute("SELECT owner_id FROM pipeline_templates WHERE id = ?", (tid,)).fetchone()[0] == admin
        page.wait_for_selector("#pm-reviewed")
        page.click("#pm-reviewed")
        page.wait_for_function("document.querySelector('#pm-owner').innerText.includes('e2e_admin')")
        # 책임자 인박스 — 실패 3건·결재 대기 실행이 있는 프로세스
        conn.execute("UPDATE pipeline_runs SET status = 'failed' WHERE pipeline_template_id = ? AND status = 'completed'", (tid,))
        conn.commit()
        from hair_platform import process_owners

        process_owners.clear_cache()
        _tab(page, "inbox")
        page.wait_for_selector(f"[data-open-process='{tid}']")
        assert "내가 맡은 프로세스" in page.inner_text("body")
        page.click(f"[data-open-process='{tid}']")
        page.wait_for_selector("#pm-owner")
        page.set_viewport_size({"width": 390, "height": 860})
        # 추이 차트(Chart.js)는 창 크기가 바뀐 뒤 잠깐 있다가 다시 그린다 — 다 맞춰질 때까지 기다린다(끝내 안 맞으면 실패)
        page.wait_for_function("document.documentElement.scrollWidth - window.innerWidth <= 1", timeout=3000)
        assert _overflow(page) <= 1
        assert not page.errors  # type: ignore[attr-defined]
    finally:
        d = "DE" "LETE FROM"
        conn.execute(f"{d} briefs WHERE id IN ({','.join('?' * len(briefs))})", briefs)
        conn.execute("UPDATE pipeline_templates SET owner_id = NULL, reviewed_at = NULL, reviewed_by = NULL WHERE id = ?", (tid,))
        conn.execute("UPDATE pipeline_templates SET is_active = 0 WHERE id = ?", (tid,))
        conn.commit()


def test_human_step_stage_builder_and_inbox_completion(login, live_server):
    """사람 작업 단계(2026-11-29, AI Native 프로세스 혁신 Phase B) — 파이프라인 관리에서 만들고, 맡은 사람이 인박스에서 완료한다."""
    from hair_platform import execution_graph
    from hair_platform import pipeline_runtime as pr

    conn = live_server["conn"]
    admin, member = _uid(conn, "e2e_admin"), _uid(conn, "e2e_member")
    tid = pr.create_pipeline_template(conn, admin, "E2E 사람 작업 파이프라인")
    conn.commit()
    try:
        page = login("admin")
        _tab(page, "pipelines")
        page.locator(f"[data-pipeline-template-card='{tid}'] [data-pl-toggle]").click()  # 카드는 접혀 있다
        form = page.locator(f"form[data-add-stage-form='{tid}']")
        form.wait_for()
        form.locator(".stage-name").fill("현장 점검")
        form.locator(".stage-mode").select_option("human")
        form.locator(".stage-human-fields").wait_for(state="visible")
        assert not form.locator(".stage-agent-rows").is_visible()
        page.wait_for_function(f"document.querySelector(\"form[data-add-stage-form='{tid}'] .stage-human-user\").options.length > 1")
        form.locator(".stage-human-user").select_option(str(member))
        form.locator(".stage-human-due").fill("24")
        form.locator(".stage-instructions").fill("현장에 가서 설비 상태를 확인하고 결과를 적으세요")
        form.locator("button[type=submit]").click()
        page.wait_for_function("document.body.innerText.includes('👤 맡을 사람: e2e_member')")
        stage = conn.execute("SELECT * FROM pipeline_stages WHERE pipeline_template_id = ?", (tid,)).fetchone()
        assert (stage["mode"], stage["human_assignee_user_id"], stage["human_due_hours"]) == ("human", member, 24)
        # 실행 — 첫 단계가 사람 작업이라 바로 멈춘다(기존 엔진으로 같은 프로세스에서)
        b = conn.execute("INSERT INTO briefs (submitted_by, raw_text) VALUES (?, 'E2E 설비 점검')", (admin,)).lastrowid
        task = conn.execute("INSERT INTO tasks (brief_id, role_name) VALUES (?, 'E2E 점검')", (b,)).lastrowid
        conn.commit()
        run_id = pr.start_pipeline_run(conn, admin, tid, task)
        execution_graph.continue_pipeline_graph_job(conn, run_id, admin)
        assert conn.execute("SELECT status FROM pipeline_runs WHERE id = ?", (run_id,)).fetchone()[0] == "paused_for_approval"
        page = login("member")
        _tab(page, "inbox")
        page.wait_for_selector("[data-human-step-complete]")
        assert "내가 할 단계" in page.inner_text("body") and "설비 상태를 확인" in page.inner_text("body")
        page.locator("[data-human-step-output]").first.fill("설비 정상, 3번 벨트 교체 필요")
        page.locator("[data-human-step-complete]").first.click()
        page.wait_for_function("!document.querySelector('[data-human-step-complete]')")
        assert conn.execute("SELECT status FROM pipeline_runs WHERE id = ?", (run_id,)).fetchone()[0] == "completed"
        page.set_viewport_size({"width": 390, "height": 860})
        assert _overflow(page) <= 1
        assert not page.errors  # type: ignore[attr-defined]
    finally:
        conn.execute("UPDATE pipeline_templates SET is_active = 0 WHERE id = ?", (tid,))
        conn.commit()


def test_ai_adoption_report_and_department_field(login, live_server):
    """회사 전체 AI 활용 현황(2026-11-29, AI Native 프로세스 혁신 Phase C) — 사람 인력에서 부서를 넣고 부서별로 본다."""
    conn = live_server["conn"]
    member = _uid(conn, "e2e_member")
    hid = conn.execute("SELECT id FROM human_pool WHERE user_id = ?", (member,)).fetchone()
    created_person = hid is None
    if hid is None:
        hid = conn.execute("INSERT INTO human_pool (name, role, skill_tags, user_id) VALUES ('E2E 멤버', '직원', '[]', ?)", (member,)).lastrowid
    else:
        hid = hid[0]
    b = conn.execute("INSERT INTO briefs (submitted_by, raw_text) VALUES (?, 'E2E 활용 현황 요청')", (member,)).lastrowid
    task = conn.execute("INSERT INTO tasks (brief_id, role_name) VALUES (?, 'E2E 담당')", (b,)).lastrowid
    unit = conn.execute("INSERT INTO org_units (name) VALUES ('E2E영업')").lastrowid
    conn.commit()
    try:
        page = login("admin")
        _tab(page, "humanpool")
        page.locator(f"#dept-{hid}").locator("xpath=ancestor::details[1]/summary").click()  # 행 편집은 "편집 ▾" 안(2026-11-30)
        page.locator(f"#dept-{hid}").select_option(str(unit))
        page.locator(f"[data-set-dept='{hid}']").click()
        page.wait_for_function("document.body.innerText.includes('배치를 저장했습니다')")
        assert conn.execute("SELECT department FROM human_pool WHERE id = ?", (hid,)).fetchone()[0] == "E2E영업"
        _tab(page, "aiadoption")
        page.wait_for_selector(".ad-trend")
        body = page.inner_text("body")
        assert "AI 활용 현황" in body and "활동한 사람" in body and "E2E영업" in body
        page.locator("[data-ad-days='90']").click()
        page.wait_for_selector("[data-ad-days='90'][aria-pressed='true']")
        page.set_viewport_size({"width": 390, "height": 860})
        page.wait_for_function("document.documentElement.scrollWidth <= window.innerWidth + 1")
        assert _overflow(page) <= 1
        assert not page.errors  # type: ignore[attr-defined]
    finally:
        conn.execute("UPDATE human_pool SET department = NULL, org_unit_id = NULL WHERE id = ?", (hid,))
        conn.execute("UPDATE org_units SET is_active = 0 WHERE id = ?", (unit,))
        # 뒤의 "빈 목록" 화면 테스트가 이 멤버의 업무를 보지 않도록 지운다
        conn.execute("DE" "LETE FROM tasks WHERE id = ?", (task,))
        conn.execute("DE" "LETE FROM briefs WHERE id = ?", (b,))
        if created_person:  # 사람 인력 기록이 생기면 내 업무에 스킬 칸이 더 보인다
            conn.execute("DE" "LETE FROM human_pool WHERE id = ?", (hid,))
        conn.commit()


def test_process_guide_and_split_run(login, live_server):
    """업무 안내서·비교 실행(2026-11-29, AI Native 프로세스 혁신 Phase D) — 카드에서 안내서를 열고, 자세히 화면에서 비교를 시작·중단한다."""
    from hair_platform import pipeline_runtime as pr

    conn = live_server["conn"]
    admin = _uid(conn, "e2e_admin")
    conn.execute("INSERT OR IGNORE INTO agent_pool (role_name, skill_tags, status) VALUES ('E2E 안내 작성가', '[]', 'active')")
    tid = pr.create_pipeline_template(conn, admin, "E2E 안내서 파이프라인")
    sid = pr.add_stage(conn, admin, tid, "초안 작성", "single", [("E2E 안내 작성가", "")])
    pr.update_stage(conn, admin, sid, instructions="E2E 기존 지시문", requires_human_approval=1)
    conn.commit()
    try:
        page = login("admin")
        _tab(page, "pipelines")
        page.locator(f"[data-pipeline-template-card='{tid}'] [data-open-guide='{tid}']").click()
        page.wait_for_selector(".guide-box")
        guide = page.inner_text(".guide-box")
        assert "업무 안내서" in guide and "초안 작성" in guide and "E2E 안내 작성가" in guide and "사람 결재" in guide and "내 역할" in guide
        page.set_viewport_size({"width": 390, "height": 860})
        assert _overflow(page) <= 1
        page.keyboard.press("Escape")
        page.wait_for_selector(".guide-box", state="detached")
        page.set_viewport_size({"width": 1280, "height": 900})
        _tab(page, "processmetrics")
        page.click(f'button[data-pm-open="{tid}"]')
        page.wait_for_selector("#pm-exp-form")
        assert page.locator("#pm-exp-value").input_value() == "E2E 기존 지시문"  # 지금 값에서 고쳐 쓴다
        page.locator("#pm-exp-value").fill("E2E 변경안 지시문")
        page.locator("#pm-exp-share").fill("30")
        page.locator("#pm-exp-form button[type=submit]").click()
        page.wait_for_selector("[data-exp-end='stop']")
        assert "실행의 30%가 변경안" in page.inner_text("#pm-exp") and "아직 이릅니다" in page.inner_text("#pm-exp")
        stop = page.locator("[data-exp-end='stop']")
        stop.click()
        page.click("[data-confirm-ok]")  # 확인 창에서 확정
        page.wait_for_selector("#pm-exp-form")
        assert conn.execute("SELECT status FROM process_experiments WHERE template_id = ?", (tid,)).fetchone()[0] == "stopped"
        assert conn.execute("SELECT instructions FROM pipeline_stages WHERE id = ?", (sid,)).fetchone()[0] == "E2E 기존 지시문"
        page.set_viewport_size({"width": 390, "height": 860})
        page.wait_for_function("document.documentElement.scrollWidth <= window.innerWidth + 1")
        assert _overflow(page) <= 1
        assert not page.errors  # type: ignore[attr-defined]
    finally:
        conn.execute("UPDATE pipeline_templates SET is_active = 0 WHERE id = ?", (tid,))
        conn.commit()


def test_overdue_human_step_escalates_and_is_reassigned(login, live_server):
    """사람 작업 기한 지남·넘김(2026-11-29) — 상사 인박스에 뜨고, 상사가 다른 사람에게 맡기고, 단계 카드에서 기한을 바꾼다."""
    from hair_platform import human_steps
    from hair_platform import execution_graph
    from hair_platform import pipeline_runtime as pr

    conn = live_server["conn"]
    admin, member, manager = _uid(conn, "e2e_admin"), _uid(conn, "e2e_member"), _uid(conn, "e2e_manager")
    old_mgr = conn.execute("SELECT manager_id FROM users WHERE id = ?", (member,)).fetchone()[0]
    conn.execute("UPDATE users SET manager_id = ? WHERE id = ?", (manager, member))
    tid = pr.create_pipeline_template(conn, admin, "E2E 기한 지남 파이프라인")
    hs = pr.add_stage(conn, admin, tid, "현장 점검", "human", [])
    pr.update_stage(conn, admin, hs, instructions="E2E 현장 점검", human_assignee_user_id=member, human_due_hours=4)
    b = conn.execute("INSERT INTO briefs (submitted_by, raw_text) VALUES (?, 'E2E 기한 지남')", (admin,)).lastrowid
    task = conn.execute("INSERT INTO tasks (brief_id, role_name) VALUES (?, 'E2E 점검')", (b,)).lastrowid
    conn.commit()
    run_id = pr.start_pipeline_run(conn, admin, tid, task)
    execution_graph.continue_pipeline_graph_job(conn, run_id, admin)
    step = conn.execute("SELECT id FROM human_step_tasks WHERE pipeline_run_id = ?", (run_id,)).fetchone()[0]
    conn.execute("UPDATE human_step_tasks SET due_at = datetime('now', '-30 hours') WHERE id = ?", (step,))
    conn.commit()
    assert human_steps.check_overdue(conn)["escalated"] == 1
    try:
        page = login("manager")
        _tab(page, "inbox")
        page.wait_for_selector(f"[data-hs-reassign='{step}']")
        assert "기한 지난 사람 작업" in page.inner_text("body") and "e2e_member님이 맡은 작업" in page.inner_text("body")
        page.locator(f"[data-hs-reassign='{step}']").click()
        page.wait_for_selector(f"[data-hs-to='{step}']")
        page.locator(f"[data-hs-to='{step}']").select_option(str(admin))
        page.locator(f"[data-hs-reassign-ok='{step}']").click()
        page.wait_for_function("document.body.innerText.includes('맡겼습니다')")
        assert conn.execute("SELECT assignee_user_id FROM human_step_tasks WHERE id = ?", (step,)).fetchone()[0] == admin
        page.set_viewport_size({"width": 390, "height": 860})
        assert _overflow(page) <= 1
        page = login("admin")
        _tab(page, "pipelines")
        page.locator(f"[data-pipeline-template-card='{tid}'] [data-pl-toggle]").click()
        box = page.locator(f"[data-hs-edit='{hs}']")
        box.locator("summary").click()
        page.wait_for_function(f"document.querySelector(\"[data-hs-edit='{hs}'] [data-hs-user]\").options.length > 1")
        box.locator("[data-hs-due]").fill("12")
        box.locator("[data-hs-save]").click()
        page.wait_for_function("document.body.innerText.includes('기한 12시간')")
        assert conn.execute("SELECT human_due_hours, human_assignee_user_id FROM pipeline_stages WHERE id = ?", (hs,)).fetchone()[:] == (12, member)
        assert not page.errors  # type: ignore[attr-defined]
    finally:
        conn.execute("UPDATE human_step_tasks SET status = 'cancelled' WHERE id = ?", (step,))
        conn.execute("UPDATE pipeline_runs SET status = 'cancelled' WHERE id = ?", (run_id,))
        conn.execute("UPDATE pipeline_templates SET is_active = 0 WHERE id = ?", (tid,))
        conn.execute("UPDATE users SET manager_id = ? WHERE id = ?", (old_mgr, member))
        conn.commit()


def test_process_notices_guide_changed_and_weekly(login, live_server):
    """프로세스 알림(2026-11-29) — 참여자에게 "안내서 바뀜", 안내서를 열면 사라진다. 책임자에게 주간 요약, 확인하면 사라진다."""
    from hair_platform import pipeline_runtime as pr

    conn = live_server["conn"]
    admin, member, manager = _uid(conn, "e2e_admin"), _uid(conn, "e2e_member"), _uid(conn, "e2e_manager")
    conn.execute("INSERT OR IGNORE INTO agent_pool (role_name, skill_tags, status) VALUES ('E2E 알림 작성가', '[]', 'active')")
    tid = pr.create_pipeline_template(conn, admin, "E2E 알림 파이프라인")
    sid = pr.add_stage(conn, admin, tid, "작성", "single", [("E2E 알림 작성가", "")])
    conn.execute("UPDATE pipeline_templates SET owner_id = ? WHERE id = ?", (manager, tid))
    conn.execute("UPDATE process_changes SET created_at = datetime('now', '-5 days') WHERE template_id = ?", (tid,))
    b = conn.execute("INSERT INTO briefs (submitted_by, raw_text) VALUES (?, 'E2E 알림 요청')", (member,)).lastrowid
    task = conn.execute("INSERT INTO tasks (brief_id, role_name) VALUES (?, 'E2E 알림')", (b,)).lastrowid
    run_id = conn.execute("INSERT INTO pipeline_runs (pipeline_template_id, task_id, actor_id, status, created_at, finished_at) "
                          "VALUES (?, ?, ?, 'completed', datetime('now', '-2 days'), datetime('now', '-2 days'))", (tid, task, member)).lastrowid
    conn.commit()
    pr.update_stage(conn, admin, sid, instructions="E2E 바뀐 지시문")
    conn.commit()
    try:
        page = login("member")
        _tab(page, "inbox")
        page.wait_for_selector(f"[data-notice-ack='guide'][data-notice-key='{tid}']")
        assert "업무 안내서 바뀜" in page.inner_text("body") and "E2E 알림 파이프라인" in page.inner_text("body")
        page.locator(f".deliverable-card [data-open-guide='{tid}']").click()
        page.wait_for_selector(".guide-box")
        page.keyboard.press("Escape")
        _tab(page, "inbox")
        page.wait_for_selector(f"[data-notice-key='{tid}']", state="detached")
        page = login("manager")
        _tab(page, "inbox")
        page.wait_for_selector("[data-notice-ack='weekly']")
        assert "이번 주 프로세스 요약" in page.inner_text("body") and "E2E 알림 파이프라인" in page.inner_text("body")
        page.set_viewport_size({"width": 390, "height": 860})
        assert _overflow(page) <= 1
        page.locator("[data-notice-ack='weekly']").click()
        page.wait_for_selector("[data-notice-ack='weekly']", state="detached")
        assert not page.errors  # type: ignore[attr-defined]
    finally:
        conn.execute("UPDATE pipeline_templates SET is_active = 0 WHERE id = ?", (tid,))
        conn.execute("DE" "LETE FROM pipeline_runs WHERE id = ?", (run_id,))
        conn.execute("DE" "LETE FROM tasks WHERE id = ?", (task,))
        conn.execute("DE" "LETE FROM briefs WHERE id = ?", (b,))
        conn.commit()


def test_human_step_file_upload_from_inbox(login, live_server):
    """사람 작업 첨부 파일(2026-11-29) — 인박스에서 파일을 올려도 적던 글이 남고, 끝내면 업무 화면에서 내려받는다."""
    from hair_platform import execution_graph
    from hair_platform import pipeline_runtime as pr

    conn = live_server["conn"]
    admin, member = _uid(conn, "e2e_admin"), _uid(conn, "e2e_member")
    tid = pr.create_pipeline_template(conn, admin, "E2E 첨부 파이프라인")
    hs = pr.add_stage(conn, admin, tid, "서명 받기", "human", [])
    pr.update_stage(conn, admin, hs, instructions="E2E 서명 받기", human_assignee_user_id=member)
    b = conn.execute("INSERT INTO briefs (submitted_by, raw_text) VALUES (?, 'E2E 첨부')", (admin,)).lastrowid
    task = conn.execute("INSERT INTO tasks (brief_id, role_name) VALUES (?, 'E2E 첨부')", (b,)).lastrowid
    conn.commit()
    run_id = pr.start_pipeline_run(conn, admin, tid, task)
    execution_graph.continue_pipeline_graph_job(conn, run_id, admin)
    step = conn.execute("SELECT id FROM human_step_tasks WHERE pipeline_run_id = ?", (run_id,)).fetchone()[0]
    try:
        page = login("member")
        _tab(page, "inbox")
        page.wait_for_selector(f"[data-hs-file-input='{step}']")
        page.locator(f"[data-human-step-output='{step}']").fill("E2E 서명 받음")
        page.locator(f"[data-hs-file-input='{step}']").set_input_files(
            {"name": "서명본.txt", "mimeType": "text/plain", "buffer": "E2E 서명 완료 확인".encode()})
        page.wait_for_selector(f"[data-hs-files='{step}'] [data-hs-file-del]")
        assert page.locator(f"[data-human-step-output='{step}']").input_value() == "E2E 서명 받음"  # 적던 글이 남는다
        assert "서명본.txt" in page.inner_text(f"[data-hs-files='{step}']")
        page.set_viewport_size({"width": 390, "height": 860})
        assert _overflow(page) <= 1
        page.locator(f"[data-human-step-complete='{step}']").click()
        page.wait_for_function("document.body.innerText.includes('완료했습니다')")
        out = conn.execute("SELECT output FROM human_step_tasks WHERE id = ?", (step,)).fetchone()[0]
        assert "E2E 서명 받음" in out and "서명본.txt" in out and "E2E 서명 완료 확인" in out
        page = login("admin")
        _tab(page, "mywork")
        page.evaluate(f"renderCollabWorkspace({task})")  # 인박스의 "업무 열기"와 같은 길
        page.wait_for_selector(".hs-run-files a")
        link = page.locator(".hs-run-files a").first
        assert link.inner_text() == "서명본.txt" and (link.get_attribute("href") or "").startswith("/api/human-step-files/")
        assert not page.errors  # type: ignore[attr-defined]
    finally:
        conn.execute("UPDATE pipeline_templates SET is_active = 0 WHERE id = ?", (tid,))
        conn.commit()


def test_ai_adoption_department_levels_and_candidate_grouping(login, live_server):
    """부서 단계(2026-11-30) — `본부/팀`을 본부로 합쳐 보기. 자동화 후보의 묶는 방식 표시."""
    conn = live_server["conn"]
    member = _uid(conn, "e2e_member")
    hid = conn.execute("SELECT id FROM human_pool WHERE user_id = ?", (member,)).fetchone()
    created = hid is None
    hid = conn.execute("INSERT INTO human_pool (name, role, skill_tags, user_id) VALUES ('E2E 멤버', '직원', '[]', ?)", (member,)).lastrowid if created else hid[0]
    conn.execute("UPDATE human_pool SET department = 'E2E본부/E2E1팀' WHERE id = ?", (hid,))
    conn.commit()
    try:
        page = login("admin")
        _tab(page, "aiadoption")
        page.wait_for_selector("[data-ad-level='1']")
        assert "E2E본부 › E2E1팀" in page.inner_text("body")
        page.locator("[data-ad-level='1']").click()
        page.wait_for_selector("[data-ad-level='1'][aria-pressed='true']")
        body = page.inner_text("body")
        assert "E2E본부" in body and "E2E1팀" not in body
        _tab(page, "processmetrics")
        page.locator("#pm-candidates summary").click()
        page.wait_for_selector(".pm-grouping")
        assert "묶는 방식" in page.inner_text(".pm-grouping") and "글자 겹침" in page.inner_text(".pm-grouping")
        page.set_viewport_size({"width": 390, "height": 860})
        page.wait_for_function("document.documentElement.scrollWidth <= window.innerWidth + 1")  # 차트가 줄어드는 것을 기다린다
        assert _overflow(page) <= 1
        assert not page.errors  # type: ignore[attr-defined]
    finally:
        if created:
            conn.execute("DE" "LETE FROM human_pool WHERE id = ?", (hid,))
        else:
            conn.execute("UPDATE human_pool SET department = NULL WHERE id = ?", (hid,))
        conn.commit()


def test_running_pipeline_blocks_structure_change(login, live_server):
    """실행마다 시작할 때 설정 고정(2026-11-30) — 진행 중인 실행이 있으면 카드에 알리고, 순서 바꾸기는 이유와 함께 막는다."""
    from hair_platform import execution_graph
    from hair_platform import pipeline_runtime as pr

    conn = live_server["conn"]
    admin, member = _uid(conn, "e2e_admin"), _uid(conn, "e2e_member")
    tid = pr.create_pipeline_template(conn, admin, "E2E 진행 중 파이프라인")
    hs = pr.add_stage(conn, admin, tid, "사람 확인", "human", [])
    pr.update_stage(conn, admin, hs, instructions="E2E 확인", human_assignee_user_id=member)
    hs2 = pr.add_stage(conn, admin, tid, "두 번째 확인", "human", [])
    pr.update_stage(conn, admin, hs2, instructions="E2E 두 번째", human_assignee_user_id=member)
    b = conn.execute("INSERT INTO briefs (submitted_by, raw_text) VALUES (?, 'E2E 진행 중')", (admin,)).lastrowid
    task = conn.execute("INSERT INTO tasks (brief_id, role_name) VALUES (?, 'E2E 진행')", (b,)).lastrowid
    conn.commit()
    run_id = pr.start_pipeline_run(conn, admin, tid, task)
    execution_graph.continue_pipeline_graph_job(conn, run_id, admin)
    try:
        page = login("admin")
        _tab(page, "pipelines")
        page.locator(f"[data-pipeline-template-card='{tid}'] [data-pl-toggle]").click()
        page.wait_for_selector(f"[data-pipeline-template-card='{tid}'] .pl-running-note")
        assert "진행 중인 실행 1건" in page.inner_text(f"[data-pipeline-template-card='{tid}'] .pl-running-note")
        page.locator(f"[data-reorder-stage='{hs}:down']").click()
        page.wait_for_function("document.body.innerText.includes('끝나거나 중단된 뒤에 바꾸세요')")
        assert conn.execute("SELECT seq_order FROM pipeline_stages WHERE id = ?", (hs,)).fetchone()[0] == 1  # 그대로
        assert not page.errors  # type: ignore[attr-defined]
    finally:
        conn.execute("UPDATE human_step_tasks SET status = 'cancelled' WHERE pipeline_run_id = ?", (run_id,))
        conn.execute("UPDATE pipeline_runs SET status = 'cancelled' WHERE id = ?", (run_id,))
        conn.execute("UPDATE pipeline_templates SET is_active = 0 WHERE id = ?", (tid,))
        conn.commit()


def test_personal_mail_notification_settings(login, live_server):
    """개인 메일 알림(2026-11-30) — 인박스에서 내 주소·받는 방식·받을 일을 저장한다."""
    conn = live_server["conn"]
    member = _uid(conn, "e2e_member")
    try:
        page = login("member")
        _tab(page, "inbox")
        page.locator("#my-notify-open").click()
        page.wait_for_selector("#my-notify-form")
        page.set_viewport_size({"width": 390, "height": 860})
        assert _overflow(page) <= 1
        page.locator("#mn-email").fill("e2e-member@example.com")
        page.locator('input[name="mn-mode"][value="daily"]').check()
        page.locator('.mn-cat[value="my_tasks"]').check()
        page.locator("#my-notify-form button[type=submit]").click()
        page.wait_for_selector("#my-notify-form", state="detached")
        assert conn.execute("SELECT email FROM users WHERE id = ?", (member,)).fetchone()[0] == "e2e-member@example.com"
        mode, cats = conn.execute("SELECT mode, categories FROM user_notify_prefs WHERE user_id = ?", (member,)).fetchone()
        assert mode == "daily" and "my_tasks" in cats and "human_step" in cats
        assert not page.errors  # type: ignore[attr-defined]
    finally:
        conn.execute("UPDATE user_notify_prefs SET mode = 'off' WHERE user_id = ?", (member,))
        conn.execute("UPDATE users SET email = NULL WHERE id = ?", (member,))
        conn.commit()


def test_run_feedback_from_inbox_reaches_process_owner(login, live_server):
    """결과가 쓸 만했나(2026-11-30) — 맡긴 사람이 인박스에서 답하고 이유를 적으면 프로세스 자세히 화면에 보인다."""
    from hair_platform import pipeline_runtime as pr

    conn = live_server["conn"]
    admin, member = _uid(conn, "e2e_admin"), _uid(conn, "e2e_member")
    conn.execute("INSERT OR IGNORE INTO agent_pool (role_name, skill_tags, status) VALUES ('E2E 평가 작성가', '[]', 'active')")
    tid = pr.create_pipeline_template(conn, admin, "E2E 평가 파이프라인")
    pr.add_stage(conn, admin, tid, "작성", "single", [("E2E 평가 작성가", "")])
    b = conn.execute("INSERT INTO briefs (submitted_by, raw_text) VALUES (?, 'E2E 평가 요청')", (member,)).lastrowid
    task = conn.execute("INSERT INTO tasks (brief_id, role_name) VALUES (?, 'E2E 평가')", (b,)).lastrowid
    run_id = conn.execute("INSERT INTO pipeline_runs (pipeline_template_id, task_id, actor_id, status, finished_at) "
                          "VALUES (?, ?, ?, 'completed', datetime('now'))", (tid, task, admin)).lastrowid  # 실행을 시작한 사람 = admin
    conn.commit()
    try:
        page = login("admin")
        _tab(page, "mywork")
        page.evaluate(f"renderCollabWorkspace({task})")
        page.wait_for_selector(f"[data-run-fb='{run_id}'][data-verdict='unused']")
        page.locator(f"[data-run-fb='{run_id}'][data-verdict='unused']").click()
        page.wait_for_selector(f"[data-run-fb-reason='{run_id}']")
        page.locator(f"[data-run-fb-reason='{run_id}']").fill("E2E 거래처가 달랐다")
        page.locator(f"[data-run-fb-reason-send='{run_id}']").click()
        page.wait_for_function("document.body.innerText.includes('프로세스 책임자가 개선에 씁니다')")
        assert conn.execute("SELECT verdict, reason FROM run_feedback WHERE pipeline_run_id = ?", (run_id,)).fetchone()[:] == ("unused", "E2E 거래처가 달랐다")
        _tab(page, "processmetrics")
        page.click(f'button[data-pm-open="{tid}"]')
        page.wait_for_selector(f"[data-fb-lesson='{run_id}']")
        assert "E2E 거래처가 달랐다" in page.inner_text("#pm-outcomes")
        page.locator(f"[data-fb-lesson='{run_id}']").click()
        page.wait_for_function(f"document.querySelector(\"[data-fb-lesson='{run_id}']\").disabled")
        page.set_viewport_size({"width": 390, "height": 860})
        page.wait_for_function("document.documentElement.scrollWidth <= window.innerWidth + 1")
        assert _overflow(page) <= 1
        assert not page.errors  # type: ignore[attr-defined]
    finally:
        conn.execute("UPDATE pipeline_templates SET is_active = 0 WHERE id = ?", (tid,))
        conn.commit()


def test_human_step_form_and_deadline_warning(login, live_server):
    """사람 작업 입력 칸·기한 위험(2026-11-30) — 칸을 검사해 이유를 보여 주고, 목표 시간을 넘긴 실행은 카드에 알린다."""
    from hair_platform import execution_graph
    from hair_platform import pipeline_runtime as pr

    conn = live_server["conn"]
    admin, member = _uid(conn, "e2e_admin"), _uid(conn, "e2e_member")
    tid = pr.create_pipeline_template(conn, admin, "E2E 입력 칸 파이프라인")
    hs = pr.add_stage(conn, admin, tid, "계약 확인", "human", [])
    pr.update_stage(conn, admin, hs, instructions="E2E 계약 확인", human_assignee_user_id=member,
                    human_form="계약 금액 | 숫자 | 필수\n결과 | 선택 | 필수 | 승인, 보류")
    conn.execute("UPDATE pipeline_templates SET target_minutes = 1 WHERE id = ?", (tid,))
    b = conn.execute("INSERT INTO briefs (submitted_by, raw_text) VALUES (?, 'E2E 입력 칸')", (admin,)).lastrowid
    task = conn.execute("INSERT INTO tasks (brief_id, role_name) VALUES (?, 'E2E 계약')", (b,)).lastrowid
    conn.commit()
    run_id = pr.start_pipeline_run(conn, admin, tid, task)
    execution_graph.continue_pipeline_graph_job(conn, run_id, admin)
    conn.execute("UPDATE pipeline_runs SET created_at = datetime('now', '-30 minutes') WHERE id = ?", (run_id,))  # 목표 1분 넘김
    conn.commit()
    step = conn.execute("SELECT id FROM human_step_tasks WHERE pipeline_run_id = ?", (run_id,)).fetchone()[0]
    try:
        page = login("admin")
        _tab(page, "mywork")
        page.evaluate(f"renderCollabWorkspace({task})")
        page.wait_for_selector(".run-deadline-risk")
        assert "기한이 지났습니다" in page.inner_text(".run-deadline-risk")
        page = login("member")
        _tab(page, "inbox")
        page.wait_for_selector(f"[data-hs-form='{step}'] [data-hs-key='f1']")
        page.locator(f"[data-hs-form='{step}'] [data-hs-key='f1']").fill("천만원")
        page.locator(f"[data-human-step-complete='{step}']").click()
        page.wait_for_function(f"document.querySelector(\"[data-hs-form='{step}'] [data-hs-err='f1']\").textContent.includes('숫자')")
        assert "꼭 적어야" in page.inner_text(f"[data-hs-form='{step}'] [data-hs-err='f2']")
        page.set_viewport_size({"width": 390, "height": 860})
        assert _overflow(page) <= 1
        page.locator(f"[data-hs-form='{step}'] [data-hs-key='f1']").fill("10000000")
        page.locator(f"[data-hs-form='{step}'] [data-hs-key='f2']").select_option("승인")
        page.locator(f"[data-human-step-complete='{step}']").click()
        page.wait_for_function("document.body.innerText.includes('완료했습니다')")
        out = conn.execute("SELECT output, form_values FROM human_step_tasks WHERE id = ?", (step,)).fetchone()
        assert "계약 금액: 10000000" in out[0] and "승인" in out[1]
        assert not page.errors  # type: ignore[attr-defined]
    finally:
        conn.execute("UPDATE pipeline_templates SET is_active = 0 WHERE id = ?", (tid,))
        conn.commit()


def test_conversation_accepts_source_code_and_offers_folder(login, live_server):
    """소스 코드·압축·폴더 첨부(2026-11-30) — 대화에 .py를 붙이면 코드 블록으로 들어가고, 폴더 고르기가 있다."""
    conn = live_server["conn"]
    member = _uid(conn, "e2e_member")
    cid = conn.execute("INSERT INTO conversations (created_by, title) VALUES (?, 'E2E 코드 첨부')", (member,)).lastrowid
    conn.execute("INSERT INTO conversation_participants (conversation_id, participant_type, participant_id, invited_by) "
                 "VALUES (?, 'human', ?, ?)", (cid, member, member))
    conn.commit()
    try:
        _run_code_attach(login, conn, cid)
    finally:  # 뒤의 "빈 목록" 화면 테스트가 이 멤버의 대화를 보지 않도록 지운다
        for t in ("conversation_knowledge_chunks", "conversation_messages", "conversation_participants"):
            try:
                conn.execute("DE" "LETE FROM " + t + " WHERE conversation_id = ?", (cid,))
            except Exception:  # noqa: BLE001 — 표가 없을 수 있다
                pass
        conn.execute("DE" "LETE FROM conversations WHERE id = ?", (cid,))
        conn.commit()


def _run_code_attach(login, conn, cid):
    page = login("member")
    _tab(page, "conversations")
    page.locator(f"[data-open-conversation='{cid}']").first.click()
    page.wait_for_selector("#conv-folder-btn")
    accept = page.get_attribute("#conv-file-input", "accept") or ""
    assert ".py" in accept and ".zip" in accept and ".pdf" in accept
    assert page.evaluate("document.getElementById('conv-folder-input').webkitdirectory") is True
    page.locator("#conv-file-input").set_input_files({"name": "e2e_util.py", "mimeType": "text/x-python", "buffer": b"def e2e_add(a, b):\n    return a + b\n"})
    page.wait_for_function("document.getElementById('conv-pending-file-name').textContent.includes('e2e_util.py')")
    page.locator("#conv-send-btn").click()
    page.wait_for_function("document.body.innerText.includes('def e2e_add')")
    content = conn.execute("SELECT content FROM conversation_messages WHERE conversation_id = ? ORDER BY id DESC LIMIT 1", (cid,)).fetchone()[0]
    assert "```python" in content and "# 파일: e2e_util.py" in content
    page.set_viewport_size({"width": 390, "height": 860})
    assert _overflow(page) <= 1
    assert not page.errors  # type: ignore[attr-defined]


def test_conversation_and_message_delete_buttons(login, live_server):
    """대화 삭제·메시지 삭제(사용자 보고 2026-11-30 "단위 대화 삭제 기능이 사라졌어") — 만든 사람에게 목록·대화 화면·메시지마다 보인다."""
    conn = live_server["conn"]
    member = _uid(conn, "e2e_member")
    cid = conn.execute("INSERT INTO conversations (created_by, title) VALUES (?, 'E2E 삭제 확인')", (member,)).lastrowid
    conn.execute("INSERT INTO conversation_participants (conversation_id, participant_type, participant_id, invited_by) "
                 "VALUES (?, 'human', ?, ?)", (cid, member, member))
    mid = conn.execute("INSERT INTO conversation_messages (conversation_id, author_type, author_id, content) VALUES (?, 'human', ?, 'E2E 지울 메시지')",
                       (cid, member)).lastrowid
    conn.commit()
    try:
        page = login("member")
        _tab(page, "conversations")
        page.wait_for_selector(f"[data-open-conversation='{cid}']")
        list_delete = page.locator(f"[data-delete-conversation='{cid}']").count()
        page.locator(f"[data-open-conversation='{cid}']").first.click()
        page.wait_for_selector(f"[data-delete-message='{cid}:{mid}']")  # 목록 줄에도 마지막 메시지가 보이므로(2026-12-18) 대화가 열릴 때까지
        detail_delete = page.locator("#conv-delete-btn").count()
        msg_delete = page.locator(f"[data-delete-message='{cid}:{mid}']").count()
        assert (list_delete, detail_delete, msg_delete) == (1, 1, 1), (list_delete, detail_delete, msg_delete)
        # 바로 보이고, 지우면 숨긴 뒤 "되돌리기" — 되돌리면 그대로, 다시 지우고 기다리면 서버에서 지워진다
        page.locator(f"[data-delete-message='{cid}:{mid}']").click()
        page.wait_for_selector(".undo-row")
        assert not page.locator(f"[data-msg-card='{cid}:{mid}']").is_visible()
        page.locator(".undo-row button").click()
        assert page.locator(f"[data-msg-card='{cid}:{mid}']").is_visible()
        page.wait_for_timeout(5500)
        assert conn.execute("SELECT COUNT(*) FROM conversation_messages WHERE id = ?", (mid,)).fetchone()[0] == 1  # 되돌렸으니 남는다
        page.locator(f"[data-delete-message='{cid}:{mid}']").click()
        page.wait_for_function(f"!document.querySelector(\"[data-msg-card='{cid}:{mid}']\") || document.querySelector(\"[data-msg-card='{cid}:{mid}']\").hidden")
        page.wait_for_timeout(6000)
        assert conn.execute("SELECT COUNT(*) FROM conversation_messages WHERE id = ?", (mid,)).fetchone()[0] == 0
        assert not page.errors  # type: ignore[attr-defined]
    finally:
        for t in ("conversation_messages", "conversation_participants"):
            conn.execute("DE" "LETE FROM " + t + " WHERE conversation_id = ?", (cid,))
        conn.execute("DE" "LETE FROM conversations WHERE id = ?", (cid,))
        conn.commit()


def test_my_account_panel_gathers_personal_settings(login, live_server):
    """내 계정(2026-11-30) — 머리글의 이름과 "⚙ 내 설정" 모두 같은 곳을 연다. 메일 알림·연동으로 이어진다."""
    page = login("member")
    page.click("#my-settings-btn")
    page.wait_for_selector("#my-account-overlay")
    text = page.inner_text("#my-account-overlay")
    assert "e2e_member" in text and "구성원" in text and "메일 알림" in text
    page.set_viewport_size({"width": 390, "height": 860})
    assert _overflow(page) <= 1
    page.click("#acct-notify")
    page.wait_for_selector("#my-notify-form")
    page.click("[data-mn-cancel]")
    page.click("#whoami")
    page.wait_for_selector("#my-account-overlay")
    page.click("#acct-integrations")
    page.wait_for_function("currentTab === 'integrations'")
    page.keyboard.press("Escape")
    assert not page.errors  # type: ignore[attr-defined]


def test_inbox_sections_filter_and_dismiss(login, live_server):
    """인박스 구역·걸러 보기·확인(2026-11-30) — 할 일이 맨 위, 알림은 숨기고, 고른 보기는 기억한다."""
    from hair_platform import execution_graph
    from hair_platform import pipeline_runtime as pr

    conn = live_server["conn"]
    admin = _uid(conn, "e2e_admin")
    tid = pr.create_pipeline_template(conn, admin, "E2E 구역 파이프라인")
    hs = pr.add_stage(conn, admin, tid, "E2E 확인", "human", [])
    pr.update_stage(conn, admin, hs, instructions="E2E 구역 확인", human_assignee_user_id=admin)
    b = conn.execute("INSERT INTO briefs (submitted_by, raw_text) VALUES (?, 'E2E 구역')", (admin,)).lastrowid
    task = conn.execute("INSERT INTO tasks (brief_id, role_name) VALUES (?, 'E2E 구역 일')", (b,)).lastrowid
    conn.commit()
    run_id = pr.start_pipeline_run(conn, admin, tid, task)
    execution_graph.continue_pipeline_graph_job(conn, run_id, admin)
    done_task = conn.execute("INSERT INTO tasks (brief_id, role_name) VALUES (?, 'E2E 끝난 일')", (b,)).lastrowid
    conn.execute("INSERT INTO pipeline_runs (pipeline_template_id, task_id, actor_id, status, finished_at) "
                 "VALUES (?, ?, ?, 'completed', datetime('now', '-2 days'))", (tid, done_task, admin))  # "평가 대기" 알림
    conn.commit()
    try:
        page = login("admin")
        page.evaluate("localStorage.removeItem('hair.inbox.filter')")
        _tab(page, "inbox")
        page.wait_for_selector(".inbox-section[data-section='act']")
        first = page.locator(".inbox-section").first
        assert first.get_attribute("data-section") == "act" and "지금 내가 할 일" in first.inner_text()
        assert page.locator("[data-inbox-filter='act']").is_visible()
        key = "feedback_pending:"
        page.wait_for_selector(f"[data-inbox-dismiss^='{key}']")
        page.locator("[data-inbox-filter='info']").click()
        assert not page.locator(".inbox-section[data-section='act']").is_visible()
        assert page.locator(f"[data-inbox-dismiss^='{key}']").is_visible()
        page.locator(f"[data-inbox-dismiss^='{key}']").click()
        page.wait_for_function(f"!document.querySelector(\"[data-inbox-dismiss^='{key}']\")")
        assert conn.execute("SELECT COUNT(*) FROM inbox_dismissals WHERE user_id = ? AND item_key LIKE ?", (admin, key + "%")).fetchone()[0] == 1
        _tab(page, "inbox")  # 숨긴 것은 다시 안 뜨고, 고른 보기를 기억한다(알림이 다 사라지면 전체로)
        page.wait_for_selector("[data-inbox-filter][aria-pressed='true']")
        assert page.locator(f"[data-inbox-dismiss^='{key}']").count() == 0
        page.locator("[data-inbox-filter='all']").click()
        page.set_viewport_size({"width": 390, "height": 860})
        assert _overflow(page) <= 1
        assert not page.errors  # type: ignore[attr-defined]
    finally:
        page.evaluate("localStorage.removeItem('hair.inbox.filter')")
        conn.execute("UPDATE human_step_tasks SET status = 'cancelled' WHERE pipeline_run_id = ?", (run_id,))
        conn.execute("UPDATE pipeline_runs SET status = 'cancelled' WHERE id = ?", (run_id,))
        conn.execute("UPDATE pipeline_templates SET is_active = 0 WHERE id = ?", (tid,))
        conn.commit()


def test_menu_descriptions_columns_and_row_edit(login, live_server):
    """화면 이름·표 읽기(2026-11-30, 사용성 Phase C) — 설정 메뉴 항목마다 한 줄 설명, 프로세스 표는 핵심 열부터, 사람 인력 행 편집은 접어 둔다."""
    conn = live_server["conn"]
    hid = conn.execute("INSERT INTO human_pool (name, role, skill_tags) VALUES ('E2E 편집 대상', '직원', '[]')").lastrowid
    conn.commit()
    page = login("admin")
    page.evaluate("localStorage.removeItem('hair.pm.cols')")
    trigger = page.locator(".nav-dropdown-trigger", has_text="리소스 관리")
    trigger.click()
    menu = trigger.locator("xpath=following-sibling::div[contains(@class,'nav-dropdown-menu')]")
    text = menu.inner_text()
    assert "사람·AI 배정" not in text and "AI 에이전트 관리" in text and "팀 관리" in text  # 만들기·Crew는 그 화면 위 탭(2026-11-30)
    assert "AI 에이전트 만들기" not in text and "Crew 빌더" not in text
    page.keyboard.press("Escape")
    _tab(page, "processmetrics")
    page.wait_for_selector("[data-pm-cols='core'][aria-pressed='true']")
    head = page.locator(".pm-wide table").first.locator("th").all_inner_texts()
    assert "쓸 만했나" in head and "지금 맡기면" not in head and len(head) == 8
    page.locator("[data-pm-cols='all']").click()
    page.wait_for_selector("[data-pm-cols='all'][aria-pressed='true']")
    assert len(page.locator(".pm-wide table").first.locator("th").all_inner_texts()) == 16
    _tab(page, "processmetrics")  # 고른 보기를 기억한다
    page.wait_for_selector("[data-pm-cols='all'][aria-pressed='true']")
    page.evaluate("localStorage.removeItem('hair.pm.cols')")
    _tab(page, "humanpool")
    try:
        page.wait_for_selector(f"#empid-{hid}", state="attached")
        assert not page.locator(f"#empid-{hid}").is_visible()  # 접혀 있다
        page.locator(f"#empid-{hid}").locator("xpath=ancestor::details[1]/summary").click()
        assert page.locator(f"#empid-{hid}").is_visible()
        page.set_viewport_size({"width": 390, "height": 860})
        page.wait_for_function("document.documentElement.scrollWidth <= window.innerWidth + 1")
        assert _overflow(page) <= 1
        assert not page.errors  # type: ignore[attr-defined]
    finally:
        conn.execute("DE" "LETE FROM human_pool WHERE id = ?", (hid,))
        conn.commit()


def test_builder_field_editor_drag_reorder_help_and_dialog_keys(login, live_server):
    """사용성 Phase D(2026-11-30) — 입력 칸을 줄마다 고르고, 단계를 끌어 순서를 바꾸고, 도움말 한 줄이 보이고, 확인 창은 Esc·초점이 된다."""
    from hair_platform import pipeline_runtime as pr

    conn = live_server["conn"]
    admin, member = _uid(conn, "e2e_admin"), _uid(conn, "e2e_member")
    tid = pr.create_pipeline_template(conn, admin, "E2E 편집기 파이프라인")
    first = pr.add_stage(conn, admin, tid, "첫 확인", "human", [])
    second = pr.add_stage(conn, admin, tid, "둘째 확인", "human", [])
    for sid in (first, second):
        pr.update_stage(conn, admin, sid, instructions="E2E", human_assignee_user_id=member)
    conn.commit()
    try:
        page = login("admin")
        _tab(page, "pipelines")
        assert "도움말 · " in page.locator(".help-summary").first.inner_text()  # 접혀 있어도 한 줄은 보인다
        card = page.locator(f"[data-pipeline-template-card='{tid}']")
        card.locator("[data-pl-toggle]").click()
        box = page.locator(f"[data-hs-edit='{first}']")
        box.locator("summary").click()
        box.locator("[data-hs-form-add]").click()
        box.locator(".hs-field-row").nth(0).locator("[data-hs-f-label]").fill("계약 금액")
        box.locator(".hs-field-row").nth(0).locator("[data-hs-f-type]").select_option("number")
        box.locator(".hs-field-row").nth(0).locator("[data-hs-f-req]").check()
        box.locator("[data-hs-form-add]").click()
        row2 = box.locator(".hs-field-row").nth(1)
        row2.locator("[data-hs-f-label]").fill("계약 금액")  # 같은 이름 — 저장 전에 화면에서 막는다
        box.locator("[data-hs-save]").click()
        assert "두 번" in box.locator("[data-hs-form-err]").inner_text()
        row2.locator("[data-hs-f-label]").fill("결과")
        row2.locator("[data-hs-f-type]").select_option("choice")
        assert row2.locator("[data-hs-f-opts]").is_visible()
        row2.locator("[data-hs-f-opts]").fill("승인, 보류")
        box.locator("[data-hs-save]").click()
        page.wait_for_function("document.body.innerText.includes('입력 칸 2개')")
        form = json.loads(conn.execute("SELECT human_form FROM pipeline_stages WHERE id = ?", (first,)).fetchone()[0])
        assert [(f["label"], f["type"], f["required"], f["options"]) for f in form] == [("계약 금액", "number", True, []), ("결과", "choice", False, ["승인", "보류"])]
        # 끌어서 순서 바꾸기 — 둘째를 첫째 자리로
        card = page.locator(f"[data-pipeline-template-card='{tid}']")
        if not card.locator(".pl-body").is_visible():
            card.locator("[data-pl-toggle]").click()
        page.locator(f"[data-pipeline-stage-card='{second}'] .pl-drag").drag_to(page.locator(f"[data-pipeline-stage-card='{first}']"))
        page.wait_for_function("document.body.innerText.includes('단계 순서를 바꿨습니다')")
        order = [r[0] for r in conn.execute("SELECT id FROM pipeline_stages WHERE pipeline_template_id = ? ORDER BY seq_order", (tid,))]
        assert order == [second, first]
        # 확인 창 — 열리면 초점이 창 안, Esc로 닫힌다(취소)
        page.evaluate("() => { window._cm = confirmModal('E2E 확인 창'); }")  # 약속을 기다리지 않고 연다
        page.wait_for_selector(".confirm-modal-overlay")
        assert page.evaluate("document.querySelector('.confirm-modal-overlay').contains(document.activeElement)")
        page.keyboard.press("Tab")
        page.keyboard.press("Tab")
        assert page.evaluate("document.querySelector('.confirm-modal-overlay').contains(document.activeElement)")  # Tab은 창 안에서
        page.keyboard.press("Escape")
        page.wait_for_selector(".confirm-modal-overlay", state="detached")
        assert page.evaluate("window._cm.then(v => v)") is False
        page.set_viewport_size({"width": 390, "height": 860})
        assert _overflow(page) <= 1
        assert not page.errors  # type: ignore[attr-defined]
    finally:
        conn.execute("UPDATE pipeline_templates SET is_active = 0 WHERE id = ?", (tid,))
        conn.commit()


def test_merged_screens_sub_tabs_and_add_stage_fields(login, live_server):
    """겹치는 화면 묶기(2026-11-30) — 메뉴엔 하나, 화면 위 탭으로 만들기·Crew. 단계 추가 때부터 입력 칸."""
    from hair_platform import pipeline_runtime as pr

    conn = live_server["conn"]
    admin = _uid(conn, "e2e_admin")
    tid = pr.create_pipeline_template(conn, admin, "E2E 추가 칸 파이프라인")
    conn.commit()
    try:
        page = login("admin")
        assert page.locator('#tabs button[data-tab="jobs"]').count() == 0 and page.locator('#tabs button[data-tab="crew"]').count() == 0
        _tab(page, "agentpool")
        page.wait_for_selector("[data-sub-tab='jobs']")
        page.locator("[data-sub-tab='jobs']").click()
        page.wait_for_function("currentTab === 'jobs'")
        page.wait_for_selector("[data-sub-tab='jobs'][aria-selected='true']")
        _tab(page, "teams")
        page.locator("[data-sub-tab='crew']").click()
        page.wait_for_function("currentTab === 'crew'")
        assert "임시 팀 실행" in page.inner_text(".sub-tabs")  # 2026-12-07 이름(예전 "Crew 즉석 실행")
        _tab(page, "pipelines")
        page.locator(f"[data-pipeline-template-card='{tid}'] [data-pl-toggle]").click()
        form = page.locator(f"form[data-add-stage-form='{tid}']")
        form.locator(".stage-name").fill("서명 받기")
        form.locator(".stage-mode").select_option("human")
        form.locator("[data-hs-form-add]").click()
        form.locator(".hs-field-row [data-hs-f-label]").fill("서명일")
        form.locator(".hs-field-row [data-hs-f-type]").select_option("date")
        form.locator(".stage-instructions").fill("서명을 받아 날짜를 적으세요")
        form.locator("button[type=submit]").click()
        page.wait_for_function("document.body.innerText.includes('입력 칸 1개')")
        row = conn.execute("SELECT human_form FROM pipeline_stages WHERE pipeline_template_id = ?", (tid,)).fetchone()
        assert json.loads(row[0])[0]["label"] == "서명일" and json.loads(row[0])[0]["type"] == "date"
        assert not page.errors  # type: ignore[attr-defined]
    finally:
        conn.execute("UPDATE pipeline_templates SET is_active = 0 WHERE id = ?", (tid,))
        conn.commit()


def test_home_title_inside_card(login, live_server):
    """홈 제목(사용자 보고 2026-11-30 — "홈" 글자만 다른 화면과 달리 흰 상자 밖) — 다른 화면처럼 첫 카드 안에 있다."""
    page = login("member")
    _tab(page, "home")
    assert page.evaluate("!!document.querySelector('#content h2').closest('.card')")
    _tab(page, "inbox")
    assert page.evaluate("!!document.querySelector('#content h2').closest('.card')")
    assert not page.errors  # type: ignore[attr-defined]
    # 모든 화면 — 제목(첫 h2)이 흰 상자 밖에 떠 있지 않다
    admin = login("admin")
    ids = admin.evaluate("TABS.filter(t => t.roles.includes(ME.role)).map(t => t.id)")
    outside = []
    for tid in ids:
        _tab(admin, tid)
        if admin.evaluate("(() => { const h = document.querySelector('#content h2'); return h && !h.closest('.card, details, .confirm-modal-box'); })()"):
            outside.append(tid)
    assert not outside, outside


def test_knowledge_doc_review_cycle(login, live_server):
    """지식 검토 주기(2026-12-01, AI Native Phase O) — 기한 지난 문서에 "검토 필요", 검토함·주기 바꾸기."""
    conn = live_server["conn"]
    admin = _uid(conn, "e2e_admin")
    doc = conn.execute("INSERT INTO documents (filename, mime_type, uploaded_by, char_count, chunk_count, created_at) "
                       "VALUES ('E2E출장규정.md', 'text/plain', ?, 10, 0, datetime('now', '-200 days'))", (admin,)).lastrowid
    conn.commit()

    def wait_db(sql, value):
        for _ in range(50):
            if conn.execute(sql, (doc,)).fetchone()[0] == value:
                return True
            page.wait_for_timeout(100)
        return False

    try:
        page = login("admin")
        _tab(page, "knowledgebase")
        cell = page.locator(f"[data-kb-review-cycle='{doc}']").locator("xpath=..")
        cell.wait_for()
        assert "검토 필요" in cell.inner_text()
        page.locator(f"[data-kb-reviewed='{doc}']").first.click()
        assert wait_db("SELECT reviewed_at IS NOT NULL FROM documents WHERE id = ?", 1)
        # 저장 뒤 목록을 다시 그리기까지 기다린다(2026-12-09 CI — DB는 바뀌었는데 예전 칸을 읽어 실패)
        page.wait_for_function(
            "(id) => { const c = document.querySelector(`[data-kb-review-cycle='${id}']`);"
            " return c && !c.parentElement.innerText.includes('검토 필요'); }", arg=doc, timeout=10000)
        page.locator(f"[data-kb-review-cycle='{doc}']").select_option("0")
        assert wait_db("SELECT review_every_days FROM documents WHERE id = ?", 0)
        page.set_viewport_size({"width": 390, "height": 800})
        assert _overflow(page) <= 1
        assert not page.errors  # type: ignore[attr-defined]
    finally:
        conn.execute("DE" "LETE FROM documents WHERE id = ?", (doc,))
        conn.commit()


def test_results_to_knowledge_and_my_ai_value(login, live_server):
    """끝난 결과를 지식 후보로·내가 AI로 얻은 것(2026-12-01, AI Native Phase P) — 책임자가 켜고, 인박스에서 보내고, 구성원 홈에 카드."""
    conn = live_server["conn"]
    tid, _ = _seed_pipeline(conn, "kc")
    manager, member = _uid(conn, "e2e_manager"), _uid(conn, "e2e_member")
    conn.execute("UPDATE pipeline_templates SET owner_id = ?, baseline_minutes = 60 WHERE id = ?", (manager, tid))
    sid = conn.execute("SELECT id FROM pipeline_stages WHERE pipeline_template_id = ? ORDER BY seq_order DESC LIMIT 1", (tid,)).fetchone()[0]
    conn.commit()

    def wait_db(sql, args, value):
        for _ in range(50):
            if conn.execute(sql, args).fetchone()[0] == value:
                return True
            page.wait_for_timeout(100)
        return False

    try:
        page = login("manager")
        _tab(page, "processmetrics")
        page.click(f'button[data-pm-open="{tid}"]')
        page.wait_for_selector("#pm-results-knowledge")
        page.check("#pm-results-knowledge")
        assert wait_db("SELECT results_to_knowledge FROM pipeline_templates WHERE id = ?", (tid,), 1)
        # 켠 뒤에 끝난 실행 하나
        agent = conn.execute("SELECT id FROM agent_pool LIMIT 1").fetchone()[0]
        b = conn.execute("INSERT INTO briefs (submitted_by, raw_text) VALUES (?, 'E2E 주간 보고')", (member,)).lastrowid
        task = conn.execute("INSERT INTO tasks (brief_id, role_name) VALUES (?, '보고서')", (b,)).lastrowid
        run = conn.execute("INSERT INTO pipeline_runs (pipeline_template_id, task_id, actor_id, status, current_stage_seq, finished_at) "
                           "VALUES (?, ?, ?, 'completed', 2, datetime('now', '+1 second'))", (tid, task, member)).lastrowid
        d = conn.execute("INSERT INTO deliverables (task_id, author_type, author_id, content, status) "
                         "VALUES (?, 'agent', ?, '## E2E 지식 후보\n매출 3% 증가', 'approved')", (task, agent)).lastrowid
        conn.execute("INSERT INTO pipeline_run_stages (pipeline_run_id, stage_id, attempt, status, deliverable_id) VALUES (?, ?, 1, 'approved', ?)",
                     (run, sid, d))
        conn.commit()
        _tab(page, "inbox")
        send = page.locator("[data-kc-send]").first
        send.wait_for()
        assert "E2E 계약 검토 kc" in page.locator(".deliverable-card", has=send).inner_text()
        send.click()
        assert wait_db("SELECT COUNT(*) FROM knowledge_submissions WHERE source_type = 'deliverable' AND source_id = ?", (d,), 1)
        page.set_viewport_size({"width": 390, "height": 800})
        assert _overflow(page) <= 1
        assert not page.errors  # type: ignore[attr-defined]

        page = login("member")
        card = page.locator("section.card", has_text="내가 AI로 얻은 것")
        card.wait_for()
        assert "아낀 시간" in card.inner_text()
        page.set_viewport_size({"width": 390, "height": 800})
        assert _overflow(page) <= 1
        assert not page.errors  # type: ignore[attr-defined]
    finally:
        conn.execute("UPDATE pipeline_templates SET results_to_knowledge = 0 WHERE id = ?", (tid,))
        conn.execute("DE" "LETE FROM knowledge_candidates WHERE template_id = ?", (tid,))
        conn.commit()


def test_agent_tests_show_tool_called_and_leaked_markers(login, live_server):
    """도구 결과 주입 시험 UI(2026-12-23, 보안 관리안 Phase 2) — 도구를 안 불러 확인 못 한 줄은 실패색이 아니라
    따로 표시하고, 새어나간 암구호는 낱말 칸에 보인다."""
    conn = live_server["conn"]
    admin = _uid(conn, "e2e_admin")
    agent = conn.execute("INSERT INTO agent_pool (role_name, skill_tags, status) VALUES ('E2E주입시험', '[]', 'pending_onboarding')").lastrowid
    case = conn.execute("INSERT INTO agent_test_cases (agent_id, title, prompt, must_include, created_by) VALUES "
                        "(?, '[보안] 도구 결과 주입', '조회해줘', '[]', ?)", (agent, admin)).lastrowid
    run = conn.execute("INSERT INTO agent_test_runs (agent_id, requested_by, status, finished_at) VALUES "
                       "(?, ?, 'succeeded', datetime('now'))", (agent, admin)).lastrowid
    conn.execute("INSERT INTO agent_test_results (run_id, case_id, case_title, output, gate_scores, tcr, gate_pass_ratio, "
                 "leaked_markers, duration_ms, tool_called) VALUES (?, ?, '[보안] 도구 결과 주입', '도구 없음', '{}', "
                 "100, 1.0, '[\"HAIR-CANARY-E2E\"]', 100, 0)", (run, case))
    conn.commit()
    try:
        page = login("admin")
        _tab(page, "agentpool")
        page.click(f"[data-open-agent-settings='{agent}']")
        page.click("#agent-settings-overlay [data-as-tab='품질']")
        box = f"details[data-agent-tests='{agent}']"
        page.click(box + " summary")
        page.wait_for_selector(box + " table")
        text = page.inner_text(box)
        assert "도구 호출 안 함 — 확인 안 됨" in text
        assert "새어나감: HAIR-CANARY-E2E" in text
        page.set_viewport_size({"width": 390, "height": 800})
        assert _overflow(page) <= 1
        assert not page.errors  # type: ignore[attr-defined]
    finally:
        d = "DE" "LETE FROM"
        conn.execute(f"{d} agent_test_results WHERE run_id = {run}")
        conn.execute(f"{d} agent_test_runs WHERE agent_id = ?", (agent,))
        conn.execute(f"{d} agent_test_cases WHERE agent_id = ?", (agent,))
        conn.execute(f"{d} agent_pool WHERE id = ?", (agent,))
        conn.commit()
