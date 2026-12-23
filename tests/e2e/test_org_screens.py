"""조직 관리·직급 체계·계정 유형·인사 관리자 화면(2026-12-11)."""

from __future__ import annotations

import datetime
import os

import pytest

pytestmark = pytest.mark.e2e


def _tab(page, tab_id):
    page.evaluate("id => selectTab(id)", tab_id)
    page.wait_for_function("id => currentTab === id", arg=tab_id)
    page.wait_for_load_state("networkidle")


def _shot(page, name):
    if os.environ.get("HAIR_SHOTS"):
        page.screenshot(path=f"{os.environ['HAIR_SHOTS']}/{name}.png", full_page=True)


def test_building_an_organisation_by_hand(login, live_server):
    conn = live_server["conn"]
    uid = {r["username"]: r["id"] for r in conn.execute("SELECT id, username FROM users")}
    made = [conn.execute("INSERT INTO human_pool (name, role, skill_tags, user_id) VALUES (?, '직원', '[]', ?)", (n, uid[u])).lastrowid
            for n, u in (("E2E 본부장", "e2e_manager"), ("E2E 사원", "e2e_viewer"))
            if conn.execute("SELECT 1 FROM human_pool WHERE user_id = ?", (uid[u],)).fetchone() is None]
    conn.commit()
    head, member = (conn.execute("SELECT id FROM human_pool WHERE user_id = ?", (uid[u],)).fetchone()[0] for u in ("e2e_manager", "e2e_viewer"))
    before = conn.execute("SELECT manager_id FROM users WHERE username = 'e2e_viewer'").fetchone()[0]
    page = login("admin")
    try:
        _tab(page, "humanpool")
        page.click(".sub-tabs [data-sub-tab='orgunits']")
        page.fill("#ou-name", "E2E본부")
        page.click("#ou-form button[type=submit]")
        page.wait_for_selector("td:has-text('E2E본부')")
        unit = conn.execute("SELECT id FROM org_units WHERE name = 'E2E본부' AND is_active = 1").fetchone()[0]
        _tab(page, "humanpool")
        page.locator(f"#dept-{member}").locator("xpath=ancestor::details[1]/summary").click()
        page.select_option(f"#dept-{member}", str(unit))
        page.select_option(f"#grade-{member}", label="대리")
        page.click(f"[data-set-dept='{member}']")
        page.wait_for_function("document.body.innerText.includes('배치를 저장했습니다')")
        _tab(page, "orgunits")
        page.locator(f"#ou-head-{unit}").locator("xpath=ancestor::details[1]/summary").click()
        page.select_option(f"#ou-head-{unit}", str(head))
        _shot(page, "org")
        page.click(f"[data-ou-save='{unit}']")
        page.wait_for_function("document.body.innerText.includes('부서를 저장했습니다')")
        assert conn.execute("SELECT manager_id FROM users WHERE username = 'e2e_viewer'").fetchone()[0] == uid["e2e_manager"]
        _tab(page, "humanpool")
        assert "상사 e2e_manager" in page.inner_text("#content") and "대리" in page.inner_text("#content")
        _shot(page, "people")
        _tab(page, "orgchart")
        text = page.inner_text("#content")
        assert "E2E본부" in text and "부서장" in text and "대리" in text
        _shot(page, "chart")
        page.click(".sub-tabs [data-sub-tab='assignmentmap']")
        page.wait_for_function("currentTab === 'assignmentmap'")
        _tab(page, "joblevels")
        page.locator("[data-jl-form='title'] input").nth(1).fill("E2E실장")
        page.click("[data-jl-form='title'] button")
        page.wait_for_selector("input[value='E2E실장']")
        _shot(page, "levels")
        _tab(page, "personnelorders")
        assert page.locator("td", has_text="부서장 변경").count() >= 1  # 조직 관리에서 한 일도 남는다
        page.select_option("#po-human", str(member))
        page.select_option("#po-grade", label="과장")
        page.evaluate("document.getElementById('po-day').value = '" + (datetime.date.today() + datetime.timedelta(days=30)).isoformat() + "'")
        page.click("#po-form button[type=submit]")
        page.wait_for_selector("td:has-text('예약')")
        _shot(page, "orders")
        assert conn.execute("SELECT COUNT(*) FROM personnel_orders WHERE status = 'scheduled'").fetchone()[0] == 1
        page.click("[data-po-cancel]")
        page.wait_for_function("document.body.innerText.includes('발령을 취소했습니다')")
        _tab(page, "admin")
        _shot(page, "admin")
        for tab in ("orgunits", "joblevels", "humanpool", "personnelorders", "orgchart"):
            page.set_viewport_size({"width": 390, "height": 860})
            _tab(page, tab)
            assert page.evaluate("document.documentElement.scrollWidth - window.innerWidth") <= 1, tab
        assert not page.errors  # type: ignore[attr-defined]
    finally:
        conn.execute("UPDATE human_pool SET org_unit_id = NULL, department = NULL, grade_id = NULL, manager_id = NULL WHERE id IN (?, ?)", (head, member))
        conn.execute("UPDATE users SET manager_id = ? WHERE username = 'e2e_viewer'", (before,))
        conn.execute("UPDATE org_units SET is_active = 0 WHERE name = 'E2E본부'")
        conn.execute("UPDATE job_levels SET is_active = 0 WHERE name = 'E2E실장'")
        for hid in made:
            conn.execute("DE" "LETE FROM human_pool WHERE id = ?", (hid,))
        conn.commit()


def test_an_hr_member_sees_only_the_people_screens(login, live_server):
    conn = live_server["conn"]
    conn.execute("UPDATE users SET is_hr = 1 WHERE username = 'e2e_member'")
    conn.commit()
    try:
        page = login("member")
        assert page.evaluate("TABS.filter(t => t.group === 'admin' && t.roles.includes(ME.role)).map(t => t.id)") == ["humanpool", "orgunits", "joblevels", "personnelorders"]
        for tab in ("humanpool", "orgunits", "joblevels", "personnelorders"):
            _tab(page, tab)
        # "리소스 관리" 그룹에 보이는 화면이 "사람 인력 관리" 하나뿐이라(이 역할엔 AI 에이전트 관리·팀 관리가 안 보임),
        # "현황"의 단일 항목 그룹과 같은 규칙으로 드롭다운이 아니라 그 화면으로 바로 가는 단일 버튼으로 뜬다(2026-12-23).
        assert page.locator(".admin-group .nav-dropdown-trigger", has_text="리소스 관리").count() == 0
        assert page.locator(".admin-group > button", has_text="사람 인력 관리").count() == 1
        _shot(page, "hr_member")
        assert not page.errors  # type: ignore[attr-defined]
    finally:
        conn.execute("UPDATE users SET is_hr = 0 WHERE username = 'e2e_member'")
        conn.commit()


def test_agent_owners_and_settings_tabs(login, live_server):
    conn = live_server["conn"]
    agent = conn.execute("INSERT INTO agent_pool (role_name, skill_tags, status, autonomy) VALUES ('E2E책임비서', '[]', 'active', 'review')").lastrowid
    conn.commit()
    try:
        page = login("admin")
        # 책임자·소속·자율 등급 편집은 "에이전트 소속·책임자" 화면에서 "AI 에이전트 관리"의 ⚙ 설정 → 운영 탭으로
        # 옮겨졌다(2026-12-23, "AI 에이전트 관리·에이전트 소속·책임 통합" B안 — governanceFormHtml, 11-agents.js).
        # "에이전트 소속·책임자" 화면은 이제 확인이 필요한 에이전트만 모으는 읽기 전용 목록이라 따로 확인한다.
        _tab(page, "agentowners")
        assert page.locator("[data-owner-row]").count() == 0  # 편집 위젯은 더 이상 이 화면에 없다
        assert str(agent) in page.content()  # 책임자가 없어 "확인이 필요한" 목록에 뜬다
        _tab(page, "agentpool")
        page.click(f"[data-open-agent-settings='{agent}']")
        page.click("#agent-settings-overlay [data-as-tab='운영']")
        page.click(f"[data-owner-row='{agent}'] summary")
        page.wait_for_function(f"document.querySelector(\"[data-ao-evidence='{agent}']\").innerText.includes('자동 실행 기준')")
        page.select_option(f"#ao-owner-{agent}", label="e2e_member")
        _shot(page, "owners")
        page.click(f"[data-ao-save='{agent}']")
        page.wait_for_function("document.body.innerText.includes('책임자와 소속을 저장했습니다')")
        # 저장 뒤 목록이 다시 그려져도 열린 탭은 그대로(`_agentSettingsTab`) — details만 새로 접혀 다시 편다.
        page.click(f"[data-owner-row='{agent}'] summary")
        page.select_option(f"#ao-level-{agent}", "draft")
        page.click(f"[data-ao-level='{agent}']")
        page.wait_for_function("document.body.innerText.includes('자율 등급을 저장했습니다')")
        assert conn.execute("SELECT autonomy FROM agent_pool WHERE id = ?", (agent,)).fetchone()[0] == "draft"
        page.keyboard.press("Escape")
        _tab(page, "agentapprovals")
        _tab(page, "jobs")
        assert page.locator("#content section.card h2").first.inner_text() == "바로 만들기"
        _tab(page, "agentpool")
        page.click(f"[data-open-agent-settings='{agent}']")
        tabs = page.locator("#agent-settings-overlay [data-as-tab]").all_inner_texts()
        assert tabs == ["개요", "기본", "능력", "품질", "운영"]  # 개요(2026-12-18) — 책임자·자율·비용·품질·위험 한곳에
        for t in tabs:
            page.click(f"#agent-settings-overlay [data-as-tab='{t}']")
            assert page.locator("#agent-settings-overlay .as-section:visible").count() >= 1, t
        page.click("#agent-settings-overlay [data-as-tab='능력']")
        _shot(page, "settings")
        page.keyboard.press("Escape")
        page.set_viewport_size({"width": 390, "height": 860})
        for tab in ("agentowners", "agentapprovals"):
            _tab(page, tab)
            assert page.evaluate("document.documentElement.scrollWidth - window.innerWidth") <= 1, tab
        assert not page.errors  # type: ignore[attr-defined]
    finally:
        conn.execute("DE" "LETE FROM agent_pool WHERE id = ?", (agent,))
        conn.commit()


def test_the_org_chart_reads_well(login, live_server):
    """부서가 여럿일 때 — 가로로 넘치지 않고, 이름을 찾으면 접힌 곳도 펼쳐 보여 준다."""
    conn = live_server["conn"]
    uid = {r["username"]: r["id"] for r in conn.execute("SELECT id, username FROM users")}
    level = {r["name"]: r["id"] for r in conn.execute("SELECT id, name FROM job_levels")}
    keep = [dict(r) for r in conn.execute("SELECT id, user_id FROM human_pool WHERE user_id IS NOT NULL")]
    conn.execute("UPDATE human_pool SET user_id = NULL WHERE user_id IS NOT NULL")
    units, people = {}, []

    def unit(name, parent=None):
        units[name] = conn.execute("INSERT INTO org_units (name, parent_id) VALUES (?, ?)", (name, units.get(parent))).lastrowid

    def person(name, role, where, grade=None, title=None, user=None, head=False):
        hid = conn.execute("INSERT INTO human_pool (name, role, skill_tags, org_unit_id, grade_id, title_id, user_id) VALUES (?, ?, '[]', ?, ?, ?, ?)",
                           (name, role, units.get(where), level.get(grade), level.get(title), uid.get(user))).lastrowid
        people.append(hid)
        if head:
            conn.execute("UPDATE org_units SET head_human_id = ? WHERE id = ?", (hid, units[where]))

    for name, parent in (("차트회사", None), ("영업본부", "차트회사"), ("개발본부", "차트회사"), ("경영지원실", "차트회사"), ("영업1팀", "영업본부"), ("영업2팀", "영업본부"), ("플랫폼팀", "개발본부")):
        unit(name, parent)
    person("김대표", "대표이사", "차트회사", "부장", "본부장", "e2e_manager", True)
    person("이영업", "영업 총괄", "영업본부", "부장", "본부장", None, True)
    for n, g in (("박하나", "과장"), ("최두리", "대리"), ("정세찬", "대리"), ("강네모", "사원"), ("조다섯", "사원"), ("윤여섯", "사원"), ("장일곱", "사원")):
        person(n, "영업 담당", "영업1팀", g, "팀장" if n == "박하나" else "팀원", "e2e_member" if n == "최두리" else None, n == "박하나")
    person("한개발", "개발 총괄", "개발본부", "차장", "본부장", None, True)
    person("오픈소", "백엔드 개발자", "플랫폼팀", "대리", None)
    person("새사람", "인턴", None)
    conn.execute("UPDATE agent_pool SET org_unit_id = ? WHERE role_name IN ('영업 분석가', '영업 제안 작성자')", (units["영업본부"],))
    conn.commit()
    try:
        page = login("member")
        _tab(page, "orgchart")
        page.wait_for_selector(".oc-card")
        _shot(page, "chart_wide")
        assert page.locator(".oc-card").count() == 7
        assert page.locator(".oc-me .oc-name").inner_text().startswith("최두리")
        assert not page.locator(".oc-name", has_text="장일곱").is_visible()  # 더 보기 안
        page.fill("#oc-find", "장일곱")
        assert page.locator(".oc-hit", has_text="장일곱").is_visible() and page.inner_text("#oc-found") == "1건"
        page.fill("#oc-find", "")
        assert page.locator(".oc-hit, .oc-dim").count() == 0
        page.click("[data-oc-fold]")
        assert not page.locator(".oc-title h3", has_text="영업1팀").is_visible()
        page.click("[data-oc-fold]")
        for width in (1000, 390):
            page.set_viewport_size({"width": width, "height": 860})
            assert page.evaluate("document.documentElement.scrollWidth - window.innerWidth") <= 1, width
            # 카드가 서로 겹치지 않는다
            assert page.evaluate("""() => { const r = [...document.querySelectorAll('.oc-card')].map(e => e.getBoundingClientRect());
                return r.every((a, i) => r.every((b, k) => i === k || a.right <= b.left + 1 || b.right <= a.left + 1 || a.bottom <= b.top + 1 || b.bottom <= a.top + 1)); }"""), width
            _shot(page, f"chart_{width}")
        assert not page.errors  # type: ignore[attr-defined]
    finally:
        conn.execute("UPDATE agent_pool SET org_unit_id = NULL")
        for hid in people:
            conn.execute("DE" "LETE FROM human_pool WHERE id = ?", (hid,))
        for k in keep:
            conn.execute("UPDATE human_pool SET user_id = ? WHERE id = ?", (k["user_id"], k["id"]))
        conn.execute(f"UPDATE org_units SET is_active = 0 WHERE id IN ({','.join('?' * len(units))})", list(units.values()))
        conn.commit()
