"""DB 스키마 버전(2026-12-02, SW 아키텍처·QC 점검 #5 1단계 — 버전 관리 마이그레이션).

점검 결과: 스키마 변경이 "있으면 건너뛰는" 확인 100여 개(`db_migrations._migrate_schema` — 컬럼 확인 69·테이블 만들기
47·테이블 다시 만들기 3)와 이름 붙은 한 번짜리 데이터 마이그레이션 12개로만 돼 있었다. DB에 버전이 없어 (1) 어느
단계까지 적용됐는지 알 수 없고 (2) 순서가 코드 위치뿐이며 (3) 더 새 DB를 옛 프로그램이 열면(되돌려 설치) 아무 경고
없이 옛 코드가 새 스키마를 건드렸다.

한꺼번에 다시 짜지 않고 지금 동작을 그대로 둔 채 버전을 씌운다:
- **버전 1 = 기준선** — 지금의 `db.init_schema()`(멱등 확인 + 기준 자료 동기화, 기동마다 실행)가 그대로 1이다.
- **버전 2부터** — 이 목록(`MIGRATIONS`) 뒤에 번호를 붙여 더한다. 아직 안 된 단계만 순서대로, 단계마다 트랜잭션으로
  한 번 적용하고 `schema_migrations`에 남긴 뒤 DB 파일의 `PRAGMA user_version`에 번호를 찍는다. 실패하면 그 단계는
  되돌리고 버전도 올리지 않는다(다음 기동에 다시 시도).
- **되돌림 보호** — DB 버전이 이 프로그램이 아는 최신보다 크면 아무것도 바꾸지 않고 기동을 멈춘다(`SchemaTooNew`).

새 스키마 변경은 `_migrate_schema`에 더하지 말고 여기 번호를 붙여 더한다(PostgreSQL로 옮길 때도 이 목록이 기준이 된다).
"""

from __future__ import annotations

import contextlib
import sqlite3
from collections.abc import Callable, Iterator

BASELINE_VERSION = 1


def _baseline(conn: sqlite3.Connection) -> None:
    """버전 1 — `db.init_schema()`의 기존 단계(이미 실행됐다). 표시만 한다."""


# 실행 엔진 단일화(2026-12-02, 아키텍처 개선 #14 — CrewAI 제거) 뒤 저장된 안내 문구. 시드가 DB에 복사해 둔 도구·스킬 설명이
# "CrewAI Tool"·"CrewAI Agent 루프가 있는 경로에서만 동작"이라고 남아 있었다 — 지금은 모든 경로(대화·팀·파이프라인)가 같은
# 직접 호출 엔진이라 틀린 안내다. admin이 직접 고친 설명은 바뀐 부분이 없으면 건드리지 않는다(문구 단위 치환).
_ENGINE_TEXT_FIXES: list[tuple[str, str]] = [
    (" CrewAI Agent 루프가 있는 경로(Crew 실행/AI 에이전트 생성)에서만 쓸 수 있다 — 협업 워크스페이스의 단일 실행 경로에서는 "
     "정적 주입만 가능해 이 도구를 못 쓴다.", ""),
    (" CrewAI Agent 루프가 있는 실행 경로(Team 멘션·파이프라인)에서만 동작한다.", ""),
    (" CrewAI Agent 루프가 있는 실행 경로에서만 동작한다.", ""),
    (" 'Parallel Search'와 달리 순수 HTTP 호출이라 대화창(정적 주입)·Crew 실행 양쪽에서 동일하게 동작한다(사용자 요청, "
     "2026-10-26, '대화에서 외부 검색이 가능한 방법을 제안해줘').", " 순수 HTTP 호출이다."),
    ("네이티브 CrewAI Tool", "네이티브 도구"),
]


def _v2_engine_unification_texts(conn: sqlite3.Connection) -> None:
    """버전 2 — 저장된 도구·스킬 안내 문구의 CrewAI 표현을 고치고, Agent의 생성 방식 기록 `crewai`를 `tools`로."""
    for old, new in _ENGINE_TEXT_FIXES:
        conn.execute("UPDATE tool_pool SET description = REPLACE(description, ?, ?) WHERE instr(description, ?) > 0",
                     (old, new, old))
        conn.execute("UPDATE skill_pool SET description = REPLACE(description, ?, ?) WHERE instr(description, ?) > 0",
                     (old, new, old))
    conn.execute("UPDATE agent_pool SET framework = 'tools' WHERE framework = 'crewai'")


# (버전, 이름, 적용 함수). 번호는 1부터 빠짐없이 늘어난다 — 지운 단계의 번호를 다시 쓰지 않는다.
MIGRATIONS: list[tuple[int, str, Callable[[sqlite3.Connection], None]]] = [
    (BASELINE_VERSION, "baseline-2026-12-02", _baseline),
    (2, "engine-unification-texts-2026-12-02", _v2_engine_unification_texts),
]


class SchemaTooNew(RuntimeError):
    """DB가 이 프로그램보다 새 버전 — 옛 프로그램으로 새 DB를 열었다."""


def latest_version() -> int:
    return MIGRATIONS[-1][0]


def current_version(conn: sqlite3.Connection) -> int:
    return int(conn.execute("PRAGMA user_version").fetchone()[0])


def check_not_newer(conn: sqlite3.Connection) -> None:
    """DB가 더 새 버전이면 멈춘다 — 아무것도 바꾸기 전에 부른다."""
    current, latest = current_version(conn), latest_version()
    if current > latest:
        raise SchemaTooNew(
            f"이 DB는 스키마 버전 {current}인데, 지금 설치된 HAIR-Platform은 버전 {latest}까지만 압니다. "
            "더 새 버전으로 쓰던 DB를 옛 버전으로 열면 데이터가 상할 수 있어 시작하지 않았습니다. "
            "HAIR-Platform을 다시 최신으로 설치하거나, 이 버전에서 만든 백업으로 복원하세요."
        )


@contextlib.contextmanager
def _plain_transaction(conn: sqlite3.Connection) -> Iterator[sqlite3.Connection]:
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield conn
    except BaseException:
        if conn.in_transaction:
            conn.rollback()
        raise
    if conn.in_transaction:
        conn.commit()


def apply_pending(conn: sqlite3.Connection, transaction=None) -> list[int]:
    """아직 안 된 단계를 순서대로 적용하고 적용한 번호를 돌려준다. 기준선(`init_schema`) 뒤에 부른다.
    `transaction`은 `db.transaction`(안에서 부른 commit()을 묶음 끝까지 미룬다)을 `db`가 넘긴다 — 이 모듈은 다른 플랫폼
    모듈을 부르지 않는다(`db` ↔ 이 모듈 순환 방지, `test_phase235_layering`)."""
    transaction = transaction or _plain_transaction
    check_not_newer(conn)
    conn.execute(
        "CREATE TABLE IF NOT EXISTS schema_migrations ("
        "name TEXT PRIMARY KEY, applied_at TEXT NOT NULL DEFAULT (datetime('now')))"
    )
    applied: list[int] = []
    current = current_version(conn)
    for version, name, fn in MIGRATIONS:
        if version <= current:
            continue
        with transaction(conn):
            fn(conn)
            conn.execute("INSERT OR IGNORE INTO schema_migrations (name) VALUES (?)", (f"v{version:04d}-{name}",))
        # user_version은 트랜잭션 밖에서도 즉시 파일에 기록된다 — 단계가 확정된 뒤에만 올린다.
        conn.execute(f"PRAGMA user_version = {int(version)}")
        applied.append(version)
        current = version
    return applied
