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
    assert changes == {"a": {"region": "대구", "area": ""}} and lost == ["가"]          # 큰 분류가 남아 있으면 그 안에 둔다
    tree, changes, lost = regions.regroup(STORES, {k: v for k, v in same.items() if k[0] != "대구"})
    assert {k: v["region"] for k, v in changes.items()} == {"a": "기타", "b": "기타"} and "기타" in tree and "대구" not in tree


def test_bundle_keeps_city_name():
    moved = regions.bundle(regions.keys(TREE, STORES), ["대구"], "경상", True)
    tree, changes, lost = regions.regroup(STORES, moved)
    assert tree == {"경상": ["대구 동성로", "대구 동구", "대구"], "서울": ["홍대"], "인천": []} and not lost
    assert changes["b"] == {"region": "경상", "area": "대구"}
    assert regions.covered(tree, "대구") == "경상" and regions.covered(tree, "부산") is None
    assert regions.map_query("경상", "대구 동성로") == "대구 동성로" and regions.map_query("서울", "홍대") == "서울 홍대"


def test_empty_cells_are_blank():
    assert regions.clean(float("nan")) == regions.clean(None) == "" and regions.clean("  부산  서면 ") == "부산 서면"
