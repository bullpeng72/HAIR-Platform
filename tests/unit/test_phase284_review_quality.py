"""파이프라인 품질 2차(2026-12-10) — 검토 지적 목록, 결과물별 검사, 역할 카드."""

from __future__ import annotations

import json

import pytest

from hair_platform import (
    approval_assist,
    checker_crosscheck,
    db,
    doc_checks,
    md_tables,
    review_findings,
    role_cards,
    schema_versions,
    stage_checks,
    table_checks,
)
from tests.unit.test_phase283_pipeline_quality import BODY, _run

FIRST = """## 판정
보완 요청 — 두 곳

## 지적 목록
| 심각도 | 위치 | 문제 | 고칠 방법 |
|---|---|---|---|
| 치명 | 재무 | 손익 계산이 빠져 있다 | 손익표를 넣는다 |
| 경미 | 배경 | 문장이 길다 | 나눈다 |
"""
CONFIRM = "## 지난 지적 확인\n| 번호 | 결과 | 근거 |\n|---|---|---|\n| F1 | {f1} | 재무 절 |\n| F2 | 해결 | 배경 절 |\n"
NEW = "\n## 지적 목록\n| 심각도 | 위치 | 문제 | 고칠 방법 |\n|---|---|---|---|\n| {sev} | 일정 | 마일스톤이 더 자세하면 좋겠다 | 보탠다 |\n"


def _items():
    return review_findings.update([], FIRST, 1)["items"]


# ---------------------------------------------------------------- 지적 목록

def test_findings_are_numbered_with_severity():
    items = _items()
    assert [(i["id"], i["severity"], i["status"]) for i in items] == [("F1", "치명", "open"), ("F2", "경미", "open")]
    note = review_findings.instruction(items)
    assert "F1 [치명] 재무 — 손익 계산이 빠져 있다 → 손익표를 넣는다" in note and "지난 지적 확인" in note
    assert "지난 지적" not in review_findings.instruction([])  # 첫 검토는 형식만


def test_priority_tables_are_read_too():
    """검토자가 다른 이름의 표를 써도 읽는다 — 실행 #22의 실제 형식."""
    out = "| 우선순위 | 위치 | 문제 | 고칠 방법 |\n|---|---|---|---|\n| ① P0 | 표 | 근거 열이 비었다 | 채운다 |\n| P2 | 본문 | 표현이 어색하다 | 고친다 |"
    assert [f["severity"] for f in review_findings.parse(out)] == ["치명", "경미"]
    assert review_findings.parse("| 번호 | 요구사항 | 충족 |\n|---|---|---|\n| R1 | 배경 | O |") == []


@pytest.mark.parametrize("output, verdict, expected", [
    ("## 판정\n보완 요청\n" + CONFIRM.format(f1="해결") + NEW.format(sev="중요"), "보완 요청", "approve"),
    ("## 판정\n보완 요청\n" + CONFIRM.format(f1="해결") + NEW.format(sev="치명"), "보완 요청", None),   # 새 치명 문제는 되돌린다
    ("## 판정\n보완 요청\n" + CONFIRM.format(f1="미해결"), "보완 요청", "rework"),
    ("## 판정\n승인\n" + CONFIRM.format(f1="부분 해결"), "승인", "rework"),                            # 치명이 남았는데 승인
    ("## 판정\n보완 요청 — 글이 이상함\n" + CONFIRM.format(f1="해결"), "보완 요청", None),              # 표로 쓰지 않은 까닭은 존중
    ("## 판정\n보완 요청\n" + NEW.format(sev="경미"), "보완 요청", None),                               # 지난 지적에 답하지 않았다
])
def test_the_second_review_is_about_the_first_findings(output, verdict, expected):
    found = review_findings.update(_items(), output, 2)
    assert found["decision"] == expected
    v = {"passed": verdict == "승인", "verdict": verdict, "status": "x", "score": 0.0}
    review_findings.apply_decision(v, found["decision"], found["items"])
    assert v["passed"] is {"approve": True, "rework": False, None: verdict == "승인"}[expected]


def test_the_same_problem_keeps_its_number():
    """실제 모델 시험 — 같은 문제가 F5·F7로 두 번 올랐고, '해결'이라 답한 것을 다시 지적했다."""
    row = "| {} | `ScoreLives.handle` | SCORE-2 {} | 되돌린다 |\n"
    head = "| 심각도 | 위치 | 문제 | 고칠 방법 |\n|---|---|---|---|\n"
    items = review_findings.update([], head + row.format("중요", "불완전: 공 리셋 없음"), 1)["items"]
    again = review_findings.update(items, CONFIRM.format(f1="해결") + "\n" + head + row.format("치명", "생명이 한 번에 사라짐"), 2)["items"]
    assert [(i["id"], i["severity"], i["status"]) for i in again] == [("F1", "치명", "open")]


def test_nitpicks_do_not_send_the_work_back():
    """4차 실제 시운전 — 값이 모두 맞다면서 "7.5%가 아니라 7.50%"를 '중요'로 적어 두 번 반려했다."""
    head = "## 지적 목록\n| 심각도 | 위치 | 문제 | 고칠 방법 |\n|---|---|---|---|\n"
    first = review_findings.update([], head + "| 치명 | 매출표 | B 제품 금액이 25억으로 틀렸다 | 30억 |\n| 중요 | 원인 분석 | 마진율 7.5%는 7.50%가 맞음. "
                                   "결과값은 올바르나 표기가 계산 근거 표와 다르다 | 통일 |\n", 1)
    assert [i["severity"] for i in first["items"]] == ["치명", "경미"] and first["decision"] is None
    second = review_findings.update(first["items"], head + "| 중요 | 계산 근거 표 | 마진율 | 9÷120 | 식은 올바르나 소수점 자리가 다르다 | 통일 |\n"
                                    "| 중요 | 원인 분석 | 마진율 7.5%의 결과값은 올바르나 표기가 계산 근거 표와 여전히 다르다 | 통일 |\n"
                                    + CONFIRM.format(f1="해결").replace("| F2 | 해결", "| F2 | 미해결"), 2)
    assert [(i["id"], i["severity"], i["status"]) for i in second["items"]] == [
        ("F1", "치명", "resolved"), ("F2", "경미", "open"), ("F3", "경미", "open")]
    assert second["decision"] == "approve"
    assert review_findings.update([], head + "| 경미 | 배경 | 문장이 길다 | 나눈다 |\n", 1)["decision"] == "approve"


def test_made_up_findings_are_dropped():
    """4차 실제 시운전 — 30억·20억이라 바르게 적힌 표를 "25억·25억으로 되어 있다"며 치명으로 반려했다."""
    doc = "| 제품 | 매출 |\n|---|---|\n| B | 30억 | 25.0% |\n| C | 20억 |"
    row = "| 심각도 | 위치 | 문제 | 고칠 방법 |\n|---|---|---|---|\n| 치명 | 표 | {} | 고친다 |\n"
    for text, kept in (("B·C 매출이 25억·25억으로 되어 있으나 30억·20억이어야 한다", 0),
                       ("B 매출이 30억으로 되어 있으나 요청은 35억이다", 1),
                       ('본문은 "B 30억"이라고 되어 있으나 한계에는 "아직 정해지지 않음"이라고 되어 있다', 1),  # 하나라도 글에 있으면
                       ("합계가 50억이어야 하는데 빠졌다", 1)):  # 문서에 없는 값이라도 '되어 있다'고 하지 않았으면 그대로
        assert len(review_findings.update([], row.format(text), 1, doc)["items"]) == kept, text
    assert len(review_findings.update([], row.format("25억으로 되어 있다"), 1)["items"]) == 1  # 글을 모르면 거르지 않는다


def test_the_second_review_must_look_at_the_new_text():
    """4차 실제 시운전 — 고친 글을 두고 2차 검토가 지난 지적 네 건을 모두 "미해결"이라고 되풀이했다."""
    head = "| 심각도 | 위치 | 문제 | 고칠 방법 |\n|---|---|---|---|\n"
    old = "매출 120억 원, 8억 원 미달\n그대로인 줄"
    items = review_findings.update([], head + '| 중요 | 요약 | "8억 원 미달" 표기가 틀림 | 10억 원 미달 |\n'
                                   '| 중요 | 계산 | 달성률 식이 빠졌다 | "120 ÷ 130 × 100 = 92.31%"를 추가 |\n| 중요 | 요구 | 제품별 비교가 없다 | 쓴다 |\n', 1, old)["items"]
    new = "매출 120억 원, 10억 원 미달\n그대로인 줄\n달성률: 120 ÷ 130 × 100 = **92.31%**"
    note = review_findings.instruction(items, review_findings.changes(old, new))
    assert "새로 쓴 부분" in note and "10억 원 미달" in note and "그대로인 줄" not in note
    again = ('## 지난 지적 확인\n| 번호 | 결과 | 근거 |\n|---|---|---|\n| F1 | 미해결 | 요약에 "8억 원 미달"로 표기 |\n'
             "| F2 | 미해결 | 식이 빠져 있음 |\n| F3 | 미해결 | 제품별 비교가 없음 |\n")
    found = review_findings.update(items, again, 2, new)
    assert [i["status"] for i in found["items"]] == ["resolved", "resolved", "open"]
    relisted = review_findings.update(items, again + "\n" + head + "| 치명 | 계산 | 달성률 식이 빠졌다 | 식을 넣는다 |\n", 2, new)
    assert relisted["items"][1]["status"] == "resolved" and len(relisted["items"]) == 3  # 고친 문구가 글에 있는데 다시 적었다
    assert review_findings.changes("같다", "같다") == "" == review_findings.changes(None, "x")


def _review_run(conn, second):
    stages = [("요구사항", {"is_requirements_source": True}), ("작성", {"is_primary_deliverable": True}),
              ("검토", {"back": "작성", "gate_ids": ["A"], "min_gate_pass_ratio": 0.5})]
    return _run(conn, stages, {"요구사항": "R1 배경", "작성": [BODY, BODY.replace("실제", "고친")], "검토": [FIRST, second]})


def test_a_new_minor_complaint_does_not_send_the_work_back_again(client_and_conn):
    """#24 — 1차 지적을 다 고쳤는데 2차 검토가 새 지적으로 반려해 사람 결재까지 갔다."""
    _client, conn = client_and_conn
    run, _task, seen = _review_run(conn, "## 판정\n보완 요청\n" + CONFIRM.format(f1="해결") + NEW.format(sev="중요"))
    assert "[고칠 지적" in seen["작성"][1] and "F1 [치명]" in seen["작성"][1]   # 고칠 사람이 목록을 받는다
    assert "지난 지적이 해결됐는지" in seen["검토"][1] and "지난 지적이 해결됐는지" not in seen["검토"][0]
    assert conn.execute("SELECT status FROM pipeline_runs WHERE id = ?", (run,)).fetchone()[0] == "completed"
    row = conn.execute("SELECT id, gate_scores FROM pipeline_run_stages WHERE pipeline_run_id = ? ORDER BY id DESC LIMIT 1", (run,)).fetchone()
    scores = json.loads(row["gate_scores"])
    assert [i["status"] for i in scores["review_findings"]["items"]] == ["resolved", "resolved", "open"]
    assert scores["review_verdict"]["verdict"] == "조건부 승인" and "마일스톤" in scores["review_verdict"]["note"]


def test_an_unfixed_critical_finding_goes_to_a_person(client_and_conn):
    _client, conn = client_and_conn
    run, _task, _seen = _review_run(conn, "## 판정\n승인\n" + CONFIRM.format(f1="미해결"))
    assert conn.execute("SELECT status FROM pipeline_runs WHERE id = ?", (run,)).fetchone()[0] != "completed"
    row = conn.execute("SELECT id FROM pipeline_run_stages WHERE pipeline_run_id = ? ORDER BY id DESC LIMIT 1", (run,)).fetchone()
    assert any("F1(치명): 손익 계산이 빠져 있다" in a for a in approval_assist.brief_for_run_stage(conn, row["id"])["attention"])


# ---------------------------------------------------------------- 결과물별 검사

def test_tables_in_code_blocks_are_ignored():
    assert md_tables.parse("```\n| a | b |\n|---|---|\n| 1 | 2 |\n```") == []


@pytest.mark.parametrize("table, expected", [
    ("| 항목 | 금액 |\n|---|---|\n| 인건비 | 3억 |\n| 서버 | 1.5억 |\n| 합계 | 6억 |", "합계가 맞지 않습니다"),
    ("| 항목 | 금액 |\n|---|---|\n| 인건비 | 3억 |\n| 서버 | 1.5억 |\n| **합계** | **4.5억** |", None),
    ("| 항목 | 금액 |\n|---|---|\n| 인건비 | 1,200만 원 |\n| 서버 | 0.5억 원 |\n| 합계 | 6,200만 원 |", None),          # 단위가 섞여도
    ("| 항목 | 금액 |\n|---|---|\n| 인건비 | 협의 |\n| 서버 | 2억 |\n| 합계 | 6억 |", None),                            # 모르는 칸이 있으면 안 본다
    ("| 항목 | 금액 |\n|---|---|\n| A | 1억 |\n| B | 2억 |\n| 소계 | 3억 |\n| C | 4억 |\n| 합계 | 7억 |", None),
    ("| 항목 | 단가 |\n|---|---|\n| A | 10 |\n| B | 20 |\n| 합계 | 99 |", None),                                      # 더하는 열이 아니다
    ("| 항목 | 목표 | 실적 | 달성률 |\n|---|---|---|---|\n| 매출 | 100억 | 80억 | 90% |", "달성률이 맞지 않습니다"),
    ("| 항목 | 목표 | 실적 | 달성률 |\n|---|---|---|---|\n| 매출 | 100억 | 80억 | 80% |", None),
    ("| 항목 | 2분기 | 3분기 | 증감률 |\n|---|---|---|---|\n| 매출 | 100억 | 120억 | 35% |", "증감률이 맞지 않습니다"),
    ("| 항목 | 2분기 | 3분기 | 증감률 |\n|---|---|---|---|\n| 매출 | 100억 | 80억 | △20% |", None),
])
def test_tables_are_recalculated(table, expected):
    found = table_checks.problems(table)
    assert (found == []) if expected is None else expected in found[0], found


def test_headings_without_content_do_not_pass():
    text = "# 기획서\n\n## 배경\n\n## 시장\n\n[확인 필요]\n\n## 제품\n\n## 재무\n\n" + "내용이 있는 절입니다. " * 5
    assert doc_checks.empty_sections(text) == ["배경", "시장", "제품"]
    assert any("제목만 있고" in p for p in doc_checks.problems(text))
    assert doc_checks.empty_sections("### AA\n\n# 설계\n\n" + "글 " * 30 + "\n\n## 절\n\n### 하위\n\n" + "글 " * 30) == []


def test_research_must_show_up_in_the_document():
    research = "KPMG Gartner McKinsey Capgemini Menlo Microsoft Bedrock Gemini Foundry 조사"
    long = "도입이 늘고 있습니다. " * 300
    assert any("조사한 자료" in p for p in doc_checks.problems(long, "기획서", materials=[research]))
    assert doc_checks.problems(long + "KPMG Gartner McKinsey 근거", "기획서", materials=[research]) == []
    assert doc_checks.problems("짧은 제안 메일입니다.", "메일", materials=[research]) == []


def test_checker_findings_reach_the_writer(client_and_conn):
    _client, conn = client_and_conn
    stage = conn.execute("SELECT * FROM pipeline_stages WHERE name = '공고·면접 설계'").fetchone()
    found = checker_crosscheck.stage_problems(conn, stage, "## 채용 공고\n\n용모 단정한 20대 여성 우대\n", {})
    assert found and all(f.startswith("채용 공고 점검기가 찾은") for f in found)
    quotes = {"quote_grounding": {"passed": False, "not_measured": False, "unsupported": [{"text": "제9조 손해배상"}]}}
    assert "원문에 없는 문구" in checker_crosscheck.stage_problems(conn, conn.execute("SELECT * FROM pipeline_stages WHERE name = '작성'").fetchone(),
                                                           "글", quotes)[0]


def test_the_reviewer_is_told_which_numbers_do_not_add_up():
    facts = stage_checks.execution_facts({"numeric_grounding": {"passed": False, "unsupported": [{"text": "13.8%"}]}})
    assert "다시 계산되지 않는 값 — 13.8%" in facts


def test_the_reviewer_is_told_which_requested_figures_are_gone():
    """모델 비교 — 제품별 매출 절을 통째로 뺐는데 검토 AI가 "모두 충족"이라고 승인했다."""
    request = "매출 2분기 100억 원, 3분기 120억 원. 제품별 A 70억, B 30억 원, C 20억 원. 1,200명 대상, 12월 1일"
    assert stage_checks.missing_figures(request, "매출 100억 → **120억 원**, A 70억. 1200명. 12월 1일") == ["30억 원", "20억 원"]
    assert stage_checks.missing_figures(request, "130억, 2.30억, 100억 120억 70억 20억 1200명 12월 1일") == ["30억 원"]  # 130억은 30억이 아니다
    assert stage_checks.missing_figures(None, "x") == []


def test_the_code_reviewer_is_told_about_xss_and_unguarded_api_candidates(client_and_conn):
    """제안 C3(2026-12-25) — 브라우저 실행으로는 못 잡는 두 패턴(XSS 속성 주입, 가드 없는 브라우저
    API)을 "코드 검증" 단계 컨텍스트에 자동으로 끼워 넣는다."""
    _client, conn = client_and_conn
    admin = conn.execute("SELECT id FROM users WHERE username = 'admin1'").fetchone()[0]
    impl = conn.execute(
        "SELECT ps.* FROM pipeline_stages ps JOIN pipeline_templates pt ON pt.id = ps.pipeline_template_id "
        "WHERE pt.name = '소프트웨어 개발 파이프라인' AND ps.name = '구현'").fetchone()
    review = conn.execute(
        "SELECT ps.* FROM pipeline_stages ps JOIN pipeline_templates pt ON pt.id = ps.pipeline_template_id "
        "WHERE pt.name = '소프트웨어 개발 파이프라인' AND ps.name = '코드 검증'").fetchone()
    brief = conn.execute("INSERT INTO briefs (submitted_by, raw_text) VALUES (?, '요청')", (admin,)).lastrowid
    task = conn.execute("INSERT INTO tasks (brief_id, role_name) VALUES (?, '풀스택 개발자')", (brief,)).lastrowid
    run = conn.execute("INSERT INTO pipeline_runs (pipeline_template_id, task_id, actor_id, status) VALUES (?, ?, ?, 'running')",
                       (impl["pipeline_template_id"], task, admin)).lastrowid
    code = 'checkbox.setAttribute("aria-label", "표시: " + todo.text); const id = crypto.randomUUID();'
    conn.execute("INSERT INTO pipeline_run_stages (pipeline_run_id, stage_id, status, output, gate_scores) "
                "VALUES (?, ?, 'passed', ?, '{}')", (run, impl["id"], code))
    conn.commit()
    ctx = stage_checks.context(conn, run, review, "")
    assert "XSS" in ctx and "setAttribute" in ctx
    assert "crypto.randomUUID" in ctx


def test_the_reviewer_is_told_which_written_figures_are_not_in_the_source():
    """제안 C1(2026-12-25) — 결과물에만 있고 자료엔 없는 수치를 검토자에게 미리 알린다. 자료에 있거나
    '(제안)'·'(가정)'·'(추정)'로 스스로 표시한 것은 걸리지 않는다(오탐 줄이기)."""
    source = "요청: 매출 2분기 100억 원. 1,200명 대상."
    assert stage_checks.unverified_figures(source, "매출 100억 원, 신규 매출 30억 원 전망") == ["30억 원"]
    assert stage_checks.unverified_figures(source, "매출 100억 원, 신규 매출 30억 원(추정) 전망") == []
    assert stage_checks.unverified_figures(source, "비교 사례 86.8%(가정) — 바로양식 [2]") == []
    assert stage_checks.unverified_figures(source, "1,200명 대상, 100억 원") == []
    assert stage_checks.unverified_figures("", "x") == []


# ---------------------------------------------------------------- 역할 카드

def test_every_default_agent_has_a_role_card(client_and_conn):
    _client, conn = client_and_conn
    rows = conn.execute("SELECT * FROM agent_pool WHERE framework = 'tools'").fetchall()
    assert len(rows) >= 39 and [r["role_name"] for r in rows if not r["goal"]] == []
    assert all(r["backstory"].startswith("하지 말 것 — ") and "끝난 것이다" in r["goal"] for r in rows)


def test_upgrading_fills_only_untouched_agents():
    conn = db.get_connection(":memory:")
    db.init_schema(conn)
    conn.execute("UPDATE agent_pool SET goal = NULL, backstory = NULL, expected_output = NULL")
    conn.execute("UPDATE agent_pool SET goal = '우리 회사 방식' WHERE role_name = 'PM'")
    conn.execute("PRAGMA user_version = 14")
    db.init_schema(conn)
    rows = {r["role_name"]: r for r in conn.execute("SELECT * FROM agent_pool")}
    assert (rows["PM"]["goal"], rows["PM"]["backstory"]) == ("우리 회사 방식", None)
    assert rows["문서 검토자"]["goal"] == role_cards.card("문서 검토자")["goal"]
    conn.execute("UPDATE agent_pool SET goal = '', backstory = '', expected_output = '' WHERE role_name = '문서 검토자'")
    db.init_schema(conn)  # 관리자가 나중에 비운 것은 다시 채우지 않는다
    assert conn.execute("SELECT goal FROM agent_pool WHERE role_name = '문서 검토자'").fetchone()[0] == ""
    assert schema_versions.current_version(conn) == schema_versions.latest_version()
