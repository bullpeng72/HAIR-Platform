"""발표자료 생성 옵션(2026-12-08, 사용자 요청 "HTML 방식 발표자료 생성 시 테마 등 생성 옵션을 정하는 기능").

- 겉모양(테마·강조색·글자 크기·꼬리말·쪽 번호)은 플랫폼이 저장할 때 `<main class="hair-deck">` 속성으로 적고, 만든 뒤에도
  "테마 바꾸기"로 바꾼다(AI 호출 없음, 이전 내용은 수정 이력).
- 내용(청중·분량·문체·날짜·발표자)은 생성 지시의 "발표 조건"이 된다.
- 순서: 할 일 옵션 > 회사 기본값 > 내장 기본값.
테마별 글자·배경 대비는 실제 브라우저로 잰다(`tests/e2e/test_deck_themes.py`).
"""

from __future__ import annotations

import json
import re

import pytest

from hair_platform import deliverable_execution, deliverables, presentation_deck

DECK = ('<!DOCTYPE html><html lang="ko"><head><title>분기 보고</title></head><body>'
        '<main class="hair-deck" data-accent="orange"><section class="slide cover black"><h1 class="hero">분기 보고</h1></section>'
        '<section class="slide statement"><h2>매출이 12% 늘었다</h2></section></main></body></html>')


def _uid(conn, name):
    return conn.execute("SELECT id FROM users WHERE username = ?", (name,)).fetchone()[0]


def _task_with_requester(conn, username="member1"):
    uid = _uid(conn, username)
    bid = conn.execute("INSERT INTO briefs (submitted_by, raw_text) VALUES (?, '발표 준비')", (uid,)).lastrowid
    tid = conn.execute("INSERT INTO tasks (brief_id, role_name) VALUES (?, '발표자료 작성')", (bid,)).lastrowid
    agent = conn.execute("SELECT id FROM agent_pool ORDER BY id LIMIT 1").fetchone()[0]
    conn.execute("INSERT INTO assignments (task_id, resource_type, resource_id, requested_by, status) "
                 "VALUES (?, 'agent', ?, ?, 'confirmed')", (tid, agent, uid))
    conn.commit()
    return tid


def _login(client, who):
    pw = {"admin1": "adminpass", "manager1": "managerpass", "member1": "memberpass", "viewer1": "viewerpass"}[who]
    assert client.post("/login", json={"username": who, "password": pw}).status_code == 200


def _main_tag(doc):
    return presentation_deck._MAIN_OPEN_RE.search(doc).group(0)


# ---------- 옵션 검증·적용 ----------

def test_options_are_validated_and_text_is_sanitised():
    o = presentation_deck.normalize_options({"theme": "dark", "footer": 'ACME <기밀> "x"\\', "page_numbers": 1})
    assert o["theme"] == "dark" and o["footer"] == "ACME 기밀 x" and o["page_numbers"] is True
    assert o["accent"] == "auto" and o["length"] == "normal"  # 빠진 값은 기본값
    for bad in ({"theme": "neon"}, {"accent": "red"}, {"length": "huge"}, {"footer": "x" * 61}, {"presenter": "y" * 41}):
        with pytest.raises(ValueError):
            presentation_deck.normalize_options(bad)
    with pytest.raises(ValueError):
        presentation_deck.normalize_options(["theme"])  # type: ignore[arg-type]


def test_finalize_writes_the_chosen_look_and_auto_keeps_the_model_accent():
    doc = presentation_deck.finalize(DECK, presentation_deck.normalize_options(
        {"theme": "warm", "accent": "teal", "density": "large", "footer": "사내 한정", "page_numbers": True}))
    tag = _main_tag(doc)
    for attr in ('data-theme="warm"', 'data-accent="teal"', 'data-density="large"', 'data-page-numbers="1"',
                 "--deck-footer:'사내 한정'"):
        assert attr in tag, tag
    assert "orange" not in tag
    auto = _main_tag(presentation_deck.finalize(DECK, presentation_deck.normalize_options({"theme": "dark"})))
    assert 'data-accent="orange"' in auto and 'data-theme="dark"' in auto  # "AI가 고름"이면 모델 값을 둔다
    assert presentation_deck.finalize(DECK) == presentation_deck.finalize(DECK, None)  # 옵션 없으면 예전 그대로
    assert "data-theme" not in _main_tag(presentation_deck.finalize(DECK))


def test_restyle_changes_only_the_look_and_is_idempotent():
    doc = presentation_deck.finalize(DECK, presentation_deck.normalize_options({"theme": "dark", "footer": "A"}))
    again = presentation_deck.restyle(doc, {"theme": "contrast", "page_numbers": True})
    assert presentation_deck.appearance_of(again) == {"theme": "contrast", "accent": "orange", "font": "auto",
                                                      "density": "normal", "footer": "A", "page_numbers": True}
    assert "매출이 12% 늘었다" in again and again.count('id="hair-deck-css"') == 1
    assert presentation_deck.restyle(again, {}) == again
    default = presentation_deck.restyle(again, {"theme": "default", "footer": "", "page_numbers": False})
    assert "data-theme" not in _main_tag(default) and "deck-footer" not in _main_tag(default)
    with pytest.raises(ValueError):
        presentation_deck.restyle("<p>그냥 글</p>", {"theme": "dark"})


def test_every_theme_and_option_has_css():
    css = presentation_deck.DECK_CSS
    for theme in presentation_deck.THEMES:
        assert theme == "default" or f"[data-theme={theme}]" in css
    for density in ("compact", "large"):
        assert f"[data-density={density}]" in css
    assert "[data-footer]" in css and "[data-page-numbers]" in css and "attr(data-page)" in css
    assert "counter(" not in css  # 슬라이드가 크기 컨테이너라 counter는 장마다 1이 된다(2026-12-08 보고)
    for font in ("serif", "sans"):
        assert f"[data-font={font}]" in css


def test_page_numbers_count_up_per_slide():
    """2026-12-08 사용자 보고 — "쪽 번호 옵션 시 모든 쪽에서 1로 표시". 번호를 장마다 실제 값으로 적는다."""
    four = DECK.replace("</main>", '<section class="slide parch"><h2>셋째</h2></section><section class="slide"><h2>넷째</h2></section></main>')
    doc = presentation_deck.finalize(four, presentation_deck.normalize_options({"page_numbers": True}))
    assert re.findall(r'<section[^>]*data-page="(\d+)"', doc) == ["1", "2", "3", "4"]
    again = presentation_deck.restyle(doc, {"theme": "ocean"})  # 다시 칠해도 번호는 그대로·겹치지 않음
    assert re.findall(r'<section[^>]*data-page="(\d+)"', again) == ["1", "2", "3", "4"]
    off = presentation_deck.restyle(doc, {"page_numbers": False})
    assert re.findall(r"<section[^>]*data-page", off) == []


def test_content_conditions_only_name_what_was_chosen():
    plain = presentation_deck.content_instruction({})
    assert "5~8장" not in plain and "8~15장" in plain and "청중" not in plain and "문체" not in plain
    chosen = presentation_deck.content_instruction({"audience": "executive", "length": "short", "tone": "polite",
                                                    "date": "2026-12-15", "presenter": "전략팀"})
    assert "5~8장" in chosen and "임원 보고" in chosen and "합니다체" in chosen and "2026-12-15 · 전략팀" in chosen


# ---------- 할 일 옵션·회사 기본값·생성 지시·저장 ----------

def test_task_options_api_and_permissions(client_and_conn):
    client, conn = client_and_conn
    tid = _task_with_requester(conn)
    _login(client, "viewer1")
    assert client.get(f"/api/tasks/{tid}/deck-options").status_code == 403
    assert client.put(f"/api/tasks/{tid}/deck-options", json={"options": {"theme": "dark"}}).status_code == 403
    _login(client, "member1")  # 이 할 일의 에이전트 실행을 요청한 사람
    r = client.get(f"/api/tasks/{tid}/deck-options")
    assert r.status_code == 200 and r.json()["saved"] is False and r.json()["options"]["theme"] == "default"
    r = client.put(f"/api/tasks/{tid}/deck-options", json={"options": {"theme": "dark", "audience": "executive"}})
    assert r.status_code == 200 and r.json()["saved"] is True and r.json()["options"]["theme"] == "dark"
    assert client.put(f"/api/tasks/{tid}/deck-options", json={"options": {"theme": "neon"}}).status_code == 400
    stored = json.loads(conn.execute("SELECT deck_options FROM tasks WHERE id = ?", (tid,)).fetchone()[0])
    assert stored["audience"] == "executive"
    assert conn.execute("SELECT COUNT(*) FROM audit_log WHERE action = 'task_deck_options_set'").fetchone()[0] == 1
    assert client.put(f"/api/tasks/{tid}/deck-options", json={"options": None}).json()["saved"] is False
    assert client.get("/api/tasks/999999/deck-options").status_code in (403, 404)


def test_org_defaults_admin_only_and_task_options_win(client_and_conn):
    client, conn = client_and_conn
    tid = _task_with_requester(conn)
    _login(client, "manager1")
    assert client.put("/api/org-policy/deck-defaults", json={"options": {"theme": "warm"}}).status_code == 403
    _login(client, "admin1")
    r = client.put("/api/org-policy/deck-defaults", json={"options": {"theme": "warm", "footer": "ACME", "page_numbers": True}})
    assert r.status_code == 200 and r.json()["deck_defaults"]["theme"] == "warm"
    assert client.get("/api/org-policy").json()["deck_defaults"]["footer"] == "ACME"
    assert client.get("/api/deck-options").json()["org_defaults"]["theme"] == "warm"
    assert presentation_deck.options_for_task(conn, tid)["theme"] == "warm"  # 할 일에 옵션이 없으면 회사 기본값
    conn.execute("UPDATE tasks SET deck_options = ? WHERE id = ?", (json.dumps({"theme": "dark"}), tid))
    o = presentation_deck.options_for_task(conn, tid)
    assert o["theme"] == "dark" and o["footer"] == "ACME"  # 할 일 값 > 회사 기본값(빠진 값은 회사 기본값)
    assert client.put("/api/org-policy/deck-defaults", json={"options": None}).json()["deck_defaults"]["theme"] == "default"


def test_generation_prompt_gets_conditions_only_for_html_with_options(client_and_conn):
    _client, conn = client_and_conn
    tid = _task_with_requester(conn)
    member = _uid(conn, "member1")

    def prompt(content_type):
        job = deliverable_execution.start_agent_execution(conn, tid, member, content_type=content_type)
        conn.execute("UPDATE agent_execution_jobs SET status = 'failed' WHERE id = ?", (job["job_id"],))
        conn.commit()
        return job["prompt"]

    assert "[발표 조건]" not in prompt("html")  # 옵션을 고르지 않은 HTML은 예전 그대로
    conn.execute("UPDATE tasks SET deck_options = ? WHERE id = ?",
                 (json.dumps({"audience": "executive", "length": "short"}), tid))
    conn.commit()
    p = prompt("html")
    assert "[발표 조건]" in p and "5~8장" in p and "임원 보고" in p
    assert "[발표 조건]" not in prompt("markdown")


def test_saved_deck_uses_task_options(client_and_conn):
    _client, conn = client_and_conn
    tid = _task_with_requester(conn)
    conn.execute("UPDATE tasks SET deck_options = ? WHERE id = ?", (json.dumps({"theme": "minimal", "accent": "green"}), tid))
    content, ctype = presentation_deck.finalize_with_type(DECK, "markdown", presentation_deck.options_for_task(conn, tid))
    assert ctype == "html" and 'data-theme="minimal"' in content and 'data-accent="green"' in content
    plain, ptype = presentation_deck.finalize_with_type("그냥 글", "text", presentation_deck.options_for_task(conn, tid))
    assert (plain, ptype) == ("그냥 글", "text")


def test_restyle_endpoint_keeps_history_and_checks_permission(client_and_conn):
    client, conn = client_and_conn
    tid = _task_with_requester(conn)
    did = conn.execute("INSERT INTO deliverables (task_id, author_type, author_id, content, content_type, status) "
                       "VALUES (?, 'agent', 1, ?, 'html', 'approved')", (tid, presentation_deck.finalize(DECK))).lastrowid
    text_did = conn.execute("INSERT INTO deliverables (task_id, author_type, author_id, content, content_type, status) "
                            "VALUES (?, 'agent', 1, '그냥 글', 'text', 'approved')", (tid,)).lastrowid
    conn.commit()
    _login(client, "viewer1")
    assert client.post(f"/api/deliverables/{did}/restyle", json={"theme": "dark"}).status_code == 403
    _login(client, "member1")
    r = client.post(f"/api/deliverables/{did}/restyle", json={"theme": "dark", "accent": "teal", "footer": "기밀"})
    assert r.status_code == 200, r.text
    row = conn.execute("SELECT content, status FROM deliverables WHERE id = ?", (did,)).fetchone()
    assert 'data-theme="dark"' in row["content"] and 'data-accent="teal"' in row["content"]
    assert row["status"] == "approved"  # 겉모양만 바꿨으니 결재 상태는 그대로
    assert conn.execute("SELECT COUNT(*) FROM deliverable_revisions WHERE deliverable_id = ?", (did,)).fetchone()[0] == 1
    assert client.post(f"/api/deliverables/{text_did}/restyle", json={"theme": "dark"}).status_code == 400
    assert client.post(f"/api/deliverables/{did}/restyle", json={"theme": "neon"}).status_code == 400
    assert client.post("/api/deliverables/999999/restyle", json={"theme": "dark"}).status_code == 404
    # 같은 값으로 다시 적용하면 이력이 늘지 않는다
    client.post(f"/api/deliverables/{did}/restyle", json={"theme": "dark"})
    assert conn.execute("SELECT COUNT(*) FROM deliverable_revisions WHERE deliverable_id = ?", (did,)).fetchone()[0] == 1
    assert deliverables.get_deliverable(conn, did)["content_type"] == "html"


def test_catalog_lists_every_choice(client_and_conn):
    client, _conn = client_and_conn
    _login(client, "member1")
    cat = client.get("/api/deck-options").json()
    assert {t for t, _ in cat["themes"]} == set(presentation_deck.THEMES)
    assert any(re.search(r"5~8장", label) for _, label in cat["lengths"])
    assert cat["defaults"] == presentation_deck.DEFAULT_OPTIONS


def test_powerpoint_export_follows_the_deck_theme():
    """2026-12-08 사용자 요청 "PowerPoint로 받기 시 테마 적용" — 장마다 밝은/어두운 바탕, 제목 색·한글 글꼴, 표, 꼬리말·쪽 번호."""
    import io

    from pptx import Presentation
    from pptx.oxml.ns import qn

    from hair_platform import exports

    deck = DECK.replace("</main>", '<section class="slide split"><p class="eyebrow">근거</p><h2>이탈이 줄었다</h2>'
                        '<table class="num"><tr><th>항목</th><th>3분기</th></tr><tr><td>이탈률</td><td>5%</td></tr></table>'
                        '<p class="src">출처: 결산</p></section></main>')

    def shapes_text(sl):
        return [sh.text_frame.text for sh in sl.shapes if sh.has_text_frame]

    doc = presentation_deck.finalize(deck, presentation_deck.normalize_options(
        {"theme": "warm", "accent": "teal", "footer": "사내 한정", "page_numbers": True}))
    slides = list(Presentation(io.BytesIO(exports.to_pptx(doc, "html", title="분기 보고"))).slides)
    assert len(slides) == 3
    bg = [str(sl.background.fill.fore_color.rgb) for sl in slides]
    assert bg == ["1A1612", "FCF9F4", "FCF9F4"], bg  # 표지는 어두운 장, 나머지는 종이 바탕(따뜻한 문서)
    title_run = next(sh for sh in slides[1].shapes if sh.has_text_frame and sh.text_frame.text == "매출이 12% 늘었다"
                     ).text_frame.paragraphs[0].runs[0]
    assert str(title_run.font.color.rgb) == "5B2C12"  # 따뜻한 문서의 갈색 제목
    assert title_run._r.find(qn("a:rPr")).find(qn("a:ea")).get("typeface") == "바탕"  # 명조 제목(한글 글꼴까지)
    assert not any("사내 한정" in t for t in shapes_text(slides[0]))  # 표지는 빼고
    assert "사내 한정" in shapes_text(slides[1]) and "2" in shapes_text(slides[1]) and "3" in shapes_text(slides[2])
    tables = [sh for sh in slides[2].shapes if sh.has_table]
    assert tables and tables[0].table.cell(1, 0).text == "이탈률"  # 표는 표로
    assert "근거" in shapes_text(slides[2]) and "출처: 결산" in shapes_text(slides[2])

    grad = presentation_deck.finalize(deck, presentation_deck.normalize_options({"theme": "ocean"}))
    cover = list(Presentation(io.BytesIO(exports.to_pptx(grad, "html"))).slides)[0]
    stops = cover.background.fill.gradient_stops
    assert [str(st.color.rgb) for st in stops] == ["071A33", "0E4A8F"]  # 블루 그라디언트 표지

    plain = Presentation(io.BytesIO(exports.to_pptx("# 제목\n\n- 항목", "markdown")))
    assert not any(sh.has_text_frame and "사내" in sh.text_frame.text for sh in plain.slides[0].shapes)  # 덱이 아니면 예전 그대로


# ---------- 2026-12-08 사용자 보고: "HTML 방식인데 PPT로 받기가 없음, 테마 수정 기능이 안 보임" ----------
# 처음엔 워크스페이스 진행 이력 카드에만 있었다 — 대화 답변·갤러리·최종 결과 카드에서도 쓸 수 있어야 한다.

def _chat_with_deck(conn, creator="member1", other="manager1"):
    a, b = _uid(conn, creator), _uid(conn, other)
    cid = conn.execute("INSERT INTO conversations (created_by, title) VALUES (?, '발표 대화')", (a,)).lastrowid
    for uid in (a, b):
        conn.execute("INSERT INTO conversation_participants (conversation_id, participant_type, participant_id, invited_by) "
                     "VALUES (?, 'human', ?, ?)", (cid, uid, a))
    agent = conn.execute("SELECT id FROM agent_pool ORDER BY id LIMIT 1").fetchone()[0]
    mid = conn.execute("INSERT INTO conversation_messages (conversation_id, author_type, author_id, content) "
                       "VALUES (?, 'agent', ?, ?)", (cid, agent, presentation_deck.finalize(DECK))).lastrowid
    conn.commit()
    return cid, mid


def test_chat_deck_can_be_exported_to_powerpoint_and_rethemed(client_and_conn):
    client, conn = client_and_conn
    cid, mid = _chat_with_deck(conn)
    _login(client, "manager1")  # 참가자지만 대화를 만든 사람은 아니다
    r = client.get(f"/api/conversations/{cid}/messages/{mid}/export.pptx")
    assert r.status_code == 200 and r.content[:2] == b"PK"
    assert client.post(f"/api/conversations/{cid}/messages/{mid}/restyle", json={"theme": "dark"}).status_code == 403
    _login(client, "viewer1")  # 참가자가 아니다
    assert client.get(f"/api/conversations/{cid}/messages/{mid}/export.pptx").status_code == 403
    assert client.post(f"/api/conversations/{cid}/messages/{mid}/restyle", json={"theme": "dark"}).status_code == 403
    _login(client, "member1")  # 대화를 만든 사람
    r = client.post(f"/api/conversations/{cid}/messages/{mid}/restyle", json={"theme": "warm", "page_numbers": True})
    assert r.status_code == 200, r.text
    content = conn.execute("SELECT content FROM conversation_messages WHERE id = ?", (mid,)).fetchone()[0]
    assert 'data-theme="warm"' in content and 'data-page-numbers="1"' in content
    assert client.post(f"/api/conversations/{cid}/messages/{mid}/restyle", json={"theme": "neon"}).status_code == 400
    assert client.post(f"/api/conversations/{cid}/messages/999999/restyle", json={"theme": "dark"}).status_code == 404


def test_gallery_items_say_which_are_decks(client_and_conn):
    client, conn = client_and_conn
    tid = _task_with_requester(conn)
    deck = presentation_deck.finalize(DECK, presentation_deck.normalize_options({"theme": "minimal"}))
    for content, ctype in ((deck, "html"), ("그냥 글", "text")):
        conn.execute("INSERT INTO deliverables (task_id, author_type, author_id, content, content_type, status) "
                     "VALUES (?, 'agent', 1, ?, ?, 'approved')", (tid, content, ctype))
    conn.commit()
    _login(client, "admin1")
    items = {i["content_type"]: i for i in client.get("/api/deliverables").json()["items"] if i["task_id"] == tid}
    assert items["html"]["is_deck"] is True and items["html"]["deck_look"]["theme"] == "minimal"
    assert items["text"]["is_deck"] is False and items["text"]["deck_look"] is None


def test_standalone_view_page_links_powerpoint_for_decks(client_and_conn):
    client, conn = client_and_conn
    tid = _task_with_requester(conn)
    deck_id = conn.execute("INSERT INTO deliverables (task_id, author_type, author_id, content, content_type, status) "
                           "VALUES (?, 'agent', 1, ?, 'html', 'approved')", (tid, presentation_deck.finalize(DECK))).lastrowid
    text_id = conn.execute("INSERT INTO deliverables (task_id, author_type, author_id, content, content_type, status) "
                           "VALUES (?, 'agent', 1, '그냥 글', 'text', 'approved')", (tid,)).lastrowid
    conn.commit()
    _login(client, "admin1")
    assert f"/api/deliverables/{deck_id}/export.pptx" in client.get(f"/deliverables/{deck_id}/view").text
    assert "export.pptx" not in client.get(f"/deliverables/{text_id}/view").text


def test_standalone_view_page_iframe_sandbox_has_no_invalid_token(client_and_conn):
    """실측(2027-01-02) — "allow-fullscreen"은 유효한 sandbox 토큰이 아니라 매번 브라우저 콘솔에 파싱
    경고가 떴다. 전체화면 허용은 allow="fullscreen"/allowfullscreen 속성으로 이미 따로 한다."""
    client, conn = client_and_conn
    tid = _task_with_requester(conn)
    deck_id = conn.execute("INSERT INTO deliverables (task_id, author_type, author_id, content, content_type, status) "
                           "VALUES (?, 'agent', 1, ?, 'html', 'approved')", (tid, presentation_deck.finalize(DECK))).lastrowid
    conn.commit()
    _login(client, "admin1")
    html = client.get(f"/deliverables/{deck_id}/view").text
    assert "allow-fullscreen" not in html
    assert 'setAttribute("allow", "fullscreen")' in html and 'setAttribute("allowfullscreen", "")' in html


def test_chat_artifact_preview_iframe_sandbox_has_no_invalid_token():
    """실측(2027-01-02, 실제 Chromium) — "allow-fullscreen"은 sandbox 표준에 없는 값이라
    `sandbox.supports()`가 false를 반환하고 콘솔에 파싱 오류만 남겼다(채팅 미리보기 쪽 iframe도 같은 값을
    쓰고 있었다). 전체화면은 allow="fullscreen"/allowfullscreen 속성으로 이미 된다."""
    from pathlib import Path

    js = (Path(__file__).resolve().parents[2] / "src/hair_platform/webui_assets/js/00-core.js").read_text()
    assert 'sandbox="allow-scripts allow-fullscreen"' not in js
    assert 'sandbox="allow-scripts" allow="fullscreen" allowfullscreen' in js
