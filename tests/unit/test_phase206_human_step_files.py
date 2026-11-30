"""사람 작업 첨부 파일(2026-11-29, 진행 점검 다음 개선 3) — 올리기·형식·권한·다음 AI 단계로 넘기기·내려받기·지우기."""

from __future__ import annotations

from unittest.mock import patch

from hair_platform import human_steps
from hair_platform import pipeline_runtime as pr

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64


def _uid(conn, name):
    return conn.execute("SELECT id FROM users WHERE username = ?", (name,)).fetchone()[0]


def _crew(prompts):
    def run(conn, agent_ids, task_descriptions, actor_id, *a, **k):
        prompts.append("\n".join(task_descriptions))
        return {"final_output": "AI 결과", "agents": [{"agent_id": x, "role_name": "r", "output": "AI 결과"} for x in agent_ids],
                "gate_scores": {"A": {"score": 0.9, "passed": True}}, "tcr": 90.0, "delegations": []}
    return run


def _open(client, conn, prompts, use_graph=False):
    admin, member = _uid(conn, "admin1"), _uid(conn, "member1")
    conn.execute("INSERT OR IGNORE INTO agent_pool (role_name, skill_tags, status) VALUES ('첨부정리가', '[]', 'active')")
    tid = pr.create_pipeline_template(conn, admin, "서명 받고 정리")
    hs = pr.add_stage(conn, admin, tid, "서명 받기", "human", [])
    pr.update_stage(conn, admin, hs, instructions="계약서에 서명 받아 올리세요", human_assignee_user_id=member)
    pr.add_stage(conn, admin, tid, "정리", "single", [("첨부정리가", "")])
    b = conn.execute("INSERT INTO briefs (submitted_by, raw_text) VALUES (?, '계약 정리')", (admin,)).lastrowid
    task = conn.execute("INSERT INTO tasks (brief_id, role_name) VALUES (?, '정리')", (b,)).lastrowid
    conn.commit()
    with patch("hair_platform.crew_runtime.run_crew", side_effect=_crew(prompts)):
        client.post("/login", json={"username": "admin1", "password": "adminpass"})
        assert client.post(f"/api/tasks/{task}/execute-pipeline",
                           json={"pipeline_template_id": tid, "use_graph_engine": use_graph}).status_code == 202
    run_id = conn.execute("SELECT id FROM pipeline_runs WHERE task_id = ?", (task,)).fetchone()[0]
    step = conn.execute("SELECT id FROM human_step_tasks WHERE pipeline_run_id = ?", (run_id,)).fetchone()[0]
    return run_id, step, task


def _up(client, step, name, data):
    return client.post(f"/api/human-steps/{step}/files", files={"file": (name, data)})


def test_files_go_to_next_ai_stage_and_can_be_downloaded(client_and_conn):
    client, conn = client_and_conn
    prompts: list[str] = []
    run_id, step, task = _open(client, conn, prompts, use_graph=True)
    client.post("/login", json={"username": "viewer1", "password": "viewerpass"})
    assert _up(client, step, "a.txt", b"x").status_code == 403
    client.post("/login", json={"username": "member1", "password": "memberpass"})
    r = _up(client, step, "계약 확인서.txt", "서명 완료: 2026-12-01, 금액 1,200만원".encode())
    assert r.status_code == 201 and r.json()["has_text"] is True
    photo = _up(client, step, "현장.png", PNG)
    assert photo.status_code == 201 and photo.json()["has_text"] is False
    assert _up(client, step, "run.exe", b"MZ").status_code == 400
    assert _up(client, step, "empty.txt", b"").status_code == 400
    assert _up(client, step, "big.pdf", b"%PDF" + b"0" * (human_steps.MAX_FILE_BYTES + 1)).status_code == 400
    files = client.get(f"/api/human-steps/{step}").json()["files"]
    assert [f["filename"] for f in files] == ["계약 확인서.txt", "현장.png"]
    with patch("hair_platform.crew_runtime.run_crew", side_effect=_crew(prompts)):
        assert client.post(f"/api/human-steps/{step}/complete", json={"output": ""}).status_code == 200  # 파일만으로 끝낼 수 있다
    assert conn.execute("SELECT status FROM pipeline_runs WHERE id = ?", (run_id,)).fetchone()[0] == "completed"
    nxt = prompts[-1]
    assert "## 첨부 파일" in nxt and "금액 1,200만원" in nxt and "현장.png" in nxt  # 다음 AI 단계가 받는다
    content = conn.execute("SELECT d.content FROM pipeline_run_stages s JOIN deliverables d ON d.id = s.deliverable_id "
                           "JOIN pipeline_stages ps ON ps.id = s.stage_id WHERE s.pipeline_run_id = ? AND ps.mode = 'human'",
                           (run_id,)).fetchone()[0]
    assert "계약 확인서.txt" in content
    fid = photo.json()["id"]
    d = client.get(f"/api/human-step-files/{fid}")
    assert d.status_code == 200 and d.content == PNG and d.headers["content-type"] == "image/png"
    assert d.headers["content-disposition"].startswith("attachment;") and d.headers["x-content-type-options"] == "nosniff"
    assert client.delete(f"/api/human-step-files/{fid}").status_code == 409  # 끝낸 뒤에는 결과물의 근거
    client.post("/login", json={"username": "viewer1", "password": "viewerpass"})
    assert client.get(f"/api/human-step-files/{fid}").status_code == 403
    client.post("/login", json={"username": "admin1", "password": "adminpass"})  # 실행을 시작한 사람
    assert client.get(f"/api/human-step-files/{fid}").status_code == 200
    runs = pr.list_pipeline_runs_for_task(conn, task)
    assert [f["filename"] for f in runs[0]["human_files"]] == ["계약 확인서.txt", "현장.png"]


def test_limits_delete_and_text_still_required_without_files(client_and_conn):
    client, conn = client_and_conn
    prompts: list[str] = []
    _run, step, _task = _open(client, conn, prompts)
    client.post("/login", json={"username": "member1", "password": "memberpass"})
    assert client.post(f"/api/human-steps/{step}/complete", json={"output": " "}).status_code == 400  # 글도 파일도 없음
    ids = [_up(client, step, f"사진{i}.jpg", PNG).json()["id"] for i in range(human_steps.MAX_FILES)]
    assert _up(client, step, "하나 더.jpg", PNG).status_code == 400  # 5개까지
    client.post("/login", json={"username": "manager1", "password": "managerpass"})
    assert client.delete(f"/api/human-step-files/{ids[0]}").status_code == 200  # admin·manager는 지울 수 있다
    client.post("/login", json={"username": "viewer1", "password": "viewerpass"})
    assert client.delete(f"/api/human-step-files/{ids[1]}").status_code == 403
    assert len(human_steps.list_files(conn, step)) == human_steps.MAX_FILES - 1
    actions = {r[0] for r in conn.execute("SELECT action FROM audit_log WHERE action LIKE 'human_step_file_%'")}
    assert actions == {"human_step_file_added", "human_step_file_removed"}
    assert client.get("/api/human-step-files/999999").status_code == 404
