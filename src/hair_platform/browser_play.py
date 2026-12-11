"""게임·인터랙티브 화면을 실제로 조작해 보는 점검(2026-12-10, 파이프라인 #21 — 벽돌깨기).

지금까지 화면 점검은 "열 때·버튼을 누를 때 스크립트 오류가 나나"까지였다. 그래서 시작 버튼이 아무 일도 하지 않는 게임도, 패들이
0.18픽셀이라 보이지 않는 게임도, 공을 한 번 놓치면 영영 멈추는 게임도 만점이었다. 이 점검은 **확실한 고장 세 가지만** 본다:

1. 시작 버튼을 눌러도 화면이 그대로다.
2. 시작한 뒤 왼쪽으로 조작하든 오른쪽으로 조작하든 아무것도 안 하든 화면이 똑같다(조작이 듣지 않거나 대상이 보이지 않음).
3. 잘 움직이다가 멈춘 뒤 무슨 조작을 해도 다시 움직이지 않고, 끝났다는 표시나 다시 시작 버튼도 없다.

같은 조건을 되풀이해 비교하려고 브라우저 시계를 멈춰 놓고 직접 돌리고(`page.clock`) 난수를 고정한다 — 15초 분량의 게임도
몇 초면 본다. 판단할 수 없으면(WebGL·움직이지 않는 화면 등) 아무 말도 하지 않는다: 멀쩡한 결과물을 불통과시키지 않게.

`browser_check`의 별도 프로세스(`_RUNNER`)가 이 파일의 글을 그대로 앞에 붙여 실행한다 — 표준 라이브러리와 넘겨받은 Playwright
객체만 쓴다(다른 플랫폼 모듈을 부르지 않는다)."""

from __future__ import annotations

import re
import time

_START_RE = re.compile(r"^\W*(?:게임\s*)?(?:시작(?:하기)?|스타트|플레이|start(?:\s*game)?|play(?:\s*now)?)\W*$", re.IGNORECASE)
_AGAIN_RE = re.compile(r"다시|재시작|계속|다음|시작|restart|retry|again|continue|next|start|play", re.IGNORECASE)
_ENDED_RE = re.compile(r"game\s*(?:over|clear)|you\s*(?:win|won|lose|lost)|게임\s*(?:오버|끝|종료)|클리어|승리|패배|다시|"
                       r"restart|press\s|눌러|누르|클릭", re.IGNORECASE)
_MIN_CELLS = 8          # 이만큼 넘게 달라야 "화면이 바뀌었다"(1픽셀도 안 되는 물체의 흔들림은 세지 않는다)
_PLAY_MS = 25_000       # 멈추는지 보는 게임 시간
_FREEZE_MS = 3_000      # 이만큼 그대로면 멈춤을 의심한다
_BUDGET_SECONDS = 35.0  # 실제로 쓰는 시간 상한

# 문서를 넣기 전 — 난수 고정, 캔버스에 쓴 글자 기록.
_PREPARE_JS = """() => {
  let s = 20261210;
  Math.random = () => { s = (s + 0x6D2B79F5) | 0; let t = Math.imul(s ^ (s >>> 15), 1 | s);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t; return ((t ^ (t >>> 14)) >>> 0) / 4294967296; };
  // `about:blank`에서는 저장소 접근이 오류라(게임 잘못이 아님) 흉내 낸다.
  try { window.localStorage.getItem("x"); } catch (e) {
    const box = {};
    const fake = { getItem: k => (k in box ? box[k] : null), setItem: (k, v) => { box[k] = String(v); }, removeItem: k => { delete box[k]; },
      clear: () => { for (const k in box) delete box[k]; }, key: i => Object.keys(box)[i] ?? null, get length() { return Object.keys(box).length; } };
    for (const n of ["localStorage", "sessionStorage"]) Object.defineProperty(window, n, { value: fake, configurable: true });
  }
  window.__hairText = "";
  for (const m of ["fillText", "strokeText"]) {
    const original = CanvasRenderingContext2D.prototype[m];
    CanvasRenderingContext2D.prototype[m] = function (t) {
      window.__hairText = (window.__hairText + " " + t).slice(-2000);
      return original.apply(this, arguments);
    };
  }
}"""

# 가장 큰 캔버스를 성기게 찍은 밝기 + 보이는 글자 + 보이는 버튼.
_LOOK_JS = """() => {
  const shown = e => { const r = e.getBoundingClientRect(); return r.width > 4 && r.height > 4 && getComputedStyle(e).visibility !== "hidden"; };
  const canvas = [...document.querySelectorAll("canvas")].filter(shown).sort((a, b) => b.width * b.height - a.width * a.height)[0];
  let cells = null, box = null;
  if (canvas) {
    const r = canvas.getBoundingClientRect();
    box = { x: r.x, y: r.y, w: r.width, h: r.height };
    try {
      const ctx = canvas.getContext("2d");
      if (ctx && canvas.width && canvas.height) {
        const d = ctx.getImageData(0, 0, canvas.width, canvas.height).data;
        const step = Math.max(1, Math.floor(Math.max(canvas.width, canvas.height) / 160));
        cells = [];
        for (let y = 0; y < canvas.height; y += step) for (let x = 0; x < canvas.width; x += step) {
          const i = (y * canvas.width + x) * 4;
          cells.push(Math.round((d[i] * 0.3 + d[i + 1] * 0.59 + d[i + 2] * 0.11) * d[i + 3] / 255));
        }
      }
    } catch (e) { cells = null; }
  }
  const text = window.__hairText || "";
  window.__hairText = "";
  const buttons = [...document.querySelectorAll("button, [role=button], input[type=button]")].filter(shown)
    .map(b => (b.innerText || b.value || "").trim());
  return { cells, box, drawn: text, text: (document.body && document.body.innerText || "").trim(), buttons };
}"""


def _differs(a: dict, b: dict) -> bool:
    if a["text"] != b["text"] or a["buttons"] != b["buttons"]:
        return True
    return _canvas_differs(a, b)


def _canvas_differs(a: dict, b: dict) -> bool:
    x, y = a["cells"], b["cells"]
    if x is None or y is None:
        return x is not y
    if len(x) != len(y):
        return True
    return sum(1 for p, q in zip(x, y, strict=True) if abs(p - q) > 24) >= _MIN_CELLS


class _Session:
    """문서 하나를 멈춘 시계로 연 화면."""

    def __init__(self, new_page, html: str):
        self.page = new_page()
        self.page.clock.install(time=1_000_000)
        self.page.clock.pause_at(1_000_100)
        self.page.evaluate(_PREPARE_JS)
        self.page.set_content(html, wait_until="load", timeout=10_000)
        self.run(300)

    def run(self, ms: int) -> None:
        self.page.clock.run_for(ms)

    def look(self) -> dict:
        return self.page.evaluate(_LOOK_JS)

    def close(self) -> None:
        self.page.close()

    def start_button(self):
        found = self.page.locator("button:visible, [role=button]:visible, input[type=button]:visible")
        for i in range(min(found.count(), 12)):
            b = found.nth(i)
            label = (b.inner_text(timeout=500) or b.get_attribute("value", timeout=500) or "").strip()
            if _START_RE.match(label) and b.is_enabled(timeout=500):
                return b, label
        return None, None

    def start(self) -> None:
        """시작 버튼이 있으면 누르고, 없으면 흔한 시작 방법(캔버스 누르기·Space·Enter)을 해 본다."""
        button = self.start_button()[0]
        if button is not None:
            button.click(timeout=1500, no_wait_after=True)
        else:
            self.poke()
        self.run(200)

    def poke(self) -> None:
        box = self.look()["box"]
        if box:
            self.page.mouse.click(box["x"] + box["w"] / 2, box["y"] + box["h"] / 2)
        for key in ("Space", "Enter"):
            self.page.keyboard.press(key)

    def steer(self, side: str | None, ms: int, fire: bool = False) -> None:
        """한쪽으로 조작하며 시간을 보낸다(None이면 손을 뗀 채)."""
        keys: tuple[str, ...] = ()
        if side is not None:
            box = self.look()["box"]
            ratio = 0.12 if side == "left" else 0.88
            if box:
                self.page.mouse.move(box["x"] + box["w"] * ratio, box["y"] + box["h"] * ratio)
            keys = ("ArrowLeft", "ArrowUp", "a", "w") if side == "left" else ("ArrowRight", "ArrowDown", "d", "s")
            for k in keys:
                self.page.keyboard.down(k)
            if fire:
                self.page.keyboard.press("Space")
        self.run(ms)
        for k in keys:
            self.page.keyboard.up(k)


def play(new_page, html: str) -> dict:
    """조작해 본다 → {"problems": [글], "checked": [본 항목]}. `new_page()`는 네트워크를 막은 새 화면을 준다."""
    deadline = time.monotonic() + _BUDGET_SECONDS
    checked: list[str] = []

    # 1) 시작 버튼
    s = _Session(new_page, html)
    button, label = s.start_button()
    if button is not None:
        before = s.look()
        button.click(timeout=1500, no_wait_after=True)
        s.run(1000)
        checked.append("start")
        if not _differs(before, s.look()):
            s.close()
            return {"checked": checked, "problems": [
                f"'{label}' 버튼을 눌러도 화면이 바뀌지 않습니다 — 버튼을 누르면 실제로 게임이 시작되도록 연결하세요"]}
    s.close()

    # 2) 조작이 화면에 드러나는가 — 같은 조건에서 손을 뗀 것·왼쪽·오른쪽을 견준다
    s = _Session(new_page, html)
    s.start()
    first = s.look()
    s.steer(None, 1500)
    idle = s.look()
    s.close()
    if first["cells"] is None or not _canvas_differs(first, idle):
        return {"checked": checked, "problems": []}  # 저절로 움직이는 화면이 아니면 더 판단하지 않는다
    ends = [idle]
    for side in ("left", "right"):
        s = _Session(new_page, html)
        s.start()
        s.steer(side, 1500, fire=side == "right")
        ends.append(s.look())
        s.close()
    checked.append("controls")
    if not any(_canvas_differs(idle, e) for e in ends[1:]) and not _canvas_differs(ends[1], ends[2]):
        return {"checked": checked, "problems": [
            "시작한 뒤 마우스·방향키·Space로 조작해도 화면이 똑같습니다 — 조작 대상(패들·캐릭터 등)이 눈에 보이는 크기와 "
            "위치(좌표·크기를 모두 픽셀로 통일)로 그려지고 입력을 따라 움직이는지 확인하세요"]}

    # 3) 놀다가 멈추지 않는가
    s = _Session(new_page, html)
    s.start()
    last, still, played = s.look(), 0, 0
    checked.append("freeze")
    problem = None
    while played < _PLAY_MS and time.monotonic() < deadline:
        s.steer("left" if (played // 1000) % 2 else "right", 500, fire=True)
        played += 500
        now = s.look()
        if _differs(last, now):
            last, still = now, 0
            continue
        still += 500
        if still < _FREEZE_MS:
            continue
        ended = any(_AGAIN_RE.search(b) for b in now["buttons"]) or _ENDED_RE.search(now["text"]) or _ENDED_RE.search(now["drawn"])
        if ended:
            break
        s.poke()
        s.page.keyboard.press("r")
        s.run(800)
        if _differs(now, s.look()):
            last, still = s.look(), 0
            continue
        problem = (f"시작하고 약 {max(1, (played - _FREEZE_MS) // 1000)}초 뒤 화면이 멈추고, 마우스·방향키·Space·Enter 어떤 조작에도 다시 "
                   "움직이지 않습니다 — 목숨을 잃은 뒤나 다음 판으로 넘어갈 때처럼 기다리는 상태에서도 입력을 받아 이어지게 하고, "
                   "끝났다면 끝났다는 표시와 다시 시작 버튼을 보이세요")
        break
    s.close()
    return {"checked": checked, "problems": [problem] if problem else []}
