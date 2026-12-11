"""조직(부서)·직급·상사(2026-12-11) — 사람 인력 관리의 "조직"·"직급 체계" 화면과 배치.

예전엔 상사가 두 곳(`users.manager_id` — 결재선, `human_pool.manager_id` — 조직도)에 따로 저장돼 서로 어긋날 수 있었고, 부서는 사람마다
적는 글자라 이름이 바뀌면 한 명씩 고쳐야 했다. 이제 부서(`org_units`)와 배치(`human_pool.org_unit_id`)가 정본이고, 상사는 거기서 정한다.

- 상사 = 따로 정한 사람(`boss_user_id`)이 있으면 그 사람, 없으면 부서장. 본인이 부서장이거나 부서장이 비었으면 윗 부서의 부서장.
- 결재선·조직도·부서별 현황이 읽는 값(`users.manager_id`·`human_pool.manager_id`·`human_pool.department`)은 `refresh`가 맞춰 준다.
  부서도 따로 정한 상사도 없는 사람은 건드리지 않는다.

모든 함수는 커밋하지 않는다 — 부르는 쪽이 `db.transaction`으로 묶는다(오류가 나면 모두 되돌린다)."""

from __future__ import annotations

import sqlite3

MAX_NAME, MAX_DEPTH = 40, 6
KINDS = {"grade": "직급", "title": "직책"}


class OrgError(ValueError):
    """사용자에게 그대로 보여 줄 문구."""


def _unit_rows(conn: sqlite3.Connection) -> dict[int, sqlite3.Row]:
    return {r["id"]: r for r in conn.execute("SELECT * FROM org_units")}


def _chain(rows: dict[int, sqlite3.Row], unit_id: int | None) -> list[int]:
    """이 부서부터 맨 위 부서까지."""
    out: list[int] = []
    while unit_id is not None and unit_id in rows and unit_id not in out:
        out.append(unit_id)
        unit_id = rows[unit_id]["parent_id"]
    return out


def _path(rows: dict[int, sqlite3.Row], unit_id: int) -> str:
    return "/".join(rows[u]["name"] for u in reversed(_chain(rows, unit_id)))


def units(conn: sqlite3.Connection) -> list[dict]:
    """쓰는 중인 부서 — 위에서 아래로."""
    rows = _unit_rows(conn)
    people = {r["id"]: r for r in conn.execute("SELECT id, name, org_unit_id, user_id, availability FROM human_pool")}
    also: dict[int, list[str]] = {}
    for c in conn.execute("SELECT c.unit_id, h.name FROM org_concurrent c JOIN human_pool h ON h.id = c.human_id WHERE h.availability != 'offboarded' ORDER BY h.name"):
        also.setdefault(c["unit_id"], []).append(c["name"])
    out = []
    for r in rows.values():
        if not r["is_active"]:
            continue
        head = people.get(r["head_human_id"])
        out.append({"id": r["id"], "name": r["name"], "parent_id": r["parent_id"], "path": _path(rows, r["id"]),
                    "depth": len(_chain(rows, r["id"])) - 1, "head_human_id": r["head_human_id"], "head_name": head["name"] if head else None,
                    "concurrent": also.get(r["id"], []),
                    "members": sum(1 for p in people.values() if p["org_unit_id"] == r["id"] and p["availability"] != "offboarded")})
    return sorted(out, key=lambda u: u["path"].split("/"))


def _name(value: str) -> str:
    name = " ".join((value or "").split())
    if not name or len(name) > MAX_NAME or "/" in name:
        raise OrgError(f"부서 이름은 1~{MAX_NAME}자이고 '/'를 쓸 수 없습니다")
    return name


def _check_place(conn: sqlite3.Connection, name: str, parent_id: int | None, unit_id: int | None = None) -> None:
    rows = _unit_rows(conn)
    if parent_id is not None:
        if parent_id not in rows or not rows[parent_id]["is_active"]:
            raise OrgError("위 부서를 찾을 수 없습니다")
        if unit_id is not None and unit_id in _chain(rows, parent_id):
            raise OrgError("부서를 자기 아래 부서로 옮길 수 없습니다")
    below = 0
    if unit_id is not None:
        below = max(len(_chain(rows, r)) for r in rows if unit_id in _chain(rows, r)) - len(_chain(rows, unit_id))
    if len(_chain(rows, parent_id)) + 1 + below > MAX_DEPTH:
        raise OrgError(f"부서는 {MAX_DEPTH}단계까지 만들 수 있습니다")
    if any(r["is_active"] and r["name"] == name and r["parent_id"] == parent_id and r["id"] != unit_id for r in rows.values()):
        raise OrgError("같은 자리에 같은 이름의 부서가 있습니다")


def create_unit(conn: sqlite3.Connection, name: str, parent_id: int | None = None) -> int:
    name = _name(name)
    _check_place(conn, name, parent_id)
    new_id = conn.execute("INSERT INTO org_units (name, parent_id) VALUES (?, ?)", (name, parent_id)).lastrowid
    assert new_id is not None
    return new_id


def get_unit(conn: sqlite3.Connection, unit_id: int) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM org_units WHERE id = ? AND is_active = 1", (unit_id,)).fetchone()
    if row is None:
        raise LookupError("부서를 찾을 수 없습니다")
    return row


def check_head(conn: sqlite3.Connection, human_id: int | None) -> None:
    """부서장이 될 수 있는 사람인가(아니면 OrgError). 비우는 것(None)은 된다."""
    if human_id is None:
        return
    person = conn.execute("SELECT user_id, availability FROM human_pool WHERE id = ?", (human_id,)).fetchone()
    if person is None or person["availability"] == "offboarded":
        raise OrgError("부서장으로 정할 사람을 찾을 수 없습니다")
    if person["user_id"] is None:
        raise OrgError("부서장은 로그인 계정이 연결된 사람이어야 합니다(결재를 받을 수 있게)")


def update_unit(conn: sqlite3.Connection, unit_id: int, changes: dict) -> None:
    """이름(`name`)·위 부서(`parent_id`)·부서장(`head_human_id`) — 준 것만 바꾼다."""
    row = get_unit(conn, unit_id)
    name = _name(changes["name"]) if changes.get("name") is not None else row["name"]
    parent_id = changes["parent_id"] if "parent_id" in changes else row["parent_id"]
    head = changes["head_human_id"] if "head_human_id" in changes else row["head_human_id"]
    _check_place(conn, name, parent_id, unit_id)
    if head != row["head_human_id"]:
        check_head(conn, head)
    conn.execute("UPDATE org_units SET name = ?, parent_id = ?, head_human_id = ? WHERE id = ?", (name, parent_id, head, unit_id))
    if head is not None:  # 아직 부서가 없는 사람을 부서장으로 정하면 그 부서 사람이 된다 — 다른 부서 사람이면 겸임으로 둔다
        conn.execute("UPDATE human_pool SET org_unit_id = ? WHERE id = ? AND org_unit_id IS NULL", (unit_id, head))
    refresh(conn)


def close_unit(conn: sqlite3.Connection, unit_id: int, move_to: int | None = None) -> int:
    """부서를 없앤다. 사람이나 아래 부서가 있으면 `move_to` 부서로 옮긴다(통합). 옮긴 사람 수."""
    get_unit(conn, unit_id)
    rows = _unit_rows(conn)
    children = [r for r in rows.values() if r["parent_id"] == unit_id and r["is_active"]]
    people = [r[0] for r in conn.execute("SELECT id FROM human_pool WHERE org_unit_id = ?", (unit_id,))]
    if (children or people) and move_to is None:
        raise OrgError(f"이 부서에 사람 {len(people)}명, 아래 부서 {len(children)}개가 있습니다 — 옮길 부서를 고르세요")
    if move_to is not None:
        get_unit(conn, move_to)
        if unit_id in _chain(rows, move_to):
            raise OrgError("없앨 부서나 그 아래 부서로는 옮길 수 없습니다")
        for c in children:
            _check_place(conn, c["name"], move_to, c["id"])
            conn.execute("UPDATE org_units SET parent_id = ? WHERE id = ?", (move_to, c["id"]))
        conn.execute("UPDATE human_pool SET org_unit_id = ? WHERE org_unit_id = ?", (move_to, unit_id))
    conn.execute("UPDATE org_units SET is_active = 0, head_human_id = NULL WHERE id = ?", (unit_id,))
    refresh(conn)
    return len(people)


def check_path(path: str | None) -> None:
    """쓸 수 있는 부서 경로인가(아니면 OrgError)."""
    parts = [p for p in (path or "").split("/") if p.strip()]
    if len(parts) > MAX_DEPTH:
        raise OrgError(f"부서는 {MAX_DEPTH}단계까지 만들 수 있습니다")
    for p in parts:
        _name(p)


def ensure_path(conn: sqlite3.Connection, path: str | None) -> int | None:
    """`영업본부/영업1팀` → 그 부서(없으면 만든다). 비면 None. 인사 자료 가져오기와 예전 방식(글자로 적기)이 쓴다."""
    parent: int | None = None
    for part in [p.strip() for p in (path or "").replace("\\", "/").split("/") if p.strip()]:
        name = _name(part)
        row = conn.execute("SELECT id FROM org_units WHERE is_active = 1 AND name = ? AND parent_id IS ?", (name, parent)).fetchone()
        parent = row[0] if row else create_unit(conn, name, parent)
    return parent


# ---------------------------------------------------------------- 배치·상사

def place(conn: sqlite3.Connection, human_id: int, changes: dict) -> None:
    """부서(`org_unit_id`)·직급(`grade_id`)·직책(`title_id`)·따로 정한 상사(`boss_user_id`) — 준 것만. None이면 비운다."""
    row = conn.execute("SELECT * FROM human_pool WHERE id = ?", (human_id,)).fetchone()
    if row is None:
        raise LookupError("사람을 찾을 수 없습니다")
    if changes.get("org_unit_id") is not None:
        get_unit(conn, changes["org_unit_id"])
    for key, kind in (("grade_id", "grade"), ("title_id", "title")):
        if changes.get(key) is not None and conn.execute(
                "SELECT 1 FROM job_levels WHERE id = ? AND kind = ? AND is_active = 1", (changes[key], kind)).fetchone() is None:
            raise OrgError(f"{KINDS[kind]}을 찾을 수 없습니다" if kind == "grade" else "직책을 찾을 수 없습니다")
    boss = changes.get("boss_user_id")
    if boss is not None:
        if boss == row["user_id"]:
            raise OrgError("본인을 상사로 지정할 수 없습니다")
        if conn.execute("SELECT 1 FROM users WHERE id = ?", (boss,)).fetchone() is None:
            raise LookupError("상사로 정할 계정을 찾을 수 없습니다")
    for key in ("org_unit_id", "grade_id", "title_id", "boss_user_id"):
        if key in changes:
            conn.execute(f"UPDATE human_pool SET {key} = ? WHERE id = ?", (changes[key], human_id))  # noqa: S608 — 고정 열 이름
    if changes.get("org_unit_id", 0) is None:
        conn.execute("UPDATE human_pool SET department = NULL WHERE id = ?", (human_id,))
    refresh(conn, {human_id} if {"org_unit_id", "boss_user_id"} & set(changes) else set())


def adopt_account(conn: sqlite3.Connection, human_id: int) -> None:
    """계정을 연결했다 — 그 계정에 이미 정해 둔 상사가 있으면 따로 정한 상사로 이어받는다."""
    conn.execute("UPDATE human_pool SET boss_user_id = (SELECT manager_id FROM users WHERE id = human_pool.user_id) "
                 "WHERE id = ? AND boss_user_id IS NULL AND org_unit_id IS NULL AND user_id IS NOT NULL", (human_id,))
    refresh(conn)


def set_account_boss(conn: sqlite3.Connection, user_id: int, boss_user_id: int | None) -> None:
    """계정 쪽에서 상사를 정했다 — 사람 인력이 연결돼 있으면 거기에, 아니면 계정에만."""
    human = conn.execute("SELECT id FROM human_pool WHERE user_id = ?", (user_id,)).fetchone()
    conn.execute("UPDATE users SET manager_id = ? WHERE id = ?", (boss_user_id, user_id))
    if human is not None:
        place(conn, human[0], {"boss_user_id": boss_user_id})


def refresh(conn: sqlite3.Connection, touched: set[int] | frozenset[int] = frozenset()) -> None:
    """부서 이름과 상사를 배치에 맞춘다. `touched` — 부서·상사를 비웠어도 다시 정할 사람."""
    rows = _unit_rows(conn)
    people = {r["id"]: r for r in conn.execute("SELECT * FROM human_pool")}
    changed: list[int] = []
    for h in people.values():
        unit, boss = h["org_unit_id"], h["boss_user_id"]
        if unit in rows and h["department"] != _path(rows, unit):
            conn.execute("UPDATE human_pool SET department = ? WHERE id = ?", (_path(rows, unit), h["id"]))
        if h["availability"] == "offboarded" or (unit is None and boss is None and h["id"] not in touched):
            continue
        if boss is None:
            for u in _chain(rows, unit):
                head = people.get(rows[u]["head_human_id"])
                if head is not None and head["id"] != h["id"] and head["user_id"] is not None and head["availability"] != "offboarded":
                    boss = head["user_id"]
                    break
        if boss != h["manager_id"]:
            conn.execute("UPDATE human_pool SET manager_id = ? WHERE id = ?", (boss, h["id"]))
        if h["user_id"] is not None:
            if conn.execute("UPDATE users SET manager_id = ? WHERE id = ? AND manager_id IS NOT ?", (boss, h["user_id"], boss)).rowcount:
                changed.append(h["user_id"])
    for start in changed:
        seen, cur = {start}, start
        while True:
            r = conn.execute("SELECT manager_id FROM users WHERE id = ?", (cur,)).fetchone()
            cur = r[0] if r else None
            if cur is None:
                break
            if cur == start:
                raise OrgError("서로가 서로의 상사가 됩니다 — 부서장이나 상사를 다시 정하세요")
            if cur in seen:
                break
            seen.add(cur)


def chart(conn: sqlite3.Connection, user_id: int) -> dict:
    """조직도 — 부서마다 사람(부서장 먼저, 직책·직급 높은 순)과 소속 에이전트. 모두가 보는 화면이라 비용·성과·스킬·사번은 넣지 않는다."""
    level = {r["id"]: r for r in conn.execute("SELECT id, name, rank FROM job_levels")}
    people = [r for r in conn.execute("SELECT * FROM human_pool WHERE availability != 'offboarded' ORDER BY name")]
    account = {r["id"]: r["username"] for r in conn.execute("SELECT id, username FROM users")}
    by_account = {r["user_id"]: r["name"] for r in people if r["user_id"] is not None}
    also: dict[int, set[int]] = {}
    for r in conn.execute("SELECT human_id, unit_id FROM org_concurrent"):
        also.setdefault(r["unit_id"], set()).add(r["human_id"])

    def who(uid: int | None) -> str | None:
        return by_account.get(uid) or account.get(uid) if uid is not None else None

    def rank(p: sqlite3.Row) -> tuple:
        return tuple(-(level[p[k]]["rank"] if p[k] in level else 0) for k in ("title_id", "grade_id"))

    def person(p: sqlite3.Row, head: int | None = None, extra: bool = False) -> dict:
        return {"name": p["name"], "role": p["role"], "grade": level[p["grade_id"]]["name"] if p["grade_id"] in level else None,
                "title": level[p["title_id"]]["name"] if p["title_id"] in level else None, "is_head": p["id"] == head, "concurrent": extra,
                "is_me": p["user_id"] == user_id}

    agents = [r for r in conn.execute("SELECT COALESCE(name, role_name) AS name, owner_user_id, org_unit_id FROM agent_pool WHERE status = 'active' ORDER BY 1")]

    def bots(unit: int | None, known: set[int] | None = None) -> list[dict]:
        return [{"name": a["name"], "owner": who(a["owner_user_id"])} for a in agents
                if (a["org_unit_id"] == unit if known is None else a["org_unit_id"] not in known)]

    rows = units(conn)
    live = {u["id"] for u in rows}
    out = []
    for u in rows:
        own = [p for p in people if p["org_unit_id"] == u["id"]]
        # 부서장이 다른 부서 소속이면(겸임) 그 부서에도 보인다
        guests = [p for p in people if p["org_unit_id"] != u["id"] and (p["id"] in also.get(u["id"], ()) or p["id"] == u["head_human_id"])]
        members = [person(p, u["head_human_id"]) for p in sorted(own, key=rank)] + [person(p, u["head_human_id"], True) for p in sorted(guests, key=rank)]
        members.sort(key=lambda m: (not m["is_head"], m["concurrent"]))  # 안정 정렬 — 나머지 순서는 그대로
        out.append({"id": u["id"], "name": u["name"], "parent_id": u["parent_id"], "members": members, "agents": bots(u["id"])})
    me = next((p for p in people if p["user_id"] == user_id), None)
    return {"units": out, "unplaced": [person(p) for p in people if p["org_unit_id"] not in live], "shared_agents": bots(None, live),
            "me": {"unit": next((u["path"] for u in rows if u["id"] == me["org_unit_id"]), None), "boss": who(me["manager_id"])} if me is not None else None,
            "counts": {"units": len(rows), "people": len(people), "agents": len(agents)}}


# ---------------------------------------------------------------- 인사 관리자의 한계

def snapshot(conn: sqlite3.Connection) -> dict[int, tuple]:
    return {r["id"]: (r["user_id"], r["org_unit_id"], r["grade_id"], r["title_id"], r["manager_id"], r["availability"])
            for r in conn.execute("SELECT * FROM human_pool")}


def check_allowed(conn: sqlite3.Connection, user: sqlite3.Row, before: dict[int, tuple]) -> None:
    """인사 관리자는 본인과 관리자의 부서·직급·상사를 바꿀 수 없다(다른 변경의 영향으로 바뀌는 것도). 관리자는 제한이 없다."""
    if user["role"] == "admin":
        return
    admins = {r[0] for r in conn.execute("SELECT id FROM users WHERE role = 'admin'")}
    after = snapshot(conn)
    for hid in set(before) | set(after):
        was, now = before.get(hid), after.get(hid)
        if was == now:
            continue
        accounts = {x[0] for x in (was, now) if x is not None}
        if user["id"] in accounts:
            raise PermissionError("본인의 부서·직급·상사가 바뀌는 일은 다른 인사 관리자나 관리자가 해야 합니다")
        if accounts & admins:
            raise PermissionError("관리자 계정의 부서·직급·상사는 관리자만 바꿀 수 있습니다")


def manages(conn: sqlite3.Connection, user: sqlite3.Row, human_id: int) -> bool:
    """매니저가 이 사람의 스킬·업무량·휴가를 고칠 수 있나 — 둘 다 부서가 있으면 자기 부서와 그 아래만. 관리자·인사 관리자는 모두."""
    if user["role"] == "admin" or user["is_hr"]:
        return True
    if user["role"] != "manager":
        return False
    mine = conn.execute("SELECT org_unit_id FROM human_pool WHERE user_id = ?", (user["id"],)).fetchone()
    theirs = conn.execute("SELECT org_unit_id FROM human_pool WHERE id = ?", (human_id,)).fetchone()
    if not mine or not theirs or mine[0] is None or theirs[0] is None:
        return True  # 부서를 정하지 않은 조직에서는 예전처럼
    return mine[0] in _chain(_unit_rows(conn), theirs[0])


# ---------------------------------------------------------------- 직급·직책

def levels(conn: sqlite3.Connection) -> list[dict]:
    return [dict(r) for r in conn.execute(
        "SELECT l.id, l.kind, l.name, l.rank, (SELECT COUNT(*) FROM human_pool h WHERE h.grade_id = l.id OR h.title_id = l.id) AS people "
        "FROM job_levels l WHERE l.is_active = 1 ORDER BY l.kind, l.rank, l.id")]


def save_level(conn: sqlite3.Connection, kind: str, name: str, rank: int, level_id: int | None = None) -> int:
    name = " ".join((name or "").split())
    if kind not in KINDS or not name or len(name) > MAX_NAME:
        raise OrgError(f"이름은 1~{MAX_NAME}자로 적으세요")
    if conn.execute("SELECT 1 FROM job_levels WHERE kind = ? AND name = ? AND is_active = 1 AND id IS NOT ?", (kind, name, level_id)).fetchone():
        raise OrgError(f"이미 있는 {KINDS[kind]}입니다")
    if level_id is None:
        new_id = conn.execute("INSERT INTO job_levels (kind, name, rank) VALUES (?, ?, ?)", (kind, name, rank)).lastrowid
        assert new_id is not None
        return new_id
    if not conn.execute("UPDATE job_levels SET name = ?, rank = ? WHERE id = ? AND kind = ?", (name, rank, level_id, kind)).rowcount:
        raise LookupError("직급·직책을 찾을 수 없습니다")
    return level_id


def remove_level(conn: sqlite3.Connection, level_id: int) -> None:
    used = conn.execute("SELECT COUNT(*) FROM human_pool WHERE grade_id = ? OR title_id = ?", (level_id, level_id)).fetchone()[0]
    if used:
        raise OrgError(f"{used}명이 쓰고 있어 지울 수 없습니다 — 먼저 다른 직급·직책으로 바꾸세요")
    conn.execute("UPDATE job_levels SET is_active = 0 WHERE id = ?", (level_id,))
