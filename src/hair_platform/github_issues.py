"""결과물 → GitHub 이슈 쓰기(2027-01-01, 0.7.0 사용성 개선 — GitHub 쓰기 커넥터 시범 2탄).

`repo_commit.py`(코드 커밋·PR)와 같은 철학이다 — 결재를 마친 결과물에 **또렷이 적힌** 지시만, 점검을
통과해야 쓴다("문제 없다면"). 추측하지 않는다: 이슈 번호·동작이 펜스 블록에 명시된 것만 쓰고, 나머지는
건너뛴 목록으로만 알린다. 등록된 저장소(`code_repositories`)의 origin이 GitHub일 때만, `repo_commit`의
PR 기능과 같은 `HAIR_GITHUB_TOKEN`(이슈 쓰기 권한 필요)으로 동작한다.

쓰는 내용은 두 가지뿐이다 — 이슈 닫기, 코멘트 남기기(또는 둘 다). 결과물 안 표기는 펜스 언어를
`github-issue`로 정확히 쓴 블록만 본다(다른 코드 펜스와 헷갈리지 않게):

```github-issue
이슈: 42
닫기: 예
코멘트:
여기부터 코멘트 본문(여러 줄 가능)
```

`이슈:` 줄이 없으면 그 블록은 건너뛴다. `닫기`·`코멘트` 둘 다 없으면("쓸 것 없음") 마찬가지다. 같은
이슈 번호가 여러 블록에 나오면 거부한다(`repo_commit`의 "같은 경로 두 번" 규칙과 같다 — 어느 쪽인지
모호해서다).

같은 결과물로 두 번 쓰면 코멘트가 중복 게시될 수 있다. 이미 이 결과물·저장소로 쓴 기록이 있으면 기본
적으로 다시 쓰지 않는다(`force=True`를 넘기면 허용 — 사람이 확인하고 또 쓰고 싶을 때).

동작 하나하나가 GitHub에 남기는 실제 부작용이라 되돌릴 수 없다(커밋처럼 git reset으로 없던 일로
만들 수 없음) — 그래서 한 동작이 실패해도 나머지는 계속 시도하고, 성공한 동작은 그때그때 바로
커밋해 기록한다(전부 끝난 뒤 한 번에 쓰면, 뒤에서 실패했을 때 앞서 실제로 일어난 GitHub 변경이
HAIR 기록에는 없는 상태로 남는다)."""

from __future__ import annotations

import os
import re
import sqlite3

from hair_platform import audit, repo_commit

MAX_ACTIONS = 20
TRUE_WORDS = {"예", "true", "yes"}

_FENCE_RE = re.compile(r"^```github-issue\s*\n(.*?)^```[ \t]*$", re.DOTALL | re.MULTILINE | re.IGNORECASE)
_ISSUE_RE = re.compile(r"^[ \t]*이슈[ \t]*[:：][ \t]*#?(\d+)[ \t]*$", re.MULTILINE)
_CLOSE_RE = re.compile(r"^[ \t]*닫기[ \t]*[:：][ \t]*(예|아니오|true|false|yes|no)[ \t]*$", re.MULTILINE | re.IGNORECASE)
_COMMENT_RE = re.compile(r"^[ \t]*코멘트[ \t]*[:：](.*)$", re.MULTILINE)


class IssueActionError(ValueError):
    """사람에게 그대로 보여 줄 수 있는 거부 사유."""


def ensure_schema(conn: sqlite3.Connection) -> None:
    conn.execute(
        "CREATE TABLE IF NOT EXISTS deliverable_issue_actions ("
        " id INTEGER PRIMARY KEY AUTOINCREMENT,"
        " deliverable_id INTEGER NOT NULL REFERENCES deliverables(id) ON DELETE CASCADE,"
        " repository_id INTEGER NOT NULL REFERENCES code_repositories(id),"
        " issue_number INTEGER NOT NULL,"
        " closed INTEGER NOT NULL DEFAULT 0,"
        " comment_url TEXT,"
        " issue_url TEXT,"
        " error TEXT,"
        " actor_id INTEGER REFERENCES users(id),"
        " created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)"
    )


# ------------------------------------------------------------------ extraction


def extract_actions(content: str) -> tuple[list[dict], list[str]]:
    """(이슈 번호·동작이 명시된 블록 목록, 건너뛴 블록의 첫 줄 목록)."""
    actions: list[dict] = []
    skipped: list[str] = []
    for m in _FENCE_RE.finditer(content or ""):
        body = m.group(1)
        first = (body.strip().splitlines()[0] if body.strip() else "(빈 블록)")[:80]
        im = _ISSUE_RE.search(body)
        if not im:
            skipped.append(first)
            continue
        cm = _CLOSE_RE.search(body)
        close = bool(cm and cm.group(1).lower() in TRUE_WORDS)
        comment = None
        hm = _COMMENT_RE.search(body)
        if hm:
            comment = "\n".join(p for p in (hm.group(1).strip(), body[hm.end():].strip("\n")) if p).strip() or None
        if not close and not comment:
            skipped.append(f"{first} — 쓸 내용 없음(닫기·코멘트 둘 다 없음)")
            continue
        actions.append({"issue": int(im.group(1)), "close": close, "comment": comment})
    return actions, skipped


# ---------------------------------------------------------------------- checks


def _deliverable(conn: sqlite3.Connection, deliverable_id: int) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM deliverables WHERE id = ?", (deliverable_id,)).fetchone()
    if row is None:
        raise IssueActionError("결과물을 찾을 수 없습니다")
    return row


def plan(conn: sqlite3.Connection, deliverable_id: int, repo_name: str) -> dict:
    """미리보기 — 아무것도 쓰지 않는다. `ok`가 참일 때만 `apply()`가 진행된다."""
    d = _deliverable(conn, deliverable_id)
    repo = repo_commit._repo(conn, repo_name)
    checks: list[dict] = []

    def check(name: str, ok: bool, detail: str = "") -> None:
        checks.append({"name": name, "ok": bool(ok), "detail": detail})

    check("결재 완료", d["status"] == "approved", f"결과물 상태: {d['status']}")

    gh = repo_commit.github_repo(repo_commit._origin_url(repo["path"]))
    check("GitHub 저장소", gh is not None, "" if gh else "origin이 GitHub가 아닙니다")

    token = os.environ.get("HAIR_GITHUB_TOKEN", "").strip()
    check("HAIR_GITHUB_TOKEN", bool(token), "" if token else "토큰이 없어 이슈에 쓸 수 없습니다")

    actions, skipped = extract_actions(d["content"])
    check("쓸 동작", 0 < len(actions) <= MAX_ACTIONS,
          f"이슈 동작 {len(actions)}개" + (f"(최대 {MAX_ACTIONS}개)" if len(actions) > MAX_ACTIONS else ""))

    seen: set[int] = set()
    dups: set[int] = set()
    for a in actions:
        (dups if a["issue"] in seen else seen).add(a["issue"])
    check("이슈 번호 중복 없음", not dups,
          f"#{', #'.join(str(n) for n in sorted(dups))}가 여러 블록에 나옵니다" if dups else "")

    already = conn.execute(
        "SELECT COUNT(*) FROM deliverable_issue_actions WHERE deliverable_id = ? AND repository_id = ?",
        (deliverable_id, repo["id"]),
    ).fetchone()[0]
    check("중복 실행 아님", already == 0,
          f"이 결과물로 이미 {already}건을 처리했습니다 — 다시 쓰면 코멘트가 중복될 수 있습니다" if already else "")

    return {
        "deliverable_id": deliverable_id, "repository": repo["name"],
        "owner": gh[0] if gh else None, "repo": gh[1] if gh else None,
        "actions": actions, "skipped_blocks": skipped, "already_done": already,
        "checks": checks, "ok": all(c["ok"] for c in checks),
    }


# ---------------------------------------------------------------------- apply


def _headers(token: str) -> dict:
    return {"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28"}


def apply(conn: sqlite3.Connection, deliverable_id: int, repo_name: str, actor: sqlite3.Row,
          force: bool = False) -> dict:
    """점검을 다시 한 뒤(`force`면 "중복 실행" 점검만 건너뜀) 통과하면 동작마다 GitHub에 쓴다.

    한 동작의 실패가 나머지를 막지 않는다 — 이미 GitHub에 일어난 변경(코멘트·닫기)은 되돌릴 수 없어서,
    성공한 동작은 그 자리에서 바로 커밋해 기록하고 실패한 동작은 사유와 함께 남긴다."""
    p = plan(conn, deliverable_id, repo_name)
    checks = [c for c in p["checks"] if not (force and c["name"] == "중복 실행 아님")]
    if not all(c["ok"] for c in checks):
        failed = [f"{c['name']}({c['detail']})" if c["detail"] else c["name"] for c in checks if not c["ok"]]
        raise IssueActionError("처리하지 않았습니다 — 통과하지 못한 점검: " + "; ".join(failed))

    import httpx

    repo = repo_commit._repo(conn, repo_name)
    owner, name = p["owner"], p["repo"]
    token = os.environ.get("HAIR_GITHUB_TOKEN", "").strip()
    results: list[dict] = []
    for a in p["actions"]:
        base = f"{repo_commit.GITHUB_API}/repos/{owner}/{name}/issues/{a['issue']}"
        closed, comment_url, issue_url, error = False, None, None, None
        try:
            if a["comment"]:
                resp = httpx.post(f"{base}/comments", headers=_headers(token), json={"body": a["comment"]}, timeout=30)
                if resp.status_code >= 300:
                    raise IssueActionError(f"코멘트 실패({resp.status_code})")
                comment_url = resp.json().get("html_url")
            if a["close"]:
                resp = httpx.patch(base, headers=_headers(token), json={"state": "closed"}, timeout=30)
                if resp.status_code >= 300:
                    raise IssueActionError(f"닫기 실패({resp.status_code})")
                closed = True
                issue_url = resp.json().get("html_url")
        except httpx.HTTPError as exc:
            error = f"GitHub 연결 실패: {exc}"[:200]
        except IssueActionError as exc:
            error = str(exc)
        issue_url = issue_url or f"https://github.com/{owner}/{name}/issues/{a['issue']}"
        conn.execute(
            "INSERT INTO deliverable_issue_actions "
            "(deliverable_id, repository_id, issue_number, closed, comment_url, issue_url, error, actor_id) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (deliverable_id, repo["id"], a["issue"], int(closed), comment_url, issue_url, error, actor["id"]),
        )
        conn.commit()  # 동작마다 바로 커밋 — GitHub에는 이미 일어난 변경이라 기록을 잃으면 안 된다.
        results.append({"issue": a["issue"], "closed": closed, "comment_url": comment_url,
                        "issue_url": issue_url, "error": error})
    audit.record(conn, actor["id"], "deliverable_github_issue_action", "deliverables", deliverable_id,
                 after={"repository": repo_name, "results": results})
    conn.commit()
    return {"repository": repo_name, "results": results}


def history(conn: sqlite3.Connection, deliverable_id: int) -> list[dict]:
    rows = conn.execute(
        "SELECT a.issue_number, a.closed, a.comment_url, a.issue_url, a.error, a.created_at, "
        "r.name AS repository, u.username "
        "FROM deliverable_issue_actions a JOIN code_repositories r ON r.id = a.repository_id "
        "LEFT JOIN users u ON u.id = a.actor_id WHERE a.deliverable_id = ? ORDER BY a.id DESC",
        (deliverable_id,),
    ).fetchall()
    return [dict(r) for r in rows]
