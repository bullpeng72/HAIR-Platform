"""실제 브라우저로 작은 게임들을 조작해 본다(2026-12-10, `browser_play`) — 고장 난 것은 잡고, 멀쩡한 것은 건드리지 않는다."""

from __future__ import annotations

import pytest

from hair_platform import browser_check

pytestmark = pytest.mark.e2e

# 공이 튀고 막대를 움직이는 작은 게임 — 자리표시자를 바꿔 고장을 낸다.
GAME = """<!DOCTYPE html><html><body><button id="go">시작</button><canvas id="c" width="300" height="300"></canvas><script>
const c = document.getElementById("c"), g = c.getContext("2d");
let on = false, waiting = false, x = 150, y = 100, vx = 2, vy = 3, pad = 120;
c.addEventListener("mousemove", e => { if (!waiting) pad = e.offsetX - PAD / 2; });
addEventListener("keydown", e => { if (e.code === "Space" && waiting) { RELAUNCH } });
const PAD = PADWIDTH;
function loop() {
  if (on && !waiting) {
    x += vx; y += vy;
    if (x < 5 || x > 295) vx = -vx;
    if (y < 5) vy = 3;
    if (y > 280 && vy > 0) { if (x > pad && x < pad + PAD) vy = -3; else if (y > 300) { LOSE } }
  }
  g.fillStyle = "#000"; g.fillRect(0, 0, 300, 300);
  g.fillStyle = "#fff"; g.fillRect(pad, 285, PAD, 10); g.fillRect(x - 5, y - 5, 10, 10);
  OVERLAY
  requestAnimationFrame(loop);
}
document.getElementById("go").onclick = () => { START };
loop();
</script></body></html>"""
OK = {"PADWIDTH": "60", "RELAUNCH": "waiting = false; y = 100; vy = 3;", "LOSE": "waiting = true;", "OVERLAY": "",
      "START": "on = true; document.getElementById('go').style.display = 'none';"}


def _check(**change) -> dict:
    html = GAME
    for key, value in {**OK, **change}.items():
        html = html.replace(key, value)
    result = browser_check.compute_browser_execution(html)
    if result["not_measured"]:
        pytest.skip(result["reason"])
    return result


def test_a_working_game_passes():
    r = _check()
    assert r["passed"] is True and r["played"] == ["start", "controls", "freeze"], r


@pytest.mark.parametrize("change, problem", [
    ({"START": ""}, "'시작' 버튼을 눌러도 화면이 바뀌지 않습니다"),
    ({"PADWIDTH": "0.05"}, "조작해도 화면이 똑같습니다"),
    ({"RELAUNCH": ""}, "화면이 멈추고"),
])
def test_broken_games_are_caught(change, problem):
    r = _check(**change)
    assert r["passed"] is False and problem in r["reason"], r


def test_a_finished_game_is_not_a_frozen_one():
    r = _check(RELAUNCH="", OVERLAY='if (waiting) g.fillText("GAME OVER", 100, 150);')
    assert r["passed"] is True, r


@pytest.mark.parametrize("html", [
    "<!DOCTYPE html><html><body><h1>보고서</h1><button>시작</button></body></html>",  # 게임이 아닌 문서
    "<!DOCTYPE html><html><body><canvas id=c></canvas><script>let t=0;const g=c.getContext('2d');function f(){g.fillRect(0,0,t,20);"
    "if(t++<60)requestAnimationFrame(f)}f();addEventListener('mousemove',()=>{});</script></body></html>",  # 잠깐 움직이는 차트
])
def test_things_that_are_not_games_are_left_alone(html):
    r = browser_check.compute_browser_execution(html)
    if r["not_measured"]:
        pytest.skip(r["reason"])
    assert r["passed"] is True and r["problems"] == [], r
