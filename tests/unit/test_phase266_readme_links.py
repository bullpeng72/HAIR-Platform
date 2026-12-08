"""README 링크는 PyPI에서도 열려야 한다(2026-12-09) — PyPI는 README를 패키지 설명으로 그대로 보이지만 저장소 폴더를 모르므로
`docs/OVERVIEW.md` 같은 상대 링크는 깨진다. 링크는 절대 주소(저장소 GitHub 주소)로 적는다."""

from __future__ import annotations

import re
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_readme_links_are_absolute():
    text = (ROOT / "README.md").read_text(encoding="utf-8")
    targets = re.findall(r"\]\(([^)\s]+)\)", text)
    relative = [t for t in targets if not t.startswith(("http://", "https://", "mailto:", "#"))]
    assert relative == [], relative


def test_readme_doc_links_point_at_this_repository():
    repo = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["urls"]["Repository"]
    text = (ROOT / "README.md").read_text(encoding="utf-8")
    for path in re.findall(re.escape(repo) + r"/blob/main/([^)\s#]+)", text):
        assert (ROOT / path).exists(), path  # 링크한 파일이 저장소에 실제로 있다
