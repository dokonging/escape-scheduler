"""sites.py — 매장 이름으로 공식 사이트 찾기.

카카오(다음) 웹 검색으로 후보를 모으고, 후보 사이트의 첫 화면을 직접 열어 제목이 매장 이름인지 본다.
AI 를 쓰지 않으므로 AI 사용량이 들지 않는다. 블로그·지도·후기 모음 사이트는 후보에서 뺀다.
"""

from __future__ import annotations

import re
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable, Mapping, Sequence
from urllib.parse import urlsplit

from bs4 import BeautifulSoup

import timetable

NOT_OFFICIAL = (
    "naver.com", "naver.me", "daum.net", "kakao.com", "tistory.com", "brunch.co.kr", "velog.io", "medium.com", "blogspot.com", "wordpress.com", "google.com",
    "instagram.com", "facebook.com", "youtube.com", "youtu.be", "twitter.com", "x.com", "threads.net", "tiktok.com", "pinterest.com", "namu.wiki", "wikipedia.org",
    "dcinside.com", "fmkorea.com", "theqoo.net", "ppomppu.co.kr", "clien.net", "tripadvisor.com", "tripadvisor.co.kr", "mangoplate.com", "diningcode.com", "yanolja.com", "saramin.co.kr", "jobkorea.co.kr", "albamon.com", "alba.co.kr",
    "allthatescape.com", "zariyo.net", "zamfit.kr", "dreamboat.kr", "mooo.com", "apple.com", "interpark.com",   # 여러 매장을 모아 둔 사이트와 앱 장터
)
GENERIC = ("방탈출카페", "방탈출예약", "이스케이프", "이스케이프룸", "방탈출게임")   # 이름이 아니라 업종을 뜻하는 말
MAX_SITES = 8   # 매장 하나에 열어 볼 사이트 수


def host_in(url: str, hosts: Sequence[str]) -> bool:
    host = urlsplit(url).netloc.lower().split(":")[0]
    return any(host == h or host.endswith("." + h) for h in hosts)


def brand(name: str, places: Sequence[str] = ()) -> str:
    """지점 이름을 뺀 상호. '비밀의화원 홍대점' → '비밀의화원', '제로월드강남점' → '제로월드'"""
    words = [w for w in re.split(r"[\s()\[\]]+", name) if w and not (w.endswith("점") and len(name.split()) > 1)]
    text = timetable._norm("".join(words))
    text = re.sub(r"(방탈출카페|방탈출)$", "", text) or text
    for place in sorted({timetable._norm(p) for p in places if p}, key=len, reverse=True):
        text = re.sub(rf"(?<=.){re.escape(place)}\d*(호)?점?$", "", text)
    return text if len(text) >= 2 else timetable._norm(name)


def brand_of(store: Mapping[str, Any]) -> str:
    return brand(str(store.get("name") or ""), [str(store.get("region") or ""), *str(store.get("area") or "").split()])


def pick_branch(name: str, branches: Sequence[Mapping[str, str]]) -> str | None:
    """여러 지점 가운데 매장 이름에 들어 있는 지점."""
    if len(branches) == 1:
        return str(branches[0]["id"])
    plain = lambda v: timetable._norm(re.sub("[Ⅱ-Ⅳ]", lambda m: str("ⅠⅡⅢⅣ".index(m.group()) + 1), str(v)))  # noqa: E731
    flat, hits = plain(name), []
    for b in branches:   # 'DTH점(부평)'은 괄호 안팎을 따로도 본다
        keys = [re.sub(r"점$", "", plain(p)) for p in (b["name"], *re.split(r"[()]", b["name"]))]
        size = max((len(k) for k in keys if len(k) >= 2 and k in flat), default=0)
        if size:
            hits.append((size, str(b["id"])))
    best = sorted(hits, reverse=True)
    return best[0][1] if best and (len(best) == 1 or best[0][0] > best[1][0]) else None


def named(texts: Sequence[str], word: str, name: str) -> bool:
    """제목에 상호가 있는지. 제목 조각('도어이스케이프 | 홈')이 매장 이름의 앞부분이어도 맞다."""
    flat = timetable._norm(name)
    if any(word in timetable._norm(t) for t in texts):
        return True
    parts = {timetable._norm(p) for t in texts for p in re.split(r"[|:\-–—·,/>]+", t)}
    return any(len(p) >= 4 and p not in GENERIC and flat.startswith(p) for p in parts)


def look(url: str, word: str, name: str, get: Callable[[str], tuple[str, str]]) -> tuple[str, bool] | None:
    """사이트의 첫 화면이 이 매장의 것인지 본다. (제목, 확실한지), 아니면 None.

    본문에 이름이 나오는 것만으로는 인정하지 않는다. 여러 매장을 모아 둔 예약·후기 사이트도 그렇기 때문이다.
    """
    _, html = get(url)
    soup = BeautifulSoup(html, "html.parser")
    metas = [m.get("content") or "" for m in soup.select('meta[property="og:title"], meta[property="og:site_name"]')]
    title = soup.title.get_text(" ", strip=True) if soup.title else (metas[0] if metas else "")
    if named([title, *metas], word, name):
        return title[:60], len(word) >= 3
    about = soup.select_one('meta[name="description"]')
    return (title[:60], False) if about and len(word) >= 3 and word in timetable._norm(about.get("content") or "") else None


def root_of(url: str) -> str:
    return f"{urlsplit(url).scheme}://{urlsplit(url).netloc}/"


def candidates(name: str, word: str, search: Callable[[str], list[str]]) -> list[str]:
    """검색으로 찾은 사이트들의 첫 화면 주소. 첫 화면이 그대로 검색된 곳을 먼저 본다(모음 사이트는 대개 안쪽 페이지가 나온다)."""
    urls: list[str] = []
    for query in (f"{word} 방탈출 홈페이지", f"{word} 방탈출", f"{name} 예약"):
        urls += [u for u in search(query) if u.startswith("http") and not host_in(u, NOT_OFFICIAL)]
    urls.sort(key=lambda u: len(urlsplit(u).path) > 1)
    return list(dict.fromkeys(root_of(u) for u in urls))[:MAX_SITES]


def find(store: Mapping[str, Any], search: Callable[[str], list[str]], known: Mapping[str, str] | None = None, get: Callable[[str], tuple[str, str]] = timetable.fetch_page) -> dict[str, Any] | None:
    """공식 사이트 후보 하나. {"url", "title", "sync", "sure"}. ``known`` 은 이미 아는 {상호: 사이트}."""
    name, word = str(store.get("name") or ""), brand_of(store)
    weak = None

    def check(root: str) -> dict[str, Any] | None:
        try:
            seen = look(root, word, name, get)
        except timetable.TimetableError:
            return None
        if not seen:
            return None
        hit = {"url": root, "title": seen[0] or urlsplit(root).netloc, "sync": None, "sure": seen[1]}
        try:
            info = timetable.inspect_url(root, get)
        except timetable.TimetableError:
            return hit
        if info["kind"] in timetable.LIVE_KINDS:
            branch = pick_branch(name, info["branches"]) if info["branches"] else ""
            if branch is not None:
                sync = timetable.make_sync(info, branch)
                hit |= {"url": timetable.booking_url(sync), "sync": sync}
            else:   # 어느 지점인지 모르면 사람이 골라야 한다
                hit["sure"] = False
        return hit

    if known and word in known and (hit := check(root_of(known[word]))):
        return hit
    for root in candidates(name, word, search):
        hit = check(root)
        if hit and hit["sure"]:
            return hit
        weak = weak or hit
    return weak


def find_all(stores: Sequence[Mapping[str, Any]], search: Callable[[str], list[str]], known: Mapping[str, str], get: Callable[[str], tuple[str, str]] = timetable.fetch_page) -> list[dict[str, Any] | None]:
    """여러 매장을 한꺼번에. 같은 브랜드는 한 번만 검색하고, 찾은 사이트를 모든 지점에 쓴다."""
    words = [brand_of(s) for s in stores]
    first = {w: s for w, s in reversed(list(zip(words, stores)))}
    with ThreadPoolExecutor(max_workers=5) as pool:
        found = dict(zip(first, pool.map(lambda s: find(s, search, known, get), first.values())))
        sites_by = {w: h["url"] for w, h in found.items() if h}
        rest = lambda w, s: found[w] if s is first[w] else find(s, lambda _q: [], sites_by, get) if w in sites_by else None  # noqa: E731
        return list(pool.map(rest, words, stores))
