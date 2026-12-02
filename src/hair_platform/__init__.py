"""HAIR-Platform — 사람·AI Agent 협업 업무 플랫폼."""


def get_version() -> str:
    """설치된 패키지 버전 — `hair --version`과 웹 UI 상단 표기가 같은 값을 쓴다(2026-11-23).
    정규 소스는 `pyproject.toml`의 `version`이며, 설치 메타데이터에서 읽는다(편집 설치는
    `pip install -e .`를 다시 해야 갱신된다). 설치되지 않은 소스 실행이면 "0.0.0"."""
    from importlib.metadata import PackageNotFoundError, version

    try:
        return version("hair-platform")
    except PackageNotFoundError:
        return "0.0.0"


