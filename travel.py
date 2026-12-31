"""travel.py — 이동수단 추천과 매장을 옮길 때의 여유.

엔진은 "두 매장 사이에 몇 분"만 물어본다. 여기서 그 답을 정한다.
- 추천(auto): 매장 쌍마다 걸어갈지, 대중교통을 탈지, 택시·자차를 탈지 고른다.
- 대중교통: 탈 만한 거리가 아니면 도보로 바꾼다.
- 여유(buffer): 여유로운 일정이면 실제 이동시간에 더해 엔진에 알려 준다. 같은 매장에서는 더하지 않는다.
"""

from __future__ import annotations

from typing import Any, Mapping

import regions

MODE_NAMES = {"auto": "🧭 이동수단 추천", "transit": "🚌 대중교통", "walk": "🚶 도보", "taxi": "🚕 택시·자차"}
WALK_MAX = 15     # 걸어서 이 시간 안이면 도보
WALK_NEAR = 10    # 대중교통을 골라도 걸어서 이 시간 안이면 도보(탈 버스가 없거나 기다리는 시간이 더 길다)
TAXI_GAIN = 15    # 택시·자차가 대중교통보다 이만큼 빠르면 택시·자차
AUTO_RULE = f"걸어서 {WALK_MAX}분 이내면 도보, 멀면 대중교통, 택시·자차가 {TAXI_GAIN}분 이상 빠르면 택시·자차를 추천합니다."


TRANSIT_RULE = f"대중교통을 골라도 걸어서 {WALK_NEAR}분 이내이거나 걷는 편이 더 빠르면 도보로 표시합니다."
SOURCES = {"kakao_map_route": "카카오맵 경로", "kakao_mobility_directions": "카카오 길찾기", "haversine_estimate": "직선거리로 추정", "default_estimate": "기본값"}


def source_text(meta: Mapping[str, Any]) -> str:
    """이동시간을 어디에서 얻었는지."""
    return SOURCES.get(str(meta.get("source")), "기본값" if meta.get("estimated") else "직접 확인한 값")


class Planner:
    """engine 의 travel_time_fn 자리에 넣는 계산기. ``chosen`` 에 매장 쌍마다 고른 이동수단이 남는다."""

    def __init__(self, base: Any, mode: str, buffer: int = 0):
        self.base, self.mode, self.buffer = base, mode, buffer
        self.chosen: dict[frozenset, tuple[str, float]] = {}
        self.sources: dict[frozenset, str] = {}

    def pick(self, a: Mapping[str, Any], b: Mapping[str, Any]) -> tuple[str, float, dict[str, Any]]:
        if self.mode in ("walk", "taxi"):
            return (self.mode, *self.base.lookup(a, b, self.mode))
        near = regions.plain_area(a.get("area")) not in ("", regions.NONE) and a.get("area") == b.get("area") and a.get("region") == b.get("region")
        walk = self.base.lookup(a, b, "walk")
        if not walk[1].get("fallback") and walk[0] <= (WALK_MAX if self.mode == "auto" else WALK_NEAR):
            return ("walk", *walk)   # 걸어갈 거리면 다른 수단은 찾아보지 않는다(카카오 무료 횟수 절약)
        found = {"walk": walk, "transit": self.base.lookup(a, b, "transit")}
        if self.mode == "auto":
            found["taxi"] = self.base.lookup(a, b, "taxi")
        known = {m: v for m, v in found.items() if not v[1].get("fallback")}   # 다른 수단의 값이나 기본값으로 때운 것은 뺀다
        if not known:   # 이동시간을 모르는 매장끼리: 같은 동네면 도보, 아니면 대중교통 기본값
            best = "walk" if near else "transit"
        elif self.mode == "transit":
            best = "walk" if "walk" in known and walk[0] <= found["transit"][0] else "transit"
        elif "taxi" in known and ("transit" not in known or known["transit"][0] - known["taxi"][0] >= TAXI_GAIN):
            best = "taxi"
        else:
            best = "transit" if "transit" in known else "walk"
        return (best, *found[best])

    def lookup(self, a: Mapping[str, Any], b: Mapping[str, Any], _mode: str = "transit") -> tuple[float, dict[str, Any]]:
        if a.get("id") == b.get("id"):
            return 0.0, {"source": "same_store", "estimated": False}
        mode, minutes, meta = self.pick(a, b)
        pair = frozenset((a.get("id"), b.get("id")))
        self.chosen[pair], self.sources[pair] = (mode, float(minutes)), source_text(meta)
        return float(minutes) + self.buffer, meta

    def __call__(self, a: Mapping[str, Any], b: Mapping[str, Any], mode: str = "transit") -> float:
        return self.lookup(a, b, mode)[0]
