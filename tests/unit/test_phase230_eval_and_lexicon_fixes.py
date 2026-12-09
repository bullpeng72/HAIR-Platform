"""실행 결과 품질 점검 후속(2026-12-01):
4) 사전에 없는 낱말("건건비")이 참고 배지만 달고 최종 보고서에 남았다 — 짧은 교정 호출로 사전 낱말로만 바꾼다.
5) 로컬 모델 대화 답(15~35초)이 클라우드 기준 30초 응답 시간 SLA에 걸려 Gate C·D가 늘 미달 — 로컬 전용 실행은 재지 않는다.
6) Gate A "응답 관련성"이 질문 대신 역할 이름("대화 참여자")과 비교돼 정답인 짧은 답이 0.62(경고) — 실제 질문과 견준다."""

from __future__ import annotations

import time

import pytest

from hair_platform import agent_evaluation, audit_labels, evaluation_config, korean_lexicon

KB_REQUEST = "서울로 1박 2일 국내 출장을 가면 일비 합계와 숙박비 상한은 각각 얼마야?"
KB_ANSWER = (
    "## 답변\n\n**핵심: 일비 합계 6만 원, 숙박비 상한 12만 원**\n\n"
    "- **일비 합계:** 국내 출장 일비는 하루 3만 원이며, 1박 2일은 2일 체류이므로 2 × 3만 원 = **6만 원**이다.\n"
    "- **숙박비 상한:** 서울 지역 숙박비 상한은 1박 12만 원이며, 1박 2일 국내 출장은 숙박 1박이므로 상한액은 **12만 원**이다.\n\n"
    "**한 줄 요약:** 서울 1박 2일 국내 출장은 일비 6만 원, 숙박비 상한 12만 원이다."
)


# ---------------------------------------------------------------- 6) Gate A 관련성

def test_gate_a_compares_with_the_real_question():
    by_role = agent_evaluation.run_and_score("대화 참여자", lambda: KB_ANSWER)
    by_request = agent_evaluation.run_and_score("대화 참여자", lambda: KB_ANSWER, request=KB_REQUEST)
    # 관련성 0 → 0.5(질문 낱말 절반이 답에 있음) — Gate A에서 0.6×½×0.5 = 0.15 오른다. 길이로 재는 완전성(150낱말
    # 기준)은 SDK 쪽 휴리스틱이라 그대로다(실측 답 109낱말은 0.62 → 0.77로 통과).
    # 2026-12-09(평가 도구 1.5): 요청 없이는 역할 이름과 견주지 않는다 — A를 "측정 안 함"으로 둔다
    assert by_role["gate_scores"]["A"].get("not_measured") is True
    assert by_request["gate_scores"]["A"]["score"] is not None


def test_conversation_and_agent_test_paths_pass_the_request():
    from pathlib import Path

    src = Path(agent_evaluation.__file__).parent
    jobs = (src / "conversation_jobs.py").read_text()
    # 2026-12-08 — 짧은 후속 지시면 앞 요청과 함께 견준다(`_eval_request`). 요청은 그대로 넘긴다.
    assert "request=_eval_request(conn, conversation_id, question)" in jobs
    assert 'request=_eval_request(conn, conversation_id, last_human["content"] if last_human else None)' in jobs
    assert 'request=case["prompt"]' in (src / "agent_tests.py").read_text()


# ---------------------------------------------------------------- 5) 로컬 모델 응답 시간

def test_local_only_runs_do_not_measure_response_time(monkeypatch):
    monkeypatch.setattr(evaluation_config, "get", lambda conn=None: {**evaluation_config.DEFAULTS, "overrides": []})
    assert agent_evaluation._local_only_unmeasured([("ollama", "a"), ("ollama", "b")]) is True
    assert agent_evaluation._local_only_unmeasured([("ollama", "a"), ("openai", "b")]) is False  # 섞이면 잰다
    assert agent_evaluation._local_only_unmeasured([("openai", "b")]) is False
    assert agent_evaluation._local_only_unmeasured([]) is False


def test_admin_ollama_override_for_c_or_d_keeps_measuring(monkeypatch):
    cfg = {**evaluation_config.DEFAULTS, "overrides": [{"provider": "ollama", "gates": {"D": 0.3}}]}
    monkeypatch.setattr(evaluation_config, "get", lambda conn=None: cfg)
    assert agent_evaluation._local_only_unmeasured([("ollama", "a")]) is False


def test_local_run_measures_c_and_d_against_the_local_model_target(monkeypatch):
    # 2026-12-07(Agent-Evaluator 1.2): 예전엔 로컬 모델 실행의 C·D를 아예 재지 않았다. 이제 SDK의 응답 시간 등급
    # `local_model`(p95 60초·p99 120초)로 잰다 — 빠른 답은 그대로 측정·통과한다.
    monkeypatch.setattr(agent_evaluation, "_local_only_unmeasured", lambda calls: True)
    # 0초로 기록되면 D는 잴 신호가 없다 — 실제 호출처럼 시간이 걸리게(평가 도구 1.3.0부터 점검은 호출 밖에서 돈다)
    scores = agent_evaluation.run_and_score("r", lambda: (time.sleep(0.02), KB_ANSWER)[1], request=KB_REQUEST)["gate_scores"]
    for gid in ("C", "D"):
        assert scores[gid]["status"] != "not_measured", scores[gid]
    # 등급 선택은 평가 도구 1.3.2 `sla_class_for_run`(이 플랫폼은 로컬 여부·여러 단계 여부만 넘긴다)
    from agent_evaluator.task_transforms import sla_class_for_run

    assert sla_class_for_run(local_only=True, plain_class=None) == "local_model"
    assert sla_class_for_run(multi_step=True, plain_class=None) == "long_running"
    assert sla_class_for_run(calls=1, plain_class=None) is None  # 그 밖은 평가 기준 화면의 SLA 그대로


# ---------------------------------------------------------------- 4) 낱말 교정

needs_kiwi = pytest.mark.skipif(not korean_lexicon.available(), reason="kiwipiepy 미설치")
REPORT = (
    "3분기 영업이익 1.8억 원은 전분기 1.5억 원 대비 0.3억 원 증가였다. 다만 매출 대비 이익률 개선 여부는 전분기 매출이 "
    "없어 산출할 수 없으므로 전분기 데이터 확보 전까지 미확정이다. 비용 항목(건건비·마케팅비·원가) 세부 데이터가 없어 "
    "개선 원인을 특정하지 못했다. 신규 고객 확보가 부진했으므로 세일즈 파이프라인과 전환율을 확인해 검증해야 한다."
)


@needs_kiwi
def test_odd_word_is_replaced_with_a_dictionary_word(monkeypatch):
    monkeypatch.setattr(korean_lexicon, "enabled", lambda: True)  # 앞 테스트가 바꾼 결과물 언어와 무관하게
    seen = {}

    def call(system, prompt):
        seen["prompt"] = prompt
        return '설명 없이: {"건건비": "인건비"}'

    fixed, changes = korean_lexicon.repair_words(REPORT, None, call)
    assert "건건비" in seen["prompt"] and "문맥" in seen["prompt"]
    assert "인건비·마케팅비" in fixed and "건건비" not in fixed
    assert changes == [{"from": "건건비", "to": "인건비", "count": 1}]


@needs_kiwi
def test_bad_or_invented_replacements_are_ignored(monkeypatch):
    monkeypatch.setattr(korean_lexicon, "enabled", lambda: True)
    for answer in ('{"건건비": "건겅비"}', '{"건건비": null}', "모르겠습니다", '{"다른말": "인건비"}', '["인건비"]'):
        fixed, changes = korean_lexicon.repair_words(REPORT, None, lambda s, p, a=answer: a)
        assert fixed == REPORT and changes == [], answer


def test_no_model_call_when_nothing_is_flagged(monkeypatch):
    monkeypatch.setattr(korean_lexicon, "enabled", lambda: True)
    monkeypatch.setattr(korean_lexicon, "odd_words", lambda text, evidence=None: [])
    called = []
    fixed, changes = korean_lexicon.repair_words("정상 문장", None, lambda s, p: called.append(1) or "{}")
    assert (fixed, changes, called) == ("정상 문장", [], [])


def test_repair_is_labelled_in_activity_log():
    assert "낱말" in audit_labels.action_label("lexicon_repaired")


def test_stage_word_repair_records_audit(client_and_conn, monkeypatch):
    from hair_platform import language_qa, pipeline_runtime

    _, conn = client_and_conn
    admin = conn.execute("SELECT id FROM users WHERE username = 'admin1'").fetchone()[0]
    monkeypatch.setattr(language_qa, "helper_target", lambda p, m: ("ollama", "m"))
    monkeypatch.setattr(language_qa, "_call", lambda p, m, system, prompt: '{"건건비": "인건비"}')
    monkeypatch.setattr(korean_lexicon, "odd_words",
                        lambda text, evidence=None: [{"word": "건건비", "context": "(건건비·마케팅비"}])
    monkeypatch.setattr(korean_lexicon, "_known", lambda w: w == "인건비")
    out = pipeline_runtime.repair_stage_language(conn, "비용(건건비·마케팅비)", "ollama", "m", admin, None)
    assert out == "비용(인건비·마케팅비)"
    row = conn.execute("SELECT after_value FROM audit_log WHERE action = 'lexicon_repaired'").fetchone()
    assert row is not None and "인건비" in row[0]
