"""화면 JS 파일 사이 의존을 머리에 적는다(2026-12-02, 아키텍처 점검 #10 — 명시적 의존).

화면 코드 30개 파일은 `js/ORDER` 순서로 이어 붙어 한 <script>가 되고, 서로의 최상위 함수·값을 그대로 쓴다(153개 이름,
파일 사이 의존 119개). 어느 파일이 무엇을 쓰고 내주는지 코드에 드러나지 않아, 이름 하나를 바꾸거나 파일을 나눌 때
어디가 깨질지 알 수 없었다. ES 모듈로 바꾸지 않고(페이지 조립 방식 유지), 파일마다 맨 위에 ESLint 지시문으로 적는다:

    /* global a, b */      ← 이 파일이 다른 파일에서 가져다 쓰는 이름
    /* exported x, y */    ← 이 파일이 다른 파일에 내주는 이름

목록은 ESLint가 정한다 — 머리를 뺀 파일을 하나씩 검사해 "정의 안 됨"(no-undef)이 쓰는 이름, "이 파일에서 안 쓰임"
(no-unused-vars) 중 다른 파일이 쓰는 이름이 내주는 이름이다.

    python scripts/js_deps.py --write   # 머리 다시 쓰기(이름을 더하거나 옮긴 뒤)
    python scripts/js_deps.py --check   # 머리가 실제와 같은지(테스트·CI)
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
JS_DIR = ROOT / "src/hair_platform/webui_assets/js"
PLACEHOLDERS = {"__DECK_CLASSES_JSON__": "[]", "__HAIR_MANUAL_MARKDOWN_JSON__": '""',
                "__QUALITY_TEXTS_JSON__": '{"title": {}, "help": {}, "label": {}}'}
_HEADER_RE = re.compile(r"\A(?:/\* (?:global|exported) [^\n]*\*/\n)+")
_UNDEF_RE = re.compile(r"^'([^']+)' is not defined\.")
_TOP_DECL_RE = re.compile(r"^(?:async\s+)?(?:function\*?|class|const|let|var)\s+([A-Za-z_$][\w$]*)", re.M)
WIDTH = 118


def order() -> list[str]:
    return [n.strip() for n in (JS_DIR / "ORDER").read_text().splitlines() if n.strip() and not n.startswith("#")]


def strip_header(text: str) -> str:
    return _HEADER_RE.sub("", text, count=1)


def _lint(files: dict[str, str]) -> dict[str, list[dict]]:
    """파일 이름 → ESLint 메시지(파일별 설정, 자리표시자는 실제와 같은 모양으로 바꿔서)."""
    eslint = ROOT / "node_modules/.bin/eslint"
    if not eslint.exists():
        raise SystemExit("eslint가 없습니다 — 저장소 루트에서 `npm ci`를 먼저 실행하세요.")
    tmp = ROOT / ".jsdeps"  # 저장소 안에 — ESLint는 기준 폴더 밖 파일을 조용히 건너뛴다
    tmp.mkdir(exist_ok=True)
    try:
        for name, text in files.items():
            for mark, value in PLACEHOLDERS.items():
                text = text.replace(mark, value)
            (tmp / name).write_text(text)
        proc = subprocess.run([str(eslint), "--config", str(ROOT / "eslint.perfile.config.mjs"), "--format", "json",
                               *[str(tmp / n) for n in files]], capture_output=True, text=True, cwd=ROOT)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    out: dict[str, list[dict]] = {}
    for result in json.loads(proc.stdout or "[]"):
        out[Path(result["filePath"]).name] = result.get("messages", [])
    return out


def compute() -> dict[str, tuple[list[str], list[str]]]:
    """파일 이름 → (쓰는 이름, 내주는 이름)."""
    names = order()
    bare = {n: strip_header((JS_DIR / n).read_text()) for n in names}
    msgs = _lint(bare)
    uses = {n: sorted({m.group(1) for x in msgs.get(n, []) if (m := _UNDEF_RE.match(x.get("message", "")))}) for n in names}
    # 내주는 이름 = 이 파일의 최상위 선언 중 다른 파일이 쓰는 것(`_`로 시작하는 이름도 — 미사용 검사가 건너뛰는 이름이라
    # ESLint 메시지로는 알 수 없다).
    declared = {n: set(_TOP_DECL_RE.findall(bare[n])) for n in names}
    used_by_others = {u for n in names for u in uses[n]}
    exported = {n: sorted(declared[n] & used_by_others) for n in names}
    # 다른 파일의 값을 이 파일이 바꾸면(대입) 그 이름은 `:writable`로 적는다. 글자 맞추기로는 같은 이름의 지역 변수
    # (`const label = …`)와 구분이 안 되므로, 모두 읽기 전용으로 적어 한 번 더 검사해 ESLint가 "읽기 전용 전역을 바꿈"
    # (no-global-assign)이라고 한 이름만 쓰기 가능으로 둔다.
    probe = _lint({n: header(uses[n], []) + bare[n] for n in names})
    for n in names:
        assigned = {m.group(1) for x in probe.get(n, []) if x.get("ruleId") == "no-global-assign"
                    and (m := re.match(r"^Read-only global '([^']+)'", x.get("message", "")))}
        uses[n] = [f"{u}:writable" if u in assigned else u for u in uses[n]]
    return {n: (uses[n], exported[n]) for n in names}


def header(uses: list[str], exported: list[str]) -> str:
    lines = []
    for kind, items in (("global", uses), ("exported", exported)):
        cur: list[str] = []
        for item in items:
            if cur and len(f"/* {kind} {', '.join([*cur, item])} */") > WIDTH:
                lines.append(f"/* {kind} {', '.join(cur)} */")
                cur = []
            cur.append(item)
        if cur:
            lines.append(f"/* {kind} {', '.join(cur)} */")
    return "".join(line + "\n" for line in lines)


def main() -> int:
    mode = sys.argv[1] if len(sys.argv) > 1 else "--check"
    deps = compute()
    stale = []
    for name, (uses, exported) in deps.items():
        path = JS_DIR / name
        text = path.read_text()
        want = header(uses, exported) + strip_header(text)
        if want != text:
            stale.append(name)
            if mode == "--write":
                path.write_text(want)
    total_uses = sum(len(u) for u, _e in deps.values())
    total_exp = sum(len(e) for _u, e in deps.values())
    if mode == "--write":
        print(f"머리 갱신 {len(stale)}개 파일 — 쓰는 이름 {total_uses}개, 내주는 이름 {total_exp}개")
        return 0
    if stale:
        print("의존 머리가 실제와 다릅니다 — `python scripts/js_deps.py --write`로 다시 쓰세요:", ", ".join(stale))
        return 1
    print(f"의존 머리 일치: {len(deps)}개 파일 — 쓰는 이름 {total_uses}개, 내주는 이름 {total_exp}개")
    return 0


if __name__ == "__main__":
    sys.exit(main())
