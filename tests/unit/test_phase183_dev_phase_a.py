"""개발 신입 관점 Phase A(2026-11-28) — 참가자가 파이프라인을 실행할 수 있게(실행용 템플릿 목록), Agent가 읽는 코드 저장소를
구성원도 보게(경로 없이), 코드 결과물·대화 답변을 경로대로 zip으로."""

from __future__ import annotations

import io
import subprocess
import zipfile
from unittest.mock import patch

from hair_platform import code_repos, conversations


def _uid(conn, name):
    return conn.execute("SELECT id FROM users WHERE username = ?", (name,)).fetchone()[0]


def _member_task(conn):
    member = _uid(conn, "member1")
    h = conn.execute("INSERT INTO human_pool (name, role, skill_tags, user_id) VALUES ('개발자', '백엔드 개발자', '[]', ?)", (member,)).lastrowid
    b = conn.execute("INSERT INTO briefs (submitted_by, raw_text) VALUES (?, 'x')", (member,)).lastrowid
    t = conn.execute("INSERT INTO tasks (brief_id, role_name) VALUES (?, 'API 구현')", (b,)).lastrowid
    conn.execute("INSERT INTO assignments (task_id, resource_type, resource_id, requested_by, status) VALUES (?, 'human', ?, ?, 'confirmed')",
                 (t, h, member))
    conn.commit()
    return member, t


def test_member_lists_runnable_pipelines_and_starts_one(client_and_conn):
    client, conn = client_and_conn
    _, t = _member_task(conn)
    client.post("/login", json={"username": "viewer1", "password": "viewerpass"})
    assert client.get("/api/pipeline-templates/runnable").status_code == 403
    client.post("/login", json={"username": "member1", "password": "memberpass"})
    rows = client.get("/api/pipeline-templates/runnable").json()
    assert rows and set(rows[0]) == {"id", "name", "description", "stage_count", "is_active"}  # 단계 설정은 없다
    assert client.get("/api/pipeline-templates").status_code == 403  # 관리용 목록은 그대로
    dev = next(r for r in rows if "소프트웨어" in r["name"])
    with patch("hair_platform.job_queue.enqueue"):
        r = client.post(f"/api/tasks/{t}/execute-pipeline", json={"pipeline_template_id": dev["id"]})
    assert r.status_code == 202


def test_available_repositories_hide_server_paths(client_and_conn, tmp_path):
    client, conn = client_and_conn
    repo = tmp_path / "svc"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", "-b", "main", str(repo)], check=True)
    (repo / "a.py").write_text("x = 1\n")
    subprocess.run(["git", "-C", str(repo), "add", "."], check=True)
    subprocess.run(["git", "-C", str(repo), "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "init"], check=True)
    code_repos.register_repository(conn, _uid(conn, "admin1"), "svc", str(repo), description="결제 서비스")
    conn.commit()
    client.post("/login", json={"username": "member1", "password": "memberpass"})
    rows = client.get("/api/code-repositories/available").json()
    assert rows == [{"name": "svc", "description": "결제 서비스", "branch": "main"}]
    assert str(tmp_path) not in str(rows)
    assert client.get("/api/code-repositories").status_code == 403  # admin 목록(경로 포함)은 그대로


CODE = ("구현입니다.\n\n```python\n# src/app.py\ndef f():\n    return 1\n```\n\n`tests/test_app.py`\n```python\nfrom src.app import f\n```\n\n"
        "```python\n# src/app.py\nprint('둘째')\n```\n\n```python\n# ../../etc/passwd\nx\n```\n\n```bash\npip install x\n```\n")


def _zip_names(data: bytes) -> dict[str, str]:
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        return {n: z.read(n).decode() for n in z.namelist()}


def test_code_deliverable_downloads_as_files_zip(client_and_conn):
    client, conn = client_and_conn
    member, t = _member_task(conn)
    d = conn.execute("INSERT INTO deliverables (task_id, author_type, author_id, content, content_type, status) "
                     "VALUES (?, 'human', ?, ?, 'markdown', 'pending_review')", (t, member, CODE)).lastrowid
    plain = conn.execute("INSERT INTO deliverables (task_id, author_type, author_id, content, status) VALUES (?, 'human', ?, '글만', 'pending_review')",
                         (t, member)).lastrowid
    conn.commit()
    client.post("/login", json={"username": "member1", "password": "memberpass"})
    r = client.get(f"/api/deliverables/{d}/export.zip")
    assert r.status_code == 200 and r.headers["content-type"] == "application/zip"
    files = _zip_names(r.content)
    assert files["src/app.py"].startswith("def f()") and "print('둘째')" in files["src/app (2).py"]  # 같은 경로는 덮지 않음
    assert files["tests/test_app.py"].startswith("from src.app")
    assert not any(".." in n or n.startswith("/") for n in files)
    assert "pip install x" in files["_HAIR_건너뛴_블록.txt"] and "etc/passwd" in files["_HAIR_건너뛴_블록.txt"]
    bad = client.get(f"/api/deliverables/{plain}/export.zip")
    assert bad.status_code == 400 and "파일 경로" in bad.json()["detail"]


def test_chat_answer_downloads_as_files_zip_for_participants(client_and_conn):
    client, conn = client_and_conn
    member = _uid(conn, "member1")
    cid = conversations.create_conversation(conn, member, "코드")["id"]
    mid = conn.execute("INSERT INTO conversation_messages (conversation_id, author_type, author_id, content) VALUES (?, 'agent', 0, ?)",
                       (cid, CODE)).lastrowid
    conn.commit()
    client.post("/login", json={"username": "member1", "password": "memberpass"})
    r = client.get(f"/api/conversations/{cid}/messages/{mid}/export.zip")
    assert r.status_code == 200 and "src/app.py" in _zip_names(r.content)
    client.post("/login", json={"username": "manager1", "password": "managerpass"})  # 참가자 아님
    assert client.get(f"/api/conversations/{cid}/messages/{mid}/export.zip").status_code == 403


def test_inlined_scripts_never_contain_html_comment_or_script_close():
    """화면 스크립트는 index.html의 <script> 안에 그대로 들어간다(2026-11-28 실측 사고) — HTML 주석 여는 글자나 스크립트
    닫는 태그가 주석·문자열 안에라도 있으면 브라우저가 스크립트 끝을 잘못 찾아 로그인 화면조차 뜨지 않는다. node --check로는
    잡히지 않는다(자바스크립트 문법은 맞다)."""
    from pathlib import Path

    import hair_platform

    js_dir = Path(hair_platform.__file__).parent / "webui_assets" / "js"
    bad = {f.name: tok for f in js_dir.glob("*.js") for tok in ("<!--", "</script") if tok in f.read_text().lower()}
    assert not bad, bad
