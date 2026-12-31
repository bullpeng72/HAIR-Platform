"""CAP-01-1·01-2(터미널 캡처)를 다시 찍을 때 쓰는 스크립트(2026-12-27).

완전히 격리된 임시 .env/DB로 `hair init`·`hair check`를 진짜 pty 위에서 실행해(비밀번호도
`getpass`로 실제로 주고받음) 100% 진짜 출력을 받은 뒤, macOS 터미널 창 모양 HTML로 감싸
Playwright로 스크린샷을 찍는다 — 색은 입히지 않는다(실제 CLI가 ANSI 색을 전혀 안 씀).
떠 있는 다른 서버의 .env/hair.db는 전혀 건드리지 않는다(이 스크립트만의 SCRATCH 폴더만 씀).

사용:
  python capture_cli_terminal.py            # ./_scratch 아래 새로 설치 → 두 PNG를 ../images/01/에 저장
  HAIR_BIN=/path/to/hair python capture_cli_terminal.py
"""
from __future__ import annotations

import html
import os
import pty
import select
import shutil
import subprocess
import time

from playwright.sync_api import sync_playwright

HERE = os.path.dirname(os.path.abspath(__file__))
SCRATCH = os.path.join(HERE, "_scratch_cli_capture")
ENV_PATH = os.path.join(SCRATCH, ".env")
DB_PATH = os.path.join(SCRATCH, "hair.db")
IMG_DIR = os.path.join(HERE, "..", "images", "01")
HAIR_BIN = os.environ.get("HAIR_BIN", shutil.which("hair") or "/opt/anaconda3/envs/HAIR/bin/hair")
ADMIN_USER = "admin"
ADMIN_PASSWORD = "DemoAdmin!2026"
DISPLAY_PREFIX = "/home/admin/.hair"  # 캡처에 보일 "보기 좋은" 경로(실제 파일 경로 대신 텍스트만 치환)


def run_pty(argv: list[str]) -> str:
    """argv를 pty 위에서 실행하며, 모든 프롬프트에 Enter를 보내고(안전한 기본값 유지),
    플랫폼 공통 기본 LLM만 Ollama로 지정하고, 계정 생성 질문엔 실제 값을 넣는다."""
    pid, fd = pty.fork()
    if pid == 0:
        os.chdir(SCRATCH)
        os.execv(argv[0], argv)
        os._exit(1)  # pragma: no cover

    full_log: list[str] = []
    pending: list[str] = []
    last_data_time = time.time()
    start = time.time()
    done = False

    while not done:
        if time.time() - start > 90:
            full_log.append("\n[[시간 초과로 중단]]\n")
            break
        r, _, _ = select.select([fd], [], [], 0.2)
        if fd in r:
            try:
                chunk = os.read(fd, 4096)
            except OSError:
                chunk = b""
            if not chunk:
                break
            text = chunk.decode("utf-8", errors="replace")
            full_log.append(text)
            pending.append(text)
            last_data_time = time.time()
            continue
        if time.time() - last_data_time < 0.4:
            continue
        if not pending:
            if os.waitpid(pid, os.WNOHANG) != (0, 0):
                break
            continue

        tail = "".join(pending)[-400:]
        pending = []
        if "비밀번호 확인" in tail:
            os.write(fd, (ADMIN_PASSWORD + "\n").encode())
        elif "비밀번호:" in tail and "확인" not in tail:
            os.write(fd, (ADMIN_PASSWORD + "\n").encode())
        elif "계정 이름" in tail:
            os.write(fd, (ADMIN_USER + "\n").encode())
        elif "플랫폼 공통 기본 LLM" in tail and "설정을 하시겠습니까" in tail:
            os.write(fd, b"y\n")  # Ollama만으로 구성된 "정상" hair check 결과를 보여주려고 이 묶음만 연다
        elif "provider(anthropic/openai/ollama" in tail:
            os.write(fd, b"ollama\n")
        elif "기본 모델명" in tail:
            os.write(fd, b"llama3.1\n")
        else:
            os.write(fd, b"\n")
        last_data_time = time.time()
        if "hair serve   (서버 실행)" in "".join(full_log):
            time.sleep(0.5)
            r2, _, _ = select.select([fd], [], [], 0.3)
            if fd not in r2:
                break

    try:
        os.waitpid(pid, 0)
    except ChildProcessError:
        pass
    return "".join(full_log).replace(SCRATCH, DISPLAY_PREFIX)


TEMPLATE = """<!DOCTYPE html>
<html><head><meta charset="utf-8"><style>
  body {{ margin: 0; padding: 40px; background: #ffffff; }}
  .win {{ width: 980px; border-radius: 10px; overflow: hidden; box-shadow: 0 12px 28px rgba(0,0,0,.25);
          font-family: "SF Mono","Menlo","Consolas",monospace; }}
  .bar {{ background: #3a3a3c; height: 34px; display: flex; align-items: center; padding: 0 14px; }}
  .dot {{ width: 12px; height: 12px; border-radius: 50%; margin-right: 8px; }}
  .r {{ background: #ff5f56; }} .y {{ background: #ffbd2e; }} .g {{ background: #27c93f; }}
  .title {{ color: #d0d0d0; font-size: 12px; margin-left: 10px; flex: 1; text-align: center; margin-right: 70px; }}
  .body {{ background: #1e1e1e; color: #d6d6d6; font-size: 13.5px; line-height: 1.5; padding: 18px 22px;
           white-space: pre-wrap; word-break: break-word; }}
  .cmd {{ color: #7ee787; }}
</style></head>
<body><div class="win">
  <div class="bar"><span class="dot r"></span><span class="dot y"></span><span class="dot g"></span>
    <span class="title">{title}</span></div>
  <div class="body">{body}</div>
</div></body></html>"""


def render(title: str, command: str, transcript: str, out_name: str) -> None:
    body = '<span class="cmd">$ ' + html.escape(command) + "</span>\n" + html.escape(transcript.rstrip("\n"))
    doc = TEMPLATE.format(title=html.escape(title), body=body)
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": 1060, "height": 100})
        page.set_content(doc)
        page.locator(".win").screenshot(path=os.path.join(IMG_DIR, out_name))
        browser.close()
    print("saved", out_name)


def main() -> None:
    os.makedirs(SCRATCH, exist_ok=True)
    os.makedirs(IMG_DIR, exist_ok=True)

    init_text = run_pty([HAIR_BIN, "init", "--path", ENV_PATH, "--db-path", DB_PATH])
    render("admin@daontech — hair init", "hair init", init_text, "CAP-01-1_hair_init.png")

    check_raw = subprocess.run(
        [HAIR_BIN, "check", "--path", ENV_PATH, "--db-path", DB_PATH],
        capture_output=True, text=True, check=False,
    ).stdout
    check_text = check_raw.replace(SCRATCH, DISPLAY_PREFIX)
    lines = check_text.rstrip("\n").split("\n")
    try:
        adv_idx = lines.index("[고급 옵션(기본값 권장)]")
        result_idx = next(i for i, l in enumerate(lines) if l.startswith("[점검 결과]"))
        lines = lines[:adv_idx] + ["", "[고급 옵션(기본값 권장)]", "  · (22개 전부 기본값 그대로 — 지면상 생략)", ""] + lines[result_idx:]
    except (ValueError, StopIteration):
        pass  # 포맷이 바뀌었으면 자르지 말고 전체를 그대로 찍는다
    render("admin@daontech — hair check", "hair check", "\n".join(lines), "CAP-01-2_hair_check.png")

    shutil.rmtree(SCRATCH, ignore_errors=True)


if __name__ == "__main__":
    main()
