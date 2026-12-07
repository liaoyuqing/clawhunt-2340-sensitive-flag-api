"""Unit tests for the fragment matcher used by the stale sentinel."""
from __future__ import annotations

from app.services.textmatch import context_of, find_fragment


def test_exact_substring_offsets():
    text = "报名电话 13800001111 谢谢"
    start, end = find_fragment("13800001111", text)
    assert text[start:end] == "13800001111"


def test_case_insensitive():
    assert find_fragment("acme brand", "联名款 ACME Brand") is not None


def test_fullwidth_and_ideographic_space():
    text = "联名款 ＡＣＭＥ　ＢＲＡＮＤ 系列"
    found = find_fragment("acme brand", text)
    assert found is not None
    start, end = found
    assert text[start:end] == "ＡＣＭＥ　ＢＲＡＮＤ"


def test_whitespace_runs_collapse():
    assert find_fragment("acme   brand", "ACME\n\tbrand") is not None


def test_missing_fragment_returns_none():
    assert find_fragment("13800001111", "备用号码 13800002222") is None


def test_empty_inputs_are_safe():
    assert find_fragment("", "abc") is None
    assert find_fragment("abc", "") is None
    assert find_fragment("   ", "abc") is None


def test_context_window():
    text = "A" * 40 + "TARGET" + "B" * 40
    start, end = find_fragment("TARGET", text)
    before, after = context_of(text, start, end, 5)
    assert before == "AAAAA" and after == "BBBBB"