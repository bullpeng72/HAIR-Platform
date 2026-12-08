"""확인할 점 규칙 하나(2026-12-08 — Agent-Evaluator 1.3.3 `findings.check_status`).

화면(`00-core.js`의 `qualityCheckStatus`)·결재 도우미·평가 리포트·보정이 같은 규칙으로 "확인할 점"을 고른다. 예전엔 네 곳에
규칙이 따로 있어 어긋날 수 있었다(결재 도우미는 미달이 아닌 경고 상태도 경고로 봤다). 화면 함수는 브라우저에서 돌아 서버
함수를 부를 수 없으므로, 같은 점검 묶음에 두 규칙을 돌려 결과가 같은지 본다(node가 없으면 건너뜀).
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest
from agent_evaluator.findings import check_status

from hair_platform import approval_assist, evaluation_calibration, evaluation_reports, quality_texts, webui

CORE_JS = Path(__file__).resolve().parents[2] / "src/hair_platform/webui_assets/js/00-core.js"

CHECKS = {
    "gate_fail": {"score": 0.2, "status": "fail", "passed": False},
    "gate_warn_band": {"score": 0.65, "status": "warn", "passed": False},
    "gate_pass": {"score": 0.9, "status": "pass", "passed": True},
    "not_measured": {"score": None, "status": "not_measured", "passed": False, "not_measured": True},
    "numeric_warn": {"score": 0.5, "status": "warn", "passed": False},
    "conditional": {"passed": True, "conditional": True, "note": "표를 고칠 것"},
    "advisory_warn": {"advisory": True, "status": "warn", "passed": True},
    "advisory_ok": {"advisory": True, "status": "pass", "passed": True},
    "passed_with_warning": {"status": "warn", "passed": True},
    "list_value": [1, 2],
    "text_value": "x",
}


def _js_status_fn() -> str:
    src = CORE_JS.read_text(encoding="utf-8")
    m = re.search(r"function qualityCheckStatus\(g\) \{.*?\n\}\n", src, re.DOTALL)
    assert m, "qualityCheckStatus not found in 00-core.js"
    return m.group(0)


@pytest.mark.skipif(shutil.which("node") is None, reason="node 없음")
def test_screen_rule_matches_the_sdk_rule():
    script = _js_status_fn() + f"\nconst checks = {json.dumps(CHECKS)};\n" + \
        "const out = {}; for (const [k, v] of Object.entries(checks)) out[k] = qualityCheckStatus(v);\n" + \
        "process.stdout.write(JSON.stringify(out));"
    js = json.loads(subprocess.run(["node", "-e", script], capture_output=True, text=True, check=True, timeout=30).stdout)
    assert js == {k: check_status(v) for k, v in CHECKS.items()}


def test_server_views_use_the_same_rule():
    stored = {k: v for k, v in CHECKS.items() if isinstance(v, dict)}
    flagged = {k for k, v in stored.items() if check_status(v) in ("fail", "warn")}
    assert set(evaluation_calibration.finding_codes(stored)) == flagged
    assert {f["code"] for f in evaluation_reports.host_findings(stored)} == flagged
    statuses = {c["key"]: c["status"] for c in approval_assist.summarize_checks(stored)}
    assert statuses == {k: check_status(v) for k, v in stored.items()}


def test_page_gets_the_sdk_wording():
    texts = quality_texts.for_page()
    assert texts["title"]["A"] == "요청한 내용에 제대로 답했는지"  # 평가 도구 문구
    assert texts["title"]["numeric_grounding"] == "근거 자료로 확인되지 않는 숫자"
    assert texts["title"]["test_execution"] == "실패한 테스트"  # 이 플랫폼 점검 문구
    assert texts["help"]["D"] and texts["label"]["numeric_grounding"] == "수치근거"
    assert '"numeric_grounding": "근거 자료로 확인되지 않는 숫자"' in webui.INDEX_HTML
    assert "__QUALITY_TEXTS_JSON__" not in webui.INDEX_HTML


def test_failure_judgements_use_the_same_rule():
    """미달 판단(대시보드·인박스 `has_failing_gate`, 파이프라인 재작업 지시, 좋은 예시 고르기)도 같은 규칙 — 참고 항목(장 수
    등)은 미달이 아니다(2026-12-08 점검: 재작업 지시와 예시 고르기는 참고 항목도 미달로 봤다)."""
    from hair_platform import agent_evaluation, pipeline_runtime, process_learning

    advisory_only = {"A": {"score": 0.9, "status": "pass", "passed": True},
                     "slide_count": {"advisory": True, "status": "warn", "passed": False, "score": 0.0}}
    assert agent_evaluation.has_failing_gate(advisory_only) is False
    assert "slide_count" not in pipeline_runtime._gate_failure_summary(advisory_only)
    assert process_learning._clean_gate(json.dumps(advisory_only)) is True

    failing = {**advisory_only, "D": {"score": 0.2, "status": "fail", "passed": False}}
    assert agent_evaluation.has_failing_gate(failing) is True
    assert "D(0.2)" in pipeline_runtime._gate_failure_summary(failing)
    assert process_learning._clean_gate(json.dumps(failing)) is False
    for k, v in CHECKS.items():
        if isinstance(v, dict):
            assert agent_evaluation.has_failing_gate({k: v}) == (check_status(v) == "fail"), k


def test_agent_test_pass_ratio_uses_the_stage_rule():
    """에이전트 테스트의 통과 비율 = 파이프라인 단계와 같은 규칙(평가 도구 `stage_pass_ratio`, 2026-12-09)."""
    from agent_evaluator.pipeline_runs import stage_pass_ratio

    from hair_platform import agent_tests

    stored = {k: v for k, v in CHECKS.items() if isinstance(v, dict)}
    assert agent_tests._gate_pass_ratio(stored) == round(stage_pass_ratio(stored), 3)
    assert agent_tests._gate_pass_ratio({"G": CHECKS["not_measured"], "x": CHECKS["advisory_warn"]}) is None
