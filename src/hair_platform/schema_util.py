"""스키마 도우미(2026-12-02, SW 아키텍처·QC 점검 #4 — 계층 정리). 컬럼이 있는지 보고 없으면 더하는 작은 함수들.

예전엔 `db_migrations`에 있어, 자기 테이블을 만드는 업무 모듈(`resource_lifecycle`·`resource_planning`)이 마이그레이션
모듈을 거꾸로 불러와야 했다(`db_migrations` ↔ 업무 모듈 순환). 표준 라이브러리만 쓰는 기반 모듈로 옮겨, 어느 모듈이든
순환 없이 쓴다."""

from __future__ import annotations

import sqlite3


def column_exists(conn: sqlite3.Connection, table: str, column: str) -> bool:
    rows = conn.execute(f"PRAGMA table_info({table})").fetchall()
    return any(row["name"] == column for row in rows)


def ensure_column(conn: sqlite3.Connection, table: str, column: str, coltype_with_default: str) -> None:
    if not column_exists(conn, table, column):
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {coltype_with_default}")
