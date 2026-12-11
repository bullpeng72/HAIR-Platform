"""예시 업무로 파이프라인 품질을 비교한다(2026-12-10, 파이프라인 품질 5차).

지시문·담당 에이전트·모델·HAIR 버전을 바꾸면 결과가 나아졌는지 알 수 없었다 — 실제 업무는 매번 다르기 때문이다. 파이프라인마다
**같은 예시 업무**를 정해 두고 바꿀 때마다 다시 돌려 점수를 견준다.

- 실행: **DB 사본**을 쓰는 별도 프로세스(`pipeline_example_run`)에서 처음부터 끝까지 돌린다. 업무 목록·결재·성과 지표·사용량 기록에
  섞이지 않고, 외부로 쓰는 도구는 막고, 사람 승인은 자동으로 넘긴다. 실제 모델을 부르므로 시간과 비용이 든다.
- 점수(100점): 끝까지 감 40 · 꼭 들어갈 말 30 · 문서 점검 통과 15 · 다시 쓰지 않음 15. 정해 둔 말이 없으면 나머지로 환산한다.
- 비교: 같은 예시의 앞선 결과와 10점 이상 차이 나면 "좋아짐/나빠짐". 무엇이 바뀌었는지(단계 설정·에이전트·모델·배운 점·버전)도 적는다.
  모델은 같은 설정으로도 결과가 조금씩 달라지므로 한 번의 작은 차이는 판정하지 않는다."""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import shutil
import signal
import sqlite3
import subprocess  # noqa: S404 — 자기 자신(파이썬 모듈)만 실행한다
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path

from hair_platform import audit, run_versions

MAX_EXAMPLES = 10
MARGIN = 10
TIMEOUT_SECONDS = 3 * 3600  # 예시 하나의 상한
NIGHT_HOURS = range(1, 6)
_POLL_SECONDS = 2.0
_WEIGHTS = {"finished": 40, "words": 30, "document": 15, "first_pass": 15}

# 기본 파이프라인의 예시 업무 — (요청, 꼭 들어갈 말)
DEFAULTS: dict[str, tuple[str, list[str]]] = {
    "소프트웨어 개발 파이프라인": (
        "브라우저에서 바로 실행되는 할 일 목록을 HTML 파일 하나로 만들어 줘. 할 일을 추가·완료 표시·삭제할 수 있고, 새로고침해도 남아 있어야 해.",
        ["<html", "localStorage"]),
    "사업/기획 업무 처리 파이프라인": (
        "동네 빵집을 위한 예약 픽업 서비스 '빵예약'의 사업 기획서를 써 줘. 고객은 하루 방문 100명 안팎의 개인 빵집, 월 이용료 3만 원, 6개월 안에 "
        "50곳 계약이 목표, 초기 예산은 3천만 원, 만드는 사람은 3명이야. 경쟁 서비스는 배달앱 픽업 주문이고, 우리는 당일 남은 빵 예약이 다르다.",
        ["빵예약", "3만 원", "50곳", "3천만 원"]),
    "제안서 작성 파이프라인": (
        "중소 제조업체 '한빛금속'에 낼 재고관리 시스템 도입 제안서를 써 줘. 고객의 문제는 재고 파악에 매주 8시간이 들고 재고 오차가 12%라는 것. 우리 "
        "제안은 바코드 재고관리, 3개월 구축, 비용 4,500만 원, 교육 2회 포함이야.", ["한빛금속", "12%", "4,500만", "3개월"]),
    "실적 보고 파이프라인": (
        "3분기 실적 보고서를 써 줘. 매출: 2분기 100억 원, 3분기 120억 원(목표 130억 원). 영업이익: 2분기 8억 원, 3분기 9억 원(목표 10억 원). 제품별 "
        "3분기 매출은 A 70억, B 30억, C 20억 원. 원인 자료는 없음.", ["92.3", "90", "20", "12.5"]),
    "재무 분석 보고 파이프라인": (
        "상반기 예산 대비 실적 보고서를 써 줘. 매출 예산 50억 원·실적 46억 원, 인건비 예산 12억 원·실적 13억 원, 마케팅비 예산 5억 원·실적 4억 원. "
        "다른 항목은 없음.", ["46억", "92", "13억", "8.3"]),
    "영업 제안 메일 파이프라인": (
        "거래처 '세종물류' 박 팀장에게 보낼 차량 관제 서비스 제안 메일을 써 줘. 박 팀장은 지난달 유류비가 15% 늘었다고 했고, 우리 서비스는 고객 20곳 "
        "평균으로 유류비를 9% 줄여 준다. 다음 주에 30분 통화를 제안해 줘.", ["세종물류", "9%", "30분"]),
    "계약서 1차 검토 파이프라인": (
        "우리가 을인 용역 계약서를 1차 검토해 줘. 제1조(목적) 갑은 을에게 홈페이지 개발을 맡긴다. 제3조(대금) 갑은 검수 완료 후 90일 안에 5천만 원을 "
        "지급한다. 제5조(지연) 을은 납기가 늦으면 하루에 대금의 1%를 낸다. 제7조(손해배상) 을은 갑에게 생긴 모든 손해를 한도 없이 배상한다. "
        "제9조(해지) 갑은 언제든 통지 없이 계약을 해지할 수 있고 이미 한 일의 대가를 주지 않는다.", ["제5조", "제7조", "제9조"]),
    "채용 공고·면접 설계 파이프라인": (
        "백엔드 개발자 채용 공고와 면접 질문을 만들어 줘. 경력 3년 이상, 정규직 1명, 서울 성수동, 주 5일 10시~19시, 연봉 5천만~6천5백만 원, 12월 "
        "31일 마감, 서류 → 기술 면접 → 임원 면접.", ["성수동", "12월 31일", "정규직"]),
}


# ---------------------------------------------------------------- 예시 업무

def seed(conn: sqlite3.Connection) -> int:
    """기본 파이프라인에 예시 업무를 하나씩 넣는다(버전 17 이전 때 한 번, 커밋은 호출자)."""
    n = 0
    for name, (request, words) in DEFAULTS.items():
        row = conn.execute("SELECT id FROM pipeline_templates WHERE name = ?", (name,)).fetchone()
        if row and not conn.execute("SELECT 1 FROM pipeline_examples WHERE template_id = ?", (row[0],)).fetchone():
            conn.execute("INSERT INTO pipeline_examples (template_id, title, request, must_include, source) VALUES (?, ?, ?, ?, 'seed')",
                         (row[0], _title(request), request, json.dumps(words, ensure_ascii=False)))
            n += 1
    return n


def _title(request: str) -> str:
    first = re.split(r"[.\n]", request.strip())[0].strip()
    return first[:40] + ("…" if len(first) > 40 else "")


def list_examples(conn: sqlite3.Connection, template_id: int) -> list[dict]:
    return [{**dict(r), "must_include": json.loads(r["must_include"] or "[]")} for r in conn.execute(
        "SELECT * FROM pipeline_examples WHERE template_id = ? ORDER BY id", (template_id,))]


def add(conn: sqlite3.Connection, actor_id: int, template_id: int, request: str, must_include: list[str] | None = None,
        source: str = "manual") -> int:
    text = (request or "").strip()
    if len(text) < 10:
        raise ValueError("예시 업무를 열 글자 이상 적어 주세요")
    if len(text) > 20_000:
        raise ValueError("예시 업무가 너무 깁니다(2만 자까지)")
    have = list_examples(conn, template_id)
    if len(have) >= MAX_EXAMPLES:
        raise ValueError(f"예시 업무는 파이프라인마다 {MAX_EXAMPLES}개까지입니다")
    if any(e["request"] == text for e in have):
        raise ValueError("같은 예시 업무가 이미 있습니다")
    words = list(dict.fromkeys(w.strip()[:60] for w in must_include or [] if w.strip()))[:10]
    eid = conn.execute("INSERT INTO pipeline_examples (template_id, title, request, must_include, source, created_by) VALUES (?, ?, ?, ?, ?, ?)",
                       (template_id, _title(text), text, json.dumps(words, ensure_ascii=False), source, actor_id)).lastrowid
    assert eid is not None
    audit.record(conn, actor_id, "pipeline_example_added", "pipeline_template", template_id, after={"example_id": eid, "title": _title(text)})
    conn.commit()
    return eid


def remove(conn: sqlite3.Connection, actor_id: int, example_id: int) -> None:
    row = conn.execute("SELECT * FROM pipeline_examples WHERE id = ?", (example_id,)).fetchone()
    if row is None:
        raise LookupError("example_not_found")
    conn.execute("DELETE FROM pipeline_example_results WHERE example_id = ?", (example_id,))
    conn.execute("DELETE FROM pipeline_examples WHERE id = ?", (example_id,))
    audit.record(conn, actor_id, "pipeline_example_deleted", "pipeline_template", row["template_id"], before={"title": row["title"]})
    conn.commit()


def purge_template(conn: sqlite3.Connection, template_id: int) -> None:
    """파이프라인을 지울 때(커밋은 호출자)."""
    conn.execute("DELETE FROM pipeline_example_results WHERE batch_id IN (SELECT id FROM pipeline_example_batches WHERE template_id = ?)",
                 (template_id,))
    conn.execute("DELETE FROM pipeline_example_batches WHERE template_id = ?", (template_id,))
    conn.execute("DELETE FROM pipeline_examples WHERE template_id = ?", (template_id,))


# ---------------------------------------------------------------- 무엇이 바뀌었나

def _hash(value: object) -> str:
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, default=str).encode()).hexdigest()[:16]


def fingerprint(conn: sqlite3.Connection, template_id: int) -> dict[str, str]:
    """결과에 영향을 주는 설정의 지문 — 항목마다 따로 둬서 무엇이 바뀌었는지 안다."""
    from hair_platform import get_version

    stages = run_versions._capture(conn, template_id)
    model_keys = ("llm_provider", "llm_model")
    members = [tuple(r) for r in conn.execute(
        "SELECT a.stage_id, a.role_name, a.instructions, a.seq_order FROM pipeline_stage_agents a JOIN pipeline_stages s ON s.id = a.stage_id "
        "WHERE s.pipeline_template_id = ? ORDER BY a.stage_id, a.seq_order, a.id", (template_id,))]
    roles = sorted({m[1] for m in members})
    marks = ",".join("?" * len(roles)) or "NULL"
    agents = [tuple(r) for r in conn.execute(
        f"SELECT role_name, goal, backstory, expected_output, skill_tags, tuning_config FROM agent_pool WHERE role_name IN ({marks}) "
        "AND status = 'active' ORDER BY role_name, id", roles)]
    models = [tuple(r) for r in conn.execute(
        f"SELECT role_name, llm_provider, llm_model FROM agent_pool WHERE role_name IN ({marks}) AND status = 'active' ORDER BY role_name, id", roles)]
    default = [tuple(r) for r in conn.execute("SELECT * FROM platform_llm_config")]
    learned = [tuple(r) for r in conn.execute(
        "SELECT 'l', l.stage_id, l.text FROM stage_lessons l JOIN pipeline_stages s ON s.id = l.stage_id WHERE s.pipeline_template_id = ? "
        "AND l.status = 'active' UNION ALL SELECT 'e', e.stage_id, e.excerpt FROM stage_examples e JOIN pipeline_stages s ON s.id = e.stage_id "
        "WHERE s.pipeline_template_id = ? AND e.status = 'active' ORDER BY 1, 2, 3", (template_id, template_id))]
    return {
        "단계 설정": _hash([{k: {f: x for f, x in v.items() if f not in model_keys} for k, v in stages.items()}, members]),
        "에이전트": _hash(agents),
        "모델": _hash([models, default, {k: [v.get(f) for f in model_keys] for k, v in stages.items()}]),
        "배운 점·예시": _hash(learned),
        "HAIR 버전": get_version(),
    }


def _changed(before: dict, after: dict) -> list[str]:
    return [k for k in after if before.get(k) != after[k]]


# ---------------------------------------------------------------- 점수

def _squash(text: str) -> str:
    return re.sub(r"[\s,*`]", "", text).lower()


def score(result: dict, must_include: list[str]) -> dict:
    """실행 결과 → {"score", "parts", "missing"}. 끝까지 가지 못했어도 마지막 원고로 부분 점수를 준다(가장 많아야 45점)."""
    finished, written = bool(result.get("finished")), bool((result.get("output") or "").strip())
    text = _squash(result.get("output") or "")
    missing = [w for w in must_include if _squash(w) not in text]
    parts: dict[str, float | None] = {
        "finished": 1.0 if finished else 0.0,
        "words": ((len(must_include) - len(missing)) / len(must_include) if written else 0.0) if must_include else None,
        "document": float(written and not result.get("problems")),
        "first_pass": max(0.0, 1.0 - 0.5 * int(result.get("reworks") or 0)) if finished else 0.0,
    }
    total = sum(_WEIGHTS[k] for k, v in parts.items() if v is not None)
    got = sum(_WEIGHTS[k] * v for k, v in parts.items() if v is not None)
    return {"score": round(got / total * 100), "parts": parts, "missing": missing}


# ---------------------------------------------------------------- 돌리기

def _running(conn: sqlite3.Connection, template_id: int | None = None):
    where, params = ("AND template_id = ?", (template_id,)) if template_id is not None else ("", ())
    for b in conn.execute(f"SELECT * FROM pipeline_example_batches WHERE status = 'running' {where} ORDER BY id DESC", params):  # noqa: S608
        if _state(conn, b) == "running":
            return b
    return None


def _state(conn: sqlite3.Connection, batch) -> str:
    """돌고 있다고 적혀 있어도 그 작업이 끝났으면(서버 재시작 등) 중단된 것이다."""
    if batch["status"] != "running" or batch["background_job_id"] is None:
        return batch["status"]
    job = conn.execute("SELECT status FROM background_jobs WHERE id = ?", (batch["background_job_id"],)).fetchone()
    return "interrupted" if job is not None and job["status"] in ("failed", "interrupted", "done") else "running"


def start(conn: sqlite3.Connection, actor_id: int, template_id: int, background_tasks=None) -> int:
    """이 파이프라인의 예시 업무를 모두 돌린다 → 묶음 id. 안 되면 ValueError(문구는 화면에 그대로)."""
    from hair_platform import job_queue, pipeline_design

    if not list_examples(conn, template_id):
        raise ValueError("예시 업무가 없습니다 — 먼저 추가하세요")
    if _running(conn) is not None:
        raise ValueError("예시 업무를 이미 돌리는 중입니다 — 끝난 뒤에 다시 시작하세요")
    blocked = pipeline_design.blockers(pipeline_design.check(conn, template_id))
    if blocked:
        raise ValueError("설계 점검을 먼저 고쳐 주세요: " + blocked[0]["text"])
    batch = conn.execute("INSERT INTO pipeline_example_batches (template_id, requested_by, fingerprint) VALUES (?, ?, ?)",
                         (template_id, actor_id, json.dumps(fingerprint(conn, template_id), ensure_ascii=False))).lastrowid
    assert batch is not None
    audit.record(conn, actor_id, "pipeline_examples_started", "pipeline_template", template_id, after={"batch_id": batch})
    conn.commit()
    job = job_queue.enqueue(conn, "pipeline.examples", batch, background_tasks=background_tasks)
    conn.execute("UPDATE pipeline_example_batches SET background_job_id = ? WHERE id = ?", (job, batch))
    conn.commit()
    return batch


def stop(conn: sqlite3.Connection, actor_id: int, template_id: int) -> bool:
    batch = _running(conn, template_id)
    if batch is None:
        return False
    conn.execute("UPDATE pipeline_example_batches SET status = 'stopped', finished_at = datetime('now') WHERE id = ?", (batch["id"],))
    audit.record(conn, actor_id, "pipeline_examples_stopped", "pipeline_template", template_id, after={"batch_id": batch["id"]})
    conn.commit()
    return True


def _kill(proc: subprocess.Popen) -> None:
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.killpg(proc.pid, signal.SIGTERM)
    with contextlib.suppress(subprocess.TimeoutExpired):
        proc.wait(10)
        return
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.killpg(proc.pid, signal.SIGKILL)


def _launch(spec: Path, log: Path) -> subprocess.Popen:
    """예시를 돌리는 별도 프로세스 — 정기 실행·작업 처리·추적 내보내기는 켜지 않는다(사본의 일을 대신 돌리면 안 된다)."""
    env = {k: v for k, v in os.environ.items() if k not in ("HAIR_AUTOMATION", "HAIR_OTEL_ENDPOINT", "HAIR_VECTOR_DIR", "HAIR_DB_PATH")}
    env["HAIR_WORKER_MODE"] = "external"
    with log.open("wb") as fh:
        return subprocess.Popen([sys.executable, "-m", "hair_platform.pipeline_example_run", str(spec)],  # noqa: S603
                                stdout=fh, stderr=subprocess.STDOUT, env=env, start_new_session=True)


def run_batch_job(conn: sqlite3.Connection, batch_id: int) -> None:
    """작업 큐 처리기 — DB 사본을 떠서 별도 프로세스로 돌리고, 끝나는 예시부터 결과를 적는다."""
    batch = conn.execute("SELECT * FROM pipeline_example_batches WHERE id = ?", (batch_id,)).fetchone()
    if batch is None or batch["status"] != "running":
        return
    examples = list_examples(conn, batch["template_id"])
    folder = Path(tempfile.mkdtemp(prefix="hair-examples-"))  # 나만 볼 수 있는 폴더(0700)
    try:
        copy = sqlite3.connect(folder / "copy.db")
        conn.backup(copy)
        copy.close()
        results, log, spec = folder / "results.jsonl", folder / "log.txt", folder / "spec.json"
        results.touch()
        spec.write_text(json.dumps({"db": str(folder / "copy.db"), "results": str(results), "template_id": batch["template_id"],
                                    "actor_id": batch["requested_by"], "examples": examples}, ensure_ascii=False, default=str), encoding="utf-8")
        proc = _launch(spec, log)
        done, deadline = 0, time.monotonic() + TIMEOUT_SECONDS * max(1, len(examples))
        while True:
            ended = proc.poll() is not None
            lines = [x for x in results.read_text(encoding="utf-8").split("\n")[:-1] if x]  # 쓰다 만 마지막 줄은 다음에
            for line in lines[done:]:
                _store(conn, batch_id, json.loads(line), examples)
            done = len(lines)
            if ended:
                break
            now = conn.execute("SELECT status FROM pipeline_example_batches WHERE id = ?", (batch_id,)).fetchone()
            if now is None or now[0] != "running" or time.monotonic() > deadline:
                _kill(proc)
                if now is not None and now[0] == "running":
                    _finish(conn, batch_id, "failed", "시간이 너무 오래 걸려 멈췄습니다")
                return
            time.sleep(_POLL_SECONDS)
        if done < len(examples):
            tail = log.read_text(encoding="utf-8", errors="replace").strip().splitlines()[-1:] if log.exists() else []
            _finish(conn, batch_id, "failed", (tail[0] if tail else "예시를 돌리던 프로세스가 끝났습니다")[:300])
        else:
            _finish(conn, batch_id, "done", None)
    except Exception as exc:
        _finish(conn, batch_id, "failed", f"{type(exc).__name__}: {exc}"[:300])
        raise
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def _finish(conn: sqlite3.Connection, batch_id: int, status: str, error: str | None) -> None:
    conn.execute("UPDATE pipeline_example_batches SET status = ?, error = ?, finished_at = datetime('now') WHERE id = ? AND status = 'running'",
                 (status, error, batch_id))
    conn.commit()


def _store(conn: sqlite3.Connection, batch_id: int, result: dict, examples: list[dict]) -> None:
    example = next((e for e in examples if e["id"] == result.get("example_id")), None)
    if example is None or not conn.execute("SELECT 1 FROM pipeline_examples WHERE id = ?", (example["id"],)).fetchone():
        return  # 도는 사이에 지운 예시
    points = score(result, example["must_include"])
    output = (result.pop("output", "") or "")[:40_000]
    conn.execute("INSERT INTO pipeline_example_results (batch_id, example_id, score, finished, minutes, detail, output) VALUES (?, ?, ?, ?, ?, ?, ?)",
                 (batch_id, example["id"], points["score"], int(bool(result.get("finished"))), result.get("minutes"),
                  json.dumps({**result, **points}, ensure_ascii=False), output))
    conn.commit()


# ---------------------------------------------------------------- 비교

def _verdict(now: int, before: int, changed: list[str]) -> str:
    """설정이 같은데 점수가 다르면 나아지거나 나빠진 것이 아니라 그만큼 흔들리는 것이다(2026-12-11 실측 — 같은 설정으로 0점과 92점)."""
    if not changed and abs(now - before) >= MARGIN:
        return "varies"
    return "better" if now - before >= MARGIN else "worse" if before - now >= MARGIN else "same"


def summary(conn: sqlite3.Connection, template_id: int) -> dict:
    """화면에 줄 것 — 예시마다 최근 점수와 앞선 점수, 무엇이 바뀌었는지, 지금 설정으로 다시 돌려야 하는지."""
    batches = {b["id"]: b for b in conn.execute("SELECT * FROM pipeline_example_batches WHERE template_id = ?", (template_id,))}
    now = fingerprint(conn, template_id)
    out = []
    for e in list_examples(conn, template_id):
        rows = conn.execute("SELECT id, batch_id, score, finished, minutes, detail, created_at FROM pipeline_example_results "
                            "WHERE example_id = ? ORDER BY id DESC LIMIT 5", (e["id"],)).fetchall()
        last, prev = (rows[0] if rows else None), (rows[1] if len(rows) > 1 else None)
        item = {k: e[k] for k in ("id", "title", "request", "must_include", "source")}
        if last is not None:
            d = json.loads(last["detail"] or "{}")
            item["last"] = {"result_id": last["id"], "score": last["score"], "minutes": last["minutes"], "at": last["created_at"],
                            "finished": bool(last["finished"]), "stopped_at": d.get("stopped_at"),
                            "why": next((x.get("why") for x in reversed(d.get("stages") or []) if x.get("why")), None) or d.get("error"), "reworks": d.get("reworks"),
                            "missing": d.get("missing") or [], "problems": d.get("problems") or []}
            if prev is not None:
                before, after = (json.loads(batches[r["batch_id"]]["fingerprint"] or "{}") for r in (prev, last))
                changed = _changed(before, after)
                item["previous"] = {"score": prev["score"], "at": prev["created_at"], "changed": changed,
                                    "verdict": _verdict(last["score"], prev["score"], changed)}
        out.append(item)
    latest = max(batches.values(), key=lambda b: b["id"], default=None)
    auto = conn.execute("SELECT examples_auto FROM pipeline_templates WHERE id = ?", (template_id,)).fetchone()
    return {
        "examples": out,
        "batch": {"status": _state(conn, latest), "error": latest["error"], "started_at": latest["started_at"],
                  "done": conn.execute("SELECT COUNT(*) FROM pipeline_example_results WHERE batch_id = ?", (latest["id"],)).fetchone()[0]}
        if latest is not None else None,
        "changed_since": _changed(json.loads(latest["fingerprint"] or "{}"), now) if latest is not None else [],
        "auto": bool(auto and auto[0]),
    }


def worse_count(conn: sqlite3.Connection, template_id: int) -> int:
    """최근 비교에서 나빠진 예시 수(책임자에게 알릴 때)."""
    return sum(1 for e in summary(conn, template_id)["examples"] if (e.get("previous") or {}).get("verdict") == "worse")


def set_auto(conn: sqlite3.Connection, actor_id: int, template_id: int, on: bool) -> None:
    conn.execute("UPDATE pipeline_templates SET examples_auto = ? WHERE id = ?", (int(on), template_id))
    audit.record(conn, actor_id, "pipeline_examples_auto_changed", "pipeline_template", template_id, after={"on": on})
    conn.commit()


def run_due(conn: sqlite3.Connection, now: datetime | None = None) -> int | None:
    """자동화 루프 — 밤(1~5시)에, "바뀌면 자동으로"를 켠 파이프라인 중 마지막 비교 뒤에 설정이 바뀐 것을 하나 돌린다. 업무가 도는
    중이면 다음 차례로 미룬다."""
    if (now or datetime.now()).hour not in NIGHT_HOURS:
        return None
    if _running(conn) is not None or conn.execute("SELECT 1 FROM pipeline_runs WHERE status = 'running' LIMIT 1").fetchone():
        return None
    admin = conn.execute("SELECT id FROM users WHERE role = 'admin' AND COALESCE(is_active, 1) = 1 ORDER BY id LIMIT 1").fetchone()
    for t in conn.execute("SELECT id, owner_id FROM pipeline_templates WHERE examples_auto = 1 AND is_active = 1").fetchall():
        last = conn.execute("SELECT fingerprint FROM pipeline_example_batches WHERE template_id = ? ORDER BY id DESC LIMIT 1", (t["id"],)).fetchone()
        if last is not None and not _changed(json.loads(last[0] or "{}"), fingerprint(conn, t["id"])):
            continue
        actor = t["owner_id"] or (admin["id"] if admin else None)
        if actor is None:
            continue
        try:
            return start(conn, actor, t["id"])
        except ValueError:
            continue
    return None
