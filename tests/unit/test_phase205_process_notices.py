"""프로세스 알림 — 비교 실행 판정·주간 요약·업무 안내서 바뀜(2026-11-29, 진행 점검 다음 개선 2)."""

from __future__ import annotations

from unittest.mock import patch

from hair_platform import inbox, process_notices
from hair_platform import pipeline_runtime as pr
from hair_platform import process_experiments as px


def _uid(conn, name):
    return conn.execute("SELECT id FROM users WHERE username = ?", (name,)).fetchone()[0]


def _template(conn, owner=None, name="알림 프로세스"):
    admin = _uid(conn, "admin1")
    conn.execute("INSERT OR IGNORE INTO agent_pool (role_name, skill_tags, status) VALUES ('알림작성가', '[]', 'active')")
    tid = pr.create_pipeline_template(conn, admin, name)
    sid = pr.add_stage(conn, admin, tid, "작성", "single", [("알림작성가", "")])
    pr.update_stage(conn, admin, sid, instructions="처음 지시문")
    if owner:
        conn.execute("UPDATE pipeline_templates SET owner_id = ? WHERE id = ?", (owner, tid))
    conn.commit()
    return tid, sid


def _run(conn, tid, actor, status="completed", days_ago=1):
    b = conn.execute("INSERT INTO briefs (submitted_by, raw_text) VALUES (?, '알림 요청')", (actor,)).lastrowid
    task = conn.execute("INSERT INTO tasks (brief_id, role_name) VALUES (?, '작성')", (b,)).lastrowid
    rid = conn.execute("INSERT INTO pipeline_runs (pipeline_template_id, task_id, actor_id, status, created_at, finished_at) "
                       "VALUES (?, ?, ?, ?, datetime('now', ?), datetime('now', ?))",
                       (tid, task, actor, status, f"-{days_ago} days", f"-{days_ago} days")).lastrowid
    conn.commit()
    return rid


def _types(conn, user, role="member"):
    return [i for i in inbox.get_inbox(conn, user, role) if i["type"] in ("experiment_ready", "process_weekly", "guide_changed")]


def test_experiment_verdict_reaches_owner_or_creator(client_and_conn):
    _, conn = client_and_conn
    admin, manager = _uid(conn, "admin1"), _uid(conn, "manager1")
    tid, sid = _template(conn, owner=manager)
    e = px.start(conn, admin, tid, sid, "instructions", "바꾼 지시문", 20)
    process_notices.clear_cache()
    assert [i["type"] for i in _types(conn, manager, "manager")] == []  # 아직 이르다
    real_get = px.get

    def judged(c, eid):
        out = real_get(c, eid)
        if out:
            out["verdict"] = {"state": "variant_better", "text": "변경안이 낫습니다 — 한 번에 완료 50% → 80%."}
        return out

    with patch("hair_platform.process_experiments.get", side_effect=judged):
        process_notices.clear_cache()
        items = _types(conn, manager, "manager")
        assert [(i["type"], i["experiment_id"], i["verdict_state"]) for i in items] == [("experiment_ready", e["id"], "variant_better")]
        assert _types(conn, admin, "admin") == []  # 책임자가 있으면 책임자에게만(시작한 사람이 아니라)
        conn.execute("UPDATE pipeline_templates SET owner_id = NULL WHERE id = ?", (tid,))
        conn.commit()
        process_notices.clear_cache()
        assert [i["type"] for i in _types(conn, admin, "admin")] == ["experiment_ready"]  # 책임자가 없으면 시작한 사람
        px.end(conn, admin, e["id"], adopt=False)
        assert _types(conn, admin, "admin") == []  # 끝나면 사라진다


def test_weekly_summary_once_per_week_for_owner(client_and_conn):
    client, conn = client_and_conn
    manager, member = _uid(conn, "manager1"), _uid(conn, "member1")
    tid, _ = _template(conn, owner=manager)
    _template(conn, owner=manager, name="조용한 프로세스")  # 최근 14일 실행 없음 — 요약에서 빠진다
    assert _types(conn, manager, "manager") == []
    _run(conn, tid, member, days_ago=2)
    _run(conn, tid, member, days_ago=9)
    _run(conn, tid, member, status="paused_for_approval", days_ago=1)
    items = [i for i in _types(conn, manager, "manager") if i["type"] == "process_weekly"]
    assert len(items) == 1 and [p["template_name"] for p in items[0]["processes"]] == ["알림 프로세스"]
    p = items[0]["processes"][0]
    assert (p["runs"], p["runs_prev"], p["waiting"]) == (2, 1, 1)
    assert _types(conn, member) == [] or all(i["type"] != "process_weekly" for i in _types(conn, member))  # 책임자만
    client.post("/login", json={"username": "manager1", "password": "managerpass"})
    assert client.post("/api/process-notices/ack", json={"kind": "weekly", "key": items[0]["week"]}).status_code == 200
    assert not [i for i in _types(conn, manager, "manager") if i["type"] == "process_weekly"]
    with patch("hair_platform.process_notices.week_key", return_value="2099-W01"):  # 다음 주에는 다시
        assert [i["type"] for i in _types(conn, manager, "manager") if i["type"] == "process_weekly"] == ["process_weekly"]
    assert client.post("/api/process-notices/ack", json={"kind": "other", "key": "x"}).status_code == 400


def test_guide_changed_reaches_participants_until_seen(client_and_conn):
    client, conn = client_and_conn
    admin, manager, member = _uid(conn, "admin1"), _uid(conn, "manager1"), _uid(conn, "member1")
    tid, sid = _template(conn, owner=manager)
    conn.execute("UPDATE process_changes SET created_at = datetime('now', '-5 days') WHERE template_id = ?", (tid,))  # 만든 때
    _run(conn, tid, member, days_ago=3)
    assert not [i for i in _types(conn, member) if i["type"] == "guide_changed"]  # 처음 실행하기 전의 설정은 "바뀜"이 아니다
    pr.update_stage(conn, admin, sid, instructions="바뀐 지시문 — 첫 줄에 결론")
    conn.commit()
    items = [i for i in _types(conn, member) if i["type"] == "guide_changed"]
    assert len(items) == 1 and items[0]["template_id"] == tid and items[0]["changes"]
    assert not [i for i in _types(conn, admin, "admin") if i["type"] == "guide_changed"]  # 바꾼 사람 본인
    assert not [i for i in _types(conn, manager, "manager") if i["type"] == "guide_changed"]  # 책임자
    client.post("/login", json={"username": "member1", "password": "memberpass"})
    assert client.get(f"/api/pipeline-templates/{tid}/guide").status_code == 200  # 안내서를 열면 사라진다
    assert not [i for i in _types(conn, member) if i["type"] == "guide_changed"]
    conn.execute("UPDATE process_notice_acks SET acked_at = datetime('now', '-1 minute') WHERE user_id = ?", (member,))
    pr.update_stage(conn, admin, sid, max_retry=3)
    conn.commit()
    assert [i["type"] for i in _types(conn, member) if i["type"] == "guide_changed"] == ["guide_changed"]  # 또 바뀌면 다시
    assert client.post("/api/process-notices/ack", json={"kind": "guide", "key": str(tid)}).status_code == 200
    assert not [i for i in _types(conn, member) if i["type"] == "guide_changed"]


def test_guide_changed_reaches_human_stage_assignee_who_never_ran_it(client_and_conn):
    _, conn = client_and_conn
    admin, member = _uid(conn, "admin1"), _uid(conn, "member1")
    tid, _ = _template(conn)
    hs = pr.add_stage(conn, admin, tid, "현장 확인", "human", [])
    pr.update_stage(conn, admin, hs, instructions="현장 확인", human_assignee_user_id=member)
    conn.commit()
    items = [i for i in _types(conn, member) if i["type"] == "guide_changed"]
    assert len(items) == 1 and items[0]["change_count"] >= 1
