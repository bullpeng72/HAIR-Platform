"""리소스 API 등록 — 도메인별 모듈로 나눴다(2026-12-02, SW 아키텍처·QC 점검 P1 #3).

예전엔 이 모듈의 `register()` 한 함수가 2,219줄·분기 323개였다(엔드포인트 109개가 모두 그 안의 중첩 함수). 이제
사람 인력(`routes_people`)·AI 에이전트(`routes_agents`)·도구·스킬(`routes_tools_skills`)·팀·파이프라인·크루
(`routes_teams_pipelines`)로 나눠 각 모듈의 `register()`가 자기 엔드포인트만 등록한다. 엔드포인트 본문·경로·권한은
옮기기 전 그대로이고, 같은 경로 접두사 안의 등록 순서도 그대로다(고정 경로가 매개변수 경로보다 먼저 —
`test_phase234_route_split`이 지킨다). 새 라우트는 해당 도메인 모듈에 둔다."""

from __future__ import annotations

import sqlite3

from fastapi import FastAPI

from hair_platform import (
    routes_org,
    routes_people,
    routes_agents,
    routes_agent_governance,
    routes_tools_skills,
    routes_teams_pipelines,
)


def register(app: FastAPI, conn: sqlite3.Connection) -> None:
    """리소스 API 등록 — 도메인별 모듈로 나눴다(2026-12-02, SW 아키텍처·QC 점검 P1 #3)."""
    routes_people.register(app, conn)
    routes_org.register(app, conn)
    routes_agents.register(app, conn)
    routes_agent_governance.register(app, conn)  # 책임자·사고 대응·긴급정지 등(2026-12-29, routes_agents에서 분리)
    routes_tools_skills.register(app, conn)
    routes_teams_pipelines.register(app, conn)
