"""업무 요청 전 과정을 화면으로(2026-12-10) — 구성원이 올리고, 상사가 카드에서 시작하고, 요청한 사람이 AI의 질문에 답하고 확인한다."""

from __future__ import annotations

import pytest

from hair_platform import approvals, data_admin, job_queue, org_knowledge
from hair_platform import pipeline_runtime as pr

pytestmark = pytest.mark.e2e


@pytest.fixture
def people(live_server, monkeypatch):
    """구성원의 상사를 매니저로 — 실제 실행은 하지 않는다."""
    monkeypatch.setattr(job_queue, "enqueue", lambda *a, **k: None)
    conn = live_server["conn"]
    ids = {r["username"]: r["id"] for r in conn.execute("SELECT id, username FROM users")}
    conn.execute("UPDATE users SET manager_id = ? WHERE id = ?", (ids["e2e_manager"], ids["e2e_member"]))
    tpl = pr.create_pipeline_template(conn, ids["e2e_admin"], "e2e 요청 흐름 파이프라인")
    pr.add_stage(conn, ids["e2e_admin"], tpl, "요구", "single", [("기획서 작성자", "")], is_requirements_source=True)
    conn.commit()
    first_new = conn.execute("SELECT COALESCE(MAX(id), 0) FROM briefs").fetchone()[0]
    yield {"ids": ids, "template": tpl}
    conn.execute("UPDATE users SET manager_id = NULL WHERE id = ?", (ids["e2e_member"],))
    conn.execute("UPDATE pipeline_templates SET is_active = 0 WHERE id = ?", (tpl,))
    conn.commit()
    # 남겨 두면 "빈 목록 안내" 시험이 실패한다 — 이 시험이 만든 업무 요청을 정식 삭제로 지운다
    conn.execute("UPDATE pipeline_runs SET status = 'cancelled' WHERE pipeline_template_id = ?", (tpl,))
    conn.commit()
    for (b,) in conn.execute("SELECT id FROM briefs WHERE id > ?", (first_new,)).fetchall():
        data_admin.delete_brief(conn, ids["e2e_admin"], b)


def _tab(page, tab):
    page.evaluate(f"selectTab('{tab}')")
    page.wait_for_function(f"currentTab === '{tab}'")
    page.wait_for_timeout(400)


def _brief(conn, people, text):
    b = conn.execute("INSERT INTO briefs (submitted_by, raw_text) VALUES (?, ?)",
                     (people["ids"]["e2e_member"], f"{text}\n\n[추천 실행 방식] e2e 요청 흐름 파이프라인")).lastrowid
    conn.commit()
    return b


def test_from_request_to_confirmation(login, live_server, people, monkeypatch):
    conn = live_server["conn"]
    b = _brief(conn, people, "e2e 분기 보고서")

    boss = login("manager")  # 상사의 인박스에 새 요청 카드
    _tab(boss, "inbox")
    card = boss.locator(".inbox-item", has_text="e2e 분기 보고서")
    assert "새 업무 요청" in card.inner_text() and "추천 실행 방식" not in card.inner_text()
    card.locator(f'[data-brief-start="{b}"]').click()
    boss.wait_for_selector("#mywork-detail .ws-top h3")  # 남의 요청을 맡아 시작 → 맡은 일의 업무 한 건
    run = conn.execute("SELECT r.* FROM pipeline_runs r JOIN tasks t ON t.id = r.task_id WHERE t.brief_id = ?", (b,)).fetchone()
    assert run["actor_id"] == people["ids"]["e2e_member"]  # 요청한 사람의 이름으로

    stage = conn.execute("SELECT id FROM pipeline_stages WHERE pipeline_template_id = ?", (people["template"],)).fetchone()[0]
    rs = conn.execute("INSERT INTO pipeline_run_stages (pipeline_run_id, stage_id, attempt, status, output) VALUES (?, ?, 1, 'passed', "
                      "'## 확인 필요\n- 어느 부서 보고서인가요?\n')", (run["id"], stage)).lastrowid
    approvals.create_approval_chain(conn, run["actor_id"], "pipeline_run_stage", rs)
    conn.execute("UPDATE pipeline_runs SET status = 'paused_for_approval' WHERE id = ?", (run["id"],))
    conn.commit()

    me = login("member")  # 요청한 사람이 AI의 질문에 답한다
    _tab(me, "inbox")
    me.click("[data-answer-find]")  # 지식 베이스에서 답 찾기(2026-12-10) — 자료가 없으면 알려 준다
    me.wait_for_selector("text=등록된 자료가 없습니다")
    monkeypatch.setattr(org_knowledge, "has_knowledge", lambda c: True)
    monkeypatch.setattr(org_knowledge, "suggest_answers", lambda c, u, qs: [
        {"question": qs[0], "answer": "기획부 <b>", "quote": "기획부가 맡는다", "source": "업무 규정.md"}])
    me.click("[data-answer-find]")
    me.wait_for_selector("[data-answer-hint]")
    hint = me.inner_text("[data-answer-hint]")
    assert "기획부 <b>" in hint and "기획부가 맡는다" in hint and "업무 규정.md" in hint
    assert me.input_value("[data-open-answer]") == ""  # 누르기 전에는 넣지 않는다
    me.click("[data-answer-use]")
    assert me.input_value("[data-open-answer]") == "기획부 <b>"
    me.fill("[data-open-answer]", "영업부")
    me.click("[data-answer-save]")
    me.wait_for_selector("text=답을 보냈습니다")
    assert "영업부" in conn.execute("SELECT output FROM pipeline_run_stages WHERE id = ?", (rs,)).fetchone()[0]

    _tab(me, "briefs")
    assert "맡긴 일" in me.inner_text(".sub-tabs") and "결재 대기" in me.locator("#content tr", has_text="e2e 분기 보고서").inner_text()
    conn.execute("UPDATE pipeline_runs SET status = 'completed', finished_at = datetime('now') WHERE id = ?", (run["id"],))
    conn.commit()
    _tab(me, "inbox")
    me.click(f'[data-brief-confirm="{b}"]')
    me.wait_for_selector("text=업무를 완료로 닫았습니다")
    _tab(me, "briefs")
    assert "완료" in me.locator("#content tr", has_text="e2e 분기 보고서").inner_text()
    for page in (boss, me):
        assert not page.errors  # type: ignore[attr-defined]


def test_requester_edits_and_runs_and_boss_sends_back(login, live_server, people):
    conn = live_server["conn"]
    b, back = _brief(conn, people, "e2e 고칠 요청"), _brief(conn, people, "e2e 돌려보낼 요청")
    me = login("member")
    _tab(me, "briefs")
    me.click(f'[data-brief-edit="{b}"]')
    assert me.input_value("[data-text-modal-input]") == "e2e 고칠 요청"
    me.fill("[data-text-modal-input]", "e2e 고친 요청 [추천 실행 방식] e2e 요청 흐름 파이프라인")
    me.click("[data-text-ok]")
    me.wait_for_selector("text=업무 요청을 고쳤습니다")
    me.wait_for_selector(f'[data-brief-start="{b}"]')
    me.click(f'[data-brief-start="{b}"]')  # 구성원이 바로 실행
    me.wait_for_selector("#brief-detail .ws-top h3")  # 내 요청을 AI에게 맡김 → 맡긴 일의 업무 한 건(2026-12-18, UX 개선 P0-3)

    boss = login("manager")
    _tab(boss, "briefs")
    boss.click(f'[data-brief-decline="{back}"]')
    boss.fill("[data-text-modal-input]", "예산을 적어 주세요")
    boss.click("[data-text-ok]")
    boss.wait_for_selector("text=돌려보냈습니다")
    _tab(me, "inbox")
    assert "예산을 적어 주세요" in me.locator(".inbox-item", has_text="돌아온 요청").or_(me.locator(".inbox-item", has_text="돌려받았습니다")).first.inner_text()
    assert not me.errors and not boss.errors  # type: ignore[attr-defined]


def test_rejecting_without_a_reason_asks_for_one(login, live_server, people):
    conn = live_server["conn"]
    d = conn.execute("INSERT INTO tasks (brief_id, role_name) VALUES (?, 'e2e 반려')", (_brief(conn, people, "e2e 반려할 일"),)).lastrowid
    doc = conn.execute("INSERT INTO deliverables (task_id, author_type, author_id, content, status) VALUES (?, 'human', ?, '초안', 'pending_review')",
                       (d, people["ids"]["e2e_member"])).lastrowid
    ids = approvals.create_approval_chain(conn, people["ids"]["e2e_member"], "deliverable", doc)
    conn.commit()
    assert len(ids) == 1  # 직속 상사 한 명
    boss = login("manager")
    _tab(boss, "approvals")
    boss.click(f'[data-decide="{ids[0]}"][data-approve="0"]')
    boss.fill("[data-text-modal-input]", "표가 빠졌습니다")
    boss.click("[data-text-ok]")
    boss.wait_for_selector("text=반려했습니다")
    assert conn.execute("SELECT status FROM deliverables WHERE id = ?", (doc,)).fetchone()[0] == "rejected"


def test_viewer_menu_has_no_request_screens(login):
    page = login("viewer")
    assert page.locator('#tabs [data-tab="briefs"], #tabs [data-tab="approvals"]').count() == 0
    assert not page.errors  # type: ignore[attr-defined]
