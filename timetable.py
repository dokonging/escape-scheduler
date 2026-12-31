"""timetable.py — 매장 공식 예약 페이지에서 시간표를 읽어 온다.

원칙
- 이용자가 매장을 열거나, 관리자가 등록된 매장의 테마를 불러올 때만 조회한다(정기 수집 없음). 결과는 30분 동안 다시 쓴다.
- robots.txt 가 막은 경로는 조회하지 않는다. 다른 방탈출 정보 서비스는 대상이 아니다.
- 입력 URL 은 공인 IP 의 http/https 만 허용한다(내부망 접근 차단). 리다이렉트도 매번 다시 검사한다.

예약 오픈 전 날짜는 사이트가 오류 없이 "오늘" 시간표를 돌려주는 경우가 있다.
그래서 응답에 적힌 날짜를 요청 날짜와 비교하고, 다르면 열려 있는 같은 요일을 다시 조회한다.
"""

from __future__ import annotations

import ipaddress
import json
import hashlib
import re
import socket
import threading
import time
from datetime import date, timedelta
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
from typing import Any, Callable
from urllib.parse import parse_qs, urlencode, urljoin, urlsplit
from urllib.robotparser import RobotFileParser

import requests
from bs4 import BeautifulSoup

import sinbi

USER_AGENT = "escape-scheduler/1.0 (+https://github.com/dokonging/escape-scheduler)"
TIMEOUT_S = 8
MAX_BYTES = 2_000_000
MAX_REDIRECTS = 4
OPEN_HORIZON_DAYS = 14
BLOCKED_HOSTS = ("colory.dev",)  # 약관에서 자동 수집을 금지


class TimetableError(RuntimeError):
    """이용자에게 그대로 보여 줄 수 있는 조회 실패 사유."""


# ---------------------------------------------------------------------------
# 안전한 조회
# ---------------------------------------------------------------------------
def check_url(url: str) -> str:
    url = str(url or "").strip()
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError as exc:
        raise TimetableError("주소 형식이 올바르지 않습니다.") from exc
    host = (parts.hostname or "").lower()
    if parts.scheme not in ("http", "https") or not host or parts.username or port not in (None, 80, 443):
        raise TimetableError("https:// 로 시작하는 매장 홈페이지 주소를 넣어 주세요.")
    if any(host == b or host.endswith("." + b) for b in BLOCKED_HOSTS):
        raise TimetableError("이 사이트는 자동 조회를 금지하고 있습니다. 매장 공식 홈페이지 주소를 넣어 주세요.")
    try:
        infos = socket.getaddrinfo(host, port or 443, type=socket.SOCK_STREAM)
    except (OSError, UnicodeError) as exc:
        raise TimetableError("주소를 찾을 수 없습니다. 다시 확인해 주세요.") from exc
    for info in infos:
        ip = ipaddress.ip_address(info[4][0].split("%")[0])
        if not ip.is_global or ip.is_multicast:
            raise TimetableError("접속할 수 없는 주소입니다.")
    return url


def _get(url: str) -> tuple[int, str, str]:
    for _ in range(MAX_REDIRECTS + 1):
        check_url(url)
        try:
            with requests.get(url, headers={"User-Agent": USER_AGENT, "Accept-Language": "ko"}, timeout=TIMEOUT_S, allow_redirects=False, stream=True) as res:
                if res.is_redirect:
                    url = urljoin(url, res.headers["Location"])
                    continue
                body = b""
                for chunk in res.iter_content(65536):
                    body += chunk
                    if len(body) > MAX_BYTES:
                        raise TimetableError("페이지가 너무 커서 읽지 못했습니다.")
                encoding = res.encoding if "charset" in res.headers.get("Content-Type", "").lower() else "utf-8"
                return res.status_code, url, body.decode(encoding or "utf-8", errors="replace")
        except (requests.RequestException, LookupError) as exc:
            raise TimetableError("매장 홈페이지에 접속하지 못했습니다.") from exc
    raise TimetableError("주소가 계속 다른 곳으로 넘어가 읽지 못했습니다.")


@lru_cache(maxsize=256)
def _robots(origin: str) -> RobotFileParser:
    parser = RobotFileParser()
    status, _, text = _get(origin + "/robots.txt")
    if status in (401, 403) or status >= 500:
        parser.disallow_all = True
    elif status >= 400:
        parser.allow_all = True
    else:
        parser.parse(text.splitlines())
    return parser


NAVER_NOTE = "네이버 예약과 플레이스는 약관에서 자동 수집을 금지해 앱이 읽어 올 수 없습니다. 화면을 캡처해 올리거나 글을 복사해 넣어 주세요."


def is_naver(url: str) -> bool:
    host = urlsplit(url if "://" in url else "https://" + url).netloc.lower()
    return host.endswith(("naver.com", "naver.me"))


def fetch_page(url: str) -> tuple[str, str]:
    """robots.txt 확인 후 페이지를 읽어 (최종 URL, HTML) 을 돌려준다."""
    parts = urlsplit(check_url(url))
    if is_naver(url):
        raise TimetableError(NAVER_NOTE)
    if not _robots(f"{parts.scheme}://{parts.netloc}").can_fetch(USER_AGENT, url):
        raise TimetableError("이 매장은 자동 조회를 허용하지 않습니다(robots.txt).")
    status, final, text = _get(url)
    if status != 200:
        raise TimetableError(f"매장 홈페이지가 응답하지 않았습니다(코드 {status}).")
    if is_naver(final):
        raise TimetableError(NAVER_NOTE)
    end = urlsplit(final)
    if end.netloc != parts.netloc and not _robots(f"{end.scheme}://{end.netloc}").can_fetch(USER_AGENT, final):
        raise TimetableError("이 매장은 자동 조회를 허용하지 않습니다(robots.txt).")
    return final, text


# ---------------------------------------------------------------------------
# "eve" 예약 시스템 해석 (서울이스케이프룸, 지구별방탈출 등이 사용)
# ---------------------------------------------------------------------------
def is_eve(html: str) -> bool:
    return "eveSubmitForm" in html or "eveReservationButton" in html


def _numbers(text: str) -> list[int]:
    return [int(n) for n in re.findall(r"\d+", text or "")]


def _level(cell: Any) -> float | None:
    """난이도/공포: 숫자, '없음', 또는 size25(=2.5칸) 클래스."""
    step = cell.select_one(".res-item-step, .theme-pop-content-step")
    if step:
        for cls in step.get("class", []):
            m = re.fullmatch(r"size(\d)(\d?)", cls)
            if m:
                return float(f"{m.group(1)}.{m.group(2) or 0}")
        return None
    text = cell.get_text(" ", strip=True)
    if "없음" in text:
        return 0.0
    m = re.search(r"\d+(?:\.\d+)?", text)
    return float(m.group()) if m else None


def parse_eve(html: str) -> dict[str, Any]:
    soup = BeautifulSoup(html, "html.parser")
    date_input = soup.select_one("input[name=date][value]:not([type=hidden])")
    select = soup.select_one("select[name=branch]")
    branches = [{"id": o.get("value"), "name": o.get_text(" ", strip=True)} for o in select.select("option")] if select else []
    themes = []
    for item in soup.select("section.res-item"):
        title = item.select_one("h2, h3")
        if not title:
            continue
        info: dict[str, Any] = {}
        for row in item.select("tr"):
            th, td = row.select_one("th"), row.select_one("td")
            if th and td:
                info[th.get_text(strip=True)] = td
        text = {k: v.get_text(" ", strip=True) for k, v in info.items()}
        duration = _numbers(text.get("소요시간") or text.get("시간") or "")
        players = _numbers(text.get("참여인원") or text.get("인원") or "")
        slots, ext_id = [], None
        for button in item.select(".res-times button"):
            label = button.select_one("span")
            clock = re.search(r"\d{1,2}:\d{2}", label.get_text() if label else "")
            if not clock:
                continue
            hidden = button.select_one(".eveHiddenData")
            if hidden:
                try:
                    ext_id = json.loads(hidden.get_text()).get("theme") or ext_id
                except (ValueError, AttributeError):
                    pass
            slots.append({"time": clock.group().zfill(5), "available": "eveReservationButton" in button.get("class", [])})
        themes.append(
            {
                "ext_id": ext_id,
                "name": title.get_text(" ", strip=True),
                "genre": text.get("장르") or None,
                "duration_min": duration[0] if duration else None,
                "min_players": players[0] if players else None,
                "max_players": players[-1] if players else None,
                "fear_level": _level(info["공포"]) if "공포" in info else None,
                "difficulty": _level(info["난이도"]) if "난이도" in info else None,
                "slots": slots,
            }
        )
    return {"date": date_input.get("value") if date_input else None, "branch": select.get("value") if select else None, "branches": branches, "themes": themes}


# ---------------------------------------------------------------------------
# 날짜별 시간표
# ---------------------------------------------------------------------------
@lru_cache(maxsize=8)
def _kr_holidays(year: int) -> frozenset[date]:
    import holidays

    return frozenset(holidays.country_holidays("KR", years=year))


def is_holiday(d: date) -> bool:
    try:
        return d in _kr_holidays(d.year)
    except Exception:  # noqa: BLE001 - 공휴일 정보가 없어도 조회는 계속한다
        return False


def reference_dates(target: date, today: date) -> list[date]:
    """예약이 열려 있을 만한 같은 요일 날짜(공휴일 제외, 늦은 날짜부터)."""
    out = []
    d = target - timedelta(days=7)
    while d >= today:
        if d <= today + timedelta(days=OPEN_HORIZON_DAYS) and not is_holiday(d):
            out.append(d)
        d -= timedelta(days=7)
    return out


LIVE_KINDS = ("eve", "sinbi")   # 날짜별 시간표를 읽을 줄 아는 예약 시스템


def make_sync(info: dict[str, Any], branch: Any = None) -> dict[str, Any]:
    """inspect_url 결과와 지점 번호 → 매장에 저장할 조회 정보."""
    if info["kind"] == "sinbi":
        return {"kind": "sinbi", "base": info["base"], "path": info["path"], "go": info["go"], "branch": str(branch or "")}
    return {"kind": "eve", "base": info["base"], "branch": str(branch or "1")}


def booking_url(sync: dict[str, Any], day: str = "") -> str:
    """이 지점의 예약 화면 주소."""
    if sync["kind"] == "sinbi":
        query = {"go": sync["go"], "s_zizum": sync["branch"], "rev_days": day}
        return f"{sync['base']}{sync['path']}?" + urlencode({k: v for k, v in query.items() if v})
    if day:
        return f"{sync['base']}/reservation?" + urlencode({"branch": sync["branch"], "theme": "", "date": day})
    return f"{sync['base']}/reservation?branch={sync['branch']}"


def fetch_eve(sync: dict[str, Any], target: date, today: date, get: Callable[[str], tuple[str, str]] = fetch_page) -> dict[str, Any]:
    """한 매장의 하루 시간표.

    ``kind``: ``live``(그날 예약이 열림, 예약 가능한 시각 표시) / ``reference``(아직 안 열려 같은 요일 시간표).
    """

    def ask(d: date) -> dict[str, Any] | None:
        _, html = get(booking_url(sync, d.isoformat()))
        page = sinbi.parse(html) if sync["kind"] == "sinbi" else parse_eve(html)
        same_branch = page["branch"] in (None, "", str(sync["branch"]))
        return page if page["themes"] and page["date"] == d.isoformat() and same_branch else None

    page = ask(target)
    if page:
        return {"date": target.isoformat(), "source_date": target.isoformat(), "kind": "live", "themes": page["themes"]}
    for ref in reference_dates(target, today)[:3]:
        page = ask(ref)
        if page:
            return {"date": target.isoformat(), "source_date": ref.isoformat(), "kind": "reference", "themes": page["themes"]}
    raise TimetableError("이 날짜와 같은 요일의 열린 시간표를 찾지 못했습니다.")


def usable_slots(day: dict[str, Any], theme: dict[str, Any]) -> list[str]:
    """열린 날짜는 예약 가능한 시각만, 참고 시간표는 전체 시각."""
    return [s["time"] for s in theme["slots"] if day["kind"] == "reference" or s["available"]]


INTRO_LENGTH = 160
INTRO_PATHS = ("/room", "/theme")   # 서울이스케이프룸, 지구별방탈출의 테마 소개 페이지


def parse_intros(html: str) -> dict[str, dict[str, Any]]:
    """테마 소개 페이지 → {이름: {"intro", "genre", "difficulty", "fear_level"}}. 소개글은 앞부분만 쓴다."""
    out: dict[str, dict[str, Any]] = {}
    for box in BeautifulSoup(html, "html.parser").select(".theme-pop-content, section.theme-item .eveThemeInfo"):
        title = box.select_one("h2 span.ff-bhs") or box.select_one("h2")
        if not title:
            continue
        rows = {th.get_text(strip=True): td for th, td in ((r.select_one("th"), r.select_one("td")) for r in box.select("tr")) if th and td}
        body = " ".join(re.sub(r"\s+", " ", p.get_text(" ", strip=True)) for p in box.select("p")).strip()
        item: dict[str, Any] = {"intro": body[:INTRO_LENGTH].rstrip() + ("…" if len(body) > INTRO_LENGTH else "")}
        if "장르" in rows:
            item["genre"] = rows["장르"].get_text(" ", strip=True)[:40]
        for label, field in (("난이도", "difficulty"), ("공포", "fear_level")):
            if label in rows:
                item[field] = _level(rows[label])
        out.setdefault(_norm(title.get_text(" ", strip=True)), {k: v for k, v in item.items() if v not in (None, "")})
    return out


_intros: dict[str, tuple[float, dict[str, dict[str, Any]]]] = {}


def add_intros(store: dict[str, Any], themes: list[dict[str, Any]], get: Callable[[str], tuple[str, str]] | None = None) -> list[dict[str, Any]]:
    """매장 홈페이지의 테마 소개를 덧붙인다. 비어 있는 장르·난이도·공포도 채운다. 하루에 한 번만 읽고, 못 읽으면 그냥 넘어간다."""
    sync = store.get("sync") or {}
    if sync.get("kind") != "eve":
        return themes
    base = sync["base"]
    with _cache_lock:
        hit = _intros.get(base)
    if hit and hit[0] > time.monotonic():
        found = hit[1]
    else:
        found = {}
        for path in INTRO_PATHS:
            try:
                found = parse_intros((get or fetch_page)(base + path)[1])
            except Exception:  # noqa: BLE001 - 소개글이 없어도 시간표는 보여야 한다
                continue
            if found:
                break
        with _cache_lock:
            _intros[base] = (time.monotonic() + (86400 if found else 1800), found)
    out = []
    for t in themes:
        extra = found.get(_norm(t["name"])) or {}
        out.append({**t, **{k: v for k, v in extra.items() if t.get(k) in (None, "")}})
    return out


# 같은 매장·날짜를 여러 사람이 열어도 30분에 한 번만 조회한다. 실패는 2분 뒤 다시 시도한다.
CACHE_OK_S, CACHE_FAIL_S = 1800, 120
_cache: dict[tuple[str, str, str], tuple[float, Any]] = {}
_cache_lock = threading.Lock()


def day_timetable(sync: dict[str, Any], target: date, today: date) -> dict[str, Any]:
    key = (sync["base"], str(sync["branch"]), target.isoformat())
    with _cache_lock:
        hit = _cache.get(key)
    if hit and hit[0] > time.monotonic():
        value = hit[1]
    else:
        try:
            value = fetch_eve(sync, target, today)
        except Exception as exc:  # noqa: BLE001 - 매장 1곳의 실패가 화면 전체를 막지 않게 한다
            print(f"[timetable] {key}: {type(exc).__name__}: {exc}")
            value = exc if isinstance(exc, TimetableError) else TimetableError("시간표를 읽지 못했습니다.")
        with _cache_lock:
            if len(_cache) > 2000:
                _cache.clear()
            _cache[key] = (time.monotonic() + (CACHE_FAIL_S if isinstance(value, Exception) else CACHE_OK_S), value)
    if isinstance(value, Exception):
        raise TimetableError(str(value))
    return value


def _norm(name: Any) -> str:
    return re.sub(r"[^0-9a-z가-힣]", "", str(name).lower())


def blank_theme(store: dict[str, Any], name: str, open_rule: dict[str, Any] | None = None) -> dict[str, Any]:
    """처음 보는 테마의 기본값. 같은 매장·같은 이름이면 언제나 같은 id 가 나온다."""
    return {
        "id": f"{store['id']}__{hashlib.md5(_norm(name).encode()).hexdigest()[:8]}",
        "name": name,
        "store_id": store["id"],
        "store_name": store["name"],
        "region": store.get("region"),
        "booking_url": store.get("booking_url") or "",
        "store": dict(store),
        "price_per_person": None,
        "price_unknown": True,
        "tight": False,
        "note": "",
        "open_rule": open_rule or {"days_before": 14, "time": "00:00"},
        "open_rule_unknown": open_rule is None,
        "status": "approved",
        "source": store.get("booking_url") or "",
    }


def to_record(themes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """예약 페이지에서 실제로 읽은 테마만, 날짜별 값은 빼고 목록에 남길 모양으로 바꾼다."""
    read = [t for t in themes if t.get("time_slots") and any(v.get("kind") in ("live", "reference") for v in (t.get("slot_source") or {}).values())]
    return [{k: v for k, v in t.items() if k not in ("time_slots_by_date", "slot_source", "intro")} for t in read]


def is_live(store: dict[str, Any]) -> bool:
    """예약 페이지에서 시간표를 자동으로 읽을 수 있는 매장인지."""
    return (store.get("sync") or {}).get("kind") in LIVE_KINDS


def read_times(text: str) -> tuple[list[str], list[str]]:
    """'10:30, 12시, 13시 30분' → (["10:30","12:00","13:30"], 읽지 못한 조각). 오전/오후가 없으면 24시간으로 본다."""
    left, found = str(text or ""), set()
    for m in re.finditer(r"(오전|오후|밤)?\s?(\d{1,2})\s?(?::\s?([0-5]\d)|시(?:\s?(반)|\s?([0-5]?\d)\s?분)?)", left):
        hour = int(m.group(2)) + (12 if m.group(1) in ("오후", "밤") and int(m.group(2)) < 12 else 0)
        if hour < 24:
            found.add(f"{hour:02d}:{int(m.group(3) or (30 if m.group(4) else m.group(5) or 0)):02d}")
            left = left.replace(m.group(), " " * len(m.group()), 1)
    return sorted(found), [x for x in re.split(r"[\s,/·~]+", left) if x]


def read_lines(text: str) -> list[dict[str, Any]] | None:
    """'접견 75분 10:30, 12:00' 처럼 적은 시간표를 AI 없이 읽는다. 이 모양이 아니면 None."""
    rows: list[dict[str, Any]] = []
    for line in str(text or "").splitlines():
        line = re.sub(r"\s+", " ", line).strip()
        if not line:
            continue
        minutes = next((m for m in re.finditer(r"(?<!\d)(\d{2,3})\s?분", line) if not line[: m.start()].rstrip().endswith("시")), None)
        body = line[: minutes.start()] + "|" + line[minutes.end():] if minutes else line
        begin = re.search(r"\||(?:오전|오후|밤)?\s?(?<!\d)\d{1,2}\s?(?::\s?[0-5]\d|시(?![가-힣]))", body)
        name = (body[: begin.start()] if begin else body).strip(" :·-,()[]")
        times, bad = read_times(re.sub(r"[|()\[\]·]|[:-]+(?!\d)", " ", body[begin.start():])) if begin else ([], [])
        if bad or (minutes and not 10 <= int(minutes.group(1)) <= 300):
            return None
        if name:
            rows.append({"name": name[:60], "duration_min": None, "genre": None, "times": []})
        if not rows:
            return None
        rows[-1]["duration_min"] = int(minutes.group(1)) if minutes else rows[-1]["duration_min"]
        rows[-1]["times"] = sorted({*rows[-1]["times"], *times})
    return rows if rows and all(r["times"] for r in rows) else None


def apply_manual(store: dict[str, Any], themes: list[dict[str, Any]], manual: dict[str, dict[str, Any]], days: list[str]) -> list[dict[str, Any]]:
    """직접 입력한 시간표를 입힌다. 그날의 예약 현황을 직접 읽은 날은 그대로 두고, 나머지 날에 쓴다.

    다른 날의 시간표를 빌려 온 날(reference)은 이용자가 준 시간표가 더 정확하다고 본다.

    ``manual``: {테마 id: {"name", "duration_min", "genre", "times": {"*" 또는 날짜: [시각]}}}
    """
    out = {t["id"]: dict(t) for t in themes}
    for tid, m in manual.items():
        theme = out.setdefault(tid, {**blank_theme(store, m["name"]), "id": tid})
        by_date, source = dict(theme.get("time_slots_by_date") or {}), dict(theme.get("slot_source") or {})
        read = any((source.get(d) or {}).get("kind") in ("live", "closed") for d in days)
        if not read:
            theme["duration_min"] = m["duration_min"]
            theme["genre"] = m.get("genre") or theme.get("genre")
        for d in days:
            times = m["times"].get(d, m["times"].get("*"))
            if times is None:
                if theme.get("manual_only"):   # 직접 추가한 테마는 입력한 날짜에만 쓴다
                    source[d], by_date[d] = {"kind": "none"}, []
                else:
                    source.setdefault(d, {"kind": "saved" if theme.get("time_slots") else "none"})
                    by_date.setdefault(d, list(theme.get("time_slots") or []))
            elif (source.get(d) or {}).get("kind") not in ("live", "closed"):
                by_date[d], source[d] = list(times), {"kind": "manual"}
        every = sorted({t for v in m["times"].values() for t in v})
        theme.update(time_slots_by_date=by_date, slot_source=source, time_slots=theme.get("time_slots") or every)
    return list(out.values())


def merge_themes(store: dict[str, Any], saved: list[dict[str, Any]], results: dict[str, dict[str, Any] | None]) -> list[dict[str, Any]]:
    """저장된 테마(가격·빡센 여부)와 조회한 날짜별 시간표를 이름으로 합친다.

    ``results`` 는 날짜 → fetch_eve 결과(실패는 None). 모두 실패하면 저장된 테마를 그대로 쓴다.
    """
    live = {d: r for d, r in results.items() if r}
    if not live:
        return [{**t, "slot_source": {d: {"kind": "saved"} for d in results}} for t in saved]
    by_name = {_norm(t["name"]): t for t in saved}
    known_rule = next((t["open_rule"] for t in saved if t.get("open_rule") and not t.get("open_rule_unknown")), None)
    merged: dict[str, dict[str, Any]] = {}
    every: dict[str, set[str]] = {}   # 마감된 시각까지 모두
    for d, day in live.items():
        for item in day["themes"]:
            key = _norm(item["name"])
            theme = merged.get(key)
            if theme is None:
                base = by_name.get(key)
                if base is None and not item["duration_min"]:
                    continue
                theme = dict(base) if base else blank_theme(store, item["name"], known_rule)
                for field in ("duration_min", "min_players", "max_players", "genre", "difficulty", "fear_level"):
                    if item.get(field) is not None:
                        theme[field] = item[field]
                theme.update(store_id=store["id"], store_name=store["name"], region=store.get("region"), booking_url=store.get("booking_url") or "", store=dict(store))
                theme["time_slots_by_date"], theme["slot_source"], every[key] = {}, {}, set()
                merged[key] = theme
            theme["time_slots_by_date"][d] = usable_slots(day, item)
            every[key].update(x["time"] for x in item["slots"])
            theme["slot_source"][d] = {"kind": day["kind"], "source_date": day["source_date"]}
    for key, theme in merged.items():
        theme["time_slots"] = theme.get("time_slots") or sorted(every[key])
        for d in results:
            if d not in theme["time_slots_by_date"]:
                # 그날 페이지는 읽었는데 테마가 없으면 운영하지 않는 날, 조회 실패면 저장된 시간표
                theme["time_slots_by_date"][d] = [] if results[d] else list(theme["time_slots"])
                theme["slot_source"][d] = {"kind": "closed" if results[d] else "saved"}
    return list(merged.values())


def load_store(store: dict[str, Any], saved: list[dict[str, Any]], days: list[date], today: date) -> tuple[list[dict[str, Any]], list[str]]:
    """매장의 테마와 날짜별 시간표. (테마 목록, 조회 실패 사유) 를 돌려준다."""
    sync = store.get("sync") or {}
    if not is_live(store):
        return [{**t, "slot_source": {d.isoformat(): {"kind": "saved"} for d in days}} for t in saved], []
    results: dict[str, dict[str, Any] | None] = {}
    errors: list[str] = []
    for d in days:
        try:
            results[d.isoformat()] = day_timetable(sync, d, today)
        except TimetableError as exc:
            results[d.isoformat()] = None
            errors.append(str(exc))
    return merge_themes(store, saved, results), list(dict.fromkeys(errors))


def without_minutes(store: dict[str, Any], saved: list[dict[str, Any]], days: list[date], today: date) -> list[dict[str, Any]]:
    """예약 화면에 소요시간이 없어 목록에 넣지 못한 테마들. 관리자가 몇 분인지 적으면 쓸 수 있다."""
    known, out = {_norm(t["name"]) for t in saved}, {}
    for d in days if is_live(store) else []:
        try:
            themes = day_timetable(store["sync"], d, today)["themes"]
        except TimetableError:
            continue
        for t in themes:
            if not t["duration_min"] and _norm(t["name"]) not in known:
                row = out.setdefault(_norm(t["name"]), {**{k: t[k] for k in ("name", "genre", "duration_min", "min_players", "max_players")}, "price": None, "times": []})
                row["times"] = sorted({*row["times"], *(s["time"] for s in t["slots"])})
    return list(out.values())


def load_stores(jobs: list[tuple[dict[str, Any], list[dict[str, Any]]]], days: list[date], today: date) -> dict[str, tuple[list[dict[str, Any]], list[str]]]:
    with ThreadPoolExecutor(max_workers=4) as pool:
        done = pool.map(lambda j: (j[0]["id"], load_store(j[0], j[1], days, today)), jobs)
        return dict(done)


# ---------------------------------------------------------------------------
# URL 로 매장 찾기
# ---------------------------------------------------------------------------
def inspect_url(url: str, get: Callable[[str], tuple[str, str]] = fetch_page) -> dict[str, Any]:
    """URL 을 열어 예약 시스템을 알아낸다. 홈페이지 첫 화면이면 예약 페이지를 한 번 더 찾는다."""
    if "://" not in url:
        url = "https://" + url.strip()
    final, html = get(url)
    known = lambda page: is_eve(page) or sinbi.is_page(page)  # noqa: E731
    if not known(html):
        soup = BeautifulSoup(html, "html.parser")
        host = urlsplit(final).netloc
        links = []
        for a in soup.select("a[href]"):
            link = urljoin(final, a["href"]).split("#")[0]
            is_booking = re.search(r"reserv|booking|go=rev\.ma", link, re.I) or "예약" in a.get_text()
            if urlsplit(link).netloc == host and link != final and is_booking and not re.search(r"confirm|lookup|cancel|rev\.login|rev\.guide|make\.input", link):
                links.append(link)
        links.sort(key=lambda u: not re.search(r"go=rev\.ma(?:ke|in)$", u))
        if not links and re.search(r"home\.php|/layout/|sinbiweb", html):   # 첫 화면이 안내 페이지뿐인 신비웹 사이트
            links = [f"{urlsplit(final).scheme}://{host}{sinbi.PATH}?go=rev.make"]
        for link in links[:1]:
            try:
                final, html = get(link)
            except TimetableError:
                pass
    parts = urlsplit(final)
    soup = BeautifulSoup(html, "html.parser")
    title = re.split(r"\s*[:|\-]\s*", soup.title.get_text(strip=True))[0] if soup.title else parts.netloc
    if is_eve(html):
        page = parse_eve(html)
        return {
            "kind": "eve",
            "name": title,
            "base": f"{parts.scheme}://{parts.netloc}",
            "url": final,
            "branch": (parse_qs(urlsplit(url).query).get("branch") or [None])[0],
            "branches": page["branches"],
        }
    if sinbi.is_page(html):
        page = sinbi.parse(html)
        asked = (parse_qs(urlsplit(url).query).get("s_zizum") or [None])[0]
        return {"kind": "sinbi", "name": title, "base": f"{parts.scheme}://{parts.netloc}", "path": parts.path, "go": sinbi.page_of(final, html), "url": final, "branch": asked, "branches": page["branches"]}
    for tag in soup(["script", "style", "noscript", "svg"]):
        tag.decompose()
    text = re.sub(r"\s+", " ", soup.get_text(" ", strip=True))
    return {"kind": "text", "name": title, "base": f"{parts.scheme}://{parts.netloc}", "url": final, "text": text[:15000]}


REGION_HINTS = {
    "서울": ("서울", "홍대", "강남", "건대", "신촌", "대학로", "성수", "잠실", "신림", "명동", "종로"),
    "부산": ("부산", "서면", "해운대", "남포", "광안"),
    "대구": ("대구", "동성로", "반월당"),
    "인천": ("인천", "부평", "구월"),
    "대전": ("대전", "둔산", "은행동"),
    "광주": ("광주", "상무", "충장로"),
    "경기": ("경기", "수원", "성남", "분당", "일산", "안양", "부천", "용인"),
    "전주": ("전주",),
    "제주": ("제주",),
}


def guess_region(text: str) -> str | None:
    for region, words in REGION_HINTS.items():
        if any(w in text for w in words):
            return region
    return None
