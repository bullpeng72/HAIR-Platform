"""개발 신입 관점 Phase B(2026-11-28) — 참가자(manager·member)는 승인된 자기 코드를 새 브랜치에 올려 PR을 만들 수 있다
(main에 바로 커밋은 admin만, 점검은 그대로). 테스트 실행 환경 상태(admin 홈 관리 점검)."""

from __future__ import annotations

import subprocess
from unittest.mock import patch

from hair_platform import code_repos


def _uid(conn, name):
    return conn.execute("SELECT id FROM users WHERE username = ?", (name,)).fetchone()[0]


def _git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True).stdout.strip()


def _setup(conn, tmp_path):
    repo = tmp_path / "svc"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", "-b", "main", str(repo)], check=True)
    (repo / "README.md").write_text("svc\n")
    _git(repo, "add", ".")
    _git(repo, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "init")
    code_repos.register_repository(conn, _uid(conn, "admin1"), "svc", str(repo))
    member = _uid(conn, "member1")
    h = conn.execute("INSERT INTO human_pool (name, role, skill_tags, user_id) VALUES ('개발자', '백엔드 개발자', '[]', ?)", (member,)).lastrowid
    b = conn.execute("INSERT INTO briefs (submitted_by, raw_text) VALUES (?, 'x')", (member,)).lastrowid
    t = conn.execute("INSERT INTO tasks (brief_id, role_name) VALUES (?, 'API')", (b,)).lastrowid
    conn.execute("INSERT INTO assignments (task_id, resource_type, resource_id, requested_by, status) VALUES (?, 'human', ?, ?, 'confirmed')",
                 (t, h, member))
    d = conn.execute("INSERT INTO deliverables (task_id, author_type, author_id, content, status) VALUES (?, 'human', ?, ?, 'approved')",
                     (t, member, "```python\n# src/reset.py\ndef reset():\n    return True\n```\n")).lastrowid
    conn.commit()
    return repo, d


def test_member_participant_opens_pr_branch_but_cannot_commit_to_main(client_and_conn, tmp_path):
    client, conn = client_and_conn
    repo, d = _setup(conn, tmp_path)
    main_before = _git(repo, "rev-parse", "main")
    client.post("/login", json={"username": "member1", "password": "memberpass"})
    assert client.post(f"/api/deliverables/{d}/repo-commit/preview", json={"repository": "svc"}).json()["ok"] is True
    r = client.post(f"/api/deliverables/{d}/repo-commit", json={"repository": "svc", "mode": "main"})
    assert r.status_code == 403 and "admin" in r.json()["detail"]
    r = client.post(f"/api/deliverables/{d}/repo-commit", json={"repository": "svc", "mode": "pr"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["branch"].startswith("hair/deliverable-") and body["pushed"] is False  # origin 없음 — 브랜치는 로컬에 남음
    assert _git(repo, "rev-parse", "main") == main_before  # main은 그대로
    assert _git(repo, "show", f"{body['branch']}:src/reset.py").startswith("def reset()")
    assert _git(repo, "rev-parse", "--abbrev-ref", "HEAD") == "main"  # 원래 브랜치로 돌아옴
    assert client.get(f"/api/deliverables/{d}/repo-commits").status_code == 200


def test_non_participants_and_viewers_cannot_upload(client_and_conn, tmp_path):
    client, conn = client_and_conn
    _, d = _setup(conn, tmp_path)
    for name, pw in (("viewer1", "viewerpass"),):
        client.post("/login", json={"username": name, "password": pw})
        assert client.post(f"/api/deliverables/{d}/repo-commit/preview", json={"repository": "svc"}).status_code == 403
    other = conn.execute("INSERT INTO users (username, password_hash, role) SELECT 'member2', password_hash, 'member' FROM users "
                         "WHERE username = 'member1'").lastrowid
    conn.commit()
    assert other
    client.post("/login", json={"username": "member2", "password": "memberpass"})
    r = client.post(f"/api/deliverables/{d}/repo-commit", json={"repository": "svc", "mode": "pr"})
    assert r.status_code == 403 and "참가자" in r.json()["detail"]


def test_code_run_status_for_admin_home(client_and_conn):
    client, _ = client_and_conn
    client.post("/login", json={"username": "member1", "password": "memberpass"})
    assert client.get("/api/admin/code-run-status").status_code == 403
    client.post("/login", json={"username": "admin1", "password": "adminpass"})
    with patch("hair_platform.code_tests._isolation", return_value=None):
        assert client.get("/api/admin/code-run-status").json() == {"mode": None}
    with patch("hair_platform.code_tests._isolation", return_value="docker"):
        assert client.get("/api/admin/code-run-status").json() == {"mode": "docker"}
