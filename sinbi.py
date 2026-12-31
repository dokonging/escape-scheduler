"""sinbi.py — 신비웹(sinbiweb)이 만든 방탈출 예약 페이지 읽기.

둠이스케이프, 이룸에이트, 레전드이스케이프, 비트포비아 던전 등 여러 매장이 같은 예약 시스템을 쓴다.
사이트마다 디자인은 달라도 "시각 목록 + 예약 링크" 뼈대가 같아서, 클래스 이름이 아니라 그 뼈대로 읽는다.
"""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import parse_qs, urlsplit

from bs4 import BeautifulSoup

PATH = "/layout/res/home.php"
PAGES = ("rev.make", "rev.main")   # 예약 화면 이름. 대부분 rev.make 이고 비트포비아는 rev.main 이다
_CLOCK = re.compile(r"(?<!\d)([01]?\d|2[0-3]):([0-5]\d)(?!\d)")
_SMALL_WORDS = re.compile(r"SALE|예약\s?가능|예약\s?마감|예약\s?완료|마감|매진|가능", re.I)


def is_page(html: str) -> bool:
    return bool(re.search(r"""name=["']?rev_days""", html)) and any(p in html for p in PAGES)


def page_of(url: str, html: str) -> str:
    """이 사이트의 예약 화면 이름(rev.make 또는 rev.main)."""
    asked = (parse_qs(urlsplit(url).query).get("go") or [""])[0]
    if asked in PAGES:
        return asked
    hidden = BeautifulSoup(html, "html.parser").select_one("input[name=go][value]")
    return hidden["value"] if hidden and hidden["value"] in PAGES else PAGES[0]


def _text(node: Any) -> str:
    return re.sub(r"\s+", " ", node.get_text(" ", strip=True)) if node else ""


def _slot(li: Any) -> dict[str, Any] | None:
    """시각 하나만 적힌 칸."""
    text = _text(li)
    clocks = _CLOCK.findall(text)
    if len(clocks) != 1 or _SMALL_WORDS.sub("", _CLOCK.sub("", text)).strip(" ()[]-·"):
        return None
    link = any("rev.make" in str(a.get("href")) for a in li.select("a[href]"))
    return {"time": f"{int(clocks[0][0]):02d}:{clocks[0][1]}", "available": link}


def _branches(soup: Any) -> tuple[list[dict[str, str]], str | None]:
    select = soup.select_one("select[name=s_zizum]")
    if select:
        options = [o for o in select.select("option") if o.get("value")]
        chosen = next((o for o in options if o.has_attr("selected")), None)
        return [{"id": o["value"], "name": _text(o)} for o in options], chosen["value"] if chosen else None
    out: dict[str, str] = {}
    for a in soup.select('a[href*="s_zizum="]'):
        query = parse_qs(urlsplit(a["href"]).query)
        if (query.get("go") or [""])[0] in PAGES and _text(a):
            out.setdefault(query["s_zizum"][0], _text(a))
    hidden = soup.select_one("input[name=s_zizum][value]")
    return [{"id": k, "name": v} for k, v in out.items()], (hidden["value"] or None) if hidden else None


def parse(html: str) -> dict[str, Any]:
    """예약 화면 → {"date", "branch", "branches", "themes"}. 예약이 안 열린 날은 themes 가 비어 있다."""
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(["script", "style"]):
        tag.decompose()
    lists = [(ul, [s for li in ul.find_all("li", recursive=False) if (s := _slot(li))]) for ul in soup.select("ul")]
    lists = [(ul, slots) for ul, slots in lists if slots]
    ids = {id(ul) for ul, _ in lists}
    themes = []
    for ul, slots in lists:
        box = None
        for up in ul.parents:   # 이 시각 목록만 담고 있는 상자 가운데 테마 이름이 들어 있는 가장 안쪽 상자
            if up.name in ("body", "[document]") or sum(id(x) in ids for x in up.select("ul")) > 1:
                break
            title = up.select_one("h3, h2, .tit .name, .name, .tit, .thm")
            if title and _text(title):
                box = box or up
                if re.search(r"인원|시간\s*:", _text(up)):   # 인원과 소요시간까지 담은 상자가 있으면 그것을 쓴다
                    box = up
                    break
        if box is None:
            continue
        title = _text(box.select_one("h3, h2") or box.select_one(".tit .name, .name") or box.select_one(".tit, .thm"))
        info = _text(box).replace(_text(ul), " ")
        genre = None
        if m := re.fullmatch(r"(.+?)\s*\(([^()]*)\)", title) if box.select_one(".h3_theme") else None:   # '매화 (역사)'
            title, genre = m.group(1), m.group(2).strip() or None
        if not genre and (m := re.search(r"장르\s*:\s*([^:]{1,30}?)\s*(?=플레이|시간|인원|난이도|추천|$)", info)):
            genre = m.group(1).strip() or None
        minutes = re.search(r"시간\s*:?\s*(\d{2,3})(?!\s*:)", info)
        people = re.search(r"인원\s*:?\s*(\d{1,2})\s*(?:[~\-]\s*(\d{1,2}))?", info)
        stars = [i for i in box.select("img[src]") if re.search(r"ico_level\.|fill_star", i["src"])]
        themes.append(
            {
                "ext_id": None,
                "name": title[:60],
                "genre": genre,
                "duration_min": int(minutes.group(1)) if minutes and 10 <= int(minutes.group(1)) <= 300 else None,
                "min_players": int(people.group(1)) if people else None,
                "max_players": int(people.group(2) or people.group(1)) if people else None,
                "fear_level": None,
                "difficulty": float(len(stars)) if 1 <= len(stars) <= 5 else None,
                "slots": sorted({s["time"]: s for s in slots}.values(), key=lambda s: s["time"]),
            }
        )
    day = soup.select_one("input[name=rev_days][value]")
    branches, branch = _branches(soup)
    return {"date": day["value"] if day else None, "branch": branch, "branches": branches, "themes": themes}
