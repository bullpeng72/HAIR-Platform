"""웹 화면 JS 정적 검사(2026-12-02, SW 아키텍처·QC 점검 #10).

화면 코드는 `src/hair_platform/webui_assets/js/*.js` 30개를 `js/ORDER` 순서로 이어 붙여 한 <script>로 넣는다(`webui.py`).
파일마다 따로 검사하면 다른 파일의 함수를 전부 "정의 안 됨"으로 잡으므로, 브라우저가 실제로 받는 이어 붙인 덩어리를 ESLint로
검사하고 결과의 줄 번호를 원래 `파일:줄`로 되돌려 보여 준다. 오류가 있으면 1로 끝난다(경고만 있으면 0).

    npm ci                      # 처음 한 번(package-lock.json에 고정된 eslint)
    python scripts/lint_js.py   # 검사
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

ROOT = Path(__file__).resolve().parents[1]
JS_DIR = ROOT / "src/hair_platform/webui_assets/js"


def build_bundle() -> tuple[str, list[tuple[int, str]]]:
    """(덩어리, [(시작 줄, 파일 이름)]) — 줄 번호를 되돌릴 표와 함께."""
    order = [n.strip() for n in (JS_DIR / "ORDER").read_text().splitlines() if n.strip() and not n.startswith("#")]
    parts, starts, line = [], [], 1
    import js_deps  # 파일 머리(`/* global */`·`/* exported */`)는 이어 붙이기 전에 뺀다 — 덩어리에서는 다른 파일의 선언과 겹친다

    for name in order:
        text = js_deps.strip_header((JS_DIR / name).read_text())
        if not text.endswith("\n"):
            text += "\n"
        starts.append((line, name))
        parts.append(text)
        line += text.count("\n")
    # 서버가 페이지를 조립할 때 바꿔 넣는 자리표시자(`webui.py`) — 같은 모양의 값으로 바꿔 브라우저가 받는 코드와 같게 한다.
    bundle = "".join(parts)
    for mark, value in PLACEHOLDERS.items():
        bundle = bundle.replace(mark, value)
    return bundle, starts


PLACEHOLDERS = {"__DECK_CLASSES_JSON__": "[]", "__HAIR_MANUAL_MARKDOWN_JSON__": '""',
                "__QUALITY_TEXTS_JSON__": '{"title": {}, "help": {}, "label": {}}'}


def locate(line: int, starts: list[tuple[int, str]]) -> tuple[str, int]:
    name, first = starts[0][1], starts[0][0]
    for s, n in starts:
        if s <= line:
            name, first = n, s
    return name, line - first + 1


def main() -> int:
    eslint = ROOT / "node_modules/.bin/eslint"
    if not eslint.exists():
        print("eslint가 없습니다 — 저장소 루트에서 `npm ci`를 먼저 실행하세요.", file=sys.stderr)
        return 2
    bundle, starts = build_bundle()
    # 저장소 안에 둔다 — ESLint는 기준 폴더(저장소) 밖의 파일을 조용히 건너뛴다("outside of base path").
    tmp = ROOT / ".jslint"
    tmp.mkdir(exist_ok=True)
    try:
        target = tmp / "webui-bundle.js"
        target.write_text(bundle)
        proc = subprocess.run([str(eslint), "--config", str(ROOT / "eslint.config.mjs"), "--format", "json", str(target)],
                              capture_output=True, text=True, cwd=ROOT)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    try:
        results = json.loads(proc.stdout or "[]")
    except json.JSONDecodeError:
        print(proc.stdout or proc.stderr, file=sys.stderr)
        return 2
    errors = warnings = 0
    for result in results:
        for m in result.get("messages", []):
            name, line = locate(m.get("line") or 1, starts)
            level = "error" if m.get("severity") == 2 or m.get("ruleId") is None else "warning"
            errors += level == "error"
            warnings += level == "warning"
            print(f"js/{name}:{line}:{m.get('column', 0)}: {level} {m.get('ruleId')}: {m.get('message')}")
    # 파일별 의존 검사(2026-12-02, #10 — `scripts/js_deps.py`): 파일 하나씩, 머리의 `/* global */`·`/* exported */`만
    # 믿고 검사한다 — 적지 않은 이름을 쓰거나 아무도 안 쓰는 이름을 내주면 오류.
    import js_deps  # noqa: E402 — 같은 폴더의 도구

    names = js_deps.order()
    per_file = js_deps._lint({n: (JS_DIR / n).read_text() for n in names})
    for name in names:
        for m in per_file.get(name, []):
            if m.get("ruleId") not in ("no-undef", "no-unused-vars"):
                continue
            errors += 1
            print(f"js/{name}:{m.get('line', 0)}:{m.get('column', 0)}: error {m.get('ruleId')}: {m.get('message')} "
                  "(파일 머리의 /* global */·/* exported */ — `python scripts/js_deps.py --write`)")
    print(f"{len(starts)}개 파일 · 오류 {errors} · 경고 {warnings}")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
