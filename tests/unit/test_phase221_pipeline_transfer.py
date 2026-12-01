"""파이프라인 내보내기·가져오기(2026-12-01, AI Native Phase M — 4번)."""

from __future__ import annotations

import json

from hair_platform import pipeline_transfer
from hair_platform import pipeline_runtime as pr


def _uid(conn, name):
    return conn.execute("SELECT id FROM users WHERE username = ?", (name,)).fetchone()[0]


def _make(conn):
    admin = _uid(conn, "admin1")
    role = conn.execute("SELECT role_name FROM agent_pool WHERE status = 'active' ORDER BY id LIMIT 1").fetchone()[0]
    tid = pr.create_pipeline_template(conn, admin, "계약 검토 절차", "계약서를 검토한다", "legal")
    s1 = pr.add_stage(conn, admin, tid, "초안 검토", "single", [(role, "조항을 본다")], instructions="위험 조항 표시")
    s2 = pr.add_stage(conn, admin, tid, "담당자 확인", "human", [])
    pr.update_stage(conn, admin, s2, human_assignee_user_id=admin, human_assignee_role="법무 담당", human_due_hours=24,
                    human_form="서명일 | 날짜 | 필수\n결론 | 선택 | 필수 | 승인,보류", on_fail_return_stage_id=s1)
    conn.execute("UPDATE pipeline_templates SET baseline_minutes = 90 WHERE id = ?", (tid,))
    conn.commit()
    return admin, tid, role


def test_round_trip_keeps_stages_forms_and_links(client_and_conn):
    _, conn = client_and_conn
    admin, tid, role = _make(conn)
    data = pipeline_transfer.export_template(conn, tid)
    assert data["format"] == "hair-pipeline" and len(data["stages"]) == 2
    human = data["stages"][1]
    assert "human_assignee_user_id" not in human and human["human_assignee_role"] == "법무 담당"  # 계정은 설치마다 다르다
    assert human["on_fail_return_stage_index"] == 0 and "서명일" in human["human_form"]
    r = pipeline_transfer.import_template(conn, admin, json.loads(json.dumps(data)))
    assert r["name"] == "계약 검토 절차 (가져옴)" and r["stages"] == 2 and r["missing_roles"] == []
    stages = conn.execute("SELECT * FROM pipeline_stages WHERE pipeline_template_id = ? ORDER BY seq_order", (r["template_id"],)).fetchall()
    assert [s["name"] for s in stages] == ["초안 검토", "담당자 확인"]
    assert stages[1]["on_fail_return_stage_id"] == stages[0]["id"]  # 새 번호로 이어졌다
    assert json.loads(stages[1]["human_form"])[1]["options"] == ["승인", "보류"]
    assert stages[1]["human_assignee_user_id"] is None and stages[1]["human_due_hours"] == 24
    assert conn.execute("SELECT role_name FROM pipeline_stage_agents WHERE stage_id = ?", (stages[0]["id"],)).fetchone()[0] == role
    assert conn.execute("SELECT baseline_minutes, domain FROM pipeline_templates WHERE id = ?", (r["template_id"],)).fetchone()[:] == (90, "legal")


def test_missing_roles_and_tools_are_reported(client_and_conn):
    _, conn = client_and_conn
    admin, tid, _ = _make(conn)
    data = pipeline_transfer.export_template(conn, tid)
    data["stages"][0]["agents"] = [{"role_name": "없는 역할 담당자", "instructions": ""}]
    data["stages"][0]["required_tools"] = ["없는 도구"]
    r = pipeline_transfer.import_template(conn, admin, data)
    assert r["missing_roles"] == ["없는 역할 담당자"] and r["dropped_tools"] == ["없는 도구"]


def test_bad_files_leave_nothing_half_made(client_and_conn):
    _, conn = client_and_conn
    admin, tid, _ = _make(conn)
    before = conn.execute("SELECT COUNT(*) FROM pipeline_templates").fetchone()[0]
    for bad in ({"format": "other"}, {"format": "hair-pipeline", "version": 99, "template": {"name": "x"}, "stages": [{}]},
                {"format": "hair-pipeline", "version": 1, "template": {"name": "x"}, "stages": []}):
        try:
            pipeline_transfer.import_template(conn, admin, bad)
            raise AssertionError("should fail")
        except ValueError as exc:
            assert str(exc).startswith("invalid_pipeline_file:")
    data = pipeline_transfer.export_template(conn, tid)
    data["stages"][1]["mode"] = "nonsense"  # 두 번째 단계에서 실패 — 첫 단계까지 만든 것을 지운다
    try:
        pipeline_transfer.import_template(conn, admin, data)
        raise AssertionError("should fail")
    except ValueError:
        pass
    assert conn.execute("SELECT COUNT(*) FROM pipeline_templates").fetchone()[0] == before


def test_api_permissions(client_and_conn):
    client, conn = client_and_conn
    _, tid, _ = _make(conn)
    client.post("/login", json={"username": "member1", "password": "memberpass"})
    assert client.get(f"/api/pipeline-templates/{tid}/export").status_code == 403
    assert client.post("/api/pipeline-templates/import", json={"format": "hair-pipeline"}).status_code == 403
    client.post("/logout")
    client.post("/login", json={"username": "manager1", "password": "managerpass"})
    r = client.get(f"/api/pipeline-templates/{tid}/export")
    assert r.status_code == 200 and "attachment" in r.headers["content-disposition"]
    r2 = client.post("/api/pipeline-templates/import", json=r.json())
    assert r2.status_code == 201 and r2.json()["stages"] == 2
    assert client.post("/api/pipeline-templates/import", json={"format": "x"}).status_code == 400
    assert client.get("/api/pipeline-templates/999999/export").status_code == 404
