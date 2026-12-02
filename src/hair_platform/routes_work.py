"""업무 API 등록 — 도메인별 모듈로 나눴다(2026-12-02, SW 아키텍처·QC 점검 P1 #3).

예전엔 이 모듈의 `register()` 한 함수가 2,023줄·분기 332개였다. 이제 업무 요청·목표·찾기(`routes_planning`),
실행(`routes_execution` — AI·팀·크루·파이프라인 실행, 사람 작업, 실행 기록), 할 일 관리(`routes_tasks` — 내 업무·
인박스·상태·일정·시간·의존관계·참여자·결과물·배정)로 나눠 각 모듈의 `register()`가 자기 엔드포인트만 등록한다.
엔드포인트 본문·경로·권한은 옮기기 전 그대로이고, 같은 경로 접두사 안의 등록 순서도 그대로다
(`test_phase234_route_split`이 지킨다). 새 라우트는 해당 도메인 모듈에 둔다."""

from __future__ import annotations

import sqlite3

from fastapi import FastAPI

from hair_platform import (
    routes_execution,
    routes_planning,
    routes_tasks,
)


def register(app: FastAPI, conn: sqlite3.Connection) -> None:
    """업무 API 등록 — 도메인별 모듈로 나눴다(2026-12-02, SW 아키텍처·QC 점검 P1 #3)."""
    routes_execution.register(app, conn)
    routes_planning.register(app, conn)
    routes_tasks.register(app, conn)
