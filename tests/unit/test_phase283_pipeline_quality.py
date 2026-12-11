"""파이프라인 품질(2026-12-10, 사업 기획서 파이프라인 #22) — 설정이 지워져 글이 잘리던 문제, 앞 단계 자료가 사라지던 문제, 본문 대신
발표자료·점검표가 최종 결과물이 되던 문제, 새로 만든 파이프라인이 검토 의견을 결과물로 내던 문제."""

from __future__ import annotations

from unittest.mock import patch

import pytest

from hair_platform import (
    agent_runtime,
    config_check,
    db,
    deliverables,
    doc_checks,
    execution_graph,
    llm_usage,
    model_options,
    org_policy,
    pipeline_drafting,
    presentation_deck,
    run_memory,
    schema_versions,
    system_status,
)
from hair_platform import pipeline_runtime as pr

DECK = '```html\n<!DOCTYPE html>\n<html><body><main class="hair-deck"><section><h1>완성도 검토 결과</h1></section></main></body></html>\n```'
BODY = "# 기획서\n\n" + "\n\n".join(f"## {t}\n\n" + f"{t}에 대한 실제 내용입니다. " * 25 for t in ("배경", "시장 분석", "제품", "재무", "일정"))


def _uid(conn):
    return conn.execute("SELECT id FROM users WHERE username = 'admin1'").fetchone()[0]


# ---------------------------------------------------------------- 0. 잘림

def test_comparing_with_the_defaults_does_not_wipe_the_servers_settings(client_and_conn):
    """관리자가 시스템 상태·사용자 관리를 열면 컨텍스트 창·기본 모델·조직 정책이 지워졌다."""
    _client, conn = client_and_conn
    conn.execute("INSERT INTO model_registry (provider, name, is_active, context_window) VALUES ('ollama', 'big', 1, 65536)")
    conn.commit()
    model_options.refresh(conn)
    org_policy._STATE["output_language"] = "en"
    try:
        config_check.check(conn)
        assert model_options.request_options("ollama", "big")["num_ctx"] == 65536
        assert org_policy._STATE["output_language"] == "en"
    finally:
        org_policy.refresh(conn)


def test_calls_cut_by_the_length_limit_are_recorded(client_and_conn):
    _client, conn = client_and_conn
    llm_usage.configure(conn)
    try:
        data = {"prompt_eval_count": 10, "eval_count": 9_000, "message": {"content": "x"}}
        llm_usage.record_ollama("m", {**data, "done_reason": "stop"})
        assert llm_usage.last_call_cut() is False and system_status.cut_calls_item(conn) == []
        llm_usage.record_ollama("m", {**data, "done_reason": "length"})
        assert llm_usage.last_call_cut() is True
        llm_usage.record_ollama("m", {**data, "eval_count": 1_500, "done_reason": "length"})  # 채점처럼 일부러 짧게 제한한 호출
        assert "1건이 길이 제한" in str(system_status.cut_calls_item(conn))
    finally:
        llm_usage.configure(None)
        llm_usage._CUT.set(False)


def test_a_cut_answer_is_continued_with_the_request(client_and_conn):
    _client, conn = client_and_conn
    agent = conn.execute("INSERT INTO agent_pool (role_name, skill_tags, status) VALUES ('보고서', '[]', 'active')").lastrowid
    conn.commit()
    prompts = []

    def fake(provider, model, system, prompt, **kw):
        prompts.append(prompt)
        first = len(prompts) == 1
        llm_usage.record("ollama", "m", 1, 1, stop_reason="length" if first else "stop")
        return "# 보고서\n\n## 배경\n\n앞부분입니다." if first else "\n\n## 결론\n\n뒷부분입니다."

    try:
        with patch("hair_platform.llm.call_llm", side_effect=fake):
            out = agent_runtime.execute_agent(conn, agent, _uid(conn), "보고서를 써 줘: 매출 분석 포함", "ollama", "m")
    finally:
        llm_usage._CUT.set(False)
    assert "앞부분" in out and "뒷부분" in out and len(prompts) == 2
    assert "매출 분석 포함" in prompts[1] and "이미 쓴 제목: 보고서 / 배경" in prompts[1]


# ---------------------------------------------------------------- 1. 실행

def _run(conn, stages, outputs, brief="사업 기획서를 작성해줘"):
    """가짜 AI로 파이프라인을 돌린다 — `outputs[단계 이름]`은 글 또는 시도마다의 글 목록. (실행 id, {단계: [받은 글]})."""
    admin = _uid(conn)
    tid = pr.create_pipeline_template(conn, admin, "기획")
    ids = {}
    for name, kw in stages:
        back = kw.pop("back", None)
        ids[name] = pr.add_stage(conn, admin, tid, name, "single", [("기획서 작성자", "")],
                                 on_fail_return_stage_id=ids[back] if back else None, **kw)
    b = conn.execute("INSERT INTO briefs (submitted_by, raw_text) VALUES (?, ?)", (admin, brief)).lastrowid
    task = conn.execute("INSERT INTO tasks (brief_id, role_name) VALUES (?, 'x')", (b,)).lastrowid
    conn.commit()
    seen: dict[str, list[str]] = {}

    def fake(conn_, agent_ids, descriptions, actor_id, **kw):
        name = conn.execute("SELECT s.name FROM pipeline_runs r JOIN pipeline_stages s ON s.pipeline_template_id = r.pipeline_template_id "
                            "AND s.seq_order = r.current_stage_seq WHERE r.task_id = ?", (task,)).fetchone()[0]
        seen.setdefault(name, []).append(descriptions[-1])
        out = outputs[name]
        if isinstance(out, list):
            out = out[min(len(seen[name]), len(out)) - 1]
        return {"final_output": out, "agents": [{"agent_id": agent_ids[-1], "role_name": "기획서 작성자", "name": None, "output": out}],
                "gate_scores": {"A": {"score": 0.9, "passed": True}}, "tcr": 90.0, "delegations": []}

    with patch("hair_platform.team_runtime.run", side_effect=fake):
        run = pr.start_pipeline_run(conn, admin, tid, task)
        execution_graph.continue_pipeline_graph_job(conn, run, admin)
    return run, task, seen


REVIEW = {"gate_ids": ["A"], "min_gate_pass_ratio": 0.5}
STAGES = [("요구사항", {"is_requirements_source": True}), ("조사", {}), ("계획", {}), ("작성", {"is_primary_deliverable": True}),
          ("검토", {"back": "작성", **REVIEW}), ("다듬기", {"is_primary_deliverable": True}), ("판정", {"back": "작성", **REVIEW})]


def _stages():
    return [(n, dict(kw)) for n, kw in STAGES]


OUT = {"요구사항": "R1 배경을 쓴다", "조사": "시장 규모는 120억 원이다(출처: KPMG)", "계획": "3개 절로 쓴다", "작성": BODY,
       "검토": "## 판정\n승인 — 좋음", "다듬기": BODY.replace("실제 내용입니다", "다듬은 내용입니다"), "판정": "## 판정\n승인"}


def _final(conn, task):
    row = conn.execute(f"SELECT d.content FROM deliverables d WHERE d.task_id = ? AND d.status = 'approved' AND "
                       f"{deliverables.FINAL_DELIVERABLE_SQL}", (task,)).fetchone()
    return row[0] if row else None


def test_research_reaches_the_writer_and_the_polished_text_is_the_result(client_and_conn):
    _client, conn = client_and_conn
    run, task, seen = _run(conn, _stages(), OUT)
    assert conn.execute("SELECT status FROM pipeline_runs WHERE id = ?", (run,)).fetchone()[0] == "completed"
    writer = seen["작성"][0]
    assert "120억 원이다(출처: KPMG)" in writer and "R1 배경을 쓴다" in writer  # 예전엔 바로 앞 '계획'만 받았다
    assert writer.count("3개 절로 쓴다") == 1  # 이미 받은 것은 두 번 싣지 않는다
    assert "발표자료(HTML 슬라이드)는 만들지 마세요" in writer
    polish = seen["다듬기"][0]
    assert "[고칠 원고" in polish and "시장 분석에 대한 실제 내용" in polish  # 예전엔 검토 의견만 받았다
    assert "다듬은 내용입니다" in (_final(conn, task) or "")


def test_a_polish_that_drops_sections_is_rejected(client_and_conn):
    _client, conn = client_and_conn
    run, _task, seen = _run(conn, _stages(), {**OUT, "다듬기": ["# 기획서\n\n짧게 줄인 글", OUT["다듬기"]]})
    assert len(seen["다듬기"]) == 2 and "사라졌습니다" in seen["다듬기"][1]
    assert conn.execute("SELECT status FROM pipeline_runs WHERE id = ?", (run,)).fetchone()[0] == "completed"


def test_a_status_report_about_the_document_does_not_pass_as_the_document(client_and_conn):
    _client, conn = client_and_conn
    report = "# 기획서 — 완성도 검토 결과\n\n7개 섹션 중 5개 완성.\n\n- S4: 미작성\n- S7: 미작성\n"
    _run_id, _task, seen = _run(conn, _stages(), {**OUT, "작성": [report, BODY]})
    assert len(seen["작성"]) == 2
    assert "직전 시도의 결과물" not in seen["작성"][1]  # 너무 짧은 것은 고칠 원고로 주지 않는다
    assert "검토 결과입니다" in seen["작성"][1] and "모든 섹션을 실제 내용으로" in seen["작성"][1]


def test_a_stray_deck_does_not_replace_the_document(client_and_conn):
    """네 번째 작성자가 만든 발표자료만 남고 앞 세 명의 글이 사라졌다."""
    _client, conn = client_and_conn
    mixed = BODY + "\n\n### 프레젠테이션 자료 작성자\n\n" + DECK
    assert presentation_deck.without_deck(mixed).startswith("# 기획서") and "hair-deck" not in presentation_deck.without_deck(mixed)
    stages = [("요구사항", {}), ("작성", {"is_primary_deliverable": True})]
    _r, task, _s = _run(conn, stages, {"요구사항": "R1", "작성": mixed})
    assert (_final(conn, task) or "").startswith("# 기획서")
    _r, task, seen = _run(conn, [("요구사항", {}), ("작성", {"is_primary_deliverable": True})], {"요구사항": "R1", "작성": mixed},
                          brief="신제품 발표자료를 만들어줘")  # 발표자료를 요청했으면 발표자료가 결과물
    assert "hair-deck" in (_final(conn, task) or "") and "만들지 마세요" not in seen["작성"][0]


def test_only_matching_parts_are_sent_when_everything_does_not_fit():
    text = "\n\n".join(f"## 절 {i}\n\n" + ("경쟁사 가격 비교 " if i == 7 else "다른 이야기 ") * 40 for i in range(20))
    part = run_memory.pick(text, "경쟁사 가격을 비교하세요", 1_500)
    assert "## 절 7" in part and len(part) < 1_700 and "관련 있는 부분만" in part
    assert run_memory.pick("짧은 글", "x", 100) == "짧은 글"


# ---------------------------------------------------------------- 합격 기준

PLAN = "| S1 | 사업 개요 |\n| S2 | 시장 분석 |\n| S3 | 제품/서비스 |\n| S4 | 리스크 및 검증 |\n"


@pytest.mark.parametrize("text, expected", [
    (BODY, None),
    ("# 계약 검토\n\n" + "조항 내용 " * 100 + "[확인 필요] " * 5, None),                     # 몇 곳은 괜찮다
    ("# 안내\n\n" + "내용 " * 150 + "[확인 필요] " * 30, "빈칸이 너무 많습니다"),
    ("# 보고서\n\n## S4 제품 — 미작성\n\n내용", "쓰지 않은 부분"),
    ("# 기획서 완성도 검토 결과\n\n내용", "문서에 대한 검토 결과"),
])
def test_document_problems(text, expected):
    found = doc_checks.problems(text, "기획서 써 줘")
    assert (found == []) if expected is None else any(expected in p for p in found), found


def test_a_requested_review_is_not_mistaken_for_a_status_report():
    assert doc_checks.problems("# 계약서 검토 결과\n\n조항별 의견", "계약서를 검토해 줘") == []


def test_planned_sections_must_exist():
    assert doc_checks.required_sections("R1 요구", PLAN) == ["사업 개요", "시장 분석", "제품/서비스", "리스크 및 검증"]
    found = doc_checks.problems("## 1. 사업 개요\n글\n## 시장 분석\n글\n## 리스크와 대응\n글".replace("글", "실제로 쓴 본문 내용입니다 " * 3), "기획서", (PLAN,))
    assert found == ["있어야 할 섹션이 없습니다(제품/서비스)"]
    assert doc_checks.required_sections("| S1 | 하나뿐 |") == []


def test_code_is_checked_only_for_shrinking():
    code = "function play() { return 1; }\n" * 80
    assert doc_checks.check("function x(){}", previous=code, code=True)["passed"] is False
    assert doc_checks.check(code, previous=code, code=True)["passed"] is True


# ---------------------------------------------------------------- 새 파이프라인·이전

def test_a_new_pipeline_knows_which_stage_makes_the_result(client_and_conn):
    _client, conn = client_and_conn
    draft = pipeline_drafting._rule_draft(conn, "출장 메모로 출장 보고서를 작성하고 검토합니다")
    tid = pipeline_drafting.create_from_draft(conn, _uid(conn), draft)
    rows = conn.execute("SELECT name, is_primary_deliverable p, is_requirements_source r, checks_requirements_traceability t, "
                        "on_fail_return_stage_id b FROM pipeline_stages WHERE pipeline_template_id = ? ORDER BY seq_order", (tid,)).fetchall()
    assert [(r["name"], r["p"], r["r"], r["t"], r["b"] is not None) for r in rows] == [
        ("요구사항 정리", 0, 1, 0, False), ("작성", 1, 0, 0, False), ("검토", 0, 0, 1, True)]
    roles = [r[0] for r in conn.execute("SELECT a.role_name FROM pipeline_stage_agents a JOIN pipeline_stages s ON s.id = a.stage_id "
                                        "WHERE s.pipeline_template_id = ? ORDER BY s.seq_order", (tid,))]
    assert roles[1] != roles[2]  # 검토는 작성자와 다른 역할이


@pytest.mark.parametrize("stages, expected", [
    ([{"name": "요구사항 정리"}, {"name": "작성"}, {"name": "검토", "return_to": 1}, {"name": "다듬기"}], [False, True, False, True]),
    ([{"name": "조사"}, {"name": "보고서 쓰기"}], [False, True]),
    ([{"name": "조사", "final_output": True}, {"name": "정리"}], [True, False]),  # 표시한 것은 그대로
])
def test_the_result_stage_is_chosen(stages, expected):
    pipeline_drafting.mark_final_output(stages)
    assert [bool(s.get("final_output")) for s in stages] == expected


def test_old_document_pipelines_are_upgraded_but_admin_changes_stay(client_and_conn):
    _client, conn = client_and_conn
    tid = conn.execute("SELECT id FROM pipeline_templates WHERE name = '사업/기획 업무 처리 파이프라인'").fetchone()[0]

    def stages():
        return {r["name"]: r for r in conn.execute("SELECT * FROM pipeline_stages WHERE pipeline_template_id = ?", (tid,))}

    now = stages()
    assert now["작성"]["mode"] == "plan_merge" and now["작성"]["lead_role_name"] == "기획서 작성자"
    assert now["표현 검토"]["is_primary_deliverable"] == 1 and now["최종 승인 판정"]["on_fail_return_stage_id"] == now["작성"]["id"]
    # 관리자가 작성자를 바꾼 옛 구성은 그대로 둔다
    conn.execute("UPDATE pipeline_stages SET mode = 'sequential_relay' WHERE id = ?", (now["작성"]["id"],))
    schema_versions._v14_pipeline_quality(conn)
    assert stages()["작성"]["mode"] == "sequential_relay"
    conn.execute("INSERT INTO pipeline_stage_agents (stage_id, role_name, seq_order, instructions) VALUES (?, '프레젠테이션 자료 작성자', 4, '')",
                 (now["작성"]["id"],))
    schema_versions._v14_pipeline_quality(conn)  # 옛 기본 구성이면 올린다
    assert stages()["작성"]["mode"] == "plan_merge"
    assert db.get_connection(":memory:") is not None
