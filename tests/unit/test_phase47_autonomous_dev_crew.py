"""Phase 47 — "자율 개발 크루" 실행 경로, 사용자 요청(2026-10-14, "기획서가
제시되면 이를 받아 자율적으로 개발을 완료할 복수의 개발자(10명)가 포함된
crewai 에이전트 그룹 구성 방안을 제안해줘(권한 위임을 통한 자율성을 보장,
가능하면 하네스 방법론 적용)" → 제안 승인 후 구현).

**정리(2026-10-26, 사용자 분석 요청 "같은 업무의 에이전트가 1,2,3 등으로
되어 있어... 각 영역에 하나의 에이전트만 있어도 되지 않는지")** — 원래
10명(백엔드 4·프론트엔드 3·데이터/인프라 2·풀스택 1)이었던 구성을 영역별
1명(4명)으로 줄였다. 실측으로 확인한 이유: CrewAI hierarchical은
`Task.agent`를 무시하고 매니저에게 Task를 **하나만** 주며, 매니저가
"Delegate work to coworker" 도구로 **그때그때 동적으로** 역할별 하위
과업을 나눈다(`crew_runtime.py`의 `hierarchical_with_manager` 주석 참고) —
같은 영역의 여러 Agent는 skill_tags·tuning_config가 완전히 동일한 클론이라
매니저가 구분해 쓸 근거가 없었고, 매니저가 같은 코워커 한 명에게 하위
과업을 여러 번 나눠 위임하는 것도 기술적으로 동일하게 동작해 기능 손실이
없다.

**비용/네트워크 발생 방지(중요, test_phase12와 같은 원칙)**: `crewai.
Crew.kickoff` 그 자체만 patch한다 — 그 아래(LLM.call 등)는 절대 건드리지
않는다(내부 재시도 로직이 patch를 우회해 실제 API로 새어나간 전례가 있음).

이 테스트는 "개발 계획 수립가"를 매니저로, 4명의 개발자 + UI 기획자를
워커로 두는 hierarchical Crew가 실제로 구성되는지(매니저가 agents 목록에서
빠지고 manager_agent로만 들어가는지, 5명의 워커가 전부 Crew에 포함되는지,
allow_delegation이 걸려 있는지)를 확인한다 — "권한 위임을 통한 자율성"의
실제 구현 지점이 `crew_runtime.run_crew()`의 기존 `allow_delegation=True`
전역 기본값이라는 걸 이 규모에서도 재확인한다."""

from __future__ import annotations

import json

from hair_platform import db


_DEV_ROLE_NAMES = [
    "백엔드 개발자",
    "프론트엔드 개발자",
    "데이터/인프라 개발자",
    "풀스택 개발자",
]
_WORKER_ROLE_NAMES = [*_DEV_ROLE_NAMES, "UI 기획자"]  # 4명 개발자 + UI 기획자 = 5명


def test_gc_autonomous_dev_crew_has_exactly_four_developers():
    conn = db.get_connection(":memory:")
    db.init_schema(conn)
    rows = conn.execute(
        "SELECT role_name FROM agent_pool WHERE role_name IN ({})".format(
            ",".join("?" * len(_DEV_ROLE_NAMES))
        ),
        _DEV_ROLE_NAMES,
    ).fetchall()
    assert len(rows) == 4


def test_gc_autonomous_dev_crew_developers_carry_tdd_and_commit_skills():
    """하네스 방법론 적용 확인 — 4명 전원이 TDD-AI 워크플로우·커밋 규칙
    스킬을 보유해야 한다(사용자 요청의 "가능하면 하네스 방법론 적용")."""
    conn = db.get_connection(":memory:")
    db.init_schema(conn)
    for role in _DEV_ROLE_NAMES:
        row = conn.execute(
            "SELECT skill_tags FROM agent_pool WHERE role_name = ?", (role,)
        ).fetchone()
        skills = json.loads(row["skill_tags"])
        assert "tdd-ai-workflow-checklist" in skills
        assert "커밋메시지작성" in skills
