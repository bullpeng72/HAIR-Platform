"""모든 테스트 공통 — 실행 환경과 무관하게 같은 결과가 나오도록 격리한다(2026-11-25, P0-1).

GitHub CI가 40회 연속 실패한 원인: `create_app()`(과 crewai·litellm import)이 `load_dotenv()`로 작업 폴더의
`.env`를 읽어, 개발 PC에서는 `.env`의 `OPENAI_API_KEY` 등이 테스트에 몰래 들어갔다. 키가 없는 CI에서는 그 키에
기대던 테스트 142건이 실패했다("OPENAI_API_KEY is required" 등). 여기서:

1. `.env`를 읽지 않게 한다 — 이 파일은 다른 모든 import보다 먼저 실행되므로, 이후 `from dotenv import
   load_dotenv`로 가져가는 쪽(hair_platform.app·cli, crewai, litellm)은 모두 아무것도 하지 않는 함수를 받는다.
2. 셸에 설정된 API 키·provider·SMTP·벡터 저장 위치 같은 환경 의존 변수를 지운다.

키가 필요한 테스트는 `monkeypatch.setenv("OPENAI_API_KEY", "sk-test")`처럼 스스로 설정한다.
"""

from __future__ import annotations

import os
import sys

import dotenv


def _no_dotenv(*_args, **_kwargs) -> bool:
    return False


dotenv.load_dotenv = _no_dotenv  # type: ignore[assignment]

_ENV_DEPENDENT = (
    "OPENAI_API_KEY",
    "ANTHROPIC_API_KEY",
    "TAVILY_API_KEY",
    "PARALLEL_API_KEY",
    "HAIR_GITHUB_TOKEN",
    "HAIR_PLATFORM_LLM_PROVIDER",
    "HAIR_PLATFORM_LLM_MODEL",
    "HAIR_PLATFORM_SECRET_KEY",
    "HAIR_PLATFORM_DB_PATH",
    "HAIR_VECTOR_BACKEND",
    "HAIR_VECTOR_DIR",
    "HAIR_OLLAMA_MAX_OUTPUT_TOKENS",
)
for _name in list(os.environ):
    if _name in _ENV_DEPENDENT or _name.startswith("HAIR_SMTP_"):
        del os.environ[_name]

# 고정 가짜 키 — 많은 테스트가 "OpenAI 키가 있으면 openai로 자동 판별"하는 기본 경로를 전제로 쓰였다(개발 PC `.env`에
# 실제 키가 있었다). 어느 PC·CI에서도 같은 값이 되도록 가짜 값으로 고정한다. 실제 호출은 모두 mock이어야 하며,
# 가짜 키로 실패하는 테스트가 있다면 그 테스트가 외부 서비스를 실제로 호출하고 있다는 뜻이다.
os.environ["OPENAI_API_KEY"] = "sk-test-hermetic-not-a-real-key"
os.environ["TAVILY_API_KEY"] = "tvly-test-hermetic-not-a-real-key"
# 파이프라인 단계·팀·크루 실행은 모두 직접 호출 엔진(`team_runtime`, 2026-12-02 #14 E3) — 실행 방식 선택 변수는 없어졌다.
os.environ.pop("HAIR_STAGE_RUNTIME", None)
# 생각 한도(2026-12-11) — 켜져 있으면 Ollama를 흘려 받기로 부른다. 대부분의 테스트는 한 번에 받는 응답을 가짜로 주므로 끄고,
# 한도 자체는 test_phase289가 켜서 본다.
os.environ["HAIR_THINKING_LIMIT"] = "0"


# CrewAI·LiteLLM은 더 이상 의존성이 아니다(2026-12-02, #14 E3). 개발 PC의 공유 환경에는 남아 있을 수 있어, 테스트가 그것에
# 기대도 로컬에서는 통과하고 CI(설치 안 됨)에서만 깨졌다(실측: 가짜 MCP 도구가 `crewai.tools.BaseTool`을 상속). 테스트에서는
# 설치 여부와 무관하게 "없는 것"으로 만든다 — 로컬과 CI가 같은 결과를 낸다.
# `sys.modules[name] = None`은 파이썬이 정한 "없는 모듈" 표시다 — import는 ModuleNotFoundError, `find_spec`은 None.
for _removed in ("crewai", "crewai_tools", "litellm"):
    sys.modules[_removed] = None  # type: ignore[assignment]
# 코드 테스트를 격리 없이 로컬에서 돌리는 설정은 테스트가 스스로 켠다(셸에 켜 두었어도 지운다).
os.environ.pop("HAIR_ALLOW_LOCAL_CODE_RUN", None)

# 화면 결과물 브라우저 실행(2026-11-27, 개선 계획 3-3) — HTML을 내는 테스트마다 Chromium을 띄우지 않게 끈다.
# 이 기능 자체는 test_phase153_deliverable_execution.py가 켜고 검증한다.
from hair_platform import browser_check as _browser_check  # noqa: E402

_browser_check.AUTO_RUN = False

# 외부 네트워크 차단 — 테스트가 실제 외부 서비스(OpenAI·Tavily·PyPI 등)에 접속하면 PC·CI 네트워크 상태에 따라 결과가
# 달라지고 비용이 들 수 있다. 같은 PC 안(localhost — 테스트용 HTTP 서버·로컬 Ollama 흉내)만 허용한다.
import ipaddress  # noqa: E402
import socket  # noqa: E402

_real_connect = socket.socket.connect


def _is_local(address) -> bool:
    if not isinstance(address, tuple) or not address:
        return True  # 유닉스 소켓 등
    host = str(address[0])
    if host in ("localhost", ""):
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


# 로컬 Ollama(11434)도 막는다 — CI에는 Ollama가 없어, 실제로 호출하는 테스트는 이 PC에서만 통과한다.
_BLOCKED_LOCAL_PORTS = {11434}


def _guarded_connect(self, address):
    if isinstance(address, tuple) and len(address) >= 2 and address[1] in _BLOCKED_LOCAL_PORTS:
        raise OSError(f"테스트 중 로컬 Ollama 접속 차단: {address!r} — LLM·임베딩 호출은 mock으로 바꾸세요(tests/conftest.py)")
    if not _is_local(address):
        raise OSError(f"테스트 중 외부 네트워크 접속 차단: {address!r} — 외부 호출은 mock으로 바꾸세요(tests/conftest.py)")
    return _real_connect(self, address)


socket.socket.connect = _guarded_connect  # type: ignore[method-assign]


# 로그인 시도 제한(2026-11-27, 개선 제안 5-2)은 프로세스 메모리에 실패 수를 센다 — 테스트들이 같은 주소("testclient")로
# 틀린 비밀번호를 여러 번 넣어 보므로, 테스트마다 비운다(앞 테스트의 실패가 뒤 테스트의 로그인을 막지 않게).
import pytest  # noqa: E402


@pytest.fixture(autouse=True)
def _reset_login_guard():
    from hair_platform import login_guard

    login_guard.reset_all()
    yield


# 평가 기준·플랫폼 기본 모델은 모듈에 캐시된다(`evaluation_config.configure`·`model_options.refresh`). 앞 테스트가 저장한
# 기준이나 지정한 기본 모델이 뒤 테스트로 새면, 기본 켬인 LLM 채점(2026-12-07)이 뒤 테스트의 가짜 모델 호출을 부르거나 골든셋이
# 남의 기준(예: A 1.0)으로 채점된다. 테스트마다 끝나면 비운다(필요한 테스트는 `create_app()`이 다시 읽는다).
@pytest.fixture(autouse=True)
def _reset_evaluation_globals():
    yield
    from hair_platform import evaluation_config, model_options

    evaluation_config.configure(None)  # type: ignore[arg-type]
    model_options._PLATFORM_DEFAULT.clear()
    model_options._AUXILIARY.clear()


# 나빠진 변경·퇴역 후보(`agent_changes`)는 인박스가 20초마다 다시 세지 않도록 모듈에 결과를 잠깐(120초) 캐시한다
# (2026-12-01, 2026-12-16). 테스트는 매번 새 DB를 쓰는데 이 캐시는 프로세스 전역이라, 앞 테스트가 채운 캐시가 같은
# 120초 안에 도는 뒤 테스트로 새어 틀린 값을 줄 수 있다 — 테스트마다 비운다.
@pytest.fixture(autouse=True)
def _reset_agent_changes_cache():
    yield
    from hair_platform import agent_changes

    agent_changes._worse_cache.clear()
    agent_changes._retire_cache = None


# 파일별 실행 시간 기록(2026-11-27, 개선 제안 6-1 — CI 병렬 묶음 나누기 `scripts/ci_shard.py`). PYTEST_DURATIONS_OUT에
# 경로를 주면 테스트 파일마다 걸린 시간(준비·실행·정리 합)을 모아 끝날 때 JSON으로 쓴다.
_DURATIONS: dict[str, float] = {}


def pytest_runtest_logreport(report):
    if os.environ.get("PYTEST_DURATIONS_OUT"):
        path = report.nodeid.split("::", 1)[0]
        _DURATIONS[path] = _DURATIONS.get(path, 0.0) + float(getattr(report, "duration", 0.0) or 0.0)


def pytest_sessionfinish(session, exitstatus):
    out = os.environ.get("PYTEST_DURATIONS_OUT")
    if out and _DURATIONS:
        import json

        with open(out, "w", encoding="utf-8") as f:
            json.dump({k: round(v, 2) for k, v in sorted(_DURATIONS.items())}, f, ensure_ascii=False, indent=0)
