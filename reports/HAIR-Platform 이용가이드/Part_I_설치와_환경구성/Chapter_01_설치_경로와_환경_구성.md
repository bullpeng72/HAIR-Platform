# 01. 설치 경로와 환경 구성

**읽는 사람**: admin(설치 담당자)

## 설치 — 소스냐 PyPI냐

```bash
# PyPI(권장 — 운영 배포)
pip install "hair-platform[all]"

# 소스(개발·커스터마이징)
python -m venv .venv && source .venv/bin/activate
pip install -e ".[all]" -c constraints.txt
```

최소 설치(`pip install -e .` 또는 `pip install hair-platform`)만으로도 웹 화면·API·파이프라인 엔진·대화·에이전트·도구가 전부 동작합니다. `[all]`이 더하는 것은 선택 기능뿐입니다.

| extra | 필요할 때 |
|---|---|
| *(기본)* | 웹 화면, 파이프라인 엔진, 대화·스킬·에이전트, Ollama·Anthropic·OpenAI, MCP 도구, 문서 업로드, Word·Excel·PowerPoint 내보내기 |
| `korean` | 사전에 없는 한국어 낱말 탐지("낱말확인" 배지) |
| `vectordb` | 지식 검색을 ChromaDB로(빠름). 없으면 SQLite 전체 비교 |
| `ontology` | 문서에서 개념·관계를 온톨로지로 자동 추출 |
| `dbconnect` | 사내 DB 조회에 PostgreSQL·MySQL 연결 |
| `e2e` | 화면 자동 테스트 + HTML 결과물 "화면실행" 점검 |
| `dev` | 테스트·린트·커버리지 |
| `all` | `korean`+`vectordb`+`ontology`(무거운 선택 기능 전부, `dbconnect`·`e2e`·`dev` 제외) |

> 💡 다온테크처럼 한국어 문서를 많이 쓰는 조직이면 최소한 `korean`·`vectordb`는 함께 설치하는 쪽을 권합니다 — 각각 "낱말확인" 배지와 지식 검색 속도에 직접 영향을 줍니다.

## 환경변수 + 첫 admin 계정 — `hair init` 한 번으로

```bash
hair init      # 하나씩 물어 .env에 저장(Enter = 기본값/현재값 유지) + 계정이 없으면 첫 admin까지
hair check     # .env + 셸 환경변수를 합쳐 보여주고 흔한 실수를 찾음
```

![터미널 — `hair init` 대화형 질문 진행 화면. 클라우드 키·메일·고급 옵션은 전부 Enter로 건너뛰고, "플랫폼 공통 기본 LLM"만 열어 Ollama로 지정했다. 끝에 계정이 없어 첫 admin까지 그 자리에서 만들었다](../images/01/CAP-01-1_hair_init.png)

`hair init`이 순서대로 묻는 것:

- AI 모델 API 키(Anthropic·OpenAI), 로컬 Ollama 주소, Tavily(웹 검색) 키 — 전부 선택, 비워도 됩니다.
- 세션 서명 키 — 127.0.0.1 밖으로 띄울 계획이면 꼭 만드세요(03장에서 다시 다룹니다).
- GitHub 토큰, 메일 알림(SMTP) — 필요할 때만.
- **서버 운영**(작업 프로세스 embedded/external, 시간대) — 기본은 embedded로 Enter만 치면 되고, external로 바꾸려면 20장을 먼저 읽으세요. 여기서 정한 값이 `.env`의 `HAIR_WORKER_MODE`가 되어 `hair serve`·`hair worker` 둘 다에 적용됩니다.
- **첫 admin 계정** — 계정이 하나도 없으면 아이디·비밀번호를 물어 그 자리에서 만듭니다. 이 한 번으로 `.env` 저장과 관리자 계정 생성이 끝납니다. 건너뛰었거나 `hair reset-data` 뒤 다시 만들 때는 `hair bootstrap-admin -u <아이디> -p <비밀번호>`를 따로 씁니다.

`hair check`는 `.env`에 적은 값과 실제 셸 환경변수(셸이 우선)를 합쳐 보여주고, 기본 DB 경로까지 함께 봐서 연동 비밀값이 비어 있는지, 작업 프로세스(20장)가 떠 있는지까지 점검합니다.

![터미널 — `hair check` 결과(정상). 클라우드 키를 하나도 안 넣었어도 플랫폼 공통 기본 LLM을 Ollama로 지정해 뒀으므로 "특별한 문제가 없습니다"로 끝난다](../images/01/CAP-01-2_hair_check.png)

값을 바꾼 뒤에는 `hair serve`(작업 프로세스를 쓰면 `hair worker`도)를 재시작해야 반영됩니다.

## AI 모델 키 발급

| provider | 키 발급 | 비용 |
|---|---|---|
| Anthropic | console.anthropic.com (API Keys) | 사용량 과금 |
| OpenAI | platform.openai.com/api-keys | 사용량 과금 |
| **Ollama** | ollama.com에서 설치 후 로컬 실행(키 없음) | **무료**(PC 자원만) |
| Tavily(실시간 웹검색) | tavily.com | 무료 티어 있음 |

비용 없이 먼저 시험해 보고 싶다면 Ollama를 설치하고 모델을 받은 뒤(`ollama pull <모델>`) `hair init`에서 provider를 `ollama`로 고르면 됩니다. 다온테크의 데모 서버도 클라우드 키 없이 Ollama 로컬 모델(Ornith 35B) 하나만으로 구성했습니다 — 비용 없이 전체 기능을 둘러보기에 충분합니다.

> ⚠️ **로컬 모델은 느릴 수 있습니다.** 35B급은 호출 한 번에 몇 분이 걸릴 수 있어, 대화처럼 즉시 답이 필요한 곳에는 7B~14B급을, 파이프라인처럼 기다려도 되는 비동기 작업에는 큰 모델을 쓰는 것을 권합니다. 임베딩(지식 검색)은 한국어 자료라면 `bge-m3`를 권장합니다 — 기본 모델 대비 정답률이 뚜렷이 높았습니다(15문항 중 6개 → 10개).

## 요약

1. 소스에서 커스터마이징할 게 아니면 PyPI(`pip install "hair-platform[all]"`)로 설치한다.
2. `hair init` → `hair check` 순서로 환경을 구성하고 첫 admin까지 한 번에 만든다.
3. 비용 없이 시작하려면 Ollama + 로컬 모델로 충분하다. 단, 응답 속도는 모델 크기에 크게 좌우된다.
