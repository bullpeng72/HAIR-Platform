"""토큰 수 세기(2026-12-11) — 인터넷이 막혀 있어도 늘 답한다.

tiktoken은 처음 쓸 때 인코딩 표를 인터넷에서 받아 **임시 폴더**에 둔다. 사내 폐쇄망에서는 받지 못하고, macOS는 임시 폴더를 며칠마다
비운다. 평가 도구(Agent-Evaluator 1.5.0)는 이때 나는 오류를 막지 않아 채점 전체를 버렸다 — 품질 점수(Gate A~G)가 모두 "측정
안 됨"이 됐다.

- 표를 오래 남는 곳(`~/.cache/hair-platform/tiktoken`)에 둔다.
- 받지 못하면 글자 수로 어림한다. 응답이 없는 망에서 채점마다 기다리지 않게 처음 한 번만, 정한 시간까지만 시도한다.
- 평가 도구의 토큰 세기를 이 모듈의 것으로 바꾼다(`install`) — 표가 있으면 값이 같다."""

from __future__ import annotations

import functools
import os
import re
import threading
from pathlib import Path
from typing import Any

from hair_platform import diagnostics

_WAIT_SECONDS = 15.0
_KOREAN_RE = re.compile(r"[가-힣]")
_ENGLISH_RE = re.compile(r"[a-zA-Z]")


def _use_lasting_cache() -> None:
    if os.environ.get("TIKTOKEN_CACHE_DIR") or os.environ.get("DATA_GYM_CACHE_DIR"):
        return
    folder = Path.home() / ".cache" / "hair-platform" / "tiktoken"
    try:
        folder.mkdir(parents=True, exist_ok=True)
    except OSError as exc:  # 쓸 수 없는 홈 폴더 — 지금까지처럼 임시 폴더에
        diagnostics.swallowed("tokenizer._use_lasting_cache", exc)
        return
    if os.access(folder, os.W_OK):
        os.environ["TIKTOKEN_CACHE_DIR"] = str(folder)


@functools.lru_cache(maxsize=1)
def encoding() -> Any | None:
    """cl100k_base 인코딩. 받지 못했으면 None(다시 시도하지 않는다 — 서버를 다시 켜면 다시 해 본다)."""
    _use_lasting_cache()
    out: list[Any] = []

    def load() -> None:
        try:
            import tiktoken

            out.append(tiktoken.get_encoding("cl100k_base"))
        except Exception as exc:  # noqa: BLE001 — 네트워크·파일 문제로 채점이나 서버가 막히지 않게
            diagnostics.swallowed("tokenizer.encoding", exc)

    worker = threading.Thread(target=load, name="hair-tokenizer", daemon=True)
    worker.start()
    worker.join(_WAIT_SECONDS)
    return out[0] if out else None


def estimate(text: str) -> int:
    """어림한 토큰 수 — 한글 1.5자, 영문 4자, 그 밖 3자에 하나(평가 도구가 tiktoken 없이 쓰는 값과 같다)."""
    if not text:
        return 0
    korean, english = len(_KOREAN_RE.findall(text)), len(_ENGLISH_RE.findall(text))
    return max(1, int(korean / 1.5 + english / 4 + (len(text) - korean - english) / 3))


def count(text: str, model: str = "") -> int:
    """토큰 수 — 표가 있으면 정확히, 없으면 어림해서. `model`은 평가 도구와 부르는 꼴을 맞추려고만 받는다."""
    if not text:
        return 0
    enc = encoding()
    if enc is None:
        return estimate(text)
    return len(enc.encode(text, disallowed_special=()))  # 글에 "<|endoftext|>" 같은 말이 있어도 오류를 내지 않는다


def install() -> None:
    """평가 도구가 이 모듈로 토큰을 세게 한다."""
    try:
        from agent_evaluator.helpers import taskresult_helpers

        taskresult_helpers.estimate_tokens = count
    except (ImportError, AttributeError) as exc:  # 평가 도구의 구조가 바뀌었다 — 원래 것을 쓴다
        diagnostics.swallowed("tokenizer.install", exc)
