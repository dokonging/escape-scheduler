"""테마별 패기와 일정 스타일 기준 테스트."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import engine  # noqa: E402
import pace  # noqa: E402
import travel  # noqa: E402
from tests.test_engine import _theme  # noqa: E402

DAY = "2027-01-21"


def solve(themes, paces, latest="23:00", rest=0, mode="walk", **options):
    short = [pace.shorten(t, paces.get(t["id"], 0)) for t in themes]
    ds = {"stores": [{"id": s, "name": s} for s in {t["store_id"] for t in themes}], "themes": short}
    opts = engine.ScheduleOptions(max_plans=1, **options)
    planner = travel.Planner(engine.make_default_travel_time_fn(ds), mode, rest)
    res = engine.schedule(short, [{"date": DAY, "earliest": "09:00", "latest": latest}], ds, opts, planner)
    if res["ok"]:
        plan = res["plans"][0]
        plan["_violations"] = engine.validate_plan(plan, ds, planner)
        pace.restore(plan, paces, planner.buffer, planner.chosen)
        plan["_violations"] += pace.check(plan)
    return res


def test_only_the_chosen_theme_may_overlap():
    a, b = _theme("A", "s", ["10:00"]), _theme("B", "s", ["10:55"])   # A 는 11:00 에 끝난다
    assert not solve([a, b], {})["ok"]
    assert not solve([a, b], {"B": 20})["ok"]        # 앞 테마가 아니라 뒤 테마에 준 패기는 소용없다
    plan = solve([a, b], {"A": 10})["plans"][0]
    first, second = plan["days"][0]["themes"]
    assert plan["_violations"] == [] and first["need_early"] == 5 and second["need_early"] == 0   # 10분 중 5분만 필요
    assert first["end_label"] == "11:00" and first["duration_min"] == 60 and plan["total_wait_min"] == 0


def test_unneeded_early_finish_is_not_reported():
    a, b = _theme("A", "s", ["10:00"]), _theme("B", "s", ["11:20"])
    plan = solve([a, b], {"A": 15})["plans"][0]
    assert plan["days"][0]["themes"][0]["need_early"] == 0 and plan["total_wait_min"] == 20 and plan["min_rest_min"] == 20


def test_early_finish_counts_toward_rest_and_day_end():
    a, b = _theme("A", "s1", ["10:00"]), _theme("B", "s2", ["11:40"])   # 다른 매장, 이동 20분
    assert not solve([a, b], {}, rest=30)["ok"]
    plan = solve([a, b], {"A": 10}, rest=30)["plans"][0]
    assert plan["_violations"] == [] and plan["days"][0]["themes"][0]["need_early"] == 10 and plan["min_move_rest_min"] == 30
    move = next(x for x in plan["days"][0]["blocks"] if x["kind"] == "travel")
    assert (move["start"], move["end"], move["minutes"]) == ("10:50", "11:10", 20)   # 여유 30분은 이동시간에 섞이지 않는다
    late = _theme("C", "s", ["21:10"])                                 # 22:10 에 끝난다
    plan = solve([late], {"C": 15}, latest="22:00")["plans"][0]
    assert plan["days"][0]["themes"][0]["need_early"] == 10 and plan["days"][0]["end"] == "22:00" and plan["_violations"] == []


def test_preset_tight_flag_is_ignored():
    theme = _theme("A", "s", ["10:00"], tight=True)
    assert pace.shorten(theme, 0)["tight"] is False and theme["tight"] is True


def test_check_catches_too_much_overlap():
    plan = {"days": [{"themes": [{"name": "A", "need_early": 12, "pace": 10}]}]}
    assert len(pace.check(plan)) == 1


def test_relaxed_rest_applies_only_when_moving():
    same = [_theme("A", "s", ["10:00"]), _theme("B", "s", ["11:00"])]
    plan = solve(same, {}, rest=pace.MOVE_REST)["plans"][0]
    assert plan["min_rest_min"] == 0 and plan["min_move_rest_min"] is None   # 같은 매장은 바로 이어서 한다
    other = [_theme("A", "s1", ["10:00"]), _theme("B", "s2", ["11:49", "11:50"])]
    plan = solve(other, {}, rest=pace.MOVE_REST)["plans"][0]
    assert plan["days"][0]["themes"][1]["start_label"] == "11:50" and plan["min_move_rest_min"] == 30


def test_style_steps():
    assert pace.style_steps("tight", 5, 2) == [(0, 0, "")]
    steps = pace.style_steps("relaxed", 5, 2)
    assert steps[0] == (3, 30, "") and all(note for *_, note in steps[1:])
    assert "옮길 때" in pace.STYLE_RULES["relaxed"] and "30분" in pace.STYLE_RULES["relaxed"]


def test_even_plans_are_kept_first():
    make = lambda *n: {"days": [{"themes": [0] * k} for k in n]}  # noqa: E731
    plans, even = pace.balanced_first([make(2, 2, 0), make(2, 1, 1), make(1, 2, 1)], 3)
    assert even and [p["label"] for p in plans] == ["플랜 A", "플랜 B"] and len(plans[0]["days"][1]["themes"]) == 1
    assert pace.balanced_first([make(3, 0)], 3)[1] is False


class Table:
    """이동시간 표 흉내: {수단: 분}. 없는 수단은 기본값(fallback)."""

    def __init__(self, **minutes):
        self.minutes = minutes

    def lookup(self, a, b, mode):
        return (self.minutes[mode], {}) if mode in self.minutes else (99, {"fallback": True})


def test_travel_mode_is_recommended_per_pair():
    pick = lambda **m: travel.Planner(Table(**m), "auto").pick({"id": "a"}, {"id": "b"})[:2]  # noqa: E731
    assert pick(walk=6, transit=6, taxi=5) == ("walk", 6)
    assert pick(walk=40, transit=20, taxi=12) == ("transit", 20)      # 8분 빠른 정도면 대중교통
    assert pick(walk=90, transit=29, taxi=12) == ("taxi", 12)
    assert pick() == ("transit", 99)
    near = {"region": "대구", "area": "동성로"}
    assert travel.Planner(Table(), "auto").pick({"id": "a", **near}, {"id": "b", **near})[0] == "walk"
    assert travel.Planner(Table(walk=6, taxi=5), "taxi").pick({"id": "a"}, {"id": "b"})[:2] == ("taxi", 5)   # 직접 고르면 그대로


def test_transit_becomes_walk_when_too_close_to_ride():
    pick = lambda **m: travel.Planner(Table(**m), "transit").pick({"id": "a"}, {"id": "b"})[:2]  # noqa: E731
    assert pick(walk=8, transit=5) == ("walk", 8)        # 10분 안이면 타지 않고 걷는다
    assert pick(walk=14, transit=16) == ("walk", 14)     # 걷는 편이 빠르다
    assert pick(walk=25, transit=12) == ("transit", 12)
    assert pick(transit=29) == ("transit", 29)


def test_busy_time_is_kept_free():
    a, b = _theme("A", "s1", ["10:00"]), _theme("B", "s2", ["11:50", "12:30", "13:00"])
    busy = {DAY: [[12 * 60, 13 * 60]]}
    assert pace.without_busy(b, busy)["time_slots_by_date"][DAY] == ["13:00"]
    planner = travel.Planner(engine.make_default_travel_time_fn({}), "walk")
    themes = [pace.without_busy(t, busy) for t in (a, b)]
    ds = {"stores": [{"id": "s1", "name": "s1"}, {"id": "s2", "name": "s2"}], "themes": themes}
    plan = engine.schedule(themes, [{"date": DAY, "earliest": "09:00", "latest": "23:00"}], ds, engine.ScheduleOptions(max_plans=1), planner)["plans"][0]
    assert engine.validate_plan(plan, ds, planner) == []
    pace.restore(plan, {}, 0, planner.chosen, busy)
    assert plan["total_wait_min"] == 40 and plan["busy_conflicts"] == []   # 11:00~13:00 가운데 60분은 비운 시간, 20분은 이동
    pace.restore(plan, {}, 0, {frozenset(("s1", "s2")): ("walk", 70.0)}, busy)
    assert "10분 모자랍니다" in plan["busy_conflicts"][0]
