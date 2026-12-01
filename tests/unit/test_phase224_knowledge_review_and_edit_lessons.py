"""지식 검토 주기·사람이 고친 내용에서 배우기(2026-12-01, AI Native Phase O)."""

from __future__ import annotations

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
