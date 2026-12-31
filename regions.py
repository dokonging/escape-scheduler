"""regions.py — 매장 분류(큰 분류 > 세부 지역)를 고칠 때의 계산. 화면과 저장은 app.py, storage.py 가 맡는다."""

from __future__ import annotations

import re
from typing import Any, Mapping, Sequence

Key = tuple[str, str]   # (큰 분류, 세부 지역 또는 "")
NONE = "기타"           # 분류가 사라진 매장이 가는 곳. 세부 지역에서는 "나머지"라는 뜻이다
BROAD = ("경상", "전라", "충청", "강원", "수도권", "영남", "호남", NONE)   # 지도 검색어로는 쓸모없는 넓은 이름


def clean(value: Any) -> str:
    return " ".join(str(value).split())[:20] if value is not None and value == value else ""   # NaN 은 자기 자신과 다르다


def key_of(store: Mapping[str, Any]) -> Key:
    return (store.get("region") or NONE, store.get("area") or "")


def plain_area(area: Any) -> str:
    """'(기타)', '기타.' 처럼 적은 것도 '기타' 하나로 본다."""
    text = clean(area)
    return NONE if re.sub(r"[^0-9A-Za-z가-힣]", "", text) == NONE else text


def classify(store: Mapping[str, Any], tree: Mapping[str, Sequence[str]]) -> Key:
    """화면에 쓰는 분류. 세부 지역을 나눠 둔 곳에서 세부 지역이 빈 매장은 '기타'이다."""
    region = store.get("region") or NONE
    return region, plain_area(store.get("area")) or (NONE if tree.get(region) else "")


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
        if new is None:   # 지운 분류: 큰 분류가 남아 있으면 그 안의 기타로, 없으면 큰 분류 기타로 보낸다
            new = (old[0], NONE if tree[old[0]] else "") if old[0] in tree else (NONE, "")
            tree.setdefault(new[0], [])
            lost.append(str(s.get("name")))
        if new != old:
            changes[s["id"]] = {"region": new[0], "area": new[1]}
    return tree, changes, lost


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


# ---------------------------------------------------------------------------
# '기타' 찾기: 지역을 구·시로 나눠 넓게 찾는다 (지도 검색은 한 번에 45곳까지만 준다)
# ---------------------------------------------------------------------------
DISTRICTS = {
    "서울": "강남구 강동구 강북구 강서구 관악구 광진구 구로구 금천구 노원구 도봉구 동대문구 동작구 마포구 서대문구 서초구 성동구 성북구 송파구 양천구 영등포구 용산구 은평구 종로구 중구 중랑구",
    "부산": "강서구 금정구 기장군 남구 동구 동래구 부산진구 북구 사상구 사하구 서구 수영구 연제구 영도구 중구 해운대구",
    "대구": "군위군 남구 달서구 달성군 동구 북구 서구 수성구 중구",
    "인천": "중구 제물포구 영종구 미추홀구 연수구 남동구 부평구 계양구 서구 검단구",
    "광주": "광산구 남구 동구 북구 서구",
    "대전": "대덕구 동구 서구 유성구 중구",
    "울산": "남구 동구 북구 울주군 중구",
    "세종": "",
    "경기": "고양 과천 광명 광주 구리 군포 김포 남양주 부천 성남 수원 시흥 안산 안성 안양 양주 오산 용인 의정부 이천 파주 평택 하남 화성",
    "강원": "강릉 동해 속초 원주 춘천",
    "충북": "제천 청주 충주",
    "충남": "공주 논산 당진 서산 아산 천안",
    "전북": "군산 익산 전주 정읍",
    "전남": "광양 나주 목포 순천 여수",
    "경북": "경산 경주 구미 김천 안동 포항",
    "경남": "거제 김해 양산 진주 창원 통영",
    "제주": "서귀포 제주시",
}
PROVINCES = {
    "경상": ("부산", "대구", "울산", "경북", "경남"), "영남": ("부산", "대구", "울산", "경북", "경남"),
    "전라": ("광주", "전북", "전남"), "호남": ("광주", "전북", "전남"),
    "충청": ("대전", "세종", "충북", "충남"), "수도권": ("서울", "인천", "경기"),
}


def provinces(region: str) -> tuple[str, ...]:
    """큰 분류가 뜻하는 시·도. 알 수 없으면 빈 값."""
    return PROVINCES.get(region) or ((region,) if region in DISTRICTS else ())


def wide_places(region: str) -> list[str]:
    """지역 전체를 훑을 검색어. 서울 → 서울, 서울 강남구, 서울 강동구, ..."""
    return [p for city in provinces(region) for p in (city, *(f"{city} {d}" for d in DISTRICTS[city].split()))] or [region]


def in_region(address: str, region: str) -> bool:
    known = provinces(region)
    return not known or str(address or "").startswith(known)


def in_area(address: str, area: str) -> bool:
    """주소에 세부 지역 이름이 들어 있는지. '강남'은 '서울 강남구'에 맞고, '홍대'처럼 주소에 없는 이름은 맞지 않는다."""
    words = str(address or "").split()
    return bool(area.split()) and all(any(w.startswith(a) for w in words) for a in area.split())
