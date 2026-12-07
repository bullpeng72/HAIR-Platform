"""(2026-12-07, UX 정리) 서버가 내는 오류 코드는 화면에서 모두 사람 말로 보인다.

화면은 서버 오류(`HTTPException.detail`)를 그대로 받아 `friendlyError()`(00-core.js)로 바꿔 보인다. 서버 코드에서 쓰는 오류
코드(`raise ValueError("..._not_found")` 등)를 전부 모아 그 함수에 넣어 보고, "요청을 처리하지 못했습니다" 같은 일반 문구로
떨어지거나 코드가 그대로 보이는 것이 없는지 본다. 이 검사로 대문자가 든 날짜 형식 코드(`date_format_YYYY-MM-DD`)가 그대로
보이던 것을 찾았다.
"""

from __future__ import annotations

import json
import pathlib
import re
import shutil
import subprocess

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[2]
SRC = ROOT / "src/hair_platform"

CHECKER = r"""
const fs = require("fs"), vm = require("vm");
const src = fs.readFileSync(process.argv[2], "utf8");
const start = src.indexOf("const ERROR_TEXT = {"), end = src.indexOf("// AI가 일하는 중 표시", start);
const j0 = src.indexOf("function _josa(");
let depth = 0, j1 = j0;
for (let i = src.indexOf("{", j0); i < src.length; i++) {
  if (src[i] === "{") depth++; else if (src[i] === "}") { depth--; if (depth === 0) { j1 = i + 1; break; } }
}
const ctx = {}; vm.createContext(ctx);
vm.runInContext(src.slice(j0, j1) + "\n" + src.slice(start, end) + "\nthis.fe = friendlyError;", ctx);
const codes = JSON.parse(fs.readFileSync(process.argv[3], "utf8"));
console.log(JSON.stringify(codes.map(c => [c, ctx.fe(c)])));
"""


def _server_codes() -> list[str]:
    codes: set[str] = set()
    for path in SRC.glob("*.py"):
        for m in re.finditer(r'raise (?:ValueError|LookupError|PermissionError)\(f?"([A-Za-z][A-Za-z0-9_-]{2,})"', path.read_text()):
            code = m.group(1)
            if re.fullmatch(r"[a-z][a-z0-9_]*(?:_YYYY-MM-DD)?", code) and "_" in code:  # 코드 모양만(영어 문장·한국어 제외)
                codes.add(code)
    return sorted(codes)


@pytest.mark.skipif(shutil.which("node") is None, reason="node 없음")
def test_every_server_error_code_reads_as_a_sentence(tmp_path):
    codes = _server_codes()
    assert len(codes) > 100
    (tmp_path / "check.js").write_text(CHECKER)
    (tmp_path / "codes.json").write_text(json.dumps(codes))
    out = subprocess.run(["node", str(tmp_path / "check.js"), str(SRC / "webui_assets/js/00-core.js"), str(tmp_path / "codes.json")],
                         capture_output=True, text=True, check=True, timeout=60).stdout
    results = json.loads(out)
    generic = [c for c, msg in results if msg.startswith("요청을 처리하지 못했습니다")]
    raw = [c for c, msg in results if not re.search(r"[가-힣]", msg)]
    assert not generic, generic
    assert not raw, raw
