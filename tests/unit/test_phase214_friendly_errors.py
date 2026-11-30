"""서버 오류 코드 → 사람이 읽는 말(2026-11-30, 사용성 Phase A) — 서버가 낼 수 있는 모든 코드가 화면에서 한국어 문장이 되는지.

예전엔 `invalid_human_assignee`·`pipeline_stage_has_run_history` 같은 코드가 그대로 화면에 보였다(라우트 89곳이 `detail=str(exc)`).
화면의 `api()`가 `friendlyError()`로 바꾼다 — 새 코드를 더하면서 문장을 빠뜨리면 이 테스트가 잡는다.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[2] / "src" / "hair_platform"
CORE = SRC / "webui_assets" / "js" / "00-core.js"
_CODE_RE = re.compile(r'raise (?:ValueError|LookupError|PermissionError|KeyError|RuntimeError|\w*Error)\(\s*f?["\']([a-z][a-z0-9_]{3,})(?::|["\'])')

pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="node가 없으면 화면 코드를 실행해 볼 수 없다")


def _backend_codes() -> list[str]:
    codes: set[str] = set()
    for f in SRC.glob("*.py"):
        codes.update(_CODE_RE.findall(f.read_text(encoding="utf-8")))
    return sorted(codes)


def _friendly(inputs: list[str]) -> list[str]:
    js = CORE.read_text(encoding="utf-8")
    start = js.index("const ERROR_TEXT = {")
    end = js.index("async function api(method, path, body) {")
    script = js[start:end] + "\nconsole.log(JSON.stringify(" + json.dumps(inputs, ensure_ascii=False) + ".map(friendlyError)));"
    out = subprocess.run(["node", "-e", script], capture_output=True, text=True, timeout=30, check=True)
    return json.loads(out.stdout)


def test_every_backend_code_becomes_korean():
    codes = _backend_codes()
    assert len(codes) > 200  # 서버가 실제로 내는 코드를 모았는지
    results = _friendly(codes)
    bad = [(c, r) for c, r in zip(codes, results, strict=True) if not re.search(r"[가-힣]", r.split(" (오류 코드")[0]) or r.startswith(c)]
    assert not bad, bad[:10]
    generic = [c for c, r in zip(codes, results, strict=True) if r.startswith("요청을 처리하지 못했습니다")]
    assert not generic, generic  # 모두 무엇이 문제인지 말해 준다(새 코드는 ERROR_TEXT나 규칙에)


def test_specific_cases():
    got = dict(zip(
        ["invalid_human_assignee", "task_not_found", "weekly_hours_out_of_range", "empty_stage_name",
         "invalid_human_form:3번째 줄 — 종류는 글·숫자·날짜·예/아니오·선택 중 하나입니다", "bad_zip: 압축 파일을 열 수 없습니다(.zip만)",
         "이미 한국어 문장입니다", "invalid_mode:'weekly'"],
        _friendly(["invalid_human_assignee", "task_not_found", "weekly_hours_out_of_range", "empty_stage_name",
                   "invalid_human_form:3번째 줄 — 종류는 글·숫자·날짜·예/아니오·선택 중 하나입니다", "bad_zip: 압축 파일을 열 수 없습니다(.zip만)",
                   "이미 한국어 문장입니다", "invalid_mode:'weekly'"]), strict=True))
    assert got["invalid_human_assignee"].startswith("맡길 수 없는 계정입니다") and "(오류 코드 invalid_human_assignee)" in got["invalid_human_assignee"]
    assert got["task_not_found"].startswith("할 일을 찾을 수 없습니다")  # 받침에 맞는 조사
    assert "허용 범위" in got["weekly_hours_out_of_range"]
    assert got["empty_stage_name"].startswith("이름을 적어 주세요")
    assert "3번째 줄" in got["invalid_human_form:3번째 줄 — 종류는 글·숫자·날짜·예/아니오·선택 중 하나입니다"]  # 서버의 자세한 설명을 살린다
    assert got["bad_zip: 압축 파일을 열 수 없습니다(.zip만)"].startswith("압축 파일을 열 수 없습니다")
    assert got["이미 한국어 문장입니다"] == "이미 한국어 문장입니다"  # 사람 말은 그대로
    assert "방식 값이 올바르지 않습니다" in got["invalid_mode:'weekly'"]
