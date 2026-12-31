"""sites.py — 매장 이름으로 공식 사이트 찾기.

카카오(다음) 웹 검색으로 후보를 모으고, 후보 사이트의 첫 화면을 직접 열어 매장 이름이 적혀 있는지 본다.
AI 를 쓰지 않으므로 AI 사용량이 들지 않는다. 블로그·지도·후기 모음 사이트는 후보에서 뺀다.
"""

from __future__ import annotations

import re
from typing import Any, Callable, Mapping, Sequence
from urllib.parse import urlsplit

from bs4 import BeautifulSoup

import timetable

NOT_OFFICIAL = (
    "naver.com", "naver.me", "daum.net", "kakao.com", "tistory.com", "brunch.co.kr", "velog.io", "medium.com", "blogspot.com", "wordpress.com", "google.com",
    "instagram.com", "facebook.com", "youtube.com", "youtu.be", "twitter.com", "x.com", "threads.net", "tiktok.com", "pinterest.com", "namu.wiki", "wikipedia.org",
    "dcinside.com", "fmkorea.com", "theqoo.net", "ppomppu.co.kr", "clien.net", "tripadvisor.com", "tripadvisor.co.kr", "mangoplate.com", "diningcode.com", "yanolja.com", "saramin.co.kr", "jobkorea.co.kr", "albamon.com", "alba.co.kr",
)
MAX_SITES = 4   # 매장 하나에 열어 볼 사이트 수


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


def pick_branch(name: str, branches: Sequence[Mapping[str, str]]) -> str | None:
    """여러 지점 가운데 매장 이름에 들어 있는 지점."""
    if len(branches) == 1:
        return str(branches[0]["id"])
    flat = timetable._norm(name)
    hits = [(len(key), str(b["id"])) for b in branches if (key := re.sub(r"점$", "", timetable._norm(b["name"]))) and key in flat]
    best = sorted(hits, reverse=True)
    return best[0][1] if best and (len(best) == 1 or best[0][0] > best[1][0]) else None


def look(url: str, word: str, get: Callable[[str], tuple[str, str]]) -> tuple[str, str] | None:
    """사이트를 열어 상호가 있는지 본다. (제목, "title" 또는 "body"), 없으면 None"""
    _, html = get(url)
    soup = BeautifulSoup(html, "html.parser")
    metas = [m.get("content") or "" for m in soup.select('meta[property="og:title"], meta[property="og:site_name"]')]
    title = soup.title.get_text(" ", strip=True) if soup.title else (metas[0] if metas else "")
    if word in timetable._norm(" ".join([title, *metas])):
        return title[:60], "title"
    for tag in soup(["script", "style"]):
        tag.decompose()
    return (title[:60], "body") if word in timetable._norm(soup.get_text(" ", strip=True)) else None


def find(store: Mapping[str, Any], search: Callable[[str], list[str]], known: Mapping[str, str] | None = None, get: Callable[[str], tuple[str, str]] = timetable.fetch_page) -> dict[str, Any] | None:
    """공식 사이트 후보 하나. {"url", "title", "sync", "sure"}. ``known`` 은 이미 아는 {상호: 사이트}."""
    name, places = str(store.get("name") or ""), [str(store.get("region") or ""), *str(store.get("area") or "").split()]
    word = brand(name, places)
    urls = [known[word]] if known and word in known else []
    if not urls:
        extra = "" if "방탈출" in name else " 방탈출"
        for query in (f"{name}{extra} 공식 홈페이지 예약", f"{word} 방탈출 예약"):
            urls += [u for u in search(query) if not host_in(u, NOT_OFFICIAL)]
    roots = list(dict.fromkeys(f"{urlsplit(u).scheme}://{urlsplit(u).netloc}/" for u in urls if u.startswith("http")))
    weak = None
    for root in roots[:MAX_SITES]:
        try:
            seen = look(root, word, get)
            if not seen:
                continue
            info = timetable.inspect_url(root, get)
        except timetable.TimetableError:
            continue
        hit = {"url": info["url"], "title": seen[0] or urlsplit(root).netloc, "sync": None, "sure": seen[1] == "title" and len(word) >= 3}
        if info["kind"] == "eve":
            branch = pick_branch(name, info["branches"]) if info["branches"] else "1"
            if branch:
                hit |= {"url": f"{info['base']}/reservation?branch={branch}", "sync": {"kind": "eve", "base": info["base"], "branch": branch}}
            else:   # 어느 지점인지 모르면 사람이 골라야 한다
                hit["sure"] = False
        if hit["sure"]:
            return hit
        weak = weak or hit
    return weak
