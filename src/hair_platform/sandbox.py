"""Job Queue 샌드박스는 Docker 컨테이너다.

`--cpus`·`--memory`로 리소스 쿼터, `--network=none`으로 아웃바운드 차단, 타임아웃으로
실행시간을 제한한다. Docker가 설치되지 않은 환경(이 저장소의 개발/CI 샌드박스 포함)
에서는 실제 실행을 **건너뛰고 그 사실을 명시적으로 알린다** — 성공으로 위장하지 않는다.
실제 격리 동작 검증은 Docker가 설치된 환경에서 별도로 확인해야 한다(오픈 이슈).
"""

from __future__ import annotations

import shutil
import subprocess
from dataclasses import dataclass


@dataclass
class SandboxResult:
    ok: bool
    stdout: str = ""
    stderr: str = ""
    skipped: bool = False


def build_docker_command(
    script: str,
    *,
    cpus: str = "1",
    memory: str = "512m",
    args: list[str] | None = None,
) -> list[str]:
    """격리 옵션을 담은 `docker run` 명령을 구성한다(실행하지 않음).

    `args`(2026-10-13, "@데코레이터 툴을 추가 생성할 수 있는 기능" 추가) —
    `python -c script`에 이어붙는 추가 인자(`sys.argv[1:]`). 커스텀 Tool
    실행 시 질의 문자열을 코드에 문자열 포매팅으로 끼워 넣지 않고 별도
    프로세스 인자로 넘기기 위함(인젝션 방지 — 기존 smoke-test 호출부는
    `args`를 안 넘기므로 동작이 그대로 유지된다)."""
    return [
        "docker",
        "run",
        "--rm",
        f"--cpus={cpus}",
        f"--memory={memory}",
        "--network=none",
        "python:3.11-slim",
        "python",
        "-c",
        script,
        *(args or []),
    ]


# 사용자 요청(2026-10-13, "@데코레이터 툴을 추가 생성할 수 있는 기능을
# 제공해줘") — 관리자가 Tool Pool에 Python 함수 소스를 직접 등록하면
# "실행 중인 CrewAI Agent가 그 Tool을 부를 때마다" 이 함수가 그 소스를
# 돌린다. `run_smoke_test_in_sandbox()`와 달리 **Docker가 없다고
# 조용히 건너뛸 수 없다** — smoke-test는 "검증을 생략해도 생성 자체는
# 끝난다"지만, 이건 실제로 그 자리에서 값을 반환해야 하는 살아있는 Tool
# 호출이라 건너뛰면 Agent가 그 턴을 완료할 수 없다. 그래서 Docker가 있으면
# 격리 실행하고, 없으면 **평범한 subprocess로 폴백**한다(네트워크/자원
# 격리는 없음 — 프로세스 분리와 타임아웃만 보장). 이 함수를 호출하는
# 쪽(`pool_registry.create_tool()`)이 `custom_python` 종류를 admin
# 전용으로 막아, "이미 mcp_stdio로 임의 프로세스를 띄울 수 있는" 같은
# 신뢰 수준의 사람만 쓸 수 있게 한다 — 이건 테넌트 격리가 아니라 관리자
# 신뢰 경계라는 걸 정직하게 기록해둔다.
def run_python_script(
    script: str,
    args: list[str] | None = None,
    *,
    cpus: str = "1",
    memory: str = "512m",
    timeout: int = 10,
) -> SandboxResult:
    """`script`(`python -c`로 실행할 소스)를 Docker가 있으면 격리 실행하고, 없으면 제한된 로컬 실행
    (`_run_restricted_local`)으로 돌린다. `HAIR_TOOL_SANDBOX=docker`면 Docker가 없을 때 실행하지 않는다."""
    isolation = tool_isolation()
    if isolation == "blocked":
        return SandboxResult(ok=False, stderr=BLOCKED_MESSAGE)
    if isolation == "restricted_local":
        return _run_restricted_local(script, args or [], memory=memory, timeout=timeout)
    command = build_docker_command(script, cpus=cpus, memory=memory, args=args)
    try:
        proc = subprocess.run(
            command, capture_output=True, text=True, timeout=timeout, check=False
        )
        return SandboxResult(
            ok=proc.returncode == 0, stdout=proc.stdout, stderr=proc.stderr
        )
    except subprocess.TimeoutExpired:
        return SandboxResult(ok=False, stderr="sandbox timeout")
    except OSError as exc:
        return SandboxResult(ok=False, stderr=f"sandbox launch failed: {exc}")


# ---------------------------------------------------------------- 제한된 로컬 실행(2026-12-02, P0-2)
# SW 아키텍처·QC 점검 P0-2 — Docker가 없으면 커스텀 Python 도구가 PATH의 `python3`으로 **서버의 환경변수 전부**
# (OPENAI_API_KEY·HAIR_PLATFORM_SECRET_KEY 등)와 **서버 작업 폴더**(hair.db·.env가 있는 곳)를 그대로 물려받고, 자원
# 제한 없이(타임아웃만) 돌았다. 기본 도구(수치 데이터 분석기·차트 생성기 등)는 호출마다 이 경로를 탄다(Docker 없는 PC면
# 매번). 코드는 admin이 쓰지만 입력은 모델이 정하고, 모델은 지식 문서·웹 내용에 휘둘릴 수 있다.
#
# 이제 Docker가 없으면:
# - 서버와 같은 인터프리터를 격리 모드로(`-I`: PYTHON* 환경변수·작업 폴더 경로 무시, `-X utf8`: 한글 입력을 로캘과
#   무관하게 UTF-8로)
# - 빈 임시 작업 폴더(끝나면 지움), 환경변수는 PATH·HOME·TMPDIR(임시 폴더)만 — 비밀 값이 넘어가지 않는다
# - 자식 프로세스가 시작하자마자 자기 자원을 제한한다(서버가 여러 스레드라 `preexec_fn`은 쓰지 않는다): CPU 시간,
#   메모리(OS가 허용하면), 파일 크기, 열린 파일 수, **새 프로세스 금지**(셸 명령을 띄우도록 꾀어도 실패)
# - 네트워크는 Python 수준에서 막는다(`socket`이 오류) — 최선 노력일 뿐 보안 경계가 아니다(진짜 격리는 Docker)
# - 출력은 크기 제한(1MB)이 걸린 파일로 받는다(파이프로 무한히 받아 서버 메모리를 채우지 않게)
#
# `HAIR_TOOL_SANDBOX=docker`면 Docker가 없을 때 아예 실행하지 않는다(운영 배포에서 격리를 강제할 때).

TOOL_SANDBOX_MODES = ("auto", "docker")
BLOCKED_MESSAGE = (
    "Docker가 없어 커스텀 도구를 실행하지 않습니다(HAIR_TOOL_SANDBOX=docker) — 서버 PC에 Docker를 설치하거나 "
    "설정을 auto로 바꾸세요"
)
LOCAL_OUTPUT_LIMIT_BYTES = 1_000_000
_NOFILE_LIMIT = 64


def tool_sandbox_mode() -> str:
    import os

    value = (os.environ.get("HAIR_TOOL_SANDBOX") or "auto").strip().lower()
    return value if value in TOOL_SANDBOX_MODES else "auto"


def tool_isolation() -> str:
    """커스텀 도구가 지금 어떻게 실행되는가 — docker | restricted_local | blocked."""
    if shutil.which("docker") is not None:
        return "docker"
    return "blocked" if tool_sandbox_mode() == "docker" else "restricted_local"


def _memory_bytes(memory: str) -> int:
    units = {"k": 1024, "m": 1024**2, "g": 1024**3}
    m = memory.strip().lower()
    return int(float(m[:-1]) * units[m[-1]]) if m and m[-1] in units else int(m)


def _restricted_prelude(cpu_seconds: int, memory_bytes: int) -> str:
    """자식 프로세스가 도구 코드보다 먼저 실행하는 제한 코드."""
    return f"""
import resource as _hair_r, socket as _hair_s
def _hair_limit(kind, value):
    try:
        _soft, _hard = _hair_r.getrlimit(kind)
        if _hard != _hair_r.RLIM_INFINITY:
            value = min(value, _hard)
        _hair_r.setrlimit(kind, (value, _hard))
    except (ValueError, OSError, AttributeError):
        pass  # 이 OS가 지원하지 않는 제한은 건너뛴다(예: macOS의 메모리 제한)
_hair_limit(_hair_r.RLIMIT_CPU, {cpu_seconds})
_hair_limit(_hair_r.RLIMIT_FSIZE, {LOCAL_OUTPUT_LIMIT_BYTES})
_hair_limit(_hair_r.RLIMIT_NOFILE, {_NOFILE_LIMIT})
_hair_limit(_hair_r.RLIMIT_AS, {memory_bytes})
_hair_limit(_hair_r.RLIMIT_NPROC, 0)
class _HairNoNetwork(_hair_s.socket):
    def __init__(self, *args, **kwargs):
        raise OSError("커스텀 도구는 네트워크를 쓸 수 없습니다(제한된 로컬 실행)")
_hair_s.socket = _HairNoNetwork
del _hair_limit, _HairNoNetwork, _hair_r, _hair_s
"""


def _run_restricted_local(script: str, args: list[str], *, memory: str, timeout: int) -> SandboxResult:
    import os
    import sys
    import tempfile

    with tempfile.TemporaryDirectory(prefix="hair-tool-") as workdir:
        env = {"PATH": "/usr/bin:/bin", "HOME": workdir, "TMPDIR": workdir}
        full = _restricted_prelude(max(1, int(timeout)), _memory_bytes(memory)) + "\n" + script
        out_path, err_path = os.path.join(workdir, ".stdout"), os.path.join(workdir, ".stderr")
        try:
            with open(out_path, "wb") as out, open(err_path, "wb") as err:
                proc = subprocess.run(
                    [sys.executable, "-I", "-X", "utf8", "-c", full, *args],
                    stdin=subprocess.DEVNULL, stdout=out, stderr=err,
                    cwd=workdir, env=env, timeout=timeout, check=False,
                )
        except subprocess.TimeoutExpired:
            return SandboxResult(ok=False, stderr="sandbox timeout")
        except OSError as exc:
            return SandboxResult(ok=False, stderr=f"sandbox launch failed: {exc}")

        def _read(path: str) -> str:
            with open(path, "rb") as f:
                return f.read(LOCAL_OUTPUT_LIMIT_BYTES).decode("utf-8", errors="replace")

        stdout, stderr = _read(out_path), _read(err_path)
    if proc.returncode < 0:  # 신호로 끝남 — CPU 시간·출력 크기 제한 등
        stderr = (stderr + f"\n(제한을 넘어 중단됨 — 신호 {-proc.returncode}: CPU 시간·출력 크기 등)").strip()
    return SandboxResult(ok=proc.returncode == 0, stdout=stdout, stderr=stderr)


def run_smoke_test_in_sandbox(
    generated: dict,
    *,
    cpus: str = "1",
    memory: str = "512m",
    timeout: int = 60,
) -> SandboxResult:
    """생성된 Agent 스텁의 smoke-test를 샌드박스에서 실행한다."""
    script = generated.get("agents_yaml_snippet", "")
    if not script:
        return SandboxResult(ok=False, stderr="empty generation result")

    if shutil.which("docker") is None:
        return SandboxResult(
            ok=True, skipped=True, stdout="docker not installed — sandbox skipped"
        )

    command = build_docker_command(f"print({script!r})", cpus=cpus, memory=memory)
    try:
        proc = subprocess.run(
            command, capture_output=True, text=True, timeout=timeout, check=False
        )
        return SandboxResult(
            ok=proc.returncode == 0, stdout=proc.stdout, stderr=proc.stderr
        )
    except subprocess.TimeoutExpired:
        return SandboxResult(ok=False, stderr="sandbox timeout")
