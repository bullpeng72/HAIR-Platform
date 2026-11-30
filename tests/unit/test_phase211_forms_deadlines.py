"""사람 작업 입력 칸·실행 기한 위험(2026-11-30, AI Native 재분석 Phase D)."""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone
from unittest.mock import patch

import pytest

from hair_platform import human_steps, inbox, run_deadline
from hair_platform import pipeline_runtime as pr

SPEC = "계약 금액 | 숫자 | 필수\n서명일 | 날짜 | 필수\n결과 | 선택 | 필수 | 승인, 보류, 거절\n재계약 | 예/아니오\n메모"


def _uid(conn, name):
    return conn.execute("SELECT id FROM users WHERE username = ?", (name,)).fetchone()[0]


def _crew(prompts):
    def run(conn, agent_ids, task_descriptions, actor_id, *a, **k):
        prompts.append("\n".join(task_descriptions))
        return {"final_output": "AI 결과", "agents": [{"agent_id": x, "role_name": "r", "output": "AI 결과"} for x in agent_ids],
                "gate_scores": {"A": {"score": 0.9, "passed": True}}, "tcr": 90.0, "delegations": []}
    return run


def test_form_spec_parsing_and_validation():
    f = human_steps.parse_form_spec(SPEC)
    assert [(x["label"], x["type"], x["required"]) for x in f] == [
        ("계약 금액", "number", True), ("서명일", "date", True), ("결과", "choice", True), ("재계약", "yesno", False), ("메모", "text", False)]
    assert f[2]["options"] == ["승인", "보류", "거절"]
    assert human_steps.parse_form_spec(human_steps.form_spec_text(f)) == f  # 화면에 다시 보여 줘도 같다
    for bad, why in (("금액 | 금액형", "종류는"), ("결과 | 선택 | 필수 | 승인", "2개 이상"), ("a\na", "같은 라벨"), (" | 숫자", "라벨이 비었")):
        with pytest.raises(ValueError, match=why):
            human_steps.parse_form_spec(bad)
    with pytest.raises(human_steps.FormError) as e:
        human_steps.check_values(f, {"f1": "천만원", "f2": "2026-13-01", "f3": "몰라"})
    assert set(e.value.errors) == {"f1", "f2", "f3"}
    clean = human_steps.check_values(f, {"f1": "12,000,000", "f2": "2026-12-01", "f3": "승인", "f4": "true"})
    assert clean == {"계약 금액": 12000000, "서명일": "2026-12-01", "결과": "승인", "재계약": True}


@pytest.mark.parametrize("use_graph", [False, True])
def test_form_values_checked_stored_and_passed_to_next_stage(client_and_conn, use_graph):
    client, conn = client_and_conn
    admin, member = _uid(conn, "admin1"), _uid(conn, "member1")
    conn.execute("INSERT OR IGNORE INTO agent_pool (role_name, skill_tags, status) VALUES ('입력정리가', '[]', 'active')")
    tid = pr.create_pipeline_template(conn, admin, "계약 확인")
    hs = pr.add_stage(conn, admin, tid, "서명 받기", "human", [])
    client.post("/login", json={"username": "admin1", "password": "adminpass"})
    url = f"/api/pipeline-templates/{tid}/stages/{hs}"
    bad = client.patch(url, json={"human_form": "결과 | 선택 | 필수 | 하나뿐"})
    assert bad.status_code == 400 and "invalid_human_form" in bad.json()["detail"]
    assert client.patch(url, json={"instructions": "서명 받기", "human_assignee_user_id": member, "human_form": SPEC}).status_code == 200
    stage = client.get(f"/api/pipeline-templates/{tid}").json()["stages"][0]
    assert len(stage["human_form"]) == 5 and stage["human_form_text"].startswith("계약 금액 | 숫자 | 필수")
    pr.add_stage(conn, admin, tid, "정리", "single", [("입력정리가", "")])
    b = conn.execute("INSERT INTO briefs (submitted_by, raw_text) VALUES (?, '계약')", (admin,)).lastrowid
    task = conn.execute("INSERT INTO tasks (brief_id, role_name) VALUES (?, '정리')", (b,)).lastrowid
    conn.commit()
    prompts: list[str] = []
    with patch("hair_platform.crew_runtime.run_crew", side_effect=_crew(prompts)):
        assert client.post(f"/api/tasks/{task}/execute-pipeline", json={"pipeline_template_id": tid, "use_graph_engine": use_graph}).status_code == 202
        run_id = conn.execute("SELECT id FROM pipeline_runs WHERE task_id = ?", (task,)).fetchone()[0]
        item = next(i for i in inbox.get_inbox(conn, member, "member") if i["type"] == "human_step")
        assert [f["label"] for f in item["form"]][:2] == ["계약 금액", "서명일"]
        step = item["human_step_id"]
        # 연 뒤에 칸을 바꿔도 이 작업은 연 때의 칸으로 검사한다
        client.patch(url, json={"human_form": "다른 칸 | 글 | 필수"})
        client.post("/login", json={"username": "member1", "password": "memberpass"})
        r = client.post(f"/api/human-steps/{step}/complete", json={"output": "", "values": {"f1": "abc"}})
        assert r.status_code == 400 and set(r.json()["detail"]["fields"]) == {"f1", "f2", "f3"}
        r = client.post(f"/api/human-steps/{step}/complete", json={"output": "서명본은 스캔해 보관",
                                                                     "values": {"f1": "12000000", "f2": "2026-12-01", "f3": "승인", "f4": "false"}})
        assert r.status_code == 200, r.text
    assert conn.execute("SELECT status FROM pipeline_runs WHERE id = ?", (run_id,)).fetchone()[0] == "completed"
    stored = json.loads(conn.execute("SELECT form_values FROM human_step_tasks WHERE id = ?", (step,)).fetchone()[0])
    assert stored == {"계약 금액": 12000000, "서명일": "2026-12-01", "결과": "승인", "재계약": False}
    assert "## 입력한 값" in prompts[-1] and "계약 금액: 12000000" in prompts[-1] and "재계약: 아니오" in prompts[-1]
    assert "서명본은 스캔해 보관" in prompts[-1]


def _run(conn, tid, admin, started_ago_min, status="running", finished_after_min=None, due=None):
    b = conn.execute("INSERT INTO briefs (submitted_by, raw_text) VALUES (?, '기한 확인')", (admin,)).lastrowid
    task = conn.execute("INSERT INTO tasks (brief_id, role_name, due_date) VALUES (?, '확인', ?)", (b, due)).lastrowid
    fin = f"datetime('now', '-{started_ago_min - finished_after_min} minutes')" if finished_after_min is not None else "NULL"
    rid = conn.execute(f"INSERT INTO pipeline_runs (pipeline_template_id, task_id, actor_id, status, created_at, finished_at) "  # noqa: S608
                       f"VALUES (?, ?, ?, ?, datetime('now', '-{started_ago_min} minutes'), {fin})", (tid, task, admin, status)).lastrowid
    conn.commit()
    return rid, task


def test_deadline_risk_from_target_and_due_date(client_and_conn):
    client, conn = client_and_conn
    admin, manager = _uid(conn, "admin1"), _uid(conn, "manager1")
    tid = pr.create_pipeline_template(conn, admin, "기한 프로세스")
    conn.execute("UPDATE pipeline_templates SET owner_id = ? WHERE id = ?", (manager, tid))
    conn.commit()
    for _ in range(3):  # 보통 120분 걸린다
        _run(conn, tid, admin, started_ago_min=600, status="completed", finished_after_min=120)
    assert run_deadline.typical_seconds(conn, tid) == pytest.approx(7200, abs=5)
    risky, _ = _run(conn, tid, admin, started_ago_min=10)
    assert run_deadline.assess(conn, risky)["at_risk"] is False  # 목표·기한이 없으면 위험 아님
    client.post("/login", json={"username": "manager1", "password": "managerpass"})
    assert client.put(f"/api/process-metrics/templates/{tid}/target", json={"minutes": 0}).status_code == 400
    assert client.put(f"/api/process-metrics/templates/{tid}/target", json={"minutes": 60}).status_code == 200
    a = run_deadline.assess(conn, risky)
    assert a["at_risk"] is True and a["overdue"] is False and a["deadline_kind"] == "프로세스 목표 시간"  # 예상 120분 > 목표 60분
    over, _ = _run(conn, tid, admin, started_ago_min=90)
    assert run_deadline.assess(conn, over)["overdue"] is True
    owner_items = [i["run_id"] for i in inbox.get_inbox(conn, manager, "manager") if i["type"] == "run_deadline_risk"]
    assert set(owner_items) == {risky, over}  # 책임자에게
    assert {i["run_id"] for i in inbox.get_inbox(conn, admin, "admin") if i["type"] == "run_deadline_risk"} == {risky, over}  # 맡긴 사람에게
    hit = client.get(f"/api/process-metrics/templates/{tid}/outcomes").json()["target"]
    assert hit == {"target_minutes": 60, "completed": 3, "within": 0, "rate": 0.0}
    # 할 일 기한 — 내일까지면 아직 괜찮다, 어제였으면 지남
    assert client.put(f"/api/process-metrics/templates/{tid}/target", json={"minutes": None}).status_code == 200
    ok_run, _ = _run(conn, tid, admin, started_ago_min=5, due=(date.today() + timedelta(days=2)).isoformat())
    late_run, task = _run(conn, tid, admin, started_ago_min=5, due=(date.today() - timedelta(days=1)).isoformat())
    assert run_deadline.assess(conn, ok_run)["at_risk"] is False
    assert run_deadline.assess(conn, late_run)["overdue"] is True and run_deadline.assess(conn, late_run)["deadline_kind"] == "할 일 기한"
    run = next(r for r in pr.list_pipeline_runs_for_task(conn, task) if r["id"] == late_run)
    assert run["deadline"]["overdue"] is True
    # 보통보다 오래 걸려도 남은 단계로 예상한다(지금 + 중앙값 × 남은 단계 비율) — "보통보다 오래 걸리는 중"도 함께
    later = datetime.now(timezone.utc) + timedelta(hours=3)
    slow = run_deadline.assess(conn, over, now=later)
    assert slow["slower_than_usual"] is True and slow["expected_finish"] is not None
    assert slow["expected_finish"] >= later.strftime("%Y-%m-%d %H:%M:%S")
