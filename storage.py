"""storage.py — 데이터 접근 계층 (Supabase 실DB ↔ 로컬 JSON 자동 전환).

- secrets 에 ``SUPABASE_URL`` · ``SUPABASE_KEY`` 가 있으면 → **Supabase 실DB 모드**
- 없으면(또는 연결 실패) → **로컬 JSON 모드** (``data/themes.json``, ``data/submissions.json``)
  · 쓰기가 막힌 환경(재배포 시 초기화되는 Streamlit Cloud 등)에서도 앱이 100% 동작하도록
    실패 시 메모리 보관으로 자동 폴백한다.
- 제보는 ``pending`` 상태로 쌓이고, 관리자 승인 시 테마가 정식 DB(``approved``)로 반영된다.
- 앱에서만 쓰는 "1회성 임시 사용" 테마는 이 계층에 저장하지 않고 ``st.session_state`` 에만 둔다.
"""

from __future__ import annotations

import copy
import json
import os
import re
import threading
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Mapping

ROOT = Path(__file__).resolve().parent
DEFAULT_DATA_DIR = ROOT / "data"

SUBMISSION_STATUSES = ("pending", "approved", "rejected")


class StorageError(RuntimeError):
    """저장소 쓰기·연결 오류."""


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def read_secrets(secrets: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """secrets(dict 또는 streamlit secrets)를 평범한 dict 로 읽는다."""
    if secrets is not None:
        try:
            return {k: secrets[k] for k in secrets}  # type: ignore[union-attr]
        except TypeError:
            return dict(secrets)
    try:  # streamlit 이 없거나 secrets.toml 이 없어도 조용히 빈 dict
        import streamlit as st  # type: ignore

        return {k: st.secrets[k] for k in st.secrets}
    except Exception:  # noqa: BLE001
        return {}


# ---------------------------------------------------------------------------
# 테마 dict ↔ Supabase row 매핑 (schema.sql 의 themes 테이블과 1:1)
# ---------------------------------------------------------------------------
def whole(value: Any) -> int | None:
    """표의 칸이 정수라서 3.5 같은 값은 반올림해 넣고, 원래 값은 extra 에 둔다."""
    return None if value is None else int(float(value) + 0.5)


EXTRA_KEYS = ("store_address", "store_lat", "store_lng", "checked_at", "difficulty", "fear_level")


def theme_to_row(theme: Mapping[str, Any]) -> dict[str, Any]:
    rule = theme.get("open_rule") or {}
    store = theme.get("store") if isinstance(theme.get("store"), Mapping) else {}
    row: dict[str, Any] = {
        "id": str(theme["id"]),
        "store_id": theme.get("store_id") or store.get("id"),
        "store_name": theme.get("store_name") or store.get("name"),
        "region": theme.get("region") or store.get("region"),
        "name": theme.get("name"),
        "genre": theme.get("genre"),
        "duration_min": int(theme.get("duration_min") or 0),
        "min_players": theme.get("min_players"),
        "max_players": theme.get("max_players"),
        "price_per_person": theme.get("price_per_person"),
        "prepay_price_per_person": theme.get("prepay_price_per_person"),
        "price_table": theme.get("price_table"),
        "price_note": theme.get("price_note"),
        "time_slots": list(theme.get("time_slots") or []),
        "open_days_before": int(rule.get("days_before", 14)),
        "open_time": str(rule.get("time", "00:00")),
        "booking_url": theme.get("booking_url"),
        "note": theme.get("note"),
        "difficulty": whole(theme.get("difficulty")),
        "fear_level": whole(theme.get("fear_level")),
        "tight": bool(theme.get("tight", False)),
        "status": theme.get("status", "approved"),
        "source": theme.get("source"),
    }
    # row 를 최소한의 정보로 되돌릴 수 있도록 원본 스냅샷(매장 포함)도 함께 보관
    row["extra"] = {
        "store": dict(store) if store else None,
        "store_address": theme.get("store_address"),
        "store_lat": theme.get("store_lat"),
        "store_lng": theme.get("store_lng"),
        "price_unknown": bool(theme.get("price_unknown")),
        "open_rule_unknown": bool(theme.get("open_rule_unknown")),
        "hidden": bool(theme.get("hidden")),
        "checked_at": theme.get("checked_at"),
        "difficulty": theme.get("difficulty"),
        "fear_level": theme.get("fear_level"),
    }
    return row


def row_to_theme(row: Mapping[str, Any]) -> dict[str, Any]:
    extra = row.get("extra") or {}
    theme: dict[str, Any] = {
        "id": row.get("id"),
        "name": row.get("name"),
        "store_id": row.get("store_id"),
        "store_name": row.get("store_name"),
        "region": row.get("region"),
        "genre": row.get("genre"),
        "duration_min": row.get("duration_min"),
        "min_players": row.get("min_players"),
        "max_players": row.get("max_players"),
        "price_per_person": row.get("price_per_person"),
        "prepay_price_per_person": row.get("prepay_price_per_person"),
        "price_table": row.get("price_table"),
        "price_note": row.get("price_note"),
        "time_slots": list(row.get("time_slots") or []),
        "open_rule": {"days_before": row["open_days_before"] if row.get("open_days_before") is not None else 14, "time": row.get("open_time") or "00:00"},
        "booking_url": row.get("booking_url"),
        "note": row.get("note"),
        "difficulty": row.get("difficulty"),
        "fear_level": row.get("fear_level"),
        "tight": bool(row.get("tight")),
        "status": row.get("status") or "approved",
        "source": row.get("source"),
    }
    if theme["prepay_price_per_person"] is None:
        theme.pop("prepay_price_per_person")
    if theme["price_table"] is None:
        theme.pop("price_table")
    if extra.get("store"):
        theme["store"] = extra["store"]
    for k in ("price_unknown", "open_rule_unknown", "hidden"):
        if extra.get(k):
            theme[k] = True
    for k in EXTRA_KEYS:
        if extra.get(k) is not None:
            theme[k] = extra[k]
    return theme


def submission_themes(sub: Mapping[str, Any]) -> list[dict[str, Any]]:
    """제보 1건에 담긴 테마들. 매장 제보(type=store)는 여러 개, 예전 테마 제보는 1개."""
    payload = sub.get("payload") or {}
    themes = payload.get("themes") if payload.get("type") == "store" else [payload]
    return [{**copy.deepcopy(dict(t)), "status": "approved"} for t in themes or []]


# ---------------------------------------------------------------------------
# 공통 인터페이스
# ---------------------------------------------------------------------------
# 관리자가 정한 매장별 세부 지역은 submissions 표의 정해진 한 줄에 보관한다(새 표를 만들지 않아도 된다).
# 방문자(anon)는 RLS 때문에 pending 으로만 넣을 수 있으므로, approved 인 이 줄은 관리자만 쓸 수 있다.
SETTINGS_ID = "00000000-0000-4000-8000-000000000001"
EVALS_ID = "00000000-0000-4000-8000-000000000002"   # AI 평가 기록
MAX_EVALS = 10


def with_areas(stores: list[dict[str, Any]], areas: Mapping[str, Any]) -> list[dict[str, Any]]:
    """매장 목록에 관리자가 정한 세부 지역을 입힌다."""
    return [{**s, "area": areas[s["id"]] or None} if s.get("id") in areas else s for s in stores]


# kakao_id·kakao_url 은 카카오가 저장을 허용한 값이다(장소 ID 와 카카오맵 링크). 검색 결과의 주소·좌표·전화번호는 저장하지 않는다
STORE_FIELDS = ("name", "address", "booking_url", "region", "kakao_id", "kakao_url")


def with_store_info(stores: list[dict[str, Any]], info: Mapping[str, Any]) -> list[dict[str, Any]]:
    """관리자가 고친 매장 정보를 입힌다. 주소가 바뀌면 옛 좌표는 버린다."""
    out = []
    for s in stores:
        new = {k: v for k, v in (info.get(s.get("id")) or {}).items() if k in (*STORE_FIELDS, "sync") and v}
        moved = new.get("address") and new["address"] != s.get("address")
        out.append({**s, **new, **({"lat": None, "lng": None} if moved else {})})
    return out


def clean_store_info(info: Mapping[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {k: re.sub(r"\s+", " ", str(info.get(k) or "")).strip()[:200] for k in STORE_FIELDS if k in info}
    if isinstance(info.get("sync"), Mapping):   # {"kind": "eve", ...} 또는 자동 조회를 끄는 {"kind": "none"}
        out["sync"] = dict(info["sync"])
    return out


def clean_regions(regions: Mapping[str, Any]) -> dict[str, list[str]]:
    """{지역: [세부 지역, ...]}"""
    name = lambda v: re.sub(r"\s+", " ", str(v or "")).strip()[:20]  # noqa: E731
    return {name(k): list(dict.fromkeys(name(a) for a in v if name(a)))[:40] for k, v in regions.items() if name(k)}


def clean_areas(areas: Mapping[str, Any]) -> dict[str, str]:
    return {str(k): re.sub(r"\s+", " ", str(v or "")).strip()[:20] for k, v in areas.items()}


class BaseStorage:
    mode = "base"
    volatile = False
    fallback_reason: str | None = None
    can_review = True

    # --- 읽기 ---------------------------------------------------------------
    def dataset(self) -> dict[str, Any]:  # pragma: no cover - 자식 구현
        raise NotImplementedError

    def list_themes(self, status: str | None = "approved") -> list[dict[str, Any]]:
        themes = self.dataset().get("themes", [])
        if status is None:
            return themes
        return [t for t in themes if t.get("status", "approved") == status]

    def list_submissions(self, status: str | None = None) -> list[dict[str, Any]]:  # pragma: no cover
        raise NotImplementedError

    # --- 쓰기 ---------------------------------------------------------------
    def add_submission(self, payload: Mapping[str, Any], source_url: str | None = None, note: str | None = None) -> dict[str, Any]:  # pragma: no cover
        raise NotImplementedError

    def review_submission(self, submission_id: str, decision: str, review_note: str | None = None) -> dict[str, Any]:  # pragma: no cover
        raise NotImplementedError

    def upsert_theme(self, theme: Mapping[str, Any]) -> dict[str, Any]:  # pragma: no cover
        raise NotImplementedError

    def save_areas(self, areas: Mapping[str, Any]) -> None:  # pragma: no cover
        """{매장 id: 세부 지역} 전체를 저장한다."""
        raise NotImplementedError

    def save_store_info(self, store_id: str, info: Mapping[str, Any]) -> None:
        """매장 이름·주소·예약 페이지를 고친다."""
        self.save_stores_info({store_id: info})

    def save_stores_info(self, infos: Mapping[str, Mapping[str, Any]]) -> None:  # pragma: no cover
        """여러 매장의 정보를 한 번에 고친다. 주지 않은 항목은 그대로 둔다."""
        raise NotImplementedError

    def save_regions(self, regions: Mapping[str, Any]) -> None:  # pragma: no cover
        """관리자가 정한 지역 분류 {지역: [세부 지역]} 전체를 저장한다."""
        raise NotImplementedError

    def save_layout(self, regions: Mapping[str, Any], stores: Mapping[str, Mapping[str, str]]) -> None:  # pragma: no cover
        """분류표와, 그에 따라 옮겨지는 매장들의 {"region","area"} 를 한 번에 저장한다."""
        raise NotImplementedError

    def evals(self) -> list[dict[str, Any]]:  # pragma: no cover
        """AI 평가 기록. 오래된 것부터."""
        raise NotImplementedError

    def save_eval(self, run: Mapping[str, Any]) -> None:  # pragma: no cover
        """평가 한 번의 결과를 남긴다. 최근 것만 보관한다."""
        raise NotImplementedError

    def add_stores(self, stores: list[Mapping[str, Any]]) -> None:  # pragma: no cover
        """테마가 아직 없는 매장도 목록에 등록한다. 여러 곳을 한 번에 저장한다."""
        raise NotImplementedError

    def add_store(self, store: Mapping[str, Any]) -> None:
        self.add_stores([store])

    def remove_stores(self, store_ids: list[str]) -> None:  # pragma: no cover
        """관리자가 등록한 매장을 목록에서 뺀다. 테마가 있으면 거절한다."""
        raise NotImplementedError

    def remove_store(self, store_id: str) -> None:
        self.remove_stores([store_id])

    def record_themes(self, themes: list[Mapping[str, Any]]) -> int:  # pragma: no cover
        """예약 페이지에서 처음 읽은 테마를 목록에 남긴다. 이미 있는 테마는 건드리지 않는다. 남긴 개수를 돌려준다."""
        raise NotImplementedError

    # --- 이동시간 캐시(travel_cache) ----------------------------------------
    def get_travel_cache(self, origin_key: str, dest_key: str, mode: str) -> dict[str, Any] | None:  # pragma: no cover
        raise NotImplementedError

    def set_travel_cache(
        self,
        origin_key: str,
        dest_key: str,
        mode: str,
        duration_min: float,
        distance_km: float | None = None,
        source: str | None = None,
        payload: Mapping[str, Any] | None = None,
        ttl_days: int = 30,
    ) -> None:  # pragma: no cover
        raise NotImplementedError


# ---------------------------------------------------------------------------
# 로컬 JSON 모드
# ---------------------------------------------------------------------------
class LocalStorage(BaseStorage):
    """``data/themes.json`` + ``data/submissions.json`` 기반. 파일 쓰기가 막히면 메모리 보관."""

    mode = "local"

    def __init__(self, data_dir: str | Path | None = None):
        self.data_dir = Path(data_dir) if data_dir else DEFAULT_DATA_DIR
        self.themes_path = self.data_dir / "themes.json"
        self.submissions_path = self.data_dir / "submissions.json"
        self._lock = threading.RLock()
        self._travel_cache: dict[tuple[str, str, str], dict[str, Any]] = {}
        self.areas_path = self.data_dir / "areas.json"
        try:
            self._areas = clean_areas(json.loads(self.areas_path.read_text(encoding="utf-8")))
        except (OSError, ValueError, AttributeError):
            self._areas = {}
        self.store_info_path = self.data_dir / "store_info.json"
        try:
            self._store_info = dict(json.loads(self.store_info_path.read_text(encoding="utf-8")))
        except (OSError, ValueError, TypeError):
            self._store_info = {}
        self.regions_path = self.data_dir / "regions.json"
        try:
            self._regions = clean_regions(json.loads(self.regions_path.read_text(encoding="utf-8")))
        except (OSError, ValueError, AttributeError, TypeError):
            self._regions = {}
        self.evals_path = self.data_dir / "evals.json"
        try:
            self._evals = list(json.loads(self.evals_path.read_text(encoding="utf-8")))
        except (OSError, ValueError, TypeError):
            self._evals = []
        with self._lock:
            self._dataset: dict[str, Any] = json.loads(self.themes_path.read_text(encoding="utf-8"))
            self._submissions: list[dict[str, Any]] = self._load_submissions()
        if not self._dataset.get("themes"):
            self._dataset["themes"] = []

    def _load_submissions(self) -> list[dict[str, Any]]:
        try:
            raw = json.loads(self.submissions_path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                raw = raw.get("submissions", [])
            return list(raw) if isinstance(raw, list) else []
        except FileNotFoundError:
            return []
        except Exception:  # noqa: BLE001 - 손상된 파일이면 빈 목록으로 시작
            return []

    def _write_json(self, path: Path, data: Any) -> bool:
        try:
            tmp = path.with_suffix(path.suffix + ".tmp")
            tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
            tmp.replace(path)
            return True
        except OSError:
            self.volatile = True  # 쓰기 불가 → 메모리 보관으로 계속 동작
            return False

    # --- 읽기 ---------------------------------------------------------------
    def dataset(self) -> dict[str, Any]:
        with self._lock:
            data = copy.deepcopy(self._dataset)
            data["stores"] = with_store_info(with_areas(data.get("stores") or [], self._areas), self._store_info)
            data["regions"] = copy.deepcopy(self._regions)
            return data

    def save_areas(self, areas: Mapping[str, Any]) -> None:
        with self._lock:
            self._areas = {**self._areas, **clean_areas(areas)}
            self._write_json(self.areas_path, self._areas)

    def save_stores_info(self, infos: Mapping[str, Mapping[str, Any]]) -> None:
        with self._lock:
            self._store_info = {**self._store_info, **{k: {**(self._store_info.get(k) or {}), **clean_store_info(v)} for k, v in infos.items()}}
            self._write_json(self.store_info_path, self._store_info)

    def evals(self) -> list[dict[str, Any]]:
        return copy.deepcopy(self._evals)

    def save_eval(self, run: Mapping[str, Any]) -> None:
        with self._lock:
            self._evals = [*self._evals, copy.deepcopy(dict(run))][-MAX_EVALS:]
            self._write_json(self.evals_path, self._evals)

    def save_regions(self, regions: Mapping[str, Any]) -> None:
        with self._lock:
            self._regions = clean_regions(regions)
            self._write_json(self.regions_path, self._regions)

    def save_layout(self, regions: Mapping[str, Any], stores: Mapping[str, Mapping[str, str]]) -> None:
        with self._lock:
            self.save_regions(regions)
            self.save_areas({k: v["area"] for k, v in stores.items()})
            for k, v in stores.items():
                self.save_store_info(k, {"region": v["region"]})

    def add_stores(self, stores: list[Mapping[str, Any]]) -> None:
        with self._lock:
            known = {s.get("id") for s in self._dataset.setdefault("stores", [])}
            self._dataset["stores"] += [copy.deepcopy(dict(s)) for s in stores if s["id"] not in known]
            self._write_json(self.themes_path, self._dataset)

    def remove_stores(self, store_ids: list[str]) -> None:
        if any(t.get("store_id") in store_ids for t in self.dataset()["themes"]):
            raise StorageError("테마가 있는 매장은 삭제할 수 없습니다. 테마를 숨겨 주세요.")
        with self._lock:
            self._dataset["stores"] = [x for x in self._dataset.get("stores") or [] if x.get("id") not in store_ids]
            self._write_json(self.themes_path, self._dataset)

    def record_themes(self, themes: list[Mapping[str, Any]]) -> int:
        with self._lock:
            known = {t.get("id") for t in self._dataset.get("themes") or []}
            new = [t for t in themes if t["id"] not in known]
            for t in new:
                self.upsert_theme(t)
        return len(new)

    def list_submissions(self, status: str | None = None) -> list[dict[str, Any]]:
        with self._lock:
            items = copy.deepcopy(self._submissions)
        items.sort(key=lambda s: s.get("created_at") or "", reverse=True)
        if status:
            items = [s for s in items if s.get("status") == status]
        return items

    # --- 쓰기 ---------------------------------------------------------------
    def add_submission(self, payload: Mapping[str, Any], source_url: str | None = None, note: str | None = None) -> dict[str, Any]:
        sub = {
            "id": "sub_" + uuid.uuid4().hex[:10],
            "status": "pending",
            "payload": copy.deepcopy(dict(payload)),
            "source_url": source_url or payload.get("booking_url") or "",
            "submitter_note": note,
            "created_at": now_iso(),
            "reviewed_at": None,
            "review_note": None,
        }
        with self._lock:
            self._submissions.append(sub)
            self._write_json(self.submissions_path, self._submissions)
        return copy.deepcopy(sub)

    def upsert_theme(self, theme: Mapping[str, Any]) -> dict[str, Any]:
        new_theme = copy.deepcopy(dict(theme))
        new_theme.setdefault("status", "approved")
        new_theme["status"] = "approved"
        with self._lock:
            themes = self._dataset.setdefault("themes", [])
            replaced = False
            for i, t in enumerate(themes):
                if t.get("id") == new_theme.get("id"):
                    themes[i] = new_theme
                    replaced = True
                    break
            if not replaced:
                themes.append(new_theme)
            # 매장 스냅샷이 있으면 매장 목록에도 반영(없는 매장이면 추가)
            store_snap = new_theme.get("store") if isinstance(new_theme.get("store"), Mapping) else None
            sid = new_theme.get("store_id") or (store_snap or {}).get("id")
            stores = self._dataset.setdefault("stores", [])
            if sid and not any(s.get("id") == sid for s in stores):
                base = dict(store_snap or {})
                base.update(
                    {
                        "id": sid,
                        "name": new_theme.get("store_name") or base.get("name") or sid,
                        "address": base.get("address") or new_theme.get("store_address"),
                        "lat": base.get("lat") if base.get("lat") is not None else new_theme.get("store_lat"),
                        "lng": base.get("lng") if base.get("lng") is not None else new_theme.get("store_lng"),
                        "region": base.get("region") or new_theme.get("region"),
                    }
                )
                stores.append(base)
            if new_theme.get("region") is None:
                new_theme["region"] = (store_snap or {}).get("region")
            self._write_json(self.themes_path, self._dataset)
        return copy.deepcopy(new_theme)

    def review_submission(self, submission_id: str, decision: str, review_note: str | None = None) -> dict[str, Any]:
        if decision not in ("approved", "rejected"):
            raise ValueError("decision 은 'approved' 또는 'rejected' 여야 합니다.")
        with self._lock:
            sub = next((s for s in self._submissions if s.get("id") == submission_id), None)
            if sub is None:
                raise KeyError(f"제보를 찾을 수 없습니다: {submission_id}")
            if decision == "approved":
                for theme in submission_themes(sub):
                    self.upsert_theme(theme)
            sub["status"] = decision
            sub["reviewed_at"] = now_iso()
            sub["review_note"] = review_note
            self._write_json(self.submissions_path, self._submissions)
            return copy.deepcopy(sub)

    # --- 이동시간 캐시(메모리) ----------------------------------------------
    def get_travel_cache(self, origin_key: str, dest_key: str, mode: str) -> dict[str, Any] | None:
        item = self._travel_cache.get((origin_key, dest_key, mode))
        if not item:
            return None
        if item.get("expires_at") and item["expires_at"] < datetime.now(timezone.utc):
            return None
        return dict(item)

    def set_travel_cache(
        self,
        origin_key: str,
        dest_key: str,
        mode: str,
        duration_min: float,
        distance_km: float | None = None,
        source: str | None = None,
        payload: Mapping[str, Any] | None = None,
        ttl_days: int = 30,
    ) -> None:
        self._travel_cache[(origin_key, dest_key, mode)] = {
            "origin_key": origin_key,
            "dest_key": dest_key,
            "mode": mode,
            "duration_min": float(duration_min),
            "distance_km": distance_km,
            "source": source,
            "payload": dict(payload or {}),
            "fetched_at": datetime.now(timezone.utc),
            "expires_at": datetime.now(timezone.utc) + timedelta(days=ttl_days),
        }


# ---------------------------------------------------------------------------
# Supabase 실DB 모드
# ---------------------------------------------------------------------------
class SupabaseStorage(BaseStorage):
    """Supabase(PostgreSQL) 테이블 ``themes`` · ``submissions`` · ``travel_cache`` 사용.

    - 읽기/제보 등록: ``SUPABASE_KEY``(anon key) 로 가능 (schema.sql 의 RLS 정책: approved 읽기, pending 등록)
    - 관리자 승인(제보 수정 + 테마 쓰기): RLS 때문에 ``SUPABASE_SERVICE_KEY``(service_role) 가 필요.
      service key 없이 시도하면 오류를 잡아 안내 메시지를 담은 ``StorageError`` 를 낸다.
    """

    mode = "supabase"

    def __init__(
        self,
        url: str,
        key: str,
        service_key: str | None = None,
        data_dir: str | Path | None = None,
        client: Any | None = None,
        cache_ttl_s: float = 20.0,
    ):
        try:
            from supabase import create_client  # type: ignore
        except Exception as exc:  # noqa: BLE001
            raise StorageError(f"supabase 패키지를 불러올 수 없습니다: {exc}") from exc
        self.url = url
        self._client = client or create_client(url, key)
        self._service = create_client(url, service_key) if service_key else None
        self.data_dir = Path(data_dir) if data_dir else DEFAULT_DATA_DIR
        self._seed: dict[str, Any] = json.loads((self.data_dir / "themes.json").read_text(encoding="utf-8"))
        self._cache_ttl_s = cache_ttl_s
        self._cache: dict[str, Any] = {}
        self._cache_at = 0.0
        self._lock = threading.RLock()
        self.fallback_reason = None

    @property
    def can_review(self) -> bool:
        return self._service is not None

    def _writer(self) -> Any:
        return self._service or self._client

    # --- 읽기 ---------------------------------------------------------------
    def _merged_themes(self) -> list[dict[str, Any]]:
        """시드(themes.json) + DB 승인 테마. 같은 id 는 DB 가 우선.

        DB 조회가 실패해도 예외를 올리지 않고 시드만으로 화면을 띄운다(``fallback_reason`` 에 사유 기록).
        create_client() 는 네트워크를 쓰지 않으므로 연결 오류는 여기서 처음 드러난다.
        """
        merged = {t["id"]: copy.deepcopy(t) for t in self._seed.get("themes") or []}
        try:
            for t in self._fetch_themes():
                merged[t["id"]] = t
            self.fallback_reason = None
        except Exception as exc:  # noqa: BLE001
            print(f"[storage] Supabase themes 조회 실패: {type(exc).__name__}: {exc}")
            self.fallback_reason = (
                f"Supabase 조회 실패({type(exc).__name__}) → 내장 시드 데이터만 표시합니다. "
                "SUPABASE_URL·KEY 와 schema.sql 실행 여부를 확인해 주세요."
            )
        return list(merged.values())

    def _fetch_themes(self) -> list[dict[str, Any]]:
        res = self._client.table("themes").select("*").eq("status", "approved").execute()
        rows = getattr(res, "data", None) or []
        return [row_to_theme(r) for r in rows]

    def dataset(self) -> dict[str, Any]:
        import time as _t

        with self._lock:
            fresh = (_t.monotonic() - self._cache_at) < self._cache_ttl_s and "dataset" in self._cache
            if fresh:
                return copy.deepcopy(self._cache["dataset"])
            themes = self._merged_themes()
            data = copy.deepcopy(self._seed)
            data["themes"] = themes
            # Supabase 에 새 매장(제보 승인분)이 있으면 매장 목록에 합친다
            stores = data.get("stores") or []
            settings = self._fetch_settings()
            known = {s.get("id") for s in stores}
            stores += [dict(v) for k, v in (settings.get("added") or {}).items() if k not in known]
            known |= set(settings.get("added") or {})
            for t in themes:
                sid = t.get("store_id")
                if sid and sid not in known:
                    snap = t.get("store") if isinstance(t.get("store"), Mapping) else {}
                    stores.append(
                        {
                            "id": sid,
                            "name": t.get("store_name") or snap.get("name") or sid,
                            "region": t.get("region") or snap.get("region"),
                            "district": snap.get("district"),
                            "address": snap.get("address") or t.get("store_address"),
                            "lat": snap.get("lat") if snap.get("lat") is not None else t.get("store_lat"),
                            "lng": snap.get("lng") if snap.get("lng") is not None else t.get("store_lng"),
                            "booking_url": t.get("booking_url"),
                            "note": snap.get("note", ""),
                            "sync": snap.get("sync"),
                        }
                    )
                    known.add(sid)
            data["regions"] = clean_regions(settings.get("regions") or {})
            data["stores"] = with_store_info(with_areas(stores, clean_areas(settings.get("areas") or {})), settings.get("stores") or {})
            self._cache["dataset"] = data
            self._cache_at = _t.monotonic()
            return copy.deepcopy(data)

    def _fetch_settings(self, strict: bool = False) -> dict[str, Any]:
        """관리자 설정 {"areas": 매장별 세부 지역, "stores": 고친 매장 정보, "added": 등록한 매장, "regions": 지역 분류}. strict 면 실패를 숨기지 않는다(덮어써서 잃지 않게)."""
        if self.fallback_reason and not strict:   # 이미 연결에 실패했으면 다시 기다리지 않는다
            return {}
        try:
            res = self._client.table("submissions").select("payload").eq("id", SETTINGS_ID).eq("status", "approved").limit(1).execute()
            rows = getattr(res, "data", None) or []
            return dict(rows[0].get("payload") or {}) if rows else {}
        except Exception as exc:  # noqa: BLE001 - 설정이 없어도 앱은 동작한다
            print(f"[storage] 관리자 설정 조회 실패: {type(exc).__name__}")
            if strict:
                raise StorageError("저장된 설정을 읽지 못해 저장하지 않았습니다. 잠시 뒤 다시 시도해 주세요.") from exc
            return {}

    def _save_settings(self, change: Any) -> None:
        payload = {"areas": {}, "stores": {}, "added": {}, "regions": {}, **self._fetch_settings(strict=True), "type": "settings"}
        change(payload)
        row = {"id": SETTINGS_ID, "status": "approved", "payload": payload, "source_url": "", "reviewed_at": now_iso()}
        try:
            self._writer().table("submissions").upsert(row).execute()
        except Exception as exc:  # noqa: BLE001
            raise StorageError(f"설정 저장에 실패했습니다. SUPABASE_SERVICE_KEY 가 필요합니다. ({exc})") from exc
        self._invalidate_cache()

    def save_areas(self, areas: Mapping[str, Any]) -> None:
        self._save_settings(lambda p: p.update(areas={**p["areas"], **clean_areas(areas)}))

    def save_stores_info(self, infos: Mapping[str, Mapping[str, Any]]) -> None:
        self._save_settings(lambda p: p.update(stores={**p["stores"], **{k: {**(p["stores"].get(k) or {}), **clean_store_info(v)} for k, v in infos.items()}}))

    def evals(self) -> list[dict[str, Any]]:
        try:
            res = self._client.table("submissions").select("payload").eq("id", EVALS_ID).eq("status", "approved").limit(1).execute()
        except Exception as exc:  # noqa: BLE001
            raise StorageError("평가 기록을 읽지 못했습니다. 잠시 뒤 다시 시도해 주세요.") from exc
        rows = getattr(res, "data", None) or []
        return list((rows[0].get("payload") or {}).get("runs") or []) if rows else []

    def save_eval(self, run: Mapping[str, Any]) -> None:
        row = {"id": EVALS_ID, "status": "approved", "payload": {"type": "evals", "runs": [*self.evals(), dict(run)][-MAX_EVALS:]}, "source_url": "", "reviewed_at": now_iso()}
        try:
            self._writer().table("submissions").upsert(row).execute()
        except Exception as exc:  # noqa: BLE001
            raise StorageError("평가 기록을 저장하지 못했습니다. SUPABASE_SERVICE_KEY 가 필요합니다.") from exc

    def save_regions(self, regions: Mapping[str, Any]) -> None:
        self._save_settings(lambda p: p.update(regions=clean_regions(regions)))

    def save_layout(self, regions: Mapping[str, Any], stores: Mapping[str, Mapping[str, str]]) -> None:
        def change(p: dict[str, Any]) -> None:
            p["regions"] = clean_regions(regions)
            p["areas"] = {**p["areas"], **clean_areas({k: v["area"] for k, v in stores.items()})}
            p["stores"] = {**p["stores"], **{k: {**(p["stores"].get(k) or {}), "region": v["region"]} for k, v in stores.items()}}

        self._save_settings(change)

    def add_stores(self, stores: list[Mapping[str, Any]]) -> None:
        self._save_settings(lambda p: p.update(added={**{s["id"]: dict(s) for s in stores}, **p["added"]}))

    def remove_stores(self, store_ids: list[str]) -> None:
        if any(t.get("store_id") in store_ids for t in self.dataset()["themes"]):
            raise StorageError("테마가 있는 매장은 삭제할 수 없습니다. 테마를 숨겨 주세요.")
        self._save_settings(lambda p: p.update({k: {i: v for i, v in p[k].items() if i not in store_ids} for k in ("added", "stores", "areas")}))

    def record_themes(self, themes: list[Mapping[str, Any]]) -> int:
        if not self.can_review or self.fallback_reason:   # 목록에 쓰려면 service key 가 필요하다
            return 0
        known = {t["id"] for t in self.dataset()["themes"]}
        rows = [theme_to_row({**t, "status": "approved"}) for t in themes if t["id"] not in known]
        if rows:
            # 다른 접속이나 관리자가 먼저 넣었으면 그 값을 그대로 둔다
            self._writer().table("themes").upsert(rows, on_conflict="id", ignore_duplicates=True).execute()
            self._invalidate_cache()
        return len(rows)

    def list_submissions(self, status: str | None = None) -> list[dict[str, Any]]:
        q = self._client.table("submissions").select("*").neq("id", SETTINGS_ID).neq("id", EVALS_ID).order("created_at", desc=True)
        if status:
            q = q.eq("status", status)
        res = q.execute()
        return list(getattr(res, "data", None) or [])

    # --- 쓰기 ---------------------------------------------------------------
    def add_submission(self, payload: Mapping[str, Any], source_url: str | None = None, note: str | None = None) -> dict[str, Any]:
        row = {
            "status": "pending",
            "payload": copy.deepcopy(dict(payload)),
            "source_url": source_url or payload.get("booking_url") or "",
            "submitter_note": note,
        }
        try:
            res = self._client.table("submissions").insert(row).execute()
        except Exception as exc:  # noqa: BLE001
            raise StorageError(f"제보 저장에 실패했습니다: {exc}") from exc
        data = getattr(res, "data", None) or []
        self._invalidate_cache()
        return data[0] if data else row

    def upsert_theme(self, theme: Mapping[str, Any]) -> dict[str, Any]:
        t = copy.deepcopy(dict(theme))
        t["status"] = "approved"
        try:
            self._writer().table("themes").upsert(theme_to_row(t)).execute()
        except Exception as exc:  # noqa: BLE001
            raise StorageError(
                "정식 DB(themes) 쓰기에 실패했습니다. Supabase RLS 때문에 관리자 승인에는 "
                f"SUPABASE_SERVICE_KEY(service_role) secret 이 필요합니다. ({exc})"
            ) from exc
        self._invalidate_cache()
        return t

    def review_submission(self, submission_id: str, decision: str, review_note: str | None = None) -> dict[str, Any]:
        if decision not in ("approved", "rejected"):
            raise ValueError("decision 은 'approved' 또는 'rejected' 여야 합니다.")
        res = self._client.table("submissions").select("*").eq("id", submission_id).limit(1).execute()
        rows = getattr(res, "data", None) or []
        if not rows:
            raise KeyError(f"제보를 찾을 수 없습니다: {submission_id}")
        sub = rows[0]
        if decision == "approved":
            for theme in submission_themes(sub):
                self.upsert_theme(theme)
        update = {"status": decision, "reviewed_at": now_iso(), "review_note": review_note}
        try:
            self._writer().table("submissions").update(update).eq("id", submission_id).execute()
        except Exception as exc:  # noqa: BLE001
            raise StorageError(
                "제보 상태 변경에 실패했습니다. 관리자 승인에는 SUPABASE_SERVICE_KEY(service_role) secret 이 필요합니다. "
                f"({exc})"
            ) from exc
        sub.update(update)
        return sub

    def _invalidate_cache(self) -> None:
        with self._lock:
            self._cache.clear()

    # --- 이동시간 캐시 ----------------------------------------------
    def get_travel_cache(self, origin_key: str, dest_key: str, mode: str) -> dict[str, Any] | None:
        try:
            res = (
                self._client.table("travel_cache")
                .select("*")
                .eq("origin_key", origin_key)
                .eq("dest_key", dest_key)
                .eq("mode", mode)
                .limit(1)
                .execute()
            )
        except Exception:  # noqa: BLE001 - 캐시는 없어도 동작에 지장 없음
            return None
        rows = getattr(res, "data", None) or []
        if not rows:
            return None
        row = rows[0]
        exp = row.get("expires_at")
        if exp:
            try:
                if datetime.fromisoformat(str(exp).replace("Z", "+00:00")) < datetime.now(timezone.utc):
                    return None
            except ValueError:
                pass
        return row

    def set_travel_cache(
        self,
        origin_key: str,
        dest_key: str,
        mode: str,
        duration_min: float,
        distance_km: float | None = None,
        source: str | None = None,
        payload: Mapping[str, Any] | None = None,
        ttl_days: int = 30,
    ) -> None:
        row = {
            "origin_key": origin_key,
            "dest_key": dest_key,
            "mode": mode,
            "duration_min": float(duration_min),
            "distance_km": distance_km,
            "source": source,
            "payload": dict(payload or {}),
            "fetched_at": now_iso(),
            "expires_at": (datetime.now(timezone.utc) + timedelta(days=ttl_days)).isoformat(timespec="seconds"),
        }
        try:
            self._writer().table("travel_cache").upsert(row).execute()
        except Exception:  # noqa: BLE001 - 캐시 저장 실패는 무시
            pass


# ---------------------------------------------------------------------------
# 팩토리
# ---------------------------------------------------------------------------
def create_storage(secrets: Mapping[str, Any] | None = None, data_dir: str | Path | None = None) -> BaseStorage:
    """secrets 에 Supabase 설정이 있으면 실DB, 아니면(연결 실패 포함) 로컬 JSON 모드.

    로컬 데이터 폴더는 인자 → 환경변수 ``ESCAPE_SCHEDULER_DATA_DIR`` → 기본 ``./data`` 순으로 정합니다.
    """
    if data_dir is None:
        data_dir = os.environ.get("ESCAPE_SCHEDULER_DATA_DIR") or None
    sec = read_secrets(secrets)
    url = str(sec.get("SUPABASE_URL") or "").strip()
    key = str(sec.get("SUPABASE_KEY") or "").strip()
    service_key = str(sec.get("SUPABASE_SERVICE_KEY") or "").strip() or None
    if url and key and "your-project" not in url:
        try:
            return SupabaseStorage(url, key, service_key, data_dir=data_dir)
        except Exception as exc:  # noqa: BLE001
            local = LocalStorage(data_dir)
            local.fallback_reason = f"Supabase 연결 실패({type(exc).__name__}: {exc}) → 로컬 JSON 모드로 동작합니다."
            return local
    return LocalStorage(data_dir)


def get_storage(secrets: Mapping[str, Any] | None = None, data_dir: str | Path | None = None) -> BaseStorage:
    """``create_storage`` 의 별칭."""
    return create_storage(secrets, data_dir)
