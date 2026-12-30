"""테마별 패기와 일정 스타일 기준 테스트."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import engine  # noqa: E402
import pace  # noqa: E402
from tests.test_engine import _theme  # noqa: E402

DAY = "2027-01-21"


def solve(themes, paces, latest="23:00", **options):
    short = [pace.shorten(t, paces.get(t["id"], 0)) for t in themes]
    ds = {"stores": [{"id": s, "name": s} for s in {t["store_id"] for t in themes}], "themes": short}
    opts = engine.ScheduleOptions(max_plans=1, **options)
    res = engine.schedule(short, [{"date": DAY, "earliest": "09:00", "latest": latest}], ds, opts)
    if res["ok"]:
        plan = res["plans"][0]
        plan["_violations"] = engine.validate_plan(plan, ds)
        pace.restore(plan, paces, options.get("min_gap_min", 0))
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
    a, b = _theme("A", "s", ["10:00"]), _theme("B", "s", ["11:20"])
    assert not solve([a, b], {}, min_gap_min=30)["ok"]
    plan = solve([a, b], {"A": 10}, min_gap_min=30)["plans"][0]
    assert plan["days"][0]["themes"][0]["need_early"] == 10 and plan["min_rest_min"] == 30
    late = _theme("C", "s", ["21:10"])                                 # 22:10 에 끝난다
    plan = solve([late], {"C": 15}, latest="22:00")["plans"][0]
    assert plan["days"][0]["themes"][0]["need_early"] == 10 and plan["days"][0]["end"] == "22:00" and plan["_violations"] == []


def test_preset_tight_flag_is_ignored():
    theme = _theme("A", "s", ["10:00"], tight=True)
    assert pace.shorten(theme, 0)["tight"] is False and theme["tight"] is True


def test_check_catches_too_much_overlap():
    plan = {"days": [{"themes": [{"name": "A", "need_early": 12, "pace": 10}]}]}
    assert len(pace.check(plan)) == 1


def test_style_rules_match_engine_options():
    assert pace.style_steps("tight", 5, 2) == [({}, "")]
    steps = pace.style_steps("relaxed", 5, 2)
    assert steps[0] == ({"min_gap_min": 30, "max_themes_per_day": 3}, "") and all(note for _, note in steps[1:])
    assert "30분" in pace.STYLE_RULES["relaxed"] and "30분" in pace.STYLE_SHORT["relaxed"]
