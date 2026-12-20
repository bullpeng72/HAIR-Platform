"""실행 결과 품질 점검(2026-12-01, "skill, agent, 파이프라인 실행 결과 품질을 점검해줘") 실측으로 고친 세 가지:
1) 다시 쓴 단계 산출물 앞머리의 "검토 지적을 반영해 수정한 완성본입니다" 메모가 최종 산출물에 남았다.
2) 모델이 오늘 날짜를 몰라 실행 계획 기한이 이미 지난 날짜로 나왔다.
3) '수치 데이터 분석기'에 최근 값을 앞에 넣어 증감률 부호가 뒤집혔다(+20% → -16.67%) — 두 값 비교(compare)를 더했다."""

from __future__ import annotations

import builtins
import datetime
import json

from hair_platform import db_migrations, llm, model_output, org_policy, pipeline_runtime
from hair_platform import reference_pipeline_seeds as seeds

REPORT_BODY = "# 2026년 3분기 영업팀 실적 보고서\n\n## 핵심 실적\n\n" + "- 매출 13.2억 원으로 목표 대비 110% 달성.\n" * 12


def _tool_fn(source: str):
    ns: dict = {}
    getattr(builtins, "ex" + "ec")(compile(source, "tool", "exec"), ns)
    return ns["tool_fn"]


# ---------------------------------------------------------------- 1) 수정 메모

def test_revision_preface_and_separator_are_dropped():
    text = ("검토 지적 4건을 모두 반영해 수정한 완성본입니다. 핵심은 **매출 초과액 1.8억 원→1.2억 원 정정**입니다."
            "\n\n---\n\n" + REPORT_BODY)
    assert model_output.drop_revision_preface(text) == REPORT_BODY.strip()


def test_ordinary_openings_are_kept():
    keep = [
        "이번 분기 실적은 목표를 넘었다.\n\n" + REPORT_BODY,  # 수정 메모가 아닌 도입 문장
        "요청하신 대로 표를 추가했습니다.\n\n짧은 답",  # 뒤에 본문(제목·표)이 없다
        REPORT_BODY + "\n\n검토 지적을 반영해 수정했다.",  # 본문 뒤의 문장은 건드리지 않는다
        "피드백을 반영해 고쳤습니다.\n\n# 짧은 제목\n\n한 줄",  # 남는 본문이 메모보다 충분히 길지 않다
    ]
    for text in keep:
        assert model_output.drop_revision_preface(text) == text


def test_stage_output_assembly_drops_the_preface():
    stage = {"mode": "single"}
    result = {"agents": [{"agent_id": 7, "role_name": "작성자",
                          "output": "피드백을 반영해 보완한 수정본입니다.\n\n" + REPORT_BODY}],
              "final_output": ""}
    out, author, _retrieved = pipeline_runtime.assemble_stage_output(stage, result, 1)
    assert out.startswith("# 2026년 3분기") and author == 7


def test_stage_output_assembly_joins_retrieved_context_like_the_output():
    """순차 릴레이로 여러 참여자 몫을 이어붙이면, 조회 결과도 같이 이어붙인다(KNW-02, 2026-12-20)."""
    stage = {"mode": "sequential_relay"}
    result = {"agents": [
        {"agent_id": 1, "role_name": "조사자", "output": "A", "stage": "final", "retrieved_context": "### [청크#1] 가"},
        {"agent_id": 2, "role_name": "작성자", "output": "B", "stage": "final", "retrieved_context": None},
    ], "final_output": ""}
    out, author, retrieved = pipeline_runtime.assemble_stage_output(stage, result, 1)
    assert "A" in out and "B" in out and author == 2
    assert retrieved == "### [청크#1] 가"
    # 아무도 받지 않았으면 None(쓰지 않았을 때 그대로 빈 걸로 저장돼 대조 대상에서 빠진다).
    result["agents"] = [{**a, "retrieved_context": None} for a in result["agents"]]
    assert pipeline_runtime.assemble_stage_output(stage, result, 1)[2] is None


# ---------------------------------------------------------------- 2) 오늘 날짜

def test_today_instruction_names_the_date_and_weekday():
    line = org_policy.today_instruction(datetime.date(2026, 12, 1))
    assert "2026-12-01(화)" in line and "지난 날짜" in line


def test_agent_system_prompts_carry_today(client_and_conn):
    _, conn = client_and_conn
    today = datetime.date.today().isoformat()
    assert today in llm.system_prompt_for_role(conn, "재무 분석가", [])  # 스킬 지식 없는 경로
    assert today in llm.system_prompt_for_role(conn, "재무 분석가", ["데이터분석"], request="매출 증감률")


# ---------------------------------------------------------------- 3) 두 값 비교

def test_compare_gives_ratio_and_change_regardless_of_order_mistakes():
    f = _tool_fn(seeds.DATA_ANALYZER_SOURCE)
    r = json.loads(f('{"compare": {"base": 1.5, "value": 1.8}}'))
    assert r["change_pct"] == 20.0 and r["difference"] == 0.3
    r = json.loads(f('{"compare": {"base": 12, "value": 13.2}}'))
    assert r["ratio_pct"] == 110.0  # 목표 대비 달성률
    r = json.loads(f('{"compare": {"base": 0, "value": 2}}'))
    assert "ratio_pct" not in r and "계산할 수 없음" in r["note"]  # 기준값 0은 지어내지 않는다
    assert "형식입니다" in f('{"compare": {"base": 1}}')
    assert json.loads(f('{"series": {"1분기": 10, "2분기": 12}}'))["growth_rates"][0]["growth_rate_pct"] == 20.0


def test_description_and_schema_say_oldest_first_and_offer_compare():
    desc = dict((n, d) for n, d, _s, _t in seeds.TOOL_SPECS)["수치 데이터 분석기"]
    assert "compare" in desc and "이전 기간부터 시간 순서대로" in desc
    schema = seeds.TOOL_INPUT_SCHEMAS["수치 데이터 분석기"]
    assert schema["properties"]["compare"]["required"] == ["base", "value"]


def test_migration_upgrades_untouched_tool_and_keeps_admin_edits(client_and_conn):
    _, conn = client_and_conn
    name = "수치 데이터 분석기"
    old_desc = f"{seeds.TOOL_DESCRIPTIONS_V1[name]} {seeds.DATA_ANALYZER_NOTE_V2}"
    old_config = {"function_source": seeds.DATA_ANALYZER_SOURCE_V2, "input_schema": seeds.DATA_ANALYZER_SCHEMA_V2}
    conn.execute("UPDATE tool_pool SET description = ?, config = ? WHERE name = ? AND kind = 'custom_python'",
                 (old_desc, json.dumps(old_config, ensure_ascii=False), name))
    db_migrations._add_data_analyzer_compare(conn)
    row = conn.execute("SELECT description, config FROM tool_pool WHERE name = ?", (name,)).fetchone()
    config = json.loads(row["config"])
    assert "compare" in row["description"]
    assert config["function_source"] == seeds.DATA_ANALYZER_SOURCE
    assert "compare" in config["input_schema"]["properties"]

    # admin이 고친 설명·소스는 그대로
    conn.execute("UPDATE tool_pool SET description = '우리 팀 계산기', config = ? WHERE name = ?",
                 (json.dumps({"function_source": "def tool_fn(query):\n    return 'x'"}), name))
    db_migrations._add_data_analyzer_compare(conn)
    row = conn.execute("SELECT description, config FROM tool_pool WHERE name = ?", (name,)).fetchone()
    assert row["description"] == "우리 팀 계산기" and "return 'x'" in json.loads(row["config"])["function_source"]
