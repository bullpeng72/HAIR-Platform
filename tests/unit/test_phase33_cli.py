"""Phase 33 — 통합 CLI(`hair`), 사용자 요청(2026-10-10, "실행 명령어가
너무 길고 어려워. 명령어를 짧고 명료하게 정리하고, 현행화 해줘.
명령어에 대한 도움말(--help 도움말 포함)을 가독성 높게 구현해줘").

`hair serve`/`hair bootstrap-admin`/`hair eval` 서브커맨드로
`uvicorn ... --factory --reload`/`hair-platform-bootstrap-admin
--db-path ... --username ... --password ...`/`python -m
hair_platform.eval_wiring`를 대체한다. 이 테스트는 (1) `--help`가
전부 깨끗하게 종료되는지, (2) `bootstrap-admin`이 기존 `bootstrap.py`
CLI(test_phase7의 test_gc53)와 같은 동작을 유지하는지, (3) `eval`이
운영 DB의 평가를 요약하는지(2026-12-08 — 예전엔 `eval_wiring.py` 스텁 측정을 위임했다), (4) 이번에
같이 고친 `create_app()`의 `HAIR_PLATFORM_DB_PATH` 환경변수 폴백
(이전엔 `uvicorn --factory`로 띄우면 DB 경로를 지정할 방법이 없어
매번 ":memory:"였다)이 제대로 동작하는지를
검증한다. `hair serve` 자체(uvicorn.run 호출)는 프로세스를 블로킹
시키므로 단위 테스트로 실행하지 않는다 — 실서버 기동으로 수동 확인.
단, uvicorn.run/threading.Timer를 모킹해 "브라우저 자동 열기 예약"
로직(사용자 요청, 2026-10-10, "자동으로 브라우저가 실행되고 8000번
포트 열리도록 개선해줘")만은 블로킹 없이 검증한다."""

from __future__ import annotations

from unittest.mock import patch

import pytest

from hair_platform import cli
from hair_platform.app import create_app


def test_gc_help_lists_all_subcommands(capsys):
    with pytest.raises(SystemExit) as exc:
        cli.main(["--help"])
    assert exc.value.code == 0
    out = capsys.readouterr().out
    assert "serve" in out
    assert "bootstrap-admin" in out
    assert "reset-data" in out
    assert "eval" in out


# ---------- 사용자 요청(2026-10-12, "hair 입력시 간단한 도움말 출력되도록
# 개선, hair --help/hair 명령어 --help 시 상세 도움말 출력, hair --version
# 추가") ----------


def test_gc_no_subcommand_prints_brief_help_and_exits_zero(capsys):
    # 이전엔 subparsers가 required=True라 "command가 필요하다" 에러(exit 2)였다
    # — 이제는 에러가 아니라 짧은 안내를 보여주고 성공 종료해야 한다.
    code = cli.main([])
    assert code == 0
    out = capsys.readouterr().out
    assert "serve" in out
    assert "bootstrap-admin" in out
    assert "reset-data" in out
    assert "eval" in out
    assert "--help" in out


def test_gc_no_subcommand_help_is_shorter_than_full_help(capsys):
    cli.main([])
    brief = capsys.readouterr().out
    with pytest.raises(SystemExit):
        cli.main(["--help"])
    full = capsys.readouterr().out
    assert len(brief) < len(full)


def test_gc_version_flag_exits_cleanly_with_version_string(capsys):
    with pytest.raises(SystemExit) as exc:
        cli.main(["--version"])
    assert exc.value.code == 0
    out = capsys.readouterr().out
    assert out.strip().startswith("hair ")


@pytest.mark.parametrize(
    "subcommand", ["serve", "bootstrap-admin", "reset-data", "eval"]
)
def test_gc_subcommand_help_exits_cleanly_with_output(subcommand, capsys):
    with pytest.raises(SystemExit) as exc:
        cli.main([subcommand, "--help"])
    assert exc.value.code == 0
    assert capsys.readouterr().out.strip()


def test_gc_bootstrap_admin_missing_required_args_exits_nonzero():
    with pytest.raises(SystemExit) as exc:
        cli.main(["bootstrap-admin"])  # -u/-p 없음
    assert exc.value.code != 0


def test_gc_bootstrap_admin_subcommand_creates_first_user_then_refuses(
    tmp_path, capsys
):
    db_path = str(tmp_path / "hair.db")

    code = cli.main(["bootstrap-admin", "-u", "admin", "-p", "pw", "-d", db_path])
    assert code == 0
    assert "생성 완료" in capsys.readouterr().out

    code = cli.main(["bootstrap-admin", "-u", "another", "-p", "pw", "-d", db_path])
    assert code == 1
    assert "최초 1회만" in capsys.readouterr().err


def test_gc_bootstrap_admin_db_path_defaults_to_hair_db(tmp_path, monkeypatch):
    """CI 회귀(2026-12-21) — 저장소 체크아웃엔 `hair.db`가 없어(gitignore됨) 실패했다. 홈 폴더에 `hair.db`가
    있을 때만 그걸 기본값으로 쓴다는 규칙(env_setup.default_path)을 직접 재현해 검증한다. 실행 당시 폴더
    (CWD)는 더는 안 본다(2026-12-22 — 그걸 보면 홈에서 실행할 때만 로그인되는 문제가 있었다)."""
    monkeypatch.setattr(cli.env_setup.Path, "home", classmethod(lambda cls: tmp_path))
    (tmp_path / "hair.db").write_text("", encoding="utf-8")
    args = cli._build_parser().parse_args(["bootstrap-admin", "-u", "a", "-p", "b"])
    assert args.db_path == str(tmp_path / "hair.db")


# ---------- `hair reset-data`(사용자 요청, 2026-10-27, "pip 설치나 패키지
# 배포시 에이전트와 도구/스킬 정보는 포함하고, 나머지 다른 정보들은
# 초기화 상태로 배포되도록") ----------


def test_gc_reset_data_db_path_defaults_to_hair_db(tmp_path, monkeypatch):
    monkeypatch.setattr(cli.env_setup.Path, "home", classmethod(lambda cls: tmp_path))
    (tmp_path / "hair.db").write_text("", encoding="utf-8")
    args = cli._build_parser().parse_args(["reset-data"])
    assert args.db_path == str(tmp_path / "hair.db")
    assert args.yes is False


def test_gc_reset_data_yes_flag_skips_confirmation_prompt(
    tmp_path, capsys, monkeypatch
):
    db_path = str(tmp_path / "hair.db")

    def _fail_if_called(_prompt):
        raise AssertionError("확인 프롬프트가 뜨면 안 된다(--yes)")

    monkeypatch.setattr("builtins.input", _fail_if_called)
    code = cli.main(["reset-data", "-d", db_path, "--yes"])
    assert code == 0
    out = capsys.readouterr().out
    assert "초기화 완료" in out


def test_gc_reset_data_without_yes_cancels_on_non_y_answer(
    tmp_path, capsys, monkeypatch
):
    db_path = str(tmp_path / "hair.db")
    # 먼저 한 번 띄워 DB 파일 자체는 만들어 둔다(초기화 대상이 있어야
    # "취소"가 의미 있는 시나리오가 된다).
    cli.main(["bootstrap-admin", "-u", "admin", "-p", "pw", "-d", db_path])
    capsys.readouterr()

    monkeypatch.setattr("builtins.input", lambda _prompt: "n")
    code = cli.main(["reset-data", "-d", db_path])
    assert code == 1
    assert "취소했습니다" in capsys.readouterr().out

    # 취소했으니 방금 만든 admin 계정이 그대로 남아 있어야 한다.
    from hair_platform import db as db_module

    conn = db_module.get_connection(db_path)
    assert conn.execute("SELECT COUNT(*) AS c FROM users").fetchone()["c"] == 1
    conn.close()


def test_gc_reset_data_without_yes_and_no_stdin_gives_clean_message(
    tmp_path, capsys, monkeypatch
):
    """실측(2027-01-01, 전수 기능 테스트)으로 찾은 버그 — 표준입력이 없는(cron·CI 등) 비대화형 실행에서
    `--yes` 없이 부르면 EOFError traceback이 그대로 떴다. `--yes`를 쓰라는 안내와 함께 깔끔히 취소돼야 한다."""
    db_path = str(tmp_path / "hair.db")

    def _eof(_prompt):
        raise EOFError

    monkeypatch.setattr("builtins.input", _eof)
    code = cli.main(["reset-data", "-d", db_path])
    assert code == 1
    out = capsys.readouterr().out
    assert "--yes" in out and "취소했습니다" in out
    assert "Traceback" not in out


def test_gc_reset_data_then_bootstrap_admin_end_to_end(tmp_path, capsys, monkeypatch):
    """CLI epilog이 안내하는 실제 흐름(리셋 → 재부트스트랩)을 그대로
    실행해본다."""
    db_path = str(tmp_path / "hair.db")
    cli.main(["bootstrap-admin", "-u", "admin", "-p", "pw", "-d", db_path])
    capsys.readouterr()

    code = cli.main(["reset-data", "-d", db_path, "--yes"])
    assert code == 0

    code = cli.main(["bootstrap-admin", "-u", "admin2", "-p", "pw2", "-d", db_path])
    assert code == 0
    assert "생성 완료" in capsys.readouterr().out

    from hair_platform import db as db_module

    conn = db_module.get_connection(db_path)
    assert conn.execute("SELECT COUNT(*) AS c FROM users").fetchone()["c"] == 1
    # 2026-11-08 "콘텐츠 카피라이팅" 추가(사업/기획 업무 처리 파이프라인
    # 신설, AGENT_SPECS 정규 목록에 포함)로 22 → 23. 2026-11-11 "데이터
    # 분석가"/"제안서 작성자"/"실적 보고서 작성자" 추가로 23 → 26.
    assert conn.execute("SELECT COUNT(*) AS c FROM agent_pool").fetchone()["c"] == 39  # +3: 인사 업무 영역 Agent(2026-11-26), +3: 업무 문서 파이프라인 Agent(2026-11-21), +7: 업무 영역 템플릿(2026-11-24)
    conn.close()


def test_gc_serve_db_path_defaults_to_hair_db(tmp_path, monkeypatch):
    monkeypatch.setattr(cli.env_setup.Path, "home", classmethod(lambda cls: tmp_path))
    (tmp_path / "hair.db").write_text("", encoding="utf-8")
    args = cli._build_parser().parse_args(["serve"])
    assert args.db_path == str(tmp_path / "hair.db")
    assert args.host == "127.0.0.1"
    assert args.port == 8000
    assert args.reload is False
    assert args.no_browser is False


# ---------- `hair serve` 브라우저 자동 열기(사용자 요청, 2026-10-10) ----------
# uvicorn.run()은 블로킹이므로 실제로 서버를 띄우지 않고 uvicorn.run과 threading.Thread를 모킹해
# "무엇을 시작했는지"만 검증한다. 2026-11-25(사용자 보고 — 브라우저가 서버보다 먼저 열려 "연결할 수
# 없음", 매번 새로고침): 1.5초 고정 지연(threading.Timer) 대신 서버가 응답할 때까지 기다렸다 연다.


def test_gc_serve_starts_browser_waiter_by_default():
    with patch("uvicorn.run") as mock_run, patch("threading.Thread") as mock_thread:
        code = cli.main(["serve"])
    assert code == 0
    mock_run.assert_called_once()
    mock_thread.assert_called_once()
    assert mock_thread.call_args.kwargs["target"] is cli._open_browser_when_ready
    assert mock_thread.call_args.kwargs["args"] == ("http://127.0.0.1:8000/",)
    mock_thread.return_value.start.assert_called_once()


def test_gc_serve_no_browser_flag_skips_scheduling():
    with patch("uvicorn.run") as mock_run, patch("threading.Thread") as mock_thread:
        code = cli.main(["serve", "--no-browser"])
    assert code == 0
    mock_run.assert_called_once()
    mock_thread.assert_not_called()


def test_gc_serve_wildcard_host_opens_localhost_in_browser():
    with patch("uvicorn.run"), patch("threading.Thread") as mock_thread:
        cli.main(["serve", "--host", "0.0.0.0", "--port", "9000"])
    assert mock_thread.call_args.kwargs["args"] == ("http://127.0.0.1:9000/",)


def test_browser_opens_only_after_server_answers():
    """서버가 늦게 떠도(여기선 0.6초 뒤) 응답한 뒤에야 브라우저를 연다 — 먼저 열리면 "연결할 수 없음"."""
    import http.server
    import socket
    import threading
    import time

    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    url = f"http://127.0.0.1:{port}/"
    started = {}

    class _Quiet(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.end_headers()

        def log_message(self, *a):  # pyright: ignore[reportIncompatibleMethodOverride]
            pass

    def late_server():
        time.sleep(0.6)
        srv = http.server.HTTPServer(("127.0.0.1", port), _Quiet)
        started["at"] = time.monotonic()
        threading.Thread(target=srv.handle_request, daemon=True).start()

    threading.Thread(target=late_server, daemon=True).start()
    opened = {}
    with patch("webbrowser.open", side_effect=lambda u: opened.update(url=u, at=time.monotonic())):
        assert cli._open_browser_when_ready(url, timeout=10, interval=0.05) is True
    assert opened["url"] == url and opened["at"] >= started["at"]


def test_browser_still_opens_after_timeout_when_server_never_answers():
    import socket

    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]  # 아무도 듣지 않는 포트
    with patch("webbrowser.open") as mock_open:
        assert cli._open_browser_when_ready(f"http://127.0.0.1:{port}/", timeout=0.3, interval=0.05) is False
    mock_open.assert_called_once()


# ---------- `hair serve --host <비-루프백>` 세션 키 경고(사용자 요청,
# 2026-11-03, "사내망을 통해 다른 사용자도 접속하도록 개선 방안을
# 제안해줘" → "1번, 2번 진행") ----------


def test_gc_serve_warns_when_non_loopback_host_without_secret_key(
    capsys, monkeypatch
):
    monkeypatch.delenv("HAIR_PLATFORM_SECRET_KEY", raising=False)
    # 실측으로 발견한 버그(2026-11-03) — `_cmd_serve()`가 `create_app()`과
    # 같은 시점에 `load_dotenv()`를 불러 `.env`를 읽는다(거짓 경고 방지).
    # 이 저장소의 실제 `.env`에는 개발자가 지정해둔 키가 있을 수 있어,
    # 패치 안 하면 이 테스트가 로컬 `.env` 내용에 좌우된다 — no-op으로
    # 바꿔 격리한다.
    with (
        patch("hair_platform.cli.load_dotenv"),
        patch("uvicorn.run"),
        patch("threading.Timer"),
    ):
        cli.main(["serve", "--host", "0.0.0.0", "--no-browser"])
    err = capsys.readouterr().err
    assert "HAIR_PLATFORM_SECRET_KEY" in err
    assert "0.0.0.0" in err


def test_gc_serve_no_warning_for_loopback_host_without_secret_key(
    capsys, monkeypatch
):
    monkeypatch.delenv("HAIR_PLATFORM_SECRET_KEY", raising=False)
    with (
        patch("hair_platform.cli.load_dotenv"),
        patch("uvicorn.run"),
        patch("threading.Timer"),
    ):
        cli.main(["serve", "--host", "127.0.0.1", "--no-browser"])
    err = capsys.readouterr().err
    assert err == ""


def test_gc_serve_no_warning_when_secret_key_is_set(capsys, monkeypatch):
    monkeypatch.setenv("HAIR_PLATFORM_SECRET_KEY", "a-real-random-secret")
    with patch("uvicorn.run"), patch("threading.Timer"):
        cli.main(["serve", "--host", "0.0.0.0", "--no-browser"])
    err = capsys.readouterr().err
    assert err == ""


def test_gc_eval_subcommand_summarizes_the_real_evaluations(tmp_path, capsys):
    """`hair eval`(2026-12-08) — 예전 스텁 측정(`eval_wiring.py`) 대신 운영 DB의 평가 요약(읽기만)."""
    import json as _json

    from hair_platform import db as db_module

    path = tmp_path / "hair.db"
    conn = db_module.get_connection(str(path))
    db_module.init_schema(conn)
    conn.close()
    assert cli.main(["eval", "--db-path", str(path)]) == 0
    out = capsys.readouterr().out
    assert "평가 0건" in out and "사람 판정 0건" in out
    assert cli.main(["eval", "--db-path", str(path), "--json"]) == 0
    data = _json.loads(capsys.readouterr().out)
    assert data["team"]["sample_count"] == 0 and data["calibration"]["samples"] == 0
    assert cli.main(["eval", "--db-path", str(tmp_path / "none.db")]) == 1  # 없는 DB를 새로 만들지 않는다
    assert not (tmp_path / "none.db").exists()


# ---------- create_app()의 HAIR_PLATFORM_DB_PATH 환경변수 폴백 ----------
# (`hair serve`가 --reload 재시작 시 팩토리를 인자 없이 재호출하므로
# db_path를 넘길 유일한 통로 — 새로 발견/수정한 갭)


def test_gc_create_app_defaults_to_memory_without_env_var(monkeypatch):
    monkeypatch.delenv("HAIR_PLATFORM_DB_PATH", raising=False)
    app = create_app()
    conn = app.state.db
    conn.execute(
        "INSERT INTO users (username, password_hash, role) VALUES ('x','x','admin')"
    )
    conn.commit()

    app2 = create_app()  # 인자 없음 — 환경변수도 없으니 또 다른 :memory:
    count = app2.state.db.execute("SELECT COUNT(*) AS c FROM users").fetchone()["c"]
    assert count == 0  # 서로 다른 인메모리 DB라 방금 넣은 행이 안 보인다


def test_gc_create_app_honors_db_path_env_var(monkeypatch, tmp_path):
    db_path = str(tmp_path / "env.db")
    monkeypatch.setenv("HAIR_PLATFORM_DB_PATH", db_path)

    app = create_app()
    app.state.db.execute(
        "INSERT INTO users (username, password_hash, role) VALUES ('y','y','admin')"
    )
    app.state.db.commit()

    app2 = create_app()  # 같은 파일을 다시 연다 — 데이터가 남아있어야 한다
    count = app2.state.db.execute("SELECT COUNT(*) AS c FROM users").fetchone()["c"]
    assert count == 1


def test_gc_create_app_explicit_db_path_overrides_env_var(monkeypatch, tmp_path):
    monkeypatch.setenv("HAIR_PLATFORM_DB_PATH", str(tmp_path / "env.db"))
    explicit_path = str(tmp_path / "explicit.db")

    app = create_app(explicit_path)
    app.state.db.execute(
        "INSERT INTO users (username, password_hash, role) VALUES ('z','z','admin')"
    )
    app.state.db.commit()

    # 명시적으로 넘긴 경로가 우선이었는지 — env.db가 아니라 explicit.db에
    # 쓰였어야 하므로, env.db로 새로 열면 비어 있어야 한다.
    app_env = create_app(str(tmp_path / "env.db"))
    count = app_env.state.db.execute("SELECT COUNT(*) AS c FROM users").fetchone()["c"]
    assert count == 0


# ---------- 도움말 현행화(2026-11-25, "agent-evaluator 리포트 생성 등 추가된 기능에 맞춰 --help 오류 수정") ----------


def _sub_help(capsys, subcommand: str) -> str:
    with pytest.raises(SystemExit):
        cli.main([subcommand, "--help"])
    return capsys.readouterr().out


def test_gc_eval_help_describes_the_summary(capsys):
    out = _sub_help(capsys, "eval")
    assert "확인할 점 정확도" in out and "--db-path" in out and "--json" in out
    assert "results/" not in out  # 예전 스텁 측정의 결과 파일은 없다


def _readme_text() -> str:
    from pathlib import Path

    return (Path(__file__).resolve().parents[2] / "README.md").read_text(encoding="utf-8")


def test_gc_reset_data_help_matches_wipe_tables_and_agent_count(capsys):
    # `--help`는 가독성을 위해 2026-12-31에 요약으로 바뀌었다 — 표 단위 전체 목록은
    # README.md "7.3 데이터 초기화" 절이 맡고, 새로 지우게/남기게 된 항목은 거기서 빠지지 않게 본다.
    from hair_platform import data_admin
    from hair_platform import db as db_module

    readme = _readme_text()
    conn = db_module.get_connection(":memory:")
    db_module.init_schema(conn)
    agents = conn.execute("SELECT COUNT(*) AS c FROM agent_pool").fetchone()["c"]
    assert f"기본 에이전트 {agents}종" in readme
    assert "evaluation_reports" in data_admin._FACTORY_RESET_WIPE_TABLES
    for phrase in ("평가 HTML 리포트", "정기 실행", "이벤트 트리거", "API 키", "모델 성능 테스트", "평가 기준"):
        assert phrase in readme

    out = _sub_help(capsys, "reset-data")
    assert "README.md" in out and "7.3" in out


def test_gc_serve_help_lists_env_vars(capsys):
    # HAIR_EVAL_HTML_REPORT·HAIR_COOKIE_SECURE·HAIR_TRUSTED_ORIGINS는 2026-12-31부터 가독성을 위해
    # --help 요약에서 빠지고 README.md "환경변수" 절에만 있다 — --help엔 가장 핵심적인 것만 남는다.
    out = _sub_help(capsys, "serve")
    for var in ("HAIR_PLATFORM_SECRET_KEY", "HAIR_WORKER_MODE", "HAIR_SESSION_IDLE_HOURS"):
        assert var in out

    readme = _readme_text()
    for var in ("HAIR_EVAL_HTML_REPORT", "HAIR_COOKIE_SECURE", "HAIR_TRUSTED_ORIGINS"):
        assert var in readme
