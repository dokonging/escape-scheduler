"""regions.py — 매장 분류(큰 분류 > 세부 지역)를 고칠 때의 계산. 화면과 저장은 app.py, storage.py 가 맡는다."""

from __future__ import annotations

from typing import Any, Mapping, Sequence

Key = tuple[str, str]   # (큰 분류, 세부 지역 또는 "")
NONE = "기타"           # 분류가 사라진 매장이 가는 곳
BROAD = ("경상", "전라", "충청", "강원", "수도권", "영남", "호남", NONE)   # 지도 검색어로는 쓸모없는 넓은 이름


def clean(value: Any) -> str:
    return " ".join(str(value).split())[:20] if value is not None and value == value else ""   # NaN 은 자기 자신과 다르다


def key_of(store: Mapping[str, Any]) -> Key:
    return (store.get("region") or NONE, store.get("area") or "")


def label(key: Key) -> str:
    return f"{key[0]} > {key[1]}" if key[1] else f"{key[0]} (세부 지역 없음)"


def keys(tree: Mapping[str, Sequence[str]], stores: Sequence[Mapping[str, Any]]) -> list[Key]:
    """표에 보여 줄 분류 목록. 세부 지역이 없는 큰 분류나 세부 지역을 안 정한 매장이 있으면 빈 세부 지역도 넣는다."""
    used = {key_of(s) for s in stores}
    out: list[Key] = []
    for region, areas in tree.items():
        out += [(region, a) for a in areas]
        if not areas or (region, "") in used:
            out.append((region, ""))
    return out


def tree_of(items: Sequence[Key]) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for region, area in items:
        areas = out.setdefault(region, [])
        if area and area not in areas:
            areas.append(area)
    return out


def regroup(stores: Sequence[Mapping[str, Any]], moved: Mapping[Key, Key], added: Sequence[Key] = ()) -> tuple[dict[str, list[str]], dict[str, dict[str, str]], list[str]]:
    """분류를 고친 결과.

    ``moved`` 는 {지금 분류: 새 분류}이고, 빠진 분류는 지운 것이다.
    돌려주는 값: (새 분류표, {매장 id: {"region","area"}} 중 바뀌는 것, 분류가 지워져 옮겨진 매장 이름)
    """
    tree = tree_of([*moved.values(), *added])
    changes: dict[str, dict[str, str]] = {}
    lost = []
    for s in stores:
        old = key_of(s)
        new = moved.get(old)
        if new is None:   # 지운 분류: 큰 분류가 남아 있으면 세부 지역만 비우고, 없으면 기타로 보낸다
            new = (old[0] if old[0] in tree else NONE, "")
            tree.setdefault(new[0], [])
            lost.append(str(s.get("name")))
        if new != old:
            changes[s["id"]] = {"region": new[0], "area": new[1]}
    return tree, changes, lost


def bundle(items: Sequence[Key], chosen: Sequence[str], name: str, keep_name: bool) -> dict[Key, Key]:
    """여러 큰 분류를 하나로 묶는다. 대구 > 동성로 → 경상 > 대구 동성로 (keep_name 이면 원래 이름을 앞에 붙인다)"""
    out: dict[Key, Key] = {}
    for region, area in items:
        if region not in chosen or region == name:
            out[(region, area)] = (region, area)
        elif keep_name:
            out[(region, area)] = (name, clean(area if area.startswith(region) else f"{region} {area}"))
        else:
            out[(region, area)] = (name, area)
    return out


def map_query(region: str, area: str | None) -> str:
    """지도에서 찾을 말. '경상' 같은 넓은 이름은 뺀다."""
    if area and region in BROAD:
        return area
    return f"{region} {area}" if area else region


def covered(tree: Mapping[str, Sequence[str]], city: str) -> str | None:
    """'대구'가 다른 큰 분류 아래에 들어가 있으면 그 큰 분류의 이름."""
    if city in tree:
        return city
    return next((r for r, areas in tree.items() if any(city in a.split() for a in areas)), None)
