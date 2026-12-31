"""api_clients.py — 외부 지도 API(카카오 로컬/모빌리티) 연동 + 이동시간 추정 · 폴백.

- ``KAKAO_REST_API_KEY`` 가 있으면
  - **카카오 로컬 API**(`dapi.kakao.com/v2/local/...`)로 매장 주소·좌표 조회(좌표가 null 인 매장 보완)
  - 좌표가 모두 있으면 **하버사인 거리 기반 이동시간 추정**
  - (선택, ``KAKAO_MOBILITY_REST_API_KEY`` 또는 같은 키) **카카오모빌리티 길찾기**로 택시 실측 시간
- 키가 없거나 호출 실패 시 → **내장 매장 간 이동시간 테이블(engine.TravelResolver)** 로 자동 폴백.
- 결과는 ``travel_cache``(Supabase 테이블 또는 로컬 메모리)에 캐싱해 무료 할당량을 아낀다.

주의: 코로리·빠방 등 외부 서비스의 약관상 무단 크롤링은 하지 않습니다. 이 모듈은 공식 지도 API만 사용합니다.
"""

from __future__ import annotations

import html
import math
import re
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Mapping

try:
    import requests
except Exception:  # pragma: no cover  # noqa: BLE001
    requests = None  # type: ignore[assignment]

import engine
import regions as region_tools


class KakaoApiError(RuntimeError):
    """카카오 API 호출 실패."""


# ---------------------------------------------------------------------------
# 하버사인 + 속도 기반 추정
# ---------------------------------------------------------------------------
WALK_SPEED_KMH = 4.5
TRANSIT_SPEED_KMH = 16.0
TRANSIT_WAIT_MIN = 8.0
TAXI_SPEED_KMH = 22.0
TAXI_BASE_MIN = 4.0
SHORT_TRIP_KM = 0.6  # 이보다 짧으면 대중교통도 도보로 처리


def haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    """두 좌표 사이 직선거리(km)."""
    r = 6371.0088
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlmb = math.radians(lng2 - lng1)
    a = math.sin(dphi / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dlmb / 2) ** 2
    return 2 * r * math.asin(min(1.0, math.sqrt(a)))


def estimate_minutes_from_coords(store_a: Mapping[str, Any], store_b: Mapping[str, Any], mode: str = "transit") -> tuple[float, dict[str, Any]]:
    """좌표만 있을 때 이동수단별 이동시간 추정(분, 올림). 도로 우회를 감안해 직선거리 × 1.25 배율."""
    lat1, lng1 = store_a.get("lat"), store_a.get("lng")
    lat2, lng2 = store_b.get("lat"), store_b.get("lng")
    if None in (lat1, lng1, lat2, lng2):
        raise ValueError("좌표가 없는 매장입니다.")
    straight = haversine_km(float(lat1), float(lng1), float(lat2), float(lng2))
    road_km = straight * 1.25
    if mode == "walk":
        minutes = road_km / WALK_SPEED_KMH * 60.0
    elif mode == "taxi":
        minutes = road_km / TAXI_SPEED_KMH * 60.0 + TAXI_BASE_MIN
    else:  # transit
        if road_km < SHORT_TRIP_KM:
            minutes = road_km / WALK_SPEED_KMH * 60.0
        else:
            minutes = road_km / TRANSIT_SPEED_KMH * 60.0 + TRANSIT_WAIT_MIN
    minutes = float(max(1, math.ceil(minutes)))
    return minutes, {
        "source": "haversine_estimate",
        "estimated": True,
        "distance_km": round(road_km, 2),
        "straight_km": round(straight, 3),
    }


# ---------------------------------------------------------------------------
# 카카오 로컬 API (주소/키워드 검색)
# ---------------------------------------------------------------------------
class KakaoLocalClient:
    BASE = "https://dapi.kakao.com/v2/local"

    def __init__(self, rest_api_key: str, timeout: float = 5.0, session: Any | None = None):
        if requests is None:
            raise KakaoApiError("requests 패키지가 필요합니다.")
        self.rest_api_key = rest_api_key
        self.timeout = timeout
        self._session = session or requests.Session()

    def _get(self, path: str, params: Mapping[str, Any]) -> dict[str, Any]:
        url = path if path.startswith("https://") else f"{self.BASE}{path}"
        try:
            res = self._session.get(url, params=dict(params), headers={"Authorization": f"KakaoAK {self.rest_api_key}"}, timeout=self.timeout)
        except Exception as exc:  # noqa: BLE001
            raise KakaoApiError(f"카카오 로컬 API 네트워크 오류: {exc}") from exc
        if res.status_code != 200:
            raise KakaoApiError(f"카카오 로컬 API 오류 {res.status_code}: {res.text[:200]}")
        return res.json()

    def search_address(self, query: str, size: int = 5) -> list[dict[str, Any]]:
        data = self._get("/search/address.json", {"query": query, "size": size})
        out = []
        for doc in data.get("documents", []):
            road = doc.get("road_address") or {}
            out.append(
                {
                    "address": road.get("address_name") or doc.get("address_name"),
                    "address_name": doc.get("address_name"),
                    "lat": float(doc["y"]),
                    "lng": float(doc["x"]),
                    "source": "kakao_local_address",
                }
            )
        return out

    def search_keyword(self, query: str, x: float | None = None, y: float | None = None, radius: int | None = None, size: int = 5, page: int = 1) -> list[dict[str, Any]]:
        params: dict[str, Any] = {"query": query, "size": size, **({"page": page} if page > 1 else {})}
        if x is not None and y is not None:
            params.update({"x": x, "y": y, "sort": "distance"})
            if radius:
                params["radius"] = radius
        data = self._get("/search/keyword.json", params)
        out = []
        for doc in data.get("documents", []):
            out.append(
                {
                    "id": str(doc.get("id") or ""),
                    "category": doc.get("category_name") or "",
                    "name": doc.get("place_name"),
                    "address": doc.get("road_address_name") or doc.get("address_name"),
                    "address_name": doc.get("address_name"),
                    "lat": float(doc["y"]),
                    "lng": float(doc["x"]),
                    "phone": doc.get("phone"),
                    "place_url": doc.get("place_url"),
                    "source": "kakao_local_keyword",
                }
            )
        return out

    def find_escape_rooms(self, place: str, pages: int = 3) -> list[dict[str, Any]]:
        """'서울 홍대' 근처의 방탈출 매장. 결과는 화면에 보여 주기만 하고 저장하지 않는다(장소 ID 와 링크만 저장 가능)."""
        found: dict[str, dict[str, Any]] = {}
        for page in range(1, pages + 1):
            hits = self.search_keyword(f"{place} 방탈출", size=15, page=page)
            new = [h for h in hits if h["id"] not in found]
            for h in new:
                found[h["id"]] = h
            if len(hits) < 15 or not new:
                break
        return [h for h in found.values() if "방탈출" in h["category"] or "방탈출" in str(h["name"]) or "이스케이프" in str(h["name"])]

    def search_docs(self, query: str, size: int = 15) -> list[dict[str, str]]:
        """다음 웹문서 검색 결과 [{"text": 제목과 요약, "url"}]. https://developers.kakao.com/docs/ko/daum-search/dev-guide"""
        data = self._get("https://dapi.kakao.com/v2/search/web", {"query": query, "size": size})
        plain = lambda v: html.unescape(re.sub(r"</?b>", "", str(v or "")))  # noqa: E731
        return [{"text": f"{plain(d.get('title'))} {plain(d.get('contents'))}".strip(), "url": str(d.get("url") or "")} for d in data.get("documents") or []]

    def search_web(self, query: str, size: int = 15) -> list[str]:
        """웹문서 검색 결과의 주소들."""
        return [d["url"] for d in self.search_docs(query, size)]

    def find_rest(self, region: str, areas: list[str]) -> list[dict[str, Any]]:
        """그 지역의 방탈출 매장 가운데 ``areas``(이미 정한 세부 지역) 어디에도 속하지 않는 곳."""
        wide = region_tools.wide_places(region)
        queries = [region_tools.map_query(region, a) for a in areas]

        def ask(place: str) -> list[dict[str, Any]] | None:
            try:
                return self.find_escape_rooms(place)
            except KakaoApiError as exc:
                print(f"[kakao] '{place}' 검색 실패: {str(exc)[:40]}")
                return None

        with ThreadPoolExecutor(max_workers=6) as pool:
            answers = list(pool.map(ask, [*wide, *queries]))
        if any(a is None for a in answers):   # 일부만 찾으면 다른 세부 지역의 매장이 섞일 수 있다
            raise KakaoApiError("일부 검색이 실패했습니다.")
        taken: set[str] = set()
        for hits in answers[len(wide):]:   # 세부 지역 이름으로 찾은 매장 중 한가운데에서 3km 안은 그 세부 지역의 매장으로 본다
            if hits:
                lat, lng = (sorted(h[k] for h in hits)[len(hits) // 2] for k in ("lat", "lng"))
                taken |= {h["id"] for h in hits if haversine_km(lat, lng, h["lat"], h["lng"]) <= 3}
        rest = {h["id"]: h for hits in answers[: len(wide)] for h in hits}
        address = lambda h: h.get("address_name") or h.get("address")  # noqa: E731
        out = [h for h in rest.values() if h["id"] not in taken and region_tools.in_region(address(h), region) and not any(region_tools.in_area(address(h), a) for a in areas)]
        return sorted(out, key=lambda h: str(address(h)))

    def geocode_store(self, store: Mapping[str, Any]) -> dict[str, Any] | None:
        """매장의 카카오 장소 ID → 주소 → 이름 순서로 좌표를 찾는다."""
        if store.get("kakao_id"):
            try:
                hit = next((h for h in self.search_keyword(str(store.get("name")), size=15) if h["id"] == str(store["kakao_id"])), None)
                if hit:
                    return hit
            except KakaoApiError:
                pass
        address = store.get("address")
        if address:
            try:
                hits = self.search_address(str(address), size=1)
                if hits:
                    return hits[0]
            except KakaoApiError:
                pass
        name = store.get("name")
        if name:
            try:
                hits = self.search_keyword(str(name), size=1)
                if hits:
                    hit = hits[0]
                    hit["source"] = "kakao_local_keyword"
                    return hit
            except KakaoApiError:
                pass
        return None


# ---------------------------------------------------------------------------
# 카카오모빌리티 길찾기 (선택)
# ---------------------------------------------------------------------------
class KakaoDirectionsClient:
    BASE = "https://apis-navi.kakao.com/v1/directions"

    def __init__(self, rest_api_key: str, timeout: float = 6.0, session: Any | None = None):
        if requests is None:
            raise KakaoApiError("requests 패키지가 필요합니다.")
        self.rest_api_key = rest_api_key
        self.timeout = timeout
        self._session = session or requests.Session()

    def route(self, store_a: Mapping[str, Any], store_b: Mapping[str, Any]) -> dict[str, Any]:
        """자동차 경로 요약(분). 실패 시 KakaoApiError."""
        params = {
            "origin": f"{store_a['lng']},{store_a['lat']}",
            "destination": f"{store_b['lng']},{store_b['lat']}",
            "priority": "RECOMMEND",
            "summary": "true",
        }
        try:
            res = self._session.get(self.BASE, params=params, headers={"Authorization": f"KakaoAK {self.rest_api_key}"}, timeout=self.timeout)
        except Exception as exc:  # noqa: BLE001
            raise KakaoApiError(f"카카오모빌리티 네트워크 오류: {exc}") from exc
        if res.status_code != 200:
            raise KakaoApiError(f"카카오모빌리티 오류 {res.status_code}: {res.text[:200]}")
        data = res.json()
        routes = data.get("routes") or []
        if not routes:
            raise KakaoApiError("경로를 찾지 못했습니다.")
        summary = routes[0].get("summary") or {}
        duration_s = summary.get("duration")
        if duration_s is None:
            raise KakaoApiError("응답에 duration 이 없습니다.")
        fare = summary.get("fare") or {}
        return {
            "minutes": float(math.ceil(float(duration_s) / 60.0)),
            "distance_km": round(float(summary.get("distance", 0)) / 1000.0, 2),
            "taxi_fare": fare.get("taxi"),
            "source": "kakao_mobility_directions",
            "estimated": False,
        }


# ---------------------------------------------------------------------------
# 카카오맵 경로 조회: 도보 · 대중교통 (2026-07-21 공개, 각각 하루 1,000건 무료)
# ---------------------------------------------------------------------------
class KakaoRouteClient:
    """https://developers.kakao.com/docs/ko/kakaomap/rest-api"""

    BASE = "https://dapi.kakao.com/v2/routing"

    def __init__(self, rest_api_key: str, timeout: float = 4.0, session: Any | None = None):
        if requests is None:
            raise KakaoApiError("requests 패키지가 필요합니다.")
        self.rest_api_key = rest_api_key
        self.timeout = timeout
        self._session = session or requests.Session()
        self.stopped = False   # 키 오류나 한도 초과면 이번 계산에서는 더 부르지 않는다

    def route(self, store_a: Mapping[str, Any], store_b: Mapping[str, Any], mode: str) -> dict[str, Any] | None:
        """걸리는 시간(분)과 거리. 경로가 없으면 None, 호출이 안 되면 KakaoApiError."""
        if self.stopped:
            raise KakaoApiError("카카오맵 경로 조회를 멈춘 상태입니다.")
        params = {"start_x": store_a["lng"], "start_y": store_a["lat"], "end_x": store_b["lng"], "end_y": store_b["lat"]}
        try:
            res = self._session.get(
                f"{self.BASE}/{'walk' if mode == 'walk' else 'publictraffic'}", params=params, headers={"Authorization": f"KakaoAK {self.rest_api_key}"}, timeout=self.timeout
            )
            data = res.json() if res.status_code == 200 else None
        except Exception as exc:  # noqa: BLE001
            self.stopped = True
            raise KakaoApiError(f"카카오맵 연결 오류: {type(exc).__name__}") from exc
        if not isinstance(data, dict):
            self.stopped = True
            print(f"[kakao] 경로 조회 오류 {res.status_code}")
            raise KakaoApiError(f"카카오맵 오류 {res.status_code}")
        if data.get("status") != "OK":
            return None
        if mode == "walk":
            options = [(data.get("route") or {}).get("properties") or {}]
        else:
            options = [r.get("properties") or r for r in data.get("routes") or []]
        options = [o for o in options if o.get("totalTime")]
        if not options:
            return None
        best = min(options, key=lambda o: o["totalTime"])
        return {
            "minutes": float(max(1, math.ceil(float(best["totalTime"]) / 60))),
            "distance_km": round(float(best.get("totalDistance") or 0) / 1000, 2),
            "source": "kakao_map_route",
            "estimated": False,
        }


# ---------------------------------------------------------------------------
# 카카오 연동 + 캐시 + 내장 테이블 폴백을 합친 이동시간 계산기
# ---------------------------------------------------------------------------
def _store_key(store: Mapping[str, Any]) -> str:
    return str(store.get("address") or store.get("name") or store.get("id") or "")


class KakaoTravelResolver(engine.TravelResolver):
    """``engine.TravelResolver`` 확장:

    1. 같은 매장 → 0
    2. 내장 테이블에 (쌍, mode) 값이 있으면 그 값(사람이 확인한 값) 최우선
    3. travel_cache(DB/메모리)에 있으면 사용
    4. 좌표 있으면: 도보·대중교통은 카카오맵 경로, 택시는 카카오모빌리티 길찾기 → 없으면 하버사인 추정
    5. 좌표가 없으면 카카오 로컬 API로 주소→좌표 조회(가능하면) 후 4번 반복, 그래도 없으면 내장 테이블 폴백

    카카오가 준 소요시간은 저장하지 않는다(카카오 데브톡 2026-10-15 운영진 답변). 한 번 계산하는 동안만 기억한다.
    """

    source_label = "kakao_aware"

    def __init__(
        self,
        dataset: Mapping[str, Any] | None = None,
        storage: Any | None = None,
        local_client: KakaoLocalClient | None = None,
        directions_client: KakaoDirectionsClient | None = None,
        route_client: KakaoRouteClient | None = None,
    ):
        super().__init__(dataset)
        self.storage = storage
        self.local_client = local_client
        self.directions_client = directions_client
        self.route_client = route_client
        self._coords: dict[str, tuple[float, float]] = {}
        for s in (dataset or {}).get("stores") or []:
            if isinstance(s, Mapping) and s.get("id") and s.get("lat") is not None and s.get("lng") is not None:
                self._coords[str(s["id"])] = (float(s["lat"]), float(s["lng"]))
        self._memo: dict[tuple[str, str, str], tuple[float, dict[str, Any]]] = {}

    def _coords_for(self, store: Mapping[str, Any]) -> tuple[float, float] | None:
        sid = str(store.get("id") or "")
        if store.get("lat") is not None and store.get("lng") is not None:
            return float(store["lat"]), float(store["lng"])
        if sid in self._coords:
            return self._coords[sid]
        if self.local_client is not None:
            try:
                hit = self.local_client.geocode_store(store)
            except Exception:  # noqa: BLE001
                hit = None
            if hit:
                self._coords[sid] = (float(hit["lat"]), float(hit["lng"]))
                return self._coords[sid]
        return None

    def lookup(self, store_a: Mapping[str, Any], store_b: Mapping[str, Any], mode: str = "transit") -> tuple[float, dict[str, Any]]:
        a = store_a.get("id") if isinstance(store_a, Mapping) else store_a
        b = store_b.get("id") if isinstance(store_b, Mapping) else store_b
        if a == b:
            return 0.0, {"source": "same_store", "estimated": False}
        memo_key = (str(a), str(b), mode)
        if memo_key in self._memo:
            return self._memo[memo_key]
        rev_key = (str(b), str(a), mode)
        if rev_key in self._memo:  # 대칭성
            v, meta = self._memo[rev_key]
            self._memo[memo_key] = (v, meta)
            return v, meta

        sa = dict(store_a) if isinstance(store_a, Mapping) else {"id": a}
        sb = dict(store_b) if isinstance(store_b, Mapping) else {"id": b}
        pair = self.matrix.get(frozenset((a, b)))
        if pair and pair.get(mode) is not None:
            res = (float(pair[mode]), {"source": pair.get("_source") or "travel_matrix", "estimated": False, "distance_km": pair.get("_distance_km")})
            self._memo[memo_key] = res
            return res

        # 3) travel_cache
        okey, dkey = _store_key(sa), _store_key(sb)
        if self.storage is not None:
            cached = self.storage.get_travel_cache(okey, dkey, mode) or self.storage.get_travel_cache(dkey, okey, mode)
            if cached and cached.get("duration_min") is not None and not str(cached.get("source") or "").startswith("kakao"):
                payload = cached.get("payload") or {}
                res = (
                    float(cached["duration_min"]),
                    {
                        "source": cached.get("source") or "travel_cache",
                        "estimated": bool(payload.get("estimated", cached.get("source") != "kakao_mobility_directions")),
                        "distance_km": cached.get("distance_km"),
                        "cached": True,
                    },
                )
                self._memo[memo_key] = res
                return res

        # 4) 좌표 기반 계산
        ca, cb = self._coords_for(sa), self._coords_for(sb)
        if ca and cb:
            sa_xy = {**sa, "lat": ca[0], "lng": ca[1]}
            sb_xy = {**sb, "lat": cb[0], "lng": cb[1]}
            res: tuple[float, dict[str, Any]] | None = None
            if mode == "taxi" and self.directions_client is not None:
                try:
                    r = self.directions_client.route(sa_xy, sb_xy)
                    res = (float(r["minutes"]), {"source": r["source"], "estimated": False, "distance_km": r.get("distance_km"), "taxi_fare": r.get("taxi_fare")})
                except Exception:  # noqa: BLE001 - 길찾기 실패 시 추정으로 폴백
                    res = None
            if mode in ("walk", "transit") and self.route_client is not None:
                try:
                    r = self.route_client.route(sa_xy, sb_xy, mode)
                    if r:
                        res = (r["minutes"], {k: r[k] for k in ("source", "estimated", "distance_km")})
                except KakaoApiError:
                    res = None
            if res is None:
                try:
                    res = estimate_minutes_from_coords(sa_xy, sb_xy, mode)
                except ValueError:
                    res = None
            if res is not None:
                self._memo[memo_key] = res
                return res

        # 5) 내장 테이블 폴백(쌍의 가장 보수적인 값 / 기본 추정치)
        res = super().lookup(sa, sb, mode)
        self._memo[memo_key] = res
        return res


def build_travel_time_fn(
    dataset: Mapping[str, Any] | None,
    storage: Any | None = None,
    secrets: Mapping[str, Any] | None = None,
    allow_kakao: bool = True,
) -> KakaoTravelResolver:
    """app.py · CLI 어디서든 쓰는 이동시간 계산기 팩토리."""
    sec = dict(secrets or {})
    local_client = None
    directions_client = None
    route_client = None
    if allow_kakao and requests is not None:
        kakao_key = str(sec.get("KAKAO_REST_API_KEY") or "").strip()
        mobility_key = str(sec.get("KAKAO_MOBILITY_REST_API_KEY") or "").strip() or kakao_key
        if kakao_key:
            local_client = KakaoLocalClient(kakao_key)
            directions_client = KakaoDirectionsClient(mobility_key)
            route_client = KakaoRouteClient(kakao_key)
    return KakaoTravelResolver(dataset, storage=storage, local_client=local_client, directions_client=directions_client, route_client=route_client)


def api_status(secrets: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """UI 표시용 연결 상태."""
    sec = dict(secrets or {})
    kakao = bool(str(sec.get("KAKAO_REST_API_KEY") or "").strip())
    mobility = bool(str(sec.get("KAKAO_MOBILITY_REST_API_KEY") or "").strip())
    return {
        "kakao_local": kakao,
        "kakao_mobility": kakao and (mobility or True),  # 카카오모빌리티는 REST 키로도 시도 가능
        "requests_installed": requests is not None,
    }
