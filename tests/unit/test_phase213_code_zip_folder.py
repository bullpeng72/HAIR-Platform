"""소스 코드·압축(.zip)·폴더 첨부(2026-11-30) — 개발 업무 자료를 대화·Agent 실행에 붙인다. 비밀 파일·바이너리·제외 폴더는 건너뛴다."""

from __future__ import annotations

import io
import zipfile
from unittest.mock import patch

import pytest

from hair_platform import documents


def _zip(files: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in files.items():
            z.writestr(name, data)
    return buf.getvalue()


def test_source_files_become_language_code_blocks():
    out = documents.extract_text("src/app.py", b"def hello():\n    return 1\n")
    assert out.startswith("```python\n# 파일: src/app.py\n") and "def hello" in out
    assert documents.extract_text("Dockerfile", b"FROM python:3.11\n").startswith("```dockerfile")
    assert documents.extract_text("query.sql", "SELECT '한글' FROM t;".encode("cp949")).count("한글") == 1  # cp949도 읽는다
    with pytest.raises(ValueError, match="binary_file"):
        documents.extract_text("weird.py", b"\x00\x01\x02binary")
    with pytest.raises(ValueError, match="unsupported_extension"):
        documents.extract_text(".env", b"OPENAI_API_KEY=sk-x")  # 비밀 파일은 애초에 받지 않는다
    with pytest.raises(ValueError, match="unsupported_extension"):
        documents.extract_text("server.key", b"-----BEGIN PRIVATE KEY-----")


def test_zip_takes_code_and_docs_and_skips_secrets_binaries_and_junk():
    data = _zip({
        "proj/src/main.go": b"package main\nfunc main() {}\n",
        "proj/README.md": "# 설명\n프로젝트 소개".encode(),
        "proj/.env": b"DB_PASSWORD=secret",
        "proj/config/credentials.json": b'{"key": "x"}',
        "proj/node_modules/lib/index.js": b"module.exports = 1",
        "proj/.git/config": b"[core]",
        "proj/logo.png": b"\x89PNG\r\n\x1a\n\x00\x00",
        "proj/__MACOSX/._main.go": b"junk",
    })
    out = documents.extract_text("proj.zip", data)
    assert "파일 2개" in out and "- proj/README.md" in out and "- proj/src/main.go" in out
    assert "```go\n# 파일: proj/src/main.go" in out and "프로젝트 소개" in out
    for leaked in ("DB_PASSWORD", '"key": "x"', "module.exports", "[core]"):
        assert leaked not in out, leaked
    assert "비밀 파일 2" in out and "제외 폴더" in out and "지원하지 않는 형식" in out
    with pytest.raises(ValueError, match="bad_zip"):
        documents.extract_text("broken.zip", b"not a zip")
    with pytest.raises(ValueError, match="empty_document"):
        documents.extract_text("only-secrets.zip", _zip({".env": b"A=1", "id_rsa": b"key"}))
    assert documents.max_upload_bytes("proj.zip") == 25 * 1024 * 1024


def test_zip_bomb_and_count_limits(monkeypatch):
    monkeypatch.setattr(documents, "BUNDLE_MAX_TOTAL_BYTES", 1000)
    with pytest.raises(ValueError, match="bundle_too_large"):
        documents.extract_text("bomb.zip", _zip({"a.txt": b"0" * 5000}))  # 풀었을 때 크기를 먼저 본다
    monkeypatch.setattr(documents, "BUNDLE_MAX_TOTAL_BYTES", 60 * 1024 * 1024)
    monkeypatch.setattr(documents, "BUNDLE_MAX_FILES", 2)
    out = documents.extract_text("many.zip", _zip({f"f{i}.py": b"x = 1\n" for i in range(4)}))
    assert "파일 2개" in out and "개수 제한 2" in out


def test_conversation_folder_and_code_upload(client_and_conn):
    client, conn = client_and_conn
    client.post("/login", json={"username": "member1", "password": "memberpass"})
    cid = client.post("/api/conversations", json={"title": "코드 리뷰"}).json()["id"]
    r = client.post(f"/api/conversations/{cid}/attachments", files={"file": ("utils.ts", b"export const add = (a: number, b: number) => a + b;\n")})
    assert r.status_code == 201, r.text
    files = [("files", ("myapp/src/app.py", b"print('hi')\n")), ("files", ("myapp/.env", b"SECRET=1")),
             ("files", ("myapp/docs/guide.md", "# 사용법".encode()))]
    r = client.post(f"/api/conversations/{cid}/attachments/folder", files=files)
    assert r.status_code == 201, r.text
    assert r.json()["filename"] == "myapp/"
    msgs = [m[0] for m in conn.execute("SELECT content FROM conversation_messages WHERE conversation_id = ? ORDER BY id", (cid,))]
    assert any("```typescript" in m for m in msgs)
    folder_msg = msgs[-1]
    assert "myapp/src/app.py" in folder_msg and "사용법" in folder_msg and "SECRET=1" not in folder_msg
    client.post("/login", json={"username": "viewer1", "password": "viewerpass"})
    assert client.post(f"/api/conversations/{cid}/attachments/folder", files=files).status_code == 403


def test_agent_run_takes_folder_as_reference(client_and_conn):
    client, conn = client_and_conn
    admin = conn.execute("SELECT id FROM users WHERE username = 'admin1'").fetchone()[0]
    b = conn.execute("INSERT INTO briefs (submitted_by, raw_text) VALUES (?, '코드 검토')", (admin,)).lastrowid
    task = conn.execute("INSERT INTO tasks (brief_id, role_name) VALUES (?, '검토')", (b,)).lastrowid
    conn.commit()
    seen: dict = {}

    def fake_start(conn_, task_id, user_id, **kw):
        seen.update(kw)
        return {"job_id": 1, "agent_id": 1, "role_name": "검토", "prompt": "p"}

    client.post("/login", json={"username": "admin1", "password": "adminpass"})
    with patch("hair_platform.deliverable_execution.start_agent_execution", side_effect=fake_start), patch("hair_platform.job_queue.enqueue"):
        r = client.post(f"/api/tasks/{task}/execute-agent", data={"content_type": "text"},
                        files=[("folder", ("svc/main.py", b"import os\n")), ("folder", ("svc/id_rsa", b"KEY"))])
    assert r.status_code in (200, 202), r.text
    assert "svc/main.py" in seen["attachment_text"] and "KEY" not in seen["attachment_text"]
