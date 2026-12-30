"""pace.py — 일정 스타일 기준과 테마별 패기. 계산은 engine.py 가 하고, 여기서는 넣을 값과 보여 줄 값만 다룬다.

패기: "이 테마는 N분 일찍 끝낼 자신이 있다"는 뜻이다.
- 엔진에는 소요시간을 N분 줄여서 넣는다(shorten).
- 결과에는 원래 끝나는 시각을 되돌려 놓고, 실제로 몇 분 일찍 끝내야 하는지(need_early)를 적는다(restore).
"""

from __future__ import annotations

from typing import Any, Mapping

import engine

MAX_PACE = 20
REST_MIN = 30        # 여유로운 일정: 테마 사이에 이동시간을 빼고 이만큼 쉰다
REST_FALLBACK = 15   # 맞는 일정이 없을 때 한 번 낮춰 보는 값

STYLE_NAMES = {"tight": "🏃 바쁜 일정", "relaxed": "🌿 여유로운 일정"}
STYLE_SHORT = {"tight": "쉬는 시간 없이", "relaxed": f"{REST_MIN}분 이상 쉬기"}
STYLE_RULES = {
    "tight": "테마 사이에 이동시간만 두고, 하루에 할 수 있는 만큼 이어서 합니다.",
    "relaxed": f"테마 사이에 이동시간을 빼고 {REST_MIN}분 이상 쉬고, 테마를 날짜별로 고르게 나눕니다.",
}


def per_day(n_themes: int, n_days: int) -> int:
    """여유로운 일정의 하루 최대 테마 수. 예: 테마 5개를 2일에 → 3개"""
    return -(-n_themes // max(n_days, 1))


def style_steps(style: str, n_themes: int, n_days: int) -> list[tuple[dict[str, int], str]]:
    """엔진에 차례로 넣어 볼 (옵션, 기준을 못 지켰을 때 알릴 말)."""
    if style != "relaxed":
        return [({}, "")]
    limit = per_day(n_themes, n_days)
    return [
        ({"min_gap_min": REST_MIN, "max_themes_per_day": limit}, ""),
        ({"min_gap_min": REST_MIN}, f"하루 {limit}개로 나누면 맞는 일정이 없어, {REST_MIN}분 휴식만 지켰습니다."),
        ({"min_gap_min": REST_FALLBACK}, f"{REST_MIN}분씩 쉬는 일정이 없어, 휴식을 {REST_FALLBACK}분으로 줄였습니다."),
        ({}, "쉬면서 할 수 있는 일정이 없어, 이동시간만 두고 맞췄습니다."),
    ]


def shorten(theme: Mapping[str, Any], minutes: int) -> dict[str, Any]:
    """엔진에 넣을 테마. 패기만큼 소요시간을 줄이고, 테마에 미리 붙은 '빡센' 표시는 쓰지 않는다."""
    out = {**theme, "tight": False}
    if minutes:
        out["duration_min"] = max(10, int(theme["duration_min"]) - int(minutes))
    return out


def restore(plan: dict[str, Any], paces: Mapping[str, int], min_gap: int = 0) -> None:
    """엔진 결과의 끝나는 시각을 원래대로 돌리고 need_early 를 채운다. 플랜을 그 자리에서 고친다."""
    total_wait, total_need, rests = 0.0, 0.0, []
    for day in plan["days"]:
        prev, travel = None, None
        for b in day["blocks"]:
            if b["kind"] == "travel":
                travel = b
            if b["kind"] != "theme":
                continue
            pace = int(paces.get(b["theme_id"]) or 0)
            b.update(pace=pace, need_early=0, end_min=b["end_min"] + pace, duration_min=b["duration_min"] + pace)
            if prev:
                move = float(b["travel_before_min"] or 0)
                spare = b["start_min"] - prev["end_min"] - move           # 원래 시각에 끝났을 때 남는 시간
                prev["need_early"] = max(0, round(min_gap - spare))
                rest = max(0.0, spare + prev["need_early"])
                b["wait_before_min"], b["rest_before_min"], b["overlap_before_min"] = rest, rest, 0.0
                total_wait += rest
                rests.append(rest)
                if travel:
                    leave = prev["end_min"] - prev["need_early"]
                    travel.update(start_min=leave, end_min=round(leave + move), start=engine.format_clock(leave), end=engine.format_clock(leave + move))
                _label_end(prev)
            prev, travel = b, None
        if prev:
            prev["need_early"] = max(0, round(prev["end_min"] - day["latest_min"]))   # 그날 끝나는 시각을 넘기면
            _label_end(prev)
            day["end_min"] = prev["end_min"] - prev["need_early"]
            day["end"] = day["end_label"] = engine.format_clock_long(day["end_min"])
        total_need += sum(b["need_early"] for b in day["blocks"] if b["kind"] == "theme")
        done = {b["theme_id"]: b for b in day["blocks"] if b["kind"] == "theme"}
        day["themes"] = [done[t["theme_id"]] for t in day["themes"]]
    plan["total_wait_min"], plan["total_overlap_min"] = total_wait, total_need
    plan["min_rest_min"] = min(rests) if rests else None
    plan["max_per_day"] = max((len(d["themes"]) for d in plan["days"]), default=0)


def _label_end(block: dict[str, Any]) -> None:
    block["end"], block["end_label"] = engine.format_clock(block["end_min"]), engine.format_clock_long(block["end_min"])


def check(plan: Mapping[str, Any]) -> list[str]:
    """되돌린 뒤의 검사: 정한 패기보다 더 일찍 끝내야 하는 테마가 없어야 한다."""
    return [f"{b['name']}을 {b['need_early']}분 일찍 끝내야 하는데 패기는 {b['pace']}분입니다." for d in plan["days"] for b in d["themes"] if b["need_early"] > b["pace"]]
