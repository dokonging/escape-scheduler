"""escape-scheduler 엔진 검증 테스트.

실행:
    pytest -q
(또는 pytest 가 없는 환경에서는 `python tests/test_engine.py` 로도 같은 검사를 실행한다.)
"""

from __future__ import annotations

import json
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import engine  # noqa: E402

KST = engine.KST
DATA_PATH = ROOT / "data" / "themes.json"
ALL_IDS = [
    "luna_village",
    "seoul_gyeongyeon",
    "seoul_manchan",
    "seoul_omotenashi",
    "seoul_chundanhwa",
    "earth_inca",
    "earth_penguin",
]


def load_dataset() -> dict:
    with open(DATA_PATH, encoding="utf-8") as f:
        return json.load(f)


def two_days() -> list[dict]:
    return [
        {"date": "2027-01-21", "earliest": "10:00", "latest": "23:00"},
        {"date": "2027-01-22", "earliest": "10:00", "latest": "23:00"},
    ]


def _mini_dataset(themes: list[dict], travel_times: list[dict] | None = None) -> dict:
    """테스트용 소형 데이터셋(매장 1~2개)."""
    stores = [
        {"id": "storeA", "name": "매장A", "address": "A", "lat": None, "lng": None},
        {"id": "storeB", "name": "매장B", "address": "B", "lat": None, "lng": None},
    ]
    return {
        "stores": stores,
        "travel_times": travel_times or [],
        "travel_defaults": {"walk": 20, "transit": 30, "taxi": 15},
        "themes": themes,
    }


def _theme(tid: str, store: str, slots: list[str], duration: int = 60, tight: bool = False) -> dict:
    return {
        "id": tid,
        "name": tid,
        "store_id": store,
        "genre": "테스트",
        "duration_min": duration,
        "min_players": 2,
        "max_players": 6,
        "price_per_person": 10000,
        "time_slots": slots,
        "open_rule": {"days_before": 14, "time": "00:00"},
        "booking_url": "https://example.com/booking",
        "difficulty": 3,
        "fear_level": 0,
        "tight": tight,
        "status": "approved",
        "note": "테스트 테마",
    }


def _day(date="2027-01-21", earliest="09:00", latest="24:00") -> list[dict]:
    return [{"date": date, "earliest": earliest, "latest": latest}]


# ---------------------------------------------------------------------------
# 1) 시드 데이터 정확성
# ---------------------------------------------------------------------------
def test_seed_data_matches_confirmed_facts():
    ds = load_dataset()
    stores = {s["id"]: s for s in ds["stores"]}
    themes = {t["id"]: t for t in ds["themes"]}

    # 매장 9곳(시간표 자동 8곳, 플러스이스케이프는 자동 조회 불가)
    assert len(stores) == 9 and [k for k, s in stores.items() if not s.get("sync")] == ["plus_escape"]
    assert stores["plus_escape"]["address"] == "대구광역시 동구 장등로 36-1 6층"
    assert stores["plus_escape"]["lat"] is None and stores["plus_escape"]["lng"] is None  # 미확인 좌표는 null
    assert stores["seoul_escape_daegu"]["address"] == "대구 중구 동성로6길 52"
    assert stores["earth_escape_daegu"]["address"] == "대구 중구 동성로 15-1 3~5층"

    # 테마 7개 + 필수 필드
    assert set(themes) == set(ALL_IDS)
    for t in themes.values():
        assert t["status"] == "approved"
        assert t["open_rule"]["days_before"] == 14
        assert t["booking_url"] and t["genre"] and t["note"]

    luna = themes["luna_village"]
    assert luna["duration_min"] == 180
    assert luna["time_slots"] == ["10:30", "14:40", "19:00"]
    assert luna["open_rule"]["time"] == "22:00"
    assert luna["tight"] is True and luna["difficulty"] == 5
    assert luna["price_table"]["2"] == 158000 and luna["price_table"]["3"] == 195000

    assert themes["seoul_gyeongyeon"]["time_slots"] == ["12:20", "13:30", "14:40", "15:50", "17:00", "18:10", "19:20", "20:30", "21:40", "22:50"]
    assert themes["seoul_manchan"]["time_slots"] == ["12:25", "13:35", "14:45", "15:55", "17:05", "18:15", "19:25", "20:35", "21:45", "22:55"]
    assert themes["seoul_omotenashi"]["duration_min"] == 77
    assert themes["seoul_omotenashi"]["prepay_price_per_person"] == 26000
    assert "지하 1층" in themes["seoul_omotenashi"]["note"]
    assert "지하 1층" in themes["seoul_chundanhwa"]["note"]
    assert themes["seoul_chundanhwa"]["duration_min"] == 70
    assert themes["earth_inca"]["time_slots"] == ["10:40", "12:20", "14:00", "15:40", "17:20", "19:00", "20:40", "22:20"]
    assert themes["earth_penguin"]["time_slots"] == ["10:40", "12:00", "13:20", "14:40", "16:00", "17:20", "18:40", "20:00", "21:20", "22:40"]
    for tid in ("earth_inca", "earth_penguin", "luna_village"):
        assert themes[tid]["tight"] is True
    for tid in ("seoul_gyeongyeon", "seoul_manchan", "seoul_omotenashi", "seoul_chundanhwa"):
        assert themes[tid]["tight"] is False

    # 2인 비용: 7테마 합계 462,000원
    total = sum(engine.theme_cost(t, 2)[0] for t in themes.values())
    assert total == 462000


# ---------------------------------------------------------------------------
# 2) 패기(slack) 0분 → 겹침 0건
# ---------------------------------------------------------------------------
def test_slack_zero_has_no_overlap():
    ds = load_dataset()
    res = engine.schedule(ALL_IDS, two_days(), ds, engine.ScheduleOptions(slack_min=0, max_plans=3, time_limit_s=5))
    assert res["ok"] is True
    assert len(res["plans"]) >= 1
    for plan in res["plans"]:
        assert plan["total_overlap_min"] == 0
        for d in plan["days"]:
            blocks = d["themes"]
            for prev, cur in zip(blocks, blocks[1:]):
                assert cur["start_min"] >= prev["end_min"], "패기 0분인데 테마가 겹칩니다"
                assert cur["overlap_before_min"] == 0
        assert engine.validate_plan(plan, ds) == []


# ---------------------------------------------------------------------------
# 3) 패기 10분 허용 → 겹침 허용, 단 tight 테마는 제외 옵션 동작
# ---------------------------------------------------------------------------
def _same_store_overlap_dataset(tight_second: bool) -> dict:
    """A(10:00~11:00) → B(10:55~11:55): 같은 매장, 5분 겹침이 필요하도록 만든 최소 데이터."""
    a = _theme("A", "storeA", ["10:00"], duration=60, tight=False)
    b = _theme("B", "storeA", ["10:55"], duration=60, tight=tight_second)
    return _mini_dataset([a, b])


def test_slack_ten_allows_overlap_for_non_tight_theme():
    ds = _same_store_overlap_dataset(tight_second=False)
    # 패기 0분이면 5분 겹침 → 플랜 없음
    res0 = engine.schedule(["A", "B"], _day(), ds, engine.ScheduleOptions(slack_min=0))
    assert res0["ok"] is False
    # 패기 10분 허용 → 가능
    opts = engine.ScheduleOptions(slack_min=10, slack_skip_tight=True)
    res10 = engine.schedule(["A", "B"], _day(), ds, opts)
    assert res10["ok"] is True
    plan = res10["plans"][0]
    assert plan["total_overlap_min"] == 5
    theme_blocks = plan["days"][0]["themes"]
    assert [b["theme_id"] for b in theme_blocks] == ["A", "B"]
    assert theme_blocks[1]["overlap_before_min"] == 5
    assert theme_blocks[1]["start_min"] - theme_blocks[0]["end_min"] == -5
    assert engine.validate_plan(plan, ds) == []


def test_slack_ten_skips_tight_theme_by_default():
    ds = _same_store_overlap_dataset(tight_second=True)
    # 기본(slack_skip_tight=True) → tight 테마에는 패기 미적용 → 불가능
    res = engine.schedule(["A", "B"], _day(), ds, engine.ScheduleOptions(slack_min=10, slack_skip_tight=True))
    assert res["ok"] is False
    # 옵션을 끄면(slack_skip_tight=False) → 같은 조건에서 겹침 허용 가능
    res2 = engine.schedule(["A", "B"], _day(), ds, engine.ScheduleOptions(slack_min=10, slack_skip_tight=False))
    assert res2["ok"] is True
    assert res2["plans"][0]["total_overlap_min"] == 5
    assert engine.validate_plan(res2["plans"][0], ds) == []
    # tight_gap_min 을 주면 더 엄격해져서 불가능
    res3 = engine.schedule(
        ["A", "B"], _day(), ds, engine.ScheduleOptions(slack_min=10, slack_skip_tight=False, tight_gap_min=10)
    )
    assert res3["ok"] is False


# ---------------------------------------------------------------------------
# 4) 매장 간 이동시간 미준수 0건 + 주입 가능한 travel_time_fn
# ---------------------------------------------------------------------------
def test_travel_time_respected_with_real_dataset():
    ds = load_dataset()
    res = engine.schedule(ALL_IDS, two_days(), ds, engine.ScheduleOptions(slack_min=0, mode="transit", max_plans=5, time_limit_s=5))
    resolver = engine.make_default_travel_time_fn(ds)
    stores = {s["id"]: s for s in ds["stores"]}
    assert res["ok"] is True and len(res["plans"]) >= 3
    checked_cross_store = 0
    for plan in res["plans"]:
        for d in plan["days"]:
            for prev, cur in zip(d["themes"], d["themes"][1:]):
                if prev["store_id"] == cur["store_id"]:
                    travel = 0
                else:
                    travel = resolver(stores[prev["store_id"]], stores[cur["store_id"]], "transit")
                    checked_cross_store += 1
                gap = cur["start_min"] - prev["end_min"]
                assert gap >= travel, f"이동시간 미준수: {prev['name']} → {cur['name']} gap={gap} < travel={travel}"
        assert engine.validate_plan(plan, ds) == []
    assert checked_cross_store > 0
    # 도보 6분(서이룸↔지구별) / 대중교통 29분·택시 12분(플러스↔동성로)
    se = stores["seoul_escape_daegu"]
    earth = stores["earth_escape_daegu"]
    plus = stores["plus_escape"]
    assert resolver(se, earth, "walk") == 6
    assert resolver(se, earth, "transit") == 6
    assert resolver(plus, se, "transit") == 29
    assert resolver(plus, se, "taxi") == 12
    # 요청한 이동수단 값이 없는 경우: 보수적으로 가장 긴 값 사용(폴백 표시)
    v, meta = resolver.lookup(se, earth, "taxi")
    assert v == 6 and meta["fallback"] is True
    # 테이블에 없는 매장 쌍: 기본 추정치(estimated=True)
    v2, meta2 = resolver.lookup({"id": "x"}, {"id": "y"}, "transit")
    assert v2 == 30 and meta2["estimated"] is True


def test_injected_travel_time_fn_is_used():
    a = _theme("A", "storeA", ["10:00"], duration=60)
    b = _theme("B", "storeB", ["11:05"], duration=60)  # 간격 5분
    ds = _mini_dataset([a, b], travel_times=[])  # 테이블 없음 → 기본 추정 30분
    calls = []

    def fake_travel(store_a, store_b, mode):
        calls.append((store_a["id"], store_b["id"], mode))
        return 5  # 5분이면 딱 맞음

    # 기본 테이블이면 30분이 필요해 불가능
    res_default = engine.schedule(["A", "B"], _day(), ds, engine.ScheduleOptions(slack_min=0))
    assert res_default["ok"] is False
    # 주입한 함수(같은 매장이 아니면 5분)로는 가능
    res = engine.schedule(["A", "B"], _day(), ds, engine.ScheduleOptions(slack_min=0), travel_time_fn=fake_travel)
    assert res["ok"] is True
    assert any(c[0] == "storeA" and c[1] == "storeB" for c in calls)
    assert res["plans"][0]["days"][0]["themes"][1]["travel_before_min"] == 5
    assert engine.validate_plan(res["plans"][0], ds, travel_time_fn=fake_travel) == []


# ---------------------------------------------------------------------------
# 5) 식사 시간 포함 옵션 → 점심/저녁 공백 확보
# ---------------------------------------------------------------------------
def test_meal_blocks_are_reserved():
    ds = load_dataset()
    opts = engine.ScheduleOptions(lunch_minutes=60, dinner_minutes=60, max_plans=3, time_limit_s=5)
    days = [
        {"date": "2027-01-21", "earliest": "10:00", "latest": "24:00"},
        {"date": "2027-01-22", "earliest": "10:00", "latest": "23:00"},
    ]
    res = engine.schedule(ALL_IDS, days, ds, opts)
    assert res["ok"] is True and res["plans"]
    for plan in res["plans"]:
        assert engine.validate_plan(plan, ds) == []
        for d in plan["days"]:
            meals = [b for b in d["blocks"] if b["kind"] == "meal"]
            lunch = [m for m in meals if m["meal"] == "lunch"]
            dinner = [m for m in meals if m["meal"] == "dinner"]
            assert sum(m["minutes"] for m in lunch) == 60
            assert sum(m["minutes"] for m in dinner) == 60
            for m in lunch:
                assert 11 * 60 + 30 <= m["start_min"] and m["end_min"] <= 14 * 60 + 30
                assert m["end_min"] - m["start_min"] == 60
            for m in dinner:
                assert 17 * 60 <= m["start_min"] and m["end_min"] <= 20 * 60 + 30
                assert m["end_min"] - m["start_min"] == 60
            # 식사 블록이 어떤 테마와도 겹치지 않아야 한다
            for m in meals:
                for tb in d["themes"]:
                    assert m["end_min"] <= tb["start_min"] or tb["end_min"] <= m["start_min"]


def test_meal_option_off_has_no_meal_blocks():
    ds = load_dataset()
    res = engine.schedule(ALL_IDS[:3], _day(latest="24:00"), ds, engine.ScheduleOptions(lunch_minutes=0, dinner_minutes=0))
    assert res["ok"] is True
    for plan in res["plans"]:
        for d in plan["days"]:
            assert [b for b in d["blocks"] if b["kind"] == "meal"] == []


# ---------------------------------------------------------------------------
# 6) 실제 대구 7테마 × 2일: 2초 내 완료 + 플랜 A/B/C + 오픈 타임라인
# ---------------------------------------------------------------------------
def test_full_seven_themes_two_days_under_two_seconds():
    ds = load_dataset()
    t0 = time.perf_counter()
    res = engine.schedule(ALL_IDS, two_days(), ds, engine.ScheduleOptions(max_plans=3))
    elapsed = time.perf_counter() - t0
    assert res["ok"] is True
    assert elapsed < 2.0, f"7테마×2일 탐색이 너무 느립니다: {elapsed:.3f}s"
    assert res["stats"]["timed_out"] is False

    plans = res["plans"]
    assert len(plans) == 3
    assert [p["label"] for p in plans] == ["플랜 A", "플랜 B", "플랜 C"]

    structures = set()
    for plan in plans:
        assert plan["theme_count"] == 7
        assert plan["total_cost"] == 462000  # 2인: 158,000 + 50,000 + 50,000 + 52,000 + 54,000 + 56,000 + 42,000
        assert engine.validate_plan(plan, ds) == []
        # 7개 테마가 정확히 한 번씩
        ids = [t["theme_id"] for t in plan["themes"]]
        assert sorted(ids) == sorted(ALL_IDS)
        # 구조가 서로 다른 플랜
        struct = tuple(sorted(tuple(sorted(t["theme_id"] for t in d["themes"])) for d in plan["days"] if d["themes"]))
        structures.add(struct)
        # 예약 오픈 타임라인: 날짜·시간순 정렬, 규칙 반영 확인
        ot = plan["open_timeline"]
        assert len(ot) == 7
        assert [o["open_dt"] for o in ot] == sorted(o["open_dt"] for o in ot)
        for item in ot:
            from datetime import date as _date, timedelta

            expected_date = (_date.fromisoformat(item["visit_date"]) - timedelta(days=14)).isoformat()
            assert item["open_date"] == expected_date
            if item["theme_id"] == "luna_village":
                assert item["open_time"] == "22:00"
            else:
                assert item["open_time"] == "00:00"
            assert item["booking_url"].startswith("https://")
    assert len(structures) == 3, "플랜 A·B·C 는 서로 다른 구조여야 합니다"


def test_open_timeline_flags_passed_opens():
    ds = load_dataset()
    now = datetime(2027, 1, 8, 9, 0, tzinfo=KST)  # 1/7 22:00·1/8 00:00 오픈은 지난 뒤
    res = engine.schedule(
        ["luna_village", "seoul_manchan"],
        [{"date": "2027-01-21", "earliest": "12:00", "latest": "24:00"}],
        ds,
        engine.ScheduleOptions(),
        now=now,
    )
    assert res["ok"] is True
    ot = res["plans"][0]["open_timeline"]
    assert [o["open_dt"] for o in ot] == sorted(o["open_dt"] for o in ot)
    for item in ot:
        assert item["is_open_passed"] is True
    # 오픈 전 기준 시각이면 지나지 않은 것으로 판별
    res_before = engine.schedule(
        ["luna_village", "seoul_manchan"],
        [{"date": "2027-01-21", "earliest": "12:00", "latest": "24:00"}],
        ds,
        engine.ScheduleOptions(),
        now=datetime(2026, 12, 30, 12, 0, tzinfo=KST),
    )
    for item in res_before["plans"][0]["open_timeline"]:
        assert item["is_open_passed"] is False
        assert item["days_until_open"] > 0


# ---------------------------------------------------------------------------
# 7) 날짜 고정 · 조건별 제한 · 진단
# ---------------------------------------------------------------------------
def test_pinned_date_is_respected():
    ds = load_dataset()
    opts = engine.ScheduleOptions(max_plans=3, pinned_dates={"luna_village": "2027-01-22"})
    res = engine.schedule(ALL_IDS, two_days(), ds, opts)
    assert res["ok"] is True
    for plan in res["plans"]:
        for d in plan["days"]:
            for t in d["themes"]:
                if t["theme_id"] == "luna_village":
                    assert d["date"] == "2027-01-22"
    assert any(t["theme_id"] == "luna_village" for t in res["plans"][0]["themes"])


def test_date_time_limits_are_respected():
    ds = load_dataset()
    days = [
        {"date": "2027-01-21", "earliest": "17:00", "latest": "23:30"},
        {"date": "2027-01-22", "earliest": "10:00", "latest": "18:00"},
    ]
    res = engine.schedule(ALL_IDS[:4], days, ds, engine.ScheduleOptions(max_plans=3))
    assert res["ok"] is True
    for plan in res["plans"]:
        assert engine.validate_plan(plan, ds) == []
        for d in plan["days"]:
            if d["themes"]:
                assert d["themes"][0]["start_min"] >= d["earliest_min"]
                assert d["themes"][-1]["end_min"] <= d["latest_min"]


def test_infeasible_returns_diagnostics():
    ds = load_dataset()
    # 루나빌리지(180분)는 저녁 3시간 제한(19:00~21:00) 안에 들어갈 수 없다
    res = engine.schedule(
        ["luna_village"], [{"date": "2027-01-21", "earliest": "19:00", "latest": "21:00"}], ds, engine.ScheduleOptions()
    )
    assert res["ok"] is False
    assert res["plans"] == []
    assert res["diagnostics"]["infeasible_themes"]
    assert res["diagnostics"]["infeasible_themes"][0]["theme_id"] == "luna_village"
    assert res["diagnostics"]["suggestions"]


# ---------------------------------------------------------------------------
# 8) 검증기(validate_plan) 자체가 위반을 잡아내는지
# ---------------------------------------------------------------------------
def test_validator_detects_violation():
    ds = load_dataset()
    res = engine.schedule(ALL_IDS[:3], _day(latest="24:00"), ds, engine.ScheduleOptions(max_plans=1))
    assert res["ok"] is True
    plan = res["plans"][0]
    assert engine.validate_plan(plan, ds) == []
    # 일부러 첫 테마 시작 시각을 타임표 밖으로 옮긴다
    broken = json.loads(json.dumps(plan))
    first_theme_block = next(b for b in broken["days"][0]["blocks"] if b["kind"] == "theme")
    first_theme_block["start_min"] += 7
    violations = engine.validate_plan(broken, ds)
    assert violations, "검증기가 잘못된 타임을 잡아내지 못했습니다"


# ---------------------------------------------------------------------------
# 9) 작은 유틸
# ---------------------------------------------------------------------------
def test_clock_helpers():
    assert engine.parse_clock("14:40") == 880
    assert engine.parse_clock("24:00") == 1440
    assert engine.parse_clock("25:30") == 1530
    assert engine.format_clock(1452) == "00:12"
    assert engine.format_clock_long(1452) == "00:12 (+1일)"
    assert engine.format_clock_long(880) == "14:40"
    assert engine.date_label_ko("2027-01-21") == "1/21(목)"


if __name__ == "__main__":  # pytest 없이 실행하는 간단 러너
    import traceback

    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]
    failed = 0
    for fn in tests:
        try:
            fn()
            print(f"PASS {fn.__name__}")
        except Exception:  # noqa: BLE001
            failed += 1
            print(f"FAIL {fn.__name__}")
            traceback.print_exc()
    print(f"\n{len(tests) - failed}/{len(tests)} passed")
    sys.exit(1 if failed else 0)
