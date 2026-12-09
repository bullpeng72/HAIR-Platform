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


# CrewAI 실행 루프 전용이던 Agent 동작 설정(2026-12-02, #14 후속) — 실행 엔진이 하나가 된 뒤 아무 데서도 읽지 않았는데
# 설정 화면·AI 추천이 계속 보여 주고 저장했다. 저장된 값에서 지운다(나머지 설정은 그대로).
_DEAD_TUNING_KEYS = ("max_rpm", "max_retry_limit", "max_reasoning_attempts", "allow_code_execution", "respect_context_window")


def _v3_drop_dead_tuning_keys(conn: sqlite3.Connection) -> None:
    """버전 3 — `agent_pool.tuning_config`에서 쓰이지 않는 CrewAI 전용 설정 키를 지운다."""
    import json

    for row in conn.execute("SELECT id, tuning_config FROM agent_pool WHERE tuning_config IS NOT NULL").fetchall():
        try:
            tuning = json.loads(row[1] or "{}")
        except ValueError:
            continue
        if not isinstance(tuning, dict) or not any(k in tuning for k in _DEAD_TUNING_KEYS):
            continue
        cleaned = {k: v for k, v in tuning.items() if k not in _DEAD_TUNING_KEYS}
        conn.execute("UPDATE agent_pool SET tuning_config = ? WHERE id = ?", (json.dumps(cleaned, ensure_ascii=False), row[0]))


def _v4_user_sessions(conn: sqlite3.Connection) -> None:
    """버전 4 — 서버 쪽 로그인 세션 표(2026-12-02, #11 — `user_sessions`). 마이그레이션은 그때의 모양을 그대로 적는다
    (기반 모듈이라 플랫폼 모듈을 import하지 않는다 — `test_phase235_layering`)."""
    conn.execute(
        "CREATE TABLE IF NOT EXISTS user_sessions (id TEXT PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id), "
        "created_at REAL NOT NULL, last_seen_at REAL NOT NULL, revoked_at REAL, revoked_reason TEXT, ip TEXT, user_agent TEXT)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_user_sessions_user ON user_sessions(user_id, revoked_at)")


def _v5_pipeline_run_return_note(conn: sqlite3.Connection) -> None:
    """버전 5 — 앞 단계로 되돌려 다시 진행(2026-12-06, `pipeline_runtime.restart_from_stage`). 되돌아간 단계가 다음에
    돌 때 받을 사람의 지시(사유·되돌리기 직전 결과)를 둔다 — 그 단계가 시작하면 비운다."""
    cols = {r[1] for r in conn.execute("PRAGMA table_info(pipeline_runs)")}
    if "return_note" not in cols:
        conn.execute("ALTER TABLE pipeline_runs ADD COLUMN return_note TEXT")


def _v6_evaluation_scoring_version(conn: sqlite3.Connection) -> None:
    """버전 6 — 평가 채점 규칙 버전·평가 프로필(2026-12-07, Agent-Evaluator 1.2). 채점 규칙이 바뀐 평가끼리 점수를
    섞어 평균내지 않도록 남긴다(`agent_evaluation.aggregate_agent_score`). 예전 행은 NULL(1.1 이전 규칙)."""
    cols = {r[1] for r in conn.execute("PRAGMA table_info(agent_evaluations)")}
    for column in ("scoring_version", "profile"):
        if column not in cols:
            conn.execute(f"ALTER TABLE agent_evaluations ADD COLUMN {column} TEXT")


def _v7_ai_assignment_approval(conn: sqlite3.Connection) -> None:
    """버전 7 — AI 배정 결재 정책(2026-12-07, UX 개선 P0-3). 비어 있으면 지금처럼 결재를 받는다(`org_policy`)."""
    cols = {r[1] for r in conn.execute("PRAGMA table_info(org_policy)")}
    if cols and "ai_assignment_approval" not in cols:
        conn.execute("ALTER TABLE org_policy ADD COLUMN ai_assignment_approval TEXT")


def _v8_ui_screen_views(conn: sqlite3.Connection) -> None:
    """버전 8 — 화면 사용 합계(2026-12-07, UX 개선 P2-13 `ux_metrics`). 날·화면·역할별 횟수만(사람별 기록 없음)."""
    # 기반 모듈은 플랫폼 모듈을 부르지 않는다(계층 규칙) — `ux_metrics.ensure_schema`와 같은 정의를 여기 적는다.
    conn.execute(
        "CREATE TABLE IF NOT EXISTS ui_screen_views ("
        " day TEXT NOT NULL, screen TEXT NOT NULL, role TEXT NOT NULL, views INTEGER NOT NULL DEFAULT 0,"
        " PRIMARY KEY (day, screen, role))"
    )


def _v9_deck_options(conn: sqlite3.Connection) -> None:
    """버전 9 — 발표자료 생성 옵션(2026-12-08, `presentation_deck`). 할 일마다 고른 옵션과 회사 기본값(JSON)."""
    task_cols = {r[1] for r in conn.execute("PRAGMA table_info(tasks)")}
    if task_cols and "deck_options" not in task_cols:
        conn.execute("ALTER TABLE tasks ADD COLUMN deck_options TEXT")
    policy_cols = {r[1] for r in conn.execute("PRAGMA table_info(org_policy)")}
    if policy_cols and "deck_defaults" not in policy_cols:
        conn.execute("ALTER TABLE org_policy ADD COLUMN deck_defaults TEXT")


def _v10_evaluation_record(conn: sqlite3.Connection) -> None:
    """버전 10 — 판정 근거(2026-12-09, Agent-Evaluator 1.5 `findings.evaluation_record`). 채점에 쓴 요청·실패 사유·측정 안 한
    Gate와 사유·실제 채점 모델·응답 시간 기준을 JSON으로 남긴다 — 예전엔 "왜 이 점수인가"를 사후에 알 수 없었다."""
    cols = {r[1] for r in conn.execute("PRAGMA table_info(agent_evaluations)")}
    if cols and "record" not in cols:
        conn.execute("ALTER TABLE agent_evaluations ADD COLUMN record TEXT")


def _v11_task_acceptance_criteria(conn: sqlite3.Connection) -> None:
    """버전 11 — 할 일의 받아들일 조건(2026-12-09, 평가 개선 H5). 한 줄에 하나 — 결과물 평가가 이 조건을 다뤘는지 본다
    (Agent-Evaluator 1.5 `criteria.check_criteria`)."""
    cols = {r[1] for r in conn.execute("PRAGMA table_info(tasks)")}
    if cols and "acceptance_criteria" not in cols:
        conn.execute("ALTER TABLE tasks ADD COLUMN acceptance_criteria TEXT")


# (버전, 이름, 적용 함수). 번호는 1부터 빠짐없이 늘어난다 — 지운 단계의 번호를 다시 쓰지 않는다.
MIGRATIONS: list[tuple[int, str, Callable[[sqlite3.Connection], None]]] = [
    (BASELINE_VERSION, "baseline-2026-12-02", _baseline),
    (2, "engine-unification-texts-2026-12-02", _v2_engine_unification_texts),
    (3, "drop-dead-tuning-keys-2026-12-02", _v3_drop_dead_tuning_keys),
    (4, "user-sessions-2026-12-02", _v4_user_sessions),
    (5, "pipeline-run-return-note-2026-12-06", _v5_pipeline_run_return_note),
    (6, "evaluation-scoring-version-2026-12-07", _v6_evaluation_scoring_version),
    (7, "ai-assignment-approval-2026-12-07", _v7_ai_assignment_approval),
    (8, "ui-screen-views-2026-12-07", _v8_ui_screen_views),
    (9, "deck-options-2026-12-08", _v9_deck_options),
    (10, "evaluation-record-2026-12-09", _v10_evaluation_record),
    (11, "task-acceptance-criteria-2026-12-09", _v11_task_acceptance_criteria),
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
