"""초기화(hair reset-data) 대상 빠짐 막기(2026-11-30, --help 현행화 중 발견).

새 표를 만들고 초기화 목록에 넣지 않으면 사용자·실행이 지워진 뒤에도 그 행이 남았다(인박스 숨김·메일 알림 설정·도구 실행 요청 등).
모든 표는 "지움"(_FACTORY_RESET_WIPE_TABLES)이나 아래 "남김" 중 하나여야 한다 — 새 표는 여기서 둘 중 하나로 정해야 테스트가 통과한다.
"""

from __future__ import annotations

import sqlite3

from hair_platform import data_admin, db

# 남김 — 재기동 때 다시 채워지는 레퍼런스(Agent·도구·스킬·파이프라인)와 그 설정 이력, 조직 설정, 보호 팀(행 단위로 거름)
KEEP = {
    "agent_pool", "agent_changes", "agent_test_cases", "pipeline_examples", "skill_pool", "skill_changes", "tool_pool",
    "pipeline_templates", "pipeline_stages", "pipeline_stage_agents",
    "knowledge_retention", "knowledge_retention_note",  # 지식 티어별 보존기한 정책(KNW-06, 2026-12-17) — 조직 설정
    # 결정권 매트릭스·금지선·도구 출처·벤더 계약(운영 표준 Stage D, 2026-12-17) — 조직 설정
    "red_lines", "tool_provenance", "vendor_contracts", "org_checks",
    "automated_decision_templates",  # '자동화된 결정' 표시(PPL-05) — 파이프라인 설정과 함께 남긴다
    "value_hypotheses",  # 파이프라인의 가치 가설 카드(VAL-01·03, 2026-12-17) — 파이프라인 설정과 함께 남긴다
    "org_policy", "evaluation_config", "ai_budget_config", "platform_llm_config", "auxiliary_llm_config", "fallback_llm_config",
    "rag_search_config", "process_value_settings", "resource_settings", "job_levels",
    "teams", "team_members",  # protect_on_reset인 팀만 남기고 나머지는 지운다(행 단위)
    "schema_migrations", "worker_heartbeats",
}


def test_every_table_is_either_wiped_or_deliberately_kept():
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    db.init_schema(conn)
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")}
    wipe = set(data_admin._FACTORY_RESET_WIPE_TABLES)
    assert not (wipe & KEEP), wipe & KEEP
    undecided = tables - wipe - KEEP
    assert not undecided, f"초기화 때 지울지 남길지 정하지 않은 표: {sorted(undecided)}"
    assert not (wipe - tables), wipe - tables  # 없는 표 이름 오타


def test_reset_clears_per_user_rows(client_and_conn):
    _, conn = client_and_conn
    uid = conn.execute("SELECT id FROM users LIMIT 1").fetchone()[0]
    conn.execute("INSERT INTO inbox_dismissals (user_id, item_key) VALUES (?, 'x')", (uid,))
    conn.execute("INSERT INTO user_notify_prefs (user_id, mode) VALUES (?, 'daily')", (uid,))
    conn.commit()
    data_admin.reset_to_factory_state(conn)
    assert conn.execute("SELECT COUNT(*) FROM inbox_dismissals").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM user_notify_prefs").fetchone()[0] == 0
