# 명령어(CLI) 빠른 참조

`hair` 명령은 설치와 동시에 쓸 수 있습니다. 전체 목록과 각 명령의 옵션·예시는 언제든 `hair --help` 또는 `hair <명령> --help`로 다시 볼 수 있습니다 — 이 부록은 그 11개 명령을 한 장에 모은 것입니다.

## 명령 11종

| 명령 | 하는 일 | 자주 쓰는 형태 |
|---|---|---|
| `init` | `.env` 환경변수 설정 + 첫 admin 계정 만들기(최초 1회, 대화형) | `hair init` |
| `check` | `.env`·환경변수 점검 — 연동 비밀값 누락, 작업 프로세스(20장) 상태까지 확인 | `hair check --db-path hair.db` |
| `serve` | 웹 화면(UI) + API 서버 실행 | `hair serve --port 8000` |
| `worker` | 작업 프로세스 실행 — `HAIR_WORKER_MODE=external`일 때만 웹 서버를 재시작해도 파이프라인·에이전트 실행이 유지됨(20장) | `HAIR_WORKER_MODE=external hair worker --concurrency 4` |
| `bootstrap-admin` | 첫 admin 계정을 따로/다시 만들기(`init`이 이미 만들었으면 필요 없음) | `hair bootstrap-admin -u admin -p 'change-me'` |
| `reindex-vectors` | 지식 베이스 벡터 DB를 SQLite 원본에 맞춰 다시 만들기(비용 없음, 17장) | `hair reindex-vectors --rebuild` |
| `reset-data` | 운영 데이터 전부 초기화 — **되돌릴 수 없음**(20장) | `hair reset-data --yes` |
| `backup` | 데이터 백업(DB + 지식 벡터를 `.tar.gz` 한 파일로, 서버가 켜져 있어도 일관된 사본, 20장) | `hair backup` |
| `restore` | 백업으로 되돌리기(서버를 끄고 실행, 20장) — 되돌릴지 묻는 확인이 뜬다(생략하려면 `--yes`) | `hair restore backups/hair-backup-....tar.gz --yes` |
| `export-all` | 열린 형식(JSON Lines zip)으로 통째로 내보내기 — 비밀번호·키·토큰은 빠짐 | `hair export-all --out hair-export.zip` |
| `eval` | 평가 요약 — 팀 평균 점수·확인할 점 정확도·Gate별 사람 판정 일치(읽기 전용, 06장) | `hair eval` |

## 처음 설치할 때 — 순서대로

```bash
hair init                                       # .env 설정 + 첫 admin 계정(대화형)
hair check                                      # 값이 제대로 들어갔는지 확인
hair serve --port 8000                          # 웹 화면 + API 서버 실행
```

묻지 않고 한 번에 끝내려면(`init`에 그대로 전달):

```bash
hair init --yes --admin-user admin --admin-password 'change-me'
```

## 사내망에 여러 명이 쓸 때(03장)

```bash
hair serve --host 0.0.0.0 --port 8000 --no-browser   # --reload는 쓰지 않는다(파일이 바뀔 때마다 재시작돼 모두 끊김)
```

## 재배포가 잦은 운영 환경(20장)

```bash
# hair serve·hair worker 둘 다 HAIR_WORKER_MODE=external로 띄워야 한다 — 한쪽만 바꾸면 여전히 embedded로 동작함
HAIR_WORKER_MODE=external hair serve
HAIR_WORKER_MODE=external hair worker --concurrency 4   # 웹 서버와는 별도 프로세스로, DB 파일은 반드시 같은 것을 가리켜야 함
```

## 데이터 안전 — 백업·복원·초기화

```bash
hair backup                                      # 수동으로 지금 바로 백업
hair restore backups/hair-backup-20261224.tar.gz --yes # hair serve·hair worker를 먼저 끄고 실행(확인 프롬프트 생략은 --yes)
hair reset-data --yes                            # 되돌릴 수 없음 — 반드시 먼저 backup
hair bootstrap-admin -u admin -p 'change-me'     # reset-data 뒤 첫 admin 계정 다시 만들기
```

## 요약

1. 명령은 11개뿐이고, 옵션은 언제든 `hair <명령> --help`로 다시 확인할 수 있다.
2. 설치는 `init → check → serve` 세 단계, 운영 안전은 `backup`을 습관화하는 것 하나로 요약된다.
3. `reset-data`는 되돌릴 수 없는 유일한 명령이다 — 실행 전 항상 `backup`을 먼저 한다.
