"""지식 검토 주기·사람이 고친 내용에서 배우기(2026-12-01, AI Native Phase O)."""

from __future__ import annotations

import json
import sqlite3

from hair_platform import inbox, knowledge_freshness, process_learning, vectorstore
from hair_platform import pipeline_runtime as pr


def _uid(conn, name):
    return conn.execute("SELECT id FROM users WHERE username = ?", (name,)).fetchone()[0]


def _doc(conn, uploader, days_old):
    did = conn.execute("INSERT INTO documents (filename, mime_type, uploaded_by, char_count, chunk_count, created_at) "
                       "VALUES ('출장 규정.md', 'text/markdown', ?, 10, 1, datetime('now', ?))", (uploader, f"-{days_old} days")).lastrowid
    conn.commit()
    return did


def _age_tier_recheck_request(conn, document_id, hours):
    """요청 시각을 앞당긴다 — 활동 기록은 append-only라 고칠 수 없어 같은 내용의 기록을 과거 시각으로 다시 넣는다."""
    r = conn.execute("SELECT * FROM audit_log WHERE action = ? AND subject_id = ? ORDER BY id DESC LIMIT 1",
                     (knowledge_freshness.TIER_SELF_RECHECK, document_id)).fetchone()
    conn.execute("INSERT INTO audit_log (actor_id, action, subject_type, subject_id, after_value, created_at) "
                "VALUES (?, ?, 'documents', ?, ?, datetime('now', ?))",
                (r["actor_id"], r["action"], document_id, r["after_value"], f"-{hours} hours"))
    conn.commit()


# ---------- 1. 지식 검토 주기 ----------

def test_stale_document_reaches_owner_and_review_resets(client_and_conn):
    client, conn = client_and_conn
    admin, manager = _uid(conn, "admin1"), _uid(conn, "manager1")
    old = _doc(conn, manager, 200)  # 기본 주기 180일을 넘었다
    fresh = _doc(conn, manager, 10)
    stale_ids = {d["document_id"] for d in knowledge_freshness.stale_documents(conn)}
    assert old in stale_ids and fresh not in stale_ids
    items = [i for i in inbox.get_inbox(conn, manager, "manager") if i["type"] == "knowledge_review_due"]
    assert items and [d["document_id"] for d in items[0]["documents"]] == [old]
    assert not [i for i in inbox.get_inbox(conn, _uid(conn, "member1"), "member") if i["type"] == "knowledge_review_due"]
    client.post("/login", json={"username": "manager1", "password": "managerpass"})
    r = client.post(f"/api/documents/{old}/review")
    assert r.status_code == 200 and r.json()["stale"] is False
    assert old not in {d["document_id"] for d in knowledge_freshness.stale_documents(conn)}
    assert client.put(f"/api/documents/{fresh}/review-cycle", json={"days": 0}).json()["due_on"] is None  # 검토 안 함
    assert client.put(f"/api/documents/{fresh}/review-cycle", json={"days": 7}).status_code == 400
    client.post("/logout")
    client.post("/login", json={"username": "member1", "password": "memberpass"})
    assert client.post(f"/api/documents/{old}/review").status_code == 403
    assert admin  # admin 계정이 있다(책임자 없는 문서는 admin이 받는다 — 아래)


def test_citation_warns_about_stale_documents(client_and_conn):
    _, conn = client_and_conn
    did = _doc(conn, _uid(conn, "admin1"), 400)
    cid = conn.execute("INSERT INTO knowledge_chunks (source_document_id, text, embedding, embedding_provider, embedding_model) "
                       "VALUES (?, '일비는 3만 원', '[1,0]', 'openai', 'm')", (did,)).lastrowid
    conn.commit()
    text = vectorstore.format_hits_with_sources(conn, [{"id": cid, "text": "일비는 3만 원", "source_document_id": did, "created_at": "2025-01-01"}])
    assert "검토 기한 지남" in text and "지금도 맞는지 확인" in text
    knowledge_freshness.mark_reviewed(conn, _uid(conn, "admin1"), did)
    text2 = vectorstore.format_hits_with_sources(conn, [{"id": cid, "text": "x", "source_document_id": did, "created_at": "2025-01-01"}])
    assert "검토 기한 지남" not in text2


# ---------- 1.5. 지식 3단 티어·장기 승급 2인 확인(1.3·3.3, 2026-12-16) ----------

def test_new_document_starts_short_tier_and_promotes_to_medium_alone(client_and_conn):
    client, conn = client_and_conn
    manager = _uid(conn, "manager1")
    did = _doc(conn, manager, 20)  # 14일(TIER_MEDIUM_DAYS) 지남
    st = knowledge_freshness.tier_status(conn.execute("SELECT * FROM documents WHERE id = ?", (did,)).fetchone())
    assert st["tier"] == "short" and st["promotion_due"] is True
    client.post("/login", json={"username": "manager1", "password": "managerpass"})
    r = client.post(f"/api/documents/{did}/promote-tier")
    assert r.status_code == 200 and r.json()["tier"] == "medium"
    assert conn.execute("SELECT 1 FROM audit_log WHERE action = 'document_tier_promoted' AND subject_id = ?", (did,)).fetchone()


def test_medium_to_long_needs_two_different_people(client_and_conn):
    client, conn = client_and_conn
    admin = _uid(conn, "admin1")
    did = _doc(conn, admin, 100)
    conn.execute("UPDATE documents SET tier = 'medium', tier_promoted_at = datetime('now', '-100 days') WHERE id = ?", (did,))
    conn.commit()
    client.post("/login", json={"username": "admin1", "password": "adminpass"})
    first = client.post(f"/api/documents/{did}/promote-tier")
    assert first.status_code == 200 and first.json() == {"document_id": did, "tier": "medium", "confirmed": 1, "need": 2}
    assert client.post(f"/api/documents/{did}/promote-tier").status_code == 400  # 같은 사람이 두 번은 안 된다
    client.post("/logout")
    client.post("/login", json={"username": "manager1", "password": "managerpass"})
    second = client.post(f"/api/documents/{did}/promote-tier")
    assert second.status_code == 200 and second.json()["tier"] == "long"
    confirms = [r for r in conn.execute("SELECT action FROM audit_log WHERE subject_id = ? AND subject_type = 'documents'", (did,))]
    assert [r[0] for r in confirms] == ["document_tier_confirmed", "document_tier_promoted"]


def test_medium_to_long_self_recheck_when_alone(client_and_conn):
    """확인할 다른 admin·manager가 없는 1인 조직(ACC-07과 같은 원칙, 2026-12-28) — 영구히 막지 않고,
    이유를 받아 `SELF_RECHECK_HOURS`시간 뒤 본인 재확인으로 승급한다."""
    client, conn = client_and_conn
    admin = _uid(conn, "admin1")
    conn.execute("UPDATE users SET is_active = 0 WHERE username = 'manager1'")
    did = _doc(conn, admin, 100)
    conn.execute("UPDATE documents SET tier = 'medium', tier_promoted_at = datetime('now', '-100 days') WHERE id = ?", (did,))
    conn.commit()
    client.post("/login", json={"username": "admin1", "password": "adminpass"})
    first = client.post(f"/api/documents/{did}/promote-tier")
    assert first.status_code == 200 and first.json()["confirmed"] == 1
    r = client.post(f"/api/documents/{did}/promote-tier")  # 이유 없이 혼자 두 번째 확인 — 이유를 요구한다
    assert r.status_code == 400 and r.json()["detail"].startswith("self_recheck_reason_required")
    r2 = client.post(f"/api/documents/{did}/promote-tier", json={"reason": "관리자가 나뿐이라 혼자 확인합니다"})
    assert r2.status_code == 200 and r2.json()["needs"] == "self_recheck" and r2.json()["tier"] == "medium"
    assert conn.execute("SELECT tier FROM documents WHERE id = ?", (did,)).fetchone()[0] == "medium"  # 아직 안 올라감
    r3 = client.post(f"/api/documents/{did}/promote-tier")  # 아직 24시간이 안 지났다
    assert r3.status_code == 400 and r3.json()["detail"].startswith("self_recheck_not_ready")
    _age_tier_recheck_request(conn, did, 25)
    r4 = client.post(f"/api/documents/{did}/promote-tier")  # 24시간이 지난 뒤에는 본인 재확인으로 승급된다
    assert r4.status_code == 200 and r4.json()["tier"] == "long"
    promoted = conn.execute("SELECT after_value FROM audit_log WHERE action = 'document_tier_promoted' AND subject_id = ? "
                           "ORDER BY id DESC LIMIT 1", (did,)).fetchone()[0]
    after = json.loads(promoted)
    assert after["self_recheck"] is True and after["confirmed_by"] == [admin]
    exceptions = knowledge_freshness.tier_self_recheck_exceptions(conn)
    assert [e["document_id"] for e in exceptions] == [did]  # 분기 리뷰에서 다시 볼 목록에 남는다


def test_medium_to_long_self_recheck_yields_to_new_admin(client_and_conn):
    """재확인을 기다리는 사이 다른 admin·manager가 생기면, 혼자 확인은 막히고 그 사람이 바로 확인한다."""
    client, conn = client_and_conn
    admin = _uid(conn, "admin1")
    conn.execute("UPDATE users SET is_active = 0 WHERE username = 'manager1'")
    did = _doc(conn, admin, 100)
    conn.execute("UPDATE documents SET tier = 'medium', tier_promoted_at = datetime('now', '-100 days') WHERE id = ?", (did,))
    conn.commit()
    client.post("/login", json={"username": "admin1", "password": "adminpass"})
    client.post(f"/api/documents/{did}/promote-tier")
    client.post(f"/api/documents/{did}/promote-tier", json={"reason": "혼자라 확인"})
    conn.execute("UPDATE users SET is_active = 1 WHERE username = 'manager1'")  # 다른 관리자가 다시 생겼다
    conn.commit()
    _age_tier_recheck_request(conn, did, 25)
    r = client.post(f"/api/documents/{did}/promote-tier")
    assert r.status_code == 400 and r.json()["detail"] == "same_person_cannot_confirm_twice"
    client.post("/logout")
    client.post("/login", json={"username": "manager1", "password": "managerpass"})
    r2 = client.post(f"/api/documents/{did}/promote-tier")
    assert r2.status_code == 200 and r2.json()["tier"] == "long"


def test_tier_promotion_due_reaches_owner_inbox(client_and_conn):
    _, conn = client_and_conn
    manager = _uid(conn, "manager1")
    did = _doc(conn, manager, 20)
    items = [i for i in inbox.get_inbox(conn, manager, "manager") if i["type"] == "knowledge_tier_promotion_due"]
    assert items and [d["document_id"] for d in items[0]["documents"]] == [did]
    assert not [i for i in inbox.get_inbox(conn, _uid(conn, "member1"), "member") if i["type"] == "knowledge_tier_promotion_due"]


# ---------- 2. 사람이 고친 내용에서 배우기 ----------

def _edited_runs(conn, n_edits, n_total, add_heading="리스크"):
    admin = _uid(conn, "admin1")
    role = conn.execute("SELECT role_name FROM agent_pool WHERE status = 'active' LIMIT 1").fetchone()[0]
    agent = conn.execute("SELECT id FROM agent_pool WHERE role_name = ?", (role,)).fetchone()[0]
    tid = pr.create_pipeline_template(conn, admin, "보고서 절차")
    sid = pr.add_stage(conn, admin, tid, "보고서 쓰기", "single", [(role, "")])
    b = conn.execute("INSERT INTO briefs (submitted_by, raw_text) VALUES (?, '보고')", (admin,)).lastrowid
    for i in range(n_total):
        task = conn.execute("INSERT INTO tasks (brief_id, role_name) VALUES (?, '보고서')", (b,)).lastrowid
        run = conn.execute("INSERT INTO pipeline_runs (pipeline_template_id, task_id, actor_id, status, current_stage_seq) "
                           "VALUES (?, ?, ?, 'completed', 1)", (tid, task, admin)).lastrowid
        original = "## 요약\n내용\n## 일정\n다음 주"
        final = original + (f"\n## {add_heading}\n늦어질 수 있음" if i < n_edits else "")
        d = conn.execute("INSERT INTO deliverables (task_id, author_type, author_id, content, status) VALUES (?, 'agent', ?, ?, 'approved')",
                         (task, agent, final)).lastrowid
        if i < n_edits:
            conn.execute("INSERT INTO deliverable_revisions (deliverable_id, content, edited_by) VALUES (?, ?, ?)", (d, original, admin))
        conn.execute("INSERT INTO pipeline_run_stages (pipeline_run_id, stage_id, attempt, status, deliverable_id) VALUES (?, ?, 1, 'passed', ?)",
                     (run, sid, d))
    conn.commit()
    return tid, sid


def test_recurring_human_edit_becomes_a_lesson_candidate(client_and_conn):
    _, conn = client_and_conn
    tid, _ = _edited_runs(conn, n_edits=3, n_total=5)
    lessons = process_learning.list_lessons(conn, tid)
    cand = [c for c in lessons["candidates"] if c["source"] == "human_edit"]
    assert len(cand) == 1 and "「리스크」 절을 넣는다" in cand[0]["text"] and cand[0]["evidence"]["edits"] == 3
    assert lessons["active"] == []  # 자동으로 적용하지 않는다


def test_too_few_edits_make_no_lesson(client_and_conn):
    _, conn = client_and_conn
    tid, _ = _edited_runs(conn, n_edits=2, n_total=10)
    assert not [c for c in process_learning.list_lessons(conn, tid)["candidates"] if c["source"] == "human_edit"]


def test_old_lessons_table_is_migrated_keeping_rows():
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.execute("CREATE TABLE users (id INTEGER PRIMARY KEY)")
    old = process_learning.SCHEMA.split("CREATE INDEX")[0].replace(", 'human_edit'", "")
    conn.executescript(old)
    conn.execute("INSERT INTO stage_lessons (stage_id, text, source) VALUES (1, '기존 배운 점', 'manual')")
    conn.commit()
    process_learning.ensure_schema(conn)
    assert conn.execute("SELECT text FROM stage_lessons").fetchone()[0] == "기존 배운 점"
    conn.execute("INSERT INTO stage_lessons (stage_id, text, source) VALUES (1, '고친 내용', 'human_edit')")  # 이제 받는다
    assert conn.execute("SELECT COUNT(*) FROM stage_lessons").fetchone()[0] == 2
