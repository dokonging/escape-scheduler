"""신비웹 예약 화면 읽기. 실제 사이트의 뼈대를 줄여서 만든 가짜 페이지를 쓴다."""

from __future__ import annotations

import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import sinbi  # noqa: E402
import sites  # noqa: E402
import timetable  # noqa: E402

LINK = "home.php?go=rev.make.input&rev_days=2027-01-05&theme_time_num=1"
# 이룸에이트, 레전드이스케이프 모양
CLASSIC = """<title>예시</title><ul class=gnb><li><a href="home.php?go=rev.make">예약하기</a></li></ul><form>
<input name=rev_days value='{day}'><select name=s_zizum><option value="2" selected>이천점</option></select><input type=hidden name=go value=rev.make></form>{themes}"""
BOX = """<div class="theme_box"><div class="theme_Title"><h3 class="h3_theme">{name}</h3><span class="level">난이도 : <img src="../images/board/ico_level.png"><img src="../images/board/ico_level.png"></span>
<span>추천인원 : 2~5명 &nbsp; 시간 : 75분</span></div><ul class="reserve_Time"><li><a class="end"><span class="time">9:55 </span><span>예약마감</span></a></li>
<li><a href="%s"><span class="time">13:05 </span><span>예약가능</span></a></li></ul></div>""" % LINK
# 둠이스케이프 모양: 클래스 이름이 다르고, 예약이 안 열린 날에도 테마 상자는 나온다
DOOM = """<input name="rev_days" value="2027-01-05"><select name="s_zizum"><option value="1">1호점</option><option value="3" selected>DTH점(부평)</option></select><script>go=rev.make</script>
<div class=info_box><div class=tit><p class=name>나폴리탄</p><p class=num>1호점</p></div><div class=list><p>장르 : 공포</p></div><div class=list><p>플레이시간 : 70</p></div><div class=list><p>인원 : 2~5명</p></div>
<div class=time><ul><li><a><span>11:00</span><span>예약마감</span></a></li><li class=on><a href="%s"><span>23:00</span><span>예약가능</span></a></li></ul></div></div>
<div class=info_box><div class=tit><p class=name>쉬는테마</p></div><p>인원 : 2~4명</p>예약가능일이 아닙니다</div>""" % LINK
# 비트포비아 던전 모양: 지점이 링크이고 소요시간이 없다
DUNGEON = """<a href="home.php?go=rev.main&s_zizum=3&rev_days=2027-01-05">홍대던전</a><a href="home.php?go=rev.main&s_zizum=5&rev_days=2027-01-05">홍대던전Ⅲ</a>
<form><input name=rev_days value=2027-01-05><input type=hidden name=s_zizum value=3><input type=hidden name=go value=rev.main></form>
<div class=box><div class=img_box><p class=tit>사라진 보물 : 대저택의 비밀</p></div><div class=time_box><ul><li class="dead sale"><a><span>SALE</span>12:00</a></li><li><a href="home.php?go=rev.make&crypt_data=a">22:40</a></li></ul></div></div>
<div class=box><p class=tit>둘째</p><ul><li><a>12:10</a></li></ul></div>"""


def test_three_designs_are_read_with_one_parser():
    page = sinbi.parse(CLASSIC.format(day="2027-01-05", themes=BOX.format(name="고인 (미스터리)") + BOX.format(name="미녀와야수 ()")))
    first, second = page["themes"]
    assert (page["date"], page["branch"], page["branches"]) == ("2027-01-05", "2", [{"id": "2", "name": "이천점"}])
    assert (first["name"], first["genre"], first["duration_min"], first["min_players"], first["max_players"], first["difficulty"]) == ("고인", "미스터리", 75, 2, 5, 2.0)
    assert first["slots"] == [{"time": "09:55", "available": False}, {"time": "13:05", "available": True}] and (second["name"], second["genre"]) == ("미녀와야수", None)

    page = sinbi.parse(DOOM)
    assert [(t["name"], t["genre"], t["duration_min"], len(t["slots"])) for t in page["themes"]] == [("나폴리탄", "공포", 70, 2)] and page["branch"] == "3"

    page = sinbi.parse(DUNGEON)
    assert [(t["name"], t["duration_min"], [s["available"] for s in t["slots"]]) for t in page["themes"]] == [("사라진 보물 : 대저택의 비밀", None, [False, True]), ("둘째", None, [False])]
    assert page["branch"] == "3" and [b["id"] for b in page["branches"]] == ["3", "5"]


def test_site_is_connected_from_its_front_page():
    pages = {
        "https://shop.example/": "<title>예시 이스케이프</title><a href='/layout/res/home.php?go=rev.guide'>예약안내</a><a href='/layout/res/home.php?go=rev.make'>RESERVATION</a>",
        "https://shop.example/layout/res/home.php?go=rev.make": CLASSIC.format(day="2027-01-01", themes=BOX.format(name="고인 (미스터리)")),
    }
    asked = []

    def get(url):
        asked.append(url)
        if url in pages:
            return url, pages[url]
        day = url.split("rev_days=")[1]
        return url, CLASSIC.format(day=day, themes=BOX.format(name="고인 (미스터리)") if day <= "2027-01-08" else "예약가능일이 아닙니다")

    found = timetable.inspect_url("https://shop.example/", get)
    assert (found["kind"], found["go"], found["path"]) == ("sinbi", "rev.make", "/layout/res/home.php")
    sync = timetable.make_sync(found, sites.pick_branch("예시 이스케이프 이천점", found["branches"]))
    assert timetable.booking_url(sync) == "https://shop.example/layout/res/home.php?go=rev.make&s_zizum=2" and timetable.is_live({"sync": sync})
    day = timetable.fetch_eve(sync, date(2027, 1, 5), date(2027, 1, 1), get)
    assert day["kind"] == "live" and asked[-1].endswith("&rev_days=2027-01-05")
    assert timetable.fetch_eve(sync, date(2027, 1, 12), date(2027, 1, 1), get)["source_date"] == "2027-01-05"   # 안 열린 날은 같은 요일


def test_branch_is_chosen_from_the_store_name():
    dungeon = sinbi.parse(DUNGEON)["branches"]
    assert sites.pick_branch("비트포비아 홍대던전", dungeon) == "3" and sites.pick_branch("비트포비아 홍대던전3", dungeon) == "5"
    doom = sinbi.parse(DOOM)["branches"]
    assert sites.pick_branch("둠이스케이프 부평점", doom) == "3" and sites.pick_branch("둠이스케이프", doom) is None


def test_other_pages_are_not_mistaken():
    assert not sinbi.is_page("<a href='home.php?go=rev.make'>예약</a>") and not sinbi.is_page("<input name=rev_days>")
