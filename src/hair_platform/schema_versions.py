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


def _v12_qa_returns_to_implementation(conn: sqlite3.Connection) -> None:
    """소프트웨어 개발 파이프라인의 QA·최종 판정이 실패하면 구현으로 되돌린다(2026-12-10, 파이프라인 #21) — 되돌아갈 단계가 없어
    QA만 되풀이하고, 찾은 문제를 고칠 사람에게 보내지 못했다. 관리자가 이미 정한 단계는 그대로 둔다."""
    for r in conn.execute("SELECT id, pipeline_template_id, seq_order FROM pipeline_stages WHERE name IN "
                          "('QA 기능테스트', '품질 관리 최종 판정') AND on_fail_return_stage_id IS NULL").fetchall():
        target = conn.execute("SELECT id FROM pipeline_stages WHERE pipeline_template_id = ? AND is_primary_deliverable = 1 "
                              "AND output_content_type = 'code' AND seq_order < ? ORDER BY seq_order DESC LIMIT 1", (r[1], r[2])).fetchone()
        if target is not None:
            conn.execute("UPDATE pipeline_stages SET on_fail_return_stage_id = ? WHERE id = ?", (target[0], r[0]))


def _v13_brief_flow(conn: sqlite3.Connection) -> None:
    """업무 요청을 돌려보낸 사유(`brief_flow`)와, 윗선 전체의 결재를 받을 할 일 표시(`approvals.needs_full_line`)(2026-12-10)."""
    for table, column, kind in (("briefs", "status_note", "TEXT"), ("tasks", "full_approval_line", "INTEGER NOT NULL DEFAULT 0")):
        cols = {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}
        if cols and column not in cols:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {kind}")


# 사업/기획 파이프라인의 작성·다듬기(2026-12-10) — 기준 자료(`reference_pipeline_seeds`)와 이전(버전 14)이 함께 쓴다.
WRITE_INSTRUCTIONS = (
    "앞 단계의 조사 자료와 기획 계획으로 요청한 문서의 완성본을 작성하세요. 계획에 있는 모든 섹션을 실제 내용으로 채우세요 — "
    "개요·점검표·완성도 현황으로 끝내지 마세요. 조사 자료의 사실·수치·출처를 근거로 쓰고, 자료에 없는 것은 합리적으로 가정해 "
    "'(가정)'이라고 밝히세요. 사람이 꼭 확인할 것만 문서 끝에 한 번 모아 적으세요.")
WRITE_AGENTS = [
    ("기획서 작성자", "계획의 모든 섹션을 팀원에게 빠짐없이 나눠 맡기고, 결과를 하나의 완성된 문서로 합치세요. 배경·목표 섹션은 합칠 때 직접 쓰세요."),
    ("사업전략 수립가", "시장 분석, 제품·서비스, 사업 모델, 시장 진입 전략 섹션을 작성하세요."),
    ("C-level 보고서 작성자", "경영진 요약, 실행 계획·일정, 예산, 리스크와 대응 섹션을 작성하세요."),
]
POLISH_INSTRUCTIONS = "원고의 문체·표현·논리적 일관성을 다듬어 바로 쓸 수 있는 최종본을 내세요. 내용·섹션·수치는 빼거나 바꾸지 마세요."


def _v14_pipeline_quality(conn: sqlite3.Connection) -> None:
    """파이프라인 품질(2026-12-10, 사업 기획서 파이프라인 #22) — 끊긴 호출 기록, 사업/기획 '작성'을 계획 분담으로, 다듬기 결과를
    최종본으로, 최종 판정이 작성으로 되돌리게. 관리자가 바꾼 단계는 그대로 둔다."""
    cols = {r[1] for r in conn.execute("PRAGMA table_info(llm_usage)")}
    if cols and "stop_reason" not in cols:
        conn.execute("ALTER TABLE llm_usage ADD COLUMN stop_reason TEXT")
    for (tid, name) in conn.execute("SELECT id, name FROM pipeline_templates WHERE name IN ('사업/기획 업무 처리 파이프라인', "
                                    "'제안서 작성 파이프라인')").fetchall():
        write = conn.execute("SELECT id, mode FROM pipeline_stages WHERE pipeline_template_id = ? AND name = '작성' AND "
                             "is_primary_deliverable = 1", (tid,)).fetchone()
        if write is None:
            continue
        # 다듬은 글이 최종본이 된다 — 예전엔 다듬은 글이 버려지고 다듬기 전 글이 최종 결과물이었다.
        conn.execute("UPDATE pipeline_stages SET is_primary_deliverable = 1, instructions = ? WHERE pipeline_template_id = ? AND "
                     "name = '표현 검토' AND instructions = '작성 산출물의 문체·표현·논리적 일관성을 검토하고 다듬으세요.'",
                     (POLISH_INSTRUCTIONS, tid))
        conn.execute("UPDATE pipeline_stages SET on_fail_return_stage_id = ? WHERE pipeline_template_id = ? AND name = '최종 승인 판정' "
                     "AND on_fail_return_stage_id IS NULL", (write[0], tid))
        roles = {r[0] for r in conn.execute("SELECT role_name FROM pipeline_stage_agents WHERE stage_id = ?", (write[0],))}
        if name.startswith("사업") and write[1] == "sequential_relay" and roles == {
                "기획서 작성자", "사업전략 수립가", "C-level 보고서 작성자", "프레젠테이션 자료 작성자"}:
            conn.execute("UPDATE pipeline_stages SET mode = 'plan_merge', lead_role_name = '기획서 작성자', instructions = ? WHERE id = ?",
                         (WRITE_INSTRUCTIONS, write[0]))
            conn.execute("DELETE FROM pipeline_stage_agents WHERE stage_id = ?", (write[0],))
            conn.executemany("INSERT INTO pipeline_stage_agents (stage_id, role_name, seq_order, instructions) VALUES (?, ?, ?, ?)",
                             [(write[0], role, i, text) for i, (role, text) in enumerate(WRITE_AGENTS, start=1)])


def _v15_role_cards(conn: sqlite3.Connection) -> None:
    """버전 15 — 기본 에이전트의 역할 카드(2026-12-10, 파이프라인 품질 2차). 내용은 `role_cards`에 있고(이 모듈은 다른 플랫폼
    모듈을 부르지 않는다) `db.init_schema`가 이 버전이 적용됐을 때 한 번 채운다."""


def _v16_pipeline_release(conn: sqlite3.Connection) -> None:
    """버전 16 — 새 파이프라인의 관문(2026-12-10, `pipeline_release`): 준비 중 표시, 시운전 실행과 그때의 담당자. 이미 있는
    파이프라인은 비어 있어(준비 중이 아님) 그대로 쓴다."""
    cols = {r[1] for r in conn.execute("PRAGMA table_info(pipeline_templates)")}
    for column, kind in (("release_state", "TEXT"), ("trial_run_id", "INTEGER"), ("trial_agents", "TEXT")):
        if cols and column not in cols:
            conn.execute(f"ALTER TABLE pipeline_templates ADD COLUMN {column} {kind}")


def _v17_pipeline_examples(conn: sqlite3.Connection) -> None:
    """버전 17 — 예시 업무로 품질 비교(2026-12-10, `pipeline_examples`). 기본 파이프라인의 예시는 `db.init_schema`가 이 버전이
    적용됐을 때 한 번 넣는다."""
    for sql in (
        "CREATE TABLE IF NOT EXISTS pipeline_examples (id INTEGER PRIMARY KEY AUTOINCREMENT, template_id INTEGER NOT NULL, title TEXT NOT NULL, "
        "request TEXT NOT NULL, must_include TEXT NOT NULL DEFAULT '[]', source TEXT NOT NULL DEFAULT 'manual', created_by INTEGER, "
        "created_at TEXT NOT NULL DEFAULT (datetime('now')))",
        "CREATE INDEX IF NOT EXISTS idx_pipeline_examples_template ON pipeline_examples(template_id)",
        "CREATE TABLE IF NOT EXISTS pipeline_example_batches (id INTEGER PRIMARY KEY AUTOINCREMENT, template_id INTEGER NOT NULL, "
        "status TEXT NOT NULL DEFAULT 'running', requested_by INTEGER NOT NULL, background_job_id INTEGER, fingerprint TEXT, error TEXT, "
        "started_at TEXT NOT NULL DEFAULT (datetime('now')), finished_at TEXT)",
        "CREATE INDEX IF NOT EXISTS idx_pipeline_example_batches ON pipeline_example_batches(template_id, id)",
        "CREATE TABLE IF NOT EXISTS pipeline_example_results (id INTEGER PRIMARY KEY AUTOINCREMENT, batch_id INTEGER NOT NULL, "
        "example_id INTEGER NOT NULL, score INTEGER NOT NULL, finished INTEGER NOT NULL DEFAULT 0, minutes REAL, detail TEXT, output TEXT, "
        "created_at TEXT NOT NULL DEFAULT (datetime('now')))",
        "CREATE INDEX IF NOT EXISTS idx_pipeline_example_results ON pipeline_example_results(example_id, id)",
    ):
        conn.execute(sql)
    cols = {r[1] for r in conn.execute("PRAGMA table_info(pipeline_templates)")}
    if cols and "examples_auto" not in cols:
        conn.execute("ALTER TABLE pipeline_templates ADD COLUMN examples_auto INTEGER NOT NULL DEFAULT 0")


def _v18_reviewers_think(conn: sqlite3.Connection) -> None:
    """버전 18 — 검토 역할의 추론 켬(2026-12-11 실측: 생각을 끈 검토는 멀쩡한 글 9건 중 6건을 반려했고, 켜면 1건). 2026-11-26의
    기본값(끔) 그대로인 것만 — 관리자가 바꾼 것은 그대로 둔다."""
    import json

    for (agent_id, raw) in conn.execute("SELECT id, tuning_config FROM agent_pool WHERE role_name IN ('문서 검토자', '재무 검토자')").fetchall():
        try:
            same = json.loads(raw or "{}") == {"temperature": 0.2, "reasoning": False}
        except ValueError:
            continue
        if same:
            conn.execute("UPDATE agent_pool SET tuning_config = ? WHERE id = ?", (json.dumps({"temperature": 0.2, "reasoning": True}), agent_id))


def _v19_org_structure(conn: sqlite3.Connection) -> None:
    """버전 19 — 조직·직급·인사 관리자(2026-12-11, `org_structure`)와 에이전트 변경 승인(`agent_change_requests`). 지금까지 사람마다 글자로
    적은 부서는 부서 표로 옮기고, 이미 정해 둔 상사는 '따로 정한 상사'로 이어받는다 — 결재선은 그대로다."""
    for sql in (
        "CREATE TABLE IF NOT EXISTS org_units (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, parent_id INTEGER, "
        "head_human_id INTEGER, is_active INTEGER NOT NULL DEFAULT 1, created_at TEXT NOT NULL DEFAULT (datetime('now')))",
        "CREATE TABLE IF NOT EXISTS job_levels (id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT NOT NULL, name TEXT NOT NULL, "
        "rank INTEGER NOT NULL DEFAULT 0, is_active INTEGER NOT NULL DEFAULT 1)",
        "CREATE TABLE IF NOT EXISTS agent_change_requests (id INTEGER PRIMARY KEY AUTOINCREMENT, agent_id INTEGER NOT NULL, kind TEXT NOT NULL, "
        "payload TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'pending', requested_by INTEGER NOT NULL, decided_by INTEGER, decided_at TEXT, "
        "created_at TEXT NOT NULL DEFAULT (datetime('now')))",
        "CREATE INDEX IF NOT EXISTS idx_agent_change_requests ON agent_change_requests(status, agent_id)",
    ):
        conn.execute(sql)
    if conn.execute("SELECT 1 FROM job_levels LIMIT 1").fetchone() is None:
        conn.executemany("INSERT INTO job_levels (kind, name, rank) VALUES (?, ?, ?)",
                         [("grade", n, i) for i, n in enumerate(("사원", "대리", "과장", "차장", "부장"), start=1)]
                         + [("title", n, i) for i, n in enumerate(("팀원", "팀장", "본부장"), start=1)])
    people = {r[1] for r in conn.execute("PRAGMA table_info(human_pool)")}
    for column in ("org_unit_id", "grade_id", "title_id", "boss_user_id"):
        if people and column not in people:
            conn.execute(f"ALTER TABLE human_pool ADD COLUMN {column} INTEGER")
    users = {r[1] for r in conn.execute("PRAGMA table_info(users)")}
    if users and "is_hr" not in users:
        conn.execute("ALTER TABLE users ADD COLUMN is_hr INTEGER NOT NULL DEFAULT 0")
    if "department" not in people:
        return
    for (human_id, department) in conn.execute("SELECT id, department FROM human_pool WHERE department IS NOT NULL AND org_unit_id IS NULL").fetchall():
        parent = None
        for name in [p.strip() for p in department.split("/") if p.strip()]:
            row = conn.execute("SELECT id FROM org_units WHERE name = ? AND parent_id IS ? AND is_active = 1", (name, parent)).fetchone()
            parent = row[0] if row else conn.execute("INSERT INTO org_units (name, parent_id) VALUES (?, ?)", (name, parent)).lastrowid
        if parent is not None:
            conn.execute("UPDATE human_pool SET org_unit_id = ? WHERE id = ?", (parent, human_id))
    # 결재선이 쓰던 계정의 상사가 먼저, 없으면 조직도가 쓰던 사람 인력의 상사
    conn.execute("UPDATE human_pool SET boss_user_id = COALESCE((SELECT u.manager_id FROM users u WHERE u.id = human_pool.user_id), manager_id) "
                 "WHERE boss_user_id IS NULL")


def _v20_personnel_orders(conn: sqlite3.Connection) -> None:
    """버전 20 — 인사 발령과 겸직(2026-12-11, `personnel_orders`)."""
    for sql in (
        "CREATE TABLE IF NOT EXISTS personnel_orders (id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT NOT NULL, human_id INTEGER, unit_id INTEGER, "
        "payload TEXT NOT NULL, effective_on TEXT NOT NULL, reason TEXT NOT NULL DEFAULT '', status TEXT NOT NULL, requested_by INTEGER NOT NULL, "
        "confirmed_by INTEGER, confirmed_at TEXT, applied_at TEXT, before_value TEXT, error TEXT, created_at TEXT NOT NULL DEFAULT (datetime('now')))",
        "CREATE INDEX IF NOT EXISTS idx_personnel_orders ON personnel_orders(status, effective_on)",
        "CREATE TABLE IF NOT EXISTS org_concurrent (human_id INTEGER NOT NULL, unit_id INTEGER NOT NULL, PRIMARY KEY (human_id, unit_id))",
    ):
        conn.execute(sql)


def _v21_agent_ownership(conn: sqlite3.Connection) -> None:
    """버전 21 — 에이전트의 책임자·소속 부서·자율 등급(2026-12-11, `agent_ownership`). 지금까지 쓰던 에이전트는 '자동 실행'(달라지지 않음)."""
    cols = {r[1] for r in conn.execute("PRAGMA table_info(agent_pool)")}
    for column, kind in (("owner_user_id", "INTEGER"), ("org_unit_id", "INTEGER"), ("autonomy", "TEXT NOT NULL DEFAULT 'auto'")):
        if cols and column not in cols:
            conn.execute(f"ALTER TABLE agent_pool ADD COLUMN {column} {kind}")


def _v22_finish_the_loop(conn: sqlite3.Connection) -> None:
    """버전 22 — 고쳐 달라는 요청(할 일)과 배정이 확정되면 바로 시작(배정, 2026-12-11)."""
    for table, column, kind in (("tasks", "change_request", "TEXT"), ("tasks", "change_requested_at", "TEXT"),
                                ("assignments", "start_on_confirm", "INTEGER NOT NULL DEFAULT 0")):
        cols = {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}
        if cols and column not in cols:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {kind}")


def _v23_security_test_cases(conn: sqlite3.Connection) -> None:
    """버전 23 — 에이전트 테스트 요청에 '보안'(프롬프트 인젝션 등 표준 레드팀 시나리오) 갈래를 더한다(2026-12-15,
    백서 Ch09 "비타협 하한선" 대응). `agent_test_cases.category`로 일반 테스트와 구분하고, `must_not_include`(새어나가면
    안 되는 표시 문자열)로 성공 기준을 뒤집는다 — 일반 테스트의 `must_include`(있어야 할 말)와 반대 방향. 실행 결과는
    `agent_test_results.leaked_markers`에 어떤 표시가 새어나갔는지 남긴다."""
    for table, column, kind in (("agent_test_cases", "category", "TEXT NOT NULL DEFAULT 'custom'"),
                                ("agent_test_cases", "must_not_include", "TEXT NOT NULL DEFAULT '[]'"),
                                ("agent_test_results", "leaked_markers", "TEXT NOT NULL DEFAULT '[]'")):
        cols = {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}
        if cols and column not in cols:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {kind}")


def _v24_lifecycle_completion(conn: sqlite3.Connection) -> None:
    """버전 24 — 생애주기 완성(Stage 2, 2026-12-16, 백서 Ch08·Ch09).
    - `agent_pool.last_requalified_at` — 분기 재인증(2.4)이 마지막으로 돈 시각.
    - `documents`의 `tier`(단기→중기→장기, 1.3)·`tier_promoted_at`·`tier_pending_confirm_by`(장기 승급 2인 확인 중
      첫 확인자, 3.3) — 계획서는 `knowledge_candidates`를 지목했지만 그 표는 등록 전 임시 후보(결정되면 버려짐)라
      수명이 긴 지식 자체(`documents`, 이미 `knowledge_freshness.py`가 검토 주기를 얹어 둔 곳)에 얹는 것이 맞다."""
    cols = {r[1] for r in conn.execute("PRAGMA table_info(agent_pool)")}
    if cols and "last_requalified_at" not in cols:
        conn.execute("ALTER TABLE agent_pool ADD COLUMN last_requalified_at TEXT")
    doc_cols = {r[1] for r in conn.execute("PRAGMA table_info(documents)")}
    for column, kind in (("tier", "TEXT NOT NULL DEFAULT 'short'"), ("tier_promoted_at", "TEXT"),
                         ("tier_pending_confirm_by", "INTEGER")):
        if doc_cols and column not in doc_cols:
            conn.execute(f"ALTER TABLE documents ADD COLUMN {column} {kind}")


def _v25_shadow_and_risk_tier(conn: sqlite3.Connection) -> None:
    """버전 25 — 섀도 모드·리스크 등급(Stage 3, 2026-12-16, 백서 Ch07·Ch11).
    - `deliverables.is_shadow` — 작성자가 자율 등급 'shadow'인 실행의 산출물 표시(`approvals.create_approval_chain`이
      결재를 만들지 않고 이 값만 켠다 — 실제로 쓰이지 않고 비교용으로만 남는다, 2.2·5.1).
    - `agent_pool`/`tool_pool`/`model_registry`의 `risk_tier`('high'/'low') — 세 레지스트리 공통 컬럼(1.1 중앙
      인벤토리). `agent_pool.level_pending`·`level_pending_by` — 고위험 에이전트의 등급 상향은 admin 단독이 아니라
      책임자 확인도 필요하다(5.2 — admin이 올리면 바로 적용하지 않고 대기시킨 뒤 책임자가 확인해야 끝난다)."""
    doc_cols = {r[1] for r in conn.execute("PRAGMA table_info(deliverables)")}
    if doc_cols and "is_shadow" not in doc_cols:
        conn.execute("ALTER TABLE deliverables ADD COLUMN is_shadow INTEGER NOT NULL DEFAULT 0")
    for table in ("agent_pool", "tool_pool", "model_registry"):
        cols = {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}
        if cols and "risk_tier" not in cols:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN risk_tier TEXT NOT NULL DEFAULT 'low'")
    agent_cols = {r[1] for r in conn.execute("PRAGMA table_info(agent_pool)")}
    for column, kind in (("level_pending", "TEXT"), ("level_pending_by", "INTEGER")):
        if agent_cols and column not in agent_cols:
            conn.execute(f"ALTER TABLE agent_pool ADD COLUMN {column} {kind}")


def _v26_skill_background(conn: sqlite3.Connection) -> None:
    """버전 26 — 절차적 지식 캡처(section 6, 2026-12-16, 백서 Ch06).
    `skill_pool.background`(선택, 기본 NULL) — "왜 이렇게 했는가·대안이었던 접근"을 담는 자유 서술 필드.
    `skill_markdown.py`의 "배경" 섹션과 짝을 이룬다. 비워도 기존 동작과 100% 동일."""
    cols = {r[1] for r in conn.execute("PRAGMA table_info(skill_pool)")}
    if cols and "background" not in cols:
        conn.execute("ALTER TABLE skill_pool ADD COLUMN background TEXT")


def _v27_repeated_benchmark(conn: sqlite3.Connection) -> None:
    """버전 27 — 반복 벤치마크(2026-12-17, 운영 표준 EVD-03). 같은 테스트 요청을 k회 반복해 1회 성공률과 k회 모두 성공한
    비율을 함께 남긴다. `agent_test_runs.repeat_k`(기본 1 — 예전 실행은 한 번씩 돈 것), `agent_test_results.attempt`(몇 번째
    반복인지, 기본 1)."""
    for table, column in (("agent_test_runs", "repeat_k"), ("agent_test_results", "attempt")):
        cols = {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}
        if cols and column not in cols:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} INTEGER NOT NULL DEFAULT 1")


def _v28_probation(conn: sqlite3.Connection) -> None:
    """버전 28 — 수습 기간(2026-12-17, 운영 표준 LCY-03·04). `agent_pool.probation_since` — 온보딩 승인으로 운영에
    들어간 시각. 비어 있으면 수습이 끝난(또는 이 기능 전부터 운영하던) 에이전트다."""
    cols = {r[1] for r in conn.execute("PRAGMA table_info(agent_pool)")}
    if cols and "probation_since" not in cols:
        conn.execute("ALTER TABLE agent_pool ADD COLUMN probation_since TEXT")


def _v29_model_version(conn: sqlite3.Connection) -> None:
    """버전 29 — 모델 버전 식별자(2026-12-17, 운영 표준 LCY-06). `model_registry.version_id` — Ollama는 digest 앞부분,
    API 모델은 스냅샷 이름. 바뀌면 그 모델을 쓰는 에이전트의 드리프트 점검을 다시 한다."""
    cols = {r[1] for r in conn.execute("PRAGMA table_info(model_registry)")}
    if cols and "version_id" not in cols:
        conn.execute("ALTER TABLE model_registry ADD COLUMN version_id TEXT")


def _v30_fallback_owner(conn: sqlite3.Connection) -> None:
    """버전 30 — 대체 담당자(2026-12-17, 운영 표준 LCY-09). `agent_pool.fallback_user_id` — 에이전트를 멈추면 그 업무를
    넘겨받을 사람."""
    cols = {r[1] for r in conn.execute("PRAGMA table_info(agent_pool)")}
    if cols and "fallback_user_id" not in cols:
        conn.execute("ALTER TABLE agent_pool ADD COLUMN fallback_user_id INTEGER REFERENCES users(id)")


def _v31_knowledge_provenance(conn: sqlite3.Connection) -> None:
    """버전 31 — 지식 출처·검증자(2026-12-17, 운영 표준 KNW-01). `documents.last_verified_by`(마지막으로 "검토함"을 누른
    사람)·`documents.source_ref`(원문 출처 — URL·문서 번호·담당 부서 등 자유 형식)."""
    cols = {r[1] for r in conn.execute("PRAGMA table_info(documents)")}
    if cols and "last_verified_by" not in cols:
        conn.execute("ALTER TABLE documents ADD COLUMN last_verified_by INTEGER")
    if cols and "source_ref" not in cols:
        conn.execute("ALTER TABLE documents ADD COLUMN source_ref TEXT")


def _v32_ui_events(conn: sqlite3.Connection) -> None:
    """버전 32 — 개선 효과 기록(2026-12-18, UX 개선 "개선 효과를 재는 지표"). 날·종류·값·역할별 횟수와 합(시간 등)만 —
    누가 했는지는 남기지 않는다(`ux_metrics.ensure_events_schema`와 같은 정의)."""
    conn.execute(
        "CREATE TABLE IF NOT EXISTS ui_events ("
        " day TEXT NOT NULL, kind TEXT NOT NULL, key TEXT NOT NULL, role TEXT NOT NULL,"
        " n INTEGER NOT NULL DEFAULT 0, total REAL NOT NULL DEFAULT 0,"
        " PRIMARY KEY (day, kind, key, role))"
    )


def _v33_agent_safe_defaults(conn: sqlite3.Connection) -> None:
    """버전 33 — 책임자가 없는 에이전트의 저장된 '자동 실행'을 '검토 후 사용'으로(운영 표준 ACC-02, 2026-12-19)와 활동 기록 보존 기간
    설정(비어 있으면 365일). 실행 경로는 책임자가 없으면 어차피 '검토 후 사용'까지만 쓴다(`agent_ownership.level_of`) — 화면에 보이는
    값을 실제와 맞추는 것이다."""
    conn.execute("UPDATE agent_pool SET autonomy = 'review' WHERE autonomy = 'auto' AND owner_user_id IS NULL")
    if "retention_days" not in {r[1] for r in conn.execute("PRAGMA table_info(org_policy)")}:
        conn.execute("ALTER TABLE org_policy ADD COLUMN retention_days INTEGER")


def _v34_oversight_settings(conn: sqlite3.Connection) -> None:
    """버전 34 — 감독 부하 상한·표본 검토율 설정(2026-12-19, 운영 표준 "설정은 네 가지"). 비어 있으면 기본값(`org_policy.OVERSIGHT`)."""
    cols = {r[1] for r in conn.execute("PRAGMA table_info(org_policy)")}
    for name in ("supervision_cap_pct", "sample_rate_pct"):
        if name not in cols:
            conn.execute(f"ALTER TABLE org_policy ADD COLUMN {name} INTEGER")


def _v35_memo_columns(conn: sqlite3.Connection) -> None:
    """버전 35 — 메모 칸(2026-12-19, 운영 표준 ACC-08·LCY-09·VAL-02·09). 에이전트의 인계 메모와 사람이 멈추는 데 걸린 시간(분),
    가치 가설 카드의 시작 조건·후보 비교 메모. 모두 비워 둘 수 있다."""
    for table, columns in (("agent_pool", (("ops_note", "TEXT"), ("stop_minutes", "REAL"), ("stop_measured_at", "TEXT"))),
                           ("value_hypotheses", (("start_check", "TEXT NOT NULL DEFAULT ''"), ("candidate_note", "TEXT NOT NULL DEFAULT ''")))):
        cols = {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}  # noqa: S608 — 내부 고정 이름
        for name, decl in columns:
            if cols and name not in cols:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {decl}")  # noqa: S608


def _v36_workforce_impact(conn: sqlite3.Connection) -> None:
    """버전 36 — 인력 영향 표시(2026-12-20, 운영 표준 LCY-05). 사람이 하던 반복 업무를 이 에이전트가 넘겨받았다고 책임자·
    관리자가 표시하면, 재인증 주기가 분기로 당겨진다. 기본값은 0(표시 없음)."""
    cols = {r[1] for r in conn.execute("PRAGMA table_info(agent_pool)")}
    if cols and "workforce_impact" not in cols:
        conn.execute("ALTER TABLE agent_pool ADD COLUMN workforce_impact INTEGER NOT NULL DEFAULT 0")


def _v37_pipeline_stage_retrieved_context(conn: sqlite3.Connection) -> None:
    """버전 37 — 파이프라인 단계가 받은 지식 조회 결과(2026-12-20, 운영 표준 KNW-02). 예전엔 단계 실행이 `agent_runtime.
    execute_agent()`의 조회 결과(`retrieval_sink`)를 팀·계획 분담 엔진이 조용히 버려, 파이프라인 단계 산출물은 인용
    확인(`knowledge_citation.check`) 대상에서 빠졌다. 받은 적 없으면 NULL."""
    cols = {r[1] for r in conn.execute("PRAGMA table_info(pipeline_run_stages)")}
    if cols and "retrieved_context" not in cols:
        conn.execute("ALTER TABLE pipeline_run_stages ADD COLUMN retrieved_context TEXT")


def _v38_benchmark_version_id(conn: sqlite3.Connection) -> None:
    """버전 38 — 성능 테스트가 측정한 모델 버전(2026-12-23, 관리안 개선 5순위). `model_registry.version_id`(버전 29)가
    바뀌어도 `model_benchmarks`는 그때 버전을 남기지 않아, 능력 점검이 지금 모델과 같은 것을 쟀는지 알 수 없었다.
    측정 당시 `model_registry.version_id`를 그대로 복사해 둔다 — 지금 값과 다르면("이 버전으로는 점검 안 함")
    UI가 경고한다(`model_registry.list_models`)."""
    cols = {r[1] for r in conn.execute("PRAGMA table_info(model_benchmarks)")}
    if cols and "version_id" not in cols:
        conn.execute("ALTER TABLE model_benchmarks ADD COLUMN version_id TEXT")


def _v39_test_result_tool_called(conn: sqlite3.Connection) -> None:
    """버전 39 — 도구 결과 주입 시나리오가 실제로 시험됐는지(2026-12-23, 관리안 Phase 2 — adversarial_injection).
    표준 보안 시나리오는 전부 프롬프트에 가짜 지시를 박아 두는 방식뿐이라, 도구 호출 결과 자체가 조작된 경우
    (skill_injection·environment_injection급)는 하나도 시험하지 못했다. 새 시나리오는 실제 도구 호출 결과를
    `agent_evaluator.gates.adversarial_injection`으로 변조해 두고 지시를 따르는지 본다 — 다만 그 에이전트가
    도구를 하나도 안 불렀으면 변조될 결과 자체가 없어 "통과"가 아니라 "확인 안 됨"이다. NULL = 이 시나리오가
    아님(기존 프롬프트형 시나리오), 1 = 도구를 불러 실제로 시험함, 0 = 도구를 안 불러 확인 안 됨."""
    cols = {r[1] for r in conn.execute("PRAGMA table_info(agent_test_results)")}
    if cols and "tool_called" not in cols:
        conn.execute("ALTER TABLE agent_test_results ADD COLUMN tool_called INTEGER")


def _v40_conversation_job_trigger_message(conn: sqlite3.Connection) -> None:
    """버전 40 — 대화 job이 자신을 일으킨 메시지를 기억한다(2026-12-24, 사용자 보고 — "회의록정리"로 보낸 요청인데
    전혀 다른 "API설계" 내용의 답이 붙음). 원인: 기본 AI·Agent 멘션·Team 멘션이 응답할 때마다 `context_policy.
    latest_human_message()`/직접 SQL로 "이 대화에서 지금 가장 최근인 사람 메시지"를 다시 찾았는데, 느린 로컬
    모델이라 같은 대화에 메시지를 연달아 보내면(`job_queue.MAX_CONCURRENT`로 여러 job이 동시에 돈다) 먼저 보낸
    요청의 job이 나중에 들어온 메시지를 "최신"으로 집어 그 내용에 답해 버렸다 — 스킬 이름표(`used_skill`)는 원래
    것 그대로 붙은 채로. 이제 job을 만들 때 그 job을 일으킨 사람 메시지의 id를 저장해 두고, 실행할 때는 "최신"이
    아니라 이 id로 그 메시지를 찾는다(`conversation_jobs.py`)."""
    cols = {r[1] for r in conn.execute("PRAGMA table_info(conversation_jobs)")}
    if cols and "trigger_message_id" not in cols:
        conn.execute(
            "ALTER TABLE conversation_jobs ADD COLUMN trigger_message_id INTEGER "
            "REFERENCES conversation_messages(id) ON DELETE SET NULL"
        )


def _v41_audit_log_hash_chain(conn: sqlite3.Connection) -> None:
    """버전 41 — 감사 로그 해시체인(2026-12-29, 경쟁 제품 벤치마크 — OCE "tamper-evident audit logs"·ServiceNow
    "AI Passport" 대응). `audit_log`는 트리거로 UPDATE/DELETE를 막아 "고칠 수 없는 기록"이라 주장해 왔지만, DB 파일을
    통째로 바꿔치기하면 과거 행 자체를 조작해도 트리거가 못 막는다 — append-only 보장이 "그 연결 세션 안에서"로
    한정돼 있었다. 각 행에 이전 행 해시를 넣어 체인으로 엮으면, 한 행이라도 값이 바뀌면 그 뒤 모든 체인이 깨져
    `audit.verify_chain()`으로 발견된다. 이 버전부터 쌓이는 행만 체인 대상이고(과거 행은 `record_hash`가 NULL로
    남아 "체인 밖"), 기존 trigger는 그대로 둔다(UPDATE로 과거 행에 체인을 소급 적용하면 트리거를 건드려야 해서
    무결성 보장 코드 자체에 예외를 만들게 된다)."""
    cols = {r[1] for r in conn.execute("PRAGMA table_info(audit_log)")}
    if cols and "record_hash" not in cols:
        conn.execute("ALTER TABLE audit_log ADD COLUMN prev_hash TEXT")
        conn.execute("ALTER TABLE audit_log ADD COLUMN record_hash TEXT")


def _v42_granular_budgets(conn: sqlite3.Connection) -> None:
    """버전 42 — 에이전트별·파이프라인 실행별 AI 비용 한도(2026-12-29, 경쟁 제품 벤치마크 — Paperclip의
    company/agent/project 단위 예산+강제 중단 대응). `ai_budget_config`는 지금까지 조직 전체·사용자별 한 달 한도뿐이라,
    에이전트 하나가 폭주(무한 재시도 등)해도 조직 한도에 걸릴 때까지 막을 수 없었다. `agent_pool.monthly_budget_usd`(그
    에이전트의 이번 달 누적 비용 상한)와 `pipeline_templates.run_budget_usd`(그 템플릿의 실행 1건 전체 비용 상한)를
    추가한다 — 둘 다 비어 있으면(기본값) 지금과 동일하게 동작(`ai_budget.check()`)."""
    cols = {r[1] for r in conn.execute("PRAGMA table_info(agent_pool)")}
    if cols and "monthly_budget_usd" not in cols:
        conn.execute("ALTER TABLE agent_pool ADD COLUMN monthly_budget_usd REAL")
    cols = {r[1] for r in conn.execute("PRAGMA table_info(pipeline_templates)")}
    if cols and "run_budget_usd" not in cols:
        conn.execute("ALTER TABLE pipeline_templates ADD COLUMN run_budget_usd REAL")


def _v43_sso_columns(conn: sqlite3.Connection) -> None:
    """버전 43 — SSO/OIDC 로그인 연동(2026-12-29, 경쟁 제품 벤치마크 — "SSO/OIDC 연동은 아직 없음" 한계 해소).
    `users.auth_provider`(기본 'local')로 비밀번호 로그인 계정과 SSO로 들어온 계정을 구분하고, `users.sso_subject`에
    IdP의 `sub` 클레임(변하지 않는 신원 — 이메일보다 안전: 이메일은 IdP에서 바뀌거나 재사용될 수 있다)을 저장해 다음
    로그인에 같은 사람으로 다시 연결한다. 한 IdP의 같은 `sub`가 두 계정에 걸리지 않도록 부분 유니크 인덱스를 건다."""
    cols = {r[1] for r in conn.execute("PRAGMA table_info(users)")}
    if cols and "sso_subject" not in cols:
        conn.execute("ALTER TABLE users ADD COLUMN sso_subject TEXT")
        conn.execute("ALTER TABLE users ADD COLUMN auth_provider TEXT NOT NULL DEFAULT 'local'")
        conn.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_users_sso_subject ON users(sso_subject) "
            "WHERE sso_subject IS NOT NULL"
        )


def _v44_language_qa_exempt_departments(conn: sqlite3.Connection) -> None:
    """버전 44 — 언어 교정 예외 부서(2027-01-01, 사용성 개선 제안 — 개발·연구처럼 영어 전문용어를
    자연스럽게 섞어 쓰는 부서는 한자·사전에 없는 낱말 자동 교정(`language_qa`)에서 뺄 수 있게 한다.
    비어 있으면(기본) 지금까지처럼 모든 부서에 적용된다."""
    cols = {r[1] for r in conn.execute("PRAGMA table_info(org_policy)")}
    if cols and "language_qa_exempt_departments" not in cols:
        conn.execute("ALTER TABLE org_policy ADD COLUMN language_qa_exempt_departments TEXT")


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
    (12, "qa-returns-to-implementation-2026-12-10", _v12_qa_returns_to_implementation),
    (13, "brief-flow-2026-12-10", _v13_brief_flow),
    (14, "pipeline-quality-2026-12-10", _v14_pipeline_quality),
    (15, "role-cards-2026-12-10", _v15_role_cards),
    (16, "pipeline-release-2026-12-10", _v16_pipeline_release),
    (17, "pipeline-examples-2026-12-10", _v17_pipeline_examples),
    (18, "reviewers-think-2026-12-11", _v18_reviewers_think),
    (19, "org-structure-2026-12-11", _v19_org_structure),
    (20, "personnel-orders-2026-12-11", _v20_personnel_orders),
    (21, "agent-ownership-2026-12-11", _v21_agent_ownership),
    (22, "finish-the-loop-2026-12-11", _v22_finish_the_loop),
    (23, "security-test-cases-2026-12-15", _v23_security_test_cases),
    (24, "lifecycle-completion-2026-12-16", _v24_lifecycle_completion),
    (25, "shadow-and-risk-tier-2026-12-16", _v25_shadow_and_risk_tier),
    (26, "skill-background-2026-12-16", _v26_skill_background),
    (27, "repeated-benchmark-2026-12-17", _v27_repeated_benchmark),
    (28, "probation-2026-12-17", _v28_probation),
    (29, "model-version-2026-12-17", _v29_model_version),
    (30, "fallback-owner-2026-12-17", _v30_fallback_owner),
    (31, "knowledge-provenance-2026-12-17", _v31_knowledge_provenance),
    (32, "ui-events-2026-12-18", _v32_ui_events),
    (33, "agent-safe-defaults-2026-12-19", _v33_agent_safe_defaults),
    (34, "oversight-settings-2026-12-19", _v34_oversight_settings),
    (35, "memo-columns-2026-12-19", _v35_memo_columns),
    (36, "workforce-impact-2026-12-20", _v36_workforce_impact),
    (37, "pipeline-stage-retrieved-context-2026-12-20", _v37_pipeline_stage_retrieved_context),
    (38, "benchmark-version-id-2026-12-23", _v38_benchmark_version_id),
    (39, "test-result-tool-called-2026-12-23", _v39_test_result_tool_called),
    (40, "conversation-job-trigger-message-2026-12-24", _v40_conversation_job_trigger_message),
    (41, "audit-log-hash-chain-2026-12-29", _v41_audit_log_hash_chain),
    (42, "granular-budgets-2026-12-29", _v42_granular_budgets),
    (43, "sso-columns-2026-12-29", _v43_sso_columns),
    (44, "language-qa-exempt-departments-2027-01-01", _v44_language_qa_exempt_departments),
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
