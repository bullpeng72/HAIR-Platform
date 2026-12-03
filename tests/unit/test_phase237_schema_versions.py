"""DB 스키마 버전(2026-12-02, SW 아키텍처·QC 점검 #5 1단계). 지금 `init_schema`가 버전 1(기준선)이고, 새 스키마 변경은
`schema_versions.MIGRATIONS`에 번호를 붙여 더한다 — 안 된 단계만 순서대로 한 번, 더 새 DB는 열지 않는다."""

from __future__ import annotations

import pytest

from hair_platform import db, schema_versions


@pytest.fixture
def conn(tmp_path):
    c = db.get_connection(str(tmp_path / "v.db"))
    yield c
    c.close()


def test_new_db_reaches_the_latest_version(conn):
    db.init_schema(conn)
    assert schema_versions.current_version(conn) == schema_versions.latest_version() >= 1
    names = {r[0] for r in conn.execute("SELECT name FROM schema_migrations")}
    assert "v0001-baseline-2026-12-02" in names


def test_registry_numbers_are_unique_and_start_at_one():
    versions = [v for v, _n, _f in schema_versions.MIGRATIONS]
    assert versions == list(range(1, len(versions) + 1))
    assert len({n for _v, n, _f in schema_versions.MIGRATIONS}) == len(versions)


def test_pending_steps_run_once_in_order(conn, monkeypatch):
    db.init_schema(conn)
    ran = []
    nxt = schema_versions.MIGRATIONS[-1][0] + 1  # 실제 등록된 마지막 단계 다음 번호(2026-12-02부터 2가 실제 단계)

    def step2(c):
        ran.append(nxt)
        c.execute("CREATE TABLE v2_table (x INTEGER)")

    def step3(c):
        ran.append(nxt + 1)
        c.execute("INSERT INTO v2_table VALUES (1)")

    monkeypatch.setattr(schema_versions, "MIGRATIONS", [*schema_versions.MIGRATIONS, (nxt, "add-next", step2), (nxt + 1, "fill-next", step3)])
    assert schema_versions.apply_pending(conn) == [nxt, nxt + 1]
    assert schema_versions.apply_pending(conn) == []  # 다시 돌려도 아무것도 안 한다
    assert ran == [nxt, nxt + 1] and schema_versions.current_version(conn) == nxt + 1


def test_failed_step_is_rolled_back_and_not_counted(conn, monkeypatch):
    db.init_schema(conn)

    def bad(c):
        c.execute("CREATE TABLE half_done (x INTEGER)")
        raise RuntimeError("도중 실패")

    monkeypatch.setattr(schema_versions, "MIGRATIONS", [*schema_versions.MIGRATIONS, (schema_versions.MIGRATIONS[-1][0] + 1, "bad", bad)])
    with pytest.raises(RuntimeError):
        schema_versions.apply_pending(conn)
    assert schema_versions.current_version(conn) == schema_versions.MIGRATIONS[-1][0] - 1  # 실패한 단계는 올리지 않는다
    assert conn.execute("SELECT name FROM sqlite_master WHERE name = 'half_done'").fetchone() is None


def test_newer_db_is_refused_before_anything_changes(conn):
    db.init_schema(conn)
    conn.execute(f"PRAGMA user_version = {schema_versions.latest_version() + 5}")
    tables_before = conn.execute("SELECT COUNT(*) FROM sqlite_master").fetchone()[0]
    with pytest.raises(schema_versions.SchemaTooNew, match="옛 버전으로 열면"):
        db.init_schema(conn)
    assert conn.execute("SELECT COUNT(*) FROM sqlite_master").fetchone()[0] == tables_before


def test_system_status_shows_the_schema_version(client_and_conn):
    from hair_platform import system_status

    _, conn = client_and_conn
    item = next(i for s in system_status.summary(conn)["sections"] for i in s["items"] if i["key"] == "db")
    assert f"스키마 버전 {schema_versions.latest_version()}" in item["detail"]


def test_legacy_ensure_layer_does_not_grow():
    """예전 방식(있으면 건너뛰는 컬럼 확인, `db_migrations._migrate_schema`)은 늘리지 않는다 — 새 스키마 변경은
    `schema_versions.MIGRATIONS`에 번호를 붙여 더한다. 예전 단계를 옮기면 이 상한을 낮춘다(줄어들기만)."""
    import pathlib

    src = (pathlib.Path(db.__file__).parent / "db_migrations.py").read_text()
    # 2026-12-02(#5 2단계): 핵심 표 23개에 나중에 더한 열 96개를 표 정의(`db.SCHEMA`)로 접어 69 → 4.
    assert src.count("_ensure_column(conn") <= 4


def test_v3_drops_crewai_only_tuning_keys(conn):
    """버전 3(2026-12-02) — CrewAI 실행 루프 전용이던 설정은 저장값에서 지우고 나머지는 그대로 둔다."""
    import json

    db.init_schema(conn)
    agent = conn.execute("SELECT id FROM agent_pool LIMIT 1").fetchone()[0]
    conn.execute("UPDATE agent_pool SET tuning_config = ? WHERE id = ?",
                 (json.dumps({"max_rpm": 5, "max_reasoning_attempts": 2, "temperature": 0.3, "reasoning": True}), agent))
    conn.commit()
    schema_versions._v3_drop_dead_tuning_keys(conn)
    stored = json.loads(conn.execute("SELECT tuning_config FROM agent_pool WHERE id = ?", (agent,)).fetchone()[0])
    assert stored == {"temperature": 0.3, "reasoning": True}
    assert schema_versions.current_version(conn) >= 3
