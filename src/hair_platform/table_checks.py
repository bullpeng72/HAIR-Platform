"""표 계산 점검(2026-12-10, 파이프라인 품질 2차) — 결과물의 표를 다시 계산해 합계·달성률·증감률이 맞는지 본다.

AI를 부르지 않는다. 표 안의 숫자만으로 확실히 틀린 것만 잡는다 — 빈 칸·글이 섞인 칸이 있거나 무엇을 더한 것인지 알 수 없으면
보지 않는다(놓치는 쪽을 택한다)."""

from __future__ import annotations

import re

from hair_platform import md_tables

_NUMBER_RE = re.compile(r"^(?:약|~|≈)?\s*(?P<sign>[-−+△▲▽▼]?)\s*(?:[₩$])?\s*(?P<num>\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)\s*"
                        r"(?P<mult>조|천억|백억|억|천만|백만|만|천)?\s*(?P<unit>%|원|달러|명|건|개|시간|일|개월|회|곳|대|MM|MD|M/M)?"
                        r"\s*(?:\(가정\)|〔가정〕|\[가정\])?$")
_MULT = {"조": 1e12, "천억": 1e11, "백억": 1e10, "억": 1e8, "천만": 1e7, "백만": 1e6, "만": 1e4, "천": 1e3}
_TOTAL_RE = re.compile(r"^(?:총\s*)?(?:합계|총계|총합)(?:\s*\(.*\))?$|^계$|^total$", re.IGNORECASE)
_SUBTOTAL_RE = re.compile(r"소계|중간\s*합계")
_NOT_SUMMED_RE = re.compile(r"단가|평균|율|률|비중|누적|연도|년도|기간|번호|순위|순번|점수|No\.?$|#|ID", re.IGNORECASE)
_EMPTY = {"", "-", "—", "–", "N/A", "n/a", "해당 없음"}
MAX_PROBLEMS = 3


def _number(cell: str) -> tuple[float, float, bool] | None:
    """(값, 반올림 여유, %인가). 숫자 칸이 아니면 None."""
    m = _NUMBER_RE.match(cell.strip())
    if not m:
        return None
    raw = m.group("num").replace(",", "")
    mult = _MULT.get(m.group("mult") or "", 1.0)
    decimals = len(raw.split(".")[1]) if "." in raw else 0
    value = float(raw) * mult * (-1 if m.group("sign") in ("-", "−", "△", "▽", "▼") else 1)
    return value, 0.5 * 10 ** -decimals * mult, m.group("unit") == "%"


def _totals(head: list[str], rows: list[list[str]]) -> list[str]:
    out = []
    total_at = [i for i, r in enumerate(rows) if any(_TOTAL_RE.match(c) for c in r[:2])]
    if len(total_at) != 1 or total_at[0] < 2:
        return out
    total, body = rows[total_at[0]], rows[:total_at[0]]
    for col in range(1, len(head)):
        target = _number(total[col])
        if target is None or target[2] or _NOT_SUMMED_RE.search(head[col]):
            continue
        plain, sub, ok = [], [], True
        for r in body:
            if r[col] in _EMPTY:
                continue
            n = _number(r[col])
            if n is None or n[2]:
                ok = False
                break
            (sub if _SUBTOTAL_RE.search(" ".join(r[:2])) else plain).append(n)
        if not ok or len(plain) < 2:
            continue
        slack = sum(n[1] for n in plain) + target[1] + abs(target[0]) * 0.001
        sums = [sum(n[0] for n in plain)] + ([sum(n[0] for n in sub)] if sub else [])
        if all(abs(s - target[0]) > slack for s in sums):
            out.append(f"표의 합계가 맞지 않습니다('{head[col]}' 열 — 적힌 합계 {total[col]}, 다시 더하면 {_show(sums[0], total[col])})")
    return out


def _show(value: float, like: str) -> str:
    m = _NUMBER_RE.match(like.strip())
    mult, unit = (m.group("mult") or "", m.group("unit") or "") if m else ("", "")
    v = value / _MULT.get(mult, 1.0)
    return f"{v:,.2f}".rstrip("0").rstrip(".") + mult + unit


def _find(head: list[str], pattern: str, exclude: str = "률|율|차이|증감|대비") -> int | None:
    hits = [i for i, h in enumerate(head) if re.search(pattern, h) and not re.search(exclude, h)]
    return hits[0] if len(hits) == 1 else None


def _rates(head: list[str], rows: list[list[str]]) -> list[str]:
    out = []
    rate = [i for i, h in enumerate(head) if re.search(r"달성[률율]|집행[률율]", h)]
    base, actual = _find(head, r"목표|예산|계획"), _find(head, r"실적|집행")
    change = [i for i, h in enumerate(head) if re.search(r"증감[률율]|증가[률율]|성장[률율]", h)]
    for r in rows:
        if len(rate) == 1 and base is not None and actual is not None:
            b, a, p = _number(r[base]), _number(r[actual]), _number(r[rate[0]])
            if b and a and p and p[2] and not b[2] and not a[2] and b[0] > 0 and abs(a[0] / b[0] * 100 - p[0]) > 1.0 + p[1]:
                out.append(f"표의 {head[rate[0]]}이 맞지 않습니다('{r[0]}' — 적힌 값 {r[rate[0]]}, 다시 계산하면 {a[0] / b[0] * 100:.1f}%)")
        if len(change) == 1 and change[0] >= 3:
            x, y, p = _number(r[change[0] - 2]), _number(r[change[0] - 1]), _number(r[change[0]])
            named = all(not re.search(r"증감|차이|비고", head[change[0] - k]) for k in (1, 2))
            if named and x and y and p and p[2] and not x[2] and not y[2] and x[0] > 0 and y[0] > 0:
                real = {abs((y[0] - x[0]) / x[0] * 100), abs((x[0] - y[0]) / y[0] * 100)}
                if all(abs(v - abs(p[0])) > 1.0 + p[1] for v in real):
                    out.append(f"표의 {head[change[0]]}이 맞지 않습니다('{r[0]}' — 적힌 값 {r[change[0]]}, "
                               f"다시 계산하면 {(y[0] - x[0]) / x[0] * 100:.1f}%)")
    return out


def problems(text: str | None) -> list[str]:
    """다시 계산해 보니 틀린 표(없으면 빈 목록)."""
    out: list[str] = []
    for head, rows in md_tables.parse(text):
        out += _totals(head, rows) + _rates(head, rows)
    return out[:MAX_PROBLEMS]
