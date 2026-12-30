"""travel.py — 이동수단 추천과 매장을 옮길 때의 여유.

엔진은 "두 매장 사이에 몇 분"만 물어본다. 여기서 그 답을 정한다.
- 추천(auto): 매장 쌍마다 걸어갈지, 대중교통을 탈지, 택시·자차를 탈지 고른다.
- 여유(buffer): 여유로운 일정이면 실제 이동시간에 더해 엔진에 알려 준다. 같은 매장에서는 더하지 않는다.
"""

from __future__ import annotations

from typing import Any, Mapping

MODE_NAMES = {"auto": "🧭 이동수단 추천", "transit": "🚌 대중교통", "walk": "🚶 도보", "taxi": "🚕 택시·자차"}
WALK_MAX = 15     # 걸어서 이 시간 안이면 도보
TAXI_GAIN = 15    # 택시·자차가 대중교통보다 이만큼 빠르면 택시·자차
AUTO_RULE = f"걸어서 {WALK_MAX}분 이내면 도보, 멀면 대중교통, 택시·자차가 {TAXI_GAIN}분 이상 빠르면 택시·자차를 추천합니다."


class Planner:
    """engine 의 travel_time_fn 자리에 넣는 계산기. ``chosen`` 에 매장 쌍마다 고른 이동수단이 남는다."""

    def __init__(self, base: Any, mode: str, buffer: int = 0):
        self.base, self.mode, self.buffer = base, mode, buffer
        self.chosen: dict[frozenset, tuple[str, float]] = {}

    def pick(self, a: Mapping[str, Any], b: Mapping[str, Any]) -> tuple[str, float, dict[str, Any]]:
        if self.mode != "auto":
            return (self.mode, *self.base.lookup(a, b, self.mode))
        found = {m: self.base.lookup(a, b, m) for m in ("walk", "transit", "taxi")}
        known = {m: v for m, v in found.items() if not v[1].get("fallback")}   # 다른 수단의 값이나 기본값으로 때운 것은 뺀다
        if not known:   # 이동시간을 모르는 매장끼리: 같은 동네면 도보, 아니면 대중교통 기본값
            near = a.get("area") and a.get("area") == b.get("area") and a.get("region") == b.get("region")
            best = "walk" if near else "transit"
        elif "walk" in known and known["walk"][0] <= WALK_MAX:
            best = "walk"
        elif "taxi" in known and ("transit" not in known or known["transit"][0] - known["taxi"][0] >= TAXI_GAIN):
            best = "taxi"
        else:
            best = "transit" if "transit" in known else "walk"
        return (best, *found[best])

    def lookup(self, a: Mapping[str, Any], b: Mapping[str, Any], _mode: str = "transit") -> tuple[float, dict[str, Any]]:
        if a.get("id") == b.get("id"):
            return 0.0, {"source": "same_store", "estimated": False}
        mode, minutes, meta = self.pick(a, b)
        self.chosen[frozenset((a.get("id"), b.get("id")))] = (mode, float(minutes))
        return float(minutes) + self.buffer, meta

    def __call__(self, a: Mapping[str, Any], b: Mapping[str, Any], mode: str = "transit") -> float:
        return self.lookup(a, b, mode)[0]
