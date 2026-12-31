"""storage.py 테스트 (로컬 JSON 모드 · 제보 → 승인 → 정식 DB 흐름 · Supabase 폴백)."""

from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import storage  # noqa: E402


@pytest.fixture()
def data_dir(tmp_path: Path) -> Path:
    d = tmp_path / "data"
    shutil.copytree(ROOT / "data", d)
    (d / "submissions.json").write_text("[]", encoding="utf-8")
    return d


def _sample_theme() -> dict:
    return {
        "id": "custom_test1",
        "name": "테스트 테마",
        "store_id": "custom_store1",
        "store_name": "테스트 매장",
        "region": "대구",
        "genre": "미분류",
        "duration_min": 60,
        "min_players": 2,
        "max_players": 4,
        "price_per_person": 25000,
        "price_note": "1인 25,000원 (사용자 제보)",
        "time_slots": ["19:00", "20:30"],
        "open_rule": {"days_before": 14, "time": "00:00"},
        "booking_url": "https://example.com/booking",
        "note": "사용자 제보 테마",
        "difficulty": None,
        "fear_level": None,
        "tight": True,
        "status": "pending",
        "source": "사용자 제보(관리자 검토 대기)",
        "store": {"id": "custom_store1", "name": "테스트 매장", "region": "대구", "district": None, "address": "대구 중구 테스트로 1", "lat": None, "lng": None, "booking_url": "https://example.com/booking"},
    }


def test_local_storage_reads_seed_dataset(data_dir: Path):
    st = storage.LocalStorage(data_dir)
    assert st.mode == "local"
    ds = st.dataset()
    assert len(ds["themes"]) == 7
    assert len(ds["stores"]) == 9
    assert st.list_submissions() == []
    # dataset 은 복사본이어야 한다(원본 오염 방지)
    ds["themes"].clear()
    assert len(st.dataset()["themes"]) == 7


def test_submission_pending_then_approve_flow(data_dir: Path):
    st = storage.LocalStorage(data_dir)
    sub = st.add_submission(_sample_theme(), source_url="https://example.com/booking", note="제보 메모")
    assert sub["status"] == "pending" and sub["id"].startswith("sub_")
    assert len(st.list_submissions(status="pending")) == 1
    # 파일에도 저장됨
    on_disk = json.loads((data_dir / "submissions.json").read_text(encoding="utf-8"))
    assert on_disk[0]["status"] == "pending"
    # pending 제보는 아직 정식 DB(themes)에 없음
    assert all(t["id"] != "custom_test1" for t in st.list_themes())

    reviewed = st.review_submission(sub["id"], "approved", review_note="확인 완료")
    assert reviewed["status"] == "approved" and reviewed["reviewed_at"]
    # 정식 DB에 반영 + 새 매장도 추가
    ids = [t["id"] for t in st.list_themes()]
    assert "custom_test1" in ids
    assert any(s["id"] == "custom_store1" for s in st.dataset()["stores"])
    assert st.list_submissions(status="pending") == []
    # themes.json 파일에도 반영
    disk_themes = json.loads((data_dir / "themes.json").read_text(encoding="utf-8"))["themes"]
    assert any(t["id"] == "custom_test1" and t["status"] == "approved" for t in disk_themes)


def test_submission_reject(data_dir: Path):
    st = storage.LocalStorage(data_dir)
    sub = st.add_submission(_sample_theme())
    out = st.review_submission(sub["id"], "rejected", review_note="중복 제보")
    assert out["status"] == "rejected" and out["review_note"] == "중복 제보"
    assert all(t["id"] != "custom_test1" for t in st.list_themes())
    assert len(st.list_submissions(status="rejected")) == 1


def test_review_errors(data_dir: Path):
    st = storage.LocalStorage(data_dir)
    with pytest.raises(KeyError):
        st.review_submission("sub_없는id", "approved")
    sub = st.add_submission(_sample_theme())
    with pytest.raises(ValueError):
        st.review_submission(sub["id"], "maybe")


def test_create_storage_without_secrets_is_local(data_dir: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.delenv("ESCAPE_SCHEDULER_DATA_DIR", raising=False)
    st = storage.create_storage(secrets={}, data_dir=data_dir)
    assert isinstance(st, storage.LocalStorage) and st.mode == "local"
    # 예시 파일의 빈 값(SUPABASE_URL="")도 로컬 모드
    st2 = storage.create_storage(secrets={"SUPABASE_URL": "", "SUPABASE_KEY": ""}, data_dir=data_dir)
    assert st2.mode == "local"


class _FakeQuery:
    def __init__(self, rows, error):
        self.rows, self.error = rows, error

    def __getattr__(self, _name):
        return lambda *a, **k: self

    def execute(self):
        if self.error:
            raise self.error
        return type("Res", (), {"data": self.rows})()


class _FakeClient:
    def __init__(self, rows=(), error=None):
        self.rows, self.error = list(rows), error

    def table(self, _name):
        return _FakeQuery(self.rows, self.error)


def _supabase(data_dir: Path, client: _FakeClient) -> storage.SupabaseStorage:
    pytest.importorskip("supabase")
    return storage.SupabaseStorage("https://abc.supabase.co", "sb_publishable_test", client=client, data_dir=data_dir, cache_ttl_s=0)


def test_supabase_invalid_url_falls_back_to_local(data_dir: Path):
    st = storage.create_storage(secrets={"SUPABASE_URL": "not-a-url", "SUPABASE_KEY": "k"}, data_dir=data_dir)
    assert st.mode == "local" and st.fallback_reason


def test_supabase_read_failure_shows_seed_then_recovers(data_dir: Path):
    # create_client 는 네트워크 없이 성공하므로 실제 장애는 첫 조회에서 난다 → 앱이 죽지 않아야 한다
    client = _FakeClient(error=ConnectionError("down"))
    st = _supabase(data_dir, client)
    assert len(st.dataset()["themes"]) == 7 and st.fallback_reason
    client.error = None
    assert len(st.dataset()["themes"]) == 7 and st.fallback_reason is None


def test_supabase_merges_seed_and_db_wins(data_dir: Path):
    seed = storage.LocalStorage(data_dir).dataset()["themes"][0]
    changed = storage.theme_to_row({**seed, "price_per_person": 1})
    added = storage.theme_to_row({**seed, "id": "custom_new", "store_id": "custom_store", "store_name": "새 매장"})
    ds = _supabase(data_dir, _FakeClient([changed, added])).dataset()
    by_id = {t["id"]: t for t in ds["themes"]}
    assert len(by_id) == 8 and by_id[seed["id"]]["price_per_person"] == 1
    assert any(s["id"] == "custom_store" for s in ds["stores"])


def test_supabase_write_failure_is_reported(data_dir: Path):
    st = _supabase(data_dir, _FakeClient(error=ConnectionError("down")))
    with pytest.raises(storage.StorageError):
        st.add_submission(_sample_theme())


def test_schema_grants_data_api_access():
    sql = (Path(storage.__file__).parent / "schema.sql").read_text(encoding="utf-8").lower()
    for table in ("themes", "submissions", "travel_cache"):
        assert f"on public.{table}" in sql.split("grant usage on schema")[1]


def test_local_travel_cache(data_dir: Path):
    st = storage.LocalStorage(data_dir)
    assert st.get_travel_cache("A", "B", "taxi") is None
    st.set_travel_cache("A", "B", "taxi", 12.0, distance_km=3.1, source="kakao_mobility_directions", payload={"estimated": False})
    cached = st.get_travel_cache("A", "B", "taxi")
    assert cached and cached["duration_min"] == 12.0 and cached["source"] == "kakao_mobility_directions"


def test_theme_row_roundtrip():
    ds = json.loads((ROOT / "data" / "themes.json").read_text(encoding="utf-8"))
    for theme in ds["themes"]:
        row = storage.theme_to_row(theme)
        back = storage.row_to_theme(row)
        assert back["id"] == theme["id"]
        assert back["name"] == theme["name"]
        assert back["duration_min"] == theme["duration_min"]
        assert back["time_slots"] == theme["time_slots"]
        assert back["open_rule"] == theme["open_rule"]
        assert back["tight"] == theme["tight"]
        assert back.get("price_table") == theme.get("price_table")
        assert back.get("prepay_price_per_person") == theme.get("prepay_price_per_person")
        assert back["booking_url"] == theme["booking_url"]


def test_areas_are_saved_and_applied(data_dir: Path):
    st = storage.LocalStorage(data_dir)
    sid = "seoul_escape_hongdae"
    assert {s["id"]: s for s in st.dataset()["stores"]}[sid]["area"] == "홍대"
    st.save_areas({sid: "  건대   입구 "})
    again = storage.LocalStorage(data_dir)
    assert {s["id"]: s for s in again.dataset()["stores"]}[sid]["area"] == "건대 입구"
    again.save_areas({sid: None})
    assert {s["id"]: s for s in again.dataset()["stores"]}[sid]["area"] is None


def test_supabase_areas_use_one_approved_row(data_dir: Path):
    row = {"id": storage.SETTINGS_ID, "payload": {"areas": {"seoul_escape_hongdae": "건대"}}}
    st = _supabase(data_dir, _FakeClient([]))
    st._client = type("C", (), {"table": lambda self, name: _FakeQuery([row] if name == "submissions" else [], None)})()
    assert {s["id"]: s for s in st.dataset()["stores"]}["seoul_escape_hongdae"]["area"] == "건대"


# ---------------------------------------------------------------- 관리자 설정과 테마 목록(Supabase)
class _Table:
    """submissions 의 설정 한 줄과 themes 쓰기를 흉내 낸다."""

    def __init__(self, db, name):
        self.db, self.name = db, name

    def __getattr__(self, _name):
        return lambda *a, **k: self

    def upsert(self, row, **options):
        self.db["writes"].append((self.name, row, options))
        if self.name == "submissions":
            self.db["settings"] = row["payload"]
        return self

    def execute(self):
        if self.db.get("down") and self.name == "submissions":
            raise RuntimeError("끊김")
        rows = [{"payload": self.db["settings"]}] if self.name == "submissions" and self.db.get("settings") else []
        return type("Res", (), {"data": rows})()


def _admin_supabase(db, service=True):
    pytest.importorskip("supabase")
    client = type("Client", (), {"table": lambda _s, name: _Table(db, name)})()
    st = storage.SupabaseStorage("https://x.supabase.co", "k", client=client, cache_ttl_s=0)
    st._service = client if service else None
    return st


def test_supabase_settings_keep_each_other():
    db = {"writes": [], "settings": None}
    st = _admin_supabase(db)
    st.save_areas({"seoul_escape_hongdae": "홍대"})
    st.save_store_info("plus_escape", {"name": "플러스", "address": " 새  주소 ", "booking_url": ""})
    st.save_areas({"plus_escape": "동구"})
    assert db["settings"]["areas"] == {"seoul_escape_hongdae": "홍대", "plus_escape": "동구"} and db["settings"]["stores"]["plus_escape"]["address"] == "새 주소"
    store = next(s for s in st.dataset()["stores"] if s["id"] == "plus_escape")
    assert store["name"] == "플러스" and store["booking_url"].startswith("https://")   # 비워 둔 칸은 원래 값을 쓴다
    st.save_store_info("plus_escape", {"kakao_id": "1"})
    st.add_store({"id": "store_new", "name": "새 매장", "region": "인천"})
    st.save_regions({"인천": ["부평", "부평", " "]})
    data = st.dataset()
    assert db["settings"]["stores"]["plus_escape"]["name"] == "플러스" and data["regions"] == {"인천": ["부평"]} and db["settings"]["areas"]
    assert any(x["id"] == "store_new" for x in data["stores"])
    with pytest.raises(storage.StorageError):
        st.remove_store("plus_escape")   # 테마가 있는 매장
    st.remove_store("store_new")
    assert "store_new" not in db["settings"]["added"] and not any(x["id"] == "store_new" for x in st.dataset()["stores"])
    st.save_layout({"경상": ["대구"]}, {"plus_escape": {"region": "경상", "area": "대구"}})
    moved = next(x for x in st.dataset()["stores"] if x["id"] == "plus_escape")
    assert (moved["region"], moved["area"], moved["name"]) == ("경상", "대구", "플러스") and st.dataset()["regions"] == {"경상": ["대구"]}
    db["down"], before = True, len(db["writes"])
    with pytest.raises(storage.StorageError):   # 지금 값을 못 읽었으면 덮어쓰지 않는다
        st.save_areas({"x": "y"})
    assert len(db["writes"]) == before


def test_supabase_records_only_new_themes_with_service_key():
    db = {"writes": [], "settings": None}
    theme = {"id": "s__1", "store_id": "s", "store_name": "매장", "name": "새 테마", "duration_min": 60, "time_slots": ["10:00"], "difficulty": 3.5, "price_unknown": True}
    assert _admin_supabase(db, service=False).record_themes([theme]) == 0 and not db["writes"]
    assert _admin_supabase(db).record_themes([theme, {**theme, "id": "seoul_gyeongyeon"}]) == 1
    name, rows, options = db["writes"][0]
    assert name == "themes" and [r["id"] for r in rows] == ["s__1"] and options["ignore_duplicates"] is True
    assert rows[0]["difficulty"] == 4 and storage.row_to_theme(rows[0])["difficulty"] == 3.5   # 표의 칸은 정수, 원래 값은 extra
    assert storage.row_to_theme({**rows[0], "open_days_before": 0})["open_rule"]["days_before"] == 0
