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

import pace  # noqa: E402
import storage  # noqa: E402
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

    def offline(url):
        raise timetable.TimetableError("테스트에서는 접속하지 않는다")

    monkeypatch.setattr(timetable, "fetch_page", offline)
    timetable._cache.clear()
    streamlit.cache_resource.clear()
    yield d
    timetable._cache.clear()
    streamlit.cache_resource.clear()


def run(at: AppTest) -> AppTest:
    at.run()
    assert not at.exception, [e.value for e in at.exception]
    return at


def start(kind: str = "1박 2일", style: str = "tight", view: str = "chat", **secrets: str) -> AppTest:
    """'직접 고르기'로 날짜까지 정한 화면. view="pick" 이면 테마 고르기 화면에 머문다."""
    at = AppTest.from_file(APP, default_timeout=60)
    for k, v in secrets.items():
        at.secrets[k] = v
    run(at)
    at.button(key="open_manual").click()
    run(at)
    at.radio(key="trip_kind").set_value(kind)
    run(at)
    at.date_input(key="trip_start").set_value(date(2027, 1, 21))
    at.radio(key="trip_style").set_value(style)
    run(at)
    at.button(key="trip_next").click()
    run(at)
    if view == "chat":
        at.button(key="back_chat").click()
        run(at)
    return at


def ask(at: AppTest, text: str, confirm: bool = True) -> AppTest:
    at.text_area(key="chat_text").set_value(text)
    next(b for b in at.button if b.label in ("✨ 이대로 일정 짜기", "💬 보내기")).click()
    run(at)
    if confirm:
        at.button(key="ai_confirm").click()
        run(at)
    return at


def has_button(at: AppTest, key: str) -> bool:
    return any(b.key == key for b in at.button)


def bubbles(at: AppTest) -> list[tuple[str, str]]:
    """말풍선 [("bot" 또는 "me", HTML)]"""
    return [("me" if "es-msg me" in m.value else "bot", m.value) for m in at.markdown if m.value.startswith('<div class="es-msg')]


DG = "(서울이스케이프룸 대구 동성로점)"


def card(at: AppTest) -> dict[str, list[str]]:
    """조건 카드의 단추 글: {"changed": [...], "kept": [...], "themes": [...]}"""
    out: dict[str, list[str]] = {}

    def walk(node):
        proto = getattr(node, "proto", None)
        pop = getattr(proto, "popover", None)
        if pop is not None and pop.label:
            for group in ("changed", "kept", "themes"):
                if f"pop_{group}_" in proto.id:
                    out.setdefault(group, []).append(pop.label.replace("\\", ""))
        for child in getattr(node, "children", {}).values():
            walk(child)

    walk(at.main)
    return out


SEVEN = "1월 21일부터 1박 2일. 대구에서 루나빌리지, 접견, 만찬, 오모테나시, 춘단화, 잉카, 펭귄키우기 하고 싶어"


# --------------------------------------------------------------------------- 대화 화면
def test_first_screen_is_only_a_conversation():
    at = run(AppTest.from_file(APP, default_timeout=60))
    assert len(bubbles(at)) == 1 and bubbles(at)[0][0] == "bot" and "말씀해 주시면" in bubbles(at)[0][1]
    assert any(b.label == "✨ 이대로 일정 짜기" for b in at.button)
    assert not at.tabs and not at.radio and not any("매장" in b.label or "예시" in b.label for b in at.button)
    assert not any("검토 대기" in m.value for m in at.markdown)   # 데이터 현황은 관리자만 본다


def test_first_request_card_then_plan():
    at = ask(run(AppTest.from_file(APP, default_timeout=60)), SEVEN + ". 잉카는 둘째 날에, 2명", confirm=False)
    assert any("처음 입력받은 조건" in m.value for m in at.markdown)
    c = card(at)
    assert "📅 1/21(목)~1/22(금) 1박 2일" in c["changed"] and "➕ 잉카 (지구별방탈출 대구점) · 1/22(금)" in c["changed"]
    assert "🧭 이동수단 추천" in c["kept"] and "🏃 바쁜 일정 · 이동시간만 두고 이어서" in c["kept"]
    assert [who for who, _ in bubbles(at)] == ["bot", "me", "bot"]   # 도우미는 왼쪽, 나는 오른쪽
    assert at.session_state["trip"] is None and at.session_state["cart"] == {} and at.session_state["result"] is None   # 확인 전에는 그대로
    at.button(key="ai_confirm").click()
    run(at)
    assert len(at.session_state["cart"]) == 7 and at.session_state["cart"]["earth_inca"]["day"] == 2
    texts = [html for _, html in bubbles(at)]
    assert any("추천 플랜 3개를 찾았어요" in x for x in texts) and all(any(f"🏆 플랜 {n}<br>" in x for x in texts) for n in "ABC")
    assert not any("모두 지킨 일정입니다" in m.value for m in at.markdown)   # 단추를 누르기 전에는 자세한 일정이 없다
    at.button(key="detail_0").click()
    run(at)
    assert len([m for m in at.markdown if "모두 지킨 일정입니다" in m.value]) == 1
    assert len([m for m in at.markdown if "<b>462,000원</b>" in m.value]) == 1
    opens = [m.value for m in at.markdown if 'class="es-open"' in m.value and "1/21(목) " in m.value and "예약 오픈" not in m.value]
    assert opens and any("1/7(목) 00:00" in v for v in opens)
    # 계산한 뒤에는 매장 고르기 없이 담은 테마와 조건만 보인다
    assert has_button(at, "open_pick") and not any(b.key and b.key.startswith("store_") for b in at.button)
    assert len(card(at)["themes"]) == 7


def test_kept_condition_can_be_changed_by_clicking():
    at = ask(run(AppTest.from_file(APP, default_timeout=60)), "1월 21일 대구 접견 만찬", confirm=False)
    assert "👥 2명" in card(at)["kept"]
    at.number_input(key="ed_players").set_value(4)
    run(at)
    assert "👥 4명" in card(at)["changed"] and "👥 4명" not in card(at)["kept"]
    at.radio(key="ed_mode").set_value("taxi")
    run(at)
    at.selectbox(key="ed_length").set_value(2)
    run(at)
    assert at.radio(key="ed_day_seoul_manchan").value == ""   # 아무 날
    at.radio(key="ed_day_seoul_manchan").set_value("2027-01-22")
    run(at)
    at.radio(key="ed_day_seoul_gyeongyeon").set_value("2027-01-21")
    run(at)
    at.button(key="ai_confirm").click()
    run(at)
    assert at.session_state["opt_players"] == 4 and at.session_state["opt_mode"] == "taxi" and len(at.session_state["trip"]["days"]) == 2
    assert [b["name"] for b in at.session_state["result"]["plans"][0]["days"][1]["themes"]] == ["만찬"]
    # 이미 짠 일정에서 눌러 바꾸면 '바뀌는 조건'으로 올라가고, 원래 값으로 돌리면 사라진다
    at.radio(key="ed_style").set_value("relaxed")
    run(at)
    assert any("바뀌는 조건" in m.value for m in at.markdown) and card(at)["changed"] == ["🌿 여유로운 일정 · 옮길 때 넉넉히, 날짜별로 고르게"]
    at.radio(key="ed_style").set_value("tight")
    run(at)
    assert at.session_state["draft"] is None and at.session_state["result"]["ok"]


def test_time_can_be_changed_by_clicking():
    at = ask(run(AppTest.from_file(APP, default_timeout=60)), "1월 21일 대구 접견 만찬", confirm=False)
    day = "2027-01-21"
    at.checkbox(key=f"ed_free_{day}").uncheck()
    run(at)
    at.time_input(key=f"ed_start_{day}").set_value(time(18, 0))
    run(at)
    at.time_input(key=f"ed_end_{day}").set_value(time(18, 30))
    run(at)
    assert any("1시간 이상" in w.value for w in at.warning)
    at.time_input(key=f"ed_end_{day}").set_value(time(0, 30))
    run(at)
    assert "⏰ 18:00부터 다음 날 00:30까지" in card(at)["changed"]
    at.button(key="ai_confirm").click()
    run(at)
    days = at.session_state["result"]["plans"][0]["days"]
    assert days[0]["earliest"] == "18:00" and days[0]["latest_min"] == 24 * 60 + 30
    at.checkbox(key=f"ed_free_{day}").check()   # 다시 하루 종일로
    run(at)
    at.button(key="ai_confirm").click()
    run(at)
    assert at.session_state["trip"]["days"][0] == {"date": day, "start": None, "end": None}


def test_theme_can_be_removed_and_restored_by_clicking():
    at = ask(run(AppTest.from_file(APP, default_timeout=60)), "1월 21일 대구 접견 만찬")
    at.button(key="ed_toggle_seoul_manchan").click()
    run(at)
    assert card(at)["changed"] == [f"➖ 만찬 {DG} 빼기"] and "seoul_manchan" in at.session_state["cart"]
    at.button(key="ed_toggle_seoul_manchan").click()
    run(at)
    assert at.session_state["draft"] is None
    at.button(key="ed_toggle_seoul_manchan").click()
    run(at)
    at.button(key="ai_confirm").click()
    run(at)
    assert list(at.session_state["cart"]) == ["seoul_gyeongyeon"]


def test_follow_up_before_confirm_keeps_earlier_words_and_clicks():
    at = ask(run(AppTest.from_file(APP, default_timeout=60)), "1월 21일 대구 접견 만찬", confirm=False)
    at.number_input(key="ed_players").set_value(4)
    run(at)
    ask(at, "만찬은 빼고 택시로. 오후 2시부터", confirm=False)
    c = card(at)["changed"]
    assert {f"➕ 접견 {DG}", "👥 4명", "🚕 택시·자차", "⏰ 14:00부터"} <= set(c) and not any("만찬" in x for x in c)


def test_reset_starts_over():
    at = ask(run(AppTest.from_file(APP, default_timeout=60)), "1월 21일 대구 접견, 4명")
    at.button(key="reset").click()
    run(at)
    assert at.session_state["trip"] is None and at.session_state["cart"] == {} and at.session_state["opt_players"] == 2 and len(bubbles(at)) == 1
    assert not has_button(at, "reset")   # 처음 화면에는 나오지 않는다


def test_request_to_plan_is_not_refused(monkeypatch: pytest.MonkeyPatch):
    """담은 테마가 있으면 "입졸 시간표 짜줘"에 할 수 없다고 하거나 테마를 다시 묻지 않는다."""
    from ai import client

    wrong = {"trip_dates": ["2027-01-07"], "missing_info": ["입졸을 원하시는 테마가 무엇인가요?"], "unsupported_requests": ["입졸 시간표 짜기"]}
    monkeypatch.setattr(client, "generate_json", lambda *a, **k: wrong)
    at = give_sheet(run(AppTest.from_file(APP, default_timeout=60)), "대구", "플러스이스케이프 · 대구 > 동구", "처음테마 60분 14:00")
    take_sheet(at)
    ask(at, "당일치기로, 1월 7일 입졸 시간표 짜줘", confirm=False)
    last = at.session_state["chat"][-1]["text"]
    assert "할 수 없" not in last and "테마가 무엇" not in last and at.session_state["draft"]["trip_dates"] == ["2027-01-07"]
    at.button(key="ai_confirm").click()
    run(at)
    assert at.session_state["result"]["ok"]


def test_new_plan_after_result_keeps_given_timetable():
    at = give_sheet(start("당일치기"), "대구", "플러스이스케이프 · 대구 > 동구", "처음테마 60분 14:00")
    take_sheet(at)
    at.button(key="run_btn").click()
    run(at)
    assert at.session_state["result"]["ok"]
    at.button(key="reset_after_plan").click()
    run(at)
    assert not at.session_state["cart"] and at.session_state["result"] is None and len(bubbles(at)) == 1
    ask(at, "1월 22일 당일치기, 처음테마 하고 싶어")   # 넣어 둔 시간표는 다시 넣지 않아도 된다
    assert [c["name"] for c in at.session_state["cart"].values()] == ["처음테마"] and at.session_state["result"]["ok"]


# --------------------------------------------------------------------------- 직접 고르기
def test_region_area_store_theme_click_flow():
    at = start("당일치기", view="pick")
    at.session_state["region"] = "대구"
    run(at)
    assert has_button(at, "store_plus_escape")
    at.session_state["area"] = "동성로"
    run(at)
    assert has_button(at, "store_earth_escape_daegu") and not has_button(at, "store_plus_escape")
    at.button(key="store_earth_escape_daegu").click()
    run(at)
    assert any("1/7(목) 기준" in m.value for m in at.markdown)
    at.button(key="add_earth_inca").click()
    run(at)
    assert list(at.session_state["cart"]) == ["earth_inca"]
    at.button(key="pick_done").click()
    run(at)
    assert at.session_state["result"]["ok"] and at.session_state["view"] == "chat"
    assert any("같은 요일 시간표" in html for _, html in bubbles(at))


def test_day_window_on_manual_screen():
    at = run(AppTest.from_file(APP, default_timeout=60))
    at.button(key="open_manual").click()
    run(at)
    at.date_input(key="trip_start").set_value(date(2027, 1, 21))
    at.checkbox(key="free_0").uncheck()
    run(at)
    at.time_input(key="start_0").set_value(time(18, 0))
    at.time_input(key="end_0").set_value(time(0, 30))
    at.button(key="trip_next").click()
    run(at)
    assert at.session_state["trip"]["days"] == [{"date": "2027-01-21", "start": "18:00", "end": "00:30"}]


def test_relaxed_style_spreads_themes():
    at = ask(start(style="relaxed"), "대구 접견, 만찬, 잉카, 펭귄키우기")
    for plan in at.session_state["result"]["plans"]:
        assert [d["theme_count"] for d in plan["days"]] == [2, 2] and plan["_violations"] == []
        assert plan["max_per_day"] == 2 and (plan["min_move_rest_min"] is None or plan["min_move_rest_min"] >= pace.MOVE_REST)
    at.button(key="detail_0").click()
    run(at)
    assert any("여유로운 일정" in m.value and "하루 최대 2개" in m.value for m in at.markdown)


def test_early_finish_is_chosen_per_theme():
    at = ask(run(AppTest.from_file(APP, default_timeout=60)), "1월 21일 대구 접견 만찬", confirm=False)
    at.radio(key="ed_pace_seoul_manchan").set_value(10)
    run(at)
    assert f"➕ 만찬 {DG} · ⚡ 패기 10분" in card(at)["changed"] and f"➕ 접견 {DG}" in card(at)["changed"]
    at.button(key="ai_confirm").click()
    run(at)
    assert at.session_state["cart"]["seoul_manchan"]["pace"] == 10 and not at.session_state["cart"]["seoul_gyeongyeon"].get("pace")
    plan = at.session_state["result"]["plans"][0]
    assert plan["_violations"] == [] and all(b["end_min"] - b["start_min"] == 60 for b in plan["days"][0]["themes"])   # 화면에는 원래 시간
    ask(at, "만찬 패기 0분")   # AI 없이도 말로 되돌릴 수 있다
    assert at.session_state["cart"]["seoul_manchan"]["pace"] == 0


def test_mentioned_area_loads_its_stores(monkeypatch: pytest.MonkeyPatch):
    """홍대라고 말하면 홍대 매장만 읽고, 거기서 읽은 테마를 바로 담을 수 있다."""
    asked = []

    def fake(sync, target, today, get=None):
        asked.append(sync["base"])
        day = fake_eve(sync, target, today)
        day["themes"][0]["name"] = "홍대유령"
        return day

    monkeypatch.setattr(timetable, "fetch_eve", fake)
    at = ask(run(AppTest.from_file(APP, default_timeout=60)), "1월 21일 홍대에서 홍대유령 하고 싶어", confirm=False)
    areas = {next(s["area"] for s in SEED["stores"] if s["id"] == t["store_id"]) for t in at.session_state["known_themes"].values()}
    assert areas == {"홍대"} and asked and any("홍대유령" in x for x in card(at)["changed"])


# --------------------------------------------------------------------------- 매장 등록과 관리자
@pytest.fixture
def tables(monkeypatch: pytest.MonkeyPatch) -> dict:
    """표 편집 흉내: tables["표 key 앞부분"] = 줄 목록을 받아 고친 목록을 돌려주는 함수"""
    edits: dict = {}
    real = streamlit.data_editor

    def editor(data, **kwargs):
        out = [dict(r) for r in real(data, **kwargs)]
        for prefix, change in edits.items():
            if kwargs["key"].startswith(prefix):
                out = change(out)
        return out

    monkeypatch.setattr(streamlit, "data_editor", editor)
    return edits


def set_row(name: str, **values):
    """이름이 같은 줄의 칸을 바꾼다."""
    return lambda rows: [{**r, **values} if name in (r.get("매장"), r.get("테마"), r.get("지금 분류")) else r for r in rows]


def admin(at: AppTest, password: str = "testpw") -> AppTest:
    at.button(key="open_admin").click()
    run(at)
    next(t for t in at.text_input if t.label == "관리자 비밀번호").input(password)
    at.button(key="admin_login").click()
    return run(at)


def test_store_url_registration_and_approval(data_dir: Path, monkeypatch: pytest.MonkeyPatch):
    found = {"kind": "eve", "name": "새방탈출", "base": "https://new.example", "url": "https://new.example/reservation", "branch": None, "branches": [{"id": "3", "name": "대구점"}]}
    monkeypatch.setattr(timetable, "inspect_url", lambda url: dict(found))
    at = start("당일치기", view="pick", ADMIN_PASSWORD="testpw")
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

    at.button(key="back_chat").click()
    admin(run(at))
    at.button(key=f"approve_{sub['id']}").click()
    run(at)
    stores = json.loads((data_dir / "themes.json").read_text(encoding="utf-8"))["stores"]
    assert any(s["name"] == "새방탈출 대구점" and s["sync"]["branch"] == "3" for s in stores)


def test_name_only_without_ai_goes_to_admin(data_dir: Path):
    at = start("당일치기", view="pick")
    at.text_input(key="store_query").set_value("없는 방탈출")
    next(b for b in at.button if "찾아서 추가" in b.label).click()
    run(at)
    assert any("관리자에게 전달" in w.value for w in at.warning)
    assert json.loads((data_dir / "submissions.json").read_text(encoding="utf-8"))[0]["payload"]["name"] == "없는 방탈출"


def test_admin_edits_classes_in_a_table(data_dir: Path, tables: dict):
    at = AppTest.from_file(APP, default_timeout=60)
    at.secrets["ADMIN_PASSWORD"] = "testpw"
    admin(run(at))
    assert any("검토 대기" in m.value for m in at.markdown)
    # 이름 바꾸기 + 추가
    tables["class_table"] = lambda rows: set_row("서울 > 홍대", **{"세부 지역": "홍대입구"})(rows) + [{"큰 분류": " 서울 ", "세부 지역": "건대", "매장": None, "지금 분류": None}, {"큰 분류": "잘못된지역", "세부 지역": None, "매장": None, "지금 분류": float("nan")}]
    run(at)
    at.button(key="class_save").click()
    run(at)
    tables.clear()
    data = storage.LocalStorage(data_dir).dataset()
    assert data["regions"]["서울"] == ["홍대입구", "건대"] and data["regions"]["잘못된지역"] == []
    assert {x["area"] for x in data["stores"] if x["region"] == "서울"} == {"홍대입구"}
    # 잘못 등록한 지역과 매장이 있는 분류 삭제
    tables["class_table"] = lambda rows: [{**r, "🗑️": r["큰 분류"] == "잘못된지역"} for r in rows if r["지금 분류"] != "부산 > 서면"]   # 체크해서 지우기와 줄 지우기
    run(at)
    assert any("지운 분류에 있던 매장 1곳" in w.value for w in at.warning)
    at.button(key="class_save").click()
    run(at)
    tables.clear()
    data = storage.LocalStorage(data_dir).dataset()
    assert "잘못된지역" not in data["regions"] and "부산" not in data["regions"]
    assert next(x for x in data["stores"] if x["id"] == "seoul_escape_seomyeon")["region"] == "기타"


def test_admin_moves_daegu_under_gyeongsang(data_dir: Path, tables: dict):
    at = AppTest.from_file(APP, default_timeout=60)
    at.secrets["ADMIN_PASSWORD"] = "testpw"
    admin(run(at))
    assert not any("묶" in b.label for b in at.button)
    tables["class_table"] = lambda rows: [{**r, "큰 분류": "경상", "세부 지역": f"{r['큰 분류']} {r['세부 지역']}"} if r["큰 분류"] in ("대구", "부산") else r for r in rows]
    run(at)
    at.button(key="class_save").click()
    run(at)
    tables.clear()
    data = storage.LocalStorage(data_dir).dataset()
    assert set(data["regions"]) == {"경상", "서울"} and set(data["regions"]["경상"]) == {"대구 동구", "대구 동성로", "부산 서면"}
    # 매장 하나를 표에서 다른 분류로
    at.segmented_control(key="area_part").set_value("🏠 매장별")
    tables["store_class"] = set_row("리틀보이", 분류="경상 > 대구 동구")
    run(at)
    at.button(key="store_class_save").click()
    run(at)
    tables.clear()
    assert next(x for x in storage.LocalStorage(data_dir).dataset()["stores"] if x["id"] == "littleboy_daegu")["area"] == "대구 동구"
    # 이용자 화면: 경상 > 대구 동성로로 고르고, 대화에서는 여전히 '대구'라고 말해도 된다
    at = start(view="pick")
    at.session_state["region"], at.session_state["area"] = "경상", "대구 동성로"
    run(at)
    assert {b.key for b in at.button if b.key and b.key.startswith("store_")} == {"store_seoul_escape_daegu", "store_earth_escape_daegu"}
    at = ask(run(AppTest.from_file(APP, default_timeout=60)), "1월 21일 부산에서 접견 하고 싶어", confirm=False)
    assert any(t["store_id"] == "seoul_escape_seomyeon" for t in at.session_state["known_themes"].values())


def test_admin_korean_password_and_placeholder_lock():
    at = AppTest.from_file(APP, default_timeout=60)
    at.secrets["ADMIN_PASSWORD"] = "change-me"
    run(at)
    at.button(key="open_admin").click()
    run(at)
    assert not any(t.label == "관리자 비밀번호" for t in at.text_input)
    at = AppTest.from_file(APP, default_timeout=60)
    at.secrets["ADMIN_PASSWORD"] = "testpw"
    admin(run(at), "틀린비밀번호")
    assert any("비밀번호가 맞지 않습니다" in e.value for e in at.error)
    assert not any("검토 대기" in m.value for m in at.markdown)


# --------------------------------------------------------------------------- 뒤로가기와 플랜 펼치기
def test_screens_have_their_own_address_so_back_works():
    at = run(AppTest.from_file(APP, default_timeout=60))
    assert "view" not in at.query_params
    at.button(key="open_manual").click()
    run(at)
    assert "trip" in at.query_params["view"]
    at = ask(run(AppTest.from_file(APP, default_timeout=60)), "1월 21일 대구 접견 만찬")
    at.button(key="open_pick").click()
    run(at)
    assert "pick" in at.query_params["view"] and has_button(at, "back_chat")
    del at.query_params["view"]   # 휴대폰의 뒤로가기는 주소를 되돌린다
    run(at)
    assert at.session_state["view"] == "chat" and len(at.session_state["cart"]) == 2 and at.session_state["result"]["ok"]


def test_plan_opens_on_click_and_becomes_the_base():
    at = ask(run(AppTest.from_file(APP, default_timeout=60)), SEVEN)
    details = lambda: len([m for m in at.markdown if "모두 지킨 일정입니다" in m.value])  # noqa: E731
    assert details() == 0
    at.button(key="detail_1").click()
    run(at)
    assert details() == 1 and at.session_state["base_plan"] == 1 and any("플랜 B 기준으로" in c.value for c in at.caption)
    at.button(key="detail_1").click()
    run(at)
    assert details() == 0
    ask(at, "만찬 빼 줘")   # 다시 계산하면 지난 결과의 단추는 사라진다
    assert sum("지난 결과" in html for _, html in bubbles(at)) == 1 and at.session_state["base_plan"] == 0


# --------------------------------------------------------------------------- 검색, 비울 시간, 직접 입력
def test_search_finds_themes_and_stores():
    at = start("당일치기", view="pick")
    at.text_input(key="pick_query").set_value("동성로 접견")
    run(at)
    at.button(key="find_add_seoul_gyeongyeon").click()
    run(at)
    assert list(at.session_state["cart"]) == ["seoul_gyeongyeon"]
    at.text_input(key="pick_query").set_value("홍대")
    run(at)
    assert has_button(at, "store_seoul_escape_hongdae") and not has_button(at, "store_plus_escape")
    at.text_input(key="pick_query").set_value("<b>없는곳")
    run(at)
    assert any("찾지 못했습니다" in i.value for i in at.info)
    at.button(key="search_more").click()   # 누를 때만 나머지 매장을 읽는다
    run(at)
    assert at.session_state["known_themes"] and not has_button(at, "search_more")


def test_busy_time_on_card_and_in_plan():
    at = ask(run(AppTest.from_file(APP, default_timeout=60)), "1월 21일 대구 접견 만찬 잉카", confirm=False)
    day = "2027-01-21"
    at.time_input(key=f"busy_from_{day}").set_value(time(14, 0))
    at.time_input(key=f"busy_to_{day}").set_value(time(15, 30))
    at.button(key=f"busy_add_{day}").click()
    run(at)
    assert "⏰ 하루 종일 · 🚫 14:00~15:30 비움" in card(at)["changed"]
    at.button(key="ai_confirm").click()
    run(at)
    assert at.session_state["trip"]["days"][0]["busy"] == [[840, 930]] and at.session_state["result"]["ok"]
    for plan in at.session_state["result"]["plans"]:
        assert plan["_violations"] == [] and all(b["end_min"] <= 840 or b["start_min"] >= 930 for b in plan["days"][0]["themes"])
    at.button(key="detail_0").click()
    run(at)
    assert any("비워 둔 시간" in m.value for m in at.markdown) and any("이동시간 출처" in c.value for c in at.caption) == bool(at.session_state["result"]["plans"][0]["moves"])
    at.button(key=f"busy_del_{day}_0").click()
    run(at)
    assert card(at)["changed"] == ["⏰ 하루 종일"]


def test_unreadable_store_takes_typed_timetable(data_dir: Path):
    at = start("당일치기", view="pick", ADMIN_PASSWORD="testpw")
    at.text_input(key="store_query").set_value("수기방탈출 대구점")
    next(b for b in at.button if "찾아서 추가" in b.label).click()
    run(at)
    at.button(key="manual_store_add").click()
    run(at)
    sid = at.session_state["open_store"]
    assert any("직접 입력" in b.label for b in at.button if b.key == f"store_{sid}") and any("실시간 시간표를 읽어 올 수 없습니다" in i.value for i in at.info)
    field = lambda kind, name: next(x for x in getattr(at, kind) if x.key.startswith(name))  # noqa: E731
    save = lambda: (next(b for b in at.button if "시간표 저장" in b.label).click(), run(at))  # noqa: E731
    field("text_input", "m_name_").set_value("유령의 집")
    field("text_input", "m_times_").set_value("10:30, 오후 1시")
    save()
    assert any("몇 분짜리" in w.value for w in at.warning) and not at.session_state["manual"]
    field("number_input", "m_min_").set_value(60)
    field("checkbox", "manual_share_").check()
    save()
    tid = next(iter(at.session_state["manual"][sid]))
    assert any("✍️ 직접 입력" in m.value and "10:30, 13:00" in m.value for m in at.markdown)
    at.button(key=f"add_{tid}").click()
    run(at)
    at.button(key="pick_done").click()
    run(at)
    assert at.session_state["result"]["ok"] and at.session_state["result"]["plans"][0]["days"][0]["themes"][0]["start_label"] == "10:30"
    subs = json.loads((data_dir / "submissions.json").read_text(encoding="utf-8"))
    sub = next(x for x in subs if x["payload"].get("themes"))
    admin(at)
    at.button(key=f"approve_{sub['id']}").click()
    run(at)
    saved = json.loads((data_dir / "themes.json").read_text(encoding="utf-8"))
    assert any(t["id"] == tid and t["time_slots"] == ["10:30", "13:00"] for t in saved["themes"]) and any(x["id"] == sid for x in saved["stores"])


def test_photo_rows_fill_the_form_for_review():
    at = start("당일치기", view="pick")
    at.session_state["manual_rows"] = {"plus_escape": [{"name": "루나빌리지", "duration_min": None, "genre": None, "times": ["11:00"], "closed": []}]}
    at.session_state["region"], at.session_state["open_store"] = "대구", "plus_escape"
    run(at)
    assert next(x for x in at.text_input if x.key.startswith("m_times_")).value == "11:00" and not at.session_state["manual"]   # 저장 전에는 쓰지 않는다
    next(b for b in at.button if "시간표 저장" in b.label).click()
    run(at)
    assert at.session_state["manual"]["plus_escape"]["luna_village"]["times"] == {"*": ["11:00"]}


# --------------------------------------------------------------------------- 관리자 목록
def test_loaded_themes_are_listed_and_filled_by_admin(data_dir: Path, monkeypatch: pytest.MonkeyPatch, tables: dict):
    def fake(sync, target, today, get=None):
        day = fake_eve(sync, target, today)
        day.update(kind="live", source_date=target.isoformat(), themes=[{**day["themes"][0], "name": "홍대유령", "slots": [{"time": "12:00", "available": False}, {"time": "14:00", "available": True}]}])
        return day

    monkeypatch.setattr(timetable, "fetch_eve", fake)
    sid = "seoul_escape_hongdae"
    at = start("당일치기", view="pick", ADMIN_PASSWORD="testpw")
    at.session_state["region"], at.session_state["open_store"] = "서울", sid
    run(at)
    stored = lambda: next(t for t in json.loads((data_dir / "themes.json").read_text(encoding="utf-8"))["themes"] if t["name"] == "홍대유령")  # noqa: E731
    first = stored()
    assert first["price_unknown"] and first["open_rule_unknown"] and first["time_slots"] == ["12:00", "14:00"]   # 마감된 시각도 시간표에는 남긴다
    at.button(key=f"add_{first['id']}").click()
    run(at)
    at.button(key="pick_done").click()
    run(at)
    assert any("비용 미확인" in html for _, html in bubbles(at)) and not any("0원" in html for _, html in bubbles(at))

    admin(at)
    at.button(key=f"cat_{sid}").click()
    run(at)
    tables["ct_table"] = set_row("홍대유령", **{"1인 가격": 26000.0, "인원별 총액": "3인 69,000"})
    at.number_input(key=f"ct_days_{sid}").set_value(7)
    at.time_input(key=f"ct_clock_{sid}").set_value(time(0, 0))
    save = lambda: (next(b for b in at.button if "테마 정보 저장" in b.label).click(), run(at))  # noqa: E731
    save()
    tables.clear()
    t = stored()
    assert (t["price_per_person"], t["price_table"], t["price_unknown"]) == (26000, {"3": 69000}, False)
    assert t["open_rule"] == {"days_before": 7, "time": "00:00"} and not t["open_rule_unknown"] and t["checked_at"]

    at.button(key="back_main").click()   # 다시 읽어도 관리자가 넣은 값이 남고 비용이 나온다
    run(at)
    at.button(key="run_btn").click()
    run(at)
    plan = at.session_state["result"]["plans"][0]
    assert plan["total_cost"] == 52000 and not plan["open_timeline"][0].get("rule_unknown")

    at.button(key="open_admin").click()
    run(at)
    tables["ct_table"] = set_row("홍대유령", 숨기기=True)
    save()
    assert stored()["hidden"]
    at = start("당일치기", view="pick")
    at.text_input(key="pick_query").set_value("홍대유령")
    run(at)
    assert not has_button(at, f"find_add_{first['id']}")


def test_admin_edits_store_info(data_dir: Path):
    at = AppTest.from_file(APP, default_timeout=60)
    at.secrets["ADMIN_PASSWORD"] = "testpw"
    admin(run(at))
    at.text_input(key="catalog_query").set_value("동성로 접견")   # 테마 이름으로도 찾는다
    run(at)
    assert [b.key for b in at.button if b.key and b.key.startswith("cat_")] == ["cat_seoul_escape_daegu"] and not any("cs_name" in (t.key or "") for t in at.text_input)
    at.button(key="cat_seoul_escape_daegu").click()
    run(at)
    at.text_input(key="cs_address_seoul_escape_daegu").set_value("대구 중구 새주소 1")
    next(b for b in at.button if "매장 정보 저장" in b.label).click()
    run(at)
    store = next(s for s in storage.LocalStorage(data_dir).dataset()["stores"] if s["id"] == "seoul_escape_daegu")
    assert store["address"] == "대구 중구 새주소 1" and store["lat"] is None and store["name"] == "서울이스케이프룸 대구 동성로점"


def test_cost_is_unknown_only_when_every_price_is():
    from ai import agent

    make = lambda *p: {"total_cost": sum(p), "cost_breakdown": [{"total": x} for x in p]}  # noqa: E731
    assert [agent.cost_text(make(*p)) for p in ((0, 0), (50000, 0), (50000, 26000))] == ["미확인", "50,000원 + α", "76,000원"]


HIT = {"id": "77", "name": "비밀의 방 인천점", "category": "가정,생활 > 여가시설 > 방탈출카페", "address": "인천 부평구 1", "phone": "", "place_url": "http://place.map.kakao.com/77", "lat": 37.5, "lng": 126.7}


def test_admin_registers_region_and_store_from_kakao(data_dir: Path, monkeypatch: pytest.MonkeyPatch):
    import api_clients

    asked = []
    storage.LocalStorage(data_dir).save_regions({"인천": ["부평", "구월"]})
    monkeypatch.setattr(api_clients.KakaoLocalClient, "find_escape_rooms", lambda self, where, pages=3: asked.append(where) or [dict(HIT), {**HIT, "id": "78", "name": "플러스 이스케이프"}])
    at = AppTest.from_file(APP, default_timeout=60)
    at.secrets["ADMIN_PASSWORD"], at.secrets["KAKAO_REST_API_KEY"] = "testpw", "k"
    admin(run(at))
    at.segmented_control(key="area_part").set_value("🔎 찾기")
    run(at)
    at.selectbox(key="area_region").set_value("인천")
    run(at)
    at.session_state["place_area_인천"] = "부평"
    run(at)
    at.button(key="place_find").click()
    run(at)
    assert asked == ["인천 부평"] and has_button(at, "place_link_78")     # 이름이 같은 매장은 새로 등록하지 않고 연결한다
    at.button(key="place_add_77").click()     # 한 번 누르면 검색된 이름으로 바로 등록된다
    run(at)
    raw = (data_dir / "themes.json").read_text(encoding="utf-8")
    store = next(x for x in json.loads(raw)["stores"] if x.get("kakao_id") == "77")
    assert (store["name"], store["region"], store["area"], store["address"], store["lat"]) == ("비밀의 방 인천점", "인천", "부평", None, None)
    assert "부평구 1" not in raw and not has_button(at, "place_add_77")   # 주소와 좌표는 남기지 않는다
    # 매장·테마 탭에 펼쳐져 있어 나중에 고칠 수 있다
    sid = store["id"]
    at.text_input(key=f"cs_name_{sid}").set_value("비밀의방 인천")
    at.text_input(key=f"cs_address_{sid}").set_value("인천 어딘가 5")
    next(b for b in at.button if "매장 정보 저장" in b.label).click()
    run(at)
    fixed = next(x for x in storage.LocalStorage(data_dir).dataset()["stores"] if x["id"] == sid)
    assert fixed["name"] == "비밀의방 인천" and fixed["address"] == "인천 어딘가 5" and fixed["kakao_id"] == "77"
    at.button(key=f"cat_remove_{sid}").click()   # 잘못 등록했으면 지운다
    run(at)
    assert not any(x["id"] == sid for x in storage.LocalStorage(data_dir).dataset()["stores"]) and has_button(at, "place_add_77")
    at.button(key="place_link_78").click()
    run(at)
    assert json.loads((data_dir / "store_info.json").read_text(encoding="utf-8"))["plus_escape"]["kakao_id"] == "78"


def test_link_only_submission_can_be_registered(data_dir: Path, monkeypatch: pytest.MonkeyPatch):
    found = {"kind": "eve", "name": "새방탈출", "base": "https://new.example", "url": "https://new.example/reservation", "branch": None, "branches": [{"id": "3", "name": "대구점"}, {"id": "4", "name": "부산점"}]}
    monkeypatch.setattr(timetable, "inspect_url", lambda url: dict(found))
    storage.LocalStorage(data_dir).add_submission({"type": "store", "name": "https://new.example", "store_name": "x", "themes": []}, source_url="https://new.example")
    streamlit.cache_resource.clear()
    at = AppTest.from_file(APP, default_timeout=60)
    at.secrets["ADMIN_PASSWORD"] = "testpw"
    admin(run(at))
    sid = json.loads((data_dir / "submissions.json").read_text(encoding="utf-8"))[0]["id"]
    k = f"s{sid}"
    assert at.text_input(key=f"rp_url_{k}").value == "https://new.example" and at.text_input(key=f"rp_name_{k}").value == ""
    at.text_input(key=f"rp_name_{k}").set_value("새방탈출 신규점")
    at.selectbox(key=f"rp_region_{k}").set_value("부산")
    run(at)
    at.button(key=f"rp_save_{k}").click()
    run(at)
    assert any("지점이 여러 곳" in i.value for i in at.info)
    at.selectbox(key=f"rp_branch_{k}").select_index(1)
    run(at)
    at.button(key=f"rp_save_{k}").click()
    run(at)
    data = json.loads((data_dir / "themes.json").read_text(encoding="utf-8"))
    store = next(x for x in data["stores"] if x["name"] == "새방탈출 신규점")
    assert store["sync"] == {"kind": "eve", "base": "https://new.example", "branch": "4"} and any(t["store_id"] == store["id"] for t in data["themes"])
    assert json.loads((data_dir / "submissions.json").read_text(encoding="utf-8"))[0]["status"] == "approved"


def test_admin_registers_all_places_at_once_and_can_undo(data_dir: Path, monkeypatch: pytest.MonkeyPatch):
    import api_clients

    asked = []
    hits = [{**HIT, "id": str(i), "name": f"새방탈출 {i}호점"} for i in range(3)] + [{**HIT, "id": "9", "name": "리틀보이"}, {**HIT, "id": "10", "name": "이미 구월에 있음"}]
    store = storage.LocalStorage(data_dir)
    store.save_regions({"인천": ["부평", "구월"]})
    store.add_store({"id": "store_x", "name": "구월점", "region": "인천", "area": "구월", "kakao_id": "10"})
    monkeypatch.setattr(api_clients.KakaoLocalClient, "find_rest", lambda self, region, areas: asked.append((region, areas)) or [dict(h) for h in hits])
    at = AppTest.from_file(APP, default_timeout=60)
    at.secrets["ADMIN_PASSWORD"], at.secrets["KAKAO_REST_API_KEY"] = "testpw", "k"
    admin(run(at))
    at.segmented_control(key="area_part").set_value("🔎 찾기")
    run(at)
    at.selectbox(key="area_region").set_value("인천")
    at.session_state["place_area_인천"] = "기타"
    run(at)
    at.button(key="place_find").click()
    run(at)
    assert asked == [("인천", ["부평", "구월"])] and not has_button(at, "place_add_10")
    assert "3곳 모두 등록" in at.button(key="place_add_all").label      # 이름이 같은 리틀보이는 뺀다
    at.button(key="place_add_all").click()
    run(at)
    added = lambda: [x for x in storage.LocalStorage(data_dir).dataset()["stores"] if str(x["name"]).startswith("새방탈출")]  # noqa: E731
    assert len(added()) == 3 and all(x["region"] == "인천" and x["area"] == "기타" and x["address"] is None for x in added())
    assert not has_button(at, "place_add_all")
    at.button(key="place_undo").click()
    run(at)
    assert added() == [] and has_button(at, "place_add_all")


def admin_catalog(**secrets) -> AppTest:
    at = AppTest.from_file(APP, default_timeout=60)
    for name, value in {"ADMIN_PASSWORD": "testpw", **secrets}.items():
        at.secrets[name] = value
    return admin(run(at)) or at


def test_admin_filters_catalog_by_sub_area(data_dir: Path):
    storage.LocalStorage(data_dir).add_store({"id": "store_z", "name": "어딘가", "region": "대구"})
    at = admin_catalog()
    at.session_state["catalog_region"] = "대구"
    run(at)
    shown = lambda: {b.key for b in at.button if b.key and b.key.startswith("cat_")}  # noqa: E731
    assert len(shown()) == 5
    at.session_state["catalog_area_대구"] = "동구"
    run(at)
    assert shown() == {"cat_plus_escape"}
    at.session_state["catalog_area_대구"] = "기타"   # 세부 지역이 빈 매장은 기타로 보인다
    run(at)
    assert shown() == {"cat_store_z"}


def test_old_rest_names_are_shown_as_one(data_dir: Path, tables: dict):
    st_ = storage.LocalStorage(data_dir)
    st_.save_regions({"서울": ["홍대", "(기타)"]})
    st_.add_stores([{"id": "s1", "name": "예전기타", "region": "서울", "area": "(기타)"}, {"id": "s2", "name": "빈칸", "region": "서울", "area": None}])
    at = admin_catalog()
    at.session_state["catalog_region"] = "서울"
    at.session_state["catalog_area_서울"] = "기타"
    run(at)
    assert {b.key for b in at.button if b.key and b.key.startswith("cat_")} == {"cat_s1", "cat_s2"}


SHEET = "접견 75분 10:30, 12:00\n없던테마 60분 14:00, 오후 5시 30분"


def give_sheet(at: AppTest, region: str, store: str, text: str) -> AppTest:
    no = at.session_state["sheet_no"]
    assert not any(str(x.key).startswith("sheet_store_") for x in at.selectbox)   # 지역을 골라야 매장 칸이 나온다
    at.session_state[f"sheet_region_{no}"] = region
    run(at)
    assert all(f"· {region}" in o for o in at.selectbox(key=f"sheet_store_{no}_{region}").options)
    at.session_state[f"sheet_store_{no}_{region}"] = store
    run(at)
    at.text_area(key=f"sheet_text_{no}").set_value(text)
    run(at)
    at.button(key="sheet_read").click()
    return run(at)


def take_sheet(at: AppTest) -> AppTest:
    next(b for b in at.button if "체크한 테마 담기" in b.label).click()
    return run(at)


def test_chat_plans_with_given_timetable(monkeypatch: pytest.MonkeyPatch):
    """등록되지 않은 매장도 이용자가 준 시간표 그대로 계산한다(AI 없이)."""
    from streamlit.testing.v1 import element_tree

    def typed(self):   # AppTest 는 목록에 없는 값을 새로 적는 선택칸을 아직 흉내 내지 못한다
        ws = element_tree.WidgetState()
        ws.id = self.id
        if self.value is not None:
            ws.string_value = self.format_func(self.value)
        return ws

    monkeypatch.setattr(element_tree.Selectbox, "_widget_state", property(typed))
    at = give_sheet(run(AppTest.from_file(APP, default_timeout=60)), "서울", "처음보는방탈출 홍대점", SHEET)
    assert at.session_state["cart"] == {} and at.text_input(key="sheet_times_0_1").value == "14:00, 17:30"   # 확인하기 전에는 담지 않는다
    take_sheet(at)
    assert any("하나 이상 체크" in w.value for w in at.warning)
    at.checkbox(key="sheet_want_0_1").check()
    take_sheet(at)
    assert [c["name"] for c in at.session_state["cart"].values()] == ["없던테마"] and "언제 가시나요" in bubbles(at)[-1][1]
    ask(at, "1월 21일 당일치기")
    day = at.session_state["result"]["plans"][0]["days"][0]
    assert [t["theme_name"] if "theme_name" in t else t["name"] for t in day["themes"]] == ["없던테마"] and day["themes"][0]["start"] in ("14:00", "17:30")


def test_half_typed_name_is_matched_to_a_registered_store(monkeypatch: pytest.MonkeyPatch):
    from streamlit.testing.v1 import element_tree

    monkeypatch.setattr(element_tree.Selectbox, "_widget_state", property(lambda self: element_tree.WidgetState(id=self.id, **({"string_value": str(self.value)} if self.value is not None else {}))))
    at = give_sheet(run(AppTest.from_file(APP, default_timeout=60)), "대구", "플러스", SHEET)
    assert at.session_state["sheet"]["store_id"] == "plus_escape" and at.session_state["sheet"]["name"] == "플러스이스케이프"


def test_missing_theme_asks_for_its_timetable():
    at = start("당일치기")
    ask(at, "플러스이스케이프 없던테마 하고 싶어", confirm=False)
    at.session_state["chat"] = [{"role": "assistant", "text": "⚠️ '없던테마'은 찾지 못한 테마입니다."}]
    at.session_state["need_sheet"] = [{"store_id": None, "name": "없던테마"}]
    run(at)
    assert any("시간표가 필요한 테마: 없던테마" in i.value for i in at.info)
    give_sheet(at, "대구", "플러스이스케이프 · 대구 > 동구", SHEET)
    assert at.checkbox(key="sheet_want_0_1").value and not at.checkbox(key="sheet_want_0_0").value   # 찾던 테마만 미리 체크한다
    take_sheet(at)
    assert at.session_state["need_sheet"] == []
    at.button(key="run_btn").click()
    run(at)
    assert at.session_state["result"]["ok"]


def test_given_timetable_beats_another_days_timetable():
    at = give_sheet(start("당일치기"), "대구", "서울이스케이프룸 대구 동성로점 · 대구 > 동성로", "접견 75분 09:10")
    take_sheet(at)
    assert list(at.session_state["cart"]) and len(at.session_state["cart"]) == 1
    at.button(key="run_btn").click()
    run(at)
    assert "09:10" in json.dumps(at.session_state["result"]["plans"][0], ensure_ascii=False, default=str)


def test_closed_times_in_a_capture_are_kept(monkeypatch: pytest.MonkeyPatch):
    """예약이 열리기 전에는 다른 날 화면을 캡처하므로 마감된 시각도 시간표로 쓴다."""
    from ai import read_photo

    monkeypatch.setattr(read_photo, "read", lambda data, key, model=None: [{"name": "접견", "duration_min": 60, "genre": None, "times": ["13:00"], "closed": ["10:30", "11:45"]}])
    at = start("당일치기", GEMINI_API_KEY="fake")
    at.session_state["sheet_region_0"] = "대구"
    run(at)
    at.session_state["sheet_store_0_대구"] = "플러스이스케이프 · 대구 > 동구"
    run(at)
    at.file_uploader(key="sheet_files_0").upload("cap.png", b"x", "image/png")
    run(at)
    at.button(key="sheet_read").click()
    run(at)
    assert at.text_input(key="sheet_times_0_0").value == "10:30, 11:45, 13:00" and any("마감으로 표시된 시각 2개도" in x.value for x in at.success)


@pytest.mark.parametrize("rule", [{"days_before": 7, "time": "21:00", "url": "https://shop.example/guide"}, None])
def test_booking_open_time_is_told_only_when_found(rule, monkeypatch: pytest.MonkeyPatch):
    from ai import agent, client, find_open, read_site

    monkeypatch.setattr(client, "generate_json", lambda *a, **k: {})
    monkeypatch.setattr(agent, "respond", lambda *a, **k: "")
    monkeypatch.setattr(read_site, "collect", lambda url, get=None: "예약은 7일 전 21:00에 열립니다")
    monkeypatch.setattr(find_open, "find", lambda store, docs, key, model=None: rule)
    at = give_sheet(start("당일치기", GEMINI_API_KEY="fake"), "대구", "플러스이스케이프 · 대구 > 동구", "처음테마 60분 14:00")
    take_sheet(at)
    at.button(key="run_btn").click()
    run(at)
    told = [text for _, text in bubbles(at) if "예약 오픈 시간을 찾았어요" in text]
    assert at.session_state["open_found"] == {"plus_escape": rule} and len(told) == (1 if rule else 0)
    if rule:
        assert "1/14(목) 21:00 오픈 (방문 7일 전)" in told[0]
        at.button(key="detail_0").click()
        run(at)
        assert any("검색해서 찾은 오픈 시간" in m.value and "https://shop.example/guide" in m.value for m in at.markdown)


def test_theme_without_timetable_is_asked_for(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(timetable, "load_stores", lambda jobs, days, today: {s["id"]: ([], []) for s, _ in jobs})
    at = start("당일치기")
    ask(at, "루나빌리지 하고 싶어")
    assert at.session_state["need_sheet"] == [{"store_id": "plus_escape", "name": "루나빌리지"}]
    assert any("시간표 넣기" in text for _, text in bubbles(at)) and at.selectbox(key="sheet_store_1_대구").value == "플러스이스케이프 · 대구 > 동구"


def test_admin_loads_themes_of_registered_stores(data_dir: Path, tables: dict, monkeypatch: pytest.MonkeyPatch):
    st_ = storage.LocalStorage(data_dir)
    urls = {"자동": "https://auto.example/", "지점모름": "https://two.example/", "모르는곳": "https://etc.example/", "네이버": "https://naver.me/x"}
    st_.add_stores([{"id": f"s{i}", "name": n, "region": "경기", "area": "수원", "booking_url": u} for i, (n, u) in enumerate(urls.items())])
    live = {"kind": "sinbi", "name": "x", "path": "/layout/res/home.php", "go": "rev.make", "url": "", "branch": None}

    def inspect(url, get=None):
        assert "naver" not in url
        if "auto" in url:
            return {**live, "base": "https://auto.example", "branches": []}
        if "two" in url:
            return {**live, "base": "https://two.example", "branches": [{"id": "1", "name": "1호점"}, {"id": "2", "name": "2호점"}]}
        return {"kind": "text", "name": "x", "base": "", "url": url, "text": ""}

    def fetch(sync, target, today, get=None):
        items = [("매화", 65), ("시간없음", None)] if "auto" in sync["base"] else [("둘째", 60)]
        return {"date": target.isoformat(), "source_date": target.isoformat(), "kind": "live", "themes": [{"ext_id": None, "name": n, "genre": None, "duration_min": m, "min_players": 2, "max_players": 4, "fear_level": None, "difficulty": None, "slots": [{"time": "11:40", "available": False}, {"time": "13:05", "available": True}]} for n, m in items]}

    monkeypatch.setattr(timetable, "inspect_url", inspect)
    monkeypatch.setattr(timetable, "fetch_eve", fetch)
    at = admin_catalog()
    at.button(key="load_all").click()
    run(at)
    data = lambda: storage.LocalStorage(data_dir).dataset()  # noqa: E731
    mine = lambda: {t["name"]: t for t in data()["themes"] if t["store_id"] in ("s0", "s1")}  # noqa: E731
    assert set(mine()) == {"매화"} and mine()["매화"]["time_slots"] == ["11:40", "13:05"]
    assert next(x for x in data()["stores"] if x["id"] == "s0")["sync"]["kind"] == "sinbi"
    assert any("모르는곳" in m.value for m in at.markdown) and any("네이버" in c.value for c in at.caption)
    tables["load_table"] = set_row("시간없음", **{"소요(분)": 70})
    run(at)
    at.button(key="load_save").click()
    run(at)
    tables.clear()
    assert mine()["시간없음"]["duration_min"] == 70
    at.selectbox(key="load_branch_s1").set_value(1)
    run(at)
    at.button(key="load_branch_go_s1").click()
    run(at)
    assert "둘째" in mine() and next(x for x in data()["stores"] if x["id"] == "s1")["sync"]["branch"] == "2"


def test_admin_finds_sites_in_bulk(data_dir: Path, tables: dict, monkeypatch: pytest.MonkeyPatch):
    import sites

    st_ = storage.LocalStorage(data_dir)
    st_.add_stores([{"id": f"store_{i}", "name": n, "region": "서울", "area": "홍대"} for i, n in enumerate(["자동점", "일반점", "없는점"])])
    sync = {"kind": "eve", "base": "https://auto.example", "branch": "1"}
    answers = {"자동점": {"url": "https://auto.example/reservation?branch=1", "title": "자동", "sync": sync, "sure": True}, "일반점": {"url": "https://plain.example/", "title": "일반", "sync": None, "sure": False}}
    monkeypatch.setattr(sites, "find", lambda store, search, known=None, get=None: answers.get(store["name"]))
    at = admin_catalog(KAKAO_REST_API_KEY="k")
    at.button(key="site_find_all").click()
    run(at)
    assert "1곳" in at.button(key="site_save_all").label and any("못 찾은 매장 1곳: 없는점" in c.value for c in at.caption)   # 확실한 곳만 미리 고른다
    tables["site_table"] = set_row("일반점", 저장=True)
    run(at)
    at.button(key="site_save_all").click()
    run(at)
    tables.clear()
    data = storage.LocalStorage(data_dir).dataset()
    by_id = {x["id"]: x for x in data["stores"]}
    assert by_id["store_0"]["sync"] == sync and by_id["store_1"]["booking_url"] == "https://plain.example/" and not by_id["store_2"].get("booking_url")
    assert any(t["store_id"] == "store_0" for t in data["themes"]) and not any(t["store_id"] == "store_1" for t in data["themes"])


def test_admin_adds_themes_from_site_text_and_table(data_dir: Path, tables: dict, monkeypatch: pytest.MonkeyPatch):
    from ai import read_site

    st_ = storage.LocalStorage(data_dir)
    st_.add_stores([{"id": "store_a", "name": "사이트점", "region": "서울", "booking_url": "https://plain.example/"}, {"id": "store_n", "name": "네이버점", "region": "서울", "booking_url": "https://booking.naver.com/booking/12/bizes/3"}])
    row = {"name": "유령의 집", "duration_min": 60, "genre": "공포", "min_players": 2, "max_players": 4, "price": 25000, "times": ["10:30"]}
    monkeypatch.setattr(read_site, "read", lambda url, key, model=None: [dict(row), {**row, "name": "시각 없음", "times": []}])
    monkeypatch.setattr(read_site, "read_text", lambda text, key, model=None: [{**row, "times": ["12:00"], "genre": None}])
    at = admin_catalog(GEMINI_API_KEY="k")
    at.button(key="cat_store_a").click()
    run(at)
    at.button(key="add_site_store_a").click()
    run(at)
    assert any("테마 2개를 읽었습니다" in x.value and "찾지 못한 테마가 1개" in x.value for x in at.success)
    assert not any(t["store_id"] == "store_a" for t in storage.LocalStorage(data_dir).dataset()["themes"])   # 확인 전에는 저장하지 않는다
    next(t for t in at.text_area if t.key.startswith("add_text_store_a")).set_value("유령의 집 12:00 60분")
    run(at)
    at.button(key="add_text_read_store_a").click()
    run(at)
    at.button(key="add_save_store_a").click()
    run(at)
    assert any("시각 없음" in w.value for w in at.warning)
    tables["add_table"] = lambda rows: [r for r in rows if r["테마"] != "시각 없음"] + [{"테마": "직접 적은 테마", "소요(분)": 70.0, "시작 시각": "오후 2시"}]
    at.button(key="add_save_store_a").click()
    run(at)
    tables.clear()
    saved = {t["name"]: t for t in storage.LocalStorage(data_dir).dataset()["themes"] if t["store_id"] == "store_a"}
    assert set(saved) == {"유령의 집", "직접 적은 테마"} and saved["유령의 집"]["time_slots"] == ["10:30", "12:00"]
    assert saved["유령의 집"]["price_per_person"] == 25000 and saved["직접 적은 테마"]["time_slots"] == ["14:00"] and saved["직접 적은 테마"]["price_unknown"]

    at.button(key="cat_store_n").click()   # 네이버는 링크만 저장하고 캡처·글로 채운다
    run(at)
    assert any("네이버는 약관에서" in i.value for i in at.info) and not has_button(at, "add_site_store_n")


# --------------------------------------------------------------------------- AI 평가
def test_admin_runs_the_evaluation(data_dir: Path, monkeypatch: pytest.MonkeyPatch):
    import time as clock

    from ai import client, evaluate

    data = evaluate.load()
    monkeypatch.setattr(evaluate, "load", lambda path=None: {**data, "cases": [c for c in data["cases"] if c["id"] in (1, 2, 28)]})
    monkeypatch.setattr(clock, "sleep", lambda s: None)
    answers = {"잉카": {"trip_dates": ["2027-01-21", "2027-01-22"], "selected_theme_ids": ["t01", "t05"]}, "루나빌리지": {"trip_dates": ["2027-01-09"], "selected_theme_ids": ["t07"]}}
    monkeypatch.setattr(client, "generate_json", lambda prompt, *a, **k: next(v for word, v in answers.items() if word in prompt.split("<요청>")[1]))
    monkeypatch.setattr(client, "run_tools", lambda prompt, system, tools, execute, *a, **k: execute("change_conditions", {"style": "relaxed"}) and "여유롭게 바꿀게요.")
    at = admin_catalog(GEMINI_API_KEY="fake")
    at.text_input(key="eval_memo").set_value("고치기 전")
    at.button(key="eval_start").click()
    run(at)
    saved = storage.LocalStorage(data_dir).evals()
    assert len(saved) == 1 and saved[0]["memo"] == "고치기 전" and saved[0]["report"]["all"] == {"right": 2, "total": 3}   # 2번은 인원을 빠뜨렸다
    assert "fake" not in json.dumps(saved) and any("틀린 문장 1개" in e.label for e in at.expander)


def test_evaluation_stops_when_quota_is_used_up(data_dir: Path, monkeypatch: pytest.MonkeyPatch):
    from ai import client

    def full(*a, **k):
        raise client.AIError("quota", "다 썼습니다")

    monkeypatch.setattr(client, "generate_json", full)
    at = admin_catalog(GEMINI_API_KEY="fake")
    at.button(key="eval_start").click()
    run(at)
    assert any("무료 사용량이 차서 멈췄습니다" in w.value for w in at.warning) and storage.LocalStorage(data_dir).evals() == []
