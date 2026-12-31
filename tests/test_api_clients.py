"""api_clients.py 테스트 (하버사인 추정 · 카카오 로컬/모빌리티 클라이언트 · 캐시 폴백)."""

from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import api_clients  # noqa: E402
import storage  # noqa: E402


class FakeResponse:
    def __init__(self, payload: dict, status_code: int = 200):
        self._payload = payload
        self.status_code = status_code
        self.text = json.dumps(payload)[:500]

    def json(self) -> dict:
        return self._payload


class FakeSession:
    def __init__(self, routes: dict | None = None):
        self.calls: list[dict] = []
        self.routes = routes or {}

    def get(self, url, params=None, headers=None, timeout=None):
        self.calls.append({"url": url, "params": dict(params or {}), "headers": dict(headers or {}), "timeout": timeout})
        for key, resp in self.routes.items():
            if key in url:
                return resp(params or {}) if callable(resp) else resp
        return FakeResponse({"documents": []})


def _dataset() -> dict:
    """시드 데이터. 좌표는 저장하지 않으므로 시험용 좌표를 넣는다."""
    ds = json.loads((ROOT / "data" / "themes.json").read_text(encoding="utf-8"))
    coords = {"seoul_escape_daegu": (35.868, 128.598), "earth_escape_daegu": (35.868, 128.594)}
    for s in ds["stores"]:
        s["lat"], s["lng"] = coords.get(s["id"], (None, None))
    return ds


# ---------------------------------------------------------------------------
# 하버사인 · 추정
# ---------------------------------------------------------------------------
def test_haversine_reasonable_distance():
    d = api_clients.haversine_km(37.5665, 126.9780, 37.4979, 127.0276)  # 시청 → 강남역 직선
    assert 8.0 < d < 10.5
    assert api_clients.haversine_km(35.87, 128.6, 35.87, 128.6) == 0


def test_estimate_minutes_ordering_by_mode():
    a = {"lat": 35.8684, "lng": 128.5982}
    b = {"lat": 35.8600, "lng": 128.6100}  # 약 1.3km 직선
    walk, mw = api_clients.estimate_minutes_from_coords(a, b, "walk")
    transit, mt = api_clients.estimate_minutes_from_coords(a, b, "transit")
    taxi, mx = api_clients.estimate_minutes_from_coords(a, b, "taxi")
    assert walk > transit > taxi
    assert mw["source"] == "haversine_estimate" and mw["estimated"] is True
    assert mw["distance_km"] > 1.0 and mw["straight_km"] > 0


def test_transit_for_short_distance_uses_walk():
    a = {"lat": 35.86844, "lng": 128.59819}
    b = {"lat": 35.86839, "lng": 128.59462}  # 약 0.32km
    walk, _ = api_clients.estimate_minutes_from_coords(a, b, "walk")
    transit, _ = api_clients.estimate_minutes_from_coords(a, b, "transit")
    assert transit == walk


def test_estimate_requires_coords():
    with pytest.raises(ValueError):
        api_clients.estimate_minutes_from_coords({"lat": None, "lng": None}, {"lat": 35.0, "lng": 128.0}, "walk")


# ---------------------------------------------------------------------------
# 카카오 로컬 API 클라이언트 (가짜 세션)
# ---------------------------------------------------------------------------
def test_kakao_local_search_address_and_keyword():
    def address_route(params):
        return FakeResponse(
            {
                "documents": [
                    {
                        "address_name": "대구 동구 신암동 1-1",
                        "y": "35.8712",
                        "x": "128.6235",
                        "road_address": {"address_name": "대구광역시 동구 장등로 36-1"},
                    }
                ]
            }
        )

    def keyword_route(params):
        return FakeResponse(
            {
                "documents": [
                    {"place_name": "플러스이스케이프", "road_address_name": "대구광역시 동구 장등로 36-1", "address_name": "대구 동구 신암동", "y": "35.8712", "x": "128.6235", "phone": "053-000-0000", "place_url": "http://place.map.kakao.com/1"}
                ]
            }
        )

    sess = FakeSession({"/search/address.json": address_route, "/search/keyword.json": keyword_route})
    client = api_clients.KakaoLocalClient("TEST_KEY", session=sess)

    addrs = client.search_address("대구 동구 장등로 36-1")
    assert addrs[0]["lat"] == 35.8712 and addrs[0]["lng"] == 128.6235
    assert addrs[0]["address"] == "대구광역시 동구 장등로 36-1"

    hits = client.search_keyword("플러스이스케이프")
    assert hits[0]["name"] == "플러스이스케이프" and hits[0]["place_url"].startswith("http")

    # 요청 URL·헤더 확인
    assert sess.calls[0]["url"] == "https://dapi.kakao.com/v2/local/search/address.json"
    assert sess.calls[0]["headers"]["Authorization"] == "KakaoAK TEST_KEY"
    assert sess.calls[1]["url"].endswith("/search/keyword.json")


def test_kakao_local_geocode_falls_back_to_keyword():
    def address_route(params):
        return FakeResponse({"documents": []})

    def keyword_route(params):
        if params.get("query") == "이름없는매장":
            return FakeResponse({"documents": []})
        return FakeResponse({"documents": [{"place_name": "플러스이스케이프", "road_address_name": "대구광역시 동구 장등로 36-1", "y": "35.8712", "x": "128.6235"}]})

    sess = FakeSession({"/search/address.json": address_route, "/search/keyword.json": keyword_route})
    client = api_clients.KakaoLocalClient("K", session=sess)
    hit = client.geocode_store({"id": "plus_escape", "name": "플러스이스케이프", "address": "대구광역시 동구 장등로 36-1 6층"})
    assert hit and hit["lat"] == 35.8712 and hit["source"] == "kakao_local_keyword"
    assert client.geocode_store({"id": "x", "name": "이름없는매장", "address": ""}) is None


def test_kakao_local_error_raises():
    sess = FakeSession({"/search/address.json": FakeResponse({"message": "bad key"}, status_code=401)})
    client = api_clients.KakaoLocalClient("BAD", session=sess)
    with pytest.raises(api_clients.KakaoApiError):
        client.search_address("아무거나")


def test_kakao_directions_client_parses_summary():
    sess = FakeSession(
        {
            "apis-navi.kakao.com": FakeResponse(
                {"routes": [{"summary": {"duration": 725.0, "distance": 3200, "fare": {"taxi": 6800}}}]}
            )
        }
    )
    client = api_clients.KakaoDirectionsClient("K", session=sess)
    r = client.route({"lng": 128.5982, "lat": 35.8684}, {"lng": 128.5946, "lat": 35.8684})
    assert r["minutes"] == 13.0 and r["distance_km"] == 3.2 and r["taxi_fare"] == 6800
    assert r["source"] == "kakao_mobility_directions" and r["estimated"] is False
    call = sess.calls[0]
    assert call["params"]["origin"] == "128.5982,35.8684"
    assert call["params"]["destination"] == "128.5946,35.8684"
    assert call["headers"]["Authorization"] == "KakaoAK K"


def test_kakao_directions_error_and_empty_routes():
    sess = FakeSession({"apis-navi.kakao.com": FakeResponse({"msg": "denied"}, status_code=403)})
    client = api_clients.KakaoDirectionsClient("K", session=sess)
    with pytest.raises(api_clients.KakaoApiError):
        client.route({"lng": 1, "lat": 2}, {"lng": 3, "lat": 4})
    sess2 = FakeSession({"apis-navi.kakao.com": FakeResponse({"routes": []})})
    with pytest.raises(api_clients.KakaoApiError):
        api_clients.KakaoDirectionsClient("K", session=sess2).route({"lng": 1, "lat": 2}, {"lng": 3, "lat": 4})


# ---------------------------------------------------------------------------
# KakaoTravelResolver: 내장 테이블 최우선 → 캐시 → 좌표(카카오/하버사인) → 폴백
# ---------------------------------------------------------------------------
def test_resolver_matrix_wins_and_coords_are_used_as_fallback(tmp_path: Path):
    ds = _dataset()
    data_dir = tmp_path / "data"
    shutil.copytree(ROOT / "data", data_dir)
    (data_dir / "submissions.json").write_text("[]", encoding="utf-8")
    st = storage.LocalStorage(data_dir)
    stores = {s["id"]: s for s in ds["stores"]}

    class FakeLocal:
        def __init__(self):
            self.calls = 0

        def geocode_store(self, store):
            self.calls += 1
            return {"lat": 35.87126, "lng": 128.62359, "address": "대구광역시 동구 장등로 36-1"}

    fake_local = FakeLocal()
    resolver = api_clients.KakaoTravelResolver(ds, storage=st, local_client=fake_local)

    # 1) 내장 테이블에 있는 값(대중교통 29분)은 그대로 최우선
    v, meta = resolver.lookup(stores["plus_escape"], stores["seoul_escape_daegu"], "transit")
    assert v == 29.0 and meta["estimated"] is False
    # 2) 테이블에 없는 mode(walk) → 플러스이스케이프 좌표를 카카오 로컬로 조회 → 하버사인 추정
    v2, meta2 = resolver.lookup(stores["plus_escape"], stores["seoul_escape_daegu"], "walk")
    assert mint_ok(v2) and meta2["source"] == "haversine_estimate" and meta2["estimated"] is True
    assert fake_local.calls >= 1
    # 3) 카카오에서 얻은 값은 저장하지 않는다
    assert st.get_travel_cache(stores["plus_escape"]["address"], stores["seoul_escape_daegu"]["address"], "walk") is None


def mint_ok(v: float) -> bool:
    return isinstance(v, float) and 10 <= v <= 60  # 약 3km 직선 → 도보 40분 안팎


def test_resolver_uses_kakao_mobility_for_taxi_when_available(tmp_path: Path):
    ds = _dataset()
    data_dir = tmp_path / "data"
    shutil.copytree(ROOT / "data", data_dir)
    (data_dir / "submissions.json").write_text("[]", encoding="utf-8")
    st = storage.LocalStorage(data_dir)
    stores = {s["id"]: s for s in ds["stores"]}

    class FakeDirections:
        def __init__(self):
            self.calls = 0

        def route(self, a, b):
            self.calls += 1
            return {"minutes": 4.0, "distance_km": 0.5, "taxi_fare": 4800, "source": "kakao_mobility_directions", "estimated": False}

    fd = FakeDirections()
    resolver = api_clients.KakaoTravelResolver(ds, storage=st, directions_client=fd)
    # 서이룸↔지구별: 테이블에 taxi 값이 없음 → 좌표(둘 다 있음) + 카카오모빌리티 길찾기
    v, meta = resolver.lookup(stores["seoul_escape_daegu"], stores["earth_escape_daegu"], "taxi")
    assert v == 4.0 and meta["source"] == "kakao_mobility_directions" and fd.calls == 1
    # walk 는 테이블 값 6분 유지 (길찾기 호출 없음)
    v2, meta2 = resolver.lookup(stores["seoul_escape_daegu"], stores["earth_escape_daegu"], "walk")
    assert v2 == 6.0 and fd.calls == 1
    # 같은 매장은 항상 0
    assert resolver.lookup(stores["earth_escape_daegu"], stores["earth_escape_daegu"], "taxi")[0] == 0.0


def test_resolver_falls_back_to_defaults_without_coords(tmp_path: Path):
    ds = _dataset()
    resolver = api_clients.KakaoTravelResolver(ds, storage=None)
    v, meta = resolver.lookup({"id": "unknown_a", "address": "어딘가"}, {"id": "unknown_b", "address": "저어딘가"}, "transit")
    assert v == 30.0 and meta["estimated"] is True


def test_build_travel_time_fn_without_kakao_key_and_status():
    ds = _dataset()
    resolver = api_clients.build_travel_time_fn(ds, storage=None, secrets={})
    assert isinstance(resolver, api_clients.KakaoTravelResolver)
    assert resolver.local_client is None and resolver.directions_client is None
    stores = {s["id"]: s for s in ds["stores"]}
    assert resolver(stores["plus_escape"], stores["seoul_escape_daegu"], "transit") == 29.0
    with_key = api_clients.build_travel_time_fn(ds, storage=None, secrets={"KAKAO_REST_API_KEY": "k"})
    assert with_key.local_client is not None and with_key.directions_client is not None
    assert api_clients.api_status({})["kakao_local"] is False
    assert api_clients.api_status({"KAKAO_REST_API_KEY": "k"})["kakao_local"] is True


# ---------------------------------------------------------------- 카카오맵 경로(도보·대중교통)
class RouteSession:
    def __init__(self, answers):
        self.answers, self.calls = answers, []

    def get(self, url, params=None, headers=None, timeout=None):
        self.calls.append((url.rsplit("/", 1)[1], params))
        status, body = self.answers[url.rsplit("/", 1)[1]]
        return type("Res", (), {"status_code": status, "json": lambda _s: body})()


A, B = {"id": "a", "address": "가", "lat": 35.86, "lng": 128.59}, {"id": "b", "address": "나", "lat": 35.90, "lng": 128.62}


def test_kakao_route_is_used_and_not_stored(tmp_path):
    session = RouteSession({
        "walk": (200, {"status": "OK", "route": {"properties": {"totalDistance": 5200, "totalTime": 4700}}}),
        "publictraffic": (200, {"status": "OK", "routes": [{"totalTime": 1900, "totalDistance": 6000}, {"totalTime": 1501, "totalDistance": 7000}]}),
    })
    shutil.copytree(Path(__file__).resolve().parents[1] / "data", tmp_path / "d")
    st = storage.LocalStorage(tmp_path / "d")
    resolver = api_clients.KakaoTravelResolver({}, storage=st, route_client=api_clients.KakaoRouteClient("k", session=session))
    minutes, meta = resolver.lookup(A, B, "transit")
    assert minutes == 26 and meta["source"] == "kakao_map_route" and meta["estimated"] is False   # 가장 빠른 경로를 분으로 올림
    assert resolver.lookup(A, B, "walk")[0] == 79 and resolver.lookup(B, A, "walk")[0] == 79
    assert [c[0] for c in session.calls] == ["publictraffic", "walk"]                              # 한 번 계산하는 동안은 다시 묻지 않는다
    assert session.calls[0][1] == {"start_x": 128.59, "start_y": 35.86, "end_x": 128.62, "end_y": 35.90}
    assert st.get_travel_cache("가", "나", "transit") is None


def test_kakao_route_failure_falls_back_and_stops():
    session = RouteSession({"walk": (400, {"code": -10}), "publictraffic": (200, {"status": "NO_RESULTS"})})
    client = api_clients.KakaoRouteClient("k", session=session)
    resolver = api_clients.KakaoTravelResolver({}, route_client=client)
    assert resolver.lookup(A, B, "transit")[1]["source"] == "haversine_estimate" and not client.stopped   # 경로가 없으면 추정
    assert resolver.lookup(A, B, "walk")[1]["source"] == "haversine_estimate" and client.stopped           # 한도 초과면 더 부르지 않는다
    assert resolver.lookup(A, {**B, "id": "c", "address": "다"}, "walk")[1]["estimated"] and len(session.calls) == 2


def test_escape_rooms_are_found_and_matched_by_place_id():
    doc = lambda i, name, category="여가시설 > 방탈출카페": {"id": str(i), "place_name": name, "category_name": category, "address_name": "주소", "x": "127.0", "y": str(37 + i / 100), "place_url": f"http://place.map.kakao.com/{i}"}  # noqa: E731
    pages = {1: [doc(i, f"매장{i}") for i in range(14)] + [doc(99, "보드게임카페", "여가시설 > 보드카페")], 2: [doc(20, "마지막")]}

    class Session:
        def get(self, url, params=None, headers=None, timeout=None):
            return type("Res", (), {"status_code": 200, "json": lambda _s: {"documents": pages.get(params.get("page", 1), [])}})()

    client = api_clients.KakaoLocalClient("k", session=Session())
    names = [h["name"] for h in client.find_escape_rooms("서울 홍대")]
    assert len(names) == 15 and "마지막" in names and "보드게임카페" not in names
    assert client.geocode_store({"name": "내가 적은 이름", "kakao_id": "5"})["lat"] == 37.05   # 이름이 달라도 장소 번호로 찾는다


def test_rest_leaves_out_stores_of_known_areas(monkeypatch):
    hit = lambda i, address, lat, lng: {"id": i, "name": f"방탈출{i}", "category": "방탈출카페", "address": address, "address_name": address, "lat": lat, "lng": lng}  # noqa: E731
    hongdae = [hit("h1", "서울 마포구 서교동 1", 37.555, 126.923), hit("h2", "서울 마포구 서교동 2", 37.556, 126.924)]
    gangnam, gangseo = hit("g", "서울 강남구 역삼동 1", 37.50, 127.03), hit("s", "서울 강서구 화곡동 1", 37.54, 126.84)
    answers = {"서울": [*hongdae, gangnam], "서울 강서구": [gangseo, hit("b", "경기 부천시 1", 37.5, 126.78)], "서울 홍대": [*hongdae, gangseo]}   # 이름 검색에 먼 곳이 섞여도
    client = api_clients.KakaoLocalClient("k", session=object())
    monkeypatch.setattr(client, "find_escape_rooms", lambda place: answers.get(place, []))
    assert [h["id"] for h in client.find_rest("서울", ["홍대", "강남"])] == ["s"]

    def broken(place):
        if place == "서울 홍대":
            raise api_clients.KakaoApiError("429")
        return answers.get(place, [])

    monkeypatch.setattr(client, "find_escape_rooms", broken)
    with pytest.raises(api_clients.KakaoApiError):   # 뺄 매장을 모르면 잘못된 목록을 보여 주지 않는다
        client.find_rest("서울", ["홍대", "강남"])
