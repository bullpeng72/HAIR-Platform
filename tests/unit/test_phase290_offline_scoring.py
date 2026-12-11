"""인터넷이 막힌 서버에서도 품질 점수가 나온다(2026-12-11) — 토큰 표를 못 받으면 Gate A~G가 모두 "측정 안 됨"이 됐다."""

from __future__ import annotations

import sys
import threading
from unittest.mock import patch

import pytest

from hair_platform import agent_evaluation, token_budget, tokenizer


@pytest.fixture
def no_table(monkeypatch):
    """토큰 표를 못 받는 서버."""
    tokenizer.encoding.cache_clear()
    token_budget._encoding.cache_clear()
    calls = []

    class Broken:
        @staticmethod
        def get_encoding(name):
            calls.append(name)
            raise OSError("인터넷 막힘")

        encoding_for_model = get_encoding

    monkeypatch.setitem(sys.modules, "tiktoken", Broken)
    yield calls
    tokenizer.encoding.cache_clear()
    token_budget._encoding.cache_clear()


def test_scores_come_out_without_the_internet(no_table):
    for _ in range(2):
        gates = agent_evaluation.run_and_score("보고서", lambda: "분기 매출은 100억 원이다. 왜냐하면 수요가 늘었기 때문이다.",
                                               request="분기 매출을 알려줘")["gate_scores"]
        assert gates["A"]["score"] is not None and gates["G"]["score"] is not None
    assert no_table == ["cl100k_base"]  # 채점할 때마다 다시 받으려 하지 않는다
    assert token_budget._encoding().encode("가나") == ["가", "나"]


def test_a_dead_network_does_not_hold_up_scoring(no_table, monkeypatch):
    stuck = threading.Event()

    class Slow:
        @staticmethod
        def get_encoding(name):
            stuck.wait(30)

    monkeypatch.setitem(sys.modules, "tiktoken", Slow)
    monkeypatch.setattr(tokenizer, "_WAIT_SECONDS", 0.05)
    assert tokenizer.encoding() is None and tokenizer.count("한글 세 글자") > 0
    stuck.set()


def test_counts_are_exact_when_the_table_is_there(monkeypatch):
    class Enc:
        def encode(self, text, disallowed_special="all"):
            if disallowed_special == "all" and "<|" in text:
                raise ValueError("특수 토큰")
            return text.split()

    with patch.object(tokenizer, "encoding", return_value=Enc()):
        assert tokenizer.count("하나 둘 셋") == 3
        assert tokenizer.count("글 속의 <|endoftext|> 표시") == 4  # 평가 도구는 이 말이 있으면 채점을 버렸다
        assert tokenizer.count("") == 0
    from agent_evaluator.helpers import taskresult_helpers

    assert taskresult_helpers.estimate_tokens is tokenizer.count


def test_the_table_is_kept_where_it_lasts(monkeypatch, tmp_path):
    for k in ("TIKTOKEN_CACHE_DIR", "DATA_GYM_CACHE_DIR"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr(tokenizer.Path, "home", staticmethod(lambda: tmp_path))
    tokenizer._use_lasting_cache()
    import os

    assert os.environ["TIKTOKEN_CACHE_DIR"] == str(tmp_path / ".cache" / "hair-platform" / "tiktoken")
    monkeypatch.setenv("TIKTOKEN_CACHE_DIR", "/정한/곳")
    tokenizer._use_lasting_cache()
    assert os.environ["TIKTOKEN_CACHE_DIR"] == "/정한/곳"  # 정해 둔 곳은 그대로
    monkeypatch.delenv("TIKTOKEN_CACHE_DIR")
    with patch.object(tokenizer.Path, "mkdir", side_effect=OSError("읽기 전용")):
        tokenizer._use_lasting_cache()
    assert "TIKTOKEN_CACHE_DIR" not in os.environ
