"""화면 JS 파일 사이 의존 머리(2026-12-02, 아키텍처 점검 #10 — `scripts/js_deps.py`).

30개 파일이 한 <script>로 이어 붙어 서로의 최상위 이름을 쓴다. 파일마다 맨 위 `/* global … */`(쓰는 이름)·`/* exported … */`
(내주는 이름)가 실제와 같아야 하고, 머리를 빼면 ESLint가 "정의 안 됨"으로 잡아야 한다(검사가 실제로 작동하는지)."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
pytestmark = pytest.mark.skipif(not (ROOT / "node_modules/.bin/eslint").exists(), reason="eslint 없음(npm ci)")
sys.path.insert(0, str(ROOT / "scripts"))

import js_deps  # noqa: E402


def test_headers_match_actual_cross_file_dependencies():
    deps = js_deps.compute()
    for name, (uses, exported) in deps.items():
        text = (js_deps.JS_DIR / name).read_text()
        assert text.startswith(js_deps.header(uses, exported)), f"{name}: `python scripts/js_deps.py --write`"


def test_removing_a_header_is_caught_as_undefined_names():
    name = "03-home.js"
    bare = js_deps.strip_header((js_deps.JS_DIR / name).read_text())
    msgs = js_deps._lint({name: bare})[name]
    undefined = {m["message"].split("'")[1] for m in msgs if m.get("ruleId") == "no-undef"}
    assert {"api", "esc", "renderTaskList"} <= undefined  # 다른 파일에서 오는 이름 — 머리 없이 쓰면 잡힌다


def test_every_used_name_is_defined_in_some_file():
    declared = set()
    for n in js_deps.order():
        declared |= set(js_deps._TOP_DECL_RE.findall(js_deps.strip_header((js_deps.JS_DIR / n).read_text())))
    deps = js_deps.compute()
    missing = {(n, u.split(":")[0]) for n, (uses, _e) in deps.items() for u in uses if u.split(":")[0] not in declared}
    assert not missing, missing
