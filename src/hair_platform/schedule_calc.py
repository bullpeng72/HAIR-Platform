"""자동 실행 일정 계산(2026-12-02, 계층 정리 #4 2단계 — 서로 부르던 두 모듈의 순환 제거).

예전엔 `automation`에 있어, 담당자 확인(`automation_owner`)이 다음 실행 시각을 구하려고 `automation`을 거꾸로 불렀다.
표준 라이브러리만 쓰는 기반 모듈로 옮겨 두 모듈이 순환 없이 쓴다. `automation`은 예전 이름을 그대로 내보낸다."""

from __future__ import annotations

import datetime as dt


def parse_hhmm(value: str) -> tuple[int, int]:
    try:
        hh, mm = (int(x) for x in value.strip().split(":"))
    except (ValueError, AttributeError):
        raise ValueError("invalid_time") from None
    if not (0 <= hh <= 23 and 0 <= mm <= 59):
        raise ValueError("invalid_time")
    return hh, mm


def next_run_after(now: dt.datetime, interval: str, time_hhmm: str, weekday: int | None) -> dt.datetime:
    """`now` 이후(같은 시각 제외) 첫 실행 시각 — 현지 시각 기준."""
    hh, mm = parse_hhmm(time_hhmm)
    candidate = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
    for _ in range(8):
        if candidate > now:
            wd = candidate.weekday()
            if interval == "daily" or (interval == "weekdays" and wd < 5) or (
                interval == "weekly" and wd == weekday
            ):
                return candidate
        candidate += dt.timedelta(days=1)
        candidate = candidate.replace(hour=hh, minute=mm)
    raise ValueError("no_next_run")  # 도달하지 않는다(8일 안에 반드시 한 번 맞는다)
