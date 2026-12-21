"""결과물을 Word(.docx)로 내보내기.

사용자 요청(2026-11-23, "P1 진행해줘" — P1-7 결과물 형식의 제약). 지금까지 결과물은 원본 형식(텍스트·
마크다운·HTML·코드) 그대로만 내려받을 수 있었다 — 보고서·제안서를 결재 문서나 메일 첨부로 쓰려면
사람이 다시 Word로 옮겨야 했다. 마크다운의 제목·목록·표·코드 블록·굵게를 Word 서식으로 옮긴다.
HTML 결과물은 화면에 보이는 글자만 뽑아(문단 단위) 옮긴다 — 발표자료 덱 같은 디자인은 Word로 옮길
수 없다(그런 결과물은 원본 HTML 다운로드를 쓴다).

`python-docx`·`openpyxl`·`python-pptx`는 기본 의존성이다(2026-12-02) — 빠진 설치면 다시 설치하라고 안내한다."""

from __future__ import annotations

import io
import re

INSTALL_HINT = 'Word 내보내기에는 python-docx가 필요합니다(기본 의존성) — pip install hair-platform으로 다시 설치하세요'

_TABLE_SEP_RE = re.compile(r"^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$")
_HEADING_RE = re.compile(r"^(#{1,6})\s+(.*)$")
_BULLET_RE = re.compile(r"^\s*[-*+]\s+(.*)$")
_NUMBERED_RE = re.compile(r"^\s*\d+[.)]\s+(.*)$")
_BOLD_RE = re.compile(r"(\*\*[^*]+\*\*)")


def available() -> bool:
    try:
        import docx  # noqa: F401
    except ImportError:
        return False
    return True


def _add_inline(paragraph, text: str) -> None:
    """`**굵게**`만 서식으로 옮기고, 인라인 코드 표시(`)는 떼어 낸다."""
    for part in _BOLD_RE.split(text.replace("`", "")):
        if not part:
            continue
        if part.startswith("**") and part.endswith("**"):
            paragraph.add_run(part[2:-2]).bold = True
        else:
            paragraph.add_run(part)


def _row_cells(line: str) -> list[str]:
    return [c.strip() for c in line.strip().strip("|").split("|")]


def _html_to_lines(html: str) -> list[str]:
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(["script", "style"]):
        tag.decompose()
    lines: list[str] = []
    for el in soup.find_all(["h1", "h2", "h3", "h4", "p", "li", "td", "th"]):
        text = " ".join(el.get_text(" ").split())
        if not text:
            continue
        if el.name in ("h1", "h2", "h3", "h4"):
            lines.append("#" * int(el.name[1]) + " " + text)
        elif el.name == "li":
            lines.append("- " + text)
        else:
            lines.append(text)
    return lines or [" ".join(soup.get_text(" ").split())]


def to_docx(content: str, content_type: str = "markdown", title: str | None = None) -> bytes:
    from docx import Document
    from docx.shared import Pt

    doc = Document()
    if title:
        doc.core_properties.title = title
    if content_type == "code":
        para = doc.add_paragraph()
        run = para.add_run(content)
        run.font.name = "Consolas"
        run.font.size = Pt(9)
        buf = io.BytesIO()
        doc.save(buf)
        return buf.getvalue()
    lines = _html_to_lines(content) if content_type == "html" else (content or "").splitlines()
    i = 0
    while i < len(lines):
        line = lines[i]
        if line.strip().startswith("```"):
            lang = line.strip()[3:].strip().lower()
            block: list[str] = []
            i += 1
            while i < len(lines) and not lines[i].strip().startswith("```"):
                block.append(lines[i])
                i += 1
            i += 1
            if lang in ("chart", "mermaid"):
                # 차트·다이어그램은 Word로 그릴 수 없다 — 원본 JSON 대신 자리 안내만 남긴다.
                found = re.search(r'"title"\s*:\s*"([^"]*)"', "\n".join(block))
                name = f" 「{found.group(1)}」" if found and found.group(1) else ""
                kind = "차트" if lang == "chart" else "다이어그램"
                doc.add_paragraph().add_run(f"({kind}{name} — HAIR 화면에서 확인)").italic = True
                continue
            run = doc.add_paragraph().add_run("\n".join(block))
            run.font.name = "Consolas"
            run.font.size = Pt(9)
            continue
        if "|" in line and i + 1 < len(lines) and _TABLE_SEP_RE.match(lines[i + 1]):
            header = _row_cells(line)
            rows: list[list[str]] = []
            i += 2
            while i < len(lines) and "|" in lines[i] and lines[i].strip():
                rows.append(_row_cells(lines[i]))
                i += 1
            table = doc.add_table(rows=1 + len(rows), cols=len(header))
            table.style = "Table Grid"
            for r, cells in enumerate([header, *rows]):
                for c in range(len(header)):
                    cell = table.cell(r, c)
                    cell.text = ""
                    _add_inline(cell.paragraphs[0], cells[c] if c < len(cells) else "")
                    if r == 0:
                        for run in cell.paragraphs[0].runs:
                            run.bold = True
            continue
        heading = _HEADING_RE.match(line)
        bullet = _BULLET_RE.match(line)
        numbered = _NUMBERED_RE.match(line)
        if heading:
            doc.add_heading(heading.group(2).replace("**", "").strip(), level=min(len(heading.group(1)), 4))
        elif bullet:
            _add_inline(doc.add_paragraph(style="List Bullet"), bullet.group(1))
        elif numbered:
            _add_inline(doc.add_paragraph(style="List Number"), numbered.group(1))
        elif line.strip().startswith(">"):
            _add_inline(doc.add_paragraph(style="Quote"), line.strip().lstrip("> "))
        elif line.strip() in ("---", "***"):
            pass
        elif line.strip():
            _add_inline(doc.add_paragraph(), line.strip())
        i += 1
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


# ---------- Excel·PowerPoint 내보내기(2026-11-24, P1-7 — "xlsx·pptx로 내보낼 수 없다") ----------
# 실적 보고·재무 분석처럼 표가 핵심인 결과물은 엑셀로, 발표자료는 파워포인트로 바로 받는다. 둘 다
# openpyxl·python-pptx(기본 의존성)를 쓴다.

XLSX_INSTALL_HINT = 'Excel 내보내기에는 openpyxl이 필요합니다(기본 의존성) — pip install hair-platform으로 다시 설치하세요'
PPTX_INSTALL_HINT = 'PowerPoint 내보내기에는 python-pptx가 필요합니다(기본 의존성) — pip install hair-platform으로 다시 설치하세요'


def xlsx_available() -> bool:
    try:
        import openpyxl  # noqa: F401
    except ImportError:
        return False
    return True


def pptx_available() -> bool:
    try:
        import pptx  # noqa: F401
    except ImportError:
        return False
    return True


def _blocks(lines: list[str]) -> list[dict]:
    """마크다운 줄 → 블록(heading/table/bullet/para/code). 내보내기 형식별로 다시 쓴다."""
    out: list[dict] = []
    i = 0
    while i < len(lines):
        line = lines[i]
        if line.strip().startswith("```"):
            lang = line.strip()[3:].strip().lower()
            block: list[str] = []
            i += 1
            while i < len(lines) and not lines[i].strip().startswith("```"):
                block.append(lines[i])
                i += 1
            i += 1
            out.append({"type": "code", "lang": lang, "text": "\n".join(block)})
            continue
        if "|" in line and i + 1 < len(lines) and _TABLE_SEP_RE.match(lines[i + 1]):
            header = _row_cells(line)
            rows: list[list[str]] = []
            i += 2
            while i < len(lines) and "|" in lines[i] and lines[i].strip():
                rows.append(_row_cells(lines[i]))
                i += 1
            out.append({"type": "table", "header": header, "rows": rows})
            continue
        heading = _HEADING_RE.match(line)
        bullet = _BULLET_RE.match(line) or _NUMBERED_RE.match(line)
        if heading:
            out.append({"type": "heading", "level": len(heading.group(1)), "text": _plain(heading.group(2))})
        elif bullet:
            out.append({"type": "bullet", "text": _plain(bullet.group(1))})
        elif line.strip() and line.strip() not in ("---", "***"):
            out.append({"type": "para", "text": _plain(line.strip().lstrip("> "))})
        i += 1
    return out


def _plain(text: str) -> str:
    return text.replace("**", "").replace("`", "").strip()


_NUMBER_RE = re.compile(r"^[+\-−]?\d{1,3}(?:,\d{3})*(?:\.\d+)?$|^[+\-−]?\d+(?:\.\d+)?$")
_PERCENT_RE = re.compile(r"^([+\-−]?\d+(?:\.\d+)?)\s*%$")


def _cell_value(text: str):
    """표 칸 글 → 숫자면 숫자(엑셀에서 바로 계산되게), 퍼센트는 비율 + 표시 형식, 나머지는 글 그대로."""
    t = _plain(text)
    if _NUMBER_RE.match(t):
        return float(t.replace(",", "").replace("−", "-")), None
    m = _PERCENT_RE.match(t)
    if m:
        return float(m.group(1).replace("−", "-")) / 100, "0.0#%"
    return t, None


def to_xlsx(content: str, content_type: str = "markdown", title: str | None = None) -> bytes:
    """표마다 시트 하나(시트 이름은 바로 위 제목). 표가 없으면 '내용' 시트에 줄 단위로."""
    from openpyxl import Workbook
    from openpyxl.styles import Font
    from openpyxl.utils import get_column_letter

    lines = _html_to_lines(content) if content_type == "html" else (content or "").splitlines()
    blocks = _blocks(lines)
    wb = Workbook()
    default_sheet = wb.active  # 새 통합 문서의 빈 기본 시트(타입상 None일 수 있어 확인 후 지움)
    if default_sheet is not None:
        wb.remove(default_sheet)
    used: set[str] = set()

    def sheet_name(base: str) -> str:
        name = re.sub(r"[\[\]:*?/\\]", " ", base).strip()[:28] or "표"
        candidate, n = name, 2
        while candidate in used:
            candidate, n = f"{name[:25]} {n}", n + 1
        used.add(candidate)
        return candidate

    last_heading = None
    for b in blocks:
        if b["type"] == "heading":
            last_heading = b["text"]
        elif b["type"] == "table":
            ws = wb.create_sheet(sheet_name(last_heading or f"표 {len(used) + 1}"))
            ws.append(b["header"])
            for cell in ws[1]:
                cell.font = Font(bold=True)
            for row in b["rows"]:
                values = [_cell_value(row[c] if c < len(row) else "") for c in range(len(b["header"]))]
                ws.append([v for v, _fmt in values])
                for c, (_v, fmt) in enumerate(values, start=1):
                    if fmt:
                        ws.cell(row=ws.max_row, column=c).number_format = fmt
            for c, head in enumerate(b["header"], start=1):
                width = max([len(str(head))] + [len(str(r[c - 1])) if c - 1 < len(r) else 0 for r in b["rows"]])
                ws.column_dimensions[get_column_letter(c)].width = min(60, max(10, width * 1.6))
            ws.freeze_panes = "A2"
    if not wb.worksheets:
        ws = wb.create_sheet("내용")
        for b in blocks:
            text = b.get("text", "")
            if b["type"] == "heading":
                ws.append([text])
                ws.cell(row=ws.max_row, column=1).font = Font(bold=True)
            elif text:
                ws.append([("• " if b["type"] == "bullet" else "") + text])
        ws.column_dimensions["A"].width = 100
    if title:
        wb.properties.title = title
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _parse_chart_spec(raw: str) -> dict | None:
    """`.hair-chart`의 `data-chart` JSON → {type, labels, series, title, unit}. 간단 형식(`series`)과 전체
    Chart.js 설정(`data.datasets`) 둘 다 받는다(`_CHART_RUNTIME`가 브라우저에서 받는 두 형식과 같음)."""
    import json

    try:
        spec = json.loads(raw)
    except (TypeError, ValueError):
        return None
    if not isinstance(spec, dict):
        return None

    def num(v):
        try:
            return float(v)
        except (TypeError, ValueError):
            return 0.0

    if isinstance(spec.get("data"), dict):  # 풀 Chart.js 설정
        data = spec["data"]
        labels = [str(x) for x in (data.get("labels") or [])]
        series = {}
        for ds in data.get("datasets") or []:
            if not isinstance(ds, dict):
                continue
            name = str(ds.get("label") or f"계열{len(series) + 1}")
            series[name] = [num(v) for v in (ds.get("data") or [])]
        title_opt = (((spec.get("options") or {}).get("plugins") or {}).get("title") or {})
        title = title_opt.get("text") if isinstance(title_opt, dict) else None
        unit = None
    else:  # 간단 형식 — {type, labels, series, unit, title}
        labels = [str(x) for x in (spec.get("labels") or [])]
        raw_series = spec.get("series") if isinstance(spec.get("series"), dict) else {}
        series = {str(k): [num(v) for v in (vs or [])] for k, vs in raw_series.items()}
        title = spec.get("title")
        unit = spec.get("unit")
    if not labels or not series:
        return None
    return {"type": str(spec.get("type") or "bar"), "labels": labels, "series": series, "title": title, "unit": unit}


def _deck_slides_from_html(html: str) -> list[dict] | None:
    """HAIR 발표자료 덱(`<section>` 슬라이드) → 슬라이드 목록. 덱이 아니면 None.

    2026-12-08(테마 적용) — 장마다 표면(밝음·어두움)·표지 여부·머리말(eyebrow)·출처·표를 따로 담는다. 예전엔 제목과 글만
    모아 어두운 표지가 밝게, 표는 칸마다 한 줄 글로 나왔다.

    2026-12-21("PPT 내보내기가 덱 구성 요소를 놓침" 개선) — 그때까지는 `<p>`/`<li>` 본문·표만 옮겨서, 지표
    카드(`.metric`)·큰 숫자(`.big`)·막대 비교(`.bars`)·차트(`.hair-chart`)·절차(`.steps`)·요청(`.ask`)·
    인용(`blockquote`)은 본문처럼 평범한 글머리 기호로 뭉개지거나(앞의 셋·`.ask`) 아예 통째로 빠졌다
    (`.bars`는 값이 `<span>`에 있어 `<p>`/`<li>` 스캔에 안 걸림, `.hair-chart`는 `<canvas>`라 정적 HTML에 없음).
    스킬이 적극 권장하는 구성 요소들이라, 잘 만든 덱일수록 PPT로 받으면 더 많이 빠지는 역설이 있었다 —
    이제 각 부품을 따로 뽑아 `_deck_to_pptx()`가 전용 레이아웃으로 그린다."""
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(html, "html.parser")
    sections = soup.find_all("section")
    if len(sections) < 2:
        return None
    slides = []
    for sec in sections:
        for tag in sec(["script", "style"]):
            tag.decompose()
        classes = set(sec.get("class") or [])
        head = sec.find(["h1", "h2", "h3"])
        title = " ".join(head.get_text(" ").split()) if head else ""

        def text_of(el) -> str:
            return " ".join(el.get_text(" ").split()) if el else ""

        eyebrow_el = sec.find(class_="eyebrow")
        src_el = sec.find(class_="src")
        skip = {id(x) for x in (eyebrow_el, src_el) if x is not None}

        table = None
        table_el = sec.find("table")
        if table_el is not None:
            trs = table_el.find_all("tr")
            rows = [[text_of(c) for c in tr.find_all(["th", "td"])] for tr in trs]
            hl_body_index = next(
                (i - 1 for i, tr in enumerate(trs) if "hl" in (tr.get("class") or []) and i > 0), None,
            )
            keep = [i for i, r in enumerate(rows) if any(r)]
            rows = [rows[i] for i in keep]
            if rows:
                # hl_body_index는 "머리글 포함 전체 행" 기준이라 빈 행이 섞여 있으면 본문 행 번호가 밀릴 수
                # 있다 — keep 목록에서 그 행의 새 위치를 찾아 본문(머리글 제외) 기준으로 다시 맞춘다.
                hl = None
                if hl_body_index is not None and (hl_body_index + 1) in keep:
                    hl = keep.index(hl_body_index + 1) - 1
                table = {"header": rows[0], "rows": rows[1:], "hl": hl}

        metrics = []
        for m_el in sec.select(".metric"):
            mc = set(m_el.get("class") or [])
            metrics.append({
                "label": text_of(m_el.find(class_="mlabel")),
                "val": text_of(m_el.find(class_="mval")),
                "note": text_of(m_el.find(class_="mnote")),
                "key": "key" in mc, "gap": "gap" in mc,
            })
            skip.update(id(x) for x in m_el.find_all(["p", "li"]))

        bigs = []
        for b_el in sec.select(".big"):
            bigs.append({"num": text_of(b_el.find(class_="num")), "label": text_of(b_el.find(class_="label"))})
            skip.update(id(x) for x in b_el.find_all(["p", "li"]))

        bars = []
        for bar_el in sec.select(".bars .bar"):
            bc = set(bar_el.get("class") or [])
            pct = 0.0
            m = re.search(r"--v\s*:\s*([\d.]+)", bar_el.get("style", "") or "")
            if m:
                try:
                    pct = float(m.group(1))
                except ValueError:
                    pct = 0.0
            bars.append({
                "label": text_of(bar_el.find(class_="bl")), "value_text": text_of(bar_el.find(class_="bv")),
                "pct": pct, "key": "key" in bc,
            })
            skip.update(id(x) for x in bar_el.find_all(["p", "li", "span"]))

        charts = [spec for c_el in sec.select(".hair-chart[data-chart]")
                  if (spec := _parse_chart_spec(c_el.get("data-chart") or ""))]

        steps = []
        for st_el in sec.select(".steps .step"):
            steps.append({
                "n": text_of(st_el.find(class_="n")), "title": text_of(st_el.find("h3")),
                "text": text_of(st_el.find("p")), "now": "now" in (st_el.get("class") or []),
            })
            skip.update(id(x) for x in st_el.find_all(["h3", "p", "li"]))

        ask = None
        ask_el = sec.find(class_="ask")
        if ask_el is not None:
            items = [t for t in (text_of(li) for li in ask_el.find_all("li")) if t]
            ask = {"title": text_of(ask_el.find("h3")), "items": items}
            skip.update(id(x) for x in ask_el.find_all(["h3", "p", "li"]))

        quotes = []
        for q_el in sec.find_all("blockquote"):
            who_el = q_el.find(class_="who")
            lines = [text_of(p) for p in q_el.find_all("p") if p is not who_el]
            quotes.append({"text": " ".join(line for line in lines if line), "who": text_of(who_el)})
            skip.update(id(x) for x in q_el.find_all(["p", "li"]))

        body = []
        for el in sec.find_all(["li", "p"]):
            if id(el) in skip or el.find_parent("table") is not None:
                continue
            text = text_of(el)
            if text and text != title:
                body.append(text)
        slides.append({
            "title": title, "body": body[:12], "table": table,
            "eyebrow": text_of(eyebrow_el), "src": text_of(src_el),
            "cover": "cover" in classes,
            "surface": "black" if ("black" in classes or "cover" in classes) else ("dark" if "dark" in classes
                                                                                  else ("parch" if "parch" in classes else "light")),
            "page": sec.get("data-page"),
            "metrics": metrics, "big": bigs, "bars": bars, "charts": charts, "steps": steps, "ask": ask,
            "quotes": quotes,
        })
    return slides


def _set_font(run, name: str | None) -> None:
    """라틴·한글(동아시아) 글꼴을 함께 정한다 — python-pptx의 font.name은 라틴만 바꿔 한글은 기본 글꼴로 남는다.
    None이면 PowerPoint 기본 글꼴 그대로."""
    from pptx.oxml.ns import qn

    if not name:
        return
    run.font.name = name
    rpr = run._r.get_or_add_rPr()
    ea = rpr.find(qn("a:ea"))
    if ea is None:
        ea = rpr.makeelement(qn("a:ea"), {})
        rpr.append(ea)
    ea.set("typeface", name)
    from hair_platform.presentation_deck import PPTX_FONT_FAMILY

    if name in PPTX_FONT_FAMILY:  # 글꼴이 없는 컴퓨터가 같은 계열(고딕·명조)로 바꾸게
        for tag in ("a:latin", "a:ea"):
            el = rpr.find(qn(tag))
            if el is not None:
                el.set("pitchFamily", PPTX_FONT_FAMILY[name])
                el.set("charset", "-127")  # 한글(HANGEUL_CHARSET 129)


def _rgb(hex_color: str):
    from pptx.dml.color import RGBColor

    return RGBColor.from_string(hex_color)


def _pptx_metrics(slide, metrics, left, top, width, pal, accent, font):
    """`.metric` 지표 카드 — 2026-12-21 추가. 전엔 `<p>`로 뭉개져 "라벨/값/근거"가 그냥 글머리 기호 세 줄로
    보였다. 이제 카드로 나눈다(`.key`는 강조 테두리, `.gap`은 값을 흐린 색으로 — "측정 전" 표시)."""
    from pptx.enum.shapes import MSO_SHAPE
    from pptx.util import Inches, Pt

    n = len(metrics)
    if not n:
        return top
    gap = Inches(0.25)
    card_w = int((width - gap * (n - 1)) / n)
    card_h = Inches(1.9)
    for i, m in enumerate(metrics):
        box = slide.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, left + i * (card_w + gap), top, card_w, card_h)
        box.fill.solid()
        box.fill.fore_color.rgb = _rgb(pal["bg2"])
        box.line.color.rgb = _rgb(accent if m["key"] else pal["rule"])
        box.line.width = Pt(1.75 if m["key"] else 0.75)
        tf = box.text_frame
        tf.word_wrap = True
        tf.margin_left = tf.margin_right = Inches(0.15)
        tf.margin_top = Inches(0.12)
        r0 = tf.paragraphs[0].add_run()
        r0.text, r0.font.size, r0.font.color.rgb = m["label"] or "", Pt(11), _rgb(pal["muted"])
        _set_font(r0, font)
        r1 = tf.add_paragraph().add_run()
        r1.text, r1.font.size, r1.font.bold = m["val"] or "—", Pt(26), True
        r1.font.color.rgb = _rgb(pal["muted"] if m["gap"] else pal["ink"])
        _set_font(r1, font)
        if m["note"]:
            r2 = tf.add_paragraph().add_run()
            r2.text, r2.font.size, r2.font.color.rgb = m["note"], Pt(10), _rgb(pal["muted"])
            _set_font(r2, font)
    return top + card_h + Inches(0.3)


def _pptx_big(slide, bigs, left, top, width, pal, accent, font):
    """`.big` 큰 숫자 한 장 — 2026-12-21 추가(전엔 숫자·라벨이 평범한 글머리 기호 두 줄로 뭉개졌다)."""
    from pptx.util import Inches, Pt

    if not bigs:
        return top
    b = bigs[0]
    tf = slide.shapes.add_textbox(left, top, width, Inches(2.3)).text_frame
    tf.word_wrap = True
    r0 = tf.paragraphs[0].add_run()
    r0.text, r0.font.size, r0.font.bold, r0.font.color.rgb = b["num"] or "", Pt(72), True, _rgb(accent)
    _set_font(r0, font)
    if b["label"]:
        r1 = tf.add_paragraph().add_run()
        r1.text, r1.font.size, r1.font.color.rgb = b["label"], Pt(18), _rgb(pal["muted"])
        _set_font(r1, font)
    return top + Inches(2.3)


def _pptx_chart(slide, ctype, labels, series, left, top, width, height, accent, pal):
    """`.hair-chart`(Chart.js JSON)와 `.bars`(막대 비교) 둘 다 여기로 들어와 PowerPoint 고유 차트가 된다
    — 2026-12-21 추가. 전엔 `.hair-chart`는 `<canvas>`라 정적 HTML에 아예 없어 통째로 빠졌고, `.bars`는
    값이 `<span>`에 있어 `<p>`/`<li>` 스캔에 안 걸려 역시 통째로 빠졌다."""
    from pptx.chart.data import CategoryChartData
    from pptx.enum.chart import XL_CHART_TYPE, XL_LEGEND_POSITION

    chart_type = {
        "line": XL_CHART_TYPE.LINE_MARKERS, "pie": XL_CHART_TYPE.PIE, "doughnut": XL_CHART_TYPE.DOUGHNUT,
        "hbar": XL_CHART_TYPE.BAR_CLUSTERED,  # "hbar"는 `.bars`가 넘기는 내부 전용 표시(가로 막대)
    }.get(ctype, XL_CHART_TYPE.COLUMN_CLUSTERED)
    data = CategoryChartData()
    data.categories = labels
    for name, values in series.items():
        data.add_series(name, values)
    chart = slide.shapes.add_chart(chart_type, left, top, width, height, data).chart
    is_round = chart_type in (XL_CHART_TYPE.PIE, XL_CHART_TYPE.DOUGHNUT)
    chart.has_legend = is_round or len(series) > 1
    if chart.has_legend:
        chart.legend.position = XL_LEGEND_POSITION.BOTTOM
        chart.legend.include_in_layout = False
    palette = [accent, pal["muted"], "A1A1A6", "C7C7CC", "5B6B7A", "D9D9DE"]
    try:  # 색 지정은 꾸밈용 — python-pptx 차트 서식 API가 드문 케이스에서 막혀도 차트 자체는 살린다
        plot = chart.plots[0]
        if is_round:
            for i, pt in enumerate(plot.series[0].points):
                pt.format.fill.solid()
                pt.format.fill.fore_color.rgb = _rgb(palette[i % len(palette)])
        else:
            for i, ser in enumerate(plot.series):
                ser.format.fill.solid()
                ser.format.fill.fore_color.rgb = _rgb(palette[i % len(palette)])
                if chart_type == XL_CHART_TYPE.LINE_MARKERS:
                    ser.format.line.color.rgb = _rgb(palette[i % len(palette)])
    except Exception as exc:  # 색 지정은 꾸밈용 — 드문 python-pptx 서식 API 실패로 차트 전체를 깨뜨리지 않는다
        from hair_platform import diagnostics

        diagnostics.swallowed("exports._pptx_chart.color", exc)


def _pptx_steps(slide, steps, left, top, width, pal, accent, font):
    """`.steps` 절차·단계 — 2026-12-21 추가(전엔 번호·소제목·설명이 구분 없이 평범한 글머리 기호로 뭉개졌다).
    `.now`(현재 단계)는 강조 테두리로 표시한다."""
    from pptx.enum.shapes import MSO_SHAPE
    from pptx.util import Inches, Pt

    n = len(steps)
    if not n:
        return top
    gap = Inches(0.25)
    card_w = int((width - gap * (n - 1)) / n)
    card_h = Inches(2.3)
    for i, st in enumerate(steps):
        box = slide.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, left + i * (card_w + gap), top, card_w, card_h)
        box.fill.solid()
        box.fill.fore_color.rgb = _rgb(pal["bg2"])
        box.line.color.rgb = _rgb(accent if st["now"] else pal["rule"])
        box.line.width = Pt(1.75 if st["now"] else 0.75)
        tf = box.text_frame
        tf.word_wrap = True
        tf.margin_left = tf.margin_right = Inches(0.15)
        tf.margin_top = Inches(0.12)
        r0 = tf.paragraphs[0].add_run()
        r0.text, r0.font.size, r0.font.bold, r0.font.color.rgb = st["n"] or str(i + 1), Pt(16), True, _rgb(accent)
        _set_font(r0, font)
        if st["title"]:
            r1 = tf.add_paragraph().add_run()
            r1.text, r1.font.size, r1.font.bold, r1.font.color.rgb = st["title"], Pt(14), True, _rgb(pal["ink"])
            _set_font(r1, font)
        if st["text"]:
            r2 = tf.add_paragraph().add_run()
            r2.text, r2.font.size, r2.font.color.rgb = st["text"][:200], Pt(11), _rgb(pal["muted"])
            _set_font(r2, font)
    return top + card_h + Inches(0.3)


def _pptx_ask(slide, ask, left, top, width, pal, accent, font):
    """`.ask`(요청 사항) 강조 상자 — 2026-12-21 추가(전엔 제목·목록이 평범한 글머리 기호로 뭉개져 다른
    글과 구분이 안 됐다)."""
    from pptx.enum.shapes import MSO_SHAPE
    from pptx.util import Inches, Pt

    if not ask or not (ask["title"] or ask["items"]):
        return top
    height = Inches(0.9 + 0.4 * max(1, len(ask["items"])))
    box = slide.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, left, top, width, height)
    box.fill.solid()
    box.fill.fore_color.rgb = _rgb(pal["bg2"])
    box.line.color.rgb = _rgb(accent)
    box.line.width = Pt(1.75)
    tf = box.text_frame
    tf.word_wrap = True
    tf.margin_left = tf.margin_right = Inches(0.2)
    tf.margin_top = Inches(0.15)
    r0 = tf.paragraphs[0].add_run()
    r0.text, r0.font.size, r0.font.bold, r0.font.color.rgb = ask["title"] or "요청 사항", Pt(16), True, _rgb(accent)
    _set_font(r0, font)
    for item in ask["items"][:8]:
        r = tf.add_paragraph().add_run()
        r.text, r.font.size, r.font.color.rgb = "• " + item[:200], Pt(14), _rgb(pal["ink"])
        _set_font(r, font)
    return top + height + Inches(0.3)


def _pptx_quotes(slide, quotes, left, top, width, pal, font):
    """`blockquote` 인용 — 2026-12-21 추가(전엔 본문·"누구" 줄이 구분 없이 평범한 글머리 기호로 뭉개졌다)."""
    from pptx.util import Inches, Pt

    if not quotes:
        return top
    q = quotes[0]
    tf = slide.shapes.add_textbox(left, top, width, Inches(2.2)).text_frame
    tf.word_wrap = True
    r0 = tf.paragraphs[0].add_run()
    r0.text, r0.font.size, r0.font.italic, r0.font.color.rgb = "\u201c" + (q["text"] or "") + "\u201d", Pt(22), True, _rgb(pal["ink"])
    _set_font(r0, font)
    if q["who"]:
        # 스킬 예시(SKILL_OUTPUT_FORMAT)가 `.who` 안에 이미 "— 출처"로 대시를 포함해 두므로 여기서 또
        # 붙이지 않는다(붙이면 "— — 출처"처럼 두 번 나온다 — 실측으로 찾은 버그).
        r1 = tf.add_paragraph().add_run()
        r1.text, r1.font.size, r1.font.color.rgb = q["who"], Pt(13), _rgb(pal["muted"])
        _set_font(r1, font)
    return top + Inches(2.2)


def _deck_to_pptx(prs, slides: list[dict], theme: dict) -> None:
    """발표자료 덱을 테마대로 칠한다 — 장마다 밝은/어두운 바탕(그라디언트 표지 포함), 제목 색·글꼴, 머리말 강조색, 표, 꼬리말·쪽 번호.

    2026-12-21 — 지표·큰 숫자·막대 비교·차트·절차·요청·인용 전용 레이아웃을 추가했다(위 `_pptx_*` 함수들).
    한 장에 이 중 하나만 있는 게 스킬의 기본 설계(한 장 = 한 메시지 형태)라, 겹칠 때의 정밀한 높이 계산은
    본문/표가 원래 그랬듯 하지 않는다 — 실제로 거의 안 겹친다."""
    from pptx.enum.text import MSO_ANCHOR
    from pptx.util import Inches, Pt

    rgb = _rgb

    def write(frame, text: str, size: int, color: str, font: str, bold: bool = False) -> None:
        frame.word_wrap = True
        para = frame.paragraphs[0]
        run = para.add_run()
        run.text = text
        run.font.size = Pt(size)
        run.font.bold = bold
        run.font.color.rgb = rgb(color)
        _set_font(run, font)

    width = prs.slide_width
    for number, s in enumerate(slides, start=1):
        # "제목만" 레이아웃 — 제목을 제목 자리(placeholder)에 넣어야 PowerPoint 개요·슬라이드 제목·화면 읽기 프로그램이 안다
        slide = prs.slides.add_slide(prs.slide_layouts[5])
        dark = theme["all_dark"] or s["surface"] in ("dark", "black")
        if theme["theme"] == "minimal":
            dark = False  # 미니멀은 어두운 장도 흰 바탕(덱과 같음)
        pal = theme["dark"] if dark else theme["light"]
        if dark:
            bg = pal.get("bg_black", pal["bg"]) if s["surface"] == "black" else pal["bg"]
            grad = pal.get("grad_black") if s["surface"] == "black" else pal.get("grad")
        else:
            bg = pal["bg2"] if s["surface"] == "parch" else pal["bg"]
            grad = None
        fill = slide.background.fill
        if grad:
            fill.gradient()
            fill.gradient_angle = 135
            stops = fill.gradient_stops
            stops[0].color.rgb = rgb(grad[0])
            stops[1].color.rgb = rgb(grad[1])
        else:
            fill.solid()
            fill.fore_color.rgb = rgb(bg)
        accent = theme["dark_accent"] if dark and not theme["all_dark"] else theme["accent"]
        if theme["band"] and not dark:  # 기업 보고 — 위쪽 남색 띠
            band = slide.shapes.add_shape(1, 0, 0, width, Inches(0.16))
            band.fill.solid()
            band.fill.fore_color.rgb = rgb(theme["band"])
            band.line.fill.background()
        elif theme["theme"] == "minimal":
            line = slide.shapes.add_shape(1, 0, 0, width, Inches(0.06))
            line.fill.solid()
            line.fill.fore_color.rgb = rgb(accent)
            line.line.fill.background()

        top = Inches(2.6) if s["cover"] else Inches(0.75)
        if s["eyebrow"]:
            eb = slide.shapes.add_textbox(Inches(0.8), top, Inches(11.7), Inches(0.45)).text_frame
            write(eb, s["eyebrow"][:80], 14, accent, theme["font_body"], bold=True)
            top += Inches(0.45)
        title_box = slide.shapes.title
        if title_box is None:  # "제목만" 레이아웃이라 늘 있지만 타입상 None일 수 있다
            title_box = slide.shapes.add_textbox(0, 0, Inches(1), Inches(1))
        title_box.left, title_box.top = Inches(0.8), top
        title_box.width, title_box.height = Inches(11.7), Inches(1.4 if s["cover"] else 1.0)
        title_box.text_frame.clear()
        title_box.text_frame.vertical_anchor = MSO_ANCHOR.TOP
        title_box.text_frame.paragraphs[0].alignment = 1  # 왼쪽 맞춤(레이아웃 기본은 가운데)
        write(title_box.text_frame, (s["title"] or "")[:120], 40 if s["cover"] else 30, pal["head"], theme["font_head"], bold=True)
        top += Inches(1.5 if s["cover"] else 1.15)

        body = s["body"]
        if body:
            box = slide.shapes.add_textbox(Inches(0.8), top, Inches(11.7) if not s["table"] else Inches(5.2),
                                           Inches(4.6 if not s["cover"] else 1.2))
            tf = box.text_frame
            tf.word_wrap = True
            for n, text in enumerate(body[:12]):
                para = tf.paragraphs[0] if n == 0 else tf.add_paragraph()
                run = para.add_run()
                run.text = ("" if s["cover"] else "• ") + text[:300]
                run.font.size = Pt(16 if s["cover"] else (18 if len(body) <= 6 else 14))
                run.font.color.rgb = rgb(pal["muted"] if s["cover"] else pal["ink"])
                _set_font(run, theme["font_body"])
        if s["table"]:
            header, rows = s["table"]["header"], s["table"]["rows"][:12]
            hl = s["table"].get("hl")
            cols = max(len(header), *(len(r) for r in rows)) if rows else len(header)
            left = Inches(6.3) if body else Inches(0.8)
            shape = slide.shapes.add_table(1 + len(rows), cols, left, top, Inches(6.2) if body else Inches(11.7),
                                           Inches(0.42 * (1 + len(rows))))
            for r, cells in enumerate([header, *rows]):
                # 비교 표의 강조 행(`tr.hl`, 2026-12-21) — 전엔 짝수·홀수 줄무늬에 묻혀 어느 행이 핵심인지
                # 표시가 안 됐다. 강조 행은 테두리 색으로 칠하고 글자도 강조색으로 굵게 쓴다.
                is_hl = hl is not None and r - 1 == hl
                for c in range(cols):
                    cell = shape.table.cell(r, c)
                    cell.fill.solid()
                    cell.fill.fore_color.rgb = rgb(pal["head"] if r == 0 else (pal["rule"] if is_hl
                                                                               else (pal["bg2"] if r % 2 else pal["bg"])))
                    cell.text = ""
                    para = cell.text_frame.paragraphs[0]
                    run = para.add_run()
                    run.text = _plain(cells[c]) if c < len(cells) else ""
                    run.font.size = Pt(12)
                    run.font.bold = r == 0 or is_hl
                    run.font.color.rgb = rgb(pal["bg"] if r == 0 else (accent if is_hl else pal["ink"]))
                    _set_font(run, theme["font_body"])
        # 2026-12-21 추가 — 지표·큰 숫자·막대 비교·차트·절차·요청·인용. 스킬 설계상 한 장엔 이 중 보통 하나만
        # 있어 겹칠 걱정은 적지만, 혹시 여럿이면 순서대로 아래로 쌓는다.
        content_left, content_width = Inches(0.8), Inches(11.7)
        top = _pptx_metrics(slide, s.get("metrics") or [], content_left, top, content_width, pal, accent, theme["font_body"])
        top = _pptx_big(slide, s.get("big") or [], content_left, top, content_width, pal, accent, theme["font_body"])
        if s.get("bars"):
            bar_h = Inches(3.2)
            _pptx_chart(slide, "hbar", [b["label"] for b in s["bars"]], {"값": [b["pct"] for b in s["bars"]]},
                        content_left, top, content_width, bar_h, accent, pal)
            top += bar_h + Inches(0.3)
        charts = s.get("charts") or []
        chart_h = Inches(3.2) if len(charts) < 2 else Inches(1.9)  # 한 장에 차트 2개 이상이면 줄인다(_CHART_RUNTIME와 같은 원칙)
        for spec in charts:
            _pptx_chart(slide, spec["type"], spec["labels"], spec["series"], content_left, top, content_width, chart_h,
                        accent, pal)
            top += chart_h + Inches(0.25)
        top = _pptx_steps(slide, s.get("steps") or [], content_left, top, content_width, pal, accent, theme["font_body"])
        top = _pptx_ask(slide, s.get("ask"), content_left, top, content_width, pal, accent, theme["font_body"])
        top = _pptx_quotes(slide, s.get("quotes") or [], content_left, top, content_width, pal, theme["font_body"])
        if s["src"]:
            src = slide.shapes.add_textbox(Inches(0.8), Inches(6.55), Inches(11.7), Inches(0.35)).text_frame
            write(src, s["src"][:200], 10, pal["muted"], theme["font_body"])
        if not s["cover"] and (theme["footer"] or theme["page_numbers"]):  # 표지는 빼고(덱과 같음)
            if theme["footer"]:
                foot = slide.shapes.add_textbox(Inches(0.8), Inches(7.0), Inches(9), Inches(0.35)).text_frame
                write(foot, theme["footer"], 10, pal["muted"], theme["font_body"])
            if theme["page_numbers"]:
                num = slide.shapes.add_textbox(Inches(11.7), Inches(7.0), Inches(0.8), Inches(0.35)).text_frame
                write(num, str(s.get("page") or number), 10, pal["muted"], theme["font_body"])


def _slides_from_markdown(content: str) -> list[dict]:
    slides: list[dict] = []
    current: dict | None = None
    parent = ""  # 마지막 #·## 제목 — ### 소제목 슬라이드에 "상위 — 소제목"으로 붙인다
    for b in _blocks((content or "").splitlines()):
        if b["type"] == "heading" and b["level"] <= 3:
            empty_prev = current is not None and not current["body"] and current["table"] is None
            if b["level"] <= 2:
                parent = b["text"]
                title = b["text"]
            else:
                title = f"{parent} — {b['text']}" if parent else b["text"]
            if empty_prev and current is not None and b["level"] == 3:
                current["title"] = title  # 내용 없는 상위 제목 슬라이드는 소제목 슬라이드로 합친다
            else:
                current = {"title": title, "body": [], "table": None, "base": title}
                slides.append(current)
            continue
        if current is None:
            current = {"title": "", "body": [], "table": None, "base": ""}
            slides.append(current)
        if b["type"] == "table":
            if current["table"] is not None:  # 한 슬라이드에 표 하나 — 다음 표는 새 슬라이드
                base = current.get("base") or current["title"]
                current = {"title": base + " (계속)", "body": [], "table": None, "base": base}
                slides.append(current)
            current["table"] = b
        elif b["type"] == "heading" or b["type"] in ("bullet", "para"):
            current["body"].append(b["text"])
        elif b["type"] == "code" and b["lang"] in ("chart", "mermaid"):
            current["body"].append(("(차트" if b["lang"] == "chart" else "(다이어그램") + " — HAIR 화면에서 확인)")
    return [s for s in slides if s["title"] or s["body"] or s["table"]]


def to_pptx(content: str, content_type: str = "markdown", title: str | None = None) -> bytes:
    """제목(#·##)마다 슬라이드 하나 — 목록·문단은 본문, 표는 표로. HTML 덱은 `<section>`마다 한 장이고 덱의 테마를 따른다."""
    from pptx import Presentation
    from pptx.util import Inches, Pt

    from hair_platform import presentation_deck

    prs = Presentation()
    prs.slide_width, prs.slide_height = Inches(13.333), Inches(7.5)
    if title:
        prs.core_properties.title = title
    if content_type == "html" and presentation_deck.is_deck(content):
        deck_slides = _deck_slides_from_html(content)
        if deck_slides:
            _deck_to_pptx(prs, deck_slides, presentation_deck.pptx_theme(content))
            buf = io.BytesIO()
            prs.save(buf)
            return buf.getvalue()
    slides = None
    if content_type == "html":
        slides = _deck_slides_from_html(content)
        if slides is None:
            slides = _slides_from_markdown("\n".join(_html_to_lines(content)))
    else:
        slides = _slides_from_markdown(content)
    for s in slides or [{"title": title or "결과물", "body": [], "table": None}]:
        slide = prs.slides.add_slide(prs.slide_layouts[5])  # 제목만
        title_shape = slide.shapes.title  # "제목만" 레이아웃이라 늘 있지만 타입상 None일 수 있다
        if title_shape is not None:
            title_shape.text = s["title"][:120]
        top = Inches(1.5)
        if s["body"]:
            box = slide.shapes.add_textbox(Inches(0.6), top, Inches(12.1), Inches(2.6 if s["table"] else 5.5))
            tf = box.text_frame
            tf.word_wrap = True
            for n, text in enumerate(s["body"][:12]):
                para = tf.paragraphs[0] if n == 0 else tf.add_paragraph()
                para.text = "• " + text[:300]
                para.font.size = Pt(18 if len(s["body"]) <= 6 else 14)
            top = Inches(4.2) if s["table"] else top
        if s["table"]:
            header, rows = s["table"]["header"], s["table"]["rows"][:14]
            shape = slide.shapes.add_table(1 + len(rows), len(header), Inches(0.6), top, Inches(12.1),
                                           Inches(0.4 * (1 + len(rows))))  # 행당 0.4인치(Length 타입 유지)
            for r, cells in enumerate([header, *rows]):
                for c in range(len(header)):
                    cell = shape.table.cell(r, c)
                    cell.text = _plain(cells[c]) if c < len(cells) else ""
                    for para in cell.text_frame.paragraphs:
                        para.font.size = Pt(12)
    buf = io.BytesIO()
    prs.save(buf)
    return buf.getvalue()


# ---------------------------------------------------------------------- 코드 파일 zip(2026-11-28, 개발 신입 관점 Phase A-4)
# 여러 파일로 된 코드 결과물이 텍스트 파일 하나로만 받아졌다. 경로가 적힌 코드 블록만 그 경로대로 담는다 — 저장소 커밋
# (`repo_commit.extract_files`)과 같은 규칙. 경로 없는 블록은 추측하지 않고 안내 파일에 적는다.
ZIP_SKIPPED_NOTE = "_HAIR_건너뛴_블록.txt"


def zip_available() -> bool:
    return True


ZIP_INSTALL_HINT = ""


def to_zip(content: str, content_type: str = "markdown", title: str | None = None) -> bytes:
    import posixpath
    import zipfile

    from hair_platform import repo_commit

    files, skipped = repo_commit.extract_files(content or "")
    if not files:
        raise ValueError("no_files_with_paths: 코드 블록 첫 줄이나 바로 앞 줄에 파일 경로(예: # src/app.py)가 있어야 파일로 받을 수 있습니다")
    buf = io.BytesIO()
    used: set[str] = set()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for f in files:
            path = posixpath.normpath(f["path"].replace("\\", "/")).lstrip("/")
            if not path or path.startswith("..") or path in (".", ""):
                skipped.append(f"(허용되지 않는 경로) {f['path']}"[:80])
                continue
            name, n = path, 2
            while name in used:  # 같은 경로가 또 나오면 덮어쓰지 않고 이름을 바꾼다
                root, ext = posixpath.splitext(path)
                name, n = f"{root} ({n}){ext}", n + 1
            used.add(name)
            z.writestr(name, f["content"])
        if skipped:
            z.writestr(ZIP_SKIPPED_NOTE, "경로가 없어 파일로 담지 않은 코드 블록(첫 줄):\n\n" + "\n".join("- " + s for s in skipped) + "\n")
    return buf.getvalue()
