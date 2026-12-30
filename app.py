"""app.py — 방탈출 연방 스케줄러 화면 (Streamlit).

- 일정 짜기: 테마 → 날짜 → 조건 → 플랜 비교 · 예약 오픈 일정
- 제보·데이터 현황: 승인된 테마와 제보 상태
- 운영진: ADMIN_PASSWORD 인증 후 제보 승인 / 반려

계산은 engine.py(순수 Python)가 담당한다. 모든 화면은 375px 휴대폰 폭을 기준으로 한 줄 흐름으로 배치한다.
"""

from __future__ import annotations

import hashlib
import hmac
import html
import re
import uuid
from datetime import date, datetime, time, timedelta

import streamlit as st

import api_clients
import engine
import storage as storage_mod

st.set_page_config(page_title="연방 스케줄러 · escape-scheduler", page_icon=":material/lock_open:", layout="centered")

WEEKDAY_KO = ["월", "화", "수", "목", "금", "토", "일"]
MODE_LABELS = {"transit": "대중교통", "walk": "도보", "taxi": "택시"}
MEAL_CHOICES = [30, 45, 60, 90]

# 색은 .streamlit/config.toml 의 테마와 맞춘다. 사용자 입력은 반드시 esc() 를 거쳐 HTML 에 넣는다.
CSS = """
<style>
[data-testid="stMainBlockContainer"] {max-width: 760px; padding-top: 3.5rem; padding-bottom: 5rem;}
[data-testid="stMainBlockContainer"] p, [data-testid="stMainBlockContainer"] li, .es {word-break: keep-all; overflow-wrap: anywhere;}
[data-testid="stHeadingWithActionElements"] h3 {padding-top: 1.75rem;}
[class*="st-key-row_"] {padding: 0 0 .75rem; border-bottom: 1px solid #E6E8EB; flex-wrap: nowrap !important;}
[class*="st-key-row_"] > div:first-child {min-width: 0; flex: 1 1 0;}
[class*="st-key-dayhead_"], [class*="st-key-daytime_"] {flex-wrap: nowrap !important;}
[class*="st-key-dayhead_"] > div:first-child, [class*="st-key-daytime_"] > div {min-width: 0; flex: 1 1 0;}
.es {margin-bottom: 1rem; font-variant-numeric: tabular-nums; line-height: 1.5; color: #1B2024;}
.es a {color: #0B6E5B;}
.es-name {font-weight: 650;}
[class*="st-key-row_"] .es {margin-bottom: 1rem;}
.es-in {color: #0B6E5B; font-size: .8125rem; font-weight: 600; margin-left: .4rem; white-space: nowrap;}
.es-sub {color: #5B646C; font-size: .875rem;}
.es-tag {color: #A3410B; font-size: .8125rem; font-weight: 600; margin-left: .4rem; white-space: nowrap;}
.es-stats {display: grid; grid-template-columns: repeat(auto-fit, minmax(130px, 1fr)); gap: .75rem 1rem; margin: .25rem 0 .75rem;}
.es-stats b {display: block; font-size: 1.25rem; font-weight: 700; white-space: nowrap;}
.es-stats span {color: #5B646C; font-size: .8125rem;}
.es-ok {color: #0B6E5B; font-size: .875rem; font-weight: 600;}
.es-day {display: flex; flex-wrap: wrap; justify-content: space-between; align-items: baseline; gap: 0 1rem; margin: 1.5rem 0 .6rem;}
.es-day b {font-size: 1.125rem;}
.es-tl {display: grid; grid-template-columns: 3.1rem 1fr; column-gap: .9rem;}
.es-tl > .t {text-align: right; font-weight: 650; padding-top: .55rem;}
.es-tl > .t small {display: block; font-weight: 400; font-size: .8125rem; color: #5B646C;}
.es-tl > .c {border-left: 2px solid #D5DADE; padding: .3rem 0 .3rem .9rem;}
.es-tl > .c.theme > div {background: #F1F5F4; border-radius: 8px; padding: .55rem .8rem;}
.es-tl > .c.move {color: #5B646C; font-size: .875rem; border-left-style: dotted;}
.es-tl > .t.move {font-weight: 400; font-size: .8125rem; color: #5B646C; padding-top: .35rem;}
.es-line {display: flex; justify-content: space-between; gap: 1rem; padding: .5rem 0; border-bottom: 1px solid #E6E8EB;}
.es-line > :last-child {text-align: right; flex: none; max-width: 55%;}
.es-open {padding: .7rem 0; border-bottom: 1px solid #E6E8EB;}
.es-open > div:first-child {display: flex; justify-content: space-between; gap: 1rem; font-weight: 650;}
@media (max-width: 640px) {
  [data-testid="stMainBlockContainer"] {padding-left: 1rem; padding-right: 1rem;}
  [data-testid="stMainBlockContainer"] h1 {font-size: 1.75rem;}
}
</style>
"""


def esc(value) -> str:
    return html.escape(str(value if value is not None else ""), quote=True)


def show_html(body: str) -> None:
    st.markdown(f'<div class="es">{body}</div>', unsafe_allow_html=True)


def booking_link(url, label: str = "예약 페이지") -> str:
    url = str(url or "").strip()
    if not re.match(r"^https?://", url):
        return ""
    return f'<a href="{esc(url)}" target="_blank" rel="noopener noreferrer">{esc(label)}</a>'


def stats_html(items: list[tuple[str, str]]) -> str:
    return '<div class="es-stats">' + "".join(f"<div><span>{esc(k)}</span><b>{esc(v)}</b></div>" for k, v in items) + "</div>"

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


def timeline_html(day: dict) -> str:
    """하루 일정을 세로 타임라인으로 그린다(휴대폰에서도 가로 스크롤 없음)."""
    out = [f'<div class="es-day"><b>{esc(day["date_label"])}</b><span class="es-sub">{esc(day["start"])} ~ {esc(day["end"])}, 테마 {day["theme_count"]}개</span></div><div class="es-tl">']
    for b in day["blocks"]:
        if b["kind"] == "theme":
            notes = [b["store_name"]]
            if b["overlap_before_min"] and b["overlap_before_min"] > 0:
                notes.append(f"앞 테마와 {b['overlap_before_min']:.0f}분 겹침")
            elif b["wait_before_min"] and b["wait_before_min"] > 0:
                notes.append(f"대기\u00a0{b['wait_before_min']:.0f}분")
            tag = '<span class="es-tag">빡센 테마</span>' if b["tight"] else ""
            out.append(
                f'<div class="t">{esc(b["start_label"])}<small>{esc(b["end_label"])}</small></div>'
                f'<div class="c theme"><div><span class="es-name">{esc(b["name"])}</span>{tag}'
                f'<div class="es-sub">{esc(" · ".join(notes))}</div></div></div>'
            )
        elif b["kind"] == "travel":
            way = {"walk": "도보", "taxi": "택시"}.get(b.get("mode"), "대중교통")
            est = " (추정)" if b.get("estimated") else ""
            out.append(f'<div class="t move">{esc(b["start"])}</div><div class="c move">{esc(b["to_store_name"])}까지 {way} {b["minutes"]:.0f}분{est}</div>')
        elif b["kind"] == "meal":
            out.append(f'<div class="t move">{esc(b["start"])}</div><div class="c move">{esc(b["meal_label"])} {b["minutes"]}분 확보</div>')
    return "".join(out) + "</div>"


def open_timeline_html(items: list[dict]) -> str:
    groups: dict[str, list[dict]] = {}
    for item in items:
        groups.setdefault(item["open_dt"], []).append(item)
    out = []
    for group in groups.values():
        head = group[0]
        days = head.get("days_until_open")
        status = "이미 열림" if head.get("is_open_passed") else {0: "오늘", 1: "내일"}.get(days, f"{days}일 뒤")
        rows = []
        for it in group:
            link = booking_link(it.get("booking_url"), "예약")
            rows.append(f'<div>{esc(it["theme_name"])} <span class="es-sub">{esc(engine.date_label_ko(it["visit_date"]))} {esc(it["visit_start"])} 방문</span> {link}</div>')
        out.append(f'<div class="es-open"><div><span>{esc(head["open_label"])}</span><span class="es-sub">{esc(status)}</span></div>{"".join(rows)}</div>')
    return "".join(out)


def render_plan(plan: dict, ds: dict) -> None:
    """플랜 1개: 요약 → 날짜별 타임라인 → 예약 오픈 일정 → 비용·점수(접힘)."""
    players = plan.get("players", 2)
    stats = [(f"{players}인 비용", f"{plan['total_cost']:,}원"), ("총 대기", f"{plan['total_wait_min']:.0f}분")]
    if plan["total_overlap_min"]:
        stats.append(("패기 겹침", f"{plan['total_overlap_min']:.0f}분"))
    show_html(stats_html(stats))

    violations = plan.get("_violations")
    if violations is None:
        violations = engine.validate_plan(plan, ds)
    if violations:
        st.error("이 플랜은 조건에 맞지 않는 부분이 있습니다: " + " / ".join(violations))
    else:
        show_html('<div class="es-ok">타임표, 이동시간, 식사, 시간 제한을 모두 지킨 일정입니다.</div>')
    for w in plan.get("warnings") or []:
        st.warning(w)

    show_html("".join(timeline_html(d) for d in plan["days"] if d["themes"]))

    st.markdown("#### 예약 오픈 일정")
    show_html(open_timeline_html(plan.get("open_timeline", [])))

    with st.expander("비용 내역"):
        rows = []
        for c in plan["cost_breakdown"]:
            note = f'<div class="es-sub">{esc(c["note"])}</div>' if c.get("note") else ""
            rows.append(f'<div class="es-line"><div>{esc(c["name"])}{note}</div><b>{c["total"]:,}원</b></div>')
        show_html("".join(rows))
        st.caption("정가와 선결제가 기준입니다. 조조, 심야, 연방 할인은 빠져 있을 수 있습니다.")
    with st.expander("점수 근거"):
        sb = plan.get("score_breakdown", {})
        items = [
            ("같은 매장 연방", "다음 타임을 바로 이어 할수록 높음", sb.get("same_store_bonus", 0)),
            ("빡센 테마 앞뒤 여유", "뒤 최대 30분, 앞 최대 20분", sb.get("tight_rest_bonus", 0)),
            ("대기", "1분당 -0.2, 식사 시간 제외", sb.get("wait_penalty", 0)),
            ("패기 겹침", "1분당 -1.5", sb.get("overlap_penalty", 0)),
            ("일찍 마감", "종료 제한보다 일찍 끝날수록, 최대 90분", sb.get("finish_early_bonus", 0)),
            ("합계", "높을수록 좋은 플랜", plan["score"]),
        ]
        show_html("".join(f'<div class="es-line"><div>{esc(n)}<div class="es-sub">{esc(d)}</div></div><b>{v:.1f}</b></div>' for n, d, v in items))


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
    st.toast(ss.pop("flash"), icon=":material/check:")

# ---------------------------------------------------------------------------
# 헤더
# ---------------------------------------------------------------------------
st.markdown(CSS, unsafe_allow_html=True)
st.title("연방 스케줄러")
st.markdown("하고 싶은 방탈출 테마를 고르면 이동시간과 타임표를 맞춰 하루 일정을 짜 드립니다.")

tab1, tab2, tab3 = st.tabs(["일정 짜기", "제보·데이터 현황", "운영진"])

# ===========================================================================
# TAB 1 · 일정 짜기 (테마 → 날짜 → 조건 → 결과, 한 줄 흐름)
# ===========================================================================
with tab1:
    # ------------------------------------------------------------------ 테마
    st.subheader("테마 고르기")

    def _store_of(t: dict) -> dict:
        return stores_by_id.get(t.get("store_id")) or t.get("store") or {}

    def _region_of(t: dict) -> str:
        return _store_of(t).get("region") or "기타"

    regions = sorted({_region_of(t) for t in approved_themes})
    region = "전체"
    if len(regions) > 1:
        region_opts = ["전체"] + regions
        if ss.get("f_region") not in region_opts:
            ss["f_region"] = "전체"
        region = st.selectbox("지역", region_opts, key="f_region")
    query = st.text_input("테마 검색", key="f_query", placeholder="매장, 테마, 장르로 검색", label_visibility="collapsed")

    q = (query or "").strip().lower()
    grouped: dict[str, list[dict]] = {}
    for t in approved_themes:
        info = _store_of(t)
        if region != "전체" and _region_of(t) != region:
            continue
        haystack = " ".join(str(v or "") for v in (t.get("name"), info.get("name"), t.get("store_name"), t.get("genre"), t.get("note"), info.get("address"), info.get("district"))).lower()
        if q and q not in haystack:
            continue
        grouped.setdefault(t.get("store_id") or "unknown", []).append(t)

    if not ss.cart:
        if st.button("대구 7테마 예시로 채워 보기", key="fill_example", icon=":material/auto_awesome:"):
            for t in dataset.get("themes", []):
                if t.get("status", "approved") == "approved" and t.get("region", "대구") in (None, "대구") and not str(t["id"]).startswith("custom_"):
                    ss.cart[t["id"]] = {"theme": t, "pinned_date": None}
            ss.result = None
            st.rerun()

    for sid, themes in grouped.items():
        info = _store_of(themes[0])
        st.markdown(f"#### {info.get('name') or sid}")
        place = esc(info.get("address") or info.get("district") or "")
        show_html(f'<div class="es-sub">{place} {booking_link(info.get("booking_url"))}</div>')
        for t in themes:
            tid = t["id"]
            with st.container(horizontal=True, vertical_alignment="center", key=f"row_{tid}"):
                tag = '<span class="es-tag">빡센 테마</span>' if t.get("tight") else ""
                if tid in ss.temp_themes:
                    tag += '<span class="es-tag">임시 등록</span>'
                if tid in ss.cart:
                    tag += '<span class="es-in">담음</span>'
                facts = [f"{t.get('duration_min')}분", f"{t.get('min_players', '?')}~{t.get('max_players', '?')}인", price_text(t)]
                show_html(f'<span class="es-name">{esc(t.get("name"))}</span>{tag}<div class="es-sub">{esc(" · ".join(facts))}</div>')
                if tid in ss.cart:
                    if st.button("빼기", key=f"rm_{tid}", type="tertiary", width=76):
                        del ss.cart[tid]
                        ss.result = None
                        st.rerun()
                elif st.button("담기", key=f"add_{tid}", width=76):
                    ss.cart[tid] = {"theme": t, "pinned_date": None}
                    ss.result = None
                    st.rerun()
        with st.expander("타임표와 안내"):
            if info.get("note"):
                st.caption(info["note"])
            blocks = []
            for t in themes:
                rule = t.get("open_rule") or {}
                extra = [t["genre"]] if t.get("genre") else []
                if t.get("difficulty") is not None:
                    extra.append(f"난이도 {t['difficulty']}")
                if t.get("fear_level") is not None:
                    extra.append("공포 없음" if int(t["fear_level"]) == 0 else f"공포 {t['fear_level']}")
                extra.append(f"{rule.get('days_before', 14)}일 전 {rule.get('time', '00:00')} 예약 오픈")
                blocks.append(
                    f'<div class="es-open"><div>{esc(t.get("name"))}</div>{esc(", ".join(t.get("time_slots") or []))}'
                    f'<div class="es-sub">{esc(" · ".join(extra))}</div><div class="es-sub">{esc(t.get("note") or "")}</div></div>'
                )
            show_html("".join(blocks))

    if not grouped:
        st.info("검색 결과가 없습니다. 아래에서 테마를 직접 등록할 수 있습니다.")

    with st.expander("찾는 테마가 없나요? 직접 등록하기"):
        st.caption("등록하면 지금 일정에 바로 쓸 수 있고, 운영진이 승인하면 모두에게 보입니다.")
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
            f_tight = f2.checkbox("빡센 테마 (제한시간을 거의 다 씀)", value=False)
            f_url = st.text_input("공식 예약 페이지 URL", placeholder="https://... ")
            f_note = st.text_input("메모(선택)", placeholder="예: 지하 1층 방문, 1시간 내 입금 필수")
            c1, c2 = st.columns(2)
            f_temp = c1.checkbox("지금 일정에 바로 담기", value=True)
            f_pending = c2.checkbox("운영진에게 제보하기", value=True)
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
                        msgs.append("제보를 저장했습니다. 운영진 검토를 기다립니다.")
                    except Exception as exc:  # noqa: BLE001
                        st.error(f"제보 저장 오류: {exc}")
                if f_temp:
                    ss.temp_themes[tid] = theme
                    ss.cart[tid] = {"theme": theme, "pinned_date": None}
                    msgs.append(f"'{theme['name']}'을(를) 일정에 담았습니다.")
                    ss.result = None
                if msgs:
                    ss.flash = " / ".join(msgs)
                    st.rerun()


    # ------------------------------------------------------------------ 날짜
    st.subheader("날짜와 시간")
    day_cols = st.columns(2)
    for i in range(len(ss.days)):
        day = ss.days[i]
        uid = day["uid"]
        with day_cols[i % 2].container(border=True):
            with st.container(horizontal=True, vertical_alignment="bottom", key=f"dayhead_{uid}"):
                day["date"] = st.date_input(f"{i + 1}일차", value=day["date"], key=f"day_date_{uid}", format="YYYY-MM-DD")
                if len(ss.days) > 1 and st.button("", key=f"day_del_{uid}", icon=":material/delete:", help="이 날짜 삭제"):
                    del ss.days[i]
                    ss.result = None
                    st.rerun()
            with st.container(horizontal=True, key=f"daytime_{uid}"):
                day["earliest"] = st.time_input("시작 가능", value=day["earliest"], key=f"day_earliest_{uid}", step=300)
                day["latest"] = st.time_input("종료 제한", value=day["latest"], key=f"day_latest_{uid}", step=300)
            day["next_day"] = st.checkbox("종료 시각은 다음 날 새벽", value=day.get("next_day", False), key=f"day_next_{uid}")
    if st.button("날짜 추가", key="add_day", icon=":material/add:"):
        last_date = ss.days[-1]["date"]
        ss.days.append({"uid": uuid.uuid4().hex[:8], "date": last_date + timedelta(days=1), "earliest": time(10, 0), "latest": time(23, 0), "next_day": False})
        ss.result = None
        st.rerun()

    # ------------------------------------------------------------------ 조건
    st.subheader("조건")
    o1, o2 = st.columns(2)
    players = o1.number_input("인원", min_value=1, max_value=10, value=2, step=1, key="opt_players")
    mode = o2.selectbox("이동 수단", list(MODE_LABELS), format_func=MODE_LABELS.get, key="opt_mode")
    meals_on = st.checkbox("식사 시간 비워 두기", key="opt_meals", value=False)
    lunch_min, dinner_min = 0, 0
    if meals_on:
        m1, m2 = st.columns(2)
        l_on = m1.checkbox("점심 (11:30~14:30)", value=True, key="opt_lunch_on")
        l_choice = m1.selectbox("점심 시간", MEAL_CHOICES, index=2, key="opt_lunch_min", format_func=lambda v: f"{v}분", disabled=not l_on)
        d_on = m2.checkbox("저녁 (17:00~20:30)", value=True, key="opt_dinner_on")
        d_choice = m2.selectbox("저녁 시간", MEAL_CHOICES, index=2, key="opt_dinner_min", format_func=lambda v: f"{v}분", disabled=not d_on)
        lunch_min = int(l_choice) if l_on else 0
        dinner_min = int(d_choice) if d_on else 0

    with st.expander("세부 조건"):
        slack_min = st.slider("패기 허용 (분)", min_value=0, max_value=20, value=0, step=1, key="opt_slack", help="테마를 일찍 깨고 나온다고 보고 다음 테마와 겹쳐도 되는 시간입니다. 0이면 겹치지 않습니다.")
        slack_skip_tight = st.checkbox("빡센 테마에는 패기를 적용하지 않기", value=True, key="opt_skip_tight")
        prefer_same_store = st.checkbox("같은 매장 테마를 이어서 배치", value=True, key="opt_prefer_same")
        tight_gap_min = st.number_input("빡센 테마 앞뒤 휴식 (분)", min_value=0, max_value=60, value=0, step=5, key="opt_tight_gap")
        max_plans = st.selectbox("보여줄 플랜 수", [3, 4, 5], index=0, key="opt_max_plans")

    if ss.cart:
        with st.expander("특정 날짜에 할 테마 정하기"):
            day_choices = ["__none__"] + list(dict.fromkeys(_date_str(d["date"]) for d in ss.days))
            for tid, item in ss.cart.items():
                pin_key = f"pin_{tid}"
                if ss.get(pin_key) not in day_choices:
                    ss[pin_key] = item.get("pinned_date") if item.get("pinned_date") in day_choices else "__none__"
                pin_choice = st.selectbox(item["theme"].get("name") or tid, day_choices, key=pin_key, format_func=lambda v: "날짜 상관없음" if v == "__none__" else engine.date_label_ko(v))
                item["pinned_date"] = None if pin_choice == "__none__" else pin_choice

    names = ", ".join(str(i["theme"].get("name")) for i in ss.cart.values())
    show_html(f'<b>담은 테마 {len(ss.cart)}개</b><div class="es-sub">{esc(names) or "위에서 테마를 먼저 담아 주세요."}</div>')
    run_clicked = st.button("최적 플랜 찾기", type="primary", width="stretch", key="run_btn", disabled=not ss.cart)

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
    result = ss.get("result")
    if result and not result.get("ok"):
        st.subheader("조건에 맞는 일정이 없습니다")
        diag = result.get("diagnostics") or {}
        if diag.get("reason"):
            st.error(diag["reason"])
        for inf in diag.get("infeasible_themes") or []:
            st.markdown(f"- **{inf['name']}**: {inf['reason']}")
        for w in result.get("warnings") or []:
            st.warning(w)
        if diag.get("suggestions"):
            st.markdown("**이렇게 바꿔 보세요**")
            for tip in diag["suggestions"]:
                st.markdown(f"- {tip}")
    elif result:
        plans = result["plans"]
        st.subheader(f"추천 플랜 {len(plans)}개")
        for w in result.get("warnings") or []:
            st.warning(w)
        rows = []
        for plan in plans:
            ends = ", ".join(f"{d['date_label']} {d['end']}" for d in plan["days"] if d["themes"])
            rows.append(f'<div class="es-line"><div><b>{esc(plan["label"])}</b><div class="es-sub">{esc(ends)} 종료</div></div><div>대기 {plan["total_wait_min"]:.0f}분<div class="es-sub">{plan["total_cost"]:,}원</div></div></div>')
        show_html("".join(rows))
        for pt, plan in zip(st.tabs([plan["label"] for plan in plans]), plans):
            with pt:
                render_plan(plan, ss.get("result_dataset") or dataset)

    with st.expander("사용법과 데이터 출처"):
        st.markdown(
            """
- **패기**는 테마를 일찍 끝내고 다음 테마와 조금 겹치게 잡는 시간입니다.
- **빡센 테마**는 제한시간을 거의 다 쓰는 테마입니다. 기본으로 패기를 적용하지 않습니다.
- 일정은 AI가 추측하지 않고 스케줄링 알고리즘으로 계산합니다.
- 테마 정보는 2026-12-30에 공식 예약 페이지에서 확인한 평일 기준입니다. 예약 전에 공식 페이지에서 한 번 더 확인하세요.
- 다른 방탈출 서비스의 데이터를 자동 수집하지 않습니다. 직접 확인한 정보와 이용자 제보로 만듭니다.
"""
        )

# ===========================================================================
# TAB 2 · 제보·데이터 현황
# ===========================================================================
with tab2:
    st.subheader("데이터 현황")
    official = [t for t in store_obj.dataset().get("themes", []) if t.get("status", "approved") == "approved"]
    try:
        submissions_all = store_obj.list_submissions()
    except Exception as exc:  # noqa: BLE001
        submissions_all = []
        print(f"[app] 제보 목록 조회 실패: {type(exc).__name__}: {exc}")
        st.error("제보 목록을 불러오지 못했습니다. 잠시 뒤 다시 열어 주세요.")
    pending_count = sum(1 for sub in submissions_all if sub.get("status") == "pending")
    show_html(
        stats_html(
            [
                ("승인 테마", f"{len(official)}개"),
                ("매장", f"{len({t.get('store_id') for t in official})}곳"),
                ("검토 대기", f"{pending_count}건"),
                ("저장소", "Supabase 실DB" if store_obj.mode == "supabase" else "로컬 JSON"),
            ]
        )
    )
    if getattr(store_obj, "fallback_reason", None):
        st.warning(store_obj.fallback_reason)
    elif store_obj.mode == "local":
        st.info("지금은 임시 저장 상태입니다. 서버가 재시작되면 제보가 사라질 수 있습니다.")

    st.markdown("#### 승인된 테마")
    st.dataframe(
        [
            {
                "테마": t.get("name"),
                "매장": t.get("store_name") or (stores_by_id.get(t.get("store_id")) or {}).get("name"),
                "소요": f"{t.get('duration_min')}분",
                "가격": price_text(t),
                "예약 오픈": f"{(t.get('open_rule') or {}).get('days_before', 14)}일 전 {(t.get('open_rule') or {}).get('time', '00:00')}",
                "타임표": ", ".join(t.get("time_slots") or []),
            }
            for t in official
        ],
        hide_index=True,
        width="stretch",
    )

    st.markdown("#### 제보 내역")
    if not submissions_all:
        st.caption("아직 제보가 없습니다. 일정 짜기 화면에서 테마를 직접 등록할 수 있습니다.")
    status_label = {"pending": "검토 대기", "approved": "승인", "rejected": "반려"}
    rows = []
    for sub in submissions_all[:50]:
        payload = sub.get("payload") or {}
        note = f' · {esc(sub["review_note"])}' if sub.get("review_note") else ""
        rows.append(
            f'<div class="es-line"><div>{esc(payload.get("name") or "(제목 미입력)")}<div class="es-sub">{esc(payload.get("store_name") or "-")} · {esc(str(sub.get("created_at") or "")[:10])}{note}</div></div>'
            f'<span class="es-sub">{esc(status_label.get(sub.get("status"), sub.get("status")))}</span></div>'
        )
    if rows:
        show_html("".join(rows))

# ===========================================================================
# TAB 3 · 운영진 승인
# ===========================================================================
with tab3:
    st.subheader("운영진 승인")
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
                    f"타임표: `{', '.join(payload.get('time_slots') or []) or '-'}` · 빡센 테마: {'예' if payload.get('tight') else '아니오'}"
                )
                if sub.get("source_url"):
                    st.caption(f"{sub['source_url']}")
                if sub.get("submitter_note"):
                    st.caption(f"제보 메모: {sub['submitter_note']}")
                with st.expander("원본 payload(JSON) 보기"):
                    st.json(payload)
                rv_note = st.text_input("검토 메모(선택)", key=f"rev_note_{sub_id}", placeholder="예: 공식 페이지 확인 완료")
                b1, b2 = st.columns(2)
                incomplete = payload.get("name") in (None, "", "(제목 미입력)") or not payload.get("time_slots")
                if incomplete:
                    st.caption("테마명 또는 타임표가 없어 승인할 수 없습니다. 정보를 채워 다시 등록한 뒤 이 건은 반려해 주세요.")
                if b1.button("승인", key=f"approve_{sub_id}", type="primary", disabled=incomplete):
                    try:
                        store_obj.review_submission(sub_id, "approved", rv_note or None)
                        ss.result = None
                        ss.flash = f"'{payload.get('name')}'을(를) 정식 DB에 반영했습니다."
                        st.rerun()
                    except Exception as exc:  # noqa: BLE001
                        st.error(f"승인 처리 오류: {exc}")
                if b2.button("반려", key=f"reject_{sub_id}"):
                    try:
                        store_obj.review_submission(sub_id, "rejected", rv_note or None)
                        st.rerun()
                    except Exception as exc:  # noqa: BLE001
                        st.error(f"반려 처리 오류: {exc}")

        st.markdown("#### 처리한 제보")
        try:
            done = [s for s in store_obj.list_submissions() if s.get("status") != "pending"]
        except Exception:  # noqa: BLE001
            done = []
        if not done:
            st.caption("아직 처리된 제보가 없습니다.")
        for sub in done[:30]:
            payload = sub.get("payload") or {}
            badge = "승인" if sub.get("status") == "approved" else "반려"
            st.markdown(f"- {badge} · **{payload.get('name') or '(제목 미입력)'}** ({payload.get('store_name') or '-'}) · {sub.get('reviewed_at') or '-'}" + (f" · 메모: {sub.get('review_note')}" if sub.get("review_note") else ""))

        # 방문자가 API 할당량을 소모하지 못하도록 운영진에게만 노출
        kakao_key = str(secrets.get("KAKAO_REST_API_KEY") or "").strip()
        if kakao_key and st.button("카카오 API로 매장 주소 조회 테스트", key="kakao_test"):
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
