"""app.py 화면 스모크 테스트 (AppTest). 매장 사이트와 AI 는 가짜로 바꿔 네트워크를 쓰지 않는다."""

from __future__ import annotations

import json
import shutil
import sys
from datetime import date, time
from pathlib import Path

import pytest

streamlit = pytest.importorskip("streamlit")
from streamlit.testing.v1 import AppTest  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import timetable  # noqa: E402

APP = str(ROOT / "app.py")
SEED = json.loads((ROOT / "data" / "themes.json").read_text(encoding="utf-8"))


def fake_eve(sync, target, today, get=None):
    """시드 매장은 저장된 시간표 그대로, 그 밖의 매장은 테마 1개를 돌려주는 가짜 조회."""
    store = next((s for s in SEED["stores"] if (s.get("sync") or {}) == sync), None)
    themes = [t for t in SEED["themes"] if store and t["store_id"] == store["id"]] or [{"name": "<script>x</script>", "duration_min": 60, "time_slots": ["12:00"]}]
    return {
        "date": target.isoformat(),
        "source_date": "2027-01-07",
        "kind": "reference",
        "themes": [
            {"ext_id": None, "name": t["name"], "genre": None, "duration_min": t["duration_min"], "min_players": 2, "max_players": 6, "fear_level": None, "difficulty": None, "slots": [{"time": s, "available": True} for s in t["time_slots"]]}
            for t in themes
        ],
    }


@pytest.fixture(autouse=True)
def data_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    d = tmp_path / "data"
    shutil.copytree(ROOT / "data", d)
    (d / "submissions.json").write_text("[]", encoding="utf-8")
    monkeypatch.setenv("ESCAPE_SCHEDULER_DATA_DIR", str(d))
    monkeypatch.setattr(timetable, "fetch_eve", fake_eve)
    timetable._cache.clear()
    streamlit.cache_resource.clear()
    yield d
    timetable._cache.clear()
    streamlit.cache_resource.clear()


def run(at: AppTest) -> AppTest:
    at.run()
    assert not at.exception, [e.value for e in at.exception]
    return at


def start(kind: str = "1박 2일", style: str = "tight", **secrets: str) -> AppTest:
    at = AppTest.from_file(APP, default_timeout=60)
    for k, v in secrets.items():
        at.secrets[k] = v
    run(at)
    at.radio(key="trip_kind").set_value(kind)
    run(at)
    at.date_input(key="trip_start").set_value(date(2027, 1, 21))
    at.radio(key="trip_style").set_value(style)
    run(at)
    at.button(key="trip_next").click()
    return run(at)


def ask(at: AppTest, text: str, confirm: bool = True) -> AppTest:
    at.text_area(key="ask_text").set_value(text)
    next(b for b in at.button if "조건으로 바꾸기" in b.label).click()
    run(at)
    if confirm:
        at.button(key="ai_confirm").click()
        run(at)
    return at


SEVEN = "대구에서 루나빌리지, 접견, 만찬, 오모테나시, 춘단화, 잉카, 펭귄키우기 하고 싶어"


def test_schedule_comes_first_and_example_is_gone():
    at = run(AppTest.from_file(APP, default_timeout=60))
    assert any("언제 가세요" in s.value for s in at.subheader)
    assert not any("매장에서 고르기" in s.value for s in at.subheader)
    assert not any("예시" in b.label for b in at.button)


def test_natural_request_to_plans():
    at = ask(start(), SEVEN + ". 잉카는 둘째 날에, 2명", confirm=False)
    assert any("이렇게 이해했어요" in m.value for m in at.markdown)
    assert at.session_state["cart"] == {} and at.session_state["result"] is None   # 확인 전에는 그대로
    at.button(key="ai_confirm").click()
    run(at)
    assert len(at.session_state["cart"]) == 7 and at.session_state["cart"]["earth_inca"]["day"] == 2
    at.button(key="run_btn").click()
    run(at)
    assert [e.value for e in at.error] == []
    assert any(s.value == "🏆 추천 플랜 3개" for s in at.subheader)
    assert len([m for m in at.markdown if "모두 지킨 일정입니다" in m.value]) == 3
    assert len([m for m in at.markdown if "<b>462,000원</b>" in m.value]) == 3
    opens = [m.value for m in at.markdown if 'class="es-open"' in m.value and "1/21(목) " in m.value and "예약 오픈" not in m.value]
    assert opens and any("1/7(목) 00:00" in v for v in opens)
    assert any("같은 요일 시간표" in i.value for i in at.info)


def test_region_store_theme_click_flow():
    at = start("당일치기")
    at.session_state["region"] = "대구"
    run(at)
    at.button(key="store_earth_escape_daegu").click()
    run(at)
    assert any("1/7(목) 기준" in m.value for m in at.markdown)
    at.button(key="add_earth_inca").click()
    run(at)
    assert list(at.session_state["cart"]) == ["earth_inca"]
    at.button(key="del_earth_inca").click()
    run(at)
    assert at.session_state["cart"] == {}


def test_day_window_limits_and_overnight_end():
    at = run(AppTest.from_file(APP, default_timeout=60))
    at.date_input(key="trip_start").set_value(date(2027, 1, 21))
    at.checkbox(key="free_0").uncheck()
    run(at)
    at.time_input(key="start_0").set_value(time(18, 0))
    at.time_input(key="end_0").set_value(time(0, 30))
    at.button(key="trip_next").click()
    run(at)
    ask(at, "대구 접견 만찬")
    at.button(key="run_btn").click()
    run(at)
    days = at.session_state["result"]["plans"][0]["days"]
    assert days[0]["earliest"] == "18:00" and days[0]["latest_min"] == 24 * 60 + 30
    assert all(b["start_min"] >= 18 * 60 for b in days[0]["themes"])


def test_relaxed_style_spreads_themes():
    at = ask(start(style="relaxed"), "대구 접견, 만찬, 잉카, 펭귄키우기")
    at.button(key="run_btn").click()
    run(at)
    for plan in at.session_state["result"]["plans"]:
        assert [d["theme_count"] for d in plan["days"]] == [2, 2] and plan["_violations"] == []


def test_store_url_registration_and_approval(data_dir: Path, monkeypatch: pytest.MonkeyPatch):
    found = {"kind": "eve", "name": "새방탈출", "base": "https://new.example", "url": "https://new.example/reservation", "branch": None, "branches": [{"id": "3", "name": "대구점"}]}
    monkeypatch.setattr(timetable, "inspect_url", lambda url: dict(found))
    at = start("당일치기", ADMIN_PASSWORD="testpw")
    at.text_input(key="store_query").set_value("https://new.example")
    next(b for b in at.button if "찾아서 추가" in b.label).click()
    run(at)
    at.button(key="store_add").click()
    run(at)
    assert at.session_state["region"] == "대구"
    rendered = [m.value for m in at.markdown if 'class="es"' in m.value]
    assert any("&lt;script&gt;" in v for v in rendered) and not any("<script" in v for v in rendered)
    sub = json.loads((data_dir / "submissions.json").read_text(encoding="utf-8"))[0]
    assert sub["payload"]["type"] == "store" and len(sub["payload"]["themes"]) == 1

    next(t for t in at.text_input if t.label == "운영진 비밀번호").input("testpw")
    at.button(key="admin_login").click()
    run(at)
    at.button(key=f"approve_{sub['id']}").click()
    run(at)
    stores = json.loads((data_dir / "themes.json").read_text(encoding="utf-8"))["stores"]
    assert any(s["name"] == "새방탈출 대구점" and s["sync"]["branch"] == "3" for s in stores)


def test_name_only_without_ai_goes_to_admin(data_dir: Path):
    at = start("당일치기")
    at.text_input(key="store_query").set_value("없는 방탈출")
    next(b for b in at.button if "찾아서 추가" in b.label).click()
    run(at)
    assert any("운영진에게 전달" in w.value for w in at.warning)
    assert json.loads((data_dir / "submissions.json").read_text(encoding="utf-8"))[0]["payload"]["name"] == "없는 방탈출"


def test_admin_korean_password_and_placeholder_lock():
    at = AppTest.from_file(APP, default_timeout=60)
    at.secrets["ADMIN_PASSWORD"] = "change-me"
    run(at)
    assert not any(t.label == "운영진 비밀번호" for t in at.text_input)
    at = AppTest.from_file(APP, default_timeout=60)
    at.secrets["ADMIN_PASSWORD"] = "testpw"
    run(at)
    next(t for t in at.text_input if t.label == "운영진 비밀번호").input("틀린비밀번호")
    at.button(key="admin_login").click()
    run(at)
    assert any("비밀번호가 맞지 않습니다" in e.value for e in at.error)
