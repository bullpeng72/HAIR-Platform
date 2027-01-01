"""통합 CLI — `hair` 하나로 환경변수(.env) 설정/점검·서버 실행·최초 ADMIN 계정 생성·Gate 측정을 다 한다.

사용자 요청(2026-10-10, "실행 명령어가 너무 길고 어려워. 명령어를
짧고 명료하게 정리하고, 현행화 해줘. 명령어에 대한 도움말(--help
도움말 포함)을 가독성 높게 구현해줘") — 이전까지 README가 안내하던
실행 방법은 세 가지 서로 다른 패턴이 뒤섞여 있었다:
`uvicorn hair_platform.app:create_app --factory --reload`(외부 uvicorn
CLI를 직접 호출 — 그리고 DB 경로를 지정할 방법이 아예 없어서 매번
`:memory:`로 뜨고 있었다는 걸 이번에 처음 발견),
`hair-platform-bootstrap-admin --db-path hair.db --username admin
--password '...'`(인자 4개짜리 별도 콘솔 스크립트). 전부 `hair <subcommand>`
하나의 진입점 아래로 모은다 — 기존 `bootstrap.py`의 CLI/테스트는
그대로 두고(`bootstrap_admin()` 함수만 재사용), `hair-platform-
bootstrap-admin` 콘솔 스크립트는 `hair bootstrap-admin`으로 대체돼
`pyproject.toml`에서 제거한다(두 진입점을 동시에 유지하는 대신
하나로 정리 — 이 프로젝트의 "안 쓰는 경로를 호환성 명목으로
남기지 않는다" 관례 그대로)."""

from __future__ import annotations

import argparse
import copy
import getpass
import logging
import os
import sys
from pathlib import Path

from dotenv import load_dotenv

from hair_platform import env_setup


# 사용자 보고(2026-11-12, "아무 동작없이도 메시지가 출력되는 원인을
# 분석하고, 오류 등 꼭 필요한 메시지만 노출되도록 개선해줘") — 처음엔
# `webui.py`의 멘션 알림 폴링(`startMentionNotificationPolling()`)과
# 대화 메시지 폴링, 이 두 배경 요청 경로만 걸러냈었다. 이후 사용자
# 보고(2026-11-16, 실제 서버 로그 붙여넣기 — "200 OK 와 같은 성공
# 메시지는 노출되지 않도록 개선(에러, 경고 등만 노출)")로 범위를
# 넓힌다 — 성공(2xx/3xx) 요청은 어떤 메서드·경로든 전부 조용히 하고,
# 실패(4xx/5xx)만 사람이 봐야 할 신호로 남긴다. uvicorn.access
# 핸들러에만 거는 필터라 uvicorn.error 로거(시작/종료 메시지 등)는
# 그대로 영향받지 않는다.
class _QuietAccessFilter(logging.Filter):
    """uvicorn access 로그 레코드의 `args`는 `(client_addr, method,
    path, http_version, status)` 순서다(uvicorn의 h11_impl.py
    `access_logger.info("%s - \"%s %s HTTP/%s\" %d", ...)` 호출과
    동일한 순서로 직접 확인함) — 그 외 형태(uvicorn.error 로거 등)는
    그대로 통과시킨다."""

    def filter(self, record: logging.LogRecord) -> bool:
        args = record.args
        if not isinstance(args, tuple) or len(args) < 5:
            return True
        status = args[4]
        return not isinstance(status, int) or status >= 400


def _build_log_config() -> dict:
    from uvicorn.config import LOGGING_CONFIG

    config = copy.deepcopy(LOGGING_CONFIG)
    config["filters"] = {
        "quiet_access": {"()": f"{__name__}._QuietAccessFilter"},
    }
    config["handlers"]["access"]["filters"] = ["quiet_access"]
    return config

_EPILOG_TOP = """\
예시:
  hair init                               .env 환경변수 설정 + 첫 관리자 계정까지(대화형, 최초 1회)
  hair check                              .env/환경변수 점검
  hair serve                              서버 실행 + 브라우저 자동 열기(http://127.0.0.1:8000, 홈 폴더의 hair.db 없으면 ~/.hair/hair.db)
  hair serve --port 9000 --reload         개발 중 코드 변경 자동 반영
  hair serve --no-browser                 브라우저 자동 열기 끄기(서버만 실행)
  hair worker                             작업 프로세스 실행(HAIR_WORKER_MODE=external일 때 — 웹 서버를 재시작해도 AI 실행 유지)
  hair bootstrap-admin -u admin -p 'change-me'   관리자 계정을 따로/다시 만들 때(hair init이 이미 만들었으면 필요 없음, hair reset-data 뒤에도 씀)
  hair reindex-vectors                    지식 베이스 벡터 색인을 DB에 맞춰 다시 만들기(비용 없음)
  hair reset-data                         운영 데이터 전부 초기화(에이전트·도구·스킬·파이프라인 템플릿은 유지, 팀은 '초기화 시 보호' 팀만 유지 — 지우기 전 자동 백업)
  hair backup                             지금 데이터 백업(DB+지식 벡터, .tar.gz 한 파일 — 서버가 켜져 있어도 됨)
  hair backup --list                      백업 목록
  hair export-all --out export.zip        열린 형식으로 통째로 내보내기(JSON Lines zip — 다른 시스템으로 옮길 때)
  hair restore backups/hair-backup-….tar.gz   백업으로 되돌리기(서버를 끄고 실행 — 지금 데이터는 옆에 남겨 둠)
  hair eval                               평가 요약 — 팀 평균 점수·확인할 점 정확도·사람 판정 일치(읽기만)

환경변수 목록·지금 값: hair check · 설정: hair init
서브커맨드별 자세한 옵션: hair <subcommand> --help
"""

# 사용자 요청(2026-10-12, "hair 입력시 간단한 도움말 출력되도록 개선") —
# 인자 없이 `hair`만 치면 이전엔 argparse가 "command가 필요하다"는
# 에러(exit 2)를 띄웠다. 처음 쓰는 사람 입장에서는 에러가 아니라 뭘 할 수
# 있는지 짧게 보여주는 게 맞다 — `hair --help`(아래 _EPILOG_TOP 포함,
# 상세 도움말)와는 분량을 다르게 둔다.
_BRIEF_HELP = """\
HAIR-Platform 통합 CLI — 사람과 AI 에이전트를 하나의 조직도에서 관리한다.

명령어:
  init              .env 환경변수 설정 + 첫 관리자 계정까지(최초 1회, 대화형)
  check             .env/환경변수 점검
  serve             웹 화면(UI) + API 서버 실행
  worker            작업 프로세스 실행(HAIR_WORKER_MODE=external — 웹 서버를 재시작해도 AI 실행 유지)
  bootstrap-admin   관리자 계정을 따로/다시 만들기(hair init이 이미 만들었으면 필요 없음, reset-data 뒤에도 씀)
  reset-data        운영 데이터 초기화(에이전트·도구·스킬·파이프라인 템플릿은 유지, 팀은 '초기화 시 보호' 팀만 유지)
  backup            데이터 백업(.tar.gz 한 파일) · --list로 목록
  restore           백업으로 되돌리기(서버를 끄고 실행)
  eval              평가 요약(팀 평균·확인할 점 정확도·사람 판정 일치)
  export-all        열린 형식으로 통째로 내보내기(JSON Lines zip — 다른 시스템으로 옮길 때)
  reindex-vectors   지식 베이스 벡터 색인 다시 맞추기(ChromaDB)

환경변수 목록·지금 값: hair check · 설정: hair init
자세한 도움말:       hair --help
명령어별 도움말:     hair <command> --help
버전 확인:           hair --version
"""


def _get_version() -> str:
    from hair_platform import get_version

    return get_version()


def _localize(parser: argparse.ArgumentParser) -> None:
    """argparse가 넣는 영어 문구(options·positional arguments·-h 설명)를 한국어로(2026-12-03)."""
    parser._positionals.title = "인자"
    parser._optionals.title = "옵션"
    for action in parser._actions:
        if isinstance(action, argparse._HelpAction):
            action.help = "이 도움말을 보여 주고 끝낸다"
        elif isinstance(action, argparse._VersionAction):
            action.help = "버전을 보여 주고 끝낸다"
        elif isinstance(action, argparse._SubParsersAction):
            for sub_parser in action.choices.values():
                _localize(sub_parser)


# 실행 위치에 무관하게 동작하도록(2026-12-21 실측 — 터미널마다 CWD가 달라 `hair serve`를 띄울 때마다 다른 빈
# DB·.env가 새로 생기곤 했다) 기본값은 홈 폴더에 파일이 있으면 그걸 쓰고, 없으면 늘 같은 곳(`~/.hair/`)을
# 쓴다(`env_setup.default_path`) — "지금 폴더"(실행 당시 작업 디렉터리)는 더는 보지 않는다(2026-12-22 실측 —
# 그걸 보던 동안은 홈에서 실행할 때만 로그인되고 다른 폴더에서는 다른 DB로 조용히 바뀌었다). `--db-path`/
# `--path`로 직접 지정하면 이 기본값은 전혀 쓰이지 않는다.
_DB_HELP = "기본: 홈 폴더의 hair.db, 없으면 ~/.hair/hair.db"
_ENV_HELP = "기본: 홈 폴더의 .env, 없으면 ~/.hair/.env"


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="hair",
        description="HAIR-Platform 통합 CLI.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=_EPILOG_TOP,
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"hair {_get_version()}",
    )
    sub = parser.add_subparsers(dest="command", metavar="<command>")

    p_init = sub.add_parser(
        "init",
        help=".env 환경변수 설정 + 첫 관리자 계정 만들기(최초 1회, 대화형)",
        description=(
            "LLM API 키·세션 서명 키·메일(SMTP) 알림·작업 프로세스(HAIR_WORKER_MODE)·시간대 등 필수 중심의\n"
            "환경변수를 하나씩 물어보고 .env 파일로 저장한 뒤, 계정이 하나도 없으면 이어서 첫 관리자(admin)\n"
            "계정까지 만든다(2026-12-24 — 예전엔 'hair init' 다음에 꼭 'hair bootstrap-admin'을 따로 해야\n"
            "했다). 메일 알림·플랫폼 공통 기본 LLM(관리자 로그인 뒤 화면에서 정해도 됨)·고급 옵션은 원할 때만\n"
            "묻는다. 전부 선택(optional)이다 — 아무것도 입력하지 않아도 서버는 뜬다. 이미 .env가 있으면 기존\n"
            "값을 보여주고 Enter로 그대로 둘 수 있다(덮어쓰지 않음). 사내 DB·메일 수신함·캘린더 연동의\n"
            "비밀값은 연동 설정 화면에서 정한 환경변수 이름으로 .env에 직접 추가한다\n"
            "(예: HAIR_DB_SALES_PASSWORD=...) — 그대로 보존된다."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "예시:\n"
            "  hair init                                대화형으로 하나씩 묻고 .env 저장 + 첫 관리자 계정까지\n"
            "  hair init --yes                          묻지 않고 .env만 저장(세션 서명 키가 없으면 자동 생성)\n"
            "  hair init --yes --admin-user admin --admin-password 'change-me'   묻지 않고 .env 저장 + 관리자 계정도 생성\n"
            "  hair init --path config/.env             다른 경로에 저장\n"
            "\n"
            "묻는 그룹(필수 중심) — LLM Provider API 키 · 로컬 LLM(Ollama) · 외부 웹 검색(Tavily) · 서버/보안 ·\n"
            "  코드 저장소 PR(GitHub) · 서버 운영(작업 프로세스·시간대)\n"
            "원할 때만 묻는 그룹 — 메일(SMTP) 알림 · 플랫폼 공통 기본 LLM(웹 화면 설정 → 모델 관리에서도 정함) ·\n"
            "  고급 옵션(로그인 세션·HTTPS 쿠키·검색 엔진·자동 검사 끄기·백업 등)\n"
            "계정이 이미 있으면 관리자 계정 생성은 건너뛴다(그 뒤 계정 추가는 로그인 후 사용자 관리 화면에서).\n"
            "저장한 값 확인: hair check\n"
        ),
    )
    p_init.add_argument("--path", default=env_setup.default_path(".env"), help=f".env 파일 경로({_ENV_HELP})")
    p_init.add_argument(
        "-d", "--db-path", default=env_setup.default_path("hair.db"),
        help=f"관리자 계정을 만들 SQLite DB 파일 경로({_DB_HELP})",
    )
    p_init.add_argument(
        "--yes", action="store_true",
        help="대화형 질문 없이 바로 저장(세션 서명 키가 없으면 자동 생성, 나머지는 기존 값 그대로) — "
             "--admin-user/--admin-password를 함께 주지 않으면 관리자 계정은 만들지 않는다",
    )
    p_init.add_argument("--admin-user", help="묻지 않고 만들 관리자 계정 이름(--admin-password와 둘 다 줘야 함, 계정이 이미 있으면 무시)")
    p_init.add_argument("--admin-password", help="묻지 않고 만들 관리자 계정 비밀번호(--admin-user와 둘 다 줘야 함)")
    p_init.set_defaults(func=_cmd_init)

    p_check = sub.add_parser(
        "check",
        help=".env/환경변수 점검",
        description=(
            "현재 .env 파일과 셸 환경변수를 합쳐(셸 쪽이 우선 — python-dotenv 기본 동작과 동일) 환경변수가\n"
            "어떻게 설정돼 있는지 보여주고, provider/API 키 불일치·SMTP 설정 누락·잘못된 값(작업 방식·시간대·\n"
            "0/1 플래그·숫자) 같은 흔한 실수를 찾아낸다. --db-path의 DB가 있으면 연동 설정(사내 DB·메일 수신함·\n"
            "캘린더)에 등록된 비밀 환경변수가 채워졌는지와, HAIR_WORKER_MODE=external일 때 작업 프로세스가\n"
            "떠 있는지도 본다. 설치된 핵심 패키지(crewai 등) 버전이 검증된 조합과 다르면 경고도 한다.\n"
            "값을 바꾸지는 않는다(점검만)."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "예시:\n"
            "  hair check                점검(기본: 홈 폴더의 .env, 없으면 ~/.hair/.env)\n"
            "  hair check --path config/.env\n"
            "  hair check --db-path /srv/hair/hair.db   운영 DB의 연동 비밀값·작업 프로세스까지\n"
            "\n"
            "문제가 있거나 값을 바꾸려면: hair init\n"
        ),
    )
    p_check.add_argument("--path", default=env_setup.default_path(".env"), help=f".env 파일 경로({_ENV_HELP})")
    p_check.add_argument(
        "--db-path", default=env_setup.default_path("hair.db"),
        help=f"연동(사내 DB·메일 수신함·캘린더)에 등록된 비밀 환경변수와 작업 프로세스 상태를 함께 점검할 DB({_DB_HELP}, 없으면 건너뜀)",
    )
    p_check.set_defaults(func=_cmd_check)

    p_serve = sub.add_parser(
        "serve",
        help="웹 화면(UI) + API 서버 실행",
        description=(
            "FastAPI 서버를 띄운다. http://<host>:<port>/ 가 뜨면 브라우저를 자동으로 연다."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "예시:\n"
            "  hair serve\n"
            "  hair serve --no-browser                  브라우저 자동 열기 끄기\n"
            "  hair serve --db-path :memory: --reload   휘발성 DB로 임시 실행 + 자동 재시작\n"
            "\n"
            "사내망 접속(같은 네트워크의 다른 PC에서도 접속):\n"
            "  hair init   # HAIR_PLATFORM_SECRET_KEY를 물어보면 자동 생성해 .env에 저장\n"
            "  hair serve --host 0.0.0.0 --no-browser   다른 PC에서 "
            "http://<이 PC의 사내망 IP>:8000/\n"
            "  · 키를 정하지 않으면 기동할 때 경고가 뜬다. 첫 기동 때 만든 무작위 키를 DB 파일에 저장해 쓰므로,\n"
            "    DB 파일을 읽을 수 있는 사람은 로그인을 위조할 수 있다.\n"
            "  · 여러 명이 쓰는 서버에는 --reload를 쓰지 않는다 — 파일이 바뀔 때마다 재시작돼 모든 접속이 끊긴다.\n"
            "  · HTTPS(리버스 프록시)로 운영하면 HAIR_COOKIE_SECURE=1. 프록시가 바깥 주소를 Host·X-Forwarded-Host로\n"
            "    넘기지 않아 화면의 저장·실행이 \"다른 사이트에서 보낸 요청\"으로 막히면 그 주소를 HAIR_TRUSTED_ORIGINS에 적는다.\n"
            "\n"
            "관련 환경변수(.env에 넣어도 된다 — 설정은 hair init, 점검은 hair check):\n"
            "  HAIR_PLATFORM_SECRET_KEY      세션 서명 키(사내망 공개 시 필수)\n"
            "  HAIR_SESSION_IDLE_HOURS=12    이 시간 동안 쓰지 않은 로그인을 끊음(0이면 끔)\n"
            "  HAIR_COOKIE_SECURE=1          로그인 쿠키를 HTTPS에서만 보냄(HTTPS로 운영할 때)\n"
            "  HAIR_TRUSTED_ORIGINS=<주소>   리버스 프록시 뒤에서 주소가 다를 때, 화면 요청을 받아 줄 출처(쉼표 구분)\n"
            "  HAIR_EVAL_HTML_REPORT=0       평가마다 만드는 Gate A-G HTML 리포트(결과물 카드 "
            "\"평가 리포트\") 끄기\n"
            "  HAIR_OLLAMA_MAX_CONCURRENT=1  Ollama 모델에 한 번에 보내는 호출 수(기본 1 — Ollama 서버 자체가 기본으로\n"
            "                                한 모델에 요청을 하나씩 처리하므로, 이 값만 올려선 실제로 빨라지지 않는다.\n"
            "                                OLLAMA_NUM_PARALLEL도 함께 올려야 함 — 0이면 상한 없음, 모델별 값은\n"
            "                                모델 등록 '동시 실행 상한')\n"
            "  HAIR_WORKER_MODE=external        AI 실행을 별도 작업 프로세스(hair worker)로 — 웹 서버를\n"
            "                                   재시작해도 실행 유지. hair worker를 같은 --db-path로 함께 띄운다\n"
            "  HAIR_TIMEZONE=Asia/Seoul         캘린더 일정을 보여 줄 시간대(기본: 서버 PC 시간대)\n"
            "  전체 목록·지금 값: hair check, 설정: hair init, 자세히는 README \"환경변수\"·이용 가이드\n"
            "  Gate별 통과 기준·응답 시간 SLA는 서버 화면 \"평가 기준\"(admin)에서 바꾼다.\n"
        ),
    )
    p_serve.add_argument(
        "--host",
        default="127.0.0.1",
        help=(
            "바인딩할 호스트(기본: 127.0.0.1=로컬만 접속 가능). "
            "0.0.0.0을 주면 같은 네트워크의 다른 PC에서도 접속 가능 — "
            "이땐 HAIR_PLATFORM_SECRET_KEY를 먼저 설정해야 한다(자세히는 "
            "아래 예시 참고)."
        ),
    )
    p_serve.add_argument(
        "--port", type=int, default=8000, help="바인딩할 포트(기본: 8000)"
    )
    p_serve.add_argument(
        "--db-path",
        default=env_setup.default_path("hair.db"),
        help=f"SQLite DB 파일 경로({_DB_HELP}). ':memory:'를 주면 종료 시 전부 사라진다.",
    )
    p_serve.add_argument(
        "--reload",
        action="store_true",
        help="코드 변경 시 자동 재시작(개발용, 기본 꺼짐)",
    )
    p_serve.add_argument(
        "--no-browser",
        action="store_true",
        help="서버 실행 후 브라우저를 자동으로 열지 않음(기본: 자동으로 염)",
    )
    p_serve.set_defaults(func=_cmd_serve)

    # 별도 작업 프로세스(2026-11-26, P1-6 2단계 — `job_queue.py`).
    p_worker = sub.add_parser(
        "worker",
        help="작업 프로세스 실행(웹 서버를 재시작해도 파이프라인·에이전트 실행 유지)",
        description=(
            "대화 응답·에이전트·팀 실행·파이프라인·지식 등록을 웹 서버와 다른 프로세스에서 실행한다.\n"
            "웹 서버를 HAIR_WORKER_MODE=external로 띄우면 서버는 작업을 기록만 하고 이 프로세스가 가져가 실행한다.\n"
            "작업 프로세스는 하나만 실행한다(살아 있는 다른 작업 프로세스가 있으면 시작을 거부)."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "예시(터미널 두 개 — 같은 --db-path):\n"
            "  HAIR_WORKER_MODE=external hair serve\n"
            "  HAIR_WORKER_MODE=external hair worker\n"
            "또는 .env에 HAIR_WORKER_MODE=external을 넣고 hair serve / hair worker(hair init의 '서버 운영'에서도 설정).\n"
            "작업 프로세스는 웹 서버와 같은 .env(API 키·연동 비밀값 등)를 읽는다 — 같은 폴더에서 실행하세요.\n"
            "상태 확인: 화면 설정 → 운영 관리 → 시스템 상태의 '작업 큐'(admin) 또는 hair check --db-path <DB>.\n"
            "무엇이 돌고 무엇이 차례를 기다리는지(AI 모델 호출 포함)는 화면 머리글 '⏳ 작업'에서 보고 중단한다.\n"
            "작업 프로세스를 재시작하면 실행 중이던 작업은 '중단됨'이 되고 화면에서 이어서 실행할 수 있다.\n"
        ),
    )
    p_worker.add_argument("--db-path", default=env_setup.default_path("hair.db"), help=f"SQLite DB 파일 경로(웹 서버와 같은 파일, {_DB_HELP})")
    p_worker.add_argument("--concurrency", type=int, default=4, help="동시에 실행할 작업 수(기본: 4)")
    p_worker.set_defaults(func=_cmd_worker)

    p_boot = sub.add_parser(
        "bootstrap-admin",
        help="첫 관리자(admin) 계정을 따로/다시 만들기(hair init이 이미 만들었으면 필요 없음)",
        description=(
            "첫 관리자(admin) 계정을 만든다. 계정이 하나도 없을 때만 동작한다(설치 직후·hair reset-data 직후).\n"
            "'hair init'이 대화형으로 실행됐다면 보통 그 안에서 이미 만들어져 이 명령이 따로 필요 없다 —\n"
            "묻지 않고 스크립트로 만들 때(hair init --yes --admin-user/--admin-password), 또는\n"
            "hair reset-data로 계정이 전부 지워진 뒤 다시 만들 때 쓴다. 그 뒤의 계정은 이 관리자로 로그인해\n"
            "화면 설정 → 운영 관리 → 사용자 관리에서 만든다(API로는 POST /api/users)."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="예시:\n  hair bootstrap-admin -u admin -p 'change-me'\n",
    )
    p_boot.add_argument(
        "-u", "--username", required=True, help="생성할 관리자 계정 이름"
    )
    p_boot.add_argument(
        "-p", "--password", required=True, help="생성할 관리자 계정 비밀번호"
    )
    p_boot.add_argument(
        "-d", "--db-path", default=env_setup.default_path("hair.db"), help=f"SQLite DB 파일 경로({_DB_HELP})"
    )
    p_boot.set_defaults(func=_cmd_bootstrap_admin)

    p_reindex = sub.add_parser(
        "reindex-vectors",
        help="지식 베이스 벡터 DB를 SQLite 원본에 맞춰 다시 만들기(비용 없음)",
        description=(
            "지식 베이스(knowledge_chunks)의 벡터 검색 색인(ChromaDB, <db>-vectors 폴더)을 SQLite 원본에\n"
            "맞춘다. SQLite에 저장된 임베딩을 그대로 쓰므로 임베딩 API를 다시 부르지 않는다(비용 없음).\n"
            "평소에는 검색할 때 자동으로 맞춰지므로 필요 없다 — 색인 폴더를 지웠거나 옮겼을 때,\n"
            "또는 --rebuild로 처음부터 다시 만들 때 쓴다."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="예시:\n  hair reindex-vectors\n  hair reindex-vectors --rebuild\n",
    )
    p_reindex.add_argument(
        "-d", "--db-path", default=env_setup.default_path("hair.db"), help=f"SQLite DB 파일 경로({_DB_HELP})"
    )
    p_reindex.add_argument(
        "--rebuild", action="store_true", help="기존 벡터 색인을 비우고 처음부터 다시 만든다"
    )
    p_reindex.set_defaults(func=_cmd_reindex_vectors)

    p_reset = sub.add_parser(
        "reset-data",
        help="운영 데이터 전부 초기화(에이전트·도구·스킬·파이프라인 템플릿은 유지, 팀은 '초기화 시 보호' 팀만 유지)",
        # 지우는 범위는 data_admin._FACTORY_RESET_WIPE_TABLES와 맞춘다(테이블을 추가하면 여기도 갱신).
        description=(
            "운영 중 쌓인 데이터를 지운다. 되돌릴 수 없다.\n"
            "\n"
            "지움:\n"
            "  - 사용자 계정·로그인 세션·로그인 잠금·개인 API 키, 사람 인력(human_pool)\n"
            "  - 부서(조직도)·겸직·인사 발령 기록, 에이전트에 도구·MCP를 붙이는 승인 요청\n"
            "  - 업무 요청·할 일·배정(이력)·결재·결과물(댓글·버전·부분 수정 제안·저장소 커밋 기록)\n"
            "  - 대화·업로드 문서·지식 조각(VectorDB)·온톨로지(RDF, 선택 설치)·지식 등록 요청\n"
            "  - AI 에이전트 만들기 작업·팀/파이프라인 실행 이력(실행 버전·피드백·비교 실행)·실행 작업\n"
            "  - 사람 작업 단계의 할 일·파일, 도구 실행 요청·호출 기록, 로컬 전용 표시, OpenTelemetry 내보내기 기록\n"
            "  - 아낀 시간 재배치 메모, 사고 포스트모템(킬스위치 발동 건의 함정 분류·재발 방지 기록)·사고 대응 단계 기록·역할표\n"
            "  - 자동화된 결정 거부·설명 요구, 월간 포트폴리오 결정, 결정권 매트릭스·겸임자 근거 확인 기록,\n"
            "    지워지는 자료(지식 문서·메일함·사내 DB·캘린더)에 걸린 금지선\n"
            "  - 프로세스 학습(배운 점·좋은 예시·변경 기록)·결재 도우미 추천·업무 안내서 확인·자동화 후보 숨김·지식 후보·\n"
            "    지식 패턴 확인 기록(거짓 조직기억 방지)\n"
            "  - 부재·결재 위임·스킬 수준·작업 시간 기록·배정 못 한 기록, 에이전트 시험 실행 기록, 사기·역량유지 분기 점검\n"
            "  - 인박스 숨김·개인 메일 알림 설정, 목표(목표별 성과), 내 도우미\n"
            "  - Gate 평가 기록·평가 HTML 리포트·LLM 사용량 기록·화면 사용 기록(사용 경험 지표)\n"
            "  - 모델 등록(단가·생성 옵션)·모델 성능 테스트 기록·임베딩 설정·플랫폼 공통 기본/보조/백업 모델 설정\n"
            "  - 코드 저장소·사내 DB·메일 수신함·캘린더 연동, 도구-에이전트 연결, 정기 실행·이벤트 트리거·\n"
            "    외부 입력(고객 메일·웹훅 본문)·외부 입력 트리거(실행 기록 포함)·결재 후 실행 동작, 알림 기록, 연결 상태 기록\n"
            "  - 활동 기록(audit_log), 팀/팀원('초기화 시 보호'를 켠 팀은 남김)\n"
            "\n"
            "남김:\n"
            "  - 에이전트(기본 39종)·도구·스킬·파이프라인 템플릿(서버를 다시 켤 때 기본값이 채워지는 기준 데이터).\n"
            "    단 에이전트의 비용·성과점수·모델 지정·책임자·소속 부서·마지막 결과물은 비우고, 기본 에이전트는 '활성'으로\n"
            "    되돌린다(관리자가 만든 에이전트는 상태 유지). 에이전트 시험 문항과 에이전트·스킬 변경 기록도 남긴다.\n"
            "  - 조직 정책(사번 형식·결과물 언어·알림 설정·AI 배정 결재·발표자료 기본값)·검색 설정\n"
            "  - 평가 기준 설정(Gate별 통과 기준·SLA·평가 프로필·LLM 채점)·AI 사용 한도·사람 1시간 비용·결재 에스컬레이션 설정\n"
            "  - 직급 체계(직급·직책)·세션 서명 키·보호 팀\n"
            "  - 가치 가설 카드·자동화된 결정 표시, 지식 티어별 보존기한·퇴사자 지식 정책, 도구·에이전트 금지선,\n"
            "    외부 도구 출처 검토·벤더 계약 확인·조직 확인 항목(운영 표준 거버넌스 설정)"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "예시:\n"
            "  hair reset-data\n"
            "  hair reset-data --db-path hair.db --yes   확인 프롬프트 생략\n\n"
            "초기화하면 계정도 지워지므로, 이어서 첫 관리자 계정을 다시 만든다:\n"
            "  hair bootstrap-admin -u admin -p 'change-me'\n"
        ),
    )
    p_reset.add_argument(
        "-d", "--db-path", default=env_setup.default_path("hair.db"), help=f"SQLite DB 파일 경로({_DB_HELP})"
    )
    p_reset.add_argument(
        "--yes", action="store_true", help="확인 프롬프트 없이 바로 실행"
    )
    p_reset.add_argument(
        "--no-backup", action="store_true",
        help="지우기 전 자동 백업을 건너뜀(기본은 HAIR_BACKUP_DIR 또는 DB 옆 backups/에 백업을 먼저 뜬다)",
    )
    p_reset.set_defaults(func=_cmd_reset_data)

    # 백업·복원(2026-11-27, 개선 제안 5-1 — `backup.py`)
    p_backup = sub.add_parser(
        "backup",
        help="데이터 백업(DB+지식 벡터를 .tar.gz 한 파일로 — 서버가 켜져 있어도 일관된 사본)",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        description=(
            "DB(SQLite 온라인 백업 — 쓰는 중이어도 일관된 사본)와 지식 베이스 벡터 폴더를 .tar.gz 하나로 저장한다.\n"
            "업로드 문서·평가 리포트는 DB 안에 있어 함께 들어간다.\n\n"
            "저장 위치: --dest, 없으면 HAIR_BACKUP_DIR, 없으면 DB 파일 옆 backups/\n"
            "자동 백업: hair serve가 켜져 있으면 하루 한 번 뜨고 최근 HAIR_BACKUP_KEEP개(기본 7)만 남긴다(0이면 끔).\n\n"
            "예시:\n"
            "  hair backup\n"
            "  hair backup --dest /mnt/nas/hair-backups\n"
            "  hair backup --list\n"
        ),
    )
    p_backup.add_argument("-d", "--db-path", default=env_setup.default_path("hair.db"), help=f"SQLite DB 파일 경로({_DB_HELP})")
    p_backup.add_argument("--dest", help="저장 폴더(기본: HAIR_BACKUP_DIR 또는 DB 옆 backups/)")
    p_backup.add_argument("--list", action="store_true", help="백업 목록만 보기")
    p_backup.set_defaults(func=_cmd_backup)

    # 통째로 내보내기(2026-12-17, 운영 표준 VAL-06 — `portable_export.py`)
    p_export = sub.add_parser(
        "export-all",
        help="열린 형식으로 통째로 내보내기(결정 기록·지식·스킬·평가 이력·에이전트 목록·감사 기록 → JSON Lines zip)",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        description=(
            "다른 도구가 읽을 수 있는 형식(JSON Lines + 스킬 마크다운 + README)으로 한 zip에 모은다. 비밀번호·키·토큰 열은 뺀다.\n"
            "hair backup(이 플랫폼으로 되돌리기 위한 DB 사본)과 다르다.\n\n"
            "예시:\n"
            "  hair export-all\n"
            "  hair export-all --out /tmp/hair-export.zip\n"
        ),
    )
    p_export.add_argument("-d", "--db-path", default=env_setup.default_path("hair.db"), help=f"SQLite DB 파일 경로({_DB_HELP})")
    p_export.add_argument("--out", default="hair-export.zip", help="저장할 zip 경로(기본: hair-export.zip)")
    p_export.set_defaults(func=_cmd_export_all)

    p_restore = sub.add_parser(
        "restore",
        help="백업으로 되돌리기(서버를 끄고 실행 — 지금 데이터는 .before-restore-<시각>으로 남겨 둠)",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        description=(
            "hair backup으로 뜬 .tar.gz로 DB와 지식 벡터를 되돌린다. hair serve·hair worker를 먼저 끄세요.\n"
            "지금 데이터는 지우지 않고 '<db>.before-restore-<시각>'(벡터 폴더도 같은 방식)으로 옮겨 둔다.\n"
            "백업 파일 안의 경로를 검사하고, 꺼낸 DB의 무결성을 확인한 뒤에만 바꾼다.\n\n"
            "예시:\n"
            "  hair restore backups/hair-backup-20261127-030000-auto.tar.gz\n"
        ),
    )
    p_restore.add_argument("archive", help="백업 파일(.tar.gz)")
    p_restore.add_argument("-d", "--db-path", default=env_setup.default_path("hair.db"), help=f"되돌릴 SQLite DB 파일 경로({_DB_HELP})")
    p_restore.add_argument("--yes", action="store_true", help="확인 프롬프트 없이 바로 실행")
    p_restore.set_defaults(func=_cmd_restore)

    p_eval = sub.add_parser(
        "eval",
        help="평가 요약 — 팀 평균 점수·확인할 점 정확도·Gate별 사람 판정 일치(읽기만)",
        description=(
            "운영 DB에 쌓인 실제 평가로 자동 품질 점검이 얼마나 믿을 만한지 요약한다(AI 모델을 부르지 않고, DB를 바꾸지 않는다).\n"
            "  팀 평균 점수       Gate별 평균(측정된 것만) — 최신 채점 규칙으로 채점한 평가만(평가 도구 scorecard)\n"
            "  사람 판정          결재(승인·반려)·쓸 만했나(그대로 씀·못 씀)·결재 전 크게 고침·PR 병합·CI 결과 — 한 결과물에\n"
            "                     여럿이면 PR 결과 > 쓸 만했나 > 크게 고침 > 결재 순으로 하나만\n"
            "  확인할 점 정확도   사람이 통과로 본 결과물에 확인할 점이 있던 비율(잘못된 경고),\n"
            "                     미달로 본 결과물에 확인할 점이 없던 비율(놓친 문제)\n"
            "  Gate별 일치        Gate 통과·미달이 사람 판정과 맞은 비율과 권장 기준값\n"
            "  기준 추천          판정이 10건 이상이고 일치가 5%p 넘게 오르는 Gate만(자동으로 바꾸지 않음)\n"
            "같은 내용을 화면 설정 → 운영 관리 → 평가 기준의 \"사람 판정과 비교\"에서도 본다. 결과물 하나의 평가 리포트는 결과물 카드의\n"
            "\"평가 리포트\"로 연다."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "예시:\n"
            "  hair eval                              홈 폴더의 hair.db(없으면 ~/.hair/hair.db), 최근 180일\n"
            "  hair eval --db-path /srv/hair/hair.db --days 90\n"
            "  hair eval --json                       같은 내용을 JSON으로(다른 도구에 넘길 때)\n"
        ),
    )
    p_eval.add_argument("-d", "--db-path", default=env_setup.default_path("hair.db"), help=f"SQLite DB 파일 경로({_DB_HELP})")
    p_eval.add_argument("--days", type=int, default=180, help="사람 판정과 비교할 기간(일, 기본 180)")
    p_eval.add_argument("--json", action="store_true", help="JSON으로 출력")
    p_eval.set_defaults(func=_cmd_eval)

    _localize(parser)
    parser._positionals.title = "명령"
    return parser


BROWSER_WAIT_SECONDS = 120.0


def _open_browser_when_ready(url: str, timeout: float = BROWSER_WAIT_SECONDS, interval: float = 0.25) -> bool:
    """서버가 `url`에 HTTP로 응답하면 브라우저를 연다(응답 코드는 따지지 않음 — 서버가 떠 있으면 됨).
    `timeout` 안에 응답이 없어도 마지막에 한 번은 연다(브라우저 쪽에서 새로고침하면 되도록).
    반환값: 시간 안에 서버가 응답했는지."""
    import time
    import urllib.error
    import urllib.request
    import webbrowser

    deadline = time.monotonic() + timeout
    ready = False
    while time.monotonic() < deadline:
        try:
            urllib.request.urlopen(url, timeout=2).close()
            ready = True
            break
        except urllib.error.HTTPError:  # 4xx/5xx라도 서버는 떠 있다
            ready = True
            break
        except OSError:  # 아직 포트가 안 열림(연결 거부) — 잠시 뒤 다시
            time.sleep(interval)
    webbrowser.open(url)
    return ready


def _cmd_serve(args: argparse.Namespace) -> int:
    # uvicorn의 `--reload`는 재시작마다 팩토리 함수를 인자 없이 다시
    # 호출한다 — 그 경로로 `db_path`를 전달할 수단이 환경변수 말고는
    # 없다(`create_app()`이 `HAIR_PLATFORM_DB_PATH`를 보는 이유).
    os.environ["HAIR_PLATFORM_DB_PATH"] = args.db_path
    # 자동화 루프(정기 실행·외부 알림, 2026-11-23 — `automation.py`)는 `hair serve`로 띄운 서버에서만
    # 돈다. 테스트·외부 uvicorn 실행에서는 이 값이 없어 돌지 않는다.
    os.environ.setdefault("HAIR_AUTOMATION", "1")

    # 사용자 요청(2026-11-03, "사내망을 통해 다른 사용자도 접속하도록
    # 개선 방안을 제안해줘" → "1번, 2번 진행") — `--host 0.0.0.0` 등
    # 루프백이 아닌 주소로 띄우면서 `HAIR_PLATFORM_SECRET_KEY`를 안 주면
    # `app.py`의 세션 서명 키가 소스에 공개된 고정값으로 폴백했다(2026-11-22부터는 첫 기동 때
    # 만든 무작위 키를 DB에 저장해 쓴다 — DB 파일 접근 권한이 곧 세션 위조 권한이라 경고는 유지).
    # 막지는 않는다(로컬 1인 개발 흐름까지 깨면 안 됨) — 조용히 넘어가지
    # 않고 기동 시점에 경고만 한다.
    #
    # 실측으로 발견한 버그(2026-11-03, "외부 접속 가능한 구조로 서버
    # 기동해줘" 직후) — `.env`에 키를 넣어뒀는데도 이 경고가 떴다.
    # `create_app()`은 `load_dotenv()`를 자기 안에서 호출해 `.env`를
    # 읽지만, 이 경고는 그보다 먼저(`uvicorn.run()` 호출 전) 평가돼
    # `.env`가 아직 안 읽힌 `os.environ`만 보고 있었다 — 실제로는
    # 안전한데 거짓 경고가 뜨는 상태. `create_app()`과 같은 시점에
    # `load_dotenv()`를 먼저 호출해 같은 값을 보고 판단하게 한다. 홈 폴더에 `.env`가 없으면 `hair init`이
    # 쓴 자리(`~/.hair/.env`)를 본다(2026-12-21 — `--path`를 받지 않는 명령이라 기본값 규칙을 그대로 따른다).
    load_dotenv(env_setup.default_path(".env"))
    if args.host not in ("127.0.0.1", "localhost", "::1") and not os.environ.get(
        "HAIR_PLATFORM_SECRET_KEY"
    ):
        print(
            "경고: HAIR_PLATFORM_SECRET_KEY 환경변수가 설정되지 않았습니다.\n"
            f"  --host {args.host}로 외부에서 접속 가능한 상태로 서버를 띄우면서\n"
            "  세션 서명 키를 첫 기동 때 무작위로 만들어 DB 파일에 저장해 씁니다 —\n"
            "  DB 파일을 읽을 수 있는 사람은 그 키로 로그인 세션을 위조할 수 있으니,\n"
            "  운영에서는 다음처럼 키를 환경변수로 지정하세요:\n"
            "    export HAIR_PLATFORM_SECRET_KEY=\"$(python3 -c "
            "'import secrets; print(secrets.token_hex(32))')\"\n",
            file=sys.stderr,
        )

    import uvicorn

    if not args.no_browser:
        import threading

        # 0.0.0.0/:: 은 "모든 인터페이스에 바인딩"이라는 뜻이라 브라우저
        # 주소로는 못 쓴다 — 로컬 접속 주소인 127.0.0.1로 대신 연다.
        browser_host = "127.0.0.1" if args.host in ("0.0.0.0", "::") else args.host
        url = f"http://{browser_host}:{args.port}/"
        # uvicorn.run()은 블로킹이라 "서버가 뜬 시점" 콜백을 못 받는다. 예전엔 1.5초 고정 지연 후
        # 열었는데, 기동이 길어지면서(실측 2026-11-25: 스키마 점검·기본 구성 시드·crewai import로
        # 약 4초) 브라우저가 먼저 열려 "연결할 수 없음"이 뜨고 매번 새로고침해야 했다(사용자 보고).
        # 서버가 실제로 응답할 때까지 기다렸다가 연다(--reload는 부모 프로세스 기준 1회만 실행).
        threading.Thread(target=_open_browser_when_ready, args=(url,), daemon=True).start()

    uvicorn.run(
        "hair_platform.app:create_app",
        factory=True,
        host=args.host,
        port=args.port,
        reload=args.reload,
        log_config=_build_log_config(),
    )
    return 0


def _cmd_worker(args: argparse.Namespace) -> int:
    import signal

    load_dotenv(env_setup.default_path(".env"))
    if args.db_path == ":memory:":
        print("작업 프로세스는 웹 서버와 같은 DB 파일을 써야 합니다(:memory:는 쓸 수 없음).", file=sys.stderr)
        return 2
    from hair_platform import db, job_queue

    if job_queue.mode() != "external":
        print("주의: HAIR_WORKER_MODE=external이 아닙니다 — 웹 서버도 같은 값으로 띄워야 작업이 이 프로세스로 옵니다.",
              file=sys.stderr)
    conn = db.get_connection(args.db_path)
    db.init_schema(conn)
    job_queue.configure_runtime(conn)
    worker = job_queue.Worker(args.db_path, max_concurrent=args.concurrency)
    try:
        cleaned = worker.start()
    except RuntimeError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    print(f"작업 프로세스 시작: {worker.name} (DB {args.db_path}, 동시 {worker.max_concurrent}개)")
    if any(cleaned.values()):
        print(f"  이전 작업 프로세스가 남긴 실행 정리: {cleaned} — 화면에서 '이어서 실행'할 수 있습니다.")

    def _graceful(_sig, _frame):
        print("종료 요청 — 새 작업은 가져가지 않습니다(실행 중인 작업은 다음 기동 때 '중단됨'으로 정리).")
        worker.stop()

    signal.signal(signal.SIGTERM, _graceful)
    try:
        worker.run_forever()
    except KeyboardInterrupt:
        worker.stop()
    return 0


def _cmd_bootstrap_admin(args: argparse.Namespace) -> int:
    from hair_platform.bootstrap import bootstrap_admin

    try:
        user_id = bootstrap_admin(args.db_path, args.username, args.password)
    except RuntimeError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    print(f"ADMIN 계정 생성 완료: id={user_id}, username={args.username}")
    return 0


def _cmd_reindex_vectors(args: argparse.Namespace) -> int:
    from hair_platform import db, vector_backends

    conn = db.get_connection(args.db_path)
    db.init_schema(conn)
    backend = vector_backends.get_backend(conn)
    if not isinstance(backend, vector_backends.ChromaBackend):
        print(
            "벡터 DB(ChromaDB)를 쓰지 않는 설정입니다 — chromadb가 설치돼 있지 않거나 "
            "HAIR_VECTOR_BACKEND=sqlite입니다. 지금은 SQLite 전체 비교로 검색하므로 다시 만들 색인이 없습니다."
        )
        return 0
    if args.rebuild:
        backend.reset(conn)
    result = backend.sync(conn)
    total = conn.execute("SELECT COUNT(*) FROM knowledge_chunks").fetchone()[0]
    print(
        f"완료 — 청크 {total}개 기준으로 맞췄습니다(추가 {result['added']} · 삭제 {result['removed']}). "
        f"색인 위치: {backend.path}"
    )
    return 0


def _confirm(prompt: str) -> str:
    """`input()`을 감싸 표준입력이 없는(파이프·cron·CI 등) 비대화형 실행에서 `EOFError` traceback 대신 `--yes`를
    쓰라는 안내를 보여준다(2027-01-01, 전수 기능 테스트로 찾은 버그 — 이용가이드 20장에 이미 `--yes` 필요를
    문서화했지만 코드는 안 고쳐져 있었다)."""
    try:
        return input(prompt)
    except EOFError:
        print("\n입력을 받을 수 없는 환경입니다(표준입력 없음) — 확인 없이 바로 실행하려면 --yes를 붙이세요.")
        return ""


def _cmd_reset_data(args: argparse.Namespace) -> int:
    from hair_platform import data_admin, db

    if not args.yes:
        answer = _confirm(
            f"'{args.db_path}'의 운영 데이터를 전부 지웁니다 — 되돌릴 수 없습니다.\n"
            "  지움: 사용자·사람 인력·부서·인사 발령·업무·결재·대화·결과물·실행 이력·평가 기록/리포트·지식 베이스·정기 실행·트리거·API 키·"
            "모델 등록·활동 기록·AI 사용량, 팀('초기화 시 보호' 팀 제외)\n"
            "  남김: 에이전트·스킬·도구·파이프라인 템플릿, 조직 정책(사번 형식·결과물 언어·알림 설정), "
            "직급 체계, 평가 기준·AI 사용 한도 설정, 보호 팀\n"
            "  에이전트는 모델 지정·비용·성과점수·책임자·소속 부서가 비워지고, 기본 에이전트는 활성으로 돌아갑니다"
            "(관리자가 만든 에이전트는 상태 유지).\n"
            "계속할까요? [y/N] "
        )
        if answer.strip().lower() != "y":
            print("취소했습니다.")
            return 1

    conn = db.get_connection(args.db_path)
    db.init_schema(conn)  # 기존 DB를 재사용할 때 스키마/레퍼런스 시드를 먼저 맞춘다.
    if not getattr(args, "no_backup", False):
        # 되돌릴 수 없는 초기화 전에 사본부터(2026-11-27, 개선 제안 5-1).
        from hair_platform import backup

        try:
            info = backup.create_backup(conn, reason="before-reset")
        except (backup.BackupError, OSError) as exc:
            conn.close()
            print(f"초기화 전 백업에 실패해 멈췄습니다: {exc}\n백업 없이 진행하려면 --no-backup을 붙이세요.")
            return 1
        print(f"초기화 전 백업: {info['path']} (되돌리기: hair restore {info['path']} --db-path {args.db_path})")
    counts = data_admin.reset_to_factory_state(conn)
    conn.close()

    total = sum(counts.values())
    print(
        f"초기화 완료 — {total}건 삭제(팀 {counts.get('teams', 0)}개 포함). "
        "에이전트·스킬·도구·파이프라인 템플릿·조직 정책·보호 팀은 그대로입니다."
    )
    print(
        f"다음 단계(필요하면): hair bootstrap-admin -u <계정명> -p <비밀번호> --db-path {args.db_path}"
    )
    return 0


def _fmt_size(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f}B" if unit == "B" else f"{n:.1f}{unit}"
        n /= 1024
    return f"{n:.1f}GB"


def _cmd_export_all(args: argparse.Namespace) -> int:
    from pathlib import Path

    from hair_platform import db, portable_export

    if not os.path.exists(args.db_path):
        print(f"DB 파일이 없습니다: {args.db_path}")
        return 1
    conn = db.get_connection(args.db_path)
    try:
        data, counts = portable_export.build(conn)
    finally:
        conn.close()
    out = Path(args.out).expanduser()
    out.write_bytes(data)
    print(f"내보내기 완료: {out} ({_fmt_size(len(data))})")
    for name, n in counts.items():
        print(f"  {name}: {n}")
    return 0


def _cmd_backup(args: argparse.Namespace) -> int:
    from pathlib import Path

    from hair_platform import backup, db

    dest = Path(args.dest).expanduser() if args.dest else backup.backup_dir(args.db_path)
    if args.list:
        items = backup.list_backups(dest)
        if not items:
            print(f"백업이 없습니다({dest}).")
            return 0
        print(f"백업 {len(items)}개 — {dest}")
        for b in items:
            print(f"  {b['created_at']}  {_fmt_size(b['size']):>8}  {b['name']}")
        return 0
    if not os.path.exists(args.db_path):
        print(f"DB 파일이 없습니다: {args.db_path}")
        return 1
    conn = db.get_connection(args.db_path)
    try:
        info = backup.create_backup(conn, dest=dest)
    except (backup.BackupError, OSError) as exc:
        print(f"백업 실패: {exc}")
        return 1
    finally:
        conn.close()
    print(f"백업 완료: {info['path']} ({_fmt_size(info['size'])}" + (", 지식 벡터 포함" if info["vectors"] else "") + ")")
    print(f"되돌리기(서버를 끄고): hair restore {info['path']} --db-path {args.db_path}")
    return 0


def _cmd_restore(args: argparse.Namespace) -> int:
    from hair_platform import backup

    try:
        info = backup.inspect(args.archive)
    except backup.BackupError as exc:
        print(str(exc))
        return 1
    print(f"백업: {args.archive}\n  만든 시각 {info.get('created_at')} · HAIR {info.get('hair_version')} · 이유 {info.get('reason')}"
          + (" · 지식 벡터 포함" if info.get("vectors") else ""))
    if not args.yes:
        answer = _confirm(f"'{args.db_path}'를 이 백업으로 바꿉니다. hair serve·hair worker를 껐나요? 지금 데이터는 "
                          "'.before-restore-<시각>'으로 옆에 남겨 둡니다. 계속할까요? [y/N] ")
        if answer.strip().lower() != "y":
            print("취소했습니다.")
            return 1
    try:
        result = backup.restore_backup(args.archive, args.db_path)
    except (backup.BackupError, OSError) as exc:
        print(f"복원 실패: {exc}")
        return 1
    print(f"복원 완료: {result['restored']}")
    for m in result["moved_aside"]:
        print(f"  이전 데이터 보관: {m}")
    print("서버를 다시 켜세요: hair serve")
    return 0


def _cmd_eval(args: argparse.Namespace) -> int:
    """평가 요약(2026-12-08) — 예전 `hair eval`은 2026-09의 스텁 연결(`eval_wiring.py`)로 정해진 응답 한 번을 채점했다. 실제
    평가와 무관해 지우고, 운영 DB의 평가로 자동 점검이 믿을 만한지 요약한다(평가 도구 scorecard·finding_accuracy·
    gate_calibration — 화면 "평가 기준 → 사람 판정과 비교"와 같은 계산)."""
    import json as _json
    from pathlib import Path

    from hair_platform import dashboard, db, evaluation_calibration

    if args.db_path != ":memory:" and not Path(args.db_path).exists():
        print(f"DB 파일이 없습니다: {args.db_path} — --db-path로 운영 DB를 지정하세요.")
        return 1
    conn = db.get_connection(args.db_path)
    try:
        team = dashboard.team_average_gate_scores(conn)
        cal = evaluation_calibration.calibration(conn, args.days)
    finally:
        conn.close()
    if args.json:
        print(_json.dumps({"team": team, "calibration": cal}, ensure_ascii=False, indent=2, default=str))
        return 0

    def pct(v):
        return "-" if v is None else f"{round(v * 100)}%"

    print(f"평가 {team['sample_count']}건(채점 규칙 {team.get('scoring_version') or '-'})")
    if team["sample_count"]:
        print("  팀 평균  " + "  ".join(f"{g} {v:.2f}" if v is not None else f"{g} -"
                                       for g, v in team["gate_averages"].items()))
    f = cal.get("findings") or {}
    sources = " · ".join(f"{k} {v}" for k, v in (cal.get("sources") or {}).items())
    print(f"\n사람 판정 {cal['samples']}건(최근 {cal['days']}일 · 통과 {cal['approved']} · 미달 {cal['rejected']}"
          + (f" — {sources}" if sources else "") + ")"
          + ("" if cal["enough"] else f" — 표본이 {cal['min_samples']}건보다 적어 수치가 우연에 크게 흔들립니다"))
    if cal["samples"]:
        print(f"  확인할 점 정확도  잘못된 경고 {pct(f.get('false_warning_rate'))} · 놓친 문제 {pct(f.get('missed_problem_rate'))}")
        for gid, r in cal["gates"].items():
            if r.get("n"):
                print(f"  Gate {gid:<8} 일치 {pct(r.get('agreement'))} · 놓친 반려 {pct(r.get('false_pass_rate'))}"
                      f" · 지나친 미달 {pct(r.get('false_fail_rate'))}"
                      + (f" · 권장 기준 {r['suggested_threshold']}" if r.get("suggested_threshold") is not None else ""))
        for rec in cal.get("recommendations") or []:
            if rec.get("action") == "change":
                print(f"  기준 추천  Gate {rec['gate']} {rec.get('current')} → {rec['suggested']}"
                      f" — 사람 판정과 일치 {pct(rec.get('agreement_now'))} → {pct(rec.get('agreement_at_suggested'))} ({rec['n']}건)")
    return 0


def _prompt_env_value(var, current: str) -> str:
    """`hair init` 대화형 입력 한 줄. `var.generator`가 있으면(세션 서명 키) 자동 생성을 먼저 권한다."""
    if var.generator is not None:
        return _prompt_generated_value(var, current)
    from hair_platform import env_setup

    shown = env_setup.mask(current) if var.secret and current else (current or var.default)
    suffix = f" [{shown}]" if shown else " [비어있음, Enter=건너뜀]"
    answer = input(f"  {var.desc}{suffix}: ").strip()
    if not answer:
        return current
    if var.secret and answer in ("-", "지움"):
        return ""
    return answer


def _prompt_generated_value(var, current: str) -> str:
    if current:
        answer = input(f"  {var.desc} — 이미 설정되어 있습니다. 새로 만들까요? [y/N]: ").strip().lower()
        return var.generator() if answer == "y" else current
    answer = input(f"  {var.desc} — 지금 자동으로 생성할까요? [Y/n]: ").strip().lower()
    if answer in ("", "y", "yes"):
        return var.generator()
    return input("  직접 입력(비우면 설정 안 함): ").strip()


def _run_init_wizard(values: dict) -> None:
    from hair_platform import env_setup

    print("HAIR-Platform .env 설정을 시작합니다. Enter만 누르면 지금 값을 그대로 둡니다.\n")
    for group, vars_ in env_setup.by_group().items():
        if group in env_setup.OPTIONAL_GROUPS:  # 메일 알림·고급 옵션 — 원할 때만
            configured = any((values.get(v.key) or "").strip() for v in vars_)
            verb = "바꾸시겠습니까" if configured else "하시겠습니까"
            choices = "Y/n" if configured else "y/N"
            answer = input(
                f"[{group}] {env_setup.OPTIONAL_GROUPS[group]}\n"
                f"  설정을 {verb}? [{choices}]: "
            ).strip().lower()
            want = answer != "n" if configured else answer == "y"
            if not want:
                continue
        else:
            print(f"[{group}]")
        for var in vars_:
            values[var.key] = _prompt_env_value(var, values.get(var.key, ""))
        print()


def _cmd_init(args: argparse.Namespace) -> int:
    from hair_platform import env_setup

    path = Path(args.path)
    values = env_setup.parse_env_file(path)
    extra = env_setup.leftover_assignments(path)

    if args.yes:
        if not values.get("HAIR_PLATFORM_SECRET_KEY"):
            values["HAIR_PLATFORM_SECRET_KEY"] = env_setup.generate_secret_key()
    else:
        _run_init_wizard(values)

    path.parent.mkdir(parents=True, exist_ok=True)  # 기본값이 ~/.hair/일 수 있다(2026-12-21, 아직 없는 폴더)
    path.write_text(env_setup.render_env_file(values, extra), encoding="utf-8")

    set_keys = [v.key for v in env_setup.ENV_VARS if (values.get(v.key) or "").strip()]
    print(f"{path}에 저장했습니다.")
    if set_keys:
        print(f"  설정됨({len(set_keys)}개): {', '.join(set_keys)}")
    else:
        print("  설정된 값 없음 — 전부 선택(optional)이니 비워 둬도 서버는 뜹니다.")

    admin_ready = _bootstrap_admin_in_init(args)

    print("\n다음: hair check   (설정 점검)")
    if not admin_ready:
        print(f"      hair bootstrap-admin -u <계정> -p <비밀번호> --db-path {args.db_path}   (첫 관리자 계정)")
    print("      hair serve   (서버 실행)")
    return 0


def _bootstrap_admin_in_init(args: argparse.Namespace) -> bool:
    """`hair init`이 .env를 저장한 뒤, 계정이 하나도 없으면 이어서 첫 admin까지 만든다(2026-12-24, 사용자
    요청 "지금은 pip 설치 후 init, bootstrap 두 단계 필요") — 반환값은 "이 DB로 바로 로그인할 수 있는가".
    `hair bootstrap-admin`은 스크립트·`hair reset-data` 뒤 재사용을 위해 독립 명령으로 그대로 남긴다 —
    여기서는 대화형 `hair init` 한 번으로 끝나도록 같은 함수(`bootstrap_admin`)를 부를 뿐이다."""
    from hair_platform import db

    conn = db.get_connection(args.db_path)
    try:
        db.init_schema(conn)
        count = conn.execute("SELECT COUNT(*) AS c FROM users").fetchone()["c"]
    finally:
        conn.close()
    if count > 0:
        print(f"\n관리자 계정이 이미 있어({args.db_path}) 건너뜁니다 — 계정 추가는 로그인 후 "
              "설정 → 운영 관리 → 사용자 관리에서 합니다.")
        return True

    if args.admin_user and args.admin_password:  # --yes 여부와 무관하게, 주어지면 그대로 쓰고 묻지 않는다
        return _run_bootstrap_admin(args.db_path, args.admin_user, args.admin_password)

    if args.yes:
        print("\n관리자 계정이 아직 없습니다 — '--admin-user'·'--admin-password'를 함께 주지 않아 건너뜁니다.")
        return False

    print(f"\n이 DB({args.db_path})에는 아직 계정이 없습니다 — 관리자 계정이 없으면 로그인할 수 없습니다.")
    answer = input("지금 첫 관리자 계정을 만들까요? [Y/n]: ").strip().lower()
    if answer == "n":
        return False
    username = input("  계정 이름 [admin]: ").strip() or "admin"
    while True:
        password = getpass.getpass("  비밀번호: ")
        if not password:
            print("  비밀번호를 입력해야 합니다.")
            continue
        if getpass.getpass("  비밀번호 확인: ") != password:
            print("  두 번 입력한 비밀번호가 서로 다릅니다 — 다시 입력하세요.")
            continue
        break
    return _run_bootstrap_admin(args.db_path, username, password)


def _run_bootstrap_admin(db_path: str, username: str, password: str) -> bool:
    from hair_platform.bootstrap import bootstrap_admin

    try:
        user_id = bootstrap_admin(db_path, username, password)
    except RuntimeError as exc:
        print(f"  관리자 계정을 만들지 못했습니다: {exc}")
        return False
    print(f"  관리자 계정을 만들었습니다: id={user_id}, username={username}")
    return True


def _cmd_check(args: argparse.Namespace) -> int:
    from hair_platform import env_setup

    path = Path(args.path)
    values = env_setup.effective_values(path)

    exists_note = "" if path.exists() else " (파일 없음 — 프로세스 환경변수만 확인)"
    print(f"환경변수 점검 대상: {path}{exists_note}\n")
    for group, vars_ in env_setup.by_group().items():
        print(f"[{group}]")
        for var in vars_:
            value = (values.get(var.key) or "").strip()
            if value:
                shown = env_setup.mask(value) if var.secret else value
                print(f"  ✓ {var.key} = {shown}")
            else:
                print(f"  · {var.key} (설정 안 됨{' — 기본 ' + var.default if var.default else ''})")
        print()

    # 연동 설정 화면에서 등록한 연결이 쓰는 비밀 환경변수(이름은 등록한 사람이 정함)·작업 프로세스 상태(2026-11-26).
    secrets_rows, connector_issues = env_setup.connector_secret_check(args.db_path, values)
    if secrets_rows:
        print(f"[연동 비밀값 — {args.db_path}에 등록된 연결]")
        for label, name, env, ok in secrets_rows:
            print(f"  {'✓' if ok else '·'} {env} ({label} 「{name}」){'' if ok else ' (설정 안 됨)'}")
        print()

    problems = env_setup.cross_check(values) + connector_issues + env_setup.dependency_check()
    if problems:
        print("[점검 결과]")
        for level, message in problems:
            icon = "✗" if level == "error" else "⚠"
            print(f"  {icon} {message}")
    else:
        print("[점검 결과] 특별한 문제가 없습니다.")
    print()
    print("설정 안 된 값은 전부 선택(optional)입니다 — `hair init`으로 채울 수 있습니다.")
    return 1 if any(level == "error" for level, _ in problems) else 0


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    if args.command is None:
        # 서브커맨드 없이 `hair`만 쳤다 — 에러로 취급하지 않고(위 _BRIEF_HELP
        # 주석 참고) 짧은 안내만 보여주고 성공 종료한다.
        print(_BRIEF_HELP, end="")
        return 0
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
