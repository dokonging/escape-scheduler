"""매장 시간표 조회(timetable.py)와 요청 해석(llm.py) 테스트. 네트워크는 쓰지 않는다."""

from __future__ import annotations

import sys
from datetime import date
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import engine  # noqa: E402
import llm  # noqa: E402
import storage  # noqa: E402
import timetable  # noqa: E402

TODAY = date(2026, 12, 30)
SYNC = {"kind": "eve", "base": "https://shop.example", "branch": "1"}
STORE = {"id": "s1", "name": "테스트점", "region": "대구", "booking_url": "https://shop.example/reservation?branch=1", "sync": SYNC}


def eve_page(shown: str, branch: str = "1") -> str:
    """실제 예약 페이지와 같은 구조의 최소 HTML."""
    return f"""<title>테스트방탈출 : 예약하기</title><form><select name="branch" value="{branch}"><option value="1">대구점</option><option value="2">홍대점</option></select>
<input type="text" name="date" value="{shown}"></form>
<section class="res-item"><h2>잉카</h2><table><tr><th>장르</th><td>모험</td></tr><tr><th>인원</th><td>2~6</td></tr><tr><th>시간</th><td>80분</td></tr>
<tr><th>공포</th><td>없음</td></tr><tr><th>난이도</th><td><div class="res-item-step size35 clear-b"></div></td></tr></table>
<ul class="res-times"><li><button class="active1 eveReservationButton"><label>예약가능</label><span>10:40</span><div class="eveHiddenData">{{"theme":20}}</div></button></li>
<li><button><label>예약불가</label><span>14:00</span></button></li></ul></section>
<form id="eveSubmitForm"><input type="hidden" name="date" value=""></form>"""


def site(open_until: str):
    """열리지 않은 날짜를 요청하면 오류 없이 오늘 화면을 주는 사이트."""
    asked = []

    def get(url: str):
        d = url.split("date=")[1]
        asked.append(d)
        return url, eve_page(d if d <= open_until else TODAY.isoformat())

    return get, asked


def test_open_date_uses_only_available_slots():
    get, _ = site("2027-01-13")
    day = timetable.fetch_eve(SYNC, date(2027, 1, 12), TODAY, get)
    theme = day["themes"][0]
    assert day["kind"] == "live" and timetable.usable_slots(day, theme) == ["10:40"]
    assert (theme["duration_min"], theme["min_players"], theme["max_players"], theme["difficulty"], theme["fear_level"]) == (80, 2, 6, 3.5, 0.0)


def test_unopened_date_uses_same_weekday_not_today():
    get, asked = site("2027-01-13")
    day = timetable.fetch_eve(SYNC, date(2027, 1, 21), TODAY, get)
    assert day["kind"] == "reference" and day["source_date"] == "2027-01-07"
    assert date.fromisoformat(day["source_date"]).weekday() == date(2027, 1, 21).weekday()
    assert timetable.usable_slots(day, day["themes"][0]) == ["10:40", "14:00"]
    assert asked == ["2027-01-21", "2027-01-07"]


def test_short_open_window_falls_back_further():
    get, _ = site("2027-01-03")
    assert timetable.fetch_eve(SYNC, date(2027, 1, 16), TODAY, get)["source_date"] == "2027-01-02"


def test_reference_skips_holidays_and_wrong_branch_is_rejected():
    assert date(2027, 1, 1) not in timetable.reference_dates(date(2027, 1, 15), TODAY)
    with pytest.raises(timetable.TimetableError):
        timetable.fetch_eve(SYNC, date(2027, 1, 7), TODAY, lambda u: (u, eve_page("2027-01-07", branch="9")))


def test_merge_keeps_saved_price_and_marks_unknown():
    get, _ = site("2027-01-13")
    result = {"2027-01-21": timetable.fetch_eve(SYNC, date(2027, 1, 21), TODAY, get), "2027-01-22": None}
    saved = [{"id": "inca", "name": "잉카", "duration_min": 80, "price_per_person": 28000, "tight": True, "time_slots": ["09:00"], "open_rule": {"days_before": 14, "time": "00:00"}}]
    theme = timetable.merge_themes(STORE, saved, result)[0]
    assert theme["id"] == "inca" and theme["price_per_person"] == 28000 and theme["tight"]
    assert theme["time_slots_by_date"] == {"2027-01-21": ["10:40", "14:00"], "2027-01-22": ["09:00"]}
    assert theme["slot_source"]["2027-01-22"]["kind"] == "saved"
    fresh = timetable.merge_themes(STORE, [], result)[0]
    assert fresh["price_unknown"] and fresh["open_rule_unknown"]
    assert engine.theme_cost(fresh, 2)[0] == 0


@pytest.mark.parametrize("url", ["http://127.0.0.1/", "http://localhost:8501/", "file:///etc/passwd", "http://169.254.169.254/latest", "http://10.0.0.1/", "http://[::1]/", "https://colory.dev/x", "https://a:b@example.com/"])
def test_unsafe_urls_are_blocked(url):
    with pytest.raises(timetable.TimetableError):
        timetable.check_url(url)


def test_robots_disallow_stops_fetch(monkeypatch):
    calls = []
    monkeypatch.setattr(timetable, "check_url", lambda u: u)
    monkeypatch.setattr(timetable, "_get", lambda u: calls.append(u) or (200, u, "User-agent: *\nDisallow: /api/"))
    timetable._robots.cache_clear()
    with pytest.raises(timetable.TimetableError, match="robots"):
        timetable.fetch_page("https://plus.example/api/themes")
    assert calls == ["https://plus.example/robots.txt"]
    timetable._robots.cache_clear()


def test_inspect_url_follows_booking_link():
    pages = {"https://shop.example/": '<title>홈</title><a href="/reservation">예약하기</a>', "https://shop.example/reservation": eve_page("2026-12-30")}
    found = timetable.inspect_url("shop.example/", lambda u: (u, pages[u]))
    assert found["kind"] == "eve" and found["base"] == "https://shop.example" and [b["name"] for b in found["branches"]] == ["대구점", "홍대점"]


def test_engine_uses_slots_of_each_date():
    theme = lambda i, by: {"id": i, "name": i, "store_id": "s1", "duration_min": 60, "time_slots": ["10:00"], "time_slots_by_date": by}  # noqa: E731
    themes = [theme("a", {"2027-01-21": [], "2027-01-22": ["13:00"]}), theme("b", {"2027-01-21": ["11:00"], "2027-01-22": []})]
    days = [{"date": d, "earliest": "08:00", "latest": "23:00"} for d in ("2027-01-21", "2027-01-22")]
    res = engine.schedule(themes, days, dataset={"themes": themes, "stores": [STORE]})
    placed = {b["theme_id"]: (d["date"], b["start"]) for d in res["plans"][0]["days"] for b in d["themes"]}
    assert placed == {"a": ("2027-01-22", "13:00"), "b": ("2027-01-21", "11:00")}
    assert engine.validate_plan(res["plans"][0], {"themes": themes, "stores": [STORE]}) == []


def test_relaxed_options_add_rest_and_spread_days():
    themes = [{"id": i, "name": i, "store_id": "s1", "duration_min": 60, "time_slots": ["10:00", "11:05", "11:30", "13:00", "15:00"]} for i in "abcd"]
    ds = {"themes": themes, "stores": [STORE]}
    days = [{"date": d, "earliest": "08:00", "latest": "23:00"} for d in ("2027-01-21", "2027-01-22")]
    res = engine.schedule(themes, days, dataset=ds, options={"min_gap_min": 25, "max_themes_per_day": 2})
    for plan in res["plans"]:
        assert [d["theme_count"] for d in plan["days"]] == [2, 2]
        assert all(b["gap_before_min"] is None or b["gap_before_min"] >= 25 for d in plan["days"] for b in d["themes"])
        assert engine.validate_plan(plan, ds) == []


CATALOG = [
    {"id": "a", "name": "접견", "store": "서울이스케이프룸 대구 동성로점"},
    {"id": "b", "name": "만찬", "store": "서울이스케이프룸 대구 동성로점"},
    {"id": "c", "name": "잉카", "store": "지구별방탈출 대구점"},
]
DAYS = ["2027-01-21", "2027-01-22"]


def test_rules_understand_common_requests():
    r = llm.parse_rules("접견이랑 잉카 하고 싶어. 잉카는 첫날에. 저녁은 꼭 먹고 택시로 3명", CATALOG, DAYS)
    assert (r["theme_ids"], r["pins"], r["players"], r["mode"], r["meal"]) == (["a", "c"], {"c": 1}, 3, "taxi", True)
    r = llm.parse_rules("지구별 전부, 21일은 오후 2시 이후부터 여유롭게", CATALOG, DAYS)
    assert (r["theme_ids"], r["windows"], r["style"]) == (["c"], {1: {"start": "14:00", "end": None}}, "relaxed")
    r = llm.parse_rules("만찬은 빼고 접견, 밥은 안 먹어도 돼", CATALOG, DAYS)
    assert (r["theme_ids"], r["exclude_ids"], r["meal"]) == (["a"], ["b"], True)


def test_extracted_slots_must_exist_in_page(monkeypatch):
    monkeypatch.setattr(llm, "_json", lambda *a, **k: {"themes": [{"name": "유령", "duration_min": 60, "slots": ["10:00", "23:30"]}]})
    assert [s["time"] for s in llm.extract_themes("유령 60분 10:00 예약", "k")[0]["slots"]] == ["10:00"]


def test_store_submission_approves_every_theme(tmp_path):
    (tmp_path / "themes.json").write_text('{"stores": [], "themes": []}', encoding="utf-8")
    st = storage.LocalStorage(tmp_path)
    themes = [{"id": i, "name": i, "store_id": "s1", "store_name": "테스트점", "duration_min": 60, "time_slots": ["10:00"], "price_unknown": True, "store": STORE} for i in ("x", "y")]
    sub = st.add_submission({"type": "store", "name": "테스트점", "themes": themes, "store": STORE})
    st.review_submission(sub["id"], "approved")
    ds = st.dataset()
    assert {t["id"] for t in ds["themes"]} == {"x", "y"} and ds["stores"][0]["sync"] == SYNC
    back = storage.row_to_theme(storage.theme_to_row(ds["themes"][0]))
    assert back["store"]["sync"] == SYNC and back["price_unknown"]


# --------------------------------------------------------------------------- 소개글과 직접 입력
ROOM = '''<div class="theme-pop-content"><div><h2 class="ff-bhs">만찬</h2><table><tr><th>지점</th><td>대구점</td></tr><tr><th>장르</th><td>스릴러</td></tr>
<tr><th>난이도</th><td><div class="theme-pop-content-step size4 clear-b"></div></td></tr></table><p>초대장이
 도착했다.</p></div></div>'''
THEME_PAGE = '<section class="theme-item"><div class="eveThemeInfo"><h2><span class="at1">#대구점</span> <span class="ff-bhs">잉카</span></h2><table><tr><th>난이도</th><td>4</td></tr></table><p>' + "가" * 300 + "</p></div></section>"


def test_theme_intro_is_read_once_and_shortened():
    assert timetable.parse_intros(ROOM) == {"만찬": {"intro": "초대장이 도착했다.", "genre": "스릴러", "difficulty": 4.0}}
    calls = []

    def get(url):
        calls.append(url)
        if url.endswith("/room"):
            raise timetable.TimetableError("없음")
        return url, THEME_PAGE

    store = {"id": "x", "sync": {"kind": "eve", "base": "https://intro.example", "branch": "1"}}
    themes = [{"name": "잉카", "genre": "모험", "difficulty": None}, {"name": "없는 테마"}]
    out = timetable.add_intros(store, themes, get)
    assert len(out[0]["intro"]) == timetable.INTRO_LENGTH + 1 and out[0]["difficulty"] == 4 and out[0]["genre"] == "모험" and "intro" not in out[1]
    timetable.add_intros(store, themes, get)
    assert len(calls) == 2
    assert timetable.add_intros({"id": "y", "sync": None}, themes, get) == themes


def test_times_are_read_from_free_text():
    assert timetable.read_times("10:30, 12시 오후 1시 반 / 21시 5분") == (["10:30", "12:00", "13:30", "21:05"], [])
    assert timetable.read_times("10:30, 나중에") == (["10:30"], ["나중에"]) and timetable.read_times("25:00")[1]


def test_manual_timetable_fills_only_unread_days():
    store = {"id": "s", "name": "매장"}
    theme = {"id": "t", "name": "가", "duration_min": 60, "time_slots": ["10:00"], "time_slots_by_date": {"d1": ["10:00"], "d2": ["10:00"]}, "slot_source": {"d1": {"kind": "live"}, "d2": {"kind": "saved"}}}
    entry = {"name": "가", "duration_min": 70, "genre": None, "times": {"*": ["12:00"]}}
    out = timetable.apply_manual(store, [theme], {"t": entry, "n": {**entry, "name": "나"}}, ["d1", "d2"])
    assert out[0]["time_slots_by_date"] == {"d1": ["10:00"], "d2": ["12:00"]} and out[0]["duration_min"] == 60
    assert out[1]["id"] == "n" and out[1]["duration_min"] == 70 and out[1]["slot_source"]["d1"] == {"kind": "manual"}


# --------------------------------------------------------------------------- 사진
def photo(fmt="PNG", size=(3000, 1000)):
    import io

    from PIL import Image

    out = io.BytesIO()
    Image.new("RGB", size, "white").save(out, fmt)
    return out.getvalue()


def test_photo_is_checked_and_shrunk(monkeypatch):
    import io

    from PIL import Image

    from ai import client, read_photo

    small = Image.open(io.BytesIO(read_photo.shrink(photo())))
    assert small.format == "JPEG" and small.width == read_photo.SIDE
    for bad in (b"<svg/>", photo("GIF"), b"x" * (read_photo.MAX_BYTES + 1)):
        with pytest.raises(client.AIError):
            read_photo.shrink(bad)
    seen = {}

    def fake(prompt, system, schema, key, model=None, image=None):
        seen["image"] = image
        return {"themes": [
            {"name": " 만찬 ", "duration_min": 60, "genre": "스릴러", "open_times": ["12:20", "9:05", "25:00", "14:40"], "closed_times": ["14:40"]},
            {"name": "", "duration_min": 60, "genre": None, "open_times": ["12:00"], "closed_times": []},
            {"name": "시각 없음", "duration_min": 9999, "genre": None, "open_times": [], "closed_times": []},
        ]}

    monkeypatch.setattr(client, "generate_json", fake)
    assert read_photo.read(photo(), "key") == [{"name": "만찬", "duration_min": 60, "genre": "스릴러", "times": ["09:05", "12:20"], "closed": ["14:40"]}]
    assert seen["image"][:2] == b"\xff\xd8"
