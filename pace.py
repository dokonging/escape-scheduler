"""pace.py — 일정 스타일 기준과 테마별 패기. 계산은 engine.py 가 하고, 여기서는 넣을 값과 보여 줄 값만 다룬다.

패기: "이 테마는 N분 일찍 끝낼 자신이 있다"는 뜻이다.
- 엔진에는 소요시간을 N분 줄여서 넣는다(shorten).
- 결과에는 원래 끝나는 시각을 되돌려 놓고, 실제로 몇 분 일찍 끝내야 하는지(need_early)를 적는다(restore).
"""

from __future__ import annotations

from typing import Any, Mapping

import engine

MAX_PACE = 20
MOVE_REST = 30       # 여유로운 일정: 매장을 옮길 때 이동시간 외에 더 두는 시간
MOVE_REST_LOW = 15   # 맞는 일정이 없을 때 한 번 낮춰 보는 값

STYLE_NAMES = {"tight": "🏃 바쁜 일정", "relaxed": "🌿 여유로운 일정"}
STYLE_SHORT = {"tight": "이동시간만 두고 이어서", "relaxed": "옮길 때 넉넉히, 날짜별로 고르게"}
STYLE_RULES = {
    "tight": "매장을 옮길 때 이동시간만 두고, 하루에 할 수 있는 만큼 이어서 합니다.",
    "relaxed": f"같은 매장에서는 이어서 하고, 매장을 옮길 때는 이동시간 외에 {MOVE_REST}분 이상 더 둡니다. 테마는 날짜별로 고르게 나눕니다.",
}


def per_day(n_themes: int, n_days: int) -> int:
    """여유로운 일정의 하루 최대 테마 수. 예: 테마 5개를 2일에 → 3개"""
    return -(-n_themes // max(n_days, 1))


def style_steps(style: str, n_themes: int, n_days: int) -> list[tuple[int, int, str]]:
    """차례로 시도할 (하루 최대 테마 수, 옮길 때 여유, 기준을 못 지켰을 때 알릴 말). 0 은 제한 없음."""
    if style != "relaxed":
        return [(0, 0, "")]
    limit = per_day(n_themes, n_days)
    return [
        (limit, MOVE_REST, ""),
        (limit, MOVE_REST_LOW, f"매장을 옮길 때 {MOVE_REST}분씩 여유를 두면 맞는 일정이 없어, {MOVE_REST_LOW}분으로 줄였습니다."),
        (0, MOVE_REST_LOW, f"날짜별로 고르게 나누면 맞는 일정이 없어, 매장을 옮길 때 {MOVE_REST_LOW}분 여유만 지켰습니다."),
        (0, 0, "여유를 두면 맞는 일정이 없어, 이동시간만 두고 맞췄습니다."),
    ]


def relabel(plans: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """고르고 남은 플랜에 A, B, C 를 다시 붙인다."""
    for i, plan in enumerate(plans):
        plan["plan_id"] = "ABCDEFGHIJ"[i]
        plan["label"] = f"플랜 {plan['plan_id']}"
    return plans


def balanced_first(plans: list[dict[str, Any]], keep: int) -> tuple[list[dict[str, Any]], bool]:
    """날짜별 테마 수 차이가 1개 이하인 플랜이 있으면 그것만 남기고 이름을 다시 붙인다. (플랜, 고르게 나눴는지)"""
    def spread(plan: Mapping[str, Any]) -> int:
        counts = [len(d["themes"]) for d in plan["days"]]
        return max(counts) - min(counts)

    even = [p for p in plans if spread(p) <= 1]
    return relabel((even or plans)[:keep]), bool(even)


def without_busy(theme: Mapping[str, Any], busy: Mapping[str, list[list[int]]]) -> dict[str, Any]:
    """비워 둘 시간(날짜 → [[시작 분, 끝 분], ...])과 겹치는 시작 시각을 뺀 테마. 패기를 쓰지 않은 원래 소요시간으로 본다."""
    by_date = dict(theme.get("time_slots_by_date") or {})
    for d, blocks in busy.items():
        slots = by_date.get(d, theme.get("time_slots") or [])
        by_date[d] = [s for s in slots if all(engine.parse_clock(s) + int(theme["duration_min"]) <= a or engine.parse_clock(s) >= b for a, b in blocks)]
    return {**theme, "time_slots_by_date": by_date}


def shorten(theme: Mapping[str, Any], minutes: int) -> dict[str, Any]:
    """엔진에 넣을 테마. 패기만큼 소요시간을 줄이고, 테마에 미리 붙은 '빡센' 표시는 쓰지 않는다."""
    out = {**theme, "tight": False}
    if minutes:
        out["duration_min"] = max(10, int(theme["duration_min"]) - int(minutes))
    return out


def restore(plan: dict[str, Any], paces: Mapping[str, int], buffer: int = 0, chosen: Mapping[frozenset, tuple[str, float]] | None = None, busy: Mapping[str, list[list[int]]] | None = None) -> None:
    """엔진에 맞춰 넣었던 값을 원래대로 돌린다. 플랜을 그 자리에서 고친다.

    - 패기로 줄인 소요시간 → 원래 끝나는 시각과 need_early
    - 옮길 때 더한 여유(buffer) → 실제 이동시간과 이동수단
    - 비워 둔 시간(busy)은 대기로 세지 않는다. 그 앞뒤로 이동할 시간이 모자라면 busy_conflicts 에 적는다
    """
    total_wait, total_need, rests, move_rests, moves = 0.0, 0.0, [], [], []
    conflicts = []
    for day in plan["days"]:
        prev, travel = None, None
        day["busy"] = sorted((busy or {}).get(day["date"], []))
        for b in day["blocks"]:
            if b["kind"] == "travel":
                travel = b
            if b["kind"] != "theme":
                continue
            pace = int(paces.get(b["theme_id"]) or 0)
            b.update(pace=pace, need_early=0, end_min=b["end_min"] + pace, duration_min=b["duration_min"] + pace)
            if prev:
                moved = travel is not None
                mode, move = (chosen or {}).get(frozenset((prev["store_id"], b["store_id"])), (travel.get("mode"), float(b["travel_before_min"] or 0) - buffer)) if moved else (None, 0.0)
                b["travel_before_min"] = move
                spare = b["start_min"] - prev["end_min"] - move           # 원래 시각에 끝났을 때 남는 시간
                prev["need_early"] = max(0, round((buffer if moved else 0) - spare))
                away = sum(e - a for a, e in day["busy"] if prev["end_min"] <= a and e <= b["start_min"])
                if away and spare < away:
                    conflicts.append(f"{engine.date_label_ko(day['date'])} 비워 둔 시간 앞뒤로 이동 {move:.0f}분이 {away - spare:.0f}분 모자랍니다. 그 시간 안에 이동해야 합니다.")
                rest = max(0.0, spare + prev["need_early"] - away)
                b["wait_before_min"], b["rest_before_min"], b["overlap_before_min"] = rest, rest, 0.0
                total_wait += rest
                rests.append(rest)
                if moved:
                    move_rests.append(rest)
                    moves.append({"mode": mode, "minutes": move})
                    travel.update(mode=mode, minutes=move)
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
    plan["min_move_rest_min"] = min(move_rests) if move_rests else None
    plan["moves"] = moves
    plan["busy_conflicts"] = conflicts
    plan["max_per_day"] = max((len(d["themes"]) for d in plan["days"]), default=0)


def _label_end(block: dict[str, Any]) -> None:
    block["end"], block["end_label"] = engine.format_clock(block["end_min"]), engine.format_clock_long(block["end_min"])


def check(plan: Mapping[str, Any]) -> list[str]:
    """되돌린 뒤의 검사: 정한 패기보다 더 일찍 끝내야 하는 테마가 없어야 한다."""
    return [f"{b['name']}을 {b['need_early']}분 일찍 끝내야 하는데 패기는 {b['pace']}분입니다." for d in plan["days"] for b in d["themes"] if b["need_early"] > b["pace"]]
