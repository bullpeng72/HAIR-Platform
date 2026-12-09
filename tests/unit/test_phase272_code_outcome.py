"""코드 결과물의 실제 결과(2026-12-09, 평가 개선 H6) — PR이 병합됐나·CI가 통과했나를 기록해 평가가 맞았는지 볼 정답으로 쓴다.
GitHub API는 흉내 낸다(네트워크 없음)."""

from __future__ import annotations

import pytest

from hair_platform import automation, repo_commit


def _uid(conn, name):
    return conn.execute("SELECT id FROM users WHERE username = ?", (name,)).fetchone()[0]


@pytest.mark.parametrize("runs, statuses, expected", [
    ([], [], "none"),
    ([{"status": "completed", "conclusion": "success"}], [{"state": "success"}], "success"),
    ([{"status": "completed", "conclusion": "success"}, {"status": "in_progress"}], [], "pending"),
    ([{"status": "completed", "conclusion": "failure"}, {"status": "in_progress"}], [], "failure"),
    ([], [{"state": "error"}], "failure"),
])
def test_ci_state(runs, statuses, expected):
    assert repo_commit.ci_state(runs, statuses) == expected


@pytest.mark.parametrize("pr, ci, expected", [
    ("merged", "success", "accepted"), ("merged", "none", "accepted"), ("closed", "success", "rejected"),
    ("open", "failure", "rejected"), ("open", "pending", "pending"), ("merged", "pending", "pending"),
])
def test_outcome_of(pr, ci, expected):
    assert repo_commit.outcome_of(pr, ci) == expected


def _commit_row(conn, tmp_path):
    admin = _uid(conn, "admin1")
    repo_commit.ensure_schema(conn)
    from hair_platform import code_repos

    code_repos.ensure_schema(conn)
    repo = conn.execute("INSERT INTO code_repositories (name, path) VALUES ('game', ?)", (str(tmp_path),)).lastrowid
    bid = conn.execute("INSERT INTO briefs (submitted_by, raw_text) VALUES (?, '게임')", (admin,)).lastrowid
    task = conn.execute("INSERT INTO tasks (brief_id, role_name) VALUES (?, '개발')", (bid,)).lastrowid
    did = conn.execute("INSERT INTO deliverables (task_id, author_type, author_id, content) VALUES (?, 'agent', 1, 'x')",
                       (task,)).lastrowid
    row = conn.execute(
        "INSERT INTO deliverable_repo_commits (deliverable_id, repository_id, commit_sha, branch, files, committed_by, "
        "pr_url, pr_number, pr_state) VALUES (?, ?, 'abc1234', 'hair/deliverable-1', '[]', ?, 'https://gh/pr/7', 7, 'open')",
        (did, repo, admin)).lastrowid
    conn.commit()
    return row, did


def _fake_github(monkeypatch, pr, runs, statuses):
    calls = []

    def _get(path, token):
        calls.append(path)
        if path.endswith("/pulls/7"):
            return pr
        if path.endswith("/check-runs"):
            return {"check_runs": runs}
        if path.endswith("/status"):
            return {"statuses": statuses}
        return None

    monkeypatch.setattr(repo_commit, "_gh_get", _get)
    monkeypatch.setattr(repo_commit, "_origin_url", lambda root: "git@github.com:acme/game.git")
    monkeypatch.setenv("HAIR_GITHUB_TOKEN", "t")
    return calls


def test_merged_pr_with_green_ci_is_accepted_and_logged_once(client_and_conn, monkeypatch, tmp_path):
    _client, conn = client_and_conn
    row, did = _commit_row(conn, tmp_path)
    calls = _fake_github(monkeypatch, {"merged_at": "2026-12-09T10:00:00Z", "state": "closed", "head": {"sha": "abc1234"}},
                         [{"status": "completed", "conclusion": "success"}], [])
    assert repo_commit.refresh_outcome(conn, row) == {"pr_state": "merged", "ci_state": "success", "outcome": "accepted"}
    assert calls[0] == "/repos/acme/game/pulls/7"
    repo_commit.refresh_outcome(conn, row)
    logged = conn.execute("SELECT COUNT(*) FROM audit_log WHERE action = 'deliverable_code_outcome' AND subject_id = ?",
                          (did,)).fetchone()[0]
    assert logged == 1
    hist = repo_commit.history(conn, did)[0]
    assert (hist["outcome"], hist["pr_state"], hist["ci_state"]) == ("accepted", "merged", "success")


def test_failing_ci_is_rejected(client_and_conn, monkeypatch, tmp_path):
    _client, conn = client_and_conn
    row, _did = _commit_row(conn, tmp_path)
    _fake_github(monkeypatch, {"merged_at": None, "state": "open", "head": {"sha": "abc1234"}},
                 [{"status": "completed", "conclusion": "failure"}], [])
    assert repo_commit.refresh_outcome(conn, row)["outcome"] == "rejected"


def test_without_a_token_nothing_is_called(client_and_conn, monkeypatch, tmp_path):
    _client, conn = client_and_conn
    row, _did = _commit_row(conn, tmp_path)
    monkeypatch.delenv("HAIR_GITHUB_TOKEN", raising=False)
    monkeypatch.setattr(repo_commit, "_gh_get", lambda *a: pytest.fail("no GitHub call without a token"))
    assert repo_commit.refresh_outcome(conn, row) is None
    assert repo_commit.refresh_open_outcomes(conn) == 0


def test_automation_step_refreshes_open_prs_once_per_interval(client_and_conn, monkeypatch, tmp_path):
    _client, conn = client_and_conn
    row, _did = _commit_row(conn, tmp_path)
    calls = _fake_github(monkeypatch, {"merged_at": None, "state": "open", "head": {"sha": "abc1234"}},
                         [{"status": "in_progress"}], [])
    assert repo_commit.refresh_open_outcomes(conn) == 1
    assert repo_commit.refresh_open_outcomes(conn) == 0  # 30분 안에는 다시 보지 않는다
    assert len([c for c in calls if c.endswith("/pulls/7")]) == 1
    import inspect

    assert "repo_commit.refresh_open_outcomes" in inspect.getsource(automation.tick)
    assert conn.execute("SELECT outcome FROM deliverable_repo_commits WHERE id = ?", (row,)).fetchone()[0] == "pending"
