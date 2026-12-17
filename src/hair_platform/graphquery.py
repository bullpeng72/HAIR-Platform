"""GraphDB 기반 관계분석 Agent의 관계 질의 — 사용자 요청(2026-09-26, 3차).

전용 그래프DB 서버(Neo4j 등)를 두지 않고, 이미 있는 관계형 데이터
(`users.manager_id`, `assignments`, `tasks`)를 그래프로 취급해 조회한다
(로컬/온프레미스 우선 원칙 — 결정 5의 SQLite 중심 저장 정책과도
일관된다). 새 저장소를 추가하지 않는다. 실사용 규모·질의 복잡도가 커지면
`networkx`나 정식 그래프DB로 교체를 재검토한다(오픈 이슈).

**경계(중요, 실제로 코드에서 강제)**: 관계분석 Agent가
성과 데이터(`performance_score`·`performance_consent`)를 우회 노출할
위험을 지적했다 — 이 모듈의 모든 쿼리는 "누가 누구를 관리하는지"·"이
업무를 누가 맡았는지" 같은 **관계** 정보만 SELECT한다. 성과 관련 컬럼은
이 파일 어디에도 등장하지 않는다(회귀 테스트가 소스 자체를 검사해 이를
보장한다).
"""

from __future__ import annotations

import sqlite3


def manager_chain(
    conn: sqlite3.Connection, user_id: int, max_depth: int = 10
) -> list[dict]:
    """이 사람의 상사 → 그 상사의 상사 순으로 체인을 반환한다(순환 방지).

    `approvals.build_manager_chain`과 같은 순회 로직이지만, 이 모듈은
    결재라인 자동라우팅이 아니라 "관계 질의" 자체가 목적이라 사람이 읽을
    관계 정보(username 포함)를 반환한다.
    """
    chain: list[dict] = []
    seen = {user_id}
    row = conn.execute(
        "SELECT manager_id FROM users WHERE id = ?", (user_id,)
    ).fetchone()
    depth = 0
    while row and row["manager_id"] is not None and depth < max_depth:
        manager_id = row["manager_id"]
        if manager_id in seen:
            break
        manager_row = conn.execute(
            "SELECT id, username FROM users WHERE id = ?", (manager_id,)
        ).fetchone()
        if manager_row is None:
            break
        chain.append({"id": manager_row["id"], "username": manager_row["username"]})
        seen.add(manager_id)
        row = conn.execute(
            "SELECT manager_id FROM users WHERE id = ?", (manager_id,)
        ).fetchone()
        depth += 1
    return chain


def direct_reports(conn: sqlite3.Connection, manager_id: int) -> list[dict]:
    """이 사람에게 직접 보고하는 사람 목록(관계만 — 성과 데이터 없음)."""
    rows = conn.execute(
        "SELECT id, username FROM users WHERE manager_id = ?", (manager_id,)
    ).fetchall()
    return [{"id": r["id"], "username": r["username"]} for r in rows]


def task_assignment_owner(conn: sqlite3.Connection, task_id: int) -> dict | None:
    """이 Task를 실제로 담당하는(confirmed) 리소스와 요청자 관계를 반환한다."""
    row = conn.execute(
        "SELECT a.id AS assignment_id, a.resource_type, a.resource_id, "
        "a.requested_by, u.username AS requested_by_username "
        "FROM assignments a JOIN users u ON u.id = a.requested_by "
        "WHERE a.task_id = ? AND a.status = 'confirmed' ORDER BY a.id DESC LIMIT 1",
        (task_id,),
    ).fetchone()
    if row is None:
        return None
    return {
        "assignment_id": row["assignment_id"],
        "resource_type": row["resource_type"],
        "resource_id": row["resource_id"],
        "requested_by": row["requested_by"],
        "requested_by_username": row["requested_by_username"],
    }


def org_chart_summary(conn: sqlite3.Connection, limit: int = 50) -> list[dict]:
    """조직도와 같은 데이터를 관계 목록으로 요약한다 — 성과 데이터는
    포함하지 않는다.

    사용자 요청(2026-11-03, "표시되는 내용 중 요청자ID, 리소스, Task
    ID만으로는 관계를 파악하기 어려워... 가독성 높고 의미있는 정보전달이
    되기 위한 노출 항목을 제안해줘" → "그렇게 수정해줘") — "Admin
    GraphDB 관계 조회" 화면이 원시 ID(`requested_by=1`, `resource=
    agent #51`)만 보여줘서 매니저가 다른 화면을 오가야 관계를 읽을 수
    있었다. `users`/`agent_pool`/`human_pool`을 LEFT JOIN해 사람이 읽을
    이름(`requested_by_username`/`resource_name`)과 업무 상태
    (`task_status`)를 추가한다 — 기존 필드(`task_id`/`resource_type`/
    `resource_id`/`requested_by`/`role_name`)는 그대로 둬서
    `context_for_prompt()`가 깨지지 않게 한다. `resource_name`은
    agent_pool에 admin이 지정한 `name`이 있으면 그걸, 없으면
    `role_name`을 쓴다(사람은 `human_pool.name` 하나뿐). 성과 컬럼
    (`performance_score`/`performance_consent`)은 여전히 어디에도
    SELECT하지 않는다(`test_gc86`이 계속 보증)."""
    rows = conn.execute(
        "SELECT a.id AS assignment_id, a.task_id, a.resource_type, a.resource_id, "
        "a.requested_by, ru.username AS requested_by_username, "
        "t.role_name, t.status AS task_status, "
        "CASE a.resource_type "
        "WHEN 'agent' THEN COALESCE(ap.name, ap.role_name) "
        "WHEN 'human' THEN hp.name "
        "WHEN 'pipeline' THEN pt.name "
        "ELSE NULL END AS resource_name "
        "FROM assignments a "
        "JOIN tasks t ON t.id = a.task_id "
        "JOIN users ru ON ru.id = a.requested_by "
        "LEFT JOIN agent_pool ap ON a.resource_type = 'agent' AND a.resource_id = ap.id "
        "LEFT JOIN human_pool hp ON a.resource_type = 'human' AND a.resource_id = hp.id "
        "LEFT JOIN pipeline_templates pt ON a.resource_type = 'pipeline' AND a.resource_id = pt.id "
        "WHERE a.status = 'confirmed' ORDER BY a.id DESC LIMIT ?",
        (limit,),
    ).fetchall()
    return [dict(row) for row in rows]


def reporting_lines(conn: sqlite3.Connection, limit: int = 200) -> list[dict]:
    """활성 사용자의 상사 → 직속 부하 관계(`users.manager_id`)를 사람이 읽을 이름과 함께 반환한다."""
    rows = conn.execute(
        "SELECT m.id AS manager_id, m.username AS manager_username, "
        "u.id AS report_id, u.username AS report_username "
        "FROM users u JOIN users m ON m.id = u.manager_id "
        "WHERE u.is_active = 1 ORDER BY m.username, u.username LIMIT ?",
        (limit,),
    ).fetchall()
    return [dict(row) for row in rows]


_RESOURCE_LABEL = {"agent": "에이전트", "human": "사람", "pipeline": "파이프라인"}


def context_for_prompt(conn: sqlite3.Connection) -> str:
    """관계분석 Agent가 LLM 프롬프트에 넣을 관계 컨텍스트 텍스트를 만든다.

    QA 실측(2026-12-17) — 예전에는 확정 배정만 원시 ID(`task#85 -> pipeline#1 (요청자 user#22)`)로
    넣어, "kim.manager의 부하 직원은 누구?"에 모델이 "부하 없음"이라고 답했다(`users.manager_id`의
    보고 관계는 프롬프트에 아예 없었다). 그리고 요청자를 담당자로 오인했다. 이제 보고 관계를 이름과 함께
    먼저 넣고, 배정은 담당·요청자를 이름으로 구분해 적는다."""
    reports = reporting_lines(conn)
    rows = org_chart_summary(conn)
    if not reports and not rows:
        return "현재 확정된 배정 관계가 없습니다."
    sections: list[str] = []
    if reports:
        by_manager: dict[tuple[int, str], list[str]] = {}
        for r in reports:
            by_manager.setdefault((r["manager_id"], r["manager_username"]), []).append(
                f"{r['report_username']}(user#{r['report_id']})"
            )
        sections.append(
            "현재 조직의 보고 관계(상사 → 직속 부하):\n"
            + "\n".join(f"- {name}(user#{mid}) → {', '.join(subs)}" for (mid, name), subs in by_manager.items())
        )
    else:
        sections.append("현재 조직의 보고 관계: 상사가 지정된 사용자가 없습니다.")
    if rows:
        lines = []
        for r in rows:
            label = _RESOURCE_LABEL.get(r["resource_type"], r["resource_type"])
            name = f" '{r['resource_name']}'" if r.get("resource_name") else ""
            lines.append(
                f"- 배정#{r['assignment_id']}: task#{r['task_id']}({r['role_name']}, 상태 {r['task_status']}) "
                f"→ 담당 {label}{name}({r['resource_type']}#{r['resource_id']}) / "
                f"요청자 {r['requested_by_username']}(user#{r['requested_by']})"
            )
        sections.append(
            "현재 조직의 확정된 배정 관계(요청자는 업무를 맡긴 사람이지 담당자가 아님):\n" + "\n".join(lines)
        )
    else:
        sections.append("현재 조직의 확정된 배정 관계: 없음")
    return "\n\n".join(sections)


def as_tool(conn: sqlite3.Connection):
    """GraphDB 조직배정관계조회를 실제 CrewAI Tool로 감싼다(사용자 요청
    2026-09-27 — "MCP Tool처럼, CrewAI Tool처럼 동작하도록 개선해줘"). 경계는
    `context_for_prompt()` 자체가 성과 컬럼을 절대 SELECT하지 않는
    것으로 이미 보장된다 — Tool로 감싸도 호출하는 함수가 그대로이므로 이
    보장은 변하지 않는다(회귀 테스트 `test_gc86`이 계속 이 파일의 소스
    자체를 검사한다). `crewai`는 지연 import한다."""
    from hair_platform.tool_shim import tool  # CrewAI가 없어도 도구가 동작(2026-12-02, `tool_shim`)

    # 사용자 보고(2026-10-06, 실제 크루 실행에서 "OpenAI function name
    # cannot be empty" 크래시) — 설치된 crewai 버전의 `sanitize_tool_name()`
    # 이 함수명을 ASCII로 정규화하며 비-ASCII 문자를 전부 버린다(`name.
    # encode("ascii", "ignore")`). 한글만으로 된 이름("조직도 관계 조회")은
    # 빈 문자열이 돼 즉시 예외가 난다 — Tool Pool 한글 이름은 그대로 두고
    # LLM에 실제로 전달되는 함수명만 ASCII로 바꾼다.
    @tool("org_relationship_query")
    def query_org_relationships() -> str:
        """조직도·직속상사·배정 현황 등 관계형 데이터를 조회한다(성과
        데이터는 포함하지 않는다). 관계 정보가 실제로 필요할 때만 호출하라."""
        return context_for_prompt(conn)

    return query_org_relationships


def stats(conn: sqlite3.Connection) -> dict:
    """사용자 요청(2026-10-26, "Admin에... GraphDB 관리 기능을 추가해줘
    (... 간단한 통계 등)") — GraphDB는 별도 저장소가 없어(모듈 docstring
    참고) "조각 수"류 통계가 성립하지 않는다. 대신 지금 관계 그래프의
    크기를 가늠할 수 있는 단순 COUNT만 낸다 — 전부 관계 컬럼만 보고
    성과 컬럼은 여기도 등장하지 않는다."""
    users_with_manager = conn.execute(
        "SELECT COUNT(*) AS c FROM users WHERE manager_id IS NOT NULL"
    ).fetchone()["c"]
    distinct_managers = conn.execute(
        "SELECT COUNT(DISTINCT manager_id) AS c FROM users WHERE manager_id IS NOT NULL"
    ).fetchone()["c"]
    confirmed_assignments = conn.execute(
        "SELECT COUNT(*) AS c FROM assignments WHERE status = 'confirmed'"
    ).fetchone()["c"]
    return {
        "users_with_manager_count": users_with_manager,
        "distinct_managers_count": distinct_managers,
        "confirmed_assignments_count": confirmed_assignments,
    }
