"""모듈 의존 방향(2026-12-02, SW 아키텍처·QC 점검 P1 #4 — 계층 정리 1단계).

점검 결과: 155개 모듈이 한 패키지에 평평하게 있고, 두 모듈이 서로를 부르는 짝이 19쌍이었다(모두 함수 안 import로
불러오는 시점을 늦춰 기동은 된다 — 그래서 595곳이 함수 안에서 import한다). 한꺼번에 다시 짜지 않고 **늘지 않게** 막는다:

1. API 계층(`app`·`cli`·`webui`·`routes_*`)은 다른 모듈이 부르지 않는다(위 계층 → 아래 계층 한 방향).
2. 모듈 맨 위 import끼리의 순환은 하나도 없다(기동 시 순환 — 지금 0).
3. 서로 부르는 두 모듈 짝은 아래 목록에 있는 것만 — 새 짝이 생기면 실패한다. 하나를 풀면 목록에서 지운다(줄어들기만 한다).
   2026-12-02에 3쌍을 풀었다(`schema_util`·`browser_check.HTML_DOC_RE`로 옮김): 19 → 16. 같은 날 2단계로 4쌍 더
   (`inbox.item_key`·`schedule_calc`·`tool_meta`·비교 실행 변경 횟수): 16 → 12, 공유 실행 문맥을 `run_context`로 옮겨
   3쌍 더(`llm_usage`·`tool_audit`·`data_policy`): 12 → 9, 예전 이름을 넘겨 주던 `conversations`·`deliverables`의
   `__getattr__`을 지우고 호출부를 새 모듈로 옮겨 2쌍 더: 9 → 7.
4. 기반 모듈(`schema_util`·`diagnostics`·`browser_check`·`schedule_calc`·`tool_meta`·`run_context`)은 다른 hair_platform 모듈을 부르지 않는다.
"""

from __future__ import annotations

import ast
import collections
import pathlib

SRC = pathlib.Path(__file__).resolve().parents[2] / "src/hair_platform"
MODS = {f.stem for f in SRC.glob("*.py")}


def _is_api(mod: str) -> bool:
    return mod in ("app", "cli", "webui") or mod.startswith("routes_")


# API 계층을 부를 수 있는 예외 — 이유와 함께.
API_IMPORT_EXCEPTIONS = {
    ("korean_lexicon", "webui"),  # 화면 문구·이용 가이드를 낱말 사전 원천으로 읽기만 한다(`_platform_corpus`)
}

# 서로 부르는 두 모듈 짝(모두 함수 안 import로 시점을 늦춤). 풀면 지운다 — 추가하지 않는다.
KNOWN_MUTUAL_PAIRS = {
    ("agent_changes", "agent_runtime"),
    ("agent_changes", "pool_registry"),
    ("approval_assist", "process_learning"),
    ("execution_graph", "pipeline_runtime"),
    ("job_queue", "pipeline_runtime"),
    ("pipeline_runtime", "process_learning"),
    ("tool_audit", "tool_requests"),
}

FOUNDATION = ("schema_util", "diagnostics", "browser_check", "schedule_calc", "tool_meta", "run_context", "schema_versions")


def _edges() -> tuple[dict[str, set[str]], dict[str, set[str]]]:
    """(모든 import, 모듈 맨 위 import만) — 모듈 → 그 모듈이 부르는 hair_platform 모듈."""
    every, top = collections.defaultdict(set), collections.defaultdict(set)
    for f in SRC.glob("*.py"):
        tree = ast.parse(f.read_text())
        top_ids = {id(n) for n in tree.body}
        for node in ast.walk(tree):
            names: list[str] = []
            if isinstance(node, ast.ImportFrom) and node.module:
                if node.module == "hair_platform":
                    names = [a.name for a in node.names]
                elif node.module.startswith("hair_platform."):
                    names = [node.module.split(".")[1]]
            elif isinstance(node, ast.Import):
                names = [a.name.split(".")[1] for a in node.names if a.name.startswith("hair_platform.")]
            for n in names:
                if n in MODS and n != f.stem:
                    every[f.stem].add(n)
                    if id(node) in top_ids:
                        top[f.stem].add(n)
    return every, top


def test_only_the_api_layer_imports_the_api_layer():
    every, _ = _edges()
    bad = sorted((a, b) for a, deps in every.items() for b in deps
                 if _is_api(b) and not _is_api(a) and (a, b) not in API_IMPORT_EXCEPTIONS)
    assert bad == [], f"아래 계층이 API 계층을 부른다: {bad}"


def test_no_import_time_cycles():
    _, top = _edges()
    seen: dict[str, int] = {}

    def visit(v: str, path: list[str]) -> list[str] | None:
        seen[v] = 1
        for w in top.get(v, ()):
            if seen.get(w) == 1:
                return [*path[path.index(w):], w] if w in path else [v, w]
            if w not in seen and (cycle := visit(w, [*path, w])):
                return cycle
        seen[v] = 2
        return None

    for v in list(top):
        if v not in seen and (cycle := visit(v, [v])):
            raise AssertionError("모듈 맨 위 import 순환: " + " → ".join(cycle))


def test_mutual_pairs_only_shrink():
    every, _ = _edges()
    pairs = {tuple(sorted((a, b))) for a, deps in every.items() for b in deps if a in every.get(b, set())}
    new = sorted(pairs - KNOWN_MUTUAL_PAIRS)
    gone = sorted(KNOWN_MUTUAL_PAIRS - pairs)
    assert new == [], f"새로 생긴 두 모듈 순환 — 의존 방향을 한쪽으로 정리하세요: {new}"
    assert gone == [], f"풀린 순환 — KNOWN_MUTUAL_PAIRS에서 지우세요: {gone}"


def test_foundation_modules_import_no_platform_modules():
    every, _ = _edges()
    assert {m: sorted(every.get(m, set())) for m in FOUNDATION if every.get(m)} == {}
