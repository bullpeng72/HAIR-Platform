"""커스텀 Python 도구의 제한된 로컬 실행(2026-12-02, SW 아키텍처·QC 점검 P0-2). 예전엔 Docker가 없으면 서버의 환경변수
전부(API 키·비밀 키)와 작업 폴더(hair.db·.env)를 물려받고 자원 제한 없이 돌았다."""

from __future__ import annotations

import shutil
import sys

import pytest

from hair_platform import env_setup, pool_registry, sandbox, system_status
from hair_platform import reference_pipeline_seeds as seeds

needs_posix = pytest.mark.skipif(sys.platform == "win32", reason="resource 모듈(POSIX) 기반 제한")


@pytest.fixture
def no_docker(monkeypatch):
    real = shutil.which
    monkeypatch.setattr(shutil, "which", lambda name: None if name == "docker" else real(name))
    monkeypatch.delenv("HAIR_TOOL_SANDBOX", raising=False)


def _run(body: str, arg: str = "입력", timeout: int = 5):
    return sandbox.run_python_script(body + "\nimport sys\nprint(tool_fn(sys.argv[1]))\n", [arg], timeout=timeout)


@needs_posix
def test_secrets_and_server_folder_are_not_passed(no_docker, monkeypatch, tmp_path):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-should-not-leak")
    monkeypatch.chdir(tmp_path)
    (tmp_path / ".env").write_text("SECRET=1")
    r = _run("import os\ndef tool_fn(q):\n    return [os.environ.get('OPENAI_API_KEY'), os.path.exists('.env'), os.getcwd()]")
    assert r.ok, r.stderr
    assert "sk-should-not-leak" not in r.stdout and "False" in r.stdout and str(tmp_path) not in r.stdout


@needs_posix
def test_korean_input_and_reference_tools_still_work(no_docker):
    assert _run("def tool_fn(q):\n    return q + ' 처리됨'", "매출 42").stdout.strip() == "매출 42 처리됨"
    for name, _d, source, timeout in seeds.TOOL_SPECS:
        out = pool_registry._run_custom_python_tool(source, "{}", timeout)
        assert not out.startswith("(도구 실행 오류"), (name, out)


@needs_posix
def test_network_and_new_processes_are_blocked(no_docker):
    net = _run("import urllib.request\ndef tool_fn(q):\n    return urllib.request.urlopen('http://127.0.0.1:9').status")
    assert not net.ok and "네트워크를 쓸 수 없습니다" in net.stderr
    proc = _run("import os\ndef tool_fn(q):\n    return os.popen('echo spawned').read()")
    assert not proc.ok and "spawned" not in proc.stdout


@needs_posix
def test_cpu_loop_and_huge_output_are_stopped(no_docker):
    loop = _run("def tool_fn(q):\n    while True:\n        pass", timeout=2)
    assert not loop.ok
    big = _run("def tool_fn(q):\n    return 'x' * 5_000_000")
    assert not big.ok and len(big.stdout) <= sandbox.LOCAL_OUTPUT_LIMIT_BYTES


def test_strict_mode_refuses_without_docker(no_docker, monkeypatch):
    monkeypatch.setenv("HAIR_TOOL_SANDBOX", "docker")
    assert sandbox.tool_isolation() == "blocked"
    r = _run("def tool_fn(q):\n    return 1")
    assert not r.ok and "HAIR_TOOL_SANDBOX=docker" in r.stderr


def test_setting_is_documented_and_validated():
    assert "HAIR_TOOL_SANDBOX" in [v.key for v in env_setup.ENV_VARS]
    assert any("HAIR_TOOL_SANDBOX" in m for _lvl, m in env_setup.cross_check({"HAIR_TOOL_SANDBOX": "off"}))


def test_system_status_shows_tool_isolation(client_and_conn, no_docker, monkeypatch):
    _, conn = client_and_conn

    def item():
        return next(i for s in system_status.summary(conn)["sections"] for i in s["items"] if i["key"] == "tool_sandbox")

    assert item()["status"] == "ok" and "제한된 로컬 실행" in item()["detail"]
    monkeypatch.setenv("HAIR_TOOL_SANDBOX", "docker")
    assert item()["status"] == "warn"
