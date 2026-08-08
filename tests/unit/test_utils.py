"""
Unit tests for agents/utils.py helpers.
"""
from __future__ import annotations

import pytest
from agents.utils import clean_and_parse_json, clean_json_string, to_bool


def test_clean_json_string_simple():
    raw = '{"key": "value"}'
    assert clean_json_string(raw) == '{"key": "value"}'


def test_clean_json_string_markdown():
    raw = '```json\n{"key": "value"}\n```'
    assert clean_json_string(raw) == '{"key": "value"}'


def test_clean_json_string_markdown_no_lang():
    raw = '```\n{"key": "value"}\n```'
    assert clean_json_string(raw) == '{"key": "value"}'


def test_clean_and_parse_json_robust():
    raw = 'Some leading text...\n```json\n{"status": "ok", "value": 42}\n```\nSome trailing text...'
    parsed = clean_and_parse_json(raw)
    assert parsed["status"] == "ok"
    assert parsed["value"] == 42


def test_clean_and_parse_json_invalid():
    with pytest.raises(Exception):
        clean_and_parse_json("invalid json here")


def test_to_bool():
    assert to_bool(True) is True
    assert to_bool(False) is False
    assert to_bool("true") is True
    assert to_bool("True") is True
    assert to_bool("yes") is True
    assert to_bool("1") is True
    assert to_bool(1) is True
    assert to_bool(0) is False
    assert to_bool("false") is False
