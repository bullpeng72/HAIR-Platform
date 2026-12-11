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


# ---- 차이·증감(2026-12-11) — "100억 → 120억"을 "+2억 원", "120억 vs 목표 130억"을 "8억 원 부족"이라 쓴 글이 검토까지 통과했다

_AMOUNT = r"(\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)\s*(조|천억|백억|억|천만|백만|만)"
_DELTA_RE = re.compile(r"^(?:약\s*)?[-−+△▲▽▼]\s*" + _AMOUNT + r"\s*원?")
_DELTA_HEAD_RE = re.compile(r"대비|증감|차이|증가|감소")
_JOIN_RE = r"(?=[^.\n|]{0,15}(?:vs|→|대비|에서|목표|전기|전분기|전년))[^.\n|\d]{0,15}?(?:\d분기)?[^.\n|\d]{0,8}?"
_GAP_RE = r"(?:\s|[,()·:—–-]|원|대비|보다|으로|에|약|이며|인데|총)*"
_PROSE_RE = re.compile(_AMOUNT + r"\s*원?" + _JOIN_RE + _AMOUNT + r"\s*원?" + _GAP_RE + _AMOUNT
                       + r"\s*원?\s*(?:\([^)\n]*\)\s*)?(?:이|가|을|를)?\s*(부족|미달|초과|증가|감소|모자|늘|줄)")


def _amount(num: str, mult: str) -> tuple[float, float]:
    decimals = len(num.split(".")[1]) if "." in num else 0
    return float(num.replace(",", "")) * _MULT[mult], 0.5 * 10 ** -decimals * _MULT[mult]


def _differs(pairs: list[tuple[tuple[float, float], tuple[float, float]]], told: tuple[float, float]) -> bool:
    return all(abs(abs(a[0] - b[0]) - told[0]) > a[1] + b[1] + told[1] for a, b in pairs)


def _deltas(head: list[str], rows: list[list[str]]) -> list[str]:
    """'전기 대비 +2억 원' 칸 — 같은 줄의 어느 두 금액을 빼도 그 값이 아닐 때만."""
    out = []
    for col, title in enumerate(head):
        if not _DELTA_HEAD_RE.search(title):
            continue
        for r in rows:
            m = _DELTA_RE.match(r[col])
            if not m:
                continue
            others = [re.match(r"^(?:약\s*)?" + _AMOUNT + r"\s*원?(?:\s*\(.*\))?$", c) for i, c in enumerate(r) if i != col]
            amounts = [_amount(x.group(1), x.group(2)) for x in others if x]
            if len(amounts) < 2:
                continue
            pairs = [(a, b) for i, a in enumerate(amounts) for b in amounts[i + 1:]]
            if _differs(pairs, _amount(m.group(1), m.group(2))):
                out.append(f"표의 '{title}' 값이 맞지 않습니다('{r[0]}' — 적힌 값 {r[col][:20]}, 같은 줄의 금액을 빼도 이 값이 나오지 않습니다)")
    return out


def _prose(text: str) -> list[str]:
    """"120억 vs 목표 130억 — 8억 원 부족" — 두 금액 바로 뒤에 적은 차이."""
    out = []
    for line in md_tables._FENCE_RE.sub("", text).splitlines():
        for m in _PROSE_RE.finditer(re.sub(r"[*`]+", "", line)):
            a, b, told = (_amount(m.group(i), m.group(i + 1)) for i in (1, 3, 5))
            if _differs([(a, b)], told):
                out.append(f"계산이 맞지 않습니다(\"{m.group(0)[:60]}\" — 두 금액의 차이는 {_show(abs(a[0] - b[0]), m.group(5) + m.group(6))}원)")
    return out


def problems(text: str | None) -> list[str]:
    """다시 계산해 보니 틀린 곳(없으면 빈 목록)."""
    out: list[str] = []
    for head, rows in md_tables.parse(text):
        out += _totals(head, rows) + _rates(head, rows) + _deltas(head, rows)
    return (out + _prose(text or ""))[:MAX_PROBLEMS]
