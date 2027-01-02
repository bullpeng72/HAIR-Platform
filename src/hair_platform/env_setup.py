"""`.env` 환경변수 설정/점검 — `hair init`·`hair check`(cli.py)가 공유하는 정의.

사용자 요청(2026-11-25, "hair .env 및 주요 환경변수를 설정하는 기능을 담당할
init 와 점검 기능인 check 명령어를 추가해줘").

`env.sample`(저장소 루트, 사람이 직접 읽는 샘플 파일)과 설명이 겹친다 — 그
파일은 `src/` 밖에 있어 pip 패키징에 포함되지 않으므로(`pyproject.toml`의
`[tool.setuptools.packages.find] where = ["src"]`), pip로 설치한 `hair`
명령에서는 쓸 수 없다. 여기 `ENV_VARS`가 `init`/`check`가 실제로 쓰는
단일 정의이고, `env.sample`은 저장소를 git clone한 개발자를 위한 사람이
읽는 사본이다 — 항목을 추가/수정하면 두 곳 다 맞춰 고친다.
"""

from __future__ import annotations

import os
import re
import secrets
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from hair_platform import diagnostics  # 삼킨 오류 기록(2026-12-02)


def hair_home() -> Path:
    """실행 위치와 무관하게 항상 같은 곳을 가리키는 폴더(2026-12-21 실측 — 터미널마다 CWD가 달라, `hair serve`를
    실행할 때마다 다른 빈 DB·.env가 새로 생기곤 했다). `pip install`로 깐 패키지 자체엔 정해진 위치가 없어, 사람이
    `--db-path`/`--path`로 직접 고르지 않는 한 늘 여기를 쓴다."""
    return Path.home() / ".hair"


def default_path(filename: str) -> str:
    """`.env`·`hair.db`의 기본 경로 — 늘 같은 두 곳만 본다: 홈 폴더에 이미 그 파일이 있으면(예전부터 홈에
    바로 두고 써 온 습관) 그대로 쓰고, 없으면 `hair_home()`을 쓴다. `--db-path`/`--path`로 직접 지정하면
    이 기본값은 전혀 쓰이지 않는다.

    "지금 폴더"(실행 당시 작업 디렉터리)를 보던 예전 방식은 뺐다(2026-12-22 실측 — 홈 폴더에서 `hair serve`를
    실행할 때는 홈의 파일을 바로 찾아 로그인이 되는데, 다른 폴더에서 실행하면 그 폴더엔 파일이 없어 `hair_home()`의
    — 다른 사용자가 들어있거나 비어 있는 — DB로 조용히 바뀌어 "아이디·비밀번호를 못 알아본다"로 보였다. 홈 폴더
    자체는 실행 위치와 무관하게 항상 같은 곳이라, 이 함수의 결과는 이제 어디서 실행하든 똑같다."""
    home_candidate = Path.home() / filename
    if home_candidate.exists():
        return str(home_candidate)
    return str(hair_home() / filename)


@dataclass(frozen=True)
class EnvVar:
    key: str
    group: str
    desc: str
    secret: bool = False
    default: str = ""
    generator: Callable[[], str] | None = None


def generate_secret_key() -> str:
    return secrets.token_hex(32)


GROUP_OPERATION = "서버 운영(작업 프로세스·시간대)"
GROUP_ADVANCED = "고급 옵션(기본값 권장)"
GROUP_SMTP = "메일(SMTP) 알림"
GROUP_SSO = "SSO/OIDC 로그인"
GROUP_PLATFORM_LLM = "플랫폼 공통 기본 LLM(선택적 폴백)"
# 원할 때만 묻는 그룹(`hair init`) — 값이 하나라도 있으면 기본 답이 "예".
# 사용자 요청(2026-12-24, "init 로 설정하는 값을 필수 중심으로 최소화 — 순서상 admin login 후 웹 UI로
# 설정해도 되는 설정 정보의 경우 init에서 제외") — GROUP_PLATFORM_LLM은 두 EnvVar의 설명 그대로 "웹
# 화면(모델 추천·최적화 → 공통 모델 설정)에서 아직 지정하지 않았을 때 쓰는 기본"일 뿐이라, 거기서 그대로
# 정하면 되는 값을 설치 시점에 또 물을 필요가 없다 — 값이 전혀 없으면 기본 답을 "아니오"로 건너뛴다.
OPTIONAL_GROUPS = {
    GROUP_SMTP: "결재·완료 등 알림을 메일로도 받으려면 설정하세요.",
    GROUP_SSO: "회사 IdP(Okta·Azure AD·Google Workspace 등)로 로그인하려면 설정하세요(2026-12-29) — 비우면 지금처럼 아이디·비밀번호 로그인만 씁니다.",
    GROUP_ADVANCED: "보통은 기본값 그대로 둡니다(실행 방식·검색 엔진·자동 검사 끄기 등).",
    GROUP_PLATFORM_LLM: "관리자 로그인 뒤 웹 화면(설정 → 모델 관리 → 모델 배정)에서 정하는 것을 권합니다 — "
                        "여기서는 그보다 먼저 .env로 미리 고정해 둘 때만 설정하세요.",
}

# 연동 설정 화면(admin)에서 등록하는 연결이 "이름"만 저장하는 비밀 환경변수 — 이름은 등록하는 사람이 정한다
# (`hair check --db-path`가 등록된 이름을 읽어 값이 있는지 보여 준다). 표: (테이블, 열, 설명, 연결 이름 열).
CONNECTOR_SECRET_SOURCES: tuple[tuple[str, str, str, str], ...] = (
    ("data_connections", "password_env", "사내 DB 비밀번호", "name"),
    ("mail_inboxes", "password_env", "메일 수신함 앱 비밀번호", "name"),
    ("calendar_feeds", "source", "캘린더 iCal 주소", "name"),
)

# 순서·그룹은 env.sample과 맞춘다 — `render_env_file()`이 그대로 이 순서로 쓴다.
ENV_VARS: tuple[EnvVar, ...] = (
    EnvVar(
        "ANTHROPIC_API_KEY", "LLM Provider API 키",
        "Anthropic(Claude) API 키 — https://console.anthropic.com/settings/keys",
        secret=True,
    ),
    EnvVar(
        "OPENAI_API_KEY", "LLM Provider API 키",
        "OpenAI API 키 — https://platform.openai.com/api-keys",
        secret=True,
    ),
    EnvVar(
        "OLLAMA_BASE_URL", "로컬 LLM(Ollama)",
        "로컬 Ollama 서버 주소(API 키 불필요, 비우면 기본값을 쓴다)",
        default="http://localhost:11434",
    ),
    EnvVar(
        "TAVILY_API_KEY", "외부 웹 검색(Tavily)",
        '"실시간웹검색" 등 Tavily 기반 Skill/Tool용 API 키 — https://tavily.com',
        secret=True,
    ),
    EnvVar(
        "HAIR_PLATFORM_LLM_PROVIDER", GROUP_PLATFORM_LLM,
        "웹 화면(모델 추천·최적화 → 공통 모델 설정)에서 아직 지정하지 않았을 때 쓰는 기본 provider"
        "(anthropic/openai/ollama 중 하나)",
    ),
    EnvVar(
        "HAIR_PLATFORM_LLM_MODEL", GROUP_PLATFORM_LLM,
        "위 provider와 함께 지정하는 기본 모델명(provider 없이 지정하면 무시된다)",
    ),
    EnvVar(
        "HAIR_PLATFORM_SECRET_KEY", "서버/보안",
        "세션 서명 키 — 127.0.0.1/localhost 바깥으로 띄우면(`hair serve --host 0.0.0.0` 등) 필수",
        secret=True, generator=generate_secret_key,
    ),
    EnvVar(
        "HAIR_GITHUB_TOKEN", "코드 저장소 PR(GitHub)",
        "결과물을 브랜치로 push한 뒤 PR을 자동으로 열 때 쓰는 토큰(저장소 Contents·Pull requests 쓰기 권한). "
        "비우면 PR 만들기 링크만 드린다",
        secret=True,
    ),
    EnvVar("HAIR_SMTP_HOST", GROUP_SMTP, "SMTP 서버 호스트(비우면 메일 알림이 비활성)"),
    EnvVar("HAIR_SMTP_PORT", GROUP_SMTP, "SMTP 포트(기본 587, HAIR_SMTP_SSL=1이면 465)"),
    EnvVar("HAIR_SMTP_USER", GROUP_SMTP, "SMTP 로그인 계정"),
    EnvVar("HAIR_SMTP_PASSWORD", GROUP_SMTP, "SMTP 로그인 비밀번호", secret=True),
    EnvVar("HAIR_SMTP_FROM", GROUP_SMTP, "발신자 표시 주소(기본: HAIR_SMTP_USER)"),
    EnvVar("HAIR_SMTP_SSL", GROUP_SMTP, '1이면 SMTPS(465), 그 외엔 STARTTLS'),
    # SSO/OIDC 로그인(2026-12-29, 경쟁 제품 벤치마크 — `oidc.py`) — 셋 다 있어야 켜짐.
    EnvVar("HAIR_OIDC_ISSUER", GROUP_SSO, "IdP의 issuer URL(예: https://your-org.okta.com)"),
    EnvVar("HAIR_OIDC_CLIENT_ID", GROUP_SSO, "IdP에 등록한 클라이언트 ID"),
    EnvVar("HAIR_OIDC_CLIENT_SECRET", GROUP_SSO, "IdP에 등록한 클라이언트 비밀값", secret=True),
    EnvVar("HAIR_OIDC_REDIRECT_URI", GROUP_SSO, "콜백 주소(비우면 요청 주소로 자동 구성 — 운영은 IdP에 등록한 값과 맞춰 명시 권장)"),
    EnvVar("HAIR_OIDC_SCOPE", GROUP_SSO, "요청할 scope(기본 'openid email profile')", default="openid email profile"),
    EnvVar("HAIR_OIDC_DEFAULT_ROLE", GROUP_SSO, "처음 로그인하는 SSO 사용자에게 줄 역할(기본 viewer)", default="viewer"),
    # 서버 운영(2026-11-26, P1-6 2단계·P1-9 3단계)
    EnvVar(
        "HAIR_WORKER_MODE", GROUP_OPERATION,
        "AI 실행 방식 — embedded(기본: 웹 서버가 직접 실행) | external(웹 서버는 기록만, `hair worker`가 실행 — "
        "웹 서버를 재시작해도 실행이 계속됨. hair serve와 hair worker를 같은 값·같은 --db-path로 함께 띄운다)",
        default="embedded",
    ),
    EnvVar(
        "HAIR_TLS_CA_FILE", GROUP_OPERATION,
        "사내 인증서(CA·자체 서명) 파일 경로 — 사내 메일 서버(IMAP·SMTP) 인증서를 확인할 수 없다고 나올 때만(비우면 시스템 기본 신뢰 목록)",
    ),
    EnvVar(
        "HAIR_PUBLIC_URL", GROUP_OPERATION,
        "사람들이 브라우저로 여는 HAIR 주소(예: http://hair.회사.local:8000) — 메일·Slack/Teams 알림에 그 결재·할 일로 "
        "바로 가는 링크를 붙인다(비우면 링크 없이 보냄)",
    ),
    EnvVar(
        "HAIR_TIMEZONE", GROUP_OPERATION,
        "캘린더 일정을 보여 줄 시간대(IANA 이름, 예: Asia/Seoul — 비우면 서버 PC 시간대)",
    ),
    # 고급 옵션 — 기본값 그대로 두는 것을 권장. `hair init`은 원할 때만 묻는다.
    # 세션·CSRF 강화(2026-12-02, #11 — `user_sessions`·`csrf`)
    EnvVar("HAIR_SESSION_IDLE_HOURS", GROUP_ADVANCED,
           "이 시간 동안 아무 요청이 없으면 로그인을 끊는다(기본 12, 0이면 끔 — 최대 수명 14일은 그대로)", default="12"),
    EnvVar("HAIR_COOKIE_SECURE", GROUP_ADVANCED,
           "1이면 로그인 쿠키를 HTTPS에서만 보낸다 — HTTPS로 운영할 때 켠다(기본 끔: 로컬 http://)", default="0"),
    EnvVar("HAIR_TRUSTED_ORIGINS", GROUP_ADVANCED,
           "쿠키 로그인으로 바꾸기 요청을 보내도 되는 다른 출처(쉼표 구분, 예: https://hair.example.com) — "
           "리버스 프록시 뒤에서 주소가 다를 때만. 같은 주소의 화면은 따로 적지 않아도 된다"),
    EnvVar("HAIR_STAGE_STALL_SECONDS", GROUP_ADVANCED,
           "파이프라인 단계가 이 초 동안 진행 없이 멈추면 정리하고 '이어서 실행'할 수 있게 함(기본 2700=45분, 0=끔)",
           default="2700"),
    EnvVar("HAIR_EXECUTION_STALL_SECONDS", GROUP_ADVANCED,
           "단독·임시 팀·팀 Agent 실행이 이 초 동안 진행 없이 멈추면 정리함(기본 2700=45분, 0=끔) — "
           "`HAIR_STAGE_STALL_SECONDS`와 같되 파이프라인이 아닌 '직접 실행' 경로", default="2700"),
    EnvVar("HAIR_VECTOR_BACKEND", GROUP_ADVANCED,
           "지식 베이스 검색 엔진 — chroma(기본) | sqlite(예전 방식, 청크가 많으면 느림)", default="chroma"),
    EnvVar("HAIR_VECTOR_DIR", GROUP_ADVANCED,
           "벡터 색인 저장 폴더(기본 <DB 파일>-vectors, 지워도 hair reindex-vectors로 다시 만듦)"),
    EnvVar("HAIR_EVAL_HTML_REPORT", GROUP_ADVANCED,
           "0이면 평가마다 만드는 Gate A-G HTML 리포트를 만들지 않음(기본 1)", default="1"),
    EnvVar("HAIR_LANGUAGE_QA", GROUP_ADVANCED, "0이면 한국어 결과물 자동 언어 교정을 끔(기본 1)", default="1"),
    EnvVar("HAIR_LEXICON_CHECK", GROUP_ADVANCED,
           "0이면 사전에 없는 한국어 낱말 탐지('낱말확인')를 끔(기본 1, 분석기 메모리 약 360MB)", default="1"),
    EnvVar("HAIR_OTEL_ENDPOINT", GROUP_ADVANCED,
           "실행 추적을 OpenTelemetry 수집기로 보낼 주소(OTLP/HTTP, 예: http://collector:4318/v1/traces — 비우면 끔)"),
    EnvVar("HAIR_OTEL_HEADERS", GROUP_ADVANCED, "수집기 인증 헤더(이름=값을 쉼표로, 예: x-api-key=...)", secret=True),
    EnvVar("HAIR_CLOUD_PII_MASKING", GROUP_ADVANCED,
           "클라우드 모델(OpenAI·Anthropic)로 보내기 전 주민등록번호·카드번호·전화번호·이메일을 [종류]로 가림(1=켬 기본, 0=끔)",
           default="1"),
    EnvVar("HAIR_NUMERIC_CHECK", GROUP_ADVANCED,
           "0이면 결과물 퍼센트 수치 근거 검사('수치근거')를 끔(기본 1)", default="1"),
    EnvVar("HAIR_OLLAMA_MAX_OUTPUT_TOKENS", GROUP_ADVANCED,
           "Ollama 모델의 최대 출력 토큰 재정의(비우면 모델 목록 설정값)"),
    EnvVar("HAIR_THINKING_LIMIT", GROUP_ADVANCED,
           "로컬 모델이 생각에 쓸 수 있는 토큰 수(기본 12000, 0=한도 없음). 넘거나 같은 말을 되풀이하면 멈추고 생각 없이 다시 부른다"),
    EnvVar("HAIR_OLLAMA_MAX_CONCURRENT", GROUP_ADVANCED,
           "Ollama 모델에 한 번에 보내는 호출 수 기본값(기본 1 — Ollama는 하나씩 처리. OLLAMA_NUM_PARALLEL을 올렸다면 "
           "그 값, 0이면 상한 없음). 넘는 호출은 기다리고 대화 응답이 파이프라인보다 먼저 들어간다. 모델별 값은 모델 "
           "모델 목록 '동시 실행 상한'", default="1"),
    EnvVar("HAIR_BACKUP_DIR", GROUP_ADVANCED,
           "백업 저장 폴더(hair backup·자동 백업·초기화 전 백업, 비우면 DB 파일 옆 backups/) — 다른 디스크·NAS를 권장",
           default=""),
    EnvVar("HAIR_BACKUP_KEEP", GROUP_ADVANCED,
           "hair serve가 하루 한 번 뜨는 자동 백업을 최근 몇 개 남길지(기본 7, 0이면 자동 백업 끔)", default="7"),
    EnvVar("HAIR_TOOL_SANDBOX", GROUP_ADVANCED,
           "admin이 등록한 Python 도구의 실행 격리 — auto(기본: Docker가 있으면 Docker, 없으면 비밀 값·작업 폴더를 "
           "넘기지 않고 자원·네트워크를 제한한 로컬 실행) | docker(Docker가 없으면 실행하지 않음 — 운영 배포 권장)",
           default="auto"),
    EnvVar("HAIR_ALLOW_LOCAL_CODE_RUN", GROUP_ADVANCED,
           "1이면 Docker 샌드박스 대신 로컬에서 코드 테스트(Python·JavaScript) 실행, 브라우저 샌드박스 없이도 화면실행 "
           "점검(격리 없음 — 운영 비권장, 기본 0)", default="0"),
)

_BY_KEY: dict[str, EnvVar] = {v.key: v for v in ENV_VARS}


def by_group() -> dict[str, list[EnvVar]]:
    out: dict[str, list[EnvVar]] = {}
    for var in ENV_VARS:
        out.setdefault(var.group, []).append(var)
    return out


def mask(value: str) -> str:
    """비밀값을 화면에 내보일 때 쓴다 — 값 자체는 그대로 노출하지 않는다."""
    if not value:
        return ""
    if len(value) <= 4:
        return "*" * len(value)
    return f"{value[:2]}…{value[-2:]}"


def parse_env_file(path: Path) -> dict[str, str]:
    """`.env` 파일에서 `KEY=VALUE` 줄만 뽑는다(주석·빈 줄은 건너뜀).
    python-dotenv와 같은 간단한 포맷만 지원한다 — 따옴표로 감싼 값은 벗긴다."""
    values: dict[str, str] = {}
    # 실측 버그(2027-01-02, 직접 테스트) — `--path`에 디렉터리를 주면 `exists()`는 True인데
    # `read_text()`가 `IsADirectoryError`를 던져 `hair check`/`hair init`이 traceback으로
    # 죽었다(`hair serve`/`worker`는 `load_dotenv()`만 써서 디렉터리를 조용히 무시 — 비대칭이었다).
    # 파일이 아니면(디렉터리 포함) 빈 값으로 — 없는 파일과 똑같이 취급한다.
    if not path.is_file():
        return values
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        if key.startswith("export "):
            key = key[len("export "):].strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        if key:
            values[key] = value
    return values


def leftover_assignments(path: Path) -> list[str]:
    """`.env`에 이미 있는, 이 모듈이 모르는 `KEY=VALUE` 줄을 그대로 보존하려고 뽑는다
    (사용자가 직접 추가한 설정을 `hair init`이 덮어써 지우지 않도록)."""
    out: list[str] = []
    for key, value in parse_env_file(path).items():
        if key not in _BY_KEY:
            out.append(f"{key}={value}")
    return out


def effective_values(path: Path) -> dict[str, str]:
    """실제로 서버가 보게 될 값 — 이미 셸에 export된 값이 `.env`보다 우선한다
    (python-dotenv 기본 동작, override=False — cli.py의 `load_dotenv()` 참고)."""
    out = parse_env_file(path)
    for key in list(out) + [v.key for v in ENV_VARS]:
        if key in os.environ:
            out[key] = os.environ[key]
    return out


def render_env_file(values: dict[str, str], extra_lines: list[str] | None = None) -> str:
    """ENV_VARS 순서·그룹으로 `.env` 내용을 만든다. 값이 없는 키는 주석으로 남긴다
    (env.sample과 같은 스타일 — 전부 선택이라 안 채워도 서버는 뜬다)."""
    lines = [
        "# HAIR-Platform .env — `hair init`으로 생성/갱신했다(직접 편집해도 된다).",
        "# 전부 선택(optional)이다 — 비워 둬도 서버는 뜬다. 점검: `hair check`",
        "",
    ]
    for group, vars_ in by_group().items():
        lines.append(f"# ---------- {group} ----------")
        for var in vars_:
            lines.append(f"# {var.desc}")
            value = (values.get(var.key) or "").strip()
            if value:
                lines.append(f"{var.key}={value}")
            else:
                lines.append(f"# {var.key}=" + (var.default or ""))
        lines.append("")
    if extra_lines:
        lines.append("# ---------- 기타(hair init이 모르는 값 — 직접 추가한 설정, 그대로 보존) ----------")
        lines.extend(extra_lines)
        lines.append("")
    return "\n".join(lines).rstrip("\n") + "\n"


def cross_check(values: dict[str, str]) -> list[tuple[str, str]]:
    """개별 값만 보면 안 보이는 불일치 — 반환: (level, message) 목록. level: "warn" | "error"."""
    issues: list[tuple[str, str]] = []
    has_anthropic = bool((values.get("ANTHROPIC_API_KEY") or "").strip())
    has_openai = bool((values.get("OPENAI_API_KEY") or "").strip())
    provider = (values.get("HAIR_PLATFORM_LLM_PROVIDER") or "").strip().lower()

    if not provider and not has_anthropic and not has_openai:
        issues.append((
            "warn",
            (
                "ANTHROPIC_API_KEY/OPENAI_API_KEY/HAIR_PLATFORM_LLM_PROVIDER가 전부 없습니다 — "
                "다른 설정(화면의 공통 모델 설정 등)이 없으면 LLM 호출이 실패합니다"
                "(Ollama를 쓰려면 provider를 명시적으로 ollama로 지정해야 합니다)"
            ),
        ))
    if provider == "anthropic" and not has_anthropic:
        issues.append((
            "warn",
            "HAIR_PLATFORM_LLM_PROVIDER=anthropic인데 ANTHROPIC_API_KEY가 없습니다",
        ))
    if provider == "openai" and not has_openai:
        issues.append((
            "warn",
            "HAIR_PLATFORM_LLM_PROVIDER=openai인데 OPENAI_API_KEY가 없습니다",
        ))
    if provider and provider not in ("anthropic", "openai", "ollama"):
        issues.append((
            "warn",
            (
                f"HAIR_PLATFORM_LLM_PROVIDER={provider!r}는 지원하지 않는 provider입니다"
                "(anthropic/openai/ollama 중 하나)"
            ),
        ))
    if (values.get("HAIR_PLATFORM_LLM_MODEL") or "").strip() and not provider:
        issues.append((
            "warn",
            "HAIR_PLATFORM_LLM_MODEL만 있고 HAIR_PLATFORM_LLM_PROVIDER가 없으면 무시됩니다",
        ))

    smtp_host = (values.get("HAIR_SMTP_HOST") or "").strip()
    other_smtp = ("HAIR_SMTP_USER", "HAIR_SMTP_PASSWORD", "HAIR_SMTP_PORT", "HAIR_SMTP_FROM")
    if smtp_host:
        if not (values.get("HAIR_SMTP_USER") or "").strip():
            issues.append(("warn", "HAIR_SMTP_HOST는 있는데 HAIR_SMTP_USER가 없습니다"))
        port = (values.get("HAIR_SMTP_PORT") or "").strip()
        if port and not port.isdigit():
            issues.append(("error", f"HAIR_SMTP_PORT={port!r}가 숫자가 아닙니다 — 메일 발송 시점에 오류가 납니다"))
        ssl = (values.get("HAIR_SMTP_SSL") or "").strip()
        if ssl and ssl != "1":
            issues.append(("warn", f"HAIR_SMTP_SSL={ssl!r}는 \"1\"이 아니면 무시되고 STARTTLS로 동작합니다"))
    elif any((values.get(k) or "").strip() for k in other_smtp):
        issues.append(("warn", "HAIR_SMTP_HOST 없이 다른 SMTP 값만 있습니다 — 메일 알림이 비활성 상태입니다"))

    oidc_keys = ("HAIR_OIDC_ISSUER", "HAIR_OIDC_CLIENT_ID", "HAIR_OIDC_CLIENT_SECRET")
    oidc_present = [k for k in oidc_keys if (values.get(k) or "").strip()]
    if oidc_present and len(oidc_present) < len(oidc_keys):
        missing = [k for k in oidc_keys if k not in oidc_present]
        issues.append(("warn", f"SSO 설정이 일부만 있습니다({'·'.join(missing)} 없음) — "
                               "셋 다 있어야 SSO 로그인이 켜집니다. 지금은 꺼진 채로 동작합니다"))
    issuer = (values.get("HAIR_OIDC_ISSUER") or "").strip()
    if issuer and not re.match(r"^https://", issuer):
        issues.append(("warn", f"HAIR_OIDC_ISSUER={issuer!r}는 https://로 시작해야 합니다(IdP 메타데이터 조회가 실패합니다)"))
    redirect_uri = (values.get("HAIR_OIDC_REDIRECT_URI") or "").strip()
    if redirect_uri and not re.match(r"^https?://[^\s/]+", redirect_uri):
        issues.append(("warn", f"HAIR_OIDC_REDIRECT_URI={redirect_uri!r}는 http:// 또는 https://로 시작해야 합니다"))

    # 서버 운영·고급 옵션(2026-11-26) — 정해진 값 밖이면 코드가 조용히 기본값으로 동작하므로 알려 준다.
    def _v(key: str) -> str:
        return (values.get(key) or "").strip()

    choices = {"HAIR_WORKER_MODE": ("embedded", "external"), "HAIR_VECTOR_BACKEND": ("chroma", "sqlite"), "HAIR_TOOL_SANDBOX": ("auto", "docker")}
    for key, allowed in choices.items():
        if _v(key) and _v(key).lower() not in allowed:
            issues.append(("warn", f"{key}={_v(key)!r}는 쓸 수 없는 값입니다 — {'·'.join(allowed)} 중 하나(지금은 기본값 "
                                   f"{allowed[0]}로 동작)"))
    for key in ("HAIR_EVAL_HTML_REPORT", "HAIR_LANGUAGE_QA", "HAIR_LEXICON_CHECK", "HAIR_NUMERIC_CHECK", "HAIR_CLOUD_PII_MASKING",
                "HAIR_ALLOW_LOCAL_CODE_RUN"):
        if _v(key) and _v(key) not in ("0", "1"):
            issues.append(("warn", f"{key}={_v(key)!r} — 0 또는 1로 적으세요"))
    for key in ("HAIR_STAGE_STALL_SECONDS", "HAIR_EXECUTION_STALL_SECONDS", "HAIR_OLLAMA_MAX_OUTPUT_TOKENS",
                "HAIR_OLLAMA_MAX_CONCURRENT", "HAIR_BACKUP_KEEP"):
        if _v(key) and not _v(key).isdigit():
            issues.append(("error", f"{key}={_v(key)!r}가 숫자가 아닙니다"))
    if _v("HAIR_PUBLIC_URL") and not re.match(r"^https?://[^\s/]+", _v("HAIR_PUBLIC_URL")):
        issues.append(("warn", f"HAIR_PUBLIC_URL={_v('HAIR_PUBLIC_URL')!r}는 http:// 또는 https://로 시작해야 합니다 — "
                               "알림에 바로 열기 링크를 붙이지 않습니다"))
    if _v("HAIR_TIMEZONE"):
        try:
            from zoneinfo import ZoneInfo

            ZoneInfo(_v("HAIR_TIMEZONE"))
        except Exception as _exc:  # noqa: BLE001 — ZoneInfoNotFoundError·ValueError
            diagnostics.swallowed("env_setup.cross_check", _exc)
            issues.append(("warn", f"HAIR_TIMEZONE={_v('HAIR_TIMEZONE')!r}는 알 수 없는 시간대입니다(예: Asia/Seoul) — "
                                   "서버 PC 시간대로 동작합니다"))
    if _v("HAIR_TLS_CA_FILE") and not os.path.isfile(os.path.expanduser(_v("HAIR_TLS_CA_FILE"))):
        issues.append(("error", f"HAIR_TLS_CA_FILE={_v('HAIR_TLS_CA_FILE')!r} 파일이 없습니다 — 메일 서버 연결이 실패합니다"))
    if _v("HAIR_BACKUP_DIR"):
        bdir = os.path.expanduser(_v("HAIR_BACKUP_DIR"))
        parent = bdir if os.path.isdir(bdir) else os.path.dirname(os.path.abspath(bdir))
        if not os.path.isdir(parent) or not os.access(parent, os.W_OK):
            issues.append(("error", f"HAIR_BACKUP_DIR={_v('HAIR_BACKUP_DIR')!r}에 쓸 수 없습니다 — 백업이 실패합니다"))
    if _v("HAIR_BACKUP_KEEP") == "0":
        issues.append(("warn", "HAIR_BACKUP_KEEP=0 — 자동 백업이 꺼져 있습니다(hair backup으로 직접 뜨세요)"))
    if _v("HAIR_ALLOW_LOCAL_CODE_RUN") == "1":
        issues.append(("warn", "HAIR_ALLOW_LOCAL_CODE_RUN=1 — 코드 테스트가 격리 없이 서버 PC에서 실행됩니다(운영 비권장)"))

    return issues


def connector_secret_check(db_path: str, values: dict[str, str]) -> tuple[list[tuple[str, str, str, bool]],
                                                                         list[tuple[str, str]]]:
    """DB에 등록된 연동(사내 DB·메일 수신함·캘린더)이 이름만 저장한 비밀 환경변수와, 작업 프로세스 상태.
    반환: ([(종류, 연결 이름, 환경변수 이름, 값 있음)], [(level, message)]). DB가 없으면 빈 목록."""
    import sqlite3

    rows: list[tuple[str, str, str, bool]] = []
    issues: list[tuple[str, str]] = []
    if not db_path or db_path == ":memory:" or not Path(db_path).exists():
        return rows, issues
    try:
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
        conn.row_factory = sqlite3.Row
    except sqlite3.Error:
        return rows, issues
    try:
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        for table, col, label, name_col in CONNECTOR_SECRET_SOURCES:
            if table not in tables:
                continue
            where = " WHERE is_active = 1" + (" AND source_kind = 'url'" if table == "calendar_feeds" else "")
            for r in conn.execute(f"SELECT {name_col} AS n, {col} AS env FROM {table}{where} ORDER BY n"):  # noqa: S608
                env = (r["env"] or "").strip()
                if not env:
                    continue
                ok = bool((values.get(env) or os.environ.get(env) or "").strip())
                rows.append((label, r["n"], env, ok))
                if not ok:
                    issues.append(("warn", f"{label} — 연결 「{r['n']}」이 쓰는 환경변수 {env}가 비어 있습니다(.env에 넣거나 export)"))
        mode = (values.get("HAIR_WORKER_MODE") or "embedded").strip().lower()
        if mode == "external" and "worker_heartbeats" in tables:
            import time

            alive = [r for r in conn.execute("SELECT beat_at FROM worker_heartbeats") if time.time() - r[0] <= 30]
            if not alive:
                issues.append(("warn", "HAIR_WORKER_MODE=external인데 작업 프로세스가 실행되고 있지 않습니다 — "
                                       f"'hair worker --db-path {db_path}'를 함께 띄우세요(없으면 AI 실행이 쌓이기만 함)"))
    finally:
        conn.close()
    return rows, issues


def dependency_check() -> list[tuple[str, str]]:
    """설치된 핵심 패키지 버전을 전체 테스트를 통과한 조합(`verified_versions.py`)과 비교한다(2026-11-25, P0-2).

    실측 사례: 운영 서버(conda)가 crewai 1.6.1, 테스트 환경이 1.15.22여서 Crew 실행 경로가 다르게 동작했다.
    메이저·마이너 버전이 다르면 경고(패치 차이는 무시), 설치 안 된 선택 패키지는 건너뛴다(그 기능을 안 쓰는 것)."""
    import importlib.metadata as md

    from hair_platform.verified_versions import VERIFIED

    def _minor(version: str) -> tuple[str, ...]:
        return tuple(version.split(".")[:2])

    issues: list[tuple[str, str]] = []
    for name, verified in VERIFIED.items():
        try:
            installed = md.version(name)
        except md.PackageNotFoundError:
            continue
        if _minor(installed) != _minor(verified):
            issues.append((
                "warn",
                f"{name} {installed} 설치됨 — 검증된 버전은 {verified}입니다. 동작이 테스트와 다를 수 있습니다 "
                f'(같은 조합으로 맞추기: pip install "hair-platform[all]" -c constraints.txt)',
            ))
    return issues

