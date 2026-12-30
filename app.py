"""app.py — escape-scheduler · 방탈출 연방(연속 방탈출) 스케줄러 (Streamlit UI).

탭 3개
  1) 🗓️ 연방 스케줄러 : 지역/매장/테마 검색 → `＋ 담기` → 날짜·시각·식사·패기 옵션 → 플랜 A·B·C + 예약 오픈 타임라인
  2) 📥 제보·데이터 현황 : 승인된 정식 DB, 내가 제보한 pending 현황, 외부 API 연결 상태
  3) 🔐 운영진 승인 : ADMIN_PASSWORD 인증 후 pending 제보 승인(→ 정식 DB) / 반려

계산은 전부 engine.py(순수 Python)가 담당합니다. LLM 없이 알고리즘으로만 계산해 시간 오류가 0건입니다.
"""

from __future__ import annotations

import hashlib
import hmac
import re
import uuid
from datetime import date, datetime, time, timedelta

import streamlit as st

import api_clients
import engine
import storage as storage_mod

st.set_page_config(page_title="연방 스케줄러 · escape-scheduler", page_icon="🔓", layout="wide")

WEEKDAY_KO = ["월", "화", "수", "목", "금", "토", "일"]
MODE_LABELS = {"transit": "🚌 대중교통", "walk": "🚶 도보", "taxi": "🚕 택시"}
MEAL_CHOICES = [30, 45, 60, 90]

# ---------------------------------------------------------------------------
# 공통 유틸
# ---------------------------------------------------------------------------


@st.cache_resource(show_spinner=False)
def get_storage(config_key: str = "") -> storage_mod.BaseStorage:
    """저장소 1개를 앱 전체에서 공유. ``config_key`` 가 바뀌면(Secrets 수정) 새로 만든다."""
    return storage_mod.create_storage()


def get_secrets_dict() -> dict:
    try:
        return {k: st.secrets[k] for k in st.secrets}
    except Exception:  # noqa: BLE001 - secrets.toml 없음
        return {}


def storage_config_key(sec: dict) -> str:
    raw = "|".join(str(sec.get(k) or "") for k in ("SUPABASE_URL", "SUPABASE_KEY", "SUPABASE_SERVICE_KEY"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def default_trip_start() -> date:
    """기본 여행 시작일: 대구 예시(2027-01-21). 지난 뒤에는 오늘(KST) + 14일."""
    example, today = date(2027, 1, 21), datetime.now(engine.KST).date()
    return example if today <= example else today + timedelta(days=14)


def _md_cell(value) -> str:
    return str(value if value is not None else "-").replace("|", "\\|").replace("\n", " ")


def md_table(headers: list[str], rows: list[list]) -> str:
    lines = ["| " + " | ".join(_md_cell(h) for h in headers) + " |", "| " + " | ".join(["---"] * len(headers)) + " |"]
    for r in rows:
        lines.append("| " + " | ".join(_md_cell(c) for c in r) + " |")
    return "\n".join(lines)


def render_plan(plan: dict, ds: dict) -> None:
    """플랜 1개를 타임라인 · 비용 · 오픈 타임라인 · 점수 근거로 그린다."""
    players = plan.get("players", 2)
    m = st.columns(4)
    m[0].metric(f"💰 총 예상 비용 ({players}인)", f"{plan['total_cost']:,}원")
    m[1].metric("🎫 테마", f"{plan['theme_count']}개")
    m[2].metric("⏳ 총 대기", f"{plan['total_wait_min']:.0f}분")
    m[3].metric("⚡ 패기 겹침", f"{plan['total_overlap_min']:.0f}분")

    violations = plan.get("_violations")
    if violations is None:
        violations = engine.validate_plan(plan, ds)
    if not violations:
        st.success("✅ 하드 제약 자동 검증 통과 — 타임표 · 이동시간 · 패기 한도 · 식사 시간 · 시간 제한 위반 0건")
    else:
        st.error("⚠️ 자동 검증에서 아래 위반이 발견되었습니다: " + " / ".join(violations))
    for w in plan.get("warnings") or []:
        st.warning(w)

    # ---- 날짜별 타임라인 -----------------------------------------------------
    for d in plan["days"]:
        if not d["themes"]:
            continue
        st.markdown(f"#### 📅 {d['date_label']} · {d['start']} ~ {d['end']}")
        st.caption(f"{d['theme_count']}개 테마 · 이 날 제한: {d['earliest']} 이후 시작 ~ {d['latest']} 이전 종료")
        rows = []
        for b in d["blocks"]:
            if b["kind"] == "theme":
                tag = "🎫 테마" + (" 🔥" if b["tight"] else "")
                notes = []
                if b["gap_before_min"] is None:
                    notes.append("하루 첫 테마")
                else:
                    if b["same_store"]:
                        notes.append(f"🏬 같은 매장 연방 · 간격 {b['gap_before_min']}분")
                    else:
                        notes.append(f"간격 {b['gap_before_min']}분")
                    if b["travel_before_min"]:
                        notes.append(f"이동 {b['travel_before_min']:.0f}분")
                    if b["overlap_before_min"] and b["overlap_before_min"] > 0:
                        notes.append(f"⚡ 패기 {b['overlap_before_min']:.0f}분 겹침 허용")
                    elif b["wait_before_min"] and b["wait_before_min"] > 0:
                        notes.append(f"대기 {b['wait_before_min']:.0f}분")
                rows.append([f"{b['start_label']} ~ {b['end_label']}", tag, f"**{b['name']}**", b["store_name"], " · ".join(notes)])
            elif b["kind"] == "travel":
                mode = b.get("mode")
                icon = "🚶 이동" if mode == "walk" else ("🚕 이동" if mode == "taxi" else "🚌 이동")
                extra = f"{b['minutes']:.0f}분" + (" · 추정치" if b.get("estimated") else "")
                rows.append([f"{b['start']} ~ {b['end']}", icon, f"{b['from_store_name']} → {b['to_store_name']}", "-", extra])
            elif b["kind"] == "meal":
                rows.append([f"{b['start']} ~ {b['end']}", f"🍽️ {b['meal_label']}", f"{b['meal_label']} {b['minutes']}분 확보", "-", f"가능 시간대 {b['window']} 안"])
        st.markdown(md_table(["시간", "구분", "내용", "매장", "비고"], rows))

    # ---- 비용 ---------------------------------------------------------------
    st.markdown(f"#### 💰 {players}인 예상 비용 · 합계 {plan['total_cost']:,}원")
    cost_rows = [[c["name"], c["store_name"], f"{c['players']}인", f"{c['total']:,}원", c.get("note") or ""] for c in plan["cost_breakdown"]]
    st.markdown(md_table(["테마", "매장", "인원", "금액", "메모"], cost_rows))
    st.caption("정가/선결제 기준 예상액입니다. 조조·심야·연방 할인 등 매장 프로모션은 반영되지 않았을 수 있어요.")

    # ---- 예약 오픈 타임라인 -------------------------------------------------
    st.markdown("#### ⏰ 예약 오픈 타임라인 (날짜·시간순)")
    groups: dict[str, list[dict]] = {}
    for item in plan.get("open_timeline", []):
        groups.setdefault(item["open_dt"], []).append(item)
    circled = ["1️⃣", "2️⃣", "3️⃣", "4️⃣", "5️⃣", "6️⃣", "7️⃣", "8️⃣", "9️⃣", "🔟"]
    for gi, items in enumerate(groups.values()):
        head = items[0]
        if head.get("is_open_passed"):
            status = " · ⏰ 이미 오픈됨 (지금 예약 가능 여부 확인)"
        elif head.get("days_until_open") == 0:
            status = " · 오늘 오픈!"
        elif head.get("days_until_open") == 1:
            status = " · 내일 오픈!"
        else:
            status = f" · D-{head.get('days_until_open')}"
        num = circled[gi] if gi < len(circled) else f"{gi + 1}."
        lines = [f"**{num} {head['open_label']} 오픈**{status}"]
        for it in items:
            link = f" — [예약 페이지 열기]({it['booking_url']})" if it.get("booking_url") else ""
            lines.append(f"- **{it['theme_name']}** · {it['open_date_label']} {it['visit_start']}~{it['visit_end']} ({it['store_name']}){link}")
        st.markdown("\n".join(lines))
        st.write("")

    # ---- 점수 근거 -----------------------------------------------------------
    with st.expander("📊 점수 근거 · 자세히 보기"):
        sb = plan.get("score_breakdown", {})
        st.markdown(
            md_table(
                ["항목", "점수", "설명"],
                [
                    ["🏬 같은 매장 연방 보너스", f"+{sb.get('same_store_bonus', 0):.1f}", "같은 매장에서 다음 타임을 바로 이어 할수록 큼 (20분 이내 +14, 45분 이내 +9, 그 이상 +4)"],
                    ["🔥 빡센 테마 여유 보너스", f"+{sb.get('tight_rest_bonus', 0):.1f}", "빡센 테마 뒤 최대 30분·앞 최대 20분 휴식 여유"],
                    ["⏳ 대기 페널티", f"{sb.get('wait_penalty', 0):.1f}", "테마 사이 순수 대기 1분당 -0.2 (식사 시간 제외)"],
                    ["⚡ 패기 겹침 페널티", f"{sb.get('overlap_penalty', 0):.1f}", "겹침 1분당 -1.5"],
                    ["🏁 마감 여유 보너스", f"+{sb.get('finish_early_bonus', 0):.1f}", "종료 제한 시각보다 일찍 끝날수록 (최대 90분)"],
                    ["**합계**", f"**{plan['score']:.1f}**", "높을수록 좋은 플랜"],
                ],
            )
        )


def init_state() -> None:
    ss = st.session_state
    ss.setdefault("cart", {})          # theme_id -> {"theme": dict, "pinned_date": str|None}
    ss.setdefault("temp_themes", {})   # theme_id -> theme dict (세션 1회성 임시 사용)
    if "days" not in ss:
        first = default_trip_start()
        ss.days = [
            {"uid": uuid.uuid4().hex[:8], "date": first, "earliest": time(10, 0), "latest": time(23, 0), "next_day": False},
            {"uid": uuid.uuid4().hex[:8], "date": first + timedelta(days=1), "earliest": time(10, 0), "latest": time(23, 0), "next_day": False},
        ]
    ss.setdefault("result", None)
    ss.setdefault("result_dataset", None)
    ss.setdefault("result_resolver", None)
    ss.setdefault("admin_ok", False)


def _date_str(d) -> str:
    if isinstance(d, datetime):
        return d.date().isoformat()
    if isinstance(d, date):
        return d.isoformat()
    return str(d)[:10]


def _time_str(t) -> str:
    if hasattr(t, "strftime"):
        return t.strftime("%H:%M")
    return str(t)


def build_days_payload(days_state: list[dict]) -> list[dict]:
    out = []
    for day in days_state:
        earliest = _time_str(day["earliest"])
        latest = _time_str(day["latest"])
        if day.get("next_day"):
            hh, mm = int(latest[:2]), int(latest[3:5])
            latest = f"{hh + 24:02d}:{mm:02d}"
        out.append({"date": _date_str(day["date"]), "earliest": earliest, "latest": latest})
    return out


def current_dataset(store_obj: storage_mod.BaseStorage) -> dict:
    """승인된 정식 DB + 세션 1회성 임시 테마 + 매장 스냅샷을 합친 데이터셋."""
    ds = store_obj.dataset()
    themes_by_id = {t["id"]: t for t in ds.get("themes", [])}
    for tid, t in st.session_state.temp_themes.items():
        themes_by_id.setdefault(tid, t)
    # 제보 승인 등으로 생긴 매장 스냅샷 반영
    stores = list(ds.get("stores") or [])
    known = {s.get("id") for s in stores}
    for t in themes_by_id.values():
        snap = t.get("store") if isinstance(t.get("store"), dict) else {}
        sid = t.get("store_id") or snap.get("id")
        if sid and sid not in known:
            stores.append(
                {
                    "id": sid,
                    "name": snap.get("name") or t.get("store_name") or sid,
                    "region": snap.get("region") or t.get("region"),
                    "district": snap.get("district"),
                    "address": snap.get("address") or t.get("store_address"),
                    "lat": snap.get("lat") if snap.get("lat") is not None else t.get("store_lat"),
                    "lng": snap.get("lng") if snap.get("lng") is not None else t.get("store_lng"),
                    "booking_url": t.get("booking_url"),
                    "note": snap.get("note", ""),
                }
            )
            known.add(sid)
    ds["themes"] = list(themes_by_id.values())
    ds["stores"] = stores
    return ds


def store_lookup(ds: dict) -> dict:
    return {s["id"]: s for s in ds.get("stores", []) if s.get("id")}


def price_text(theme: dict) -> str:
    if theme.get("price_table"):
        try:
            t2 = engine.theme_cost(theme, 2)[0]
            return f"2인 {t2:,}원"
        except Exception:  # noqa: BLE001
            pass
    if theme.get("prepay_price_per_person") is not None:
        return f"1인 {int(theme.get('price_per_person') or 0):,}원 · 선결제 {int(theme['prepay_price_per_person']):,}원"
    return f"1인 {int(theme.get('price_per_person') or 0):,}원"


def _slugify(text: str) -> str:
    s = re.sub(r"[^0-9a-zA-Z가-힣]+", "-", str(text)).strip("-")
    return s[:20] or "theme"


# ---------------------------------------------------------------------------
# 상태 초기화 · 저장소
# ---------------------------------------------------------------------------
init_state()
ss = st.session_state
secrets = get_secrets_dict()
try:
    store_obj = get_storage(storage_config_key(secrets))
except Exception as exc:  # noqa: BLE001 - 저장소 초기화 실패도 화면은 떠야 함
    st.error(f"저장소 초기화 오류: {exc}")
    st.stop()

dataset = current_dataset(store_obj)
stores_by_id = store_lookup(dataset)
all_themes = dataset.get("themes", [])
approved_themes = [t for t in all_themes if t.get("status", "approved") == "approved" or t["id"] in ss.temp_themes]

# st.rerun() 직전에 띄운 메시지는 사라지므로 다음 실행에서 한 번 보여준다
if ss.get("flash"):
    st.toast(ss.pop("flash"), icon="✅")

# ---------------------------------------------------------------------------
# 헤더
# ---------------------------------------------------------------------------
st.title("🔓 연방 스케줄러")
st.caption(
    "방탈출 테마를 골라 담으면 **타임표 · 매장 간 이동시간 · 패기(겹침 허용) · 식사 시간**을 고려해 "
    "최적의 연방 일정 **플랜 A·B·C** 와 **예약 오픈 타임라인**을 계산해 드립니다. "
    "계산은 LLM이 아니라 스케줄링 엔진(`engine.py`)이 직접 수행합니다."
)
with st.expander("ℹ️ 사용법 · 데이터 출처 · 점수 기준 (눌러서 보기)"):
    st.markdown(
        """
1. **왼쪽**에서 지역/매장/테마를 검색하고 원하는 테마 옆 **`＋ 담기`**를 누르면 오른쪽 **연방 장바구니**에 담깁니다.
2. **오른쪽**에서 여행 날짜(여러 날 가능)와 날짜별 시작/종료 시각, 식사 시간, 패기 허용 등을 정한 뒤 **`🔎 최적 플랜 찾기`**를 누릅니다.
3. 결과는 **플랜 A·B·C** 탭으로 비교하고, 각 플랜 아래 **⏰ 예약 오픈 타임라인**(D-14 00:00 / 22:00 등)을 그대로 따라 예약하면 됩니다.

- **패기(패기 허용)**: 테마를 정해진 시간보다 빨리 나와서 다음 테마 시작과 조금 겹쳐도 되는 시간(0~20분). `🔥 빡센 테마(tight)`가 낀 전환에는 기본적으로 패기를 적용하지 않습니다.
- **같은 매장 연방**: 같은 매장에서 다음 타임을 바로 이어 하는 일정에 높은 점수를 줍니다.
- **데이터**: 2026-12-30 기준 대구 3개 매장 7개 테마를 공식 예약 페이지에서 직접 확인해 시드로 넣었습니다. 없는 테마는 아래 **`➕ 찾는 테마가 없나요?`**에서 직접 등록하거나 URL을 제보할 수 있습니다.
- **무단 크롤링 없음**: 코로리·빠방 등 외부 서비스는 약관상 자동 수집이 금지돼 있어 사용하지 않습니다. 공식 지도 API(카카오) + 사용자 기여형 DB 구조입니다.
- **점수 기준**: 같은 매장 연방 보너스, 총 대기시간 최소화, 빡센 테마 여유 확보, 패기 사용 페널티, 마감 시간 여유 보너스의 합(높을수록 좋음). 각 플랜의 `📊 점수 근거`에서 항목별 점수를 볼 수 있습니다.
"""
    )

tab1, tab2, tab3 = st.tabs(["🗓️ 연방 스케줄러", "📥 제보·데이터 현황", "🔐 운영진 승인"])

# ===========================================================================
# TAB 1 · 연방 스케줄러
# ===========================================================================
with tab1:
    left, right = st.columns([1.55, 1.0], gap="large")

    # ------------------------------------------------------------------ 왼쪽
    with left:
        st.markdown("### 🔍 테마 찾기")
        regions = sorted({(stores_by_id.get(t.get("store_id")) or {}).get("region") or (t.get("store") or {}).get("region") or "기타" for t in approved_themes})
        region_opts = ["전체"] + regions
        if ss.get("f_region") not in region_opts:
            ss["f_region"] = "전체"
        c1, c2 = st.columns([1, 2.2])
        region = c1.selectbox("지역", region_opts, key="f_region")
        query = c2.text_input("검색", key="f_query", placeholder="매장 · 테마 · 장르 검색 (예: 루나, 스릴러, 동성로)")

        def _region_of(t: dict) -> str:
            return (stores_by_id.get(t.get("store_id")) or {}).get("region") or (t.get("store") or {}).get("region") or "기타"

        store_opts = ["전체 매장"] + sorted({(stores_by_id.get(t.get("store_id")) or {}).get("name") or t.get("store_name") or t.get("store_id") for t in approved_themes if region == "전체" or _region_of(t) == region})
        if ss.get("f_store") not in store_opts:
            ss["f_store"] = "전체 매장"
        store_sel = st.selectbox("매장", store_opts, key="f_store")

        q = (query or "").strip().lower()
        filtered = []
        for t in approved_themes:
            st_info = stores_by_id.get(t.get("store_id")) or t.get("store") or {}
            store_name = st_info.get("name") or t.get("store_name") or t.get("store_id") or ""
            if region != "전체" and _region_of(t) != region:
                continue
            if store_sel != "전체 매장" and store_name != store_sel:
                continue
            haystack = " ".join([str(t.get("name", "")), store_name, str(t.get("genre", "")), str(t.get("note", "")), str(st_info.get("address", "")), str(st_info.get("district", ""))]).lower()
            if q and q not in haystack:
                continue
            filtered.append(t)

        st.caption(f"검색 결과 **{len(filtered)}**개 테마 · 장바구니 **{len(ss.cart)}**개")

        # 매장별로 묶어서 카드 표시
        store_order: list[str] = []
        grouped: dict[str, list[dict]] = {}
        for t in filtered:
            sid = t.get("store_id") or "unknown"
            if sid not in grouped:
                grouped[sid] = []
                store_order.append(sid)
            grouped[sid].append(t)

        for sid in store_order:
            st_info = stores_by_id.get(sid) or (grouped[sid][0].get("store") or {})
            header = f"🏬 {st_info.get('name') or sid}"
            if st_info.get("district"):
                header += f" · {st_info.get('district')}"
            st.markdown(f"#### {header}")
            meta_bits = []
            if st_info.get("address"):
                meta_bits.append(f"📍 {st_info['address']}")
            if st_info.get("booking_url"):
                meta_bits.append(f"[예약 페이지]({st_info['booking_url']})")
            if meta_bits:
                st.caption(" · ".join(meta_bits))
            if st_info.get("note"):
                st.caption(f"ℹ️ {st_info['note']}")
            for t in grouped[sid]:
                tid = t["id"]
                in_cart = tid in ss.cart
                with st.container(border=True):
                    cc = st.columns([5.2, 1.15])
                    with cc[0]:
                        badges = [f"⏱ {t.get('duration_min')}분", f"👥 {t.get('min_players', '?')}~{t.get('max_players', '?')}인", f"💰 {price_text(t)}"]
                        if t.get("genre"):
                            badges.append(f"🎭 {t['genre']}")
                        if t.get("difficulty") is not None:
                            badges.append(f"난이도 {t['difficulty']}")
                        if t.get("fear_level") is not None:
                            badges.append("공포 없음" if int(t["fear_level"]) == 0 else f"공포 {t['fear_level']}")
                        title = f"**{t.get('name')}**"
                        if t.get("tight"):
                            title += "  `🔥 빡센 테마`"
                        if tid in ss.temp_themes:
                            title += "  `⏳ 임시(pending)`"
                        st.markdown(title)
                        st.markdown(" · ".join(badges))
                        rule = t.get("open_rule") or {}
                        slots = t.get("time_slots") or []
                        slot_preview = ", ".join(slots[:5]) + (" …" if len(slots) > 5 else "")
                        st.caption(f"🕐 타임표 {len(slots)}개 ({slot_preview}) · 예약 오픈 **D-{rule.get('days_before', 14)} {rule.get('time', '00:00')}**")
                        if t.get("note"):
                            st.caption(f"📝 {t['note']}")
                    with cc[1]:
                        if in_cart:
                            st.button("✅ 담김", key=f"added_{tid}", disabled=True, use_container_width=True)
                        else:
                            if st.button("＋ 담기", key=f"add_{tid}", use_container_width=True):
                                ss.cart[tid] = {"theme": t, "pinned_date": None}
                                ss.result = None
                                st.rerun()

        if not filtered:
            st.info("검색 결과가 없습니다. 아래 **`➕ 찾는 테마가 없나요?`**에서 직접 등록하거나 제보해 주세요.")

        # ---------------------------------------------------------------- 직접 등록 / URL 제보
        with st.expander("➕ 찾는 테마가 없나요? 직접 등록 / URL 제보", expanded=False):
            st.caption(
                "공식 예약 페이지 URL과 테마 정보를 알려 주시면 **① 이번 세션에서만 바로 쓰는 1회성 임시 테마**로 장바구니에 담고, "
                "**② 운영진 검토 대기(pending)** 제보로 저장합니다. 운영진이 승인하면 다음부터 정식 DB에 나옵니다."
            )
            with st.form("submission_form", clear_on_submit=False):
                f1, f2 = st.columns(2)
                f_store_name = f1.text_input("매장명 *", placeholder="예: 홍대 이스케이프")
                f_region = f2.text_input("지역(시·구)", placeholder="예: 서울 마포구")
                f1, f2, f3 = st.columns([2, 1.2, 1.2])
                f_name = f1.text_input("테마명 *", placeholder="예: 미드나잇 라이브러리")
                f_duration = f2.number_input("소요시간(분)", min_value=10, max_value=300, value=60, step=5)
                f_price = f3.number_input("1인 가격(원)", min_value=0, max_value=500000, value=25000, step=1000)
                f1, f2, f3 = st.columns(3)
                f_min_p = f1.number_input("최소 인원", min_value=1, max_value=10, value=2)
                f_max_p = f2.number_input("최대 인원", min_value=1, max_value=12, value=4)
                f_genre = f3.text_input("장르(선택)", placeholder="예: 스릴러, 문제방")
                f_slots = st.text_input("타임표 * (쉼표로 구분)", placeholder="예: 12:20, 13:50, 15:20, 16:50, 18:20, 19:50, 21:20, 22:50")
                f1, f2, f3 = st.columns([1, 1, 1])
                f_days_before = f1.number_input("예약 오픈 D-n", min_value=1, max_value=60, value=14)
                f_open_time = f2.text_input("예약 오픈 시각 (HH:MM)", value="00:00")
                f_genre2 = f3.selectbox("난이도(1~5, 모르면 미표기)", ["미표기", "1", "2", "3", "4", "5"])
                f1, f2 = st.columns(2)
                f_fear = f1.selectbox("공포도(0~5, 모르면 미표기)", ["미표기", "0", "1", "2", "3", "4", "5"])
                f_tight = f2.checkbox("🔥 빡센 테마(시간 남기기 빡빡함)", value=False)
                f_url = st.text_input("공식 예약 페이지 URL", placeholder="https://... ")
                f_note = st.text_input("메모(선택)", placeholder="예: 지하 1층 방문, 1시간 내 입금 필수")
                c1, c2 = st.columns(2)
                f_temp = c1.checkbox("1회성 임시 사용 — 지금 세션 장바구니에 바로 담기", value=True)
                f_pending = c2.checkbox("운영진 검토 대기(pending)로 제보 저장", value=True)
                submitted = st.form_submit_button("등록 / 제보하기", type="primary")

            if submitted:
                errors = []
                if not f_store_name.strip():
                    errors.append("매장명을 입력해 주세요.")
                if f_temp and not f_name.strip():
                    errors.append("임시 사용하려면 테마명을 입력해 주세요.")
                slots_parsed: list[str] = []
                if f_slots.strip():
                    for raw_slot in re.split(r"[,\s/]+", f_slots.strip()):
                        if not raw_slot:
                            continue
                        try:
                            slots_parsed.append(engine.format_clock(engine.parse_clock(raw_slot)))
                        except ValueError:
                            errors.append(f"타임표 '{raw_slot}'는 HH:MM 형식이 아닙니다.")
                            break
                    slots_parsed = sorted(set(slots_parsed))
                if f_temp and not slots_parsed:
                    errors.append("임시 사용하려면 타임표(예: 12:20, 13:50)를 입력해 주세요.")
                try:
                    open_time_norm = engine.format_clock(engine.parse_clock(f_open_time))
                except ValueError:
                    errors.append("예약 오픈 시각은 HH:MM 형식이어야 합니다.")
                    open_time_norm = "00:00"
                if not f_pending and not f_temp and not f_url.strip():
                    errors.append("제보로 저장하려면 최소한 예약 페이지 URL 이 필요합니다.")

                if f_url.strip() and not re.match(r"^https?://[^\s]+$", f_url.strip()):
                    errors.append("예약 페이지 URL 은 http:// 또는 https:// 로 시작해야 합니다.")

                if errors:
                    for e in errors:
                        st.error(e)
                else:
                    seed_text = f"{f_store_name.strip()}|{f_name.strip()}|{int(f_duration)}"
                    sid = "custom_" + hashlib.md5(f_store_name.strip().encode("utf-8")).hexdigest()[:6]
                    tid = "custom_" + hashlib.md5(seed_text.encode("utf-8")).hexdigest()[:8]
                    theme = {
                        "id": tid,
                        "name": f_name.strip() or "(제목 미입력)",
                        "store_id": sid,
                        "store_name": f_store_name.strip(),
                        "region": f_region.strip().split()[0] if f_region.strip() else "기타",
                        "genre": f_genre.strip() or "미분류",
                        "duration_min": int(f_duration),
                        "min_players": int(f_min_p),
                        "max_players": int(f_max_p),
                        "price_per_person": int(f_price),
                        "price_note": f"1인 {int(f_price):,}원 (사용자 제보)",
                        "time_slots": slots_parsed,
                        "open_rule": {"days_before": int(f_days_before), "time": open_time_norm},
                        "booking_url": f_url.strip(),
                        "note": f_note.strip() or "사용자 제보 테마",
                        "difficulty": None if f_genre2 == "미표기" else int(f_genre2),
                        "fear_level": None if f_fear == "미표기" else int(f_fear),
                        "tight": bool(f_tight),
                        "status": "pending",
                        "source": "사용자 제보(운영진 검토 대기)",
                        "store": {
                            "id": sid,
                            "name": f_store_name.strip(),
                            "region": f_region.strip().split()[0] if f_region.strip() else "기타",
                            "district": " ".join(f_region.strip().split()[1:]) or None,
                            "address": f_region.strip() or None,
                            "lat": None,
                            "lng": None,
                            "booking_url": f_url.strip(),
                        },
                    }
                    msgs = []
                    if f_pending:
                        try:
                            store_obj.add_submission(theme, source_url=f_url.strip(), note=f_note.strip() or None)
                            msgs.append("운영진 검토 대기(pending)로 제보를 저장했습니다.")
                        except Exception as exc:  # noqa: BLE001
                            st.error(f"제보 저장 오류: {exc}")
                    if f_temp:
                        ss.temp_themes[tid] = theme
                        ss.cart[tid] = {"theme": theme, "pinned_date": None}
                        msgs.append(f"'{theme['name']}'을(를) 이번 세션 장바구니에 임시로 담았습니다.")
                        ss.result = None
                    if msgs:
                        ss.flash = " / ".join(msgs)
                        st.rerun()

    # ------------------------------------------------------------------ 오른쪽
    with right:
        st.markdown("### 🧺 연방 장바구니")
        if not ss.cart:
            st.caption("아직 담은 테마가 없어요. 왼쪽 목록에서 **`＋ 담기`**를 눌러 주세요.")
            if st.button("🎯 대구 7테마 예시로 채워 보기", use_container_width=True):
                for t in dataset.get("themes", []):
                    if t.get("status", "approved") == "approved":
                        ss.cart[t["id"]] = {"theme": t, "pinned_date": None}
                ss.result = None
                st.rerun()
        day_choices = ["__none__"] + [_date_str(d["date"]) for d in ss.days]
        for tid in list(ss.cart.keys()):
            item = ss.cart[tid]
            t = item["theme"]
            st_info = stores_by_id.get(t.get("store_id")) or t.get("store") or {}
            with st.container(border=True):
                c1, c2 = st.columns([4.2, 0.9])
                with c1:
                    name_line = f"**{t.get('name')}** · {t.get('duration_min')}분"
                    if t.get("tight"):
                        name_line += " `🔥`"
                    st.markdown(name_line)
                    st.caption(f"{st_info.get('name') or t.get('store_name') or t.get('store_id')} · {price_text(t)}")
                with c2:
                    if st.button("🗑️", key=f"rm_{tid}", help="장바구니에서 빼기"):
                        del ss.cart[tid]
                        ss.result = None
                        st.rerun()
                # 날짜 고정 옵션
                pin_key = f"pin_{tid}"
                if ss.get(pin_key) not in day_choices:
                    ss[pin_key] = item.get("pinned_date") if item.get("pinned_date") in day_choices else "__none__"
                pin_choice = st.selectbox(
                    "날짜 고정 (선택)",
                    options=day_choices,
                    key=pin_key,
                    format_func=lambda v: "고정 안 함" if v == "__none__" else f"📌 {engine.date_label_ko(v)} 에만",
                )
                item["pinned_date"] = None if pin_choice == "__none__" else pin_choice

        st.markdown("### 📅 여행 날짜")
        st.caption("날짜별로 **몇 시 이후 시작** / **몇 시 이전 종료**를 정합니다. (종료는 다음 날까지 허용 가능)")
        hdr = st.columns([1.3, 1.05, 1.05, 0.95, 0.55])
        hdr[0].caption("날짜")
        hdr[1].caption("시작 ≥")
        hdr[2].caption("종료 ≤")
        hdr[3].caption("익일")
        for i in range(len(ss.days)):
            day = ss.days[i]
            uid = day["uid"]
            cols = st.columns([1.3, 1.05, 1.05, 0.95, 0.55])
            d_val = cols[0].date_input("날짜", value=day["date"], key=f"day_date_{uid}", label_visibility="collapsed", format="YYYY-MM-DD")
            e_val = cols[1].time_input("시작", value=day["earliest"], key=f"day_earliest_{uid}", label_visibility="collapsed", step=300)
            l_val = cols[2].time_input("종료", value=day["latest"], key=f"day_latest_{uid}", label_visibility="collapsed", step=300)
            nd_val = cols[3].checkbox("익일까지", value=day.get("next_day", False), key=f"day_next_{uid}", label_visibility="collapsed")
            day["date"], day["earliest"], day["latest"], day["next_day"] = d_val, e_val, l_val, nd_val
            if len(ss.days) > 1 and cols[4].button("✕", key=f"day_del_{uid}", help="이 날짜 삭제"):
                del ss.days[i]
                ss.result = None
                st.rerun()
        if st.button("➕ 날짜 추가", key="add_day"):
            last_date = ss.days[-1]["date"]
            if isinstance(last_date, datetime):
                last_date = last_date.date()
            ss.days.append(
                {
                    "uid": uuid.uuid4().hex[:8],
                    "date": last_date + timedelta(days=1),
                    "earliest": time(10, 0),
                    "latest": time(23, 0),
                    "next_day": False,
                }
            )
            ss.result = None
            st.rerun()

        st.markdown("### ⚙️ 조건 옵션")
        meals_on = st.checkbox("🍽️ 식사 시간 포함 (점심/저녁 공백 확보)", key="opt_meals", value=False)
        lunch_min, dinner_min = 0, 0
        if meals_on:
            m1, m2 = st.columns(2)
            l_on = m1.checkbox("점심 (11:30~14:30)", value=True, key="opt_lunch_on")
            l_choice = m1.selectbox("점심 분", MEAL_CHOICES, index=2, key="opt_lunch_min", label_visibility="collapsed")
            d_on = m2.checkbox("저녁 (17:00~20:30)", value=True, key="opt_dinner_on")
            d_choice = m2.selectbox("저녁 분", MEAL_CHOICES, index=2, key="opt_dinner_min", label_visibility="collapsed")
            lunch_min = int(l_choice) if l_on else 0
            dinner_min = int(d_choice) if d_on else 0

        slack_min = st.slider("⚡ 패기 허용 (분)", min_value=0, max_value=20, value=0, step=1, key="opt_slack", help="테마를 빨리 나와서 다음 테마 시작과 최대 이만큼 겹쳐도 된다고 볼지 정합니다. (0 = 겹침 없음)")
        slack_skip_tight = st.checkbox("🔥 빡센 테마에는 패기 미적용 (권장)", value=True, key="opt_skip_tight")
        tight_gap_min = st.number_input("빡센 테마 최소 휴식 간격 (분)", min_value=0, max_value=60, value=0, step=5, key="opt_tight_gap", help="빡센 테마 앞뒤로 이동시간 외에 추가로 필요한 휴식 간격")
        o1, o2 = st.columns(2)
        mode_label = o1.selectbox("이동 수단", list(MODE_LABELS.values()), key="opt_mode")
        mode = [k for k, v in MODE_LABELS.items() if v == mode_label][0]
        players = o2.number_input("인원 (비용 계산)", min_value=1, max_value=10, value=2, step=1, key="opt_players")
        o3, o4 = st.columns(2)
        prefer_same_store = o3.checkbox("🏬 같은 매장 연방 우선", value=True, key="opt_prefer_same")
        max_plans = o4.selectbox("보여줄 플랜 수", [3, 4, 5], index=0, key="opt_max_plans")

        run_clicked = st.button("🔎 최적 플랜 찾기", type="primary", use_container_width=True, key="run_btn")

    # ------------------------------------------------------------------ 실행
    if run_clicked:
        if not ss.cart:
            st.warning("장바구니가 비어 있습니다. 먼저 테마를 담아 주세요.")
        else:
            try:
                days_payload = build_days_payload(ss.days)
                options = engine.ScheduleOptions(
                    slack_min=int(slack_min),
                    slack_skip_tight=bool(slack_skip_tight),
                    tight_gap_min=int(tight_gap_min),
                    prefer_same_store=bool(prefer_same_store),
                    mode=mode,
                    players=int(players),
                    lunch_minutes=int(lunch_min),
                    dinner_minutes=int(dinner_min),
                    max_plans=int(max_plans),
                    time_limit_s=2.5,
                )
                ds_now = current_dataset(store_obj)
                selected = [
                    {"theme_id": tid, "theme": item["theme"], "pinned_date": item.get("pinned_date")}
                    for tid, item in ss.cart.items()
                ]
                resolver = api_clients.build_travel_time_fn(dataset=ds_now, storage=store_obj, secrets=secrets)
                with st.spinner("최적 플랜을 계산하는 중…"):
                    res = engine.schedule(selected, days_payload, dataset=ds_now, options=options, travel_time_fn=resolver)
                # 독립 검증(하드 제약 위반 0건 확인) 결과를 플랜에 붙여 둔다
                if res.get("ok"):
                    for plan in res["plans"]:
                        plan["_violations"] = engine.validate_plan(plan, ds_now, travel_time_fn=resolver)
                ss.result = res
                ss.result_dataset = ds_now
            except Exception as exc:  # noqa: BLE001
                ss.result = None
                st.error(f"스케줄 계산 오류: {exc}")

    # ------------------------------------------------------------------ 결과
    st.divider()
    result = ss.get("result")
    if not result:
        st.info("⬆️ 왼쪽에서 테마를 담고 오른쪽에서 조건을 정한 뒤 **`🔎 최적 플랜 찾기`**를 눌러 주세요. (예시 버튼: 장바구니의 **`🎯 대구 7테마 예시로 채워 보기`**)")
    else:
        render_ds = ss.get("result_dataset") or dataset

        if not result.get("ok"):
            st.subheader("😢 조건을 만족하는 플랜을 찾지 못했습니다")
            diag = result.get("diagnostics") or {}
            if diag.get("reason"):
                st.error(diag["reason"])
            for inf in diag.get("infeasible_themes") or []:
                st.markdown(f"- **{inf['name']}** — {inf['reason']}")
            for w in result.get("warnings") or []:
                st.warning(w)
            if diag.get("suggestions"):
                st.markdown("**이렇게 바꿔 보세요**")
                for s in diag["suggestions"]:
                    st.markdown(f"- {s}")
        else:
            plans = result["plans"]
            stats = result.get("stats") or {}
            cap = f"계산 {stats.get('elapsed_ms', '-')}ms · 후보 {stats.get('candidates', '-')}개 · 검토한 날짜 분배 {stats.get('partitions_checked', '-')}개"
            st.subheader(f"🏆 추천 플랜 {len(plans)}개")
            st.caption(cap)
            for w in result.get("warnings") or []:
                st.warning(w)

            # 한눈에 비교표
            overview_rows = []
            for p in plans:
                ends = " · ".join(f"{d['date_label']} {d['end']}" for d in p["days"] if d["themes"])
                overview_rows.append(
                    [
                        f"**{p['label']}**",
                        f"{p['total_cost']:,}원",
                        f"{p['theme_count']}개",
                        f"{p['total_wait_min']:.0f}분",
                        f"{p['total_overlap_min']:.0f}분",
                        f"{p['score']:.1f}",
                        ends or "-",
                    ]
                )
            st.markdown(md_table(["플랜", f"총 예상 비용({plans[0].get('players', 2)}인)", "테마", "총 대기", "패기 겹침", "점수", "하루 종료"], overview_rows))

            plan_tabs = st.tabs([p["label"] for p in plans])
            for pt, plan in zip(plan_tabs, plans):
                with pt:
                    render_plan(plan, render_ds)

# ===========================================================================
# TAB 2 · 제보·데이터 현황
# ===========================================================================
with tab2:
    st.subheader("📥 데이터 현황")
    ds_now = current_dataset(store_obj)
    try:
        submissions_all = store_obj.list_submissions()
    except Exception as exc:  # noqa: BLE001
        submissions_all = []
        st.error(f"제보 목록을 불러오지 못했습니다: {exc}")
    pending_subs = [s for s in submissions_all if s.get("status") == "pending"]
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("저장소 모드", "Supabase 실DB" if store_obj.mode == "supabase" else "로컬 JSON")
    c2.metric("승인 테마", len(ds_now.get("themes", [])))
    c3.metric("매장", len(ds_now.get("stores", [])))
    c4.metric("제보 대기(pending)", len(pending_subs))
    if store_obj.mode == "local":
        st.info(
            "현재 **로컬 JSON 모드**(`data/themes.json`, `data/submissions.json`)로 동작 중입니다. "
            "Streamlit Cloud 에서는 서버가 재시작되면 로컬 파일 변경이 초기화될 수 있어요. "
            "**Supabase secrets**(`SUPABASE_URL`, `SUPABASE_KEY`)를 넣으면 제보·승인이 영구 저장됩니다."
        )
    if getattr(store_obj, "fallback_reason", None):
        st.warning(store_obj.fallback_reason)
    if getattr(store_obj, "volatile", False):
        st.warning("이 서버에서는 파일 쓰기가 막혀 있어 제보가 메모리에만 보관됩니다(재시작 시 사라짐).")
    if ss.temp_themes:
        st.caption("이번 세션 1회성 임시 테마: " + ", ".join(t["name"] for t in ss.temp_themes.values()))

    st.markdown("### 📚 승인된 정식 DB")
    db_rows = []
    for t in ds_now.get("themes", []):
        if t.get("status", "approved") != "approved" and t["id"] not in ss.temp_themes:
            continue
        rule = t.get("open_rule") or {}
        db_rows.append(
            [
                t.get("store_name") or (stores_by_id.get(t.get("store_id")) or {}).get("name") or t.get("store_id"),
                t.get("name") + (" 🔥" if t.get("tight") else ""),
                f"{t.get('duration_min')}분",
                f"{t.get('min_players', '?')}~{t.get('max_players', '?')}인",
                price_text(t),
                ", ".join(t.get("time_slots") or []),
                f"D-{rule.get('days_before', 14)} {rule.get('time', '00:00')}",
                f"[링크]({t['booking_url']})" if t.get("booking_url") else "-",
            ]
        )
    st.markdown(md_table(["매장", "테마", "소요", "인원", "가격", "타임표", "오픈", "예약"], db_rows))

    st.markdown("### 📨 제보 내역")
    if not submissions_all:
        st.caption("아직 제보가 없습니다. **🗓️ 연방 스케줄러** 탭의 `➕ 찾는 테마가 없나요?`에서 등록할 수 있어요.")
    status_badge = {"pending": "⏳ 검토 대기", "approved": "✅ 승인 완료", "rejected": "❌ 반려"}
    for sub in submissions_all[:50]:
        payload = sub.get("payload") or {}
        with st.container(border=True):
            st.markdown(f"**{payload.get('name') or '(제목 미입력)'}** · {payload.get('store_name') or payload.get('store_id') or '-'} — `{status_badge.get(sub.get('status'), sub.get('status'))}`")
            st.caption(
                f"접수 {sub.get('created_at', '-')} · 소요 {payload.get('duration_min', '-')}분 · "
                f"타임표 {len(payload.get('time_slots') or [])}개 · 오픈 D-{(payload.get('open_rule') or {}).get('days_before', '-')} {(payload.get('open_rule') or {}).get('time', '-')}"
                + (f" · 검토메모: {sub.get('review_note')}" if sub.get("review_note") else "")
            )
            if sub.get("source_url"):
                st.caption(f"🔗 {sub['source_url']}")
            with st.expander("제보 원본 보기"):
                st.json(payload)

    st.markdown("### 🛰️ 외부 API 연결 상태")
    kakao_key = str(secrets.get("KAKAO_REST_API_KEY") or "").strip()
    a1, a2, a3 = st.columns(3)
    a1.metric("Supabase", "연결됨" if store_obj.mode == "supabase" else "미설정(로컬)")
    a2.metric("카카오 로컬 API", "키 있음" if kakao_key else "미설정")
    a3.metric("카카오모빌리티", "키 있음" if (str(secrets.get("KAKAO_MOBILITY_REST_API_KEY") or "").strip() or kakao_key) else "미설정")
    st.caption(
        "카카오 키가 없어도 앱은 내장 이동시간 테이블(서이룸↔지구별 도보 6분 · 플러스↔동성로 대중교통 29분/택시 12분)로 100% 동작합니다. "
        "키를 넣으면 좌표가 없는 매장(플러스이스케이프)을 카카오 로컬 API로 조회하고, 좌표 기반 추정·카카오모빌리티 길찾기 결과를 `travel_cache`에 캐싱합니다."
    )

# ===========================================================================
# TAB 3 · 운영진 승인
# ===========================================================================
with tab3:
    st.subheader("🔐 운영진 승인")
    admin_pw = str(secrets.get("ADMIN_PASSWORD") or "").strip()
    if not admin_pw or admin_pw == "change-me":
        st.warning(
            "`ADMIN_PASSWORD` secret 이 없거나 예시 값(`change-me`) 그대로라 승인 탭이 잠겨 있습니다. "
            "로컬은 `.streamlit/secrets.toml`(예시: `.streamlit/secrets.toml.example`), "
            "Streamlit Cloud 는 앱 → **Settings → Secrets** 에 `ADMIN_PASSWORD = \"...\"` 를 추가해 주세요."
        )
    elif not ss.admin_ok:
        st.caption("pending 제보를 승인(정식 DB 반영)하거나 반려하려면 운영진 비밀번호를 입력해 주세요.")
        entered = st.text_input("운영진 비밀번호", type="password", key="admin_pw_input")
        if st.button("로그인", key="admin_login", type="primary"):
            if hmac.compare_digest(str(entered).encode("utf-8"), admin_pw.encode("utf-8")):
                ss.admin_ok = True
                st.rerun()
            else:
                st.error("비밀번호가 맞지 않습니다.")
    else:
        top1, top2 = st.columns([4, 1])
        top1.success("운영진 인증 완료")
        if top2.button("로그아웃", key="admin_logout"):
            ss.admin_ok = False
            st.rerun()
        if store_obj.mode == "supabase" and not getattr(store_obj, "can_review", True):
            st.warning("Supabase 모드에서 승인·반려를 저장하려면 `SUPABASE_SERVICE_KEY`(service_role) secret 이 필요합니다. (없으면 RLS 때문에 쓰기가 거부됩니다)")
        try:
            pending = store_obj.list_submissions(status="pending")
        except Exception as exc:  # noqa: BLE001
            pending = []
            st.error(f"제보 목록 오류: {exc}")
        if not pending:
            st.info("대기 중인 pending 제보가 없습니다.")
        for sub in pending:
            payload = sub.get("payload") or {}
            sub_id = sub.get("id")
            with st.container(border=True):
                st.markdown(f"**{payload.get('name') or '(제목 미입력)'}** · {payload.get('store_name') or payload.get('store_id') or '-'}")
                st.caption(
                    f"접수 {sub.get('created_at', '-')} · ID `{sub_id}` · "
                    f"소요 {payload.get('duration_min', '-')}분 · {payload.get('min_players', '?')}~{payload.get('max_players', '?')}인 · "
                    f"1인 {payload.get('price_per_person', '-')}원 · 오픈 D-{(payload.get('open_rule') or {}).get('days_before', '-')} {(payload.get('open_rule') or {}).get('time', '-')}"
                )
                st.markdown(
                    f"타임표: `{', '.join(payload.get('time_slots') or []) or '-'}` · 빡센 테마: {'🔥 예' if payload.get('tight') else '아니오'}"
                )
                if sub.get("source_url"):
                    st.caption(f"🔗 {sub['source_url']}")
                if sub.get("submitter_note"):
                    st.caption(f"📝 제보 메모: {sub['submitter_note']}")
                with st.expander("원본 payload(JSON) 보기"):
                    st.json(payload)
                b1, b2, b3 = st.columns([1.1, 0.8, 2.1])
                rv_note = b3.text_input("검토 메모(선택)", key=f"rev_note_{sub_id}", placeholder="예: 공식 페이지 확인 완료")
                incomplete = payload.get("name") in (None, "", "(제목 미입력)") or not payload.get("time_slots")
                if incomplete:
                    st.caption("⚠️ 테마명 또는 타임표가 없어 승인할 수 없습니다. 정보를 채워 다시 등록한 뒤 이 건은 반려해 주세요.")
                if b1.button("✅ 승인 → 정식 DB 반영", key=f"approve_{sub_id}", type="primary", disabled=incomplete):
                    try:
                        store_obj.review_submission(sub_id, "approved", rv_note or None)
                        ss.result = None
                        ss.flash = f"'{payload.get('name')}'을(를) 정식 DB에 반영했습니다."
                        st.rerun()
                    except Exception as exc:  # noqa: BLE001
                        st.error(f"승인 처리 오류: {exc}")
                if b2.button("❌ 반려", key=f"reject_{sub_id}"):
                    try:
                        store_obj.review_submission(sub_id, "rejected", rv_note or None)
                        st.rerun()
                    except Exception as exc:  # noqa: BLE001
                        st.error(f"반려 처리 오류: {exc}")

        st.markdown("### 처리 완료된 제보")
        try:
            done = [s for s in store_obj.list_submissions() if s.get("status") != "pending"]
        except Exception:  # noqa: BLE001
            done = []
        if not done:
            st.caption("아직 처리된 제보가 없습니다.")
        for sub in done[:30]:
            payload = sub.get("payload") or {}
            badge = "✅ 승인" if sub.get("status") == "approved" else "❌ 반려"
            st.markdown(f"- {badge} · **{payload.get('name') or '(제목 미입력)'}** ({payload.get('store_name') or '-'}) · {sub.get('reviewed_at') or '-'}" + (f" · 메모: {sub.get('review_note')}" if sub.get("review_note") else ""))

        # 방문자가 API 할당량을 소모하지 못하도록 운영진에게만 노출
        kakao_key = str(secrets.get("KAKAO_REST_API_KEY") or "").strip()
        if kakao_key and st.button("🧪 카카오 API로 매장 주소 조회 테스트", key="kakao_test"):
            client = api_clients.KakaoLocalClient(kakao_key)
            for s in dataset.get("stores", []):
                try:
                    hit = client.geocode_store(s)
                    if hit:
                        st.success(f"{s.get('name')}: ({hit['lat']}, {hit['lng']}) · {hit.get('address') or hit.get('name') or ''}")
                    else:
                        st.warning(f"{s.get('name')}: 검색 결과 없음")
                except Exception as exc:  # noqa: BLE001
                    st.error(f"{s.get('name')}: {exc}")
