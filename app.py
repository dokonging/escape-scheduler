"""app.py — 방탈출 연방 스케줄러 화면 (Streamlit).

흐름: 1) 날짜·시간·스타일 → 2) 지역 → 매장 → 테마 (버튼 또는 자연어) → 3) 조건 → 플랜
시간표는 timetable.py 가 매장 공식 예약 페이지에서 읽고, 말로 쓴 요청은 ai/ 가 조건으로 바꾸며, 일정 계산은 engine.py 가 한다.
"""

from __future__ import annotations

import hashlib
import hmac
import html
import importlib
import os
import re
import sys
from datetime import date, datetime, time, timedelta

import streamlit as st

# 앱이 켜진 채로 GitHub 코드가 바뀌면 app.py 만 새로 읽히고 아래 모듈은 옛 코드로 남을 수 있다.
# 그래서 파일이 바뀐 모듈은 다시 읽는다. (다른 모듈이 가져다 쓰는 것부터 순서대로)
LOCAL_MODULES = ("engine", "storage", "api_clients", "timetable", "ai.client", "llm", "ai.parse_request", "ai.agent")


def refresh_modules() -> tuple[int, ...]:
    """바뀐 모듈을 다시 읽고, 현재 코드의 버전(파일 수정 시각)을 돌려준다."""
    versions = [os.stat(__file__).st_mtime_ns]
    for name in LOCAL_MODULES:
        module = sys.modules.get(name) or importlib.import_module(name)
        changed = os.stat(module.__file__).st_mtime_ns
        if getattr(module, "_loaded_mtime", changed) != changed:
            module = importlib.reload(module)
        module._loaded_mtime = changed
        versions.append(changed)
    return tuple(versions)


CODE_VERSION = refresh_modules()

import api_clients  # noqa: E402
import engine  # noqa: E402
import llm  # noqa: E402
import storage as storage_mod  # noqa: E402
import timetable  # noqa: E402
from ai import agent as ai_agent  # noqa: E402
from ai import client as ai_client  # noqa: E402
from ai import parse_request as ai_request  # noqa: E402

st.set_page_config(page_title="연방 스케줄러 · escape-scheduler", page_icon="🔐", layout="centered")

WEEKDAY_KO = ["월", "화", "수", "목", "금", "토", "일"]
MODE_LABELS = {"transit": "🚌 대중교통", "walk": "🚶 도보", "taxi": "🚕 택시"}
STYLE_LABELS = {"tight": "🔥 빡센 일정이 좋아요", "relaxed": "🌿 여유로운 일정이 좋아요"}
TRIP_KINDS = ["당일치기", "1박 2일", "2박 3일", "더 길게"]
NBSP = "\u00a0"  # 이모지와 글자가 다른 줄로 갈라지지 않게 한다
MAX_LOOKUPS, MAX_ASKS, MAX_AI_PER_DAY = 10, 30, 300
OPT_DEFAULTS = {"opt_players": 2, "opt_mode": "transit", "opt_slack": 0, "opt_same_store": True, "opt_max_plans": 3}
# AI 가 쓰는 조건 이름(엔진과 같음) → 화면 위젯
OPT_WIDGETS = {"players": "opt_players", "mode": "opt_mode", "slack_min": "opt_slack", "prefer_same_store": "opt_same_store", "max_plans": "opt_max_plans"}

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
.es-slots {font-size: .875rem; margin-top: .15rem;}
.es-slots b {font-weight: 600; margin-right: .35rem;}
.es-list {margin: .3rem 0 .9rem;}
.es-list > div {padding: .2rem 0;}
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


def timeline_html(day: dict) -> str:
    """하루 일정을 세로 타임라인으로 그린다(휴대폰에서도 가로 스크롤 없음)."""
    out = [f'<div class="es-day"><b>📅 {esc(day["date_label"])}</b><span class="es-sub">{esc(day["start"])} ~ {esc(day["end"])}, 테마 {day["theme_count"]}개</span></div><div class="es-tl">']
    for b in day["blocks"]:
        if b["kind"] == "theme":
            notes = [b["store_name"]]
            if b["overlap_before_min"] and b["overlap_before_min"] > 0:
                notes.append(f"앞 테마와 {b['overlap_before_min']:.0f}분 겹침")
            elif b["wait_before_min"] and b["wait_before_min"] > 0:
                notes.append(f"대기\u00a0{b['wait_before_min']:.0f}분")
            tag = '<span class="es-tag">🔥 빡센 테마</span>' if b["tight"] else ""
            out.append(
                f'<div class="t">{esc(b["start_label"])}<small>{esc(b["end_label"])}</small></div>'
                f'<div class="c theme"><div><span class="es-name">{esc(b["name"])}</span>{tag}'
                f'<div class="es-sub">{esc(" · ".join(notes))}</div></div></div>'
            )
        elif b["kind"] == "travel":
            way = MODE_LABELS.get(b.get("mode"), "이동")
            est = " (추정)" if b.get("estimated") else ""
            out.append(f'<div class="t move">{esc(b["start"])}</div><div class="c move">{esc(b["to_store_name"])}까지 {way} {b["minutes"]:.0f}분{est}</div>')
    return "".join(out) + "</div>"


def open_timeline_html(items: list[dict], live: tuple = ()) -> str:
    groups: dict[str, list[dict]] = {}
    for item in items:
        groups.setdefault("" if item["theme_id"] in live else item["open_dt"], []).append(item)
    out = []
    for key, group in sorted(groups.items()):
        head = group[0]
        days = head.get("days_until_open")
        status = "🟢 예약 중" if not key else "이미 열림" if head.get("is_open_passed") else {0: "오늘", 1: "내일"}.get(days, f"{days}일 뒤")
        rows = []
        for it in group:
            link = booking_link(it.get("booking_url"), "예약")
            rows.append(f'<div>{esc(it["theme_name"])} <span class="es-sub">{esc(engine.date_label_ko(it["visit_date"]))} {esc(it["visit_start"])} 방문</span> {link}</div>')
        out.append(f'<div class="es-open"><div><span>{esc(head["open_label"] if key else "지금 예약 가능")}</span><span class="es-sub">{esc(status)}</span></div>{"".join(rows)}</div>')
    return "".join(out)


def render_plan(plan: dict, ds: dict) -> None:
    """플랜 1개: 요약 → 날짜별 타임라인 → 예약 오픈 일정 → 비용·점수(접힘)."""
    players = plan.get("players", 2)
    unknown = sum(1 for c in plan["cost_breakdown"] if not c["total"])
    stats = [(f"💰 {players}인 비용", f"{plan['total_cost']:,}원" + (" + α" if unknown else "")), ("⏳ 총 대기", f"{plan['total_wait_min']:.0f}분")]
    if plan["total_overlap_min"]:
        stats.append(("⚡ 패기 겹침", f"{plan['total_overlap_min']:.0f}분"))
    show_html(stats_html(stats))

    violations = plan.get("_violations")
    if violations is None:
        violations = engine.validate_plan(plan, ds)
    if violations:
        st.error("이 플랜은 조건에 맞지 않는 부분이 있습니다: " + " / ".join(violations))
    else:
        show_html('<div class="es-ok">✅ 타임표, 이동시간, 시간 제한을 모두 지킨 일정입니다.</div>')
    for w in plan.get("warnings") or []:
        st.warning(w)

    show_html("".join(timeline_html(d) for d in plan["days"] if d["themes"]))

    st.markdown("#### ⏰ 예약 오픈 일정")
    known = [it for it in plan.get("open_timeline", []) if not it.get("rule_unknown") or it["theme_id"] in plan.get("_live", ())]
    show_html(open_timeline_html(known, plan.get("_live", ())))
    others = [it for it in plan.get("open_timeline", []) if it not in known]
    if others:
        rows = "".join(f'<div>{esc(it["theme_name"])} <span class="es-sub">{esc(engine.date_label_ko(it["visit_date"]))} {esc(it["visit_start"])} 방문</span> {booking_link(it.get("booking_url"), "예약 페이지")}</div>' for it in others)
        show_html(f'<div class="es-open"><div>🔎 오픈 시각은 매장에서 확인하세요</div>{rows}</div>')

    with st.expander("💰 비용 내역"):
        rows = []
        for c in plan["cost_breakdown"]:
            note = f'<div class="es-sub">{esc(c["note"])}</div>' if c.get("note") else ""
            price = f"{c['total']:,}원" if c["total"] else "가격 미확인"
            rows.append(f'<div class="es-line"><div>{esc(c["name"])}{note}</div><b>{price}</b></div>')
        show_html("".join(rows))
        st.caption("정가와 선결제가 기준입니다. 조조, 심야, 연방 할인은 빠져 있을 수 있습니다.")
    with st.expander("📊 점수 근거"):
        sb = plan.get("score_breakdown", {})
        items = [
            ("같은 매장 연방", "다음 타임을 바로 이어 할수록 높음", sb.get("same_store_bonus", 0)),
            ("빡센 테마 앞뒤 여유", "뒤 최대 30분, 앞 최대 20분", sb.get("tight_rest_bonus", 0)),
            ("대기", "1분당 -0.2", sb.get("wait_penalty", 0)),
            ("패기 겹침", "1분당 -1.5", sb.get("overlap_penalty", 0)),
            ("일찍 마감", "종료 제한보다 일찍 끝날수록, 최대 90분", sb.get("finish_early_bonus", 0)),
            ("합계", "높을수록 좋은 플랜", plan["score"]),
        ]
        show_html("".join(f'<div class="es-line"><div>{esc(n)}<div class="es-sub">{esc(d)}</div></div><b>{v:.1f}</b></div>' for n, d, v in items))


def init_state() -> None:
    ss = st.session_state
    ss.setdefault("trip", None)        # {"days": [{"date","start","end"}], "style"} · 1단계 완료 전에는 None
    ss.setdefault("editing", True)
    ss.setdefault("cart", {})          # theme_id -> {"store_id", "name", "day": 일차 또는 None}
    ss.setdefault("temp_themes", {})   # 이번 세션에서 등록한 테마
    ss.setdefault("temp_stores", {})
    ss.setdefault("open_store", None)
    ss.setdefault("counts", {"ask": 0, "lookup": 0})
    ss.setdefault("result", None)
    ss.setdefault("admin_ok", False)
    ss.setdefault("chat", [])          # 일정 고치기 대화 [{"role", "text"}]
    ss.setdefault("draft_from", "top") # 변경안이 나온 곳: 맨 위 입력창(top) 또는 대화(chat)
    ss.setdefault("draft", None)       # AI 가 만든 변경안. 확인 버튼을 누르기 전에는 아무것도 바꾸지 않는다
    if ss.setdefault("code_version", CODE_VERSION) != CODE_VERSION:   # 업데이트 전에 만든 확인 카드는 버린다
        ss.code_version = CODE_VERSION
        if ss.draft:
            ss.draft = None
            ss.flash = "앱이 업데이트되었습니다. 요청을 한 번 더 보내 주세요."
    for key, value in OPT_DEFAULTS.items():
        ss.setdefault(key, value)
        ss[key] = ss[key]              # 조건 화면이 잠시 안 보여도 고른 값이 지워지지 않게 한다


def today_kst() -> date:
    return datetime.now(engine.KST).date()


def current_dataset(store_obj: storage_mod.BaseStorage) -> dict:
    """승인된 정식 DB + 세션 1회성 임시 테마 + 매장 스냅샷을 합친 데이터셋."""
    ds = store_obj.dataset()
    themes_by_id = {t["id"]: t for t in ds.get("themes", [])}
    for tid, t in st.session_state.temp_themes.items():
        themes_by_id.setdefault(tid, t)
    # 이번 세션에서 등록한 매장과, 제보 승인으로 생긴 매장 스냅샷 반영
    stores = list(ds.get("stores") or [])
    stores += [v for k, v in st.session_state.temp_stores.items() if k not in {s.get("id") for s in stores}]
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
                    "sync": snap.get("sync"),
                }
            )
            known.add(sid)
    ds["themes"] = list(themes_by_id.values())
    ds["stores"] = stores
    return ds


def store_lookup(ds: dict) -> dict:
    return {s["id"]: s for s in ds.get("stores", []) if s.get("id")}


def price_text(theme: dict) -> str:
    if not theme.get("price_table") and not theme.get("price_per_person") and theme.get("prepay_price_per_person") is None:
        return "가격 미확인"
    if theme.get("price_table"):
        try:
            t2 = engine.theme_cost(theme, 2)[0]
            return f"2인 {t2:,}원"
        except Exception:  # noqa: BLE001
            pass
    if theme.get("prepay_price_per_person") is not None:
        return f"1인 {int(theme.get('price_per_person') or 0):,}원 · 선결제 {int(theme['prepay_price_per_person']):,}원"
    return f"1인 {int(theme.get('price_per_person') or 0):,}원"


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
# 1단계: 날짜 · 시간 · 스타일
# ---------------------------------------------------------------------------
def day_window(day: dict) -> tuple[str, str | None]:
    """(시작 HH:MM, 종료 HH:MM 또는 None). 종료가 시작보다 이르면 다음 날 새벽."""
    start = day["start"] or "08:00"
    end = day["end"]
    if end and engine.parse_clock(end) <= engine.parse_clock(start):
        end = f"{int(end[:2]) + 24:02d}{end[2:]}"
    return start, end


def window_text(day: dict) -> str:
    if not day["start"] and not day["end"]:
        return "하루 종일"
    start, end = day_window(day)
    late = bool(end) and int(end[:2]) >= 24
    shown = f"{int(end[:2]) % 24:02d}{end[2:]}" if end else ""
    return f"{day['start'] + '부터' if day['start'] else ''} {('다음 날 ' if late else '') + shown + '까지' if end else ''}".strip()


def step_trip() -> None:
    st.subheader("🗓️ 언제 가세요?")
    saved = (ss.trip or {}).get("days") or []
    n_saved = len(saved)
    kind = st.radio("일정", TRIP_KINDS, index=min(max(n_saved, 1), 4) - 1, horizontal=True, key="trip_kind", label_visibility="collapsed")
    n_days = TRIP_KINDS.index(kind) + 1
    if kind == "더 길게":
        n_days = st.number_input("몇 박인가요?", min_value=3, max_value=6, value=min(max(n_saved - 1, 3), 6), key="trip_nights") + 1
    today = today_kst()
    default = date.fromisoformat(saved[0]["date"]) if saved else today + timedelta(days=14)
    start_day = st.date_input("첫날", value=max(default, today), min_value=today, key="trip_start", format="YYYY-MM-DD")

    st.markdown("**⏰ 몇 시부터 몇 시 사이에 방탈출을 할까요?**")
    st.caption("식사나 카페에 갈 시간은 빼고 적어 주세요. 이 시간 안에서만 일정을 잡습니다.")
    days = []
    for i in range(n_days):
        d = start_day + timedelta(days=i)
        old = saved[i] if i < n_saved else {"start": None, "end": None}
        with st.container(border=True):
            free = st.checkbox(f"**{i + 1}일차 {engine.date_label_ko(d.isoformat())}** 하루 종일 괜찮아요", value=not (old["start"] or old["end"]), key=f"free_{i}")
            start = end = None
            if not free:
                with st.container(horizontal=True, key=f"daytime_{i}"):
                    to_time = lambda v: time(int(v[:2]) % 24, int(v[3:5])) if v else None  # noqa: E731
                    start = st.time_input("시작", value=to_time(old["start"]), key=f"start_{i}", step=600)
                    end = st.time_input("끝", value=to_time(old["end"]), key=f"end_{i}", step=600)
                st.caption("비워 두면 테마 시간에 맞춥니다. 끝이 시작보다 이르면 다음 날 새벽으로 봅니다.")
            days.append({"date": d.isoformat(), "start": start.strftime("%H:%M") if start else None, "end": end.strftime("%H:%M") if end else None})

    st.markdown("**🎚️ 어떤 일정이 좋으세요?**")
    style = st.radio(
        "스타일",
        list(STYLE_LABELS),
        index=list(STYLE_LABELS).index((ss.trip or {}).get("style") or "tight"),
        format_func=STYLE_LABELS.get,
        captions=["쉬는 시간을 줄이고 테마를 이어서 합니다.", "테마 사이에 25분 이상 쉬고, 하루에 몰리지 않게 나눕니다."],
        key="trip_style",
        label_visibility="collapsed",
    )
    if st.button("다음: 테마 고르기 ➡️", type="primary", width="stretch", key="trip_next"):
        ss.trip = {"days": days, "style": style}
        ss.editing = False
        ss.draft = None
        ss.result = None
        for item in ss.cart.values():
            if item["day"] and item["day"] > len(days):
                item["day"] = None
        st.rerun()


def trip_summary() -> None:
    days = ss.trip["days"]
    lines = "".join(f'<div class="es-sub">📅 {esc(engine.date_label_ko(d["date"]))} {esc(window_text(d))}</div>' for d in days)
    title = "당일치기" if len(days) == 1 else f"{len(days) - 1}박 {len(days)}일"
    with st.container(horizontal=True, vertical_alignment="center", key="row_trip"):
        show_html(f'<span class="es-name">🗓️ {title}</span> <span class="es-sub">{esc(STYLE_LABELS[ss.trip["style"]].replace("이 좋아요", ""))}</span>{lines}')
        if st.button("✏️ 수정", key="trip_edit", width=84):
            ss.editing = True
            st.rerun()


# ---------------------------------------------------------------------------
# 2단계: 지역 → 매장 → 테마
# ---------------------------------------------------------------------------
def trip_dates() -> list[date]:
    return [date.fromisoformat(d["date"]) for d in ss.trip["days"]]


def saved_themes(store_id: str) -> list[dict]:
    return [t for t in approved_themes if t.get("store_id") == store_id]


def load_many(store_ids: list[str]) -> dict[str, tuple[list[dict], list[str]]]:
    jobs = [(stores_by_id[sid], saved_themes(sid)) for sid in store_ids if sid in stores_by_id]
    return timetable.load_stores(jobs, trip_dates(), today_kst())


def slots_html(theme: dict) -> str:
    rows = []
    for d in ss.trip["days"]:
        src = (theme.get("slot_source") or {}).get(d["date"], {"kind": "saved"})
        slots = (theme.get("time_slots_by_date") or {}).get(d["date"], theme.get("time_slots") or [])
        note = {
            "live": "🟢 예약 가능",
            "reference": f"🕒 {engine.date_label_ko(src['source_date'])} 기준" if src.get("source_date") else "",
            "saved": "📋 저장된 시간표",
            "closed": "운영 안 함",
        }[src["kind"]]
        body = ", ".join(slots) if slots else ("마감" if src["kind"] == "live" else "-")
        rows.append(f'<div class="es-slots"><b>{esc(engine.date_label_ko(d["date"]))}</b><span class="es-sub">{esc(note)}</span><br>{esc(body)}</div>')
    return "".join(rows)


def store_card(store: dict) -> None:
    sid = store["id"]
    picked = sum(1 for c in ss.cart.values() if c["store_id"] == sid)
    is_open = ss.open_store == sid
    label = f"{'🔽' if is_open else '🏠'} {store['name']}" + (f"  ·  {picked}개 담음" if picked else "")
    if st.button(label, key=f"store_{sid}", width="stretch"):
        ss.open_store = None if is_open else sid
        st.rerun()
    if not is_open:
        return
    show_html(f'<div class="es-sub">📍 {esc(store.get("address") or "주소 미확인")} {booking_link(store.get("booking_url"))}</div>')
    with st.spinner("🔄 매장 시간표를 불러오는 중입니다"):
        themes, errors = load_many([sid]).get(sid, ([], []))
    if errors:
        st.warning(errors[0] + (" 저장된 시간표로 보여 드립니다." if themes else ""))
    if not themes:
        st.info("불러온 테마가 없습니다. 예약 페이지에서 직접 확인해 주세요.")
    for t in themes:
        tid = t["id"]
        with st.container(horizontal=True, vertical_alignment="center", key=f"row_{tid}"):
            tag = '<span class="es-tag">🔥 빡센 테마</span>' if t.get("tight") else ""
            if tid in ss.cart:
                tag += '<span class="es-in">✅ 담음</span>'
            facts = [f"⏱️ {t.get('duration_min')}분", f"👥 {t.get('min_players') or '?'}~{t.get('max_players') or '?'}인", f"💰 {price_text(t)}"]
            if t.get("genre"):
                facts.append(f"🎭 {t['genre']}")
            if t.get("fear_level") is not None:
                facts.append(f"👻 공포 {t['fear_level']:g}" if t["fear_level"] else "🙂 공포 없음")
            show_html(f'<span class="es-name">{esc(t.get("name"))}</span>{tag}<div class="es-sub">{esc(" · ".join(f.replace(" ", NBSP) for f in facts))}</div>{slots_html(t)}')
            if tid in ss.cart:
                if st.button("빼기", key=f"rm_{tid}", type="tertiary", width=76):
                    del ss.cart[tid]
                    ss.result = None
                    st.rerun()
            elif st.button("➕ 담기", key=f"add_{tid}", width=92):
                ss.cart[tid] = {"store_id": sid, "name": t["name"], "day": None}
                ss.result = None
                st.rerun()


# ---------------------------------------------------------------------------
# 말로 짜는 AI 비서: 요청 → 변경안 → 사용자가 확인 → 기존 설정에 반영
# ---------------------------------------------------------------------------
@st.cache_resource(show_spinner=False)
def ai_limit() -> ai_client.DailyLimit:
    return ai_client.DailyLimit(MAX_AI_PER_DAY)


def has_ai_key() -> bool:
    return bool(str(secrets.get("GEMINI_API_KEY") or "").strip())


def ai_key() -> str:
    """하루 전체 호출 한도 안에서만 키를 내준다."""
    if not has_ai_key() or not ai_limit().take(today_kst()):
        return ""
    return str(secrets["GEMINI_API_KEY"]).strip()


def ai_context() -> dict:
    """AI 해석과 검사에 쓰는 현재 화면 상태. 테마는 이미 등록된 것만 넘기고, 여기서 매장 사이트를 조회하지 않는다."""
    catalog = {}
    for t in approved_themes:
        store = stores_by_id.get(t.get("store_id")) or {}
        catalog[t["id"]] = {"id": t["id"], "name": t.get("name"), "store": store.get("name") or "", "region": store.get("region"), "genre": t.get("genre"), "min": t.get("duration_min"), "store_id": t.get("store_id")}
    for tid, item in ss.cart.items():
        store = stores_by_id.get(item["store_id"]) or {}
        catalog.setdefault(tid, {"id": tid, "name": item["name"], "store": store.get("name") or "", "region": store.get("region"), "store_id": item["store_id"]})
    trip = [dict(d) for d in ss.trip["days"]] if ss.trip else None
    options = {name: ss[widget] for name, widget in OPT_WIDGETS.items()}
    return {"today": today_kst(), "trip": trip, "options": options, "style": (ss.trip or {}).get("style") or "tight", "cart": {k: v["name"] for k, v in ss.cart.items()}, "catalog": list(catalog.values())}


def ask_ai(text: str) -> None:
    ss.draft, ss.ask_note, ss.draft_from = None, None, "top"
    if ss.counts["ask"] >= MAX_ASKS:
        ss.ask_note = ("warning", "이번 접속에서 쓸 수 있는 요청 횟수를 넘었습니다. 아래에서 직접 골라 주세요.")
        return
    ss.counts["ask"] += 1
    key = ai_key()
    draft, problem = ai_request.parse_request(text, ai_context(), key, str(secrets.get("GEMINI_MODEL") or "") or None)
    if problem and has_ai_key():
        if not key:
            problem = "오늘 앱 전체의 AI 사용 횟수를 다 썼습니다."
        ss.ask_note = ("warning", f"🤖 {problem} 간단한 표현만 읽었으니 아래 내용을 꼭 확인해 주세요.")
    if ai_request.has_changes(draft) or draft["questions"] or draft["rejected"] or draft["unsupported"]:
        ss.draft = draft
    else:
        ss.ask_note = ("warning", "요청에서 테마나 조건을 찾지 못했습니다. 예시처럼 적거나 아래에서 직접 골라 주세요.")


def option_text(name: str, value) -> str:
    return {
        "players": lambda: f"👥 {value}명",
        "mode": lambda: MODE_LABELS[value],
        "slack_min": lambda: f"⚡ 패기 {value}분",
        "prefer_same_store": lambda: "🏠 같은 매장 이어서" if value else "🏠 매장 순서 상관없음",
        "max_plans": lambda: f"🏆 플랜 {value}개",
    }[name]()


def draft_lines(draft: dict) -> tuple[list[str], list[str]]:
    """확인 카드의 (바뀌는 조건, 그대로 두는 조건)."""
    ctx = ai_context()
    names = {t["id"]: f"{t['name']} ({t['store']})" for t in ctx["catalog"]}
    changed, kept = [], []
    dates = draft["trip_dates"] or [d["date"] for d in ctx["trip"] or []]
    if draft["trip_dates"]:
        changed.append("📅 여행 날짜 " + ", ".join(engine.date_label_ko(d) for d in dates))
    for day in ai_request.rebase_days(dates, ctx["trip"]):
        label, new = engine.date_label_ko(day["date"]), draft["days"].get(day["date"], {})
        if "earliest" in new or "latest" in new:
            start, end = ai_request.current_window(day)
            start, end = new.get("earliest", start), new.get("latest", end)
            words = [f"{ai_request.clock_text(start)}부터" if start is not None else "", f"{ai_request.clock_text(end)}까지" if end is not None else ""]
            changed.append(f"⏰ {label} " + " ".join(w for w in words if w))
        else:
            kept.append(f"⏰ {label} {window_text(day)}")
    for tid in draft["add"]:
        changed.append(f"➕ {names[tid]}")
    for tid in draft["remove"]:
        changed.append(f"➖ {names[tid]}")
    for tid, d in draft["pins"].items():
        changed.append(f"📌 {names[tid]}: {engine.date_label_ko(d)}에")
    if ctx["cart"]:
        kept.append(f"🧺 이미 담은 테마 {len(ctx['cart']) - len(draft['remove'])}개")
    for name in OPT_WIDGETS:
        if name in draft["options"]:
            changed.append(option_text(name, draft["options"][name]))
        else:
            kept.append(option_text(name, ctx["options"][name]))
    (changed if draft["style"] else kept).append(STYLE_LABELS[draft["style"] or ctx["style"]].replace("이 좋아요", ""))
    return changed, kept


def apply_draft(draft: dict) -> None:
    """사용자가 확인한 변경안을 기존 설정(화면 상태)에 반영한다."""
    info = {t["id"]: t for t in ai_context()["catalog"]}
    old_dates = [d["date"] for d in ss.trip["days"]] if ss.trip else []
    dates = draft["trip_dates"] or old_dates
    days = ai_request.rebase_days(dates, ss.trip["days"] if ss.trip else None)
    for day in days:
        new = draft["days"].get(day["date"], {})
        for name, field in (("earliest", "start"), ("latest", "end")):
            if name in new:
                day[field] = engine.format_clock(new[name])
    ss.trip = {"days": days, "style": draft["style"] or (ss.trip or {}).get("style") or "tight"}
    ss.editing = False
    for name, value in draft["options"].items():
        if name in OPT_WIDGETS:   # 화면에 없는 조건은 무시한다
            ss[OPT_WIDGETS[name]] = value
    for item in ss.cart.values():
        if item["day"]:
            old = old_dates[item["day"] - 1]
            item["day"] = dates.index(old) + 1 if old in dates else None
    for tid in draft["remove"]:
        ss.cart.pop(tid, None)
    for tid in draft["add"]:
        if tid in info:
            ss.cart[tid] = {"store_id": info[tid]["store_id"], "name": info[tid]["name"], "day": None}
    for tid, d in draft["pins"].items():
        if tid in ss.cart:
            ss.cart[tid]["day"] = dates.index(d) + 1
    if draft["add"] and not ss.get("region"):
        ss.next_region = info[draft["add"][0]].get("region")
    ss.result, ss.draft, ss.ask_note, ss.chat_note = None, None, None, None
    ss.base_plan = 0


def list_html(title: str, items: list[str]) -> str:
    return f'<b>{esc(title)}</b><div class="es-list">' + "".join(f"<div>{esc(x)}</div>" for x in items) + "</div>"


def show_draft() -> None:
    draft = ss.draft
    changed, kept = draft_lines(draft) if ai_request.has_changes(draft) else ([], [])
    with st.container(border=True, key="ai_card"):
        st.markdown("#### 🤖 이렇게 이해했어요")
        if changed:
            show_html(list_html("✏️ 바뀌는 조건", changed))
        if draft["questions"]:
            st.warning("❓ 확인이 필요해요\n" + "".join(f"\n- {plain(q)}" for q in draft["questions"]) + ("\n\n위 글에 답을 덧붙여 다시 보내 주세요." if ss.draft_from == "top" else "\n\n아래 칸에 답을 적어 주세요."))
        if draft["rejected"]:
            st.warning("⚠️ 반영하지 않은 내용\n" + "".join(f"\n- {plain(x)}" for x in draft["rejected"]))
        if draft["unsupported"]:
            st.info("🚫 이 앱이 하지 않는 일\n" + "".join(f"\n- {plain(x)}" for x in draft["unsupported"]))
        if kept:
            with st.expander("📎 그대로 두는 조건"):
                show_html(list_html("말씀하지 않은 조건은 지금 설정을 유지합니다", kept))
        clear = not draft["questions"] and not draft["rejected"]
        ready = bool(changed) and bool(ss.trip or draft["trip_dates"])
        if ready:
            left = [t for t in ss.cart if t not in draft["remove"]] + draft["add"]
            calculate = clear and bool(left)
            label = "✅ 맞아요, 일정 계산하기" if calculate else "✅ 맞아요, 반영하기" if clear else "✅ 이해한 내용만 반영하기"
            if st.button(label, type="primary", width="stretch", key="ai_confirm"):
                apply_draft(draft)
                if calculate:
                    with st.spinner("🧩 일정을 맞추는 중입니다"):
                        run_schedule()
                        explain_result()
                    ss.flash = "조건을 반영하고 일정을 계산했습니다. 아래에서 확인하세요."
                else:
                    ss.flash = "조건을 반영했습니다." + ("" if ss.cart else " 이제 테마를 골라 주세요.")
                st.rerun()
        if st.button("✖️ 취소", width="stretch", key="ai_cancel"):
            ss.draft = None
            st.rerun()


def plain(text: str) -> str:
    """AI 와 이용자의 글이 링크나 그림 같은 마크다운으로 바뀌지 않게 한다."""
    return re.sub(r"([\\`*_{}\[\]()#+!|<>~$:])", r"\\\1", text.replace("\n", " "))


def step_ask() -> None:
    st.subheader("💬 말로 일정 짜기")
    st.caption("글로 적기 어려우면 건너뛰고 아래에서 직접 골라도 됩니다.")
    with st.form("ask_form", border=False):
        text = st.text_area(
            "요청",
            key="ask_text",
            max_chars=ai_request.MAX_INPUT,
            height=100,
            placeholder="예: 21일 오후 1시부터, 밤 10시까지 택시로 다닐래. 잉카랑 접견 하고 싶어.",
            label_visibility="collapsed",
        )
        if has_ai_key():
            st.caption("🔒 입력한 내용은 Google AI로 전송되니 개인정보를 적지 마세요. 무료 등급에서는 Google의 서비스 개선에 쓰일 수 있습니다.")
        else:
            st.caption("지금은 AI가 꺼져 있어 테마 이름, 인원, 시간처럼 간단한 표현만 읽습니다.")
        asked = st.form_submit_button("✨ 조건으로 바꾸기", type="primary", width="stretch")
    if asked and text.strip():
        with st.spinner("💭 요청을 읽는 중입니다"):
            ask_ai(text)
        st.rerun()
    if ss.get("ask_note"):
        level, message = ss.ask_note
        getattr(st, level)(message)
    if ss.draft and ss.draft_from == "top":
        show_draft()


# ---------------------------------------------------------------------------
# 대화로 일정 고치기: AI 는 도구 네 가지만 쓰고, 바뀌는 조건은 확인 카드를 거친다
# ---------------------------------------------------------------------------
def talk(text: str, history: list[dict]) -> str:
    """AI 와 한 번 주고받고 답을 돌려준다. 변경안이 있으면 확인 카드로 넘긴다."""

    def calculate() -> dict:
        if not ss.cart:
            return {"error": "담은 테마가 없습니다."}
        run_schedule()
        return ai_agent.summarize(ss.result)

    # 검증은 run_schedule() 이 플랜마다 engine.validate_plan() 으로 이미 해 두었다
    def check() -> dict:
        plans = ai_agent.summarize(ss.result).get("plans") or []
        return {"checked": [{"plan": x["plan"], "violations": x["violations"]} for x in plans]} if plans else {"error": "검사할 일정이 없습니다."}

    box = ai_agent.Toolbox(ai_context(), lambda d: draft_lines(d)[0], calculate, check)
    base = int(ss.get("base_plan") or 0)
    reply = ai_agent.respond(
        text, box, ai_agent.summarize(ss.result), history, base,
        key=str(secrets.get("GEMINI_API_KEY") or "").strip(),
        model=str(secrets.get("GEMINI_MODEL") or "") or None,
        allow=lambda: ai_limit().take(today_kst()),
    )
    if box.draft:
        ss.draft, ss.draft_from = box.draft, "chat"
    return reply


def say(role: str, text: str) -> None:
    ss.chat = [*ss.chat, {"role": role, "text": text}][-20:]


def explain_result() -> None:
    """확인 뒤 계산한 결과를 설명한다. AI 를 못 쓰면 엔진 결과로 만든 요약을 보여 준다."""
    if not has_ai_key():
        return
    try:
        say("assistant", talk(ai_agent.EXPLAIN, ss.chat))
    except ai_client.AIError:
        say("assistant", ai_agent.plain_summary(ai_agent.summarize(ss.result)))


def send_message(text: str) -> None:
    ss.draft, ss.chat_note = None, None
    if ss.counts["ask"] >= MAX_ASKS:
        ss.chat_note = "이번 접속에서 쓸 수 있는 요청 횟수를 넘었습니다. 위에서 직접 바꿔 주세요."
        return
    ss.counts["ask"] += 1
    history = list(ss.chat)
    say("user", text)
    try:
        say("assistant", talk(text, history))
    except ai_client.AIError as exc:
        ss.chat = history
        ss.chat_note = f"{exc} 테마와 조건은 위에서 직접 바꿀 수 있습니다."


def step_chat() -> None:
    if not has_ai_key():
        return
    st.markdown("#### 💬 대화로 일정 고치기")
    for m in ss.chat[-6:]:
        with st.chat_message(m["role"], avatar="🙂" if m["role"] == "user" else "🤖"):
            st.markdown(plain(m["text"]))
    if ss.draft and ss.draft_from == "chat":
        show_draft()
    plans = (ss.result or {}).get("plans") or []
    if len(plans) > 1:
        if ss.get("base_plan") not in range(len(plans)):
            ss.base_plan = 0
        st.selectbox("어느 플랜을 기준으로 고칠까요?", range(len(plans)), format_func=lambda i: plans[i]["label"], key="base_plan")
    with st.form("chat_form", border=False, clear_on_submit=True):
        text = st.text_input("메시지", key="chat_text", max_chars=ai_request.MAX_INPUT, placeholder="예: 두 번째 테마 빼고 더 여유 있게 해 줘", label_visibility="collapsed")
        st.caption("🔒 입력한 내용은 Google AI로 전송되니 개인정보를 적지 마세요.")
        sent = st.form_submit_button("💬 보내기", width="stretch")
    if sent and text.strip():
        with st.spinner("💭 생각하는 중입니다"):
            send_message(text.strip())
        st.rerun()
    if ss.get("chat_note"):
        st.warning(f"🤖 {ss.chat_note}")


def stores_in(region: str) -> list[dict]:
    items = [x for x in dataset.get("stores", []) if (x.get("region") or "기타") == region]
    return sorted(items, key=lambda x: str(x.get("name")))


def step_pick() -> None:
    st.subheader("📍 어디서 하세요?")
    if ss.get("next_region"):
        ss.region = ss.pop("next_region")
    if ss.get("region") not in regions:
        ss.region = None
    region = st.pills("지역", regions, key="region", label_visibility="collapsed")

    st.subheader("🏠 매장에서 고르기")
    if not region:
        st.info("위에서 지역을 고르면 매장이 나옵니다.")
    else:
        for store in stores_in(region):
            store_card(store)
    register_store()


# ---------------------------------------------------------------------------
# 매장 등록 (URL 또는 이름만)
# ---------------------------------------------------------------------------
def save_store_request(name: str, url: str, store: dict | None = None, themes: list[dict] | None = None) -> bool:
    payload = {"type": "store", "name": name, "store_name": name, "region": (store or {}).get("region"), "store": store, "themes": themes or []}
    try:
        store_obj.add_submission(payload, source_url=url)
        return True
    except Exception as exc:  # noqa: BLE001
        print(f"[app] 매장 제보 저장 실패: {type(exc).__name__}: {exc}")
        return False


def lookup_store(query: str) -> None:
    ss.lookup = None
    if ss.counts["lookup"] >= MAX_LOOKUPS:
        ss.lookup_note = ("warning", "이번 접속에서 등록할 수 있는 횟수를 넘었습니다.")
        return
    ss.counts["lookup"] += 1
    flat = re.sub(r"\s", "", query)
    known = [x for x in dataset.get("stores", []) if len(flat) >= 2 and flat in re.sub(r"\s", "", str(x.get("name")))]
    if known:
        ss.lookup_note = ("info", "이미 등록된 매장입니다: " + ", ".join(f"{x['name']} ({x.get('region')})" for x in known[:5]))
        return
    is_url = bool(re.match(r"^(https?://)?[^\s/]+\.[^\s/]{2,}(/\S*)?$", query))
    url = query if is_url else ""
    try:
        if not url:
            key = ai_key()
            url = (llm.find_store_url(query, key) if key else "") or ""
            if not url:
                save_store_request(query, "")
                ss.lookup_note = ("warning", "이름만으로 공식 홈페이지를 찾지 못해 운영진에게 전달했습니다. 홈페이지 주소를 넣으면 바로 쓸 수 있습니다.")
                return
        found = timetable.inspect_url(url)
        if found["kind"] == "text":
            key = ai_key()
            found["themes"] = llm.extract_themes(found["text"], key) if key and len(found["text"]) > 100 else []
            found["branches"] = []
            if not found["themes"]:
                save_store_request(found["name"] if is_url else query, found["url"])
                ss.lookup_note = ("warning", "이 홈페이지에서는 시간표를 자동으로 읽지 못했습니다. 운영진에게 전달했습니다.")
                return
        if not is_url:
            found["name"] = query
        ss.lookup = found
        ss.lookup_note = None
    except (timetable.TimetableError, llm.LLMError) as exc:
        saved = save_store_request(query, url if is_url else "")
        ss.lookup_note = ("warning", str(exc) + (" 운영진에게 전달했습니다." if saved else ""))


def add_store(found: dict, branch: dict | None, region: str) -> None:
    name = found["name"] + (f" {branch['name']}" if branch else "")
    is_eve = found["kind"] == "eve"
    branch_id = branch["id"] if branch else (found.get("branch") or "1")
    seed = f"{found['base']}|{branch_id if is_eve else name}"
    for x in dataset.get("stores", []):
        sync = x.get("sync") or {}
        if is_eve and sync.get("base") == found["base"] and str(sync.get("branch")) == str(branch_id):
            ss.lookup, ss.lookup_note = None, ("info", f"이미 등록된 매장입니다: {x['name']}")
            ss.next_region, ss.open_store = x.get("region"), x["id"]
            return
    store = {
        "id": "store_" + hashlib.sha256(seed.encode()).hexdigest()[:10],
        "name": name[:60],
        "region": region,
        "district": None,
        "address": None,
        "lat": None,
        "lng": None,
        "booking_url": f"{found['base']}/reservation?branch={branch_id}" if is_eve else found["url"],
        "sync": {"kind": "eve", "base": found["base"], "branch": branch_id} if is_eve else None,
    }
    if is_eve:
        themes, errors = timetable.load_store(store, [], trip_dates(), today_kst())
        if not themes:
            ss.lookup_note = ("warning", errors[0] if errors else "시간표를 찾지 못했습니다.")
            return
    else:
        day = {"kind": "reference", "source_date": today_kst().isoformat(), "themes": found["themes"]}
        themes = timetable.merge_themes(store, [], {today_kst().isoformat(): day})
        for t in themes:
            t.pop("time_slots_by_date"), t.pop("slot_source")
        if not themes:
            ss.lookup_note = ("warning", "테마 소요 시간을 찾지 못해 등록하지 못했습니다.")
            return
    keep = [{k: v for k, v in t.items() if k not in ("time_slots_by_date", "slot_source")} for t in themes]
    ss.temp_stores[store["id"]] = store
    ss.temp_themes.update({t["id"]: t for t in keep})
    saved = save_store_request(store["name"], store["booking_url"], store, keep)
    ss.lookup = None
    ss.lookup_note = ("success", f"🎉 {store['name']}의 테마 {len(keep)}개를 불러왔습니다. " + ("운영진이 승인하면 모두에게 보입니다." if saved else "지금 일정에만 쓸 수 있습니다."))
    ss.next_region, ss.open_store = region, store["id"]


def register_store() -> None:
    with st.expander("🙋 찾는 매장이 없나요?", expanded=bool(ss.get("lookup") or ss.get("lookup_note"))):
        with st.form("store_form", border=False):
            query = st.text_input("매장 홈페이지 주소 또는 매장 이름", key="store_query", max_chars=300, placeholder="예: https://www.매장주소.com/reservation")
            go = st.form_submit_button("🔎 찾아서 추가")
        st.caption("매장 공식 홈페이지에서 테마와 시간표를 읽어 옵니다. 자동 조회를 막아 둔 매장은 운영진에게 전달합니다.")
        if go and query.strip():
            with st.spinner("🔎 매장 홈페이지를 확인하는 중입니다"):
                lookup_store(query.strip())
            st.rerun()
        if ss.get("lookup_note"):
            level, message = ss.lookup_note
            getattr(st, level)(message)
        found = ss.get("lookup")
        if found:
            show_html(f'<b>{esc(found["name"])}</b> <span class="es-sub">{esc(found["base"])}</span>')
            branches = found.get("branches") or []
            branch = None
            if branches:
                ids = [b["id"] for b in branches]
                branch = st.selectbox("지점", branches, index=ids.index(found["branch"]) if found.get("branch") in ids else 0, format_func=lambda b: b["name"], key="lookup_branch")
            options = list(dict.fromkeys(regions + list(timetable.REGION_HINTS) + ["기타"]))
            guess = timetable.guess_region(f"{branch['name'] if branch else ''} {found['name']}")
            region = st.selectbox("지역", options, index=options.index(guess) if guess in options else None, placeholder="지역을 골라 주세요", key=f"lookup_region_{branch['id'] if branch else ''}")
            if st.button("➕ 이 매장 추가", type="primary", key="store_add", disabled=not region):
                with st.spinner("🔄 시간표를 불러오는 중입니다"):
                    add_store(found, branch, region)
                st.rerun()


# ---------------------------------------------------------------------------
# 3단계: 조건 · 계산
# ---------------------------------------------------------------------------
def step_options() -> None:
    st.subheader(f"🧺 담은 테마 {len(ss.cart)}개")
    if not ss.cart:
        st.caption("아직 담은 테마가 없습니다.")
    n_days = len(ss.trip["days"])
    for tid, item in list(ss.cart.items()):
        with st.container(horizontal=True, vertical_alignment="center", key=f"row_cart_{tid}"):
            store = stores_by_id.get(item["store_id"]) or {}
            show_html(f'<span class="es-name">{esc(item["name"])}</span><div class="es-sub">{esc(store.get("name"))}</div>')
            if n_days > 1:
                key = f"pin_{tid}"
                ss[key] = item["day"] or 0
                item["day"] = st.selectbox("날짜", range(n_days + 1), key=key, format_func=lambda v: f"{v}일차" if v else "아무 날", label_visibility="collapsed", width=104, on_change=lambda t=tid: _set_pin(t)) or None
            if st.button("🗑️", key=f"del_{tid}", type="tertiary", help="빼기"):
                del ss.cart[tid]
                ss.result = None
                st.rerun()

    st.subheader("⚙️ 조건")
    c1, c2 = st.columns(2)
    c1.number_input("👥 인원", min_value=1, max_value=10, step=1, key="opt_players")
    c2.selectbox("이동 수단", list(MODE_LABELS), format_func=MODE_LABELS.get, key="opt_mode")
    with st.expander("🔧 세부 조건"):
        st.slider("패기 허용 (분)", 0, 20, key="opt_slack", help="테마를 일찍 깨고 나온다고 보고 다음 테마와 겹쳐도 되는 시간입니다. 빡센 테마에는 적용하지 않습니다.")
        st.checkbox("🏠 같은 매장 테마를 이어서 배치", key="opt_same_store")
        st.selectbox("보여줄 플랜 수", [1, 2, 3, 4, 5], key="opt_max_plans")
    if st.button("🔍 최적 플랜 찾기", type="primary", width="stretch", key="run_btn", disabled=not ss.cart):
        with st.spinner("🧩 일정을 맞추는 중입니다"):
            run_schedule()


def _set_pin(tid: str) -> None:
    if tid in ss.cart:
        ss.cart[tid]["day"] = ss[f"pin_{tid}"] or None
        ss.result = None


def run_schedule() -> None:
    days = ss.trip["days"]
    loaded = load_many(list(dict.fromkeys(c["store_id"] for c in ss.cart.values())))
    current = {t["id"]: t for items, _ in loaded.values() for t in items}
    missing = [c["name"] for tid, c in ss.cart.items() if tid not in current]
    selected = [{"theme_id": tid, "theme": current[tid], "pinned_date": days[c["day"] - 1]["date"] if c["day"] else None} for tid, c in ss.cart.items() if tid in current]
    if not selected:
        ss.result = {"ok": False, "diagnostics": {"reason": "담은 테마의 시간표를 불러오지 못했습니다. 잠시 뒤 다시 시도해 주세요."}}
        return
    ds = {**dataset, "themes": list(current.values())}
    resolver = api_clients.build_travel_time_fn(dataset=ds, storage=store_obj, secrets=secrets)
    base = dict(
        slack_min=ss.opt_slack, mode=ss.opt_mode, players=ss.opt_players, max_plans=ss.opt_max_plans, time_limit_s=1.5,
        prefer_same_store=ss.opt_same_store,
    )
    variants: list[tuple[dict, str]] = [({}, "")]
    if ss.trip["style"] == "relaxed":
        per_day = -(-len(selected) // len(days))
        variants = [
            ({"min_gap_min": 25, "max_themes_per_day": per_day}, ""),
            ({"min_gap_min": 25}, "하루에 고르게 나누면 맞는 일정이 없어, 25분 휴식만 지켰습니다."),
            ({"min_gap_min": 10}, "25분씩 쉬는 일정이 없어, 휴식을 10분으로 줄였습니다."),
            ({}, "여유로운 일정이 나오지 않아, 쉬는 시간 없이 맞췄습니다."),
        ]
    # 종료 시각을 비운 날은 이른 마감부터 시도해 필요 이상으로 늦어지지 않게 한다
    open_ended = any(not d["end"] for d in days)
    result: dict = {}
    for extra, note in variants:
        for limit in ("23:00", "25:00", "28:00") if open_ended else ("23:00",):
            payload = []
            for d in days:
                start, end = day_window(d)
                if not end:
                    end = limit if engine.parse_clock(limit) - engine.parse_clock(start) >= 60 else "28:00"
                payload.append({"date": d["date"], "earliest": start, "latest": end})
            result = engine.schedule(selected, payload, dataset=ds, options=engine.ScheduleOptions(**base, **extra), travel_time_fn=resolver)
            if result.get("ok"):
                break
        if result.get("ok"):
            if note:
                result.setdefault("warnings", []).append("🌿 " + note)
            break
    refs: dict[str, list[str]] = {}
    for plan in result.get("plans") or []:
        plan["_violations"] = engine.validate_plan(plan, ds, travel_time_fn=resolver)
        plan["_live"] = []
        for d in plan["days"]:
            for b in d["themes"]:
                src = (current[b["theme_id"]].get("slot_source") or {}).get(d["date"], {})
                if src.get("kind") == "live":
                    plan["_live"].append(b["theme_id"])
    for s_ in selected:
        for d, src in (s_["theme"].get("slot_source") or {}).items():
            if src["kind"] == "reference":
                refs.setdefault(f"{engine.date_label_ko(d)}은 {engine.date_label_ko(src['source_date'])} 시간표", []).append(s_["theme"]["name"])
    result["_refs"] = sorted(refs)
    if missing:
        result.setdefault("warnings", []).append("지금 예약 페이지에 없는 테마는 뺐습니다: " + ", ".join(missing))
    if any(timetable.is_holiday(date.fromisoformat(d["date"])) for d in days):
        result.setdefault("warnings", []).append("공휴일이 들어 있습니다. 매장이 다른 시간표를 쓸 수 있으니 확인하세요.")
    ss.result = result


def show_result() -> None:
    result = ss.result
    if not result:
        return
    if not result.get("ok"):
        st.subheader("😢 조건에 맞는 일정이 없습니다")
        diag = result.get("diagnostics") or {}
        if diag.get("reason"):
            st.error(diag["reason"])
        for inf in diag.get("infeasible_themes") or []:
            st.markdown(f"- **{inf['name']}**: {inf['reason']}")
        for w in result.get("warnings") or []:
            st.warning(w)
        st.markdown("**이렇게 바꿔 보세요**\n- 테마를 하나 빼거나 날짜 지정을 풀기\n- 1단계에서 시간을 넓히거나 하루 늘리기")
        step_chat()
        return
    plans = result["plans"]
    st.subheader(f"🏆 추천 플랜 {len(plans)}개")
    for w in result.get("warnings") or []:
        st.warning(w)
    if result.get("_refs"):
        st.info("🕒 아직 예약이 열리지 않은 날은 같은 요일 시간표로 계산했습니다. 예약이 열리면 다시 확인하세요. (" + ", ".join(result["_refs"]) + ")")
    rows = []
    for plan in plans:
        ends = ", ".join(f"{d['date_label']} {d['end']}" for d in plan["days"] if d["themes"])
        rows.append(f'<div class="es-line"><div><b>{esc(plan["label"])}</b><div class="es-sub">{esc(ends)} 종료</div></div><div>⏳ 대기 {plan["total_wait_min"]:.0f}분</div></div>')
    show_html("".join(rows))
    step_chat()
    for pt, plan in zip(st.tabs([plan["label"] for plan in plans]), plans):
        with pt:
            render_plan(plan, dataset)


# ---------------------------------------------------------------------------
# 화면
# ---------------------------------------------------------------------------
regions = sorted({x.get("region") or "기타" for x in dataset.get("stores", [])})
st.markdown(CSS, unsafe_allow_html=True)
st.title("🔐 연방 스케줄러")
st.markdown("날짜와 하고 싶은 방탈출을 알려 주시면, 시간표와 이동시간을 맞춰 일정을 짜 드립니다.")

tab1, tab2, tab3 = st.tabs(["🗓️ 일정 짜기", "📦 제보·데이터 현황", "🔐 운영진"])

with tab1:
    step_ask()
    if ss.editing or not ss.trip:
        step_trip()
    else:
        trip_summary()
        step_pick()
        step_options()
        show_result()
    with st.expander("ℹ️ 사용법과 데이터 출처"):
        st.markdown(
            """
- 🟢 **예약 가능**: 매장 예약 페이지에서 지금 비어 있는 시각입니다. 30분마다 새로 확인합니다.
- 🕒 **같은 요일 기준**: 아직 예약이 열리지 않은 날은 열려 있는 같은 요일의 시간표를 씁니다.
- 📋 **저장된 시간표**: 자동 조회를 허용하지 않는 매장은 사람이 확인해 둔 시간표를 씁니다.
- 일정 계산은 AI가 아니라 스케줄링 알고리즘이 합니다. AI는 말로 쓴 요청을 읽는 데만 씁니다.
- 매장 공식 예약 페이지만 이용자가 열 때 조회하고, 매장의 자동 접근 규칙(robots.txt)을 지킵니다.
"""
        )

# ===========================================================================
# TAB 2 · 제보·데이터 현황
# ===========================================================================
with tab2:
    st.subheader("📦 데이터 현황")
    all_stores = [x for x in dataset.get("stores", []) if x["id"] not in ss.temp_stores]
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
                ("🏠 매장", f"{len(all_stores)}곳"),
                ("🔄 시간표 자동", f"{sum(1 for x in all_stores if (x.get('sync') or {}).get('kind') == 'eve')}곳"),
                ("📨 검토 대기", f"{pending_count}건"),
                ("💾 저장소", "Supabase 실DB" if store_obj.mode == "supabase" else "로컬 JSON"),
            ]
        )
    )
    if getattr(store_obj, "fallback_reason", None):
        st.warning(store_obj.fallback_reason)
    elif store_obj.mode == "local":
        st.info("지금은 임시 저장 상태입니다. 서버가 재시작되면 제보가 사라질 수 있습니다.")

    st.markdown("#### 🏠 매장 목록")
    st.dataframe(
        [
            {
                "지역": x.get("region"),
                "매장": x.get("name"),
                "시간표": "🔄 예약 페이지에서 자동" if (x.get("sync") or {}).get("kind") == "eve" else "✍️ 확인된 시간표",
                "주소": x.get("address"),
            }
            for x in sorted(all_stores, key=lambda x: (str(x.get("region")), str(x.get("name"))))
        ],
        hide_index=True,
        width="stretch",
    )
    st.caption(f"가격까지 확인된 테마는 {len(official)}개입니다. 나머지 테마는 매장 예약 페이지에서 그때그때 불러옵니다.")

    st.markdown("#### 📨 제보 내역")
    if not submissions_all:
        st.caption("아직 제보가 없습니다. 일정 짜기 화면에서 매장을 등록할 수 있습니다.")
    status_label = {"pending": "⏳ 검토 대기", "approved": "✅ 승인", "rejected": "❌ 반려"}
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
                items = storage_mod.submission_themes(sub)
                kind = "🏠 매장" if payload.get("type") == "store" else "🎫 테마"
                st.markdown(f"**{payload.get('name') or '(제목 미입력)'}** · {kind} · 테마 {len(items)}개")
                st.caption(f"접수 {str(sub.get('created_at') or '-')[:16]} · 지역 {payload.get('region') or '-'}")
                for t in items[:30]:
                    st.markdown(f"- {t.get('name')} · {t.get('duration_min', '-')}분 · `{', '.join(t.get('time_slots') or []) or '시간표 없음'}`")
                if sub.get("source_url"):
                    st.caption(f"{sub['source_url']}")
                if sub.get("submitter_note"):
                    st.caption(f"제보 메모: {sub['submitter_note']}")
                with st.expander("원본 payload(JSON) 보기"):
                    st.json(payload)
                rv_note = st.text_input("검토 메모(선택)", key=f"rev_note_{sub_id}", placeholder="예: 공식 페이지 확인 완료")
                b1, b2 = st.columns(2)
                incomplete = not items or any(not t.get("name") or t.get("name") == "(제목 미입력)" or not t.get("duration_min") or not (t.get("time_slots") or t.get("time_slots_by_date")) for t in items)
                if incomplete:
                    st.caption("읽어 온 테마나 시간표가 없어 승인할 수 없습니다. 매장을 직접 확인한 뒤 반려해 주세요.")
                if b1.button("✅ 승인", key=f"approve_{sub_id}", type="primary", disabled=incomplete):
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
