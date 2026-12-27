"""(2026-12-07, 사용자 요청 "P1 개선 아이템 우선순위대로") — 화면 정의가 빠짐없는지(화면 동작은 tests/e2e/test_ux_p1.py).

- P1-6 상태 다섯 묶음: DB에 있는 모든 상태 값이 대기·진행 중·검토 대기·완료·막힘 중 하나로 칠해진다.
- P1-5 현황 질문 넷(2026-12-27, "관제" 추가): 현황 화면은 질문 넷(일 흐름·AI 가치·사람·자원·관제)이나 찾기·기록 중 한 곳에 빠짐없이, 한 번만 들어간다.
"""

from __future__ import annotations

import re
import sqlite3

from hair_platform import db, webui

HTML = webui.INDEX_HTML


def _array(name: str) -> list[str]:
    body = re.search(r"const " + name + r" = \[([^\]]*)\]", HTML).group(1)  # pyright: ignore[reportOptionalMemberAccess]
    return re.findall(r'"([a-z_]+)"', body)


def test_every_db_status_value_has_one_of_five_groups():
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    db.init_schema(conn)
    sql = "\n".join(r[0] or "" for r in conn.execute("SELECT sql FROM sqlite_master WHERE type = 'table'"))
    statuses = set()
    for body in re.findall(r"CHECK\s*\(\s*status IN \(([^)]*)\)", sql):
        statuses |= set(re.findall(r"'([a-z_]+)'", body))
    block = HTML[HTML.index("const STATUS_GROUPS = {"):HTML.index("const _STATUS_GROUP_OF")]
    grouped = re.findall(r'"([a-z_]+)"', block)
    assert len(grouped) == len(set(grouped)), "한 상태가 두 묶음에 들어 있다"
    # 지식 등록·도구 실행처럼 업무 흐름 밖의 상태는 묶지 않아도 된다(이름만 보인다)
    outside = {"withdrawn", "superseded", "removed", "skipped", "available", "unavailable", "offboarded", "active",
               "deprecated", "revised", "executed", "expired", "sent", "open", "closed", "resolved", "dismissed",
               "accepted", "candidate", "retired", "seeded", "started"}  # 배운 점·비교 실행·시드 — 업무 흐름 밖
    missing = statuses - set(grouped) - outside
    assert not missing, sorted(missing)


def test_status_menu_is_three_questions_plus_find():
    status = set(_array("NAV_STATUS"))
    find = set(_array("NAV_STATUS_FIND"))
    groups_body = HTML[HTML.index("const NAV_STATUS_GROUPS = ["):HTML.index("const NAV_STATUS_FIND")]
    labels = re.findall(r'label: "([^"]+)"', groups_body)
    tabs = [set(re.findall(r'"([a-z_]+)"', t)) for t in re.findall(r"tabs: \[([^\]]*)\]", groups_body)]
    assert labels == ["일 흐름", "AI 가치", "사람·자원", "관제"]
    in_groups = set().union(*tabs)
    assert in_groups | find == status and not (in_groups & find)
    assert sum(len(t) for t in tabs) == len(in_groups)  # 한 화면은 한 질문에만
