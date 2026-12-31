"""공식 사이트 찾기와 사이트·글에서 테마 읽기 테스트. 네트워크와 AI 는 가짜를 쓴다."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import api_clients  # noqa: E402
import sites  # noqa: E402
import timetable  # noqa: E402
from ai import client, read_site  # noqa: E402

PAGES = {
    "https://secret.example/": "<title>비밀의화원 - 방탈출</title><a href='/reserve'>예약</a>",
    "https://secret.example/reserve": "<title>비밀의화원 예약</title>유령의 집 60분 10:30 오후 1시 30분",
    "https://list.example/": "<title>방탈출 모아보기</title>인기 매장 순위",
}


def web(url):
    if url not in PAGES:
        raise timetable.TimetableError("없음")
    return url, PAGES[url]


@pytest.mark.parametrize("name, places, word", [("비밀의화원 홍대점", [], "비밀의화원"), ("제로월드강남점", ["강남"], "제로월드"), ("지구별방탈출 대구점", [], "지구별"), ("키이스케이프 강남 1호점", ["강남"], "키이스케이프")])
def test_brand_drops_branch(name, places, word):
    assert sites.brand(name, places) == word


def test_finds_official_site_and_skips_blogs_and_lists():
    asked = []
    search = lambda q: asked.append(q) or ["https://blog.naver.com/a/1", "https://list.example/shop/3", "https://secret.example/about"]  # noqa: E731
    hit = sites.find({"name": "비밀의화원 홍대점", "area": "홍대"}, search, get=web)
    assert hit["url"] == "https://secret.example/reserve" and hit["sure"] and hit["sync"] is None
    assert asked[0] == "비밀의화원 홍대점 방탈출 공식 홈페이지 예약"
    assert sites.find({"name": "전혀다른곳 홍대점"}, search, get=web) is None


def test_eve_site_picks_the_branch(monkeypatch):
    info = {"kind": "eve", "name": "x", "base": "https://secret.example", "url": "https://secret.example/reserve", "branch": None, "branches": [{"id": "1", "name": "강남점"}, {"id": "2", "name": "홍대점"}]}
    monkeypatch.setattr(timetable, "inspect_url", lambda url, get=None: dict(info))
    hit = sites.find({"name": "비밀의화원 홍대점"}, lambda q: [], known={"비밀의화원": "https://secret.example"}, get=web)   # 아는 브랜드는 검색하지 않는다
    assert hit["sync"] == {"kind": "eve", "base": "https://secret.example", "branch": "2"} and hit["url"].endswith("?branch=2") and hit["sure"]
    hit = sites.find({"name": "비밀의화원"}, lambda q: ["https://secret.example/"], get=web)
    assert hit["sync"] is None and not hit["sure"]   # 어느 지점인지 모르면 미리 체크하지 않는다


def test_web_search_uses_kakao_key():
    seen = []

    class Session:
        def get(self, url, params=None, headers=None, timeout=None):
            seen.append((url, params["query"], headers["Authorization"]))
            return type("Res", (), {"status_code": 200, "json": lambda _s: {"documents": [{"url": "https://a.example"}]}})()

    assert api_clients.KakaoLocalClient("k", session=Session()).search_web("찾기") == ["https://a.example"]
    assert seen == [("https://dapi.kakao.com/v2/search/web", "찾기", "KakaoAK k")]


def test_naver_is_never_fetched(monkeypatch):
    monkeypatch.setattr(timetable, "_get", lambda url: pytest.fail("네이버에 접속했다"))
    monkeypatch.setattr(timetable, "check_url", lambda url: url)
    for url in ("https://m.place.naver.com/place/1", "https://booking.naver.com/booking/12", "https://naver.me/abc"):
        assert timetable.is_naver(url)
        with pytest.raises(timetable.TimetableError, match="캡처"):
            timetable.fetch_page(url)
    assert not timetable.is_naver("https://notnaver.example")


def test_site_text_is_read_and_checked_against_the_page(monkeypatch):
    def fake(prompt, system, schema, key, model=None, long=False):
        assert "유령의 집" in prompt and long
        item = {"name": "유령의 집", "duration_min": 60, "genre": None, "open_times": ["10:30", "23:00"], "closed_times": ["13:30"], "min_players": 2, "max_players": 99, "price_per_person": 25000}
        return {"themes": [item, {**item, "name": "지어낸 테마"}]}

    monkeypatch.setattr(client, "generate_json", fake)
    rows = read_site.read("https://secret.example/", "key", get=web)
    assert rows == [{"name": "유령의 집", "duration_min": 60, "genre": None, "min_players": 2, "max_players": None, "price": 25000, "times": ["10:30", "13:30"]}]
    with pytest.raises(client.AIError, match="캡처"):
        read_site.read_text("  ", "key")


@pytest.mark.parametrize("text, clock, ok", [("오후 1시 30분", "13:30", True), ("1:30", "13:30", True), ("11:30", "13:30", False), ("오후 1시 반", "13:30", True), ("12시", "12:00", True), ("12시 20분", "12:00", False)])
def test_time_must_be_written_in_the_text(text, clock, ok):
    assert read_site._said(clock, text) is ok
