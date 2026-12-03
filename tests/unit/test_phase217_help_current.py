"""도움말·이용 가이드·hair --help 현행화 지킴이(2026-11-30).

화면을 합치거나 이름을 바꾸면(예: "AI 에이전트 만들기"·"Crew 빌더"가 메뉴에서 빠져 화면 안 탭으로) 가이드·도움말·CLI 도움말에
옛 이름과 옛 메뉴 경로가 남았다. 이 테스트가 그런 흔적을 잡는다.
"""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

SRC = Path(__file__).resolve().parents[2] / "src" / "hair_platform"
ASSETS = SRC / "webui_assets"
MANUAL = "".join(p.read_text(encoding="utf-8") for p in sorted((ASSETS / "manual").glob("*.md")))  # 절별 파일(2026-12-02 #13)
NAV_JS = (ASSETS / "js" / "01-knowledge-submissions.js").read_text(encoding="utf-8")

# 지금은 없는 화면·용어 이름(화면·도움말·가이드·CLI 도움말에 다시 나오면 안 된다)
RETIRED = ["Crew 빌더", "LLM 설정", "Tool Pool", "Skill Pool", "provider 자동 판별", "Brief ID", "레지스트리", "그라운딩 관리"]


def _ui_strings() -> str:
    """화면 코드에서 주석을 뺀 줄(화면에 나오는 글)."""
    out = []
    for f in sorted((ASSETS / "js").glob("*.js")):
        text = re.sub(r"/\*.*?\*/", "", f.read_text(encoding="utf-8"), flags=re.S)  # 여러 줄 주석
        text = re.sub(r'words: "[^"]*"', "", text)  # 메뉴 찾기 검색어는 옛 이름도 일부러 둔다(옛 이름으로 찾아도 나오게)
        for line in text.split("\n"):
            t = line.strip()
            if t.startswith(("//", "/*", "*")):
                continue
            out.append(line.split("  // ")[0])
    return "\n".join(out)


def _cli_help() -> str:
    env = {"PYTHONPATH": str(SRC.parent), "PATH": "/usr/bin:/bin"}
    cmds = [[], ["--help"]] + [[c, "--help"] for c in ("init", "check", "serve", "worker", "bootstrap-admin", "reindex-vectors",
                                                       "reset-data", "backup", "restore", "eval")]
    return "\n".join(subprocess.run([sys.executable, "-m", "hair_platform.cli", *c], capture_output=True, text=True, env=env,
                                    timeout=60).stdout for c in cmds)


def test_no_retired_names_in_guide_ui_or_cli_help():
    sources = {"이용 가이드": MANUAL, "화면": _ui_strings(), "hair --help": _cli_help(),
               "env_setup": (SRC / "env_setup.py").read_text(encoding="utf-8")}
    found = {name: [w for w in RETIRED if w in text] for name, text in sources.items()}
    assert not any(found.values()), found


def _labels() -> dict[str, str]:
    return dict(re.findall(r'\{ id: "([a-z]+)", label: "([^"]+)"', NAV_JS))


def test_guide_menu_paths_name_real_groups_and_screens():
    labels = _labels()
    groups = {}
    for block in re.findall(r'label: "([^"]+)",\s*(?://[^\n]*\n\s*)?entries: \[([^\]]*)\]', NAV_JS):
        groups[block[0]] = {labels[i] for i in re.findall(r'"([a-z]+)"', block[1]) if i in labels}
    assert set(groups) == {"리소스 관리", "지식·데이터", "모델 관리", "운영 관리"}, groups
    bad = []
    for g, screen in re.findall(r"설정 → (리소스 관리|지식·데이터|모델 관리|운영 관리) → \**([^*(\n|·]+?)\**(?= 🔒| →|\(|\s*$|\s*\|)", MANUAL, re.M):
        if screen.strip().strip('"') not in groups[g]:
            bad.append((g, screen))
    assert not bad, bad


def test_every_menu_help_target_exists_in_guide():
    js = (ASSETS / "js" / "29-menu-search.js").read_text(encoding="utf-8")
    hints = dict(re.findall(r'^\s+(\w+): \{ help: "([^"]*)"', js, re.M))
    assert set(_labels()) <= set(hints)
    h3 = [re.sub(r"\s+", "", line[4:].replace("`", "").lower()) for line in MANUAL.split("\n") if line.startswith("### ")]
    ids = set(re.findall(r'<h2 id="([^"]+)">', MANUAL))
    broken = []
    for k, h in hints.items():
        w = re.sub(r"\s+", "", h.lower())
        ok = h[1:] in ids if h.startswith("#") else any(x.startswith(w) or w in x for x in h3)
        if not ok:
            broken.append((k, h))
    assert not broken, broken


def test_one_name_for_agents_in_screens_and_guide():
    """같은 대상을 'Agent'와 '에이전트' 두 이름으로 부르지 않는다(2026-11-30, 사용성 Phase I). 남는 것: 용어 풀이의
    "AI 에이전트(Agent)", 제품 이름 Agent-Evaluator, 메뉴 찾기 검색어(옛 이름으로도 찾게)."""
    def stray(text: str) -> list[str]:
        text = text.replace("AI 에이전트(Agent)", "").replace("Agent-Evaluator", "")
        return re.findall(r".{0,20}(?<![A-Za-z_])Agents?(?![A-Za-z_]).{0,20}", text)

    ui = re.sub(r'`[^`]*`', "", _ui_strings())  # 화면 글(주석·검색어 제외)
    ui_hits = [h for h in stray(ui) if re.search(r"[가-힣]", h)]
    guide = re.sub(r"`[^`]*`", "", MANUAL)
    assert not ui_hits, ui_hits[:8]
    assert not stray(guide), stray(guide)[:8]
