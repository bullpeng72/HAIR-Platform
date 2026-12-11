"""결과물 검증(2026-12-10, 파이프라인 #21·#23) — 실행해 보고 찾은 고장은 막고, 검토하지 않은 검토는 통과시키지 않고, 시험
단계가 찾은 문제는 구현으로 돌려보내고, 1단계에서 AI가 물은 것에 답할 수 있다."""

from __future__ import annotations

import json
from unittest.mock import patch

import pytest

from hair_platform import approval_assist, execution_graph, schema_versions, stage_checks
from hair_platform import pipeline_runtime as pr

CODE = "```html\n<!DOCTYPE html><html><body><canvas></canvas><script>\n" + "\n".join(f"let a{i} = {i};" for i in range(20)) \
    + "\n</script></body></html>\n```"


def _uid(conn, name="admin1"):
    return conn.execute("SELECT id FROM users WHERE username = ?", (name,)).fetchone()[0]


# ---------------------------------------------------------------- 실행해 본 결과

def _browser(**kw):
    return {"score": 0.0, "status": "fail", "passed": False, "not_measured": False, "blocked_count": 0, "problems": [], "errors": [],
            "reason": "", **kw}


def test_a_game_that_does_not_work_is_not_runnable_and_says_why():
    g = {"deliverable_runnable": {"score": 1.0, "status": "pass", "passed": True, "not_measured": False, "reasons": []},
         "browser_execution": _browser(problems=["'시작' 버튼을 눌러도 화면이 바뀌지 않습니다"])}
    pr._merge_browser_result(g)
    assert g["deliverable_runnable"]["passed"] is False
    assert "'시작' 버튼을 눌러도" in pr._gate_failure_summary(g)  # 개발자가 무엇을 고칠지 안다


@pytest.mark.parametrize("browser", [
    {"not_measured": True, "passed": True},                         # 브라우저가 없는 환경
    _browser(passed=True),                                          # 문제 없음
    _browser(blocked_count=2, errors=["Chart is not defined"]),     # 막은 외부 스크립트 탓일 수 있다
])
def test_browser_result_does_not_block_without_a_clear_problem(browser):
    g = {"deliverable_runnable": {"score": 1.0, "status": "pass", "passed": True, "reasons": []}, "browser_execution": browser}
    pr._merge_browser_result(g)
    assert g["deliverable_runnable"]["passed"] is True


# ---------------------------------------------------------------- 검토다운 검토

@pytest.mark.parametrize("text, verdict", [
    ("## 판정\n승인 — 좋음", "승인"), ("## 1. 최종 판정 — 보완 요청", "보완 요청"), ("**판정**: 승인", "승인"),
    ("### 판정 결과: 보완 요청(2건)", "보완 요청"), ("- 종합 판정: 승인", "승인"),
    ("| 판정 | 승인 |", None), ("## 판정 기준\n승인 조건은 다음과 같다", None), ("## 결론\n통과", None),
])
def test_verdicts_are_read_in_common_shapes(text, verdict):
    assert pr.review_verdict(text)["verdict"] == verdict


def test_relay_reads_the_last_persons_verdict():
    text = "## 판정\n승인 — 시험 계획 완성\n\n### QA\n## 판정\n보완 요청 — 패들이 안 보임"
    assert pr.review_verdict(text)["verdict"] == "승인" and pr.review_verdict(text, last=True)["verdict"] == "보완 요청"


@pytest.mark.parametrize("text", ["**전체: 41건 통과, 0건 실패**", "TC-05~09 12개 모두 통과", "모든 단위 테스트 통과했습니다", "12 passed in 3s"])
def test_unrun_tests_cannot_be_claimed(text):
    claim = stage_checks.claimed_tests(text, {"test_execution": {"not_measured": True}})
    assert claim is not None and "실행 필요" in claim["reason"]
    assert stage_checks.claimed_tests(text, {"test_execution": {"not_measured": False, "passed": True}}) is None


@pytest.mark.parametrize("text", ["41건 통과해야 합니다", "5개 통과 시 승인", "실행 필요 — 아직 돌리지 않음", "0건 통과",
                                  "```js\nconsole.log(`${passed} 통과, 3건 통과`)\n```"])
def test_plans_and_code_are_not_claims(text):
    assert stage_checks.claimed_tests(text, {}) is None


def test_review_itself_failed_only_when_the_review_is_the_problem():
    missing = {"review_verdict": {"not_measured": True, "missing": True, "passed": False}}
    assert pr.review_itself_failed(missing) is True
    assert pr.review_itself_failed({**missing, "requirements_traceability": {"status": "fail"}}) is False  # 빠진 요구사항을 짚었다
    assert pr.review_itself_failed({"review_verdict": {"passed": False, "verdict": "보완 요청"},
                                    "claimed_tests": {"status": "fail"}}) is False
    assert pr.review_itself_failed({"review_verdict": {"passed": True}, "claimed_tests": {"status": "fail"}}) is True


# ---------------------------------------------------------------- 흐름

def _dev_pipeline(conn, *, relay=False, qa_retry=2):
    admin = _uid(conn)
    tid = pr.create_pipeline_template(conn, admin, "개발")
    pr.add_stage(conn, admin, tid, "요구분석", "single", [("기획서 작성자", "")], is_requirements_source=True)
    impl = pr.add_stage(conn, admin, tid, "구현", "single", [("풀스택 개발자", "")], is_primary_deliverable=True,
                        output_content_type="code")
    agents = [("문서 검토자", "계획"), ("QA 기능테스터", "시험")] if relay else [("QA 기능테스터", "")]
    pr.add_stage(conn, admin, tid, "검증", "sequential_relay" if relay else "single", agents, gate_ids=["A"],
                 min_gate_pass_ratio=0.5, max_retry=qa_retry, on_fail_return_stage_id=impl)
    brief = conn.execute("INSERT INTO briefs (submitted_by, raw_text) VALUES (?, '벽돌깨기')", (admin,)).lastrowid
    task = conn.execute("INSERT INTO tasks (brief_id, role_name) VALUES (?, 'x')", (brief,)).lastrowid
    conn.commit()
    return admin, tid, task


def _drive(conn, admin, tid, task, reviews):
    """가짜 AI로 파이프라인을 돌린다 — 검증 단계는 `reviews`를 차례로 낸다. (역할, 받은 글, 인자) 목록을 돌려준다."""
    roles = {r[0]: r[1] for r in conn.execute("SELECT id, role_name FROM agent_pool")}
    calls: list[tuple[str, str, dict]] = []
    queue = list(reviews)

    def fake(conn_, agent_ids, descriptions, actor_id, **kw):
        role = roles[agent_ids[-1]]
        calls.append((role, descriptions[-1], {**kw, "all": descriptions}))
        output = queue.pop(0) if role == "QA 기능테스터" else (CODE if role == "풀스택 개발자" else "## 요구사항\nSPEC-001 시작한다")
        return {"final_output": output, "agents": [{"agent_id": agent_ids[-1], "role_name": role, "name": None, "output": output}],
                "gate_scores": {"A": {"score": 0.9, "passed": True}}, "tcr": 90.0, "delegations": []}

    with patch("hair_platform.team_runtime.run", side_effect=fake):
        run = pr.start_pipeline_run(conn, admin, tid, task)
        execution_graph.continue_pipeline_graph_job(conn, run, admin)
    return run, calls


def test_a_review_without_a_verdict_is_redone_not_sent_back(client_and_conn):
    """#21 코드 검증 2차 — 검토 대신 코드를 그대로 냈는데 통과했다."""
    _client, conn = client_and_conn
    admin, tid, task = _dev_pipeline(conn)
    _run, calls = _drive(conn, admin, tid, task, [CODE, "## 판정\n승인 — 요구사항 충족"])
    assert [c[0] for c in calls] == ["기획서 작성자", "풀스택 개발자", "QA 기능테스터", "QA 기능테스터"]
    assert "'## 판정'이 없습니다" in calls[3][1]
    assert calls[3][2].get("self_review") is False and "마지막 자동 재시도" not in calls[3][1]  # 다시 쓰라는 지시를 붙이지 않는다


def test_problems_found_by_qa_go_back_to_the_developer(client_and_conn):
    _client, conn = client_and_conn
    admin, tid, task = _dev_pipeline(conn)
    _run, calls = _drive(conn, admin, tid, task, ["## 판정\n보완 요청 — 패들이 안 보임", "## 판정\n승인 — 고쳐짐"])
    assert [c[0] for c in calls] == ["기획서 작성자", "풀스택 개발자", "QA 기능테스터", "풀스택 개발자", "QA 기능테스터"]
    assert "패들이 안 보임" in calls[3][1]


def test_claimed_tests_are_sent_back_to_qa(client_and_conn):
    _client, conn = client_and_conn
    admin, tid, task = _dev_pipeline(conn)
    run, calls = _drive(conn, admin, tid, task, ["## 판정\n승인 — 41건 통과", "## 판정\n승인 — 코드로 확인, 시험은 실행 필요"])
    assert [c[0] for c in calls][2:] == ["QA 기능테스터", "QA 기능테스터"]
    first = conn.execute("SELECT gate_scores FROM pipeline_run_stages WHERE pipeline_run_id = ? ORDER BY id LIMIT 1 OFFSET 2",
                         (run,)).fetchone()[0]
    assert json.loads(first)["claimed_tests"]["passed"] is False


def test_a_review_that_never_reviews_reaches_a_person(client_and_conn):
    _client, conn = client_and_conn
    admin, tid, task = _dev_pipeline(conn)
    run, _calls = _drive(conn, admin, tid, task, [CODE, CODE])
    assert conn.execute("SELECT status FROM pipeline_runs WHERE id = ?", (run,)).fetchone()[0] == "paused_for_approval"


def test_reviewers_get_requirements_the_work_and_the_facts(client_and_conn):
    _client, conn = client_and_conn
    admin, tid, task = _dev_pipeline(conn, relay=True)
    _run, calls = _drive(conn, admin, tid, task, ["## 판정\n승인"])
    plan, qa = calls[2][2]["all"]
    for text in (plan, qa):
        assert "SPEC-001 시작한다" in text and "let a19 = 19" in text and "플랫폼이 실제로 실행해 본 결과" in text
        assert text.count("let a19 = 19") == 1  # 같은 결과물을 두 번 싣지 않는다
    assert "[판정 형식]" in qa and "[판정 형식]" not in plan  # 판정은 마지막 사람만


def test_facts_tell_what_was_really_run():
    facts = stage_checks.execution_facts({"browser_execution": _browser(reason="시작 버튼이 안 됨", played=["start"]),
                                          "test_execution": {"not_measured": True, "reason": "Docker 없음"}})
    assert "실패 — 시작 버튼이 안 됨" in facts and "하지 않음 — Docker 없음" in facts


def test_old_pipelines_get_the_return_stage_once(client_and_conn):
    _client, conn = client_and_conn
    rows = dict(conn.execute("SELECT s.name, t.name FROM pipeline_stages s LEFT JOIN pipeline_stages t ON t.id = s.on_fail_return_stage_id "
                             "WHERE s.pipeline_template_id = (SELECT id FROM pipeline_templates WHERE name = '소프트웨어 개발 파이프라인')"))
    assert rows["QA 기능테스트"] == "구현" and rows["품질 관리 최종 판정"] == "구현"
    other = conn.execute("SELECT id FROM pipeline_stages WHERE name = '설계'").fetchone()[0]
    conn.execute("UPDATE pipeline_stages SET on_fail_return_stage_id = ? WHERE name = 'QA 기능테스트'", (other,))
    schema_versions._v12_qa_returns_to_implementation(conn)  # 관리자가 정한 것은 그대로
    assert conn.execute("SELECT on_fail_return_stage_id FROM pipeline_stages WHERE name = 'QA 기능테스트'").fetchone()[0] == other


# ---------------------------------------------------------------- 1단계의 질문

RUN23 = """## 요구사항
| R1 | RFP 분석 |

## 확인 필요

1. 실제 RFP 문서를 어디서 확인할 수 있는가?
2. **Hair-Platform**의 구체적 범위가 무엇인가?

## 끝
- 무관한 목록
"""
RUN21 = """## [NEEDS CLARIFICATION] — 미해결 항목

| 항목 | 미해결 사유 | 제안 |
|------|---|---|
| **생명 초기값** | 미지정 | 3으로 확정 |

---

## EARS 점검
| 결과 | 준수 |
"""


def test_open_questions_are_found_in_lists_and_tables():
    assert stage_checks.open_questions(RUN23) == ["실제 RFP 문서를 어디서 확인할 수 있는가?", "Hair-Platform의 구체적 범위가 무엇인가?"]
    assert stage_checks.open_questions(RUN21) == ["생명 초기값 — 미지정 — 3으로 확정"]
    assert stage_checks.open_questions("## 확인 필요\n- 없음\n") == [] and stage_checks.open_questions(None) == []


def test_answers_given_at_approval_reach_the_next_stage(client_and_conn):
    client, conn = client_and_conn
    admin, tid, task = _dev_pipeline(conn)
    run = pr.start_pipeline_run(conn, _uid(conn, "member1"), tid, task)
    stage = conn.execute("SELECT id FROM pipeline_stages WHERE pipeline_template_id = ? AND seq_order = 1", (tid,)).fetchone()[0]
    rs = conn.execute("INSERT INTO pipeline_run_stages (pipeline_run_id, stage_id, attempt, status, output) VALUES (?, ?, 1, 'passed', ?)",
                      (run, stage, RUN23)).lastrowid
    approval = conn.execute("INSERT INTO approvals (requested_by, subject_type, subject_id, status) VALUES (?, 'pipeline_run_stage', ?, "
                            "'pending')", (_uid(conn, "member1"), rs)).lastrowid
    conn.commit()
    question = approval_assist.brief_for_approval(conn, approval)["open_questions"][1]
    body = {"answers": [{"question": question, "answer": "사람·AI 협업 플랫폼"}, {"question": "x", "answer": "  "}]}

    def login(name):
        token = client.post("/login", json={"username": name + "1", "password": name + "pass"}).json()["token"]
        client.headers["Authorization"] = "Bearer " + token

    login("viewer")
    assert client.post(f"/api/approvals/{approval}/answers", json=body).status_code == 403
    login("admin")
    r = client.post(f"/api/approvals/{approval}/answers", json=body)
    assert r.status_code == 200, r.text
    output = conn.execute("SELECT output FROM pipeline_run_stages WHERE id = ?", (rs,)).fetchone()[0]
    assert output.startswith(RUN23.rstrip()[:50]) and "사람·AI 협업 플랫폼" in output and "**x**" not in output
    assert approval_assist.brief_for_approval(conn, approval)["open_questions"] == []  # 답한 뒤에는 다시 묻지 않는다
    assert client.post("/api/approvals/999999/answers", json=body).status_code == 404
    assert admin
