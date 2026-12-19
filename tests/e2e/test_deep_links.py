"""알림의 바로 열기 링크(2026-12-01, AI Native Phase L) — `<주소>/#approval-12` 등으로 들어오면 그 항목이 열린다."""

from __future__ import annotations

import pytest

pytestmark = pytest.mark.e2e


def test_hash_links_open_the_item(login, live_server):
    conn = live_server["conn"]
    admin = conn.execute("SELECT id FROM users WHERE username = 'e2e_admin'").fetchone()[0]
    member = conn.execute("SELECT id FROM users WHERE username = 'e2e_member'").fetchone()[0]  # 요청자(자기 결재 방지)
    b = conn.execute("INSERT INTO briefs (submitted_by, raw_text) VALUES (?, '바로 열기 확인')", (admin,)).lastrowid
    t = conn.execute("INSERT INTO tasks (brief_id, role_name) VALUES (?, '바로 열기 할 일')", (b,)).lastrowid
    a = conn.execute("INSERT INTO approvals (subject_type, subject_id, requested_by, status, step) VALUES ('assignment', ?, ?, 'pending', 1)",
                     (t, member)).lastrowid
    conn.commit()
    try:
        page = login("admin")
        # 로그인한 상태에서 링크가 바뀌면(알림을 눌러 같은 창이 열린 경우) 그 화면으로
        page.evaluate("location.hash = '#tab-aiadoption'")
        page.wait_for_function("currentTab === 'aiadoption'")
        assert page.evaluate("location.hash") == "#tab-aiadoption"  # 주소는 남긴다(2026-12-18 — 새로고침·뒤로 가기가 같은 화면으로)
        # 로그인 직후(boot) 링크가 있으면 홈 대신 그 항목
        page.evaluate("async () => { history.replaceState(null, '', location.pathname + '#approval-" + str(a) + "'); await boot(); }")
        page.wait_for_function("currentTab === 'approvals'")
        row = page.locator("#content .deep-hit")  # 결재 판단 카드(2026-12-07) — 예전엔 표의 줄
        row.wait_for()
        assert page.evaluate("document.activeElement.dataset.decide") == str(a)
        # 볼 수 없거나 이미 처리된 결재는 알리고 끝
        page.evaluate("location.hash = '#approval-999999'")
        page.wait_for_function("document.getElementById('global-msg').innerText.includes('이미 처리됐거나')")
        # 이상한 링크는 무시(화면 그대로)
        before = page.evaluate("currentTab")
        page.evaluate("location.hash = '#tab-nosuch'")
        page.wait_for_timeout(200)
        assert page.evaluate("currentTab") == before
        mpage = login("member")
        mpage.evaluate("location.hash = '#tab-admin'")  # 권한 없는 화면은 열리지 않는다
        mpage.wait_for_timeout(200)
        assert mpage.evaluate("currentTab") != "admin"
        assert not page.errors and not mpage.errors  # type: ignore[attr-defined]
    finally:
        conn.execute("UPDATE approvals SET status = 'rejected' WHERE id = ?", (a,))
        conn.commit()


def test_pipeline_export_and_import_from_the_screen(login, live_server):
    """파이프라인 내보내기·가져오기(2026-12-01, AI Native Phase M) — 카드의 "내보내기"는 파일을 받고, 그 파일을 가져오면 새 파이프라인."""
    import json

    from hair_platform import pipeline_transfer

    conn = live_server["conn"]
    tid = conn.execute("SELECT id FROM pipeline_templates ORDER BY id LIMIT 1").fetchone()[0]
    data = pipeline_transfer.export_template(conn, tid)
    page = login("admin")
    page.evaluate("id => selectTab(id)", "pipelines")
    page.wait_for_function("currentTab === 'pipelines'")
    page.wait_for_load_state("networkidle")
    with page.expect_download() as dl:
        page.click(f'[data-pl-export="{tid}"]')
    assert dl.value.suggested_filename.startswith("hair-pipeline-") and dl.value.suggested_filename.endswith(".json")
    before = conn.execute("SELECT COUNT(*) FROM pipeline_templates").fetchone()[0]
    page.set_input_files("#pl-import-file", files=[{"name": "p.json", "mimeType": "application/json",
                                                     "buffer": json.dumps(data, ensure_ascii=False).encode()}])
    page.wait_for_function("document.getElementById('global-msg').innerText.includes('가져왔습니다')")
    assert conn.execute("SELECT COUNT(*) FROM pipeline_templates").fetchone()[0] == before + 1
    new_id = conn.execute("SELECT MAX(id) FROM pipeline_templates").fetchone()[0]
    try:
        assert not page.errors  # type: ignore[attr-defined]
    finally:  # 뒤 테스트가 보는 파이프라인 목록에 남기지 않는다
        from hair_platform import pipeline_runtime

        admin = conn.execute("SELECT id FROM users WHERE username = 'e2e_admin'").fetchone()[0]
        pipeline_runtime.delete_pipeline_template(conn, admin, new_id)
