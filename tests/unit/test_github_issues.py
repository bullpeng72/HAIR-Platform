"""결과물 → GitHub 이슈 쓰기(2027-01-01, 0.7.0 — `github_issues.py`). `repo_commit`과 같은 철학 —
점검을 모두 통과할 때만, 결과물에 또렷이 적힌 동작만 쓴다. 동작 하나하나가 되돌릴 수 없는 GitHub
부작용이라 한 동작의 실패가 나머지를 막지 않는지, 성공한 동작은 바로바로 기록되는지를 중점적으로 본다."""

from __future__ import annotations

import shutil
import subprocess
from unittest.mock import patch

import httpx
import pytest

from hair_platform import code_repos, db, github_issues
from hair_platform.auth import Role, create_user

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="git 필요")

GOOD = """## 처리 결과

```github-issue
이슈: 42
닫기: 예
코멘트:
중복 버그로 확인돼 닫습니다. 재현 스크립트는 PR #7 참고.
```

```github-issue
이슈: 7
코멘트: 같은 원인으로 보입니다.
```
"""


def _git(root, *args):
    return subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True, text=True).stdout


@pytest.fixture
def repo(tmp_path):
    root = tmp_path / "shop-api"
    root.mkdir()
    (root / "README.md").write_text("shop-api\n")
    _git(root, "init", "-q", "-b", "main")
    _git(root, "config", "user.email", "t@example.com")
    _git(root, "config", "user.name", "tester")
    _git(root, "add", ".")
    _git(root, "commit", "-q", "-m", "initial")
    _git(root, "remote", "add", "origin", "https://github.com/acme/shop-api.git")
    return root


@pytest.fixture
def env(repo, monkeypatch):
    monkeypatch.setenv("HAIR_GITHUB_TOKEN", "test-token")
    conn = db.get_connection(":memory:")
    db.init_schema(conn)
    admin_id = create_user(conn, "issue_admin", "pw", Role.ADMIN)
    code_repos.register_repository(conn, admin_id, "shop-api", str(repo))
    admin = conn.execute("SELECT * FROM users WHERE id = ?", (admin_id,)).fetchone()
    return conn, admin


def _deliverable(conn, admin, content, status="approved"):
    brief = conn.execute(
        "INSERT INTO briefs (submitted_by, raw_text, stub_roles) VALUES (?, '이슈 정리', '[]')", (admin["id"],)
    ).lastrowid
    task = conn.execute(
        "INSERT INTO tasks (brief_id, role_name, required_skills) VALUES (?, '백엔드 개발자', '[]')", (brief,)
    ).lastrowid
    did = conn.execute(
        "INSERT INTO deliverables (task_id, author_type, author_id, content, content_type, status) "
        "VALUES (?, 'human', ?, ?, 'markdown', ?)", (task, admin["id"], content, status),
    ).lastrowid
    conn.commit()
    return did


def _resp(status_code, json_body):
    r = httpx.Response(status_code, json=json_body, request=httpx.Request("POST", "https://api.github.com/x"))
    return r


# ---------- 추출 ----------

def test_extract_skips_block_without_issue_number():
    actions, skipped = github_issues.extract_actions("```github-issue\n닫기: 예\n```")
    assert actions == []
    assert skipped == ["닫기: 예"]  # 이슈 번호가 없어 블록 전체(첫 줄)를 건너뛴 목록에 올린다


def test_extract_skips_block_with_issue_but_nothing_to_do():
    actions, skipped = github_issues.extract_actions("```github-issue\n이슈: 1\n```")
    assert actions == []
    assert "쓸 내용 없음" in skipped[0]


def test_extract_parses_close_and_multiline_comment():
    actions, skipped = github_issues.extract_actions(GOOD)
    assert skipped == []
    assert actions[0] == {"issue": 42, "close": True,
                           "comment": "중복 버그로 확인돼 닫습니다. 재현 스크립트는 PR #7 참고."}
    assert actions[1] == {"issue": 7, "close": False, "comment": "같은 원인으로 보입니다."}


def test_extract_ignores_non_github_issue_fences():
    actions, skipped = github_issues.extract_actions("```python\n이슈: 42\n닫기: 예\n```")
    assert actions == [] and skipped == []


# ---------- 점검(plan) ----------

def test_plan_fails_when_origin_is_not_github(env, repo):
    conn, admin = env
    _git(repo, "remote", "set-url", "origin", "https://gitlab.com/acme/shop-api.git")
    did = _deliverable(conn, admin, GOOD)
    p = github_issues.plan(conn, did, "shop-api")
    assert not p["ok"]
    assert any(c["name"] == "GitHub 저장소" and not c["ok"] for c in p["checks"])


def test_plan_fails_without_token(env, monkeypatch):
    conn, admin = env
    monkeypatch.delenv("HAIR_GITHUB_TOKEN", raising=False)
    did = _deliverable(conn, admin, GOOD)
    p = github_issues.plan(conn, did, "shop-api")
    assert not p["ok"]
    assert any(c["name"] == "HAIR_GITHUB_TOKEN" and not c["ok"] for c in p["checks"])


def test_plan_fails_when_not_approved(env):
    conn, admin = env
    did = _deliverable(conn, admin, GOOD, status="pending_review")
    p = github_issues.plan(conn, did, "shop-api")
    assert not p["ok"]
    assert any(c["name"] == "결재 완료" and not c["ok"] for c in p["checks"])


def test_plan_rejects_duplicate_issue_numbers(env):
    conn, admin = env
    content = "```github-issue\n이슈: 5\n닫기: 예\n```\n```github-issue\n이슈: 5\n코멘트: 또\n```"
    did = _deliverable(conn, admin, content)
    p = github_issues.plan(conn, did, "shop-api")
    assert not p["ok"]
    assert any(c["name"] == "이슈 번호 중복 없음" and not c["ok"] for c in p["checks"])


def test_plan_ok_for_valid_content(env):
    conn, admin = env
    did = _deliverable(conn, admin, GOOD)
    p = github_issues.plan(conn, did, "shop-api")
    assert p["ok"] is True
    assert p["owner"] == "acme" and p["repo"] == "shop-api"
    assert len(p["actions"]) == 2


# ---------- 적용(apply) ----------

def test_apply_closes_and_comments_then_blocks_rerun_without_force(env):
    conn, admin = env
    did = _deliverable(conn, admin, GOOD)
    with patch("httpx.post", return_value=_resp(201, {"html_url": "https://github.com/acme/shop-api/issues/42#c1"})), \
         patch("httpx.patch", return_value=_resp(200, {"html_url": "https://github.com/acme/shop-api/issues/42"})):
        result = github_issues.apply(conn, did, "shop-api", admin)
    assert len(result["results"]) == 2
    r42 = next(r for r in result["results"] if r["issue"] == 42)
    assert r42["closed"] is True and r42["comment_url"] and r42["error"] is None
    r7 = next(r for r in result["results"] if r["issue"] == 7)
    assert r7["closed"] is False and r7["comment_url"] and r7["error"] is None
    history = github_issues.history(conn, did)
    assert len(history) == 2
    # 재실행은 거부(코멘트 중복 게시 방지) — force 없이는.
    with pytest.raises(github_issues.IssueActionError, match="중복 실행 아님|이미"):
        github_issues.apply(conn, did, "shop-api", admin)


def test_apply_with_force_allows_rerun(env):
    conn, admin = env
    did = _deliverable(conn, admin, GOOD)
    with patch("httpx.post", return_value=_resp(201, {"html_url": "u"})), \
         patch("httpx.patch", return_value=_resp(200, {"html_url": "u"})):
        github_issues.apply(conn, did, "shop-api", admin)
        github_issues.apply(conn, did, "shop-api", admin, force=True)
    assert len(github_issues.history(conn, did)) == 4


def test_apply_continues_after_one_action_fails_and_records_both(env):
    conn, admin = env
    did = _deliverable(conn, admin, GOOD)

    def fake_patch(*_args, **_kwargs):
        return _resp(422, {"message": "거부됨"})

    with patch("httpx.post", return_value=_resp(201, {"html_url": "u"})), patch("httpx.patch", side_effect=fake_patch):
        result = github_issues.apply(conn, did, "shop-api", admin)
    r42 = next(r for r in result["results"] if r["issue"] == 42)
    assert r42["closed"] is False and r42["error"] and "실패" in r42["error"]
    assert r42["comment_url"]  # 코멘트는 닫기보다 먼저 시도돼 성공했다
    r7 = next(r for r in result["results"] if r["issue"] == 7)
    assert r7["error"] is None  # 7번은 닫기를 시도하지 않는 동작이라 영향 없음
    # 실패한 동작도 DB에 그대로 기록돼 있어야 한다(GitHub에 실제 코멘트는 남았으니).
    history = github_issues.history(conn, did)
    assert len(history) == 2
    assert any(h["error"] for h in history)


def test_apply_rejects_when_plan_not_ok(env):
    conn, admin = env
    did = _deliverable(conn, admin, GOOD, status="pending_review")
    with pytest.raises(github_issues.IssueActionError):
        github_issues.apply(conn, did, "shop-api", admin)


# ---------- 라우트 접근 권한 ----------

def _login(client, username, password):
    r = client.post("/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text


def test_route_preview_and_apply_for_admin(client_and_conn, repo, monkeypatch):
    monkeypatch.setenv("HAIR_GITHUB_TOKEN", "test-token")
    client, conn = client_and_conn
    admin = conn.execute("SELECT * FROM users WHERE username = 'admin1'").fetchone()
    code_repos.register_repository(conn, admin["id"], "shop-api", str(repo))
    did = _deliverable(conn, admin, GOOD)
    _login(client, "admin1", "adminpass")
    pv = client.post(f"/api/deliverables/{did}/github-issue/preview", json={"repository": "shop-api"})
    assert pv.status_code == 200 and pv.json()["ok"] is True
    with patch("httpx.post", return_value=_resp(201, {"html_url": "u"})), \
         patch("httpx.patch", return_value=_resp(200, {"html_url": "u"})):
        ap = client.post(f"/api/deliverables/{did}/github-issue", json={"repository": "shop-api"})
    assert ap.status_code == 200 and len(ap.json()["results"]) == 2
    hist = client.get(f"/api/deliverables/{did}/github-issue-actions")
    assert hist.status_code == 200 and len(hist.json()) == 2


def test_route_forbidden_for_non_participant_member(client_and_conn, repo, monkeypatch):
    monkeypatch.setenv("HAIR_GITHUB_TOKEN", "test-token")
    client, conn = client_and_conn
    admin = conn.execute("SELECT * FROM users WHERE username = 'admin1'").fetchone()
    code_repos.register_repository(conn, admin["id"], "shop-api", str(repo))
    did = _deliverable(conn, admin, GOOD)  # admin이 작성 — member1은 이 업무의 참가자가 아니다
    _login(client, "member1", "memberpass")
    resp = client.post(f"/api/deliverables/{did}/github-issue/preview", json={"repository": "shop-api"})
    assert resp.status_code == 403


# ---------- 미등록 저장소(실측 보안 라운드, 2027-01-02) — plan()/apply()가 부르는 repo_commit._repo()는
# github_issues.IssueActionError가 아니라 repo_commit.CommitError(형제 클래스, 상속관계 아님)를 던지는데,
# 라우트가 IssueActionError만 잡아 500으로 그대로 노출됐다.


def test_route_preview_unknown_repository_is_400_not_500(client_and_conn):
    client, conn = client_and_conn
    admin = conn.execute("SELECT * FROM users WHERE username = 'admin1'").fetchone()
    did = _deliverable(conn, admin, GOOD)
    _login(client, "admin1", "adminpass")
    resp = client.post(f"/api/deliverables/{did}/github-issue/preview", json={"repository": "no-such-repo"})
    assert resp.status_code == 400, resp.text
    assert "no-such-repo" in resp.json()["detail"]


def test_route_apply_unknown_repository_is_400_not_500(client_and_conn, monkeypatch):
    monkeypatch.setenv("HAIR_GITHUB_TOKEN", "test-token")
    client, conn = client_and_conn
    admin = conn.execute("SELECT * FROM users WHERE username = 'admin1'").fetchone()
    did = _deliverable(conn, admin, GOOD)
    _login(client, "admin1", "adminpass")
    resp = client.post(f"/api/deliverables/{did}/github-issue", json={"repository": "no-such-repo"})
    assert resp.status_code == 400, resp.text
    assert "no-such-repo" in resp.json()["detail"]
