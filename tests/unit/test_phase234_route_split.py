"""라우트 모듈 분리(2026-12-02, SW 아키텍처·QC 점검 P1 #3). `routes_resources.register()`(2,219줄)와
`routes_work.register()`(2,023줄)를 도메인별 모듈로 나눴다 — 엔드포인트 본문·경로·권한은 그대로다.

FastAPI는 등록 순서대로 경로를 맞춰 보므로, 고정 경로(`/api/pipeline-templates/runnable`)가 같은 메서드의 매개변수
경로(`/api/pipeline-templates/{template_id}`)보다 늦게 등록되면 영영 닿지 않는다. 나누면서 순서가 바뀌어도 그런
일이 없는지, 다시 거대한 함수로 자라지 않는지 지킨다."""

from __future__ import annotations

import ast
import pathlib

from fastapi.routing import APIRoute

from hair_platform.app import create_app

SRC = pathlib.Path(__file__).resolve().parents[2] / "src/hair_platform"
MAX_REGISTER_LINES = 1000


def test_no_fixed_path_is_shadowed_by_an_earlier_parameter_route():
    app = create_app(":memory:")
    routes = [r for r in app.routes if isinstance(r, APIRoute)]
    shadowed = []
    for j, later in enumerate(routes):
        if "{" in later.path:
            continue
        for earlier in routes[:j]:
            if (earlier.methods or set()) & (later.methods or set()) and "{" in earlier.path and earlier.path_regex.match(later.path):
                shadowed.append(f"{sorted(later.methods or set())} {later.path} ← {earlier.path}")
    assert shadowed == [], "먼저 등록된 매개변수 경로에 가려 닿지 않는 경로: " + "; ".join(shadowed)


def test_route_register_functions_stay_small():
    big = []
    for f in sorted(SRC.glob("routes_*.py")):
        for node in ast.parse(f.read_text()).body:
            if isinstance(node, ast.FunctionDef) and node.name == "register":
                n = (node.end_lineno or node.lineno) - node.lineno + 1
                if n > MAX_REGISTER_LINES:
                    big.append(f"{f.name} {n}줄")
    assert big == [], f"register()가 {MAX_REGISTER_LINES}줄을 넘는다 — 도메인 모듈로 나누세요: " + ", ".join(big)


def test_resources_module_is_only_an_aggregator():
    tree = ast.parse((SRC / "routes_resources.py").read_text())
    reg = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "register")
    assert all(isinstance(st, ast.Expr) for st in reg.body)  # 하위 모듈 register 호출(와 설명)뿐
