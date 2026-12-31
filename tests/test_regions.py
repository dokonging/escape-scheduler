"""분류(큰 분류 > 세부 지역) 편집 계산 테스트."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import regions  # noqa: E402

STORES = [{"id": "a", "name": "가", "region": "대구", "area": "동성로"}, {"id": "b", "name": "나", "region": "대구", "area": None}, {"id": "c", "name": "다", "region": "서울", "area": "홍대"}]
TREE = {"대구": ["동성로", "동구"], "서울": ["홍대"], "인천": []}


def test_every_store_has_a_row():
    assert regions.keys(TREE, STORES) == [("대구", "동성로"), ("대구", "동구"), ("대구", ""), ("서울", "홍대"), ("인천", "")]


def test_rename_move_and_delete():
    items = regions.keys(TREE, STORES)
    same = {k: k for k in items}
    tree, changes, lost = regions.regroup(STORES, same)
    assert tree == TREE and changes == {} and lost == []
    tree, changes, _ = regions.regroup(STORES, {**same, ("대구", "동성로"): ("경상", "대구")})
    assert changes == {"a": {"region": "경상", "area": "대구"}} and tree["경상"] == ["대구"]
    kept = {k: v for k, v in same.items() if k != ("대구", "동성로")}
    tree, changes, lost = regions.regroup(STORES, kept)
    assert changes == {"a": {"region": "대구", "area": "기타"}} and lost == ["가"]          # 큰 분류가 남아 있으면 그 안에 둔다
    tree, changes, lost = regions.regroup(STORES, {k: v for k, v in same.items() if k[0] != "대구"})
    assert {k: v["region"] for k, v in changes.items()} == {"a": "기타", "b": "기타"} and "기타" in tree and "대구" not in tree


def test_rest_means_everything_without_a_named_area():
    tree = {"서울": ["홍대"], "전라": []}
    assert regions.classify({"region": "서울", "area": None}, tree) == regions.classify({"region": "서울", "area": "(기타)"}, tree) == ("서울", "기타")
    assert regions.classify({"region": "전라"}, tree) == ("전라", "") and regions.classify({"region": "서울", "area": "홍대"}, tree) == ("서울", "홍대")


def test_city_is_found_under_a_wider_class():
    tree = {"경상": ["대구 동성로"], "서울": ["홍대"]}
    assert regions.covered(tree, "대구") == "경상" and regions.covered(tree, "부산") is None
    assert regions.map_query("경상", "대구 동성로") == "대구 동성로" and regions.map_query("서울", "홍대") == "서울 홍대"


def test_empty_cells_are_blank():
    assert regions.clean(float("nan")) == regions.clean(None) == "" and regions.clean("  부산  서면 ") == "부산 서면"


def test_wide_search_covers_every_district():
    seoul = regions.wide_places("서울")
    assert seoul[0] == "서울" and len(seoul) == 26 and "서울 강서구" in seoul
    assert {"대구", "부산 해운대구", "경남 창원"} <= set(regions.wide_places("경상")) and regions.wide_places("우리동네") == ["우리동네"]
    assert regions.in_region("서울 강서구 1", "서울") and not regions.in_region("경기 부천시 1", "서울") and regions.in_region("부산 중구", "경상")
    assert regions.in_area("서울 강남구 역삼동", "강남") and regions.in_area("대구 동구 신암동", "대구 동구")
    assert not regions.in_area("서울 마포구 서교동", "홍대") and not regions.in_area("부산 동구 초량동", "대구 동구")
