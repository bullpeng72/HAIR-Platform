"""삼킨 오류를 보이게 한다(2026-12-02, SW 아키텍처·QC 점검 #6).

점검 결과: 넓은 `except Exception` 120곳 중 73곳이 오류를 아무 데도 남기지 않고 넘어갔다(그냥 지나가거나 기본값으로
대신함). 로깅 설정도 없어 몇 군데 남긴 경고도 거의 보이지 않았다. 실제로 이 세션에서 낱말 교정의 감사 기록이 외래 키
오류로 실패했는데 아무 흔적이 없었다. "기능이 며칠째 조용히 실패 중"을 알 길이 없었던 것이다.

- `swallowed(where, exc)` — 일부러 삼키는 오류를 기록한다. 같은 자리·같은 오류 종류는 **처음 한 번만** 경고(WARNING,
  전체 traceback)로 남기고 이후는 DEBUG로 낮춰, 자주 도는 경로가 로그를 덮지 않는다. 자리마다 횟수·마지막 오류·
  마지막 시각을 센다(이 프로세스 메모리 — 다시 켜면 0부터, `hair worker`는 자기 몫을 따로 센다).
- `summary()` — admin "시스템 상태" 화면의 "삼킨 오류" 항목(`system_status`).
- `ack(where)`(2026-12-21, 사용자 요청 — 한 번 보고 나면 서버 재시작 전까지 지울 길이 없었다) — "확인했다"고
  표시해 당장은 가라앉힌다. 횟수·마지막 오류는 그대로 남고(`reset()`처럼 지우지 않는다), 확인한 뒤 같은 자리에서
  또 나면 1시간을 기다리지 않고 바로 다시 경고한다.
- `configure_logging()` — `hair serve`·`hair worker`가 기동 때 한 번 부른다(표준 오류로, 시각·수준·모듈 이름 포함).
"""

from __future__ import annotations

import logging
import sys
import threading
import time

log = logging.getLogger("hair_platform")

_LOCK = threading.Lock()
_SITES: dict[str, dict] = {}
_WARNED: set[tuple[str, str]] = set()
MAX_SITES = 500  # 자리 수 상한 — 동적으로 만든 자리 이름이 끝없이 늘어도 메모리가 자라지 않게


def swallowed(where: str, exc: BaseException) -> None:
    """일부러 삼키는 오류를 남긴다 — 절대 예외를 내보내지 않는다(이 함수가 실패해 원래 동작을 바꾸면 안 된다)."""
    try:
        kind = type(exc).__name__
        message = str(exc)[:300]
        with _LOCK:
            site = _SITES.get(where)
            if site is None and len(_SITES) < MAX_SITES:
                site = _SITES[where] = {"count": 0, "first_at": time.time(), "acked_at": None}
            if site is not None:
                site.update(count=site["count"] + 1, last_error=f"{kind}: {message}", last_at=time.time())
            first = (where, kind) not in _WARNED
            if first:
                _WARNED.add((where, kind))
        if first:
            log.warning("삼킨 오류 %s — %s: %s", where, kind, message, exc_info=exc)
        else:
            log.debug("삼킨 오류 %s — %s: %s", where, kind, message)
    except Exception:  # noqa: BLE001, S110 — 기록 실패가 원래 동작을 바꾸면 안 된다
        pass


def snapshot() -> list[dict]:
    """자리별 기록(횟수 많은 순)."""
    with _LOCK:
        items = [{"where": w, **s} for w, s in _SITES.items()]
    return sorted(items, key=lambda x: (-x["count"], x["where"]))


def reset() -> None:
    with _LOCK:
        _SITES.clear()
        _WARNED.clear()


def ack(where: str | None = None) -> None:
    """확인했다고 표시한다(2026-12-21) — `where`가 None이면 지금까지 알려진 자리 전부. 횟수·마지막 오류는 그대로
    두고 "지금까지는 봤다"는 시각만 남긴다. 그 뒤 같은 자리에서 또 나면 `summary()`가 1시간을 기다리지 않고 바로
    다시 경고한다(없는 `where`는 조용히 무시)."""
    with _LOCK:
        targets = list(_SITES.values()) if where is None else ([_SITES[where]] if where in _SITES else [])
        now = time.time()
        for site in targets:
            site["acked_at"] = now


def summary(limit: int = 5) -> dict:
    """시스템 상태 화면용 — 지난 1시간에 새로 삼킨 오류가 있고, 확인(`ack`)한 뒤로도 또 났으면 확인(warn)."""
    items = snapshot()
    now = time.time()
    recent = [x for x in items if now - x["last_at"] < 3600 and (x.get("acked_at") is None or x["last_at"] > x["acked_at"])]
    return {"total": sum(x["count"] for x in items), "sites": len(items), "recent_sites": len(recent),
            "top": items[:limit]}


_CONFIGURED = False


def configure_logging(level: int = logging.INFO) -> None:
    """`hair_platform` 로거를 표준 오류로 내보낸다(한 번만, `create_app()`이 부른다). 루트 로거에 이미 처리기가 있으면
    (pytest의 로그 수집, 운영자가 따로 설정한 로깅) 그쪽으로 흘려보내고 처리기를 더하지 않는다 — 같은 줄이 두 번
    찍히지 않게. uvicorn 등 다른 라이브러리 로거는 건드리지 않는다."""
    global _CONFIGURED
    if _CONFIGURED:
        return
    _CONFIGURED = True
    if log.level == logging.NOTSET:
        log.setLevel(level)
    if logging.getLogger().handlers or log.handlers:
        return
    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    log.addHandler(handler)
