"""삼킨 오류를 보이게(2026-12-02, SW 아키텍처·QC 점검 #6). 넓은 `except Exception` 120곳 중 73곳이 오류를 아무
데도 남기지 않았고 로깅 설정도 없었다 — 기능이 조용히 실패해도 알 길이 없었다."""

from __future__ import annotations

import ast
import logging
import pathlib

import pytest

from hair_platform import diagnostics, login_guard, system_status

SRC = pathlib.Path(diagnostics.__file__).parent


@pytest.fixture(autouse=True)
def _clean():
    diagnostics.reset()
    yield
    diagnostics.reset()


def test_first_occurrence_warns_with_traceback_then_quiet(caplog):
    caplog.set_level(logging.DEBUG, logger="hair_platform")
    for _ in range(3):
        try:
            raise ValueError("깨진 값")
        except ValueError as exc:
            diagnostics.swallowed("모듈.함수", exc)
    warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert len(warnings) == 1 and warnings[0].exc_info is not None  # 첫 번째만 경고·전체 traceback
    assert sum(r.levelno == logging.DEBUG for r in caplog.records) == 2
    site = diagnostics.snapshot()[0]
    assert site["where"] == "모듈.함수" and site["count"] == 3 and site["last_error"] == "ValueError: 깨진 값"


def test_swallowed_never_raises():
    class Weird(Exception):
        def __str__(self):
            raise RuntimeError("str 실패")

    diagnostics.swallowed("x", Weird())  # 기록이 실패해도 원래 동작을 바꾸지 않는다


def test_real_site_is_counted(monkeypatch):
    class Broken:
        def execute(self, *a, **k):
            raise RuntimeError("DB 잠김")

    monkeypatch.setattr(login_guard, "_CONN", Broken())
    assert login_guard._db_left(["u"]) == 0.0  # 동작은 예전 그대로(로그인을 막지 않음)
    assert diagnostics.snapshot()[0]["where"] == "login_guard._db_left"


def test_system_status_shows_swallowed_errors(client_and_conn):
    _, conn = client_and_conn
    item = next(i for s in system_status.summary(conn)["sections"] for i in s["items"] if i["key"] == "swallowed")
    assert item["status"] == "ok"
    diagnostics.swallowed("vectorstore.search", RuntimeError("임베딩 서버 없음"))
    item = next(i for s in system_status.summary(conn)["sections"] for i in s["items"] if i["key"] == "swallowed")
    assert item["status"] == "warn" and "vectorstore.search" in item["detail"] and "임베딩 서버 없음" in item["detail"]


def test_no_broad_except_leaves_no_trace():
    """새로 넣는 `except Exception`도 오류를 다시 던지거나, 기록하거나(로그·`diagnostics.swallowed`), 오류 내용을 쓰게
    한다(작업·메시지 상태 등). 아무 흔적 없이 넘어가는 곳이 다시 생기면 실패한다."""
    offenders = []
    for f in sorted(SRC.glob("*.py")):
        if f.name == "diagnostics.py":
            continue
        for node in ast.walk(ast.parse(f.read_text())):
            if not (isinstance(node, ast.ExceptHandler) and isinstance(node.type, ast.Name)
                    and node.type.id in ("Exception", "BaseException")):
                continue
            body = ast.Module(body=node.body, type_ignores=[])
            dump = ast.dump(body)
            if any(isinstance(n, ast.Raise) for n in ast.walk(body)):
                continue
            if any(k in dump for k in ("logger", "'warning'", "'exception'", "'error'", "'debug'", "log.", "swallowed")):
                continue
            if node.name and any(isinstance(n, ast.Name) and n.id == node.name for n in ast.walk(body)):
                continue
            offenders.append(f"{f.name}:{node.lineno}")
    assert offenders == [], "흔적 없이 오류를 삼키는 곳: " + ", ".join(offenders)


def test_logging_is_configured_once_without_duplicating(monkeypatch):
    monkeypatch.setattr(diagnostics, "_CONFIGURED", False)
    before = list(diagnostics.log.handlers)
    diagnostics.configure_logging()
    diagnostics.configure_logging()
    # pytest가 루트 로거에 처리기를 달아 두었으므로 더하지 않는다(같은 줄이 두 번 찍히지 않게)
    assert diagnostics.log.handlers == before
