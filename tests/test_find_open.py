"""예약 오픈 시간 찾기. AI 는 가짜를 쓰고, 원문에 없는 답은 버리는지 본다."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import api_clients  # noqa: E402
from ai import client, find_open  # noqa: E402

STORE = {"name": "비밀의화원 홍대점", "region": "서울", "area": "홍대"}
DOCS = [{"text": "비밀의화원 위치 안내", "url": "https://a.example"}, {"text": "비밀의화원 예약은 방문일 7일 전 자정에 열립니다. 취소는 1일 전까지", "url": "https://b.example"}]
GOOD = {"days_before": 7, "time": "00:00", "source": 1, "quote": "방문일 7일 전 자정에 열립니다"}


def ask(monkeypatch, raw, docs=DOCS):
    monkeypatch.setattr(client, "generate_json", lambda *a, **k: raw)
    return find_open.find(STORE, docs, "key")


def test_found_rule_keeps_its_source(monkeypatch):
    assert ask(monkeypatch, GOOD) == {"days_before": 7, "time": "00:00", "url": "https://b.example"}


@pytest.mark.parametrize("wrong", [
    {"days_before": None, "time": None, "source": None, "quote": None}, {"days_before": 14}, {"time": "21:00"}, {"source": 9},
    {"quote": "방문일 14일 전 자정에 열립니다"}, {"quote": "취소는 1일 전까지"}, {"days_before": True}, {"time": "24:00"},
])
def test_answers_not_in_the_text_are_dropped(monkeypatch, wrong):
    assert ask(monkeypatch, {**GOOD, **wrong}) is None


def test_ai_is_not_asked_without_a_clue(monkeypatch):
    monkeypatch.setattr(client, "generate_json", lambda *a, **k: pytest.fail("물어볼 필요가 없다"))
    assert find_open.find(STORE, DOCS[:1], "key") is None


@pytest.mark.parametrize("days, text, ok", [(7, "일주일 전", True), (7, "D-7 21시", True), (7, "17일 전", False), (14, "2주 전", True), (3, "7일 전", False)])
def test_days_must_be_written(days, text, ok):
    assert find_open._days_said(days, text) is ok


def test_other_shops_are_ignored_and_snippets_are_plain():
    assert find_open.about(STORE, [*DOCS, {"text": "다른매장 7일 전", "url": "x"}]) == DOCS

    class Session:
        def get(self, url, params=None, headers=None, timeout=None):
            return type("Res", (), {"status_code": 200, "json": lambda _s: {"documents": [{"title": "<b>비밀</b>", "contents": "7일 전 &amp; 자정", "url": "https://a.example"}]}})()

    assert api_clients.KakaoLocalClient("k", session=Session()).search_docs("x") == [{"text": "비밀 7일 전 & 자정", "url": "https://a.example"}]
