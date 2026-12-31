"""app.py — 방탈출 연방 스케줄러 화면 (Streamlit).

화면(ss.view, 주소의 ?view= 와 같다. 그래서 휴대폰과 브라우저의 뒤로가기로 이전 화면에 돌아온다)
- chat : 기본 화면. 대화 → 조건 카드(눌러서 바꾸기) → 확인 → 플랜
- trip / pick : 버튼으로 직접 고르는 화면(날짜 / 지역 → 세부 지역 → 매장 → 테마)
- admin : 관리자 전용(제보 승인, 세부 지역, 데이터 현황)
시간표는 timetable.py 가 매장 공식 예약 페이지에서 읽고, 말로 쓴 요청은 ai/ 가 조건으로 바꾸며, 일정 계산은 engine.py 가 한다.
"""

from __future__ import annotations

import hashlib
import hmac
import html
import importlib
import json
import os
import re
import sys
import time as clock
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime, time, timedelta

import streamlit as st

# 앱이 켜진 채로 GitHub 코드가 바뀌면 app.py 만 새로 읽히고 아래 모듈은 옛 코드로 남을 수 있다.
# 그래서 파일이 바뀐 모듈은 다시 읽는다. (다른 모듈이 가져다 쓰는 것부터 순서대로)
LOCAL_MODULES = ("engine", "regions", "storage", "api_clients", "sinbi", "timetable", "sites", "pace", "travel", "ai.client", "llm", "ai.parse_request", "ai.agent", "ai.read_photo", "ai.read_site", "ai.find_open", "ai.evaluate")


def process_started() -> float:
    """이 서버가 켜진 시각(초). 알 수 없으면 무한대(=바뀐 파일이 없다고 본다)."""
    try:
        with open("/proc/self/stat", encoding="utf-8") as f:
            ticks = float(f.read().rsplit(")", 1)[1].split()[19])
        with open("/proc/stat", encoding="utf-8") as f:
            boot = next(float(line.split()[1]) for line in f if line.startswith("btime"))
        return boot + ticks / os.sysconf("SC_CLK_TCK")
    except (OSError, ValueError, IndexError, StopIteration, AttributeError):
        return float("inf")


def refresh_modules() -> tuple[int, ...]:
    """바뀐 모듈을 다시 읽고, 현재 코드의 버전(파일 수정 시각)을 돌려준다."""
    versions = [os.stat(__file__).st_mtime_ns]
    started = process_started()
    for name in LOCAL_MODULES:
        module = sys.modules.get(name)
        if module is None:
            module = importlib.import_module(name)
            module._loaded_version = os.stat(module.__file__).st_mtime_ns
        changed = os.stat(module.__file__).st_mtime_ns
        loaded = getattr(module, "_loaded_version", None)
        # 표시가 없는 모듈은 이 기능이 생기기 전에 읽힌 것일 수 있다. 서버가 켜진 뒤에 바뀐 파일이면 다시 읽는다
        if loaded != changed and (loaded is not None or changed / 1e9 > started):
            module = importlib.reload(module)
        module._loaded_version = changed
        versions.append(changed)
    return tuple(versions)


CODE_VERSION = refresh_modules()

import api_clients  # noqa: E402
import engine  # noqa: E402
import llm  # noqa: E402
import pace  # noqa: E402
import regions as region_tools  # noqa: E402
import storage as storage_mod  # noqa: E402
import sites  # noqa: E402
import timetable  # noqa: E402
import travel  # noqa: E402
from ai import agent as ai_agent  # noqa: E402
from ai import client as ai_client  # noqa: E402
from ai import parse_request as ai_request  # noqa: E402
from ai import evaluate  # noqa: E402
from ai import find_open  # noqa: E402
from ai import read_photo  # noqa: E402
from ai import read_site as site_reader  # noqa: E402

st.set_page_config(page_title="연방 스케줄러 · escape-scheduler", page_icon="🔐", layout="centered")

WEEKDAY_KO = ["월", "화", "수", "목", "금", "토", "일"]
MODE_LABELS = travel.MODE_NAMES
STYLE_LABELS = pace.STYLE_NAMES
VIEWS = ("chat", "trip", "pick", "admin")
TRIP_KINDS = ["당일치기", "1박 2일", "2박 3일", "더 길게"]
NBSP = "\u00a0"  # 이모지와 글자가 다른 줄로 갈라지지 않게 한다
MAX_LOOKUPS, MAX_ASKS, MAX_AI_PER_DAY = 10, 30, 300
MAX_PHOTOS, MAX_MANUAL, MAX_SHEET = 40, 10, 2000
MAX_SHOTS = 5   # 매장 하나에 올릴 수 있는 캡처 수
REST = region_tools.NONE   # 정해 둔 세부 지역에 들지 않는 나머지
OPT_DEFAULTS = {"opt_players": 2, "opt_mode": "auto", "opt_same_store": True, "opt_max_plans": 3}
# AI 가 쓰는 조건 이름(엔진과 같음) → 화면 위젯
OPT_WIDGETS = {"players": "opt_players", "mode": "opt_mode", "prefer_same_store": "opt_same_store", "max_plans": "opt_max_plans"}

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
.es-intro {font-size: .875rem; margin: .25rem 0; padding-left: .6rem; border-left: 3px solid #D5DBDF;}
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
.es-msg {display: flex; gap: .5rem; align-items: flex-end; margin-bottom: 1rem; line-height: 1.55; word-break: keep-all; overflow-wrap: anywhere;}
.es-msg .bubble {max-width: 82%; padding: .65rem .9rem; border-radius: 18px;}
.es-msg.bot .bubble {background: #F1F5F4; color: #1B2024; border-bottom-left-radius: 4px;}
.es-msg.me {justify-content: flex-end;}
.es-msg.me .bubble {background: #0B6E5B; color: #FFFFFF; border-bottom-right-radius: 4px;}
[class*="st-key-cat_"] button {text-align: left; height: auto;}
[class*="st-key-cat_"] button > div, [class*="st-key-cat_"] button > div > span {justify-content: flex-start; width: 100%;}
[class*="st-key-plan_btn_"] {margin: -.5rem 0 1rem; padding-left: 1.85rem; box-sizing: border-box;}
.es-msg .face {font-size: 1.35rem; line-height: 1; padding-bottom: .3rem;}
[class*="st-key-chips_"] button {text-align: left; height: auto;}
[class*="st-key-chips_"] {gap: .5rem;}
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
def get_storage(config_key: str = "", version: tuple = ()) -> storage_mod.BaseStorage:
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


def full_name(name, store) -> str:
    """테마 이름은 어디서나 매장과 함께 보여 준다: 접견 (서울이스케이프룸 대구 동성로점)"""
    return ai_request.with_store(name, store)


def theme_name_html(name, store) -> str:
    return f'<span class="es-name">{esc(name)}</span> <span class="es-sub">({esc(store)})</span>' if store else f'<span class="es-name">{esc(name)}</span>'


def timeline_html(day: dict) -> str:
    """하루 일정을 세로 타임라인으로 그린다(휴대폰에서도 가로 스크롤 없음)."""
    out = [f'<div class="es-day"><b>📅 {esc(day["date_label"])}</b><span class="es-sub">{esc(day["start"])} ~ {esc(day["end"])}, 테마 {day["theme_count"]}개</span></div><div class="es-tl">']
    left = list(day.get("busy") or [])

    def busy_rows(until: float) -> None:
        while left and left[0][0] < until:
            a, b = left.pop(0)
            out.append(f'<div class="t move">{esc(engine.format_clock(a))}</div><div class="c move">🚫 {esc(engine.format_clock(b))}까지 비워 둔 시간</div>')

    for b in day["blocks"]:
        if b["kind"] == "theme":
            busy_rows(b["start_min"])
            notes = []
            if b["wait_before_min"] and b["wait_before_min"] > 0:
                notes.append(f"⏳ 시작 전 {b['wait_before_min']:.0f}분 여유")
            if b.get("need_early"):
                notes.append(f"⚡ {b['need_early']}분 일찍 끝내야 해요")
            elif b.get("pace"):
                notes.append("⚡ 패기 없이도 가능해요")
            sub = f'<div class="es-sub">{esc(" · ".join(notes))}</div>' if notes else ""
            out.append(
                f'<div class="t">{esc(b["start_label"])}<small>{esc(b["end_label"])}</small></div>'
                f'<div class="c theme"><div>{theme_name_html(b["name"], b["store_name"])}{sub}</div></div>'
            )
        elif b["kind"] == "travel":
            way = MODE_LABELS.get(b.get("mode"), "이동")
            est = " (추정)" if b.get("estimated") else ""
            out.append(f'<div class="t move">{esc(b["start"])}</div><div class="c move">{esc(b["to_store_name"])}까지 {way} {b["minutes"]:.0f}분{est}</div>')
    busy_rows(float("inf"))
    return "".join(out) + "</div>"


def item_store(item: dict) -> str:
    return (stores_by_id.get(item.get("store_id")) or {}).get("name") or item.get("store_name") or ""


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
            rows.append(f'<div>{theme_name_html(it["theme_name"], item_store(it))} <span class="es-sub">{esc(engine.date_label_ko(it["visit_date"]))} {esc(it["visit_start"])} 방문</span> {link}</div>')
        out.append(f'<div class="es-open"><div><span>{esc(head["open_label"] if key else "지금 예약 가능")}</span><span class="es-sub">{esc(status)}</span></div>{"".join(rows)}</div>')
    return "".join(out)


def theme_store(tid: str, ds: dict) -> str | None:
    return next((t.get("store_id") for t in ds.get("themes", []) if t["id"] == tid), None) or (ss.cart.get(tid) or {}).get("store_id")


def open_text(rule: dict, visit: str) -> str:
    """'1/7(목) 00:00 오픈 (방문 7일 전)'. 날짜는 코드가 계산한다."""
    day = date.fromisoformat(visit) - timedelta(days=rule["days_before"])
    return f"{engine.date_label_ko(day.isoformat())} {rule['time']} 오픈 (방문 {rule['days_before']}일 전)"


def render_plan(plan: dict, ds: dict) -> None:
    """플랜 1개: 요약 → 날짜별 타임라인 → 예약 오픈 일정 → 비용·점수(접힘)."""
    players = plan.get("players", 2)
    stats = [(f"💰 {players}인 비용", ai_agent.cost_text(plan)), ("⏳ 총 대기", f"{plan['total_wait_min']:.0f}분")]
    if plan["total_overlap_min"]:
        stats.append(("⚡ 필요한 패기", f"{plan['total_overlap_min']:.0f}분"))
    show_html(stats_html(stats))
    facts = [STYLE_LABELS[plan.get("_style", "tight")]]
    if plan.get("min_move_rest_min") is not None:
        facts.append(f"매장을 옮길 때 가장 짧은 여유 {plan['min_move_rest_min']:.0f}분")
    facts.append(f"하루 최대 {plan.get('max_per_day') or 0}개")
    show_html(f'<div class="es-sub">{esc(" · ".join(facts))}</div>')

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
    if plan.get("_travel_sources"):
        st.caption("🧭 이동시간 출처: " + ", ".join(plan["_travel_sources"]) + ". 실제 교통 상황에 따라 달라질 수 있습니다.")

    st.markdown("#### ⏰ 예약 오픈 일정")
    known = [it for it in plan.get("open_timeline", []) if not it.get("rule_unknown") or it["theme_id"] in plan.get("_live", ())]
    show_html(open_timeline_html(known, plan.get("_live", ())))
    others = [it for it in plan.get("open_timeline", []) if it not in known]
    told = [(it, rule) for it in others if (rule := (ss.open_found or {}).get(theme_store(it["theme_id"], ds)))]
    if told:
        rows = "".join(f'<div>{theme_name_html(it["theme_name"], item_store(it))} <span class="es-sub">{esc(open_text(rule, it["visit_date"]))}</span> {booking_link(rule["url"], "출처")} {booking_link(it.get("booking_url"), "예약 페이지")}</div>' for it, rule in told)
        show_html(f'<div class="es-open"><div>🤖 검색해서 찾은 오픈 시간 · 바뀌었을 수 있으니 매장에서 한 번 더 확인하세요</div>{rows}</div>')
        others = [it for it in others if all(it is not x for x, _ in told)]
    if others:
        rows = "".join(f'<div>{theme_name_html(it["theme_name"], item_store(it))} <span class="es-sub">{esc(engine.date_label_ko(it["visit_date"]))} {esc(it["visit_start"])} 방문</span> {booking_link(it.get("booking_url"), "예약 페이지")}</div>' for it in others)
        show_html(f'<div class="es-open"><div>🔎 오픈 시각은 매장에서 확인하세요</div>{rows}</div>')

    with st.expander("💰 비용 내역"):
        rows = []
        for c in plan["cost_breakdown"]:
            note = f'<div class="es-sub">{esc(c["note"])}</div>' if c.get("note") else ""
            price = f"{c['total']:,}원" if c["total"] else "가격 미확인"
            rows.append(f'<div class="es-line"><div>{theme_name_html(c["name"], c.get("store_name"))}{note}</div><b>{price}</b></div>')
        show_html("".join(rows))
        st.caption("정가와 선결제가 기준입니다. 조조, 심야, 연방 할인은 빠져 있을 수 있습니다.")
    with st.expander("📊 점수 근거"):
        sb = plan.get("score_breakdown", {})
        items = [
            ("같은 매장 연방", "다음 타임을 바로 이어 할수록 높음", sb.get("same_store_bonus", 0)),
            ("대기", "1분당 -0.2", sb.get("wait_penalty", 0)),
            ("일찍 마감", "종료 제한보다 일찍 끝날수록, 최대 90분", sb.get("finish_early_bonus", 0)),
            ("합계", "높을수록 좋은 플랜", plan["score"]),
        ]
        show_html("".join(f'<div class="es-line"><div>{esc(n)}<div class="es-sub">{esc(d)}</div></div><b>{v:.1f}</b></div>' for n, d, v in items))


def go(view: str) -> None:
    """화면을 바꾸고 다시 그린다. 주소가 바뀌므로 뒤로가기가 된다."""
    st.session_state.view = view
    if view == "chat":
        st.query_params.clear()
    else:
        st.query_params["view"] = view
    st.rerun()


def init_state() -> None:
    ss = st.session_state
    ss.setdefault("trip", None)        # {"days": [{"date","start","end"}], "style"} · 1단계 완료 전에는 None
    view = st.query_params.get("view", "chat")
    ss.view = view if view in VIEWS else "chat"
    ss.setdefault("job", None)         # 말풍선을 먼저 보여 준 뒤에 할 일 {"kind": "message"|"plan"|"explain", "text"}
    ss.setdefault("plan_no", 0)        # 몇 번째 계산 결과인지(지난 결과의 단추를 숨기는 데 쓴다)
    ss.setdefault("detail", None)      # 대화에서 자세히 펼친 플랜 번호
    ss.setdefault("base_plan", 0)      # 말로 고칠 때 기준이 되는 플랜(마지막으로 펼친 것)
    ss.setdefault("recorded", set())   # 이번 접속에서 관리자 목록에 남긴 테마
    ss.setdefault("trip_busy", {})     # 날짜 화면에서 고치는 중인 비울 시간 {일차 번호: [[시작 분, 끝 분]]}
    ss.setdefault("manual", {})        # 직접 입력한 시간표 {매장 id: {테마 id: {...}}} (timetable.apply_manual 참고)
    ss.setdefault("manual_rows", {})   # 입력칸에 채울 값 {매장 id: [{"name","duration_min","genre","times"}]}
    ss.setdefault("need_sheet", [])    # 시간표가 없어 이용자에게 받아야 하는 테마 [{"store_id" 또는 None, "name"}]
    ss.setdefault("sheet", None)       # 대화에서 읽은 시간표(확인 전) {"store_id"/"name"/"region", "rows", "note"}
    ss.setdefault("sheet_no", 0)
    ss.setdefault("open_found", {})    # 검색해서 찾은 예약 오픈 시간 {매장 id: {"days_before","time","url"} 또는 None}
    ss.setdefault("known_themes", {})  # 대화에 나온 매장에서 불러온 테마 {id: {"store_id","name","genre","min"}}
    ss.setdefault("pending_texts", []) # 아직 반영되지 않은 요청들(되물음에 이어서 답할 때 함께 읽는다)
    ss.setdefault("cart", {})          # theme_id -> {"store_id", "name", "day": 일차 또는 None, "pace": 패기(분)}
    ss.setdefault("temp_themes", {})   # 이번 세션에서 등록한 테마
    ss.setdefault("temp_stores", {})
    ss.setdefault("open_store", None)
    ss.setdefault("counts", {"ask": 0, "lookup": 0})
    ss.setdefault("result", None)
    ss.setdefault("admin_ok", False)
    ss.setdefault("chat", [])          # 대화 [{"role", "text"}]
    ss.setdefault("draft", None)       # 말이나 버튼으로 만든 변경안. 확인 버튼을 누르기 전에는 아무것도 바꾸지 않는다
    if ss.setdefault("code_version", CODE_VERSION) != CODE_VERSION:   # 업데이트 전에 만든 확인 카드는 버린다
        ss.code_version = CODE_VERSION
        ss.result = None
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
                    "area": snap.get("area"),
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
    store_obj = get_storage(storage_config_key(secrets), CODE_VERSION)
except Exception as exc:  # noqa: BLE001 - 저장소 초기화 실패도 화면은 떠야 함
    st.error(f"저장소 초기화 오류: {exc}")
    st.stop()

dataset = current_dataset(store_obj)
stores_by_id = store_lookup(dataset)
all_themes = dataset.get("themes", [])
approved_themes = [t for t in all_themes if t.get("status", "approved") == "approved" or t["id"] in ss.temp_themes]
hidden_ids = {t["id"] for t in approved_themes if t.get("hidden")}   # 관리자가 숨긴 테마
approved_themes = [t for t in approved_themes if t["id"] not in hidden_ids]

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


def busy_of(day: dict) -> str:
    return f"🚫 {ai_request.busy_text(day['busy'])} 비움" if day.get("busy") else ""


def busy_editor(key: str, blocks: list[list[int]], change) -> None:
    """중간에 비울 시간을 더하고 뺀다. ``change(새 목록)`` 이 저장한다."""
    st.markdown("**🚫 중간에 비울 시간** (식사, 카페, 다른 약속)")
    for i, block in enumerate(blocks):
        st.button(f"🗑️ {ai_request.busy_text([block])} 빼기", key=f"busy_del_{key}_{i}", on_click=lambda i=i: change([b for j, b in enumerate(blocks) if j != i]))

    def add() -> None:
        start, end = ss.get(f"busy_from_{key}"), ss.get(f"busy_to_{key}")
        text = lambda t: t.strftime("%H:%M") if t else None  # noqa: E731
        old = [{"start": engine.format_clock(a), "end": engine.format_clock(b)} for a, b in blocks]
        merged, problem = ai_request.check_busy([*old, {"start": text(start), "end": text(end)}])
        ss[f"busy_note_{key}"] = problem
        if not problem:
            ss[f"busy_from_{key}"] = ss[f"busy_to_{key}"] = None
            change(merged)

    with st.container(horizontal=True, key=f"daytime_busy_{key}"):
        st.time_input("비울 시작", value=None, key=f"busy_from_{key}", step=600)
        st.time_input("비울 끝", value=None, key=f"busy_to_{key}", step=600)
    st.button("➕ 비울 시간 추가", key=f"busy_add_{key}", on_click=add)
    if ss.get(f"busy_note_{key}"):
        st.warning(ss[f"busy_note_{key}"])


def back_to_chat(label: str = "← 대화로 돌아가기") -> None:
    if st.button(label, key="back_chat", type="tertiary"):
        go("chat")


def step_trip() -> None:
    back_to_chat()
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
    st.caption("이 시간 안에서만 일정을 잡습니다. 식사나 다른 약속처럼 중간에 비울 시간은 날짜마다 따로 넣을 수 있습니다.")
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
            day = {"date": d.isoformat(), "start": start.strftime("%H:%M") if start else None, "end": end.strftime("%H:%M") if end else None}
            blocks = ss.trip_busy.get(i, old.get("busy") or [])
            with st.expander(f"🚫 비울 시간 {ai_request.busy_text(blocks)}" if blocks else "🚫 중간에 비울 시간이 있나요?", expanded=bool(blocks)):
                busy_editor(f"trip_{i}", blocks, lambda new, i=i: ss.trip_busy.update({i: new}))
            days.append({**day, "busy": blocks} if blocks else day)

    st.markdown("**🎚️ 어떤 일정이 좋으세요?**")
    style = st.radio(
        "스타일",
        list(STYLE_LABELS),
        index=list(STYLE_LABELS).index((ss.trip or {}).get("style") or "tight"),
        format_func=STYLE_LABELS.get,
        captions=list(pace.STYLE_RULES.values()),
        key="trip_style",
        label_visibility="collapsed",
    )
    if st.button("다음: 테마 고르기 ➡️", type="primary", width="stretch", key="trip_next"):
        ss.trip, ss.trip_busy = {"days": days, "style": style}, {}
        ss.draft, ss.result, ss.pending_texts = None, None, []
        for item in ss.cart.values():
            if item["day"] and item["day"] > len(days):
                item["day"] = None
        go("pick")


# ---------------------------------------------------------------------------
# 2단계: 지역 → 매장 → 테마
# ---------------------------------------------------------------------------
def trip_dates() -> list[date]:
    return [date.fromisoformat(d["date"]) for d in ss.trip["days"]]


def saved_themes(store_id: str) -> list[dict]:
    return [t for t in approved_themes if t.get("store_id") == store_id]


def record(sid: str, themes: list[dict]) -> None:
    """처음 읽은 테마를 관리자 목록에 남긴다. 이용자가 막 등록한 매장은 승인 전이라 남기지 않는다."""
    if sid in ss.temp_stores:
        return
    known = {t["id"] for t in all_themes} | ss.recorded
    new = [t for t in timetable.to_record(themes) if t["id"] not in known]
    if new:
        ss.recorded |= {t["id"] for t in new}   # 저장에 실패해도 화면을 열 때마다 다시 시도하지 않는다
        try:
            store_obj.record_themes(new)
        except Exception as exc:  # noqa: BLE001 - 목록에 못 남겨도 일정은 짤 수 있어야 한다
            print(f"[app] 테마 목록 저장 실패: {type(exc).__name__}: {exc}")


def load_many(store_ids: list[str], days: list[date] | None = None) -> dict[str, tuple[list[dict], list[str]]]:
    jobs = [(stores_by_id[sid], saved_themes(sid)) for sid in store_ids if sid in stores_by_id]
    days = days or trip_dates()
    out = timetable.load_stores(jobs, days, today_kst())
    for sid, (themes, errors) in out.items():
        record(sid, themes)
        themes = [t for t in themes if t["id"] not in hidden_ids]
        out[sid] = (themes, errors)
        if ss.manual.get(sid):
            out[sid] = (timetable.apply_manual(stores_by_id[sid], themes, ss.manual[sid], [d.isoformat() for d in days]), errors)
    return out


def slots_html(theme: dict) -> str:
    rows = []
    for d in ss.trip["days"]:
        src = (theme.get("slot_source") or {}).get(d["date"], {"kind": "saved"})
        slots = (theme.get("time_slots_by_date") or {}).get(d["date"], theme.get("time_slots") or [])
        note = {
            "live": "🟢 예약 가능",
            "reference": f"🕒 {engine.date_label_ko(src['source_date'])} 기준" if src.get("source_date") else "",
            "saved": "📋 저장된 시간표",
            "manual": "✍️ 직접 입력",
            "none": "✍️ 시간표 입력 필요",
            "closed": "운영 안 함",
        }[src["kind"]]
        body = ", ".join(slots) if slots else ("마감" if src["kind"] == "live" else "-")
        rows.append(f'<div class="es-slots"><b>{esc(engine.date_label_ko(d["date"]))}</b><span class="es-sub">{esc(note)}</span><br>{esc(body)}</div>')
    return "".join(rows)


def pick_button(tid: str, sid: str, name: str, prefix: str = "") -> None:
    if tid in ss.cart:
        if st.button("빼기", key=f"{prefix}rm_{tid}", type="tertiary", width=76):
            del ss.cart[tid]
            ss.result = None
            st.rerun()
    elif st.button("➕ 담기", key=f"{prefix}add_{tid}", width=92):
        ss.cart[tid] = {"store_id": sid, "name": name, "day": None}
        ss.result = None
        st.rerun()


def remember(sid: str, themes: list[dict]) -> None:
    """예약 페이지에서 읽은 테마를 기억해 검색과 대화에서 찾을 수 있게 한다."""
    for t in themes:
        ss.known_themes[t["id"]] = {"store_id": sid, "name": t["name"], "genre": t.get("genre"), "min": t.get("duration_min")}


def store_card(store: dict, where: bool = False) -> None:
    sid = store["id"]
    picked = sum(1 for c in ss.cart.values() if c["store_id"] == sid)
    is_open = ss.open_store == sid
    live = timetable.is_live(store)
    label = f"{'🔽' if is_open else '🏠'} {store['name']}" + (f"  ·  {place_text(store)}" if where else "") + ("" if live else "  ·  ✍️ 직접 입력") + (f"  ·  {picked}개 담음" if picked else "")
    if st.button(label, key=f"store_{sid}", width="stretch"):
        ss.open_store = None if is_open else sid
        st.rerun()
    if not is_open:
        return
    show_html(f'<div class="es-sub">{map_link(store)} {booking_link(store.get("booking_url"))}</div>')
    with st.spinner("🔄 매장 시간표를 불러오는 중입니다"):
        themes, errors = load_many([sid]).get(sid, ([], []))
        themes = timetable.add_intros(store, themes)
    remember(sid, themes)
    if not live:
        st.info("✍️ 이 매장은 실시간 시간표를 읽어 올 수 없습니다. 예약 페이지를 보고 시간표를 직접 입력하거나 캡처 사진을 올려 주세요.")
    elif errors:
        st.warning(errors[0] + (" 저장된 시간표로 보여 드립니다." if themes else "") + " 아래에서 직접 입력할 수도 있습니다.")
    if not themes and live and not errors:
        st.info("불러온 테마가 없습니다. 예약 페이지에서 직접 확인해 주세요.")
    for t in themes:
        tid = t["id"]
        with st.container(horizontal=True, vertical_alignment="center", key=f"row_{tid}"):
            tag = '<span class="es-in">✅ 담음</span>' if tid in ss.cart else ""
            facts = [f"⏱️ {t.get('duration_min')}분", f"👥 {t.get('min_players') or '?'}~{t.get('max_players') or '?'}인", f"💰 {price_text(t)}"]
            if t.get("genre"):
                facts.append(f"🎭 {t['genre']}")
            if t.get("difficulty"):
                facts.append(f"🧩 난이도 {t['difficulty']:g}")
            if t.get("fear_level") is not None:
                facts.append(f"👻 공포 {t['fear_level']:g}" if t["fear_level"] else "🙂 공포 없음")
            intro = f'<div class="es-intro">{esc(t["intro"])}</div>' if t.get("intro") else ""
            show_html(f'<span class="es-name">{esc(t.get("name"))}</span>{tag}<div class="es-sub">{esc(" · ".join(f.replace(" ", NBSP) for f in facts))}</div>{intro}{slots_html(t)}')
            pick_button(tid, sid, t["name"])
    if not live or errors or ss.manual.get(sid):
        manual_editor(store, themes)


# ---------------------------------------------------------------------------
# 시간표 직접 입력과 캡처 사진
# ---------------------------------------------------------------------------
def rows_for(sid: str, themes: list[dict]) -> list[dict]:
    """입력칸에 채울 값. 사진에서 읽은 것이 있으면 이미 아는 테마에 맞춰 넣는다."""
    shown = lambda t: next((v for d in ss.trip["days"] if (v := (t.get("time_slots_by_date") or {}).get(d["date"]))), t.get("time_slots") or [])  # noqa: E731
    rows = {timetable._norm(t["name"]): {"id": t["id"], "name": t["name"], "duration_min": t.get("duration_min"), "genre": t.get("genre"), "times": shown(t)} for t in themes}
    for r in ss.manual_rows.get(sid) or []:
        key = timetable._norm(r["name"])
        old = rows.get(key) or {"id": None, "name": r["name"], "duration_min": None, "genre": None, "times": []}
        rows[key] = {**old, **{k: r[k] for k in ("duration_min", "genre") if r.get(k)}, "times": r["times"]}
    return list(rows.values())


def read_files(files: list, text: str = "") -> tuple[list[dict], int, str | None]:
    """캡처 사진과 글에서 시간표를 읽는다. (테마들, 마감으로 표시된 시각 수, 문제). 간단히 적은 글은 AI 없이 읽는다.

    예약이 열리기 전에 다른 날 화면을 캡처하므로, 마감된 시각도 그 매장의 시간표로 보고 모두 넣는다.
    """
    rows, closed = [], 0
    jobs: list = list(files)
    if text.strip():
        plain_rows = timetable.read_lines(text)
        rows += plain_rows or []
        jobs += [] if plain_rows else [text]
    for item in jobs:
        used = ss.counts.get("photo", 0)
        if used >= MAX_PHOTOS:
            return rows, closed, f"사진과 글은 이번 접속에서 {MAX_PHOTOS}번까지 읽을 수 있습니다."
        key = ai_key()
        if not key:
            return rows, closed, "오늘 앱 전체의 AI 사용 횟수를 다 썼습니다. 직접 입력해 주세요." if has_ai_key() else "글을 읽지 못했습니다. 한 줄에 한 테마씩 '접견 75분 10:30, 12:00'처럼 적어 주세요."
        ss.counts = {**ss.counts, "photo": used + 1}
        model = str(secrets.get("GEMINI_MODEL") or "") or None
        try:
            found = site_reader.read_text(item, key, model) if isinstance(item, str) else read_photo.read(item.getvalue(), key, model)
        except ai_client.AIError as exc:
            return rows, closed, str(exc)
        rows += [{**r, "times": sorted({*r["times"], *(r.get("closed") or [])})} for r in found]
        closed += sum(len(r.get("closed") or []) for r in found)
    return rows, closed, None


def read_photos(sid: str, files: list) -> None:
    rows, closed, problem = read_files(files)
    if problem:
        ss.manual_note = (sid, "warning", problem)
    else:
        ss.manual_note = (sid, "success", f"📷 테마 {len(rows)}개를 읽었습니다. 틀린 곳이 없는지 확인하고 저장해 주세요." + (f" 마감으로 표시된 시각 {closed}개도 넣었습니다." if closed else "")) if rows else (sid, "warning", "사진에서 시간표를 찾지 못했습니다. 테마 이름과 시각이 함께 보이게 찍어 주세요.")
    if rows:
        ss.manual_rows = {**ss.manual_rows, sid: rows}
        ss.manual_form = ss.get("manual_form", 0) + 1   # 입력칸을 새로 만들어 읽은 값을 채운다


def save_manual(store: dict, themes: list[dict], rows: list[dict], day: str, share: bool) -> str | None:
    """입력한 시간표를 이번 접속의 일정에 쓴다. 잘못된 칸이 있으면 이유를 돌려주고 아무것도 저장하지 않는다."""
    sid, known = store["id"], {t["id"]: t for t in themes}
    entries: dict[str, dict] = {}
    for r in rows:
        name = re.sub(r"\s+", " ", r["name"] or "").strip()[:60]
        times, bad = timetable.read_times(r["times"])
        if not name:
            if times or bad:
                return "시각을 적은 칸에 테마 이름도 적어 주세요."
            continue
        if bad:
            return f"{name}: '{bad[0]}'을 시각으로 읽지 못했습니다. 10:30처럼 적어 주세요."
        if not times:
            continue
        if not r["minutes"]:
            return f"{name}: 몇 분짜리 테마인지 적어 주세요."
        tid = r["id"] or timetable.blank_theme(store, name)["id"]
        old = (ss.manual.get(sid) or {}).get(tid) or {"times": {}}
        entries[tid] = {"name": name, "duration_min": int(r["minutes"]), "genre": (r["genre"] or "").strip()[:40] or None, "times": {**({} if day == "*" else old["times"]), day: times}}
    if not entries:
        return "저장할 시간표가 없습니다. 테마 이름과 시작 시각을 적어 주세요."
    ss.manual = {**ss.manual, sid: {**(ss.manual.get(sid) or {}), **entries}}
    full = []
    for tid, e in entries.items():
        every = sorted({t for v in e["times"].values() for t in v})
        theme = {**(known.get(tid) or timetable.blank_theme(store, e["name"])), "id": tid, "duration_min": e["duration_min"], "genre": e["genre"], "time_slots": every}
        theme = {k: v for k, v in theme.items() if k not in ("time_slots_by_date", "slot_source", "intro", "manual_only")}
        full.append({**theme, "note": "이용자가 직접 입력한 시간표", "store": store})
        if tid not in {t["id"] for t in store_obj.dataset().get("themes", [])}:
            ss.temp_themes[tid] = {**theme, "manual_only": True}
        ss.known_themes[tid] = {"store_id": sid, "name": e["name"], "genre": e["genre"], "min": e["duration_min"]}
    sent = False
    if share and ss.counts.get("manual", 0) < MAX_MANUAL:
        ss.counts = {**ss.counts, "manual": ss.counts.get("manual", 0) + 1}
        sent = save_store_request(store["name"], store.get("booking_url") or "", store, full)
    ss.manual_rows = {k: v for k, v in ss.manual_rows.items() if k != sid}
    ss.manual_form = ss.get("manual_form", 0) + 1
    ss.result = None
    ss.manual_note = (sid, "success", f"✍️ 테마 {len(entries)}개의 시간표를 저장했습니다. 위에서 담아 주세요." + (" 관리자가 승인하면 모두에게 보입니다." if sent else ""))
    return None


def manual_editor(store: dict, themes: list[dict]) -> None:
    sid = store["id"]
    note = ss.get("manual_note")
    has_times = any(t.get("time_slots") for t in themes)
    with st.expander("✍️ 시간표 직접 입력" + (" · 📷 사진으로 입력" if has_ai_key() else ""), expanded=not has_times or bool(note and note[0] == sid) or sid in ss.manual_rows):
        if has_ai_key():
            files = st.file_uploader(f"📷 시간표 화면 캡처 ({MAX_SHOTS}장까지)", type=["png", "jpg", "jpeg", "webp"], accept_multiple_files=True, max_upload_size=8, key=f"photo_{sid}_{ss.get('manual_form', 0)}")
            st.caption("🔒 사진은 Google AI로 전송됩니다. 이름이나 전화번호가 보이면 가리고 올려 주세요. 무료 등급에서는 Google의 서비스 개선에 쓰일 수 있습니다.")
            if files and st.button("📷 사진에서 읽기", key=f"photo_read_{sid}", type="primary"):
                with st.spinner("📷 사진을 읽는 중입니다"):
                    read_photos(sid, files[:MAX_SHOTS])
                st.rerun()
        if note and note[0] == sid:
            getattr(st, note[1])(note[2])
        rows = rows_for(sid, themes)
        version = ss.get("manual_form", 0)
        extra = ss.get(f"manual_extra_{sid}", 0 if rows else 1)
        rows += [{"id": None, "name": "", "duration_min": None, "genre": "", "times": []}] * extra
        with st.form(f"manual_{sid}_{version}", border=False):
            days = ["*", *(d["date"] for d in ss.trip["days"])]
            day = st.selectbox("어느 날의 시간표인가요?", days, format_func=lambda d: "여행 날짜 모두" if d == "*" else engine.date_label_ko(d), key=f"manual_day_{sid}_{version}")
            values = []
            for i, r in enumerate(rows):
                k = f"{sid}_{version}_{i}"
                with st.container(border=True):
                    name = st.text_input("테마 이름", value=r["name"], key=f"m_name_{k}", max_chars=60, disabled=bool(r["id"]))
                    minutes = st.number_input("몇 분 테마인가요?", 10, 300, value=int(r["duration_min"]) if r["duration_min"] else None, step=5, key=f"m_min_{k}")
                    times = st.text_input("시작 시각", value=", ".join(r["times"]), key=f"m_times_{k}", max_chars=300, placeholder="예: 10:30, 12:00, 오후 1시 30분")
                    genre = st.text_input("장르 (선택)", value=r["genre"] or "", key=f"m_genre_{k}", max_chars=40)
                values.append({"id": r["id"], "name": r["name"] if r["id"] else name, "minutes": minutes, "times": times, "genre": genre})
            share = st.checkbox("그날의 전체 시간표예요. 관리자에게도 보내기 (승인되면 다른 사람도 볼 수 있어요)", value=False, key=f"manual_share_{sid}_{version}")
            saved = st.form_submit_button("💾 시간표 저장", type="primary", width="stretch")
        if saved:
            problem = save_manual(store, themes, values, day, share)
            if problem:
                st.warning(problem)
            else:
                st.rerun()
        if st.button("➕ 테마 칸 추가", key=f"manual_more_{sid}"):
            ss[f"manual_extra_{sid}"] = min(extra + 1, 10)
            st.rerun()


# ---------------------------------------------------------------------------
# AI 비서: 요청 → 변경안 → 사용자가 확인 → 설정에 반영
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
    """AI 해석과 검사에 쓰는 현재 상태. 테마는 등록되었거나 예약 페이지에서 실제로 읽은 것만 넘긴다."""
    found = {t["id"]: {"store_id": t.get("store_id"), "name": t.get("name"), "genre": t.get("genre"), "min": t.get("duration_min")} for t in approved_themes}
    for tid, item in {**ss.known_themes, **ss.cart}.items():
        found.setdefault(tid, item)
    catalog = []
    for tid, t in found.items():
        store = stores_by_id.get(t["store_id"]) or {}
        catalog.append({"id": tid, "name": t["name"], "store": store.get("name") or "", "region": store.get("region"), "area": store_area(store), "genre": t.get("genre"), "min": t.get("min"), "store_id": t["store_id"]})
    trip = [dict(d) for d in ss.trip["days"]] if ss.trip else None
    options = {name: ss[widget] for name, widget in OPT_WIDGETS.items()}
    return {"today": today_kst(), "trip": trip, "options": options, "style": (ss.trip or {}).get("style") or "tight", "cart": {k: v["name"] for k, v in ss.cart.items()}, "paces": {k: v["pace"] for k, v in ss.cart.items() if v.get("pace")}, "catalog": catalog}


def load_mentioned(text: str) -> None:
    """대화에 매장이나 동네 이름이 나오면, 아직 테마를 모르는 그 매장의 예약 페이지를 읽는다(이용자가 요청한 매장만)."""
    norm = lambda v: re.sub(r"[^0-9a-z가-힣]", "", str(v or "").lower())  # noqa: E731
    flat = norm(text)
    seen = {t["store_id"] for t in ss.known_themes.values()}
    hits: dict[int, list[str]] = {}
    for x in dataset.get("stores", []):
        if not timetable.is_live(x) or x["id"] in seen or saved_themes(x["id"]):
            continue
        area = region_tools.plain_area(x.get("area")).replace(REST, "")
        for rank, words in enumerate(([x.get("name")], [area], area.split(), [x.get("region")])):   # '대구 동성로'는 '동성로'나 '대구'로도 찾는다
            if any(len(norm(w)) >= 2 and norm(w) in flat for w in words):
                hits.setdefault(rank, []).append(x["id"])
                break
    ids = hits[min(hits)][:6] if hits else []   # 가장 구체적으로 말한 것만
    if not ids:
        return
    loaded = load_many(ids, trip_dates() if ss.trip else [today_kst() + timedelta(days=14)])
    for sid, (themes, _errors) in loaded.items():
        remember(sid, themes)


# ---------------------------------------------------------------------------
# 조건 보기와 바꾸기. 누른 결과는 바로 반영하지 않고 변경안(ss.draft)에 담는다
# ---------------------------------------------------------------------------
def plain(text: str) -> str:
    """AI 와 이용자의 글이 링크나 그림 같은 마크다운으로 바뀌지 않게 한다."""
    return re.sub(r"([\\`*_{}\[\]()#+!|<>~$:])", r"\\\1", str(text).replace("\n", " "))


def option_text(name: str, value) -> str:
    return {
        "players": lambda: f"👥 {value}명",
        "mode": lambda: MODE_LABELS[value],
        "prefer_same_store": lambda: "🏠 같은 매장 이어서" if value else "🏠 매장 순서 상관없음",
        "max_plans": lambda: f"🏆 플랜 {value}개",
    }[name]()


def window_label(start: int | None, end: int | None) -> str:
    if start is None and end is None:
        return "하루 종일"
    return " ".join(x for x in (f"{ai_request.clock_text(start)}부터" if start is not None else "", f"{ai_request.clock_text(end)}까지" if end is not None else "") if x)


def current_state(draft: dict | None) -> dict:
    """변경안까지 적용했을 때의 모습. ``changed`` 에는 바뀌는 항목의 이름이 들어 있다."""
    d = draft or ai_request.empty_draft()
    base = [x["date"] for x in ss.trip["days"]] if ss.trip else []
    dates = d["trip_dates"] or base
    changed = {"dates"} if d["trip_dates"] else set()
    windows, busy = {}, {}
    for day in ai_request.rebase_days(dates, ss.trip["days"] if ss.trip else None):
        start, end = ai_request.current_window(day)
        new = d["days"].get(day["date"])
        if new:
            start, end = new.get("earliest", start), new.get("latest", end)
            changed.add(f"time_{day['date']}")
        windows[day["date"]] = (start, end)
        busy[day["date"]] = (new or {}).get("busy", day.get("busy") or [])
    options = {name: d["options"].get(name, ss[widget]) for name, widget in OPT_WIDGETS.items()}
    changed |= {n for n in OPT_WIDGETS if n in d["options"]} | ({"style"} if d["style"] else set())
    names = {t["id"]: t for t in ai_context()["catalog"]} if d["add"] else {}
    themes = {}
    for tid, item in ss.cart.items():
        day = base[item["day"] - 1] if item["day"] else None
        themes[tid] = {"name": item["name"], "store_id": item["store_id"], "date": day if day in dates else None, "pace": item.get("pace") or 0, "removed": tid in d["remove"]}
        if tid in d["remove"]:
            changed.add(f"theme_{tid}")
    for tid in d["add"]:
        if tid in names:
            themes[tid] = {"name": names[tid]["name"], "store_id": names[tid]["store_id"], "date": None, "pace": 0, "removed": False, "new": True}
            changed.add(f"theme_{tid}")
    for tid, date_ in d["pins"].items():
        if tid in themes:
            themes[tid]["date"] = date_
            changed.add(f"theme_{tid}")
    for tid, minutes in d["paces"].items():
        if tid in themes:
            themes[tid]["pace"] = minutes
            changed.add(f"theme_{tid}")
    for t in themes.values():
        t["store"] = (stores_by_id.get(t["store_id"]) or {}).get("name") or ""
    return {"dates": dates, "windows": windows, "busy": busy, "options": options, "style": d["style"] or (ss.trip or {}).get("style") or "tight", "themes": themes, "changed": changed}


def dates_text(dates: list[str]) -> str:
    first, last = engine.date_label_ko(dates[0]), engine.date_label_ko(dates[-1])
    return f"📅 {first} 당일치기" if len(dates) == 1 else f"📅 {first}~{last} {len(dates) - 1}박 {len(dates)}일"


def theme_text(theme: dict, many_days: bool) -> str:
    mark = "➖" if theme["removed"] else "➕" if theme.get("new") else "🎫"
    day = f" · {engine.date_label_ko(theme['date'])}" if theme["date"] and many_days else ""
    early = f" · ⚡ 패기 {theme['pace']}분" if theme["pace"] and not theme["removed"] else ""
    return f"{mark} {full_name(theme['name'], theme['store'])}{day}{early}" + (" 빼기" if theme["removed"] else "")


def condition_labels(state: dict) -> dict[str, str]:
    """{항목 이름: 화면에 보일 글}. 테마 → 날짜 → 시간 → 나머지 순서."""
    many = len(state["dates"]) > 1
    out = {f"theme_{tid}": theme_text(t, many) for tid, t in state["themes"].items()}
    if state["dates"]:
        out["dates"] = dates_text(state["dates"])
    for d, window in state["windows"].items():
        out[f"time_{d}"] = (f"⏰ {engine.date_label_ko(d)} " if many else "⏰ ") + window_label(*window) + (f" · {busy_of({'busy': state['busy'][d]})}" if state["busy"][d] else "")
    out["style"] = f"{STYLE_LABELS[state['style']]} · {pace.STYLE_SHORT[state['style']]}"
    out.update({n: option_text(n, v) for n, v in state["options"].items()})
    return out


def draft_lines(draft: dict) -> list[str]:
    state = current_state(draft)
    return [text for name, text in condition_labels(state).items() if name in state["changed"]]


def edit(change) -> None:
    """버튼으로 바꾼 값을 변경안에 담는다. 원래 값으로 돌아오면 변경안에서 뺀다."""
    draft = ss.draft or ai_request.empty_draft()
    change(draft)
    ss.edit_note = None
    ss.draft = draft if ai_request.has_changes(draft) else None


def edit_option(name: str) -> None:
    value = ss[f"ed_{name}"]

    def change(d: dict) -> None:
        d["options"].pop(name, None)
        if value != ss[OPT_WIDGETS[name]]:
            d["options"][name] = value

    edit(change)


def edit_style() -> None:
    value = ss.ed_style
    edit(lambda d: d.update(style=value if value != ((ss.trip or {}).get("style") or "tight") else None))


def edit_dates() -> None:
    dates = [(ss.ed_first + timedelta(days=i)).isoformat() for i in range(int(ss.ed_length))]
    base = [x["date"] for x in ss.trip["days"]] if ss.trip else []

    def change(d: dict) -> None:
        old = d["trip_dates"] or base
        moved = dict(zip(old, dates))   # 1일차에 정한 것은 새 1일차로 옮긴다
        d["trip_dates"] = dates if dates != base else None
        d["days"] = {moved[k]: v for k, v in d["days"].items() if k in moved}
        d["pins"] = {t: moved.get(k) for t, k in d["pins"].items()}

    edit(change)


def edit_time(day: str) -> None:
    to_min = lambda v: v.hour * 60 + v.minute if v else None  # noqa: E731
    start, end = (None, None) if ss[f"ed_free_{day}"] else (to_min(ss.get(f"ed_start_{day}")), to_min(ss.get(f"ed_end_{day}")))
    begin = start if start is not None else 8 * 60
    if end is not None and end <= begin:
        end += 1440
    if (start is not None and start < 6 * 60) or (end is not None and not 60 <= end - begin <= 30 * 60 - begin):
        ss.edit_note = "시작은 06:00 이후, 끝은 다음 날 06:00 이전이어야 하고 1시간 이상 비어 있어야 합니다."
        return
    dates = current_state(ss.draft)["dates"]
    saved = {x["date"]: x for x in ai_request.rebase_days(dates, ss.trip["days"] if ss.trip else None)}

    def change(d: dict) -> None:
        keep = {k: v for k, v in d["days"].pop(day, {}).items() if k == "busy"}
        if (start, end) != ai_request.current_window(saved[day]):
            keep.update(earliest=start, latest=end)
        if keep:
            d["days"][day] = keep

    edit(change)


def edit_busy(day: str, blocks: list[list[int]]) -> None:
    dates = current_state(ss.draft)["dates"]
    saved = {x["date"]: x for x in ai_request.rebase_days(dates, ss.trip["days"] if ss.trip else None)}

    def change(d: dict) -> None:
        keep = {k: v for k, v in d["days"].pop(day, {}).items() if k != "busy"}
        if blocks != (saved[day].get("busy") or []):
            keep["busy"] = blocks
        if keep:
            d["days"][day] = keep

    edit(change)


def edit_theme_day(tid: str) -> None:
    value = ss[f"ed_day_{tid}"] or None
    base = [x["date"] for x in ss.trip["days"]] if ss.trip else []
    item = ss.cart.get(tid)
    saved = base[item["day"] - 1] if item and item["day"] else None

    def change(d: dict) -> None:
        d["pins"].pop(tid, None)
        if value != saved:
            d["pins"][tid] = value

    edit(change)


def edit_theme_pace(tid: str) -> None:
    value = int(ss[f"ed_pace_{tid}"] or 0)

    def change(d: dict) -> None:
        d["paces"].pop(tid, None)
        if value != ((ss.cart.get(tid) or {}).get("pace") or 0):
            d["paces"][tid] = value

    edit(change)


def toggle_theme(tid: str) -> None:
    def change(d: dict) -> None:
        if tid in d["add"]:
            d["add"] = [x for x in d["add"] if x != tid]
            d["pins"].pop(tid, None)
            d["paces"].pop(tid, None)
        elif tid in d["remove"]:
            d["remove"] = [x for x in d["remove"] if x != tid]
        else:
            d["remove"] = [*d["remove"], tid]
            d["pins"].pop(tid, None)
            d["paces"].pop(tid, None)

    edit(change)


def editor(name: str, state: dict) -> None:
    """조건 하나를 바꾸는 칸. 값을 고르면 곧바로 변경안에 담긴다."""
    if name.startswith("theme_"):
        tid = name[6:]
        theme = state["themes"][tid]
        if theme["removed"]:
            st.button("↩️ 빼지 않기", key=f"ed_toggle_{tid}", on_click=toggle_theme, args=(tid,))
            return
        if len(state["dates"]) > 1:
            ss[f"ed_day_{tid}"] = theme["date"] or ""   # None 은 "아무것도 안 고름"으로 보여서 빈 글자를 쓴다
            st.radio("언제 할까요?", ["", *state["dates"]], key=f"ed_day_{tid}", format_func=lambda v: engine.date_label_ko(v) if v else "아무 날", on_change=edit_theme_day, args=(tid,))
        ss[f"ed_pace_{tid}"] = theme["pace"]
        st.radio(
            "⚡ 패기 (선택): 이 테마를 일찍 끝낼 수 있나요?", sorted({0, 5, 10, 15, pace.MAX_PACE, theme["pace"]}), key=f"ed_pace_{tid}", format_func=lambda m: f"{m}분" if m else "안 함", on_change=edit_theme_pace, args=(tid,), horizontal=True,
            help="제한시간보다 일찍 끝낼 자신이 있을 때만 고르세요. 그만큼 다음 테마를 앞당겨 잡을 수 있습니다.",
        )
        st.button("🗑️ 이 테마 빼기", key=f"ed_toggle_{tid}", on_click=toggle_theme, args=(tid,))
    elif name == "dates":
        ss.ed_first, ss.ed_length = date.fromisoformat(state["dates"][0]), len(state["dates"])
        st.date_input("첫날", min_value=min(today_kst(), ss.ed_first), key="ed_first", format="YYYY-MM-DD", on_change=edit_dates)
        st.selectbox("일정", range(1, ai_request.MAX_DAYS + 1), key="ed_length", format_func=lambda n: "당일치기" if n == 1 else f"{n - 1}박 {n}일", on_change=edit_dates)
    elif name.startswith("time_"):
        day = name[5:]
        start, end = state["windows"][day]
        to_time = lambda m: time(m // 60 % 24, m % 60) if m is not None else None  # noqa: E731
        free = f"ed_free_{day}"
        opened = ss.get(f"open_{day}", False)
        ss[free] = start is None and end is None and not opened
        st.checkbox("하루 종일 괜찮아요", key=free, on_change=lambda: (ss.update({f"open_{day}": not ss[free]}), edit_time(day)))
        if not ss[free]:
            ss[f"ed_start_{day}"], ss[f"ed_end_{day}"] = to_time(start), to_time(end)
            st.time_input("시작", key=f"ed_start_{day}", step=600, on_change=edit_time, args=(day,))
            st.time_input("끝", key=f"ed_end_{day}", step=600, on_change=edit_time, args=(day,))
            st.caption("끝이 시작보다 이르면 다음 날 새벽으로 봅니다.")
        busy_editor(day, state["busy"][day], lambda new: edit_busy(day, new))
    elif name == "style":
        ss.ed_style = state["style"]
        st.radio("어떤 일정이 좋으세요?", list(STYLE_LABELS), key="ed_style", format_func=STYLE_LABELS.get, captions=list(pace.STYLE_RULES.values()), on_change=edit_style)
    else:
        key, args = f"ed_{name}", {"on_change": edit_option, "args": (name,)}
        ss[key] = state["options"][name]
        if name == "players":
            st.number_input("인원", 1, 10, key=key, **args)
        elif name == "mode":
            st.radio("이동 수단", list(MODE_LABELS), key=key, format_func=MODE_LABELS.get, **args)
            st.caption("추천: " + travel.AUTO_RULE)
            st.caption(travel.TRANSIT_RULE)
        elif name == "prefer_same_store":
            st.radio("같은 매장 테마", [True, False], key=key, format_func=lambda v: "이어서 배치" if v else "순서 상관없음", **args)
        else:
            st.selectbox("보여줄 플랜 수", [1, 2, 3, 4, 5], key=key, **args)


def chips(group: str, names: list[str], labels: dict[str, str], state: dict) -> None:
    """조건을 누를 수 있는 단추로 늘어놓는다."""
    with st.container(horizontal=True, key=f"chips_{group}"):
        for name in names:
            with st.popover(plain(labels[name]), key=f"pop_{group}_{name}", wrap=True):
                editor(name, state)


def condition_card() -> None:
    """변경안이 있으면 확인 카드, 없으면 지금 조건."""
    draft = ss.draft
    if not draft and not ss.trip:
        return
    state = current_state(draft)
    labels = condition_labels(state)
    changed = [n for n in labels if n in state["changed"]]
    kept = [n for n in labels if n not in state["changed"]]
    themes = [n for n in kept if n.startswith("theme_")]
    with st.container(border=True, key="condition_card"):
        if draft:
            first = not ss.trip
            st.markdown("**📝 처음 입력받은 조건**" if first else "**✏️ 바뀌는 조건**")
            chips("changed", changed, labels, state)
            st.markdown("**📎 말씀하지 않아 이렇게 둘게요** · 눌러서 바꾸기" if first else "**📎 그대로 두는 조건** · 눌러서 바꾸기")
            chips("kept", kept, labels, state)
        else:
            st.markdown(f"**🧺 담은 테마 {len(themes)}개**" + (" · 눌러서 바꾸기" if themes else ""))
            if themes:
                chips("themes", themes, labels, state)
            if st.button("➕ 테마 추가하기", key="open_pick"):
                go("pick")
            st.markdown("**⚙️ 조건** · 눌러서 바꾸기")
            chips("kept", [n for n in kept if n not in themes], labels, state)
        if ss.get("edit_note"):
            st.warning(ss.edit_note)
        left = any(not t["removed"] for t in state["themes"].values())
        if draft and state["dates"]:
            label = "✅ 맞아요, 일정 계산하기" if left else "✅ 맞아요, 테마 고르러 가기"
            if st.button(label, type="primary", width="stretch", key="ai_confirm"):
                say("assistant", "✅ 반영했어요\n" + "\n".join(labels[n] for n in changed))
                apply_draft(draft)
                if not left:
                    go("pick")
                ss.job = {"kind": "plan"}
                st.rerun()
        if draft and st.button("✖️ 취소", width="stretch", key="ai_cancel"):
            ss.draft, ss.pending_texts, ss.edit_note = None, [], None
            st.rerun()
        if not draft and left and not ss.result:
            if st.button("🔍 이 조건으로 일정 계산하기", type="primary", width="stretch", key="run_btn"):
                ss.job = {"kind": "plan"}
                st.rerun()


def apply_draft(draft: dict) -> None:
    """사용자가 확인한 변경안을 실제 설정에 반영한다."""
    info = {t["id"]: t for t in ai_context()["catalog"]}
    old_dates = [d["date"] for d in ss.trip["days"]] if ss.trip else []
    dates = draft["trip_dates"] or old_dates
    days = ai_request.rebase_days(dates, ss.trip["days"] if ss.trip else None)
    for day in days:
        new = draft["days"].get(day["date"], {})
        for name, field in (("earliest", "start"), ("latest", "end")):
            if name in new:
                day[field] = engine.format_clock(new[name]) if new[name] is not None else None
        if "busy" in new:
            day["busy"] = [list(b) for b in new["busy"]]
    ss.trip = {"days": days, "style": draft["style"] or (ss.trip or {}).get("style") or "tight"}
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
            ss.cart[tid]["day"] = dates.index(d) + 1 if d in dates else None
    for tid, minutes in draft["paces"].items():
        if tid in ss.cart:
            ss.cart[tid]["pace"] = minutes
    ss.result, ss.draft, ss.edit_note, ss.pending_texts = None, None, None, []


# ---------------------------------------------------------------------------
# 대화
# ---------------------------------------------------------------------------
def say(role: str, text: str, **extra) -> None:
    ss.chat = [*ss.chat, {"role": role, "text": text, **extra}][-30:]


def base_plan(n: int) -> int:
    value = ss.get("base_plan")
    return value if isinstance(value, int) and 0 <= value < n else 0


def show_plans() -> None:
    """방금 계산한 결과를 대화에 올린다. 플랜마다 말풍선 하나이고, 자세한 일정은 단추를 눌러야 펼쳐진다."""
    result, summary = ss.result, ai_agent.summarize(ss.result)
    notes = [f"⚠️ {w}" if not w.startswith("🌿") else w for w in summary.get("warnings") or result.get("warnings") or []]
    if not summary.get("plans"):
        say("assistant", "\n".join([ai_agent.name_with_store(ai_agent.plain_summary(summary), ai_context()), *notes]))
        return
    if result.get("_refs"):
        notes.append("🕒 아직 예약이 열리지 않은 날은 같은 요일 시간표로 계산했어요. 예약이 열리면 다시 확인하세요. (" + ", ".join(result["_refs"]) + ")")
    say("assistant", "\n".join([f"🏆 추천 플랜 {len(summary['plans'])}개를 찾았어요.", *notes]), no=ss.plan_no, plans=[ai_agent.plan_text(p) for p in summary["plans"]])


def plan_now() -> None:
    """지금 조건으로 계산해 대화에 올린다. AI 의 한마디는 플랜을 먼저 보여 준 뒤에 붙인다."""
    run_schedule()
    show_plans()
    plans = ss.result.get("plans") or []
    if has_ai_key() and len(plans) != 1:
        ss.job = {"kind": "explain"}
    elif has_ai_key() and open_visits():
        ss.job = {"kind": "opening"}


def explain_now() -> None:
    ok, before = bool(ss.result and ss.result.get("ok")), ss.draft
    try:
        text = talk(ai_agent.EXPLAIN if ok else ai_agent.EXPLAIN_FAIL, ss.chat, fallback=False)
    except ai_client.AIError:
        return   # 플랜은 이미 보여 주었으니 AI 를 못 써도 조용히 넘어간다
    finally:
        if ok and open_visits():
            ss.job = {"kind": "opening"}
    if ok:
        ss.draft = before   # 플랜을 비교하는 말이 조건을 바꾸지는 않는다
    if text:
        say("assistant", text)


MAX_OPEN = 5   # 한 번에 예약 오픈 시간을 찾아볼 매장 수


@st.cache_resource(show_spinner=False)
def open_cache() -> dict:
    """{매장 이름: (찾은 날, 결과)}. 같은 매장은 하루에 한 번만 찾는다."""
    return {}


def search_open(store: dict) -> dict | None:
    """공식 사이트의 글과 카카오 웹 검색에서 예약 오픈 시간을 찾는다. 적혀 있지 않으면 None."""
    cache, name, today = open_cache(), str(store.get("name") or ""), today_kst()
    if name in cache and cache[name][0] == today:
        return cache[name][1]
    docs, url = [], str(store.get("booking_url") or "")
    if url and not timetable.is_naver(url):
        try:
            docs.append({"text": site_reader.collect(url)[:6000], "url": url})
        except timetable.TimetableError:
            pass
    if kakao_key():
        try:
            docs += find_open.about(store, api_clients.KakaoLocalClient(kakao_key()).search_docs(f"{name} 예약 오픈 시간 며칠 전"))
        except api_clients.KakaoApiError as exc:
            print(f"[kakao] 웹 검색 실패: {str(exc)[:40]}")
    found = None
    if docs and (key := ai_key()):
        found = find_open.find(store, docs, key, str(secrets.get("GEMINI_MODEL") or "") or None)
    if len(cache) > 1000:
        cache.clear()
    cache[name] = (today, found)
    return found


def open_visits() -> dict[str, list[str]]:
    """오픈 시간을 모르고 아직 찾아보지 않은 매장 {매장 id: [방문일]}."""
    visits: dict[str, list[str]] = {}
    for plan in (ss.result or {}).get("plans") or []:
        for it in plan.get("open_timeline", []):
            sid = theme_store(it["theme_id"], dataset)
            if sid in stores_by_id and sid not in ss.open_found and it.get("rule_unknown") and it["theme_id"] not in plan.get("_live", ()):
                visits.setdefault(sid, []).append(it["visit_date"])
    return dict(list(visits.items())[:MAX_OPEN])


def open_now() -> None:
    """플랜에 들어간 매장의 예약 오픈 시간을 찾아본다. 찾은 것만 알려 주고, 못 찾으면 조용히 넘어간다."""
    visits = open_visits()
    for sid in visits:
        try:
            ss.open_found = {**ss.open_found, sid: search_open(stores_by_id[sid])}
        except Exception as exc:  # noqa: BLE001 - 플랜은 이미 보여 주었으니 못 찾아도 넘어간다
            print(f"[app] 예약 오픈 시간 찾기 실패: {type(exc).__name__}")
            ss.open_found = {**ss.open_found, sid: None}
    lines = [f"• {stores_by_id[sid]['name']}: " + ", ".join(open_text(ss.open_found[sid], d) for d in sorted(set(visits[sid]))) for sid in visits if ss.open_found.get(sid)]
    if lines:
        say("assistant", "\n".join(["⏰ 예약 오픈 시간을 찾았어요. 바뀌었을 수 있으니 매장에서 한 번 더 확인해 주세요.", *lines]))


LATE_JOBS = ("explain", "opening")   # 플랜을 먼저 보여 준 뒤에 하는 일


def run_job() -> None:
    """말풍선을 먼저 그린 다음 실행에서 할 일을 한다. 중간에 끊기면 한 번만 다시 한다."""
    job = ss.job
    job["tries"] = job.get("tries", 0) + 1
    ss.job = None if job["kind"] in LATE_JOBS else job   # 플랜 뒤에 붙이는 말은 끊기면 다시 하지 않는다
    if job["tries"] > 2:
        ss.job = None
        say("assistant", "⚠️ 요청을 끝까지 처리하지 못했습니다. 다시 보내 주세요.")
    elif job["kind"] == "message":
        send_message(job["text"])
        note_missing()
    elif job["kind"] == "plan":
        plan_now()
    elif job["kind"] == "opening":
        open_now()
    else:
        explain_now()
    if ss.job is job:
        ss.job = None
    st.rerun()


def talk(text: str, history: list[dict], fallback: bool = True) -> str:
    """AI 와 한 번 주고받고 답을 돌려준다. 변경안이 나오면 조건 카드에 띄운다."""

    def calculate() -> dict:
        if not ss.cart:
            return {"error": "담은 테마가 없습니다."}
        run_schedule()
        return ai_agent.summarize(ss.result)

    # 검증은 run_schedule() 이 플랜마다 engine.validate_plan() 으로 이미 해 두었다
    def check() -> dict:
        plans = ai_agent.summarize(ss.result).get("plans") or []
        return {"checked": [{"plan": x["plan"], "violations": x["violations"]} for x in plans]} if plans else {"error": "검사할 일정이 없습니다."}

    box = ai_agent.Toolbox(ai_context(), draft_lines, calculate, check, ss.draft)
    reply = ai_agent.respond(
        text, box, ai_agent.summarize(ss.result), history, int(ss.get("base_plan") or 0),
        key=str(secrets.get("GEMINI_API_KEY") or "").strip(),
        model=str(secrets.get("GEMINI_MODEL") or "") or None,
        allow=lambda: ai_limit().take(today_kst()),
        fallback=fallback,
    )
    ss.draft = box.draft
    return "\n".join([*([reply] if reply else []), *(f"❓ {n}" for n in box.notes if n not in reply)])


def read_request(text: str) -> str:
    """처음 요청이거나 대화 AI 를 못 쓸 때: 글에서 조건만 읽는다. 되물은 뒤의 답은 앞 글과 함께 읽는다."""
    key, ctx, old = ai_key(), ai_context(), ss.draft
    model = str(secrets.get("GEMINI_MODEL") or "") or None
    if old:   # 확인 전에 덧붙인 말은 지금 카드 위에 더한다(눌러서 바꾼 것도 남는다)
        draft, problem = ai_request.parse_request(text, ai_request.preview(ctx, old), key, model)
        if ai_request.has_changes(draft):
            draft = ai_request.merge(old, draft, ctx["cart"], [d["date"] for d in ctx["trip"] or []])
    else:
        ss.pending_texts = [*ss.pending_texts, text][-5:]
        draft, problem = ai_request.parse_request("\n".join(ss.pending_texts)[-ai_request.MAX_INPUT:], ctx, key, model)
    lines = []
    if problem and has_ai_key():
        problem = problem if key else "오늘 앱 전체의 AI 사용 횟수를 다 썼습니다."
        lines.append(f"⚠️ {problem} 간단한 표현만 읽었으니 꼭 확인해 주세요.")
    if ai_request.has_changes(draft):
        ss.draft = draft
        lines.append("이렇게 이해했어요. 아래 조건을 확인해 주세요. 다르면 눌러서 바꾸거나 다시 말씀해 주세요.")
    refused = ai_request.refusal(draft)
    questions = draft["questions"]
    if ai_request.OUT_OF_SCOPE in refused:   # 안내 문구가 이미 날짜를 묻고, 이 글은 다음 요청과 함께 읽을 필요가 없다
        questions = [q for q in questions if q != ai_request.ASK_DATE]
        if not questions:
            ss.pending_texts = ss.pending_texts[:-1]
    lines += [f"❓ {x}" for x in questions] + [f"⚠️ {x}" for x in draft["rejected"]]
    lines = [*refused, *lines] if ai_request.OUT_OF_SCOPE in refused else [*lines, *refused]
    if not lines:
        lines.append("요청에서 날짜나 테마를 찾지 못했습니다. 예시처럼 적거나 '직접 고르기'를 눌러 주세요.")
    return "\n".join(lines)


def send_message(text: str) -> None:
    history = ss.chat[:-1]   # 마지막은 방금 보낸 말이다
    if ss.counts["ask"] >= MAX_ASKS:
        say("assistant", "이번 접속에서 쓸 수 있는 대화 횟수를 넘었습니다. 조건은 아래에서 눌러서 바꿀 수 있습니다.")
        return
    ss.counts["ask"] += 1
    load_mentioned(text)
    if ss.trip and has_ai_key():
        no = ss.plan_no
        try:
            reply = talk(text, history)
            if ss.plan_no != no:   # 대화 중에 다시 계산했으면 플랜부터 보여 준다
                show_plans()
            say("assistant", reply)
            return
        except ai_client.AIError as exc:
            say("assistant", f"⚠️ {exc} 조건은 아래에서 눌러서 바꿀 수 있습니다.")
            return
    say("assistant", read_request(text))


def want_sheet(need: list[dict]) -> None:
    """시간표를 받아야 하는 테마를 정한다. 바뀌면 입력칸을 새로 만들어 매장을 미리 골라 둔다."""
    if need != ss.need_sheet:
        ss.need_sheet, ss.sheet, ss.sheet_no = need, None, ss.sheet_no + 1


def note_missing() -> None:
    """방금 답에서 찾지 못했다고 한 테마는 시간표를 받을 준비를 한다."""
    names = ai_request.missing_themes(ss.chat[-1]["text"]) if ss.chat else []
    if names:
        want_sheet([{"store_id": None, "name": n} for n in names])


GREETING = (
    "안녕하세요! 방탈출 연방 시간표를 짜 드리는 AI 비서예요.\n"
    "날짜와 시간, 하고 싶은 테마명을 말씀해 주시면 이동시간까지 맞춰 시간표를 짜 드릴게요.\n"
    "테마나 매장 추천처럼 일정 짜기 외의 요청은 처리할 수 없어요."
)
EXAMPLES = "예: 1월 21일부터 1박 2일, 첫날은 오후 1시부터 밤 10시까지. 대구에서 접견이랑 잉카 하고 싶어. 택시로 다닐래."


def show_bubble(role: str, text: str) -> None:
    """도우미는 왼쪽, 사용자는 오른쪽 말풍선. 글은 모두 esc() 를 거친다."""
    body = "<br>".join(esc(line) for line in text.split("\n"))
    if role == "user":
        st.markdown(f'<div class="es-msg me" role="note" aria-label="내 말"><div class="bubble">{body}</div></div>', unsafe_allow_html=True)
    else:
        st.markdown(f'<div class="es-msg bot" role="note" aria-label="도우미 말"><span class="face">🤖</span><div class="bubble">{body}</div></div>', unsafe_allow_html=True)


JOB_TEXT = {"message": "💭 읽고 있어요…", "plan": "🧩 시간표를 확인하고 일정을 맞추고 있어요…", "explain": "💭 플랜을 비교하고 있어요…", "opening": "⏰ 예약 오픈 시간을 찾아보고 있어요…"}


def toggle_detail(i: int) -> None:
    ss.detail = None if ss.detail == i else i
    ss.base_plan = i


def plan_bubbles(m: dict) -> None:
    """플랜 요약 말풍선과 '자세히 보기'. 다시 계산하면 지난 결과는 한 줄로 줄인다."""
    plans = (ss.result or {}).get("plans") or []
    if m["no"] != ss.plan_no or len(plans) != len(m["plans"]):
        show_bubble("assistant", m["text"].split("\n")[0] + " (지난 결과)")
        return
    show_bubble("assistant", m["text"])
    for i, text in enumerate(m["plans"]):
        show_bubble("assistant", text)
        opened = ss.detail == i
        with st.container(key=f"plan_btn_{i}"):
            st.button(f"🔼 {plans[i]['label']} 접기" if opened else f"🔎 {plans[i]['label']} 자세히 보기", key=f"detail_{i}", on_click=toggle_detail, args=(i,))
        if opened:
            with st.container(border=True, key="plan_detail"):
                render_plan(plans[i], dataset)


SHEET_ASK = "아래 '📷 시간표 넣기'에 시간표 화면 캡처나 시간표를 넣어 주시면 그대로 짜 드려요."
PHOTO_CAPTION = "🔒 사진과 글은 Google AI로 전송됩니다. 이름이나 전화번호가 보이면 가리고 올려 주세요. 무료 등급에서는 Google의 서비스 개선에 쓰일 수 있습니다."


def sheet_dates() -> list[str]:
    return (ss.draft or {}).get("trip_dates") or ([d["date"] for d in ss.trip["days"]] if ss.trip else [])


def sheet_panel() -> None:
    """이용자가 준 캡처나 글로 테마와 시간표를 만들어 담는다. 매장 고르기 → 읽기 → 확인하고 담기."""
    need = [n for n in ss.need_sheet if n["name"]]
    with st.expander("📷 시간표 넣기 · 캡처나 글 그대로 일정 짜기", expanded=bool(need or ss.sheet)):
        if ss.sheet:
            sheet_check(need)
            return
        if need:
            st.info("📷 시간표가 필요한 테마: " + ", ".join(plain(n["name"]) for n in need))
        else:
            st.caption("하고 싶은 테마의 시간표 화면을 캡처해서 올리거나 시간표를 적어 주세요. 매장마다 한 번씩 넣으면 됩니다.")
        no = ss.sheet_no
        first = stores_by_id.get(need[0]["store_id"]) if need else None   # 시간표가 필요한 매장을 이미 알면 미리 골라 둔다
        region = st.pills("📍 어느 지역인가요?", region_options, default=class_of(first)[0] if first else None, key=f"sheet_region_{no}")
        if not region:
            st.caption("지역을 고르면 매장을 검색할 수 있어요.")
            return
        found = sorted((x for x in dataset.get("stores", []) if class_of(x)[0] == region), key=lambda x: (store_area(x) == REST, store_area(x), str(x.get("name"))))
        labels = {f"{x['name']} · {place_text(x)}": x["id"] for x in found}
        index = list(labels.values()).index(first["id"]) if first and first["id"] in labels.values() else None
        # 지역마다 다른 칸을 써야 앞 지역에서 고른 매장이 새 매장 이름으로 남지 않는다
        picked = st.selectbox(f"🏠 어느 매장인가요? ({region} {len(labels)}곳)", list(labels), index=index, placeholder="매장 이름이나 동네로 검색하세요. 없으면 새로 적어 주세요", accept_new_options=True, key=f"sheet_store_{no}_{region}")
        name = re.sub(r"\s+", " ", str(picked or "")).strip()[:60]
        if name and picked not in labels:   # '플러스'까지만 적고 엔터를 누르면 새 매장이 되어 버리므로, 비슷한 매장이 있으면 먼저 묻는다
            near = [x for x in labels if timetable._norm(name) and timetable._norm(name) in timetable._norm(x)][:8]
            if near:
                brand_new = f"🆕 '{name}' 새 매장으로 넣기"
                answer = st.radio("혹시 이 매장인가요?", [*near, brand_new], index=0 if len(near) == 1 else None, key=f"sheet_near_{no}_{region}_{name}")
                picked, name = (picked, name) if answer == brand_new else (answer, answer or "")
        if name and picked not in labels:
            st.caption(f"🆕 처음 보는 매장이에요. {region} 매장으로 이번 일정에만 씁니다.")
        files = st.file_uploader(f"📷 시간표 화면 캡처 (매장마다 {MAX_SHOTS}장까지)", type=["png", "jpg", "jpeg", "webp"], accept_multiple_files=True, max_upload_size=8, key=f"sheet_files_{no}") if has_ai_key() else []
        text = st.text_area("✍️ 글로 적기", key=f"sheet_text_{no}", max_chars=MAX_SHEET, height=90, placeholder="접견 75분 10:30, 12:00, 13:30\n잉카 60분 11:00, 14:20")
        if has_ai_key():
            st.caption(PHOTO_CAPTION)
        ready = bool(name and (files or text.strip()))
        if st.button("🔎 시간표 읽기", type="primary", width="stretch", key="sheet_read", disabled=not ready):
            with st.spinner("🔎 시간표를 읽는 중입니다"):
                rows, closed, problem = read_files((files or [])[:MAX_SHOTS], text)
            if rows:
                note = f"테마 {len(rows)}개를 읽었어요. 맞는지 확인해 주세요." + (f" 마감으로 표시된 시각 {closed}개도 시간표로 넣었어요." if closed else "") + (f" {problem}" if problem else "")
                ss.sheet = {"store_id": labels.get(picked), "name": stores_by_id[labels[picked]]["name"] if picked in labels else name, "region": region, "rows": rows, "note": note}
                st.rerun()
            st.warning(problem or "시간표를 찾지 못했습니다. 테마 이름과 시각이 함께 보이게 캡처하거나 글로 적어 주세요.")


def sheet_check(need: list[dict]) -> None:
    """읽은 값을 이용자가 확인하고 고친 뒤 담는다."""
    sheet, no = ss.sheet, ss.sheet_no
    known = {timetable._norm(t["name"]): t for t in ai_context()["catalog"] if t["store_id"] == sheet["store_id"]}
    wanted = [timetable._norm(n["name"]) for n in need]
    merged: dict[str, dict] = {}
    for r in sheet["rows"]:   # 사진 여러 장에 나뉘어 있는 같은 테마는 합친다
        old = merged.setdefault(timetable._norm(r["name"]), {**r, "times": []})
        old["times"] = sorted({*old["times"], *r["times"]})
        old["duration_min"] = old.get("duration_min") or r.get("duration_min")
    st.markdown(f"**🏠 {plain(sheet['name'])}**")
    st.success(sheet["note"])
    with st.form(f"sheet_form_{no}", border=False):
        days = ["*", *sheet_dates()]
        day = st.selectbox("어느 날의 시간표인가요?", days, format_func=lambda d: "여행 날짜 모두" if d == "*" else engine.date_label_ko(d), key=f"sheet_day_{no}")
        st.markdown("**🎫 하고 싶은 테마를 체크해 주세요**")
        rows = []
        for i, (norm, r) in enumerate(merged.items()):
            item = known.get(norm) or {}
            match = any(w and (w in norm or norm in w) for w in wanted)
            with st.container(border=True):
                want = st.checkbox(f"**{plain(r['name'])}** 담기", value=match or len(merged) == 1, key=f"sheet_want_{no}_{i}")
                name = st.text_input("테마 이름", value=item.get("name") or r["name"], key=f"sheet_name_{no}_{i}", max_chars=60, disabled=bool(item))
                minutes = st.number_input("몇 분 테마인가요?", 10, 300, value=r.get("duration_min") or item.get("min"), step=5, key=f"sheet_min_{no}_{i}")
                times = st.text_input("시작 시각", value=", ".join(r["times"]), key=f"sheet_times_{no}_{i}", max_chars=300, placeholder="예: 10:30, 12:00")
            rows.append({"want": want, "id": item.get("id"), "name": item.get("name") or name, "minutes": minutes, "times": times, "genre": r.get("genre") or item.get("genre")})
        share = st.checkbox("그날의 전체 시간표예요. 관리자에게도 보내기 (승인되면 다른 사람도 볼 수 있어요)", key=f"sheet_share_{no}")
        done = st.form_submit_button("🧺 체크한 테마 담기", type="primary", width="stretch")
    if st.button("✖️ 다시 넣기", key="sheet_cancel", type="tertiary"):
        ss.sheet, ss.sheet_no = None, no + 1
        st.rerun()
    if done:
        problem = take_sheet(rows, day, share)
        if problem:
            st.warning(problem)
        else:
            st.rerun()


def take_sheet(rows: list[dict], day: str, share: bool) -> str | None:
    """확인한 시간표를 저장하고 체크한 테마를 담는다. 문제가 있으면 이유를 돌려주고 아무것도 바꾸지 않는다."""
    sheet = ss.sheet
    wanted = [r for r in rows if r["want"]]
    if not wanted:
        return "하고 싶은 테마를 하나 이상 체크해 주세요."
    for r in wanted:
        if not (r["name"] or "").strip() or not timetable.read_times(r["times"])[0]:
            return f"{plain(r['name'] or '체크한 테마')}: 테마 이름과 시작 시각을 적어 주세요."
    # 체크하지 않은 테마는 값이 다 있는 것만 함께 저장해, 나중에 말로 담을 수 있게 한다
    keep = [r for r in rows if r["want"] or (r["minutes"] and (r["name"] or "").strip() and not timetable.read_times(r["times"])[1])]
    store = stores_by_id.get(sheet["store_id"]) or temp_store(sheet["name"], sheet["region"])
    known = [t for t in all_themes if t.get("store_id") == store["id"]]
    problem = save_manual(store, known, keep, day, share)
    if problem:
        return problem
    saved = {timetable._norm(m["name"]): tid for tid, m in ss.manual[store["id"]].items()}
    names = []
    for r in wanted:
        tid = saved[timetable._norm(r["name"])]
        ss.cart.setdefault(tid, {"store_id": store["id"], "name": ss.manual[store["id"]][tid]["name"], "day": None})
        if ss.draft and tid in ss.draft["add"]:
            ss.draft["add"].remove(tid)
        names.append(full_name(ss.cart[tid]["name"], store["name"]))
    got = [timetable._norm(r["name"]) for r in wanted]
    ss.need_sheet = [n for n in ss.need_sheet if not any(timetable._norm(n["name"]) in g or g in timetable._norm(n["name"]) for g in got)]
    ss.sheet, ss.sheet_no, ss.manual_note = None, ss.sheet_no + 1, None
    following = "아래 조건을 확인하고 '맞아요'를 눌러 주세요." if ss.draft else "'이 조건으로 일정 계산하기'를 누르면 바로 짜 드려요. 다른 매장도 있으면 이어서 넣어 주세요." if ss.trip else "언제 가시나요? 날짜와 시간을 적어 주세요. 다른 매장도 있으면 이어서 넣어 주세요."
    say("assistant", f"📷 주신 시간표로 담았어요: {', '.join(names)}\n{following}")
    return None


def start_over() -> None:
    """대화, 조건, 담은 테마, 플랜을 비운다. 이용자가 넣은 시간표는 남겨 다시 넣지 않아도 되게 한다."""
    ss.trip, ss.draft, ss.result, ss.edit_note, ss.job, ss.sheet, ss.detail = (None,) * 7
    ss.cart, ss.chat, ss.pending_texts, ss.need_sheet, ss.open_found = {}, [], [], [], {}
    ss.base_plan, ss.sheet_no = 0, ss.sheet_no + 1
    for key, value in OPT_DEFAULTS.items():
        ss[key] = value


def new_plan_button(key: str) -> None:
    """잘못 눌러 플랜을 잃지 않게 한 번 더 확인한다."""
    with st.popover("🆕 새 일정 짜기"):
        st.markdown("지금 대화와 플랜을 지우고 처음부터 시작할까요?")
        st.caption("직접 넣은 시간표는 남아 있어서, 같은 테마는 이름만 말해도 담을 수 있어요.")
        st.button("🆕 네, 새로 시작할게요", key=key, type="primary", on_click=start_over)


def chat_view() -> None:
    if ss.trip or ss.chat or ss.cart:
        new_plan_button("reset")
    shown = ss.chat[-10:]
    for m in [{"role": "assistant", "text": GREETING}, *shown] if len(ss.chat) <= 10 else shown:
        if m.get("plans"):
            plan_bubbles(m)
        else:
            show_bubble(m["role"], m["text"])
    if ss.job:
        show_bubble("assistant", JOB_TEXT[ss.job["kind"]])
        if ss.job["kind"] not in LATE_JOBS:
            run_job()
    if (ss.result or {}).get("plans") and not ss.draft:
        new_plan_button("reset_after_plan")
    condition_card()
    plans = (ss.result or {}).get("plans") or []
    started = bool(ss.trip or ss.draft)
    with st.form("chat_form", border=False, clear_on_submit=True):
        text = st.text_area(
            "메시지", key="chat_text", max_chars=ai_request.MAX_INPUT, height=68 if started else 100, label_visibility="collapsed",
            placeholder="예: 두 번째 테마 빼고 더 여유 있게 해 줘" if ss.trip else "더하거나 바꿀 것이 있으면 이어서 적어 주세요." if ss.draft else EXAMPLES,
        )
        if len(plans) > 1:
            st.caption(f"✏️ {plans[base_plan(len(plans))]['label']} 기준으로 고칩니다. 다른 플랜을 자세히 보면 기준이 바뀝니다.")
        sent = st.form_submit_button("💬 보내기" if started else "✨ 이대로 일정 짜기", type="secondary" if started else "primary", width="stretch")
        if has_ai_key():
            st.caption("🔒 입력한 내용은 Google AI로 전송되니 개인정보를 적지 마세요. 무료 등급에서는 Google의 서비스 개선에 쓰일 수 있습니다.")
        else:
            st.caption("지금은 AI가 꺼져 있어 날짜, 테마 이름, 인원, 시간처럼 간단한 표현만 읽습니다.")
    if sent and text.strip():
        say("user", text.strip())   # 내 말풍선부터 보여 주고 처리는 다음 실행에서 한다
        ss.job = {"kind": "message", "text": text.strip()}
        st.rerun()
    sheet_panel()
    with st.container(horizontal=True, key="chat_tools"):
        if not started and st.button("🖱️ 직접 고르기", key="open_manual"):
            go("trip")


def store_area(store: dict) -> str:
    """세부 지역. 나눠 둔 세부 지역이 없는 곳에서는 구 이름을 쓴다."""
    return class_of(store)[1] or str(store.get("district") or REST)


def place_text(store: dict) -> str:
    """경기 > 수원"""
    return " > ".join(p for p in class_of(store) if p)


def class_of(store: dict) -> tuple[str, str]:
    return region_tools.classify(store, region_map)


def guess_region(text: str) -> str | None:
    city = timetable.guess_region(text)
    return (region_tools.covered(region_map, city) or city) if city else None


def region_tree() -> dict[str, list[str]]:
    """{지역: [세부 지역]}. 관리자가 등록한 분류에, 매장에 이미 쓰고 있는 이름을 더한다."""
    out = {k: list(dict.fromkeys(region_tools.plain_area(a) for a in v)) for k, v in (dataset.get("regions") or {}).items()}
    for area_of in (lambda x: region_tools.plain_area(x.get("area")), lambda x: region_tools.classify(x, out)[1]):   # 이름 있는 세부 지역을 먼저 모은 뒤, 나머지를 기타로 묶는다
        for x in dataset.get("stores", []):
            areas = out.setdefault(x.get("region") or REST, [])
            if area_of(x) and area_of(x) not in areas:
                areas.append(area_of(x))
    return {k: sorted(v, key=lambda a: a == REST) for k, v in sorted(out.items())}


def map_link(store: dict) -> str:
    """주소와 카카오맵 링크(HTML)."""
    link = booking_link(store.get("kakao_url"), "카카오맵") if store.get("kakao_url") else ""
    return f'📍 {esc(store.get("address") or ("" if link else "주소 미확인"))} {link}'


def stores_in(region: str) -> list[dict]:
    items = [x for x in dataset.get("stores", []) if (x.get("region") or "기타") == region]
    ready = {t.get("store_id") for t in approved_themes}   # 시간표가 있는 매장을 먼저 보여 준다
    return sorted(items, key=lambda x: (not timetable.is_live(x) and x["id"] not in ready, str(x.get("name"))))


def search_view(query: str) -> None:
    """매장, 테마, 동네, 장르 이름으로 찾는다. 띄어 쓴 낱말이 모두 들어 있어야 한다."""
    words = [w for w in (timetable._norm(x) for x in query.split()) if w]
    match = lambda *parts: bool(words) and all(w in timetable._norm(" ".join(str(p or "") for p in parts)) for w in words)  # noqa: E731
    stores = [x for x in dataset.get("stores", []) if match(x.get("name"), x.get("region"), x.get("area"), x.get("district"))]
    themes = [t for t in ai_context()["catalog"] if match(t["name"], t["store"], t["region"], t["area"], t["genre"])]
    shown = {x["id"] for x in stores[:10]}
    themes = [t for t in themes if t["store_id"] not in shown or match(t["name"], t["genre"])]
    if themes:
        st.markdown(f"**🎫 테마 {len(themes)}개**")
    for t in themes[:20]:
        with st.container(horizontal=True, vertical_alignment="center", key=f"row_find_{t['id']}"):
            facts = [x for x in (t["store"], f"⏱️ {t['min']}분" if t.get("min") else "", f"🎭 {t['genre']}" if t.get("genre") else "") if x]
            show_html(f'<span class="es-name">{esc(t["name"])}</span>' + ('<span class="es-in">✅ 담음</span>' if t["id"] in ss.cart else "") + f'<div class="es-sub">{esc(" · ".join(facts))}</div>')
            pick_button(t["id"], t["store_id"], t["name"], "find_")
    if stores:
        st.markdown(f"**🏠 매장 {len(stores)}곳** · 눌러서 테마 보기")
        for store in stores[:10]:
            store_card(store, where=True)
    if not themes and not stores:
        st.info(f"'{plain(query)}'에 맞는 매장이나 테마를 찾지 못했습니다.")
    # 테마 이름은 매장을 한 번 읽어야 알 수 있다. 이용자가 누를 때만 읽는다
    seen = {t["store_id"] for t in ss.known_themes.values()}
    unread = [x["id"] for x in dataset.get("stores", []) if timetable.is_live(x) and x["id"] not in seen and not saved_themes(x["id"])]
    if unread and st.button(f"🔎 아직 읽지 않은 매장 {min(len(unread), 10)}곳에서도 찾기", key="search_more"):
        with st.spinner("🔄 매장 예약 페이지를 읽는 중입니다"):
            for sid, (items, _errors) in load_many(unread[:10], trip_dates()[:1]).items():
                remember(sid, items)
        st.rerun()


def step_pick() -> None:
    back_to_chat()
    st.subheader("➕ 테마 추가하기")
    query = st.text_input("🔎 검색", key="pick_query", max_chars=40, placeholder="매장, 테마, 동네, 장르 이름")
    if query.strip():
        search_view(query.strip())
        pick_footer()
        return
    if ss.get("next_region"):
        ss.region = ss.pop("next_region")
    if ss.get("region") not in regions:
        ss.region = None
    region = st.pills("📍 지역", regions, key="region")
    if not region:
        st.info("지역을 고르면 매장이 나옵니다.")
    else:
        stores = stores_in(region)
        areas = sorted({store_area(x) for x in stores})
        area = None
        if len(areas) > 1:
            if ss.get("area") not in areas:
                ss.area = None
            area = st.pills("🗺️ 세부 지역 (안 고르면 전체)", areas, key="area")
        st.markdown("**🏠 매장을 눌러 테마를 담으세요**")
        for store in stores:
            if not area or store_area(store) == area:
                store_card(store)
    pick_footer()


def pick_footer() -> None:
    register_store()
    if ss.cart:
        names = ", ".join(full_name(c["name"], (stores_by_id.get(c["store_id"]) or {}).get("name")) for c in ss.cart.values())
        show_html(f'<b>🧺 담은 테마 {len(ss.cart)}개</b><div class="es-sub">{esc(names)}</div>')
        if st.button("✅ 다 골랐어요, 일정 계산하기", type="primary", width="stretch", key="pick_done"):
            ss.draft, ss.job = None, {"kind": "plan"}
            go("chat")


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


def manual_store(name: str, url: str) -> dict:
    """시간표를 읽지 못한 매장. 이름과 지역만 정해 두고 시간표는 직접 입력한다."""
    return {"kind": "manual", "name": name[:60], "base": "", "url": url if re.match(r"https?://", url) else "", "branches": []}


def temp_store(name: str, region: str, address: str = "", url: str = "") -> dict:
    """이번 접속에서만 쓰는 매장."""
    store = {
        "id": "store_" + hashlib.sha256(f"manual|{region}|{timetable._norm(name)}".encode()).hexdigest()[:10],
        "name": name, "region": region, "district": None, "address": address or None, "lat": None, "lng": None, "booking_url": url or None, "sync": None,
    }
    ss.temp_stores[store["id"]] = store
    return store


def add_manual_store(name: str, region: str, address: str, url: str) -> None:
    store = temp_store(name, region, address, url)
    ss.lookup = None
    ss.lookup_note = ("success", f"🎉 {name}을(를) 추가했습니다. 매장을 열어 시간표를 입력해 주세요.")
    ss.next_region, ss.open_store = region, store["id"]


def lookup_store(query: str) -> None:
    ss.lookup = None
    if ss.counts["lookup"] >= MAX_LOOKUPS:
        ss.lookup_note = ("warning", "이번 접속에서 등록할 수 있는 횟수를 넘었습니다.")
        return
    ss.counts["lookup"] += 1
    flat = re.sub(r"\s", "", query)
    known = [x for x in dataset.get("stores", []) if len(flat) >= 2 and flat in re.sub(r"\s", "", str(x.get("name")))]
    if known:
        ss.lookup_note = ("info", "이미 등록된 매장입니다: " + ", ".join(f"{x['name']} ({place_text(x)})" for x in known[:5]))
        return
    is_url = bool(re.match(r"^(https?://)?[^\s/]+\.[^\s/]{2,}(/\S*)?$", query))
    url = query if is_url else ""
    try:
        if not url:
            url, _ = search_site({"name": query})
            url = url or ""
            if not url:
                save_store_request(query, "")
                ss.lookup = manual_store(query, "")
                ss.lookup_note = ("warning", "이름만으로 공식 홈페이지를 찾지 못해 관리자에게 전달했습니다. 홈페이지 주소를 넣거나, 아래에서 매장을 추가하고 시간표를 직접 입력할 수 있습니다.")
                return
        found = timetable.inspect_url(url)
        if found["kind"] == "text":
            key = ai_key()
            found["themes"] = llm.extract_themes(found["text"], key) if key and len(found["text"]) > 100 else []
            found["branches"] = []
            if not found["themes"]:
                save_store_request(found["name"] if is_url else query, found["url"])
                ss.lookup = manual_store(found["name"] if is_url else query, found["url"])
                ss.lookup_note = ("warning", "이 홈페이지에서는 시간표를 자동으로 읽지 못했습니다. 관리자에게 전달했습니다. 아래에서 매장을 추가하고 시간표를 직접 입력할 수 있습니다.")
                return
        if not is_url:
            found["name"] = query
        ss.lookup = found
        ss.lookup_note = None
    except (timetable.TimetableError, llm.LLMError) as exc:
        saved = save_store_request(query, url if is_url else "")
        ss.lookup = manual_store("" if is_url else query, url if is_url else "")
        ss.lookup_note = ("warning", str(exc) + (" 관리자에게 전달했습니다." if saved else "") + " 아래에서 매장을 추가하고 시간표를 직접 입력할 수 있습니다.")


def add_store(found: dict, branch: dict | None, region: str) -> None:
    name = found["name"] + (f" {branch['name']}" if branch else "")
    is_eve = found["kind"] in timetable.LIVE_KINDS
    link = timetable.make_sync(found, branch["id"] if branch else found.get("branch")) if is_eve else None
    branch_id = link["branch"] if link else ""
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
        "booking_url": timetable.booking_url(link) if link else found["url"],
        "sync": link,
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
    ss.lookup_note = ("success", f"🎉 {store['name']}의 테마 {len(keep)}개를 불러왔습니다. " + ("관리자가 승인하면 모두에게 보입니다." if saved else "지금 일정에만 쓸 수 있습니다."))
    ss.next_region, ss.open_store = region, store["id"]


def register_store() -> None:
    with st.expander("🙋 찾는 매장이 없나요?", expanded=bool(ss.get("lookup") or ss.get("lookup_note"))):
        with st.form("store_form", border=False):
            query = st.text_input("매장 홈페이지 주소 또는 매장 이름", key="store_query", max_chars=300, placeholder="예: https://www.매장주소.com/reservation")
            go = st.form_submit_button("🔎 찾아서 추가")
        st.caption("매장 공식 홈페이지에서 테마와 시간표를 읽어 옵니다. 읽지 못하는 매장은 시간표를 직접 입력하거나 캡처 사진으로 넣을 수 있습니다.")
        if go and query.strip():
            with st.spinner("🔎 매장 홈페이지를 확인하는 중입니다"):
                lookup_store(query.strip())
            st.rerun()
        if ss.get("lookup_note"):
            level, message = ss.lookup_note
            getattr(st, level)(message)
        found = ss.get("lookup")
        if found and found["kind"] == "manual":
            name = st.text_input("매장 이름", value=found["name"], key="manual_store_name", max_chars=60)
            options = region_options
            guess = guess_region(name)
            region = st.selectbox("지역", options, index=options.index(guess) if guess in options else None, placeholder="지역을 골라 주세요", key="manual_store_region")
            address = st.text_input("주소 (선택, 이동시간 계산에 씁니다)", key="manual_store_address", max_chars=100)
            if st.button("✍️ 매장 추가하고 시간표 입력하기", type="primary", key="manual_store_add", disabled=not (name.strip() and region)):
                add_manual_store(name.strip(), region, address.strip(), found["url"])
                st.rerun()
        elif found:
            show_html(f'<b>{esc(found["name"])}</b> <span class="es-sub">{esc(found["base"])}</span>')
            branches = found.get("branches") or []
            branch = None
            if branches:
                ids = [b["id"] for b in branches]
                branch = st.selectbox("지점", branches, index=ids.index(found["branch"]) if found.get("branch") in ids else 0, format_func=lambda b: b["name"], key="lookup_branch")
            options = region_options
            guess = guess_region(f"{branch['name'] if branch else ''} {found['name']}")
            region = st.selectbox("지역", options, index=options.index(guess) if guess in options else None, placeholder="지역을 골라 주세요", key=f"lookup_region_{branch['id'] if branch else ''}")
            if st.button("➕ 이 매장 추가", type="primary", key="store_add", disabled=not region):
                with st.spinner("🔄 시간표를 불러오는 중입니다"):
                    add_store(found, branch, region)
                st.rerun()


# ---------------------------------------------------------------------------
# 계산과 결과
# ---------------------------------------------------------------------------
def run_schedule() -> None:
    ss.plan_no, ss.detail, ss.base_plan = ss.plan_no + 1, None, 0
    days = ss.trip["days"]
    loaded = load_many(list(dict.fromkeys(c["store_id"] for c in ss.cart.values())))
    current = {t["id"]: t for items, _ in loaded.values() for t in items}
    missing = [full_name(c["name"], (stores_by_id.get(c["store_id"]) or {}).get("name")) for tid, c in ss.cart.items() if tid not in current]
    paces = {tid: c.get("pace") or 0 for tid, c in ss.cart.items()}
    busy = {d["date"]: d["busy"] for d in days if d.get("busy")}
    if busy:
        current = {tid: pace.without_busy(t, busy) for tid, t in current.items()}
    current = {tid: pace.shorten(t, paces.get(tid, 0)) for tid, t in current.items()}
    empty = [tid for tid in ss.cart if tid in current and not (current[tid].get("time_slots") or any((current[tid].get("time_slots_by_date") or {}).values()))]
    want_sheet([{"store_id": c["store_id"], "name": c["name"]} for tid, c in ss.cart.items() if tid not in current or tid in empty])
    for tid in empty:   # 시간표가 하나도 없으면 엔진에 넣을 수 없다
        missing.append(full_name(ss.cart[tid]["name"], (stores_by_id.get(ss.cart[tid]["store_id"]) or {}).get("name")) + " (시간표 입력 필요)")
        del current[tid]
    selected = [{"theme_id": tid, "theme": current[tid], "pinned_date": days[c["day"] - 1]["date"] if c["day"] else None} for tid, c in ss.cart.items() if tid in current]
    if not selected:
        ss.result = {"ok": False, "diagnostics": {"reason": "담은 테마의 시간표를 불러오지 못했습니다. " + SHEET_ASK}}
        return
    ds = {**dataset, "themes": list(current.values())}
    resolver = api_clients.build_travel_time_fn(dataset=ds, storage=store_obj, secrets=secrets)
    relaxed = ss.trip["style"] == "relaxed"
    base = dict(
        mode="transit" if ss.opt_mode == "auto" else ss.opt_mode, players=ss.opt_players, time_limit_s=1.5,
        max_plans=5 if relaxed or busy else ss.opt_max_plans,   # 여유로운 일정은 넉넉히 받아 고르게 나눈 것부터 고른다
        prefer_same_store=ss.opt_same_store,
    )
    variants = pace.style_steps(ss.trip["style"], len(selected), len(days))
    # 종료 시각을 비운 날은 이른 마감부터 시도해 필요 이상으로 늦어지지 않게 한다
    open_ended = any(not d["end"] for d in days)
    result: dict = {}
    for per_day, rest, note in variants:
        planner = travel.Planner(resolver, ss.opt_mode, rest)
        for limit in ("23:00", "25:00", "28:00") if open_ended else ("23:00",):
            payload = []
            for d in days:
                start, end = day_window(d)
                if not end:
                    end = limit if engine.parse_clock(limit) - engine.parse_clock(start) >= 60 else "28:00"
                payload.append({"date": d["date"], "earliest": start, "latest": end})
            result = engine.schedule(selected, payload, dataset=ds, options=engine.ScheduleOptions(**base, max_themes_per_day=per_day), travel_time_fn=planner)
            if result.get("ok"):
                break
        if result.get("ok"):
            if relaxed:
                result["plans"], even = pace.balanced_first(result["plans"], 5 if busy else ss.opt_max_plans)
                note = note or ("" if even else "정한 날짜와 시간표 때문에 날짜별 테마 수를 고르게 맞추지는 못했습니다.")
            if note:
                result.setdefault("warnings", []).append("🌿 " + note)
            break
    refs: dict[str, list[str]] = {}
    for plan in result.get("plans") or []:
        plan["_violations"] = engine.validate_plan(plan, ds, travel_time_fn=planner)
        pace.restore(plan, paces, planner.buffer, planner.chosen, busy)
        plan["warnings"] = [*(plan.get("warnings") or []), *(f"🚫 {x}" for x in plan["busy_conflicts"])]
        steps = [frozenset((a["store_id"], b["store_id"])) for d in plan["days"] for a, b in zip(d["themes"], d["themes"][1:]) if a["store_id"] != b["store_id"]]
        plan["_travel_sources"] = sorted({planner.sources[x] for x in steps if x in planner.sources})
        plan["_violations"] += pace.check(plan)
        plan["_style"] = ss.trip["style"]
        plan["_live"] = []
        for d in plan["days"]:
            for b in d["themes"]:
                src = (current[b["theme_id"]].get("slot_source") or {}).get(d["date"], {})
                if src.get("kind") == "live":
                    plan["_live"].append(b["theme_id"])
    if busy and result.get("plans"):   # 비운 시간 앞뒤로 이동까지 되는 플랜을 먼저 보여 준다
        result["plans"] = pace.relabel(sorted(result["plans"], key=lambda p: bool(p["busy_conflicts"]))[: ss.opt_max_plans])
    for s_ in selected:
        for d, src in (s_["theme"].get("slot_source") or {}).items():
            if src["kind"] == "reference":
                refs.setdefault(f"{engine.date_label_ko(d)}은 {engine.date_label_ko(src['source_date'])} 시간표", []).append(s_["theme"]["name"])
    result["_refs"] = sorted(refs)
    if missing:
        result.setdefault("warnings", []).append("시간표를 찾지 못한 테마는 뺐습니다: " + ", ".join(missing) + ". " + SHEET_ASK)
    if any(timetable.is_holiday(date.fromisoformat(d["date"])) for d in days):
        result.setdefault("warnings", []).append("공휴일이 들어 있습니다. 매장이 다른 시간표를 쓸 수 있으니 확인하세요.")
    ss.result = result


# ---------------------------------------------------------------------------
# 화면
# ---------------------------------------------------------------------------
regions = sorted({x.get("region") or "기타" for x in dataset.get("stores", [])})
region_map = region_tree()
# 대구가 '경상 > 대구 동성로'처럼 다른 분류 아래에 있으면 따로 보여 주지 않는다
region_options = list(dict.fromkeys([*region_map, *(h for h in timetable.REGION_HINTS if not region_tools.covered(region_map, h)), "기타"]))
st.markdown(CSS, unsafe_allow_html=True)
st.title("🔐 연방 스케줄러")


def usage() -> None:
    with st.expander("ℹ️ 사용법과 데이터 출처"):
        st.markdown(
            """
- 🏃 **바쁜 일정**: 테마 사이에 이동시간만 두고 이어서 합니다. 🌿 **여유로운 일정**: 같은 매장에서는 이어서 하고, 매장을 옮길 때만 이동시간 외에 30분 이상 더 둡니다. 테마는 날짜별로 고르게 나눕니다.
""" + f"- 🧭 **이동수단 추천**: {travel.AUTO_RULE}" + """
- 🟢 **예약 가능**: 매장 예약 페이지에서 지금 비어 있는 시각입니다. 30분마다 새로 확인합니다.
- 🕒 **같은 요일 기준**: 아직 예약이 열리지 않은 날은 열려 있는 같은 요일의 시간표를 씁니다.
- 📋 **저장된 시간표**: 자동 조회가 안 되는 매장은 사람이 확인해 둔 시간표를 씁니다.
- ✍️ **직접 입력**: 자동 조회가 안 되는 매장은 시간표를 적거나 시간표 화면 캡처를 올려 채울 수 있습니다. 예약이 찼는지는 매장에서 확인하세요.
- 🚫 **비울 시간**: 날짜마다 식사나 다른 약속 시간을 넣으면 그 시간과 겹치는 테마를 잡지 않습니다.
- 🚶 **이동시간**: 직접 확인한 값, 카카오맵 경로, 직선거리 추정 순서로 씁니다. 가까운 거리는 대중교통을 골라도 도보로 표시합니다.
- ⚡ **패기**: 제한시간보다 일찍 끝낼 자신이 있는 테마에만 고르는 선택 사항입니다. 담은 테마를 눌러 정합니다.
- 일정 계산은 AI가 아니라 스케줄링 알고리즘이 합니다. AI는 요청을 읽고 결과를 설명하는 데만 씁니다.
- 매장 공식 예약 페이지만 이용자가 요청할 때 조회하고, 매장의 자동 접근 규칙(robots.txt)을 지킵니다.
"""
        )


# ===========================================================================
# 관리자 화면
# ===========================================================================
def admin_view() -> None:
    if st.button("← 일정 짜기로 돌아가기", key="back_main", type="tertiary"):
        go("chat")
    st.subheader("🔐 관리자")
    admin_pw = str(secrets.get("ADMIN_PASSWORD") or "").strip()
    if not admin_pw or admin_pw == "change-me":
        st.warning(
            "`ADMIN_PASSWORD` secret 이 없거나 예시 값(`change-me`) 그대로라 관리자 화면이 잠겨 있습니다. "
            "로컬은 `.streamlit/secrets.toml`(예시: `.streamlit/secrets.toml.example`), "
            "Streamlit Cloud 는 앱 → **Settings → Secrets** 에 `ADMIN_PASSWORD = \"...\"` 를 추가해 주세요."
        )
    elif not ss.admin_ok:
        st.caption("제보 승인, 매장과 지역 관리, 현황은 관리자만 볼 수 있습니다.")
        entered = st.text_input("관리자 비밀번호", type="password", key="admin_pw_input")
        if st.button("로그인", key="admin_login", type="primary"):
            if hmac.compare_digest(str(entered).encode("utf-8"), admin_pw.encode("utf-8")):
                ss.admin_ok = True
                st.rerun()
            else:
                st.error("비밀번호가 맞지 않습니다.")
    else:
        top1, top2 = st.columns([4, 1])
        top1.success("관리자 인증 완료")
        if top2.button("로그아웃", key="admin_logout"):
            ss.admin_ok = False
            st.rerun()
        if not store_obj.can_review:
            st.warning("저장하려면 `SUPABASE_SERVICE_KEY`(service_role) secret 이 필요합니다.")
        t_review, t_catalog, t_area, t_data, t_eval = st.tabs(["📨 제보", "🏠 매장·테마", "🗺️ 지역", "📦 현황", "🧪 AI 평가"])
        with t_catalog:
            admin_catalog()
        with t_review:
            admin_review()
        with t_area:
            admin_areas()
        with t_data:
            admin_data()
        with t_eval:
            admin_eval()
        if ss.get("eval_run"):   # 화면을 다 그린 뒤 한 문장을 채점하고 다시 그린다
            for _ in range(4):
                st.empty()
            eval_step(ss.eval_run, evaluate.load(), str(secrets.get("GEMINI_MODEL") or "") or ai_client.DEFAULT_MODEL)


EVAL_GAP_S = 4.5   # 무료 등급의 1분당 횟수를 넘지 않게 AI 를 부르는 간격


@st.cache_data(show_spinner=False)
def eval_baseline(version: tuple) -> list[dict]:
    return evaluate.baseline(evaluate.load())


def eval_columns(runs: list[dict]) -> list[dict]:
    """항목별 정확도 비교표. 왼쪽부터 규칙만 → 오래된 평가 → 최근 평가."""
    columns = [("규칙만 (AI 없음)", evaluate.report(eval_baseline(CODE_VERSION)))] + [(f"{r['at'][5:16].replace('-', '/').replace('T', ' ')} {r['memo']}".strip(), r["report"]) for r in runs]
    show = lambda value: {name: value(rep) for name, rep in columns}  # noqa: E731
    none = {"right": 0, "total": 0}
    rows = [{"": "✅ 연습 문장", **show(lambda x: evaluate.percent(x["all"]))}, {"": "🆕 새 문장 10개", **show(lambda x: evaluate.percent(x.get("new") or none))}]
    rows += [{"": f"항목 · {label}", **show(lambda x, k=k: evaluate.percent(x["items"].get(k) or none))} for k, label in evaluate.ITEMS.items()]
    rows += [{"": f"종류 · {k}", **show(lambda x, k=k: evaluate.percent(x["kinds"].get(k) or none))} for k in columns[0][1]["kinds"]]
    ai = lambda text: lambda x: text(x) if x["calls"] else "-"  # noqa: E731
    rows += [
        {"": "⏱️ 응답시간 중간값 / 최대", **show(ai(lambda x: f"{x['seconds']['median']:.1f}초 / {x['seconds']['max']:.1f}초"))},
        {"": "🔢 AI 호출 / 토큰(입력·출력)", **show(ai(lambda x: f"{x['calls']}회 / {x['input']:,}·{x['output']:,}"))},
        {"": "💰 유료였다면 전체 비용", **show(ai(lambda x: f"${x['usd']:.4f}" if x["usd"] is not None else "요금 미확인"))},
        {"": "⚠️ AI 오류", **show(ai(lambda x: f"{x['errors']}건"))},
    ]
    return rows


def admin_eval() -> None:
    """요청 30문장을 실제 AI 에 넣어 보고 정답과 비교한다."""
    data = evaluate.load()
    cases = data["cases"]
    st.markdown(f"**🧪 요청 {len(cases)}문장으로 AI 채점하기**")
    st.caption("쉬운 요청, 여러 조건이 섞인 요청, 모호한 요청, 못 하는 요청, 규칙을 무시하라는 요청이 섞여 있습니다. 정답은 미리 정해 두었고, 채점은 AI가 아니라 코드가 합니다. 연습 문장은 앱을 고칠 때 보고, 새 문장 10개로는 시험 문제에만 맞춘 것이 아닌지 확인합니다. 항목·종류 점수는 연습 문장 기준입니다.")
    model = str(secrets.get("GEMINI_MODEL") or "") or ai_client.DEFAULT_MODEL
    run = ss.get("eval_run")
    if run:
        done = len(run["rows"])
        st.progress(done / len(cases), f"🧪 {done}/{len(cases)}문장 채점 중입니다. 이 화면을 닫지 마세요")
        if st.button("⏹️ 그만하기", key="eval_stop"):
            ss.eval_run = None
            st.rerun()
        for _ in range(8):   # 채점하는 동안 앞 화면의 단추와 표가 흐리게 남지 않게 자리를 비운다
            st.empty()
        return
    if not has_ai_key():
        st.info("`GEMINI_API_KEY` secret 을 넣으면 채점할 수 있습니다.")
    else:
        memo = st.text_input("이번 평가 이름", key="eval_memo", max_chars=20, placeholder="예: 고치기 전")
        st.caption(f"5~8분 걸리고 AI를 60번 안팎으로 씁니다. 앱 전체의 하루 한도({MAX_AI_PER_DAY}번)에 포함됩니다. 모델: {model}")
        if st.button("▶️ 평가 시작", key="eval_start", type="primary", width="stretch"):
            ss.eval_run = {"memo": memo.strip(), "rows": [], "next_at": 0.0}
            st.rerun()
    if ss.get("eval_note"):
        st.warning(ss.eval_note)
    try:
        runs = store_obj.evals()
    except storage_mod.StorageError as exc:
        st.warning(str(exc))
        runs = []
    if ss.get("eval_last") and all(r["at"] != ss.eval_last["at"] for r in runs):   # 저장하지 못한 결과도 이번 접속에서는 볼 수 있다
        runs.append(ss.eval_last)
    table = eval_columns(runs[-3:])
    st.dataframe(table, hide_index=True, width="stretch", height=35 * (len(table) + 1) + 3)
    if not runs:
        st.caption("아직 AI로 채점한 기록이 없습니다. '규칙만'은 AI 없이 간단한 규칙으로 읽었을 때의 점수입니다.")
        return
    last = runs[-1]
    texts = {c["id"]: c["text"] for c in cases}
    wrong = [r for r in last["rows"] if not r["ok"]]
    with st.expander(f"🔎 최근 평가에서 틀린 문장 {len(wrong)}개", expanded=bool(wrong)):
        for r in wrong:
            why = "AI 오류: " + r["error"] if r["error"] else "틀린 항목: " + ", ".join(evaluate.ITEMS[k] for k, good in r["items"].items() if not good)
            st.markdown(f"**{r['id']}. {plain(texts.get(r['id'], ''))}** · {plain(why)}")
            st.code(r["got"], language=None, wrap_lines=True)
    st.download_button("⬇️ 최근 평가 결과 내려받기", json.dumps(last, ensure_ascii=False, indent=1), file_name="ai-eval.json", mime="application/json", key="eval_download")
    st.caption("개선할 때는 이 파일을 Claude에게 보내 주세요. 개인정보나 키는 들어 있지 않습니다.")


def eval_step(run: dict, data: dict, model: str) -> None:
    """한 문장을 채점하고 화면을 다시 그린다. 끝나면 결과를 저장한다."""
    clock.sleep(max(0.0, min(run["next_at"] - clock.time(), 30)))
    begin = clock.time()
    row = evaluate.run_case(data["cases"][len(run["rows"])], data, str(secrets["GEMINI_API_KEY"]).strip(), model, lambda: ai_limit().take(today_kst()))
    if row["error"] in ("quota", "limit", "auth", "no_key"):   # 계속해도 같은 오류가 난다
        ss.eval_run = None
        ss.eval_note = {"quota": "AI 무료 사용량이 차서 멈췄습니다. 몇 분 뒤나 내일 다시 해 주세요.", "limit": "오늘 앱 전체의 AI 사용 횟수를 다 써서 멈췄습니다. 내일 다시 해 주세요."}.get(row["error"], "AI 키나 모델 설정에 문제가 있어 멈췄습니다.")
        st.rerun()
    rows = [*run["rows"], row]
    ss.eval_run = {**run, "rows": rows, "next_at": begin + EVAL_GAP_S * max(row["calls"], 1)}
    if len(rows) == len(data["cases"]):
        result = {"at": datetime.now(engine.KST).isoformat(timespec="seconds"), "memo": run["memo"], "model": model, "prompt": evaluate.version(), "report": evaluate.report(rows, model), "rows": rows}
        ss.eval_run, ss.eval_last, ss.eval_note = None, result, None
        try:
            store_obj.save_eval(result)
        except storage_mod.StorageError as exc:
            ss.eval_note = f"{exc} 새로고침하면 사라지니 결과를 내려받아 두세요."
    st.rerun()


def read_price_table(text: str) -> tuple[dict[str, int], bool]:
    """'2인 158,000 / 3인 195,000' → ({"2": 158000, "3": 195000}, 모두 읽었는지)"""
    found = {}
    pattern = r"(\d{1,2})\s?(?:인|명)\s?[:=]?\s?(\d{1,3}(?:,\d{3})+|\d{4,7})\s?원?"
    for m in re.finditer(pattern, text or ""):
        found[m.group(1)] = int(m.group(2).replace(",", ""))
    return found, not re.sub(r"[\s,/·]", "", re.sub(pattern, "", text or ""))


def missing_info(theme: dict) -> list[str]:
    return [n for n, bad in (("가격", price_text(theme) == "가격 미확인"), ("오픈 시각", bool(theme.get("open_rule_unknown")))) if bad]


def save_or_warn(action, message: str) -> bool:
    """저장하고 화면을 다시 그린다. 실패하면 이유를 보여 준다."""
    try:
        action()
    except (storage_mod.StorageError, KeyError, ValueError) as exc:
        st.error(str(exc))
        return False
    ss.flash, ss.result = message, None
    st.rerun()
    return True


def admin_catalog() -> None:
    """매장과 테마 목록. 지역으로 좁히거나 검색하고, 매장 이름을 누르면 고칠 수 있다."""
    official = [t for t in store_obj.dataset().get("themes", []) if t.get("status", "approved") == "approved"]
    by_store: dict[str, list[dict]] = {}
    for t in official:
        by_store.setdefault(t.get("store_id"), []).append(t)
    todo = {sid: sum(1 for t in items if missing_info(t) and not t.get("hidden")) for sid, items in by_store.items()}
    query = st.text_input("🔎 매장이나 테마 검색", key="catalog_query", max_chars=40, placeholder="예: 홍대, 지구별, 잉카")
    region = st.pills("📍 지역 (안 고르면 전체)", list(region_map), key="catalog_region")
    area = None
    if region:
        used = {class_of(x)[1] for x in dataset.get("stores", []) if class_of(x)[0] == region}
        areas = [a for a in region_map[region] if a in used]
        if len(areas) > 1:
            area = st.pills("🗺️ 세부 지역 (안 고르면 전체)", areas, key=f"catalog_area_{region}")
    only_todo = st.toggle("✏️ 가격이나 오픈 시각이 빈 매장만", key="catalog_todo")
    words = [timetable._norm(w) for w in query.split() if timetable._norm(w)]
    stores = []
    for x in sorted((x for x in dataset.get("stores", []) if x["id"] not in ss.temp_stores), key=lambda x: (str(x.get("region")), store_area(x), str(x.get("name")))):
        text = timetable._norm(" ".join([str(x.get("name")), str(x.get("region")), store_area(x), *(str(t.get("name")) for t in by_store.get(x["id"], []))]))
        if (not region or (x.get("region") or "기타") == region) and (area is None or class_of(x)[1] == area) and all(w in text for w in words) and (not only_todo or todo.get(x["id"])):
            stores.append(x)
    bulk_sites(stores)
    bulk_load(stores, by_store)
    st.markdown(f"**🏠 매장 {len(stores)}곳** · 이름을 누르면 고칠 수 있어요")
    if not stores:
        st.info("조건에 맞는 매장이 없습니다.")
    for x in stores[:80]:
        sid, items = x["id"], by_store.get(x["id"], [])
        opened = ss.get("catalog_open") == sid
        facts = [place_text(x), "🔄 자동" if timetable.is_live(x) else "✍️ 직접", f"테마 {len(items)}개"] + ([f"✏️ 채울 것 {todo[sid]}개"] if todo.get(sid) else [])
        if st.button(f"{'🔽' if opened else '🏠'} **{plain(x['name'])}**  \n{plain(' · '.join(facts))}", key=f"cat_{sid}", width="stretch"):
            ss.catalog_open = None if opened else sid
            st.rerun()
        if opened:
            with st.container(border=True, key="store_detail"):
                catalog_detail(x, sorted(items, key=lambda t: (bool(t.get("hidden")), str(t.get("name")))))
    if len(stores) > 80:
        st.caption("앞의 80곳만 보입니다. 지역을 고르거나 검색해 주세요.")


def catalog_detail(store: dict, themes: list[dict]) -> None:
    sid = store["id"]
    catalog_store_form(store)
    st.markdown(f"#### 🎫 테마 {len(themes)}개")
    if timetable.is_live(store):
        if st.button("🔄 예약 페이지에서 새 테마 불러오기", key=f"catalog_load_{sid}"):
            with st.spinner("🔄 예약 페이지를 읽는 중입니다"):
                _, errors = load_many([sid], [today_kst() + timedelta(days=i) for i in (3, 7)]).get(sid, ([], []))
            ss.flash = errors[0] if errors else "예약 페이지를 다시 읽었습니다."
            st.rerun()
        st.caption("시간표, 소요시간, 장르는 예약 페이지에서 읽은 값을 먼저 씁니다. 페이지에 없는 가격과 오픈 시각을 채워 주세요.")
    if themes:
        catalog_theme_form(store, themes)
    else:
        if sid.startswith("store_") and st.button("🗑️ 이 매장 삭제", key=f"cat_remove_{sid}", type="tertiary", help="잘못 등록한 매장을 목록에서 뺍니다. 테마가 없는 매장만 지울 수 있습니다."):
            save_or_warn(lambda: store_obj.remove_store(sid), f"{store['name']}을(를) 삭제했습니다.")
        st.info("아직 테마가 없습니다. 아래에서 추가해 주세요.")
    theme_adder(store, themes)


ADD_COLUMNS = {"테마": "name", "소요(분)": "duration_min", "시작 시각": "times", "1인 가격": "price", "장르": "genre", "최소": "min_players", "최대": "max_players"}


def read_into_table(sid: str, read) -> None:
    """AI 로 읽은 테마를 표에 채운다. 저장은 관리자가 확인한 뒤에 한다."""
    key = ai_key()
    if not key:
        ss.add_note = (sid, "warning", "오늘 앱 전체의 AI 사용 횟수를 다 썼습니다. 표에 직접 적어 주세요.")
        return
    try:
        rows = read(key, str(secrets.get("GEMINI_MODEL") or "") or None)
    except (ai_client.AIError, timetable.TimetableError) as exc:
        ss.add_note = (sid, "warning", str(exc))
        return
    if not rows:
        ss.add_note = (sid, "warning", "테마를 찾지 못했습니다. 시간표가 보이는 화면을 캡처해 올리거나 표에 직접 적어 주세요.")
        return
    known = {timetable._norm(r["name"]): r for r in ss.add_rows.get(sid, [])}
    for r in rows:   # 여러 번 읽으면 합친다(테마 페이지 + 시간표 사진)
        old = known.get(timetable._norm(r["name"])) or {}
        known[timetable._norm(r["name"])] = {**old, **{k: v for k, v in r.items() if v not in (None, "", [])}, "times": sorted({*old.get("times", []), *r["times"]})}
    ss.add_rows = {**ss.add_rows, sid: list(known.values())}
    ss.table_version = ss.get("table_version", 0) + 1
    lack = sum(1 for r in known.values() if not r["times"])
    ss.add_note = (sid, "success", f"테마 {len(rows)}개를 읽었습니다. 표에서 확인하고 저장해 주세요." + (f" 시작 시각을 찾지 못한 테마가 {lack}개 있습니다. 시간표 화면을 캡처해 올리면 채워집니다." if lack else ""))


def theme_adder(store: dict, themes: list[dict]) -> None:
    sid, url = store["id"], str(store.get("booking_url") or "")
    ss.setdefault("add_rows", {})
    note = ss.get("add_note")
    with st.expander("➕ 테마 추가", expanded=not themes or sid in ss.add_rows or bool(note and note[0] == sid)):
        naver = timetable.is_naver(url) if url else False
        if naver:
            st.info("🟢 네이버 예약으로 운영하는 매장입니다. 네이버는 약관에서 자동 수집을 금지해 앱이 링크를 읽을 수 없습니다. 링크를 열어 테마와 시간이 보이는 화면을 캡처해 올리거나, 글을 복사해 붙여 넣어 주세요.")
        if has_ai_key():
            if url and not naver and not timetable.is_live(store) and st.button("🌐 공식 사이트에서 테마와 시간표 읽기", key=f"add_site_{sid}", type="primary"):
                with st.spinner("🌐 사이트를 읽는 중입니다"):
                    read_into_table(sid, lambda key, model: site_reader.read(url, key, model))
                st.rerun()
            files = st.file_uploader(f"📷 시간표 화면 캡처 ({MAX_SHOTS}장까지)", type=["png", "jpg", "jpeg", "webp"], accept_multiple_files=True, max_upload_size=8, key=f"add_photo_{sid}_{ss.get('table_version', 0)}")
            if files and st.button(f"📷 사진 {min(len(files), MAX_SHOTS)}장 읽기", key=f"add_photo_read_{sid}"):
                with st.spinner("📷 사진을 읽는 중입니다"):
                    for file in files[:MAX_SHOTS]:
                        read_into_table(sid, lambda key, model, file=file: [{**r, "times": sorted({*r["times"], *r["closed"]})} for r in read_photo.read(file.getvalue(), key, model)])
                st.rerun()
            pasted = st.text_area("📝 글 붙여넣기", key=f"add_text_{sid}_{ss.get('table_version', 0)}", max_chars=8000, height=80, placeholder="예약 페이지에서 테마와 시간이 적힌 글을 복사해 넣어 주세요")
            if pasted.strip() and st.button("📝 글에서 읽기", key=f"add_text_read_{sid}"):
                with st.spinner("📝 글을 읽는 중입니다"):
                    read_into_table(sid, lambda key, model: site_reader.read_text(pasted, key, model))
                st.rerun()
            st.caption("🔒 사진과 글은 Google AI로 전송됩니다. 이름이나 전화번호는 가리고 올려 주세요.")
        if note and note[0] == sid:
            getattr(st, note[1])(note[2])
        rows = [{k: ", ".join(r.get("times") or []) if v == "times" else r.get(v) for k, v in ADD_COLUMNS.items()} for r in ss.add_rows.get(sid, [])] or [dict.fromkeys(ADD_COLUMNS)]
        number = st.column_config.NumberColumn
        text = st.column_config.TextColumn
        rows = st.data_editor(
            rows, key=f"add_table_{sid}_{ss.get('table_version', 0)}", hide_index=True, width="stretch", num_rows="dynamic",
            column_config={
                "테마": text(max_chars=60, pinned=True), "소요(분)": number(min_value=10, max_value=300, step=1), "시작 시각": text(max_chars=300, width="medium", help="예: 10:30, 12:00, 오후 1시 30분"),
                "1인 가격": number(min_value=0, max_value=500000, step=100, format="localized"), "장르": text(max_chars=40), "최소": number(min_value=1, max_value=20, step=1), "최대": number(min_value=1, max_value=20, step=1),
            },
        )
        st.caption("테마 이름, 소요시간, 시작 시각은 꼭 있어야 합니다. 칸을 두 번 눌러 고치고, 맨 아래 빈 줄에 더 적을 수 있습니다.")
        if st.button("💾 테마 저장", key=f"add_save_{sid}", type="primary", width="stretch"):
            save_new_themes(store, themes, rows)


def save_new_themes(store: dict, themes: list[dict], rows: list[dict]) -> None:
    sid, known, new = store["id"], {timetable._norm(t["name"]): t for t in themes}, []
    for r in rows:
        v = {field: cell(r.get(column)) for column, field in ADD_COLUMNS.items()}
        name = re.sub(r"\s+", " ", str(v["name"] or "")).strip()[:60]
        if not name:
            if any(v.values()):
                st.warning("테마 이름이 빈 줄이 있습니다.")
                return
            continue
        times, bad = timetable.read_times(str(v["times"] or ""))
        if bad or not times:
            st.warning(f"{plain(name)}: 시작 시각을 '10:30, 12:00'처럼 적어 주세요. 이 테마가 필요 없으면 줄을 지워 주세요.")
            return
        if not v["duration_min"]:
            st.warning(f"{plain(name)}: 몇 분짜리 테마인지 적어 주세요.")
            return
        old = known.get(timetable._norm(name))   # 이미 있는 테마는 적은 칸만 새 값으로 바꾼다
        theme = {**(old or timetable.blank_theme(store, name)), "time_slots": times, "duration_min": int(v["duration_min"]), "checked_at": today_kst().isoformat(), "store": store, "status": "approved"}
        for field in ("genre", "min_players", "max_players"):
            if v[field]:
                theme[field] = str(v[field]).strip()[:40] if field == "genre" else int(v[field])
        if v["price"]:
            theme |= {"price_per_person": int(v["price"]), "price_unknown": False}
        if theme.get("min_players") and theme.get("max_players") and theme["min_players"] > theme["max_players"]:
            st.warning(f"{plain(name)}: 최소 인원이 최대 인원보다 많습니다.")
            return
        new.append(theme)
    if not new:
        st.warning("저장할 테마가 없습니다. 표에 테마 이름과 시작 시각을 적어 주세요.")
        return

    def save() -> None:
        for t in new:
            store_obj.upsert_theme(t)
        ss.add_rows = {k: v for k, v in ss.add_rows.items() if k != sid}
        ss.add_note = None
        ss.table_version = ss.get("table_version", 0) + 1

    save_or_warn(save, f"테마 {len(new)}개를 저장했습니다. 가격과 오픈 시각은 위 표에서 고칠 수 있습니다.")


def read_site(url: str) -> tuple[dict | None, str | None]:
    """예약 사이트를 열어 시간표를 자동으로 읽을 수 있는지 본다. (조회 정보, 문제)"""
    try:
        return timetable.inspect_url(url), None
    except timetable.TimetableError as exc:
        return None, str(exc)


def kakao_key() -> str:
    return str(secrets.get("KAKAO_REST_API_KEY") or "").strip()


def known_sites() -> dict[str, str]:
    """이미 사이트를 아는 브랜드 {상호: 주소}. 같은 브랜드의 다른 지점은 검색하지 않아도 된다."""
    out = {}
    for x in dataset.get("stores", []):
        url = x["sync"]["base"] if timetable.is_live(x) else str(x.get("booking_url") or "")
        if x["id"] not in ss.temp_stores and url.startswith("http") and not sites.host_in(url, sites.NOT_OFFICIAL):
            out[sites.brand_of(x)] = url
    return out


def search_site(store: dict) -> tuple[str | None, tuple[str, str]]:
    """매장 하나의 공식 사이트. (주소, 보여 줄 안내)"""
    if not str(store.get("name") or "").strip():
        return None, ("warning", "매장 이름을 먼저 적어 주세요.")
    if not kakao_key():
        return None, ("warning", "`KAKAO_REST_API_KEY` secret 을 넣으면 쓸 수 있습니다.")
    try:
        hit = sites.find(store, api_clients.KakaoLocalClient(kakao_key()).search_web, known_sites())
    except api_clients.KakaoApiError as exc:
        print(f"[kakao] 웹 검색 실패: {str(exc)[:40]}")
        return None, ("warning", "카카오 웹 검색이 되지 않았습니다. 잠시 뒤 다시 해 주세요.")
    if not hit:
        return None, ("warning", "공식 사이트를 찾지 못했습니다. 직접 찾아 넣어 주세요.")
    return hit["url"], ("success", f"🌐 '{plain(hit['title'])}' 사이트를 찾았습니다. 맞는 매장인지 열어 보고 저장해 주세요.")


MAX_FIND = 30   # 한 번에 찾아볼 매장 수


def load_new_themes(store: dict) -> int:
    """자동 조회가 되는 매장의 테마를 목록에 넣는다. 실패해도 매장 저장은 그대로 둔다."""
    try:
        items, _ = timetable.load_store(store, saved_themes(store["id"]), [today_kst() + timedelta(days=i) for i in (3, 7)], today_kst())
        return store_obj.record_themes(timetable.to_record(items))
    except Exception as exc:  # noqa: BLE001
        print(f"[app] 테마 불러오기 실패: {type(exc).__name__}")
        return 0


def bulk_sites(stores: list[dict]) -> None:
    """공식 사이트가 없는 매장들의 사이트를 한꺼번에 찾고, 확인한 것만 저장한다."""
    empty = [x for x in stores if not x.get("booking_url")]
    if not empty or not kakao_key():
        return
    hits: dict = ss.setdefault("site_hits", {})
    todo = [x for x in empty if x["id"] not in hits]
    with st.expander(f"🌐 공식 사이트 자동으로 찾기 · 사이트 없는 매장 {len(empty)}곳", expanded=any(x["id"] in hits for x in empty)):
        st.caption("**사이트 제목에 매장 이름이 있는 곳만** 가져옵니다. 여러 매장을 모아 둔 예약·후기 사이트는 뺍니다. 같은 브랜드의 지점은 한 사이트를 함께 씁니다. 한 지점의 사이트를 직접 저장해 두면 나머지 지점은 그 사이트로 채웁니다.")
        label = f"🌐 {min(len(todo), MAX_FIND)}곳 찾기" + (f" (남은 매장 {len(todo)}곳)" if len(todo) > MAX_FIND else "") if todo else "🔄 못 찾은 매장 다시 찾기"
        if (todo or any(not hits.get(x["id"]) for x in empty)) and st.button(label, key="site_find_all", type="primary" if todo else "secondary"):
            batch = (todo or [x for x in empty if not hits.get(x["id"])])[:MAX_FIND]
            client, known = api_clients.KakaoLocalClient(kakao_key()), known_sites()
            with st.spinner(f"🌐 매장 {len(batch)}곳의 사이트를 찾는 중입니다. 1분쯤 걸릴 수 있습니다"):
                try:
                    found = sites.find_all(batch, client.search_web, known)
                    ss.site_hits = {**hits, **{x["id"]: h for x, h in zip(batch, found)}}
                except api_clients.KakaoApiError as exc:
                    print(f"[kakao] 웹 검색 실패: {str(exc)[:40]}")
                    st.error("카카오 웹 검색이 되지 않았습니다. 잠시 뒤 다시 해 주세요.")
                    return
            ss.table_version = ss.get("table_version", 0) + 1
            st.rerun()
        ready = [x for x in empty if hits.get(x["id"])]
        missed = [x["name"] for x in empty if x["id"] in hits and not hits[x["id"]]]
        if ready:
            rows = st.data_editor(
                [{"저장": hits[x["id"]]["sure"], "매장": x["name"], "찾은 사이트": hits[x["id"]]["url"], "사이트 제목": hits[x["id"]]["title"], "시간표": "🔄 자동" if hits[x["id"]]["sync"] else "✍️ 읽기 필요"} for x in ready],
                key=f"site_table_{ss.get('table_version', 0)}", hide_index=True, width="stretch", num_rows="fixed", disabled=["매장", "사이트 제목", "시간표"],
                column_config={"저장": st.column_config.CheckboxColumn(width="small"), "찾은 사이트": st.column_config.LinkColumn(max_chars=200)},
            )
            st.caption("제목이 확실히 맞는 곳만 미리 체크했습니다. 링크를 열어 확인하고 저장하세요.")
            chosen = [(x, r) for x, r in zip(ready, rows) if cell(r["저장"]) and re.match(r"https?://", str(cell(r["찾은 사이트"]) or ""))]
            if st.button(f"💾 선택한 {len(chosen)}곳 저장", key="site_save_all", type="primary", width="stretch", disabled=not chosen):
                infos = {}
                for x, r in chosen:
                    hit = hits[x["id"]]
                    infos[x["id"]] = {"booking_url": r["찾은 사이트"], **({"sync": hit["sync"]} if hit["sync"] and r["찾은 사이트"] == hit["url"] else {})}

                def save() -> None:
                    store_obj.save_stores_info(infos)
                    live = [{**x, **infos[x["id"]]} for x, _ in chosen if infos[x["id"]].get("sync")]
                    with st.spinner("🔄 시간표를 자동으로 읽을 수 있는 매장의 테마를 불러오는 중입니다"):
                        for x in live:
                            load_new_themes(x)
                    ss.table_version = ss.get("table_version", 0) + 1

                save_or_warn(save, f"매장 {len(infos)}곳의 사이트를 저장했습니다.")
        if missed:
            st.caption(f"못 찾은 매장 {len(missed)}곳: " + ", ".join(plain(n) for n in missed[:15]) + (" 등" if len(missed) > 15 else ""))


MAX_LOAD, MAX_AI_LOAD = 40, 10   # 한 번 눌러서 읽을 매장 수(자동 / AI)


def connect(store: dict) -> dict:
    """매장 하나의 예약 시스템을 알아내고 테마를 읽는다. 저장은 하지 않는다. {"state", "text", "sync", "themes", "rows", "branches"}"""
    out: dict = {"state": "fail", "text": "", "sync": None, "themes": [], "rows": [], "branches": []}
    try:
        if not timetable.is_live(store):
            found = timetable.inspect_url(store["booking_url"])
            if found["kind"] not in timetable.LIVE_KINDS:
                return {**out, "state": "ai", "text": "자동으로 읽을 수 없는 사이트"}
            branch = found["branch"] or (sites.pick_branch(store["name"], found["branches"]) if found["branches"] else "")
            if branch is None:
                return {**out, "state": "branch", "text": "지점을 골라 주세요", "branches": [{"name": b["name"], "sync": timetable.make_sync(found, b["id"])} for b in found["branches"]]}
            out["sync"] = timetable.make_sync(found, branch)
            store = {**store, "sync": out["sync"], "booking_url": timetable.booking_url(out["sync"])}
        saved, days = saved_themes(store["id"]), [today_kst() + timedelta(days=i) for i in (3, 5)]   # 평일과 주말의 시간표가 다를 수 있다
        themes, errors = timetable.load_store(store, saved, days, today_kst())
        out["themes"], out["rows"] = timetable.to_record(themes), timetable.without_minutes(store, saved, days, today_kst())
        if out["themes"] or out["rows"]:
            return {**out, "state": "ok", "text": f"테마 {len(out['themes'])}개" + (f", 몇 분인지 적을 테마 {len(out['rows'])}개" if out["rows"] else "")}
        return {**out, "text": errors[0] if errors else "열린 시간표가 없습니다."}
    except timetable.TimetableError as exc:
        return {**out, "text": str(exc)}
    except Exception as exc:  # noqa: BLE001 - 매장 한 곳의 문제로 나머지를 멈추지 않는다
        print(f"[app] 매장 불러오기 실패: {type(exc).__name__}: {exc}")
        return {**out, "text": "사이트를 읽지 못했습니다."}


def bulk_load(stores: list[dict], by_store: dict[str, list[dict]]) -> None:
    """등록된 매장의 테마와 시간표를 한꺼번에 불러온다."""
    ready = [x for x in stores if x.get("booking_url") and not by_store.get(x["id"])]   # 테마가 아직 없는 매장
    done: dict = ss.setdefault("load_hits", {})
    if not ready and not done and not ss.get("load_rows"):
        return
    todo = [x for x in ready if x["id"] not in done and not timetable.is_naver(x["booking_url"])]
    naver = [x for x in ready if timetable.is_naver(x["booking_url"])]
    bare = sum(1 for x in stores if not x.get("booking_url") and not by_store.get(x["id"]))
    with st.expander(f"📥 테마·시간표 한꺼번에 불러오기 · 테마 없는 매장 {len(ready) + bare}곳", expanded=bool(done or ss.get("load_rows"))):
        st.caption("공식 사이트가 저장된 매장을 차례로 열어 봅니다. 앱이 아는 예약 시스템이면 테마를 바로 넣고, 그 뒤로는 날짜마다 시간표를 자동으로 읽습니다. AI 사용량은 들지 않습니다." + (f" 사이트가 없는 매장 {bare}곳은 위에서 사이트를 먼저 찾아 저장하세요." if bare else ""))
        if todo and st.button(f"📥 {min(len(todo), MAX_LOAD)}곳 불러오기" + (f" (남은 매장 {len(todo)}곳)" if len(todo) > MAX_LOAD else ""), key="load_all", type="primary", width="stretch"):
            batch, hits = todo[:MAX_LOAD], {}
            bar = st.progress(0.0, "📥 매장 사이트를 읽는 중입니다")
            with ThreadPoolExecutor(max_workers=6) as pool:
                jobs = {pool.submit(connect, x): x["id"] for x in batch}
                for i, job in enumerate(as_completed(jobs), 1):
                    hits[jobs[job]] = job.result()
                    bar.progress(i / len(batch), f"📥 {i}/{len(batch)}곳을 읽었습니다")
            keep_loaded(hits)
        if naver:
            st.caption(f"🟢 네이버 예약 매장 {len(naver)}곳은 자동으로 읽을 수 없습니다. 매장을 열어 시간표 화면을 캡처해 주세요: " + ", ".join(plain(x["name"]) for x in naver[:10]))
        names = {x["id"]: x for x in dataset.get("stores", [])}
        groups = {k: [sid for sid, h in done.items() if h["state"] == k and sid in names] for k in ("ok", "branch", "ai", "fail")}
        if groups["ok"]:
            st.success(f"✅ 자동 연결 {len(groups['ok'])}곳: " + ", ".join(f"{plain(names[s]['name'])}({done[s]['text']})" for s in groups["ok"][:20]) + (" 등" if len(groups["ok"]) > 20 else ""))
        for sid in groups["branch"][:10]:
            options = done[sid]["branches"]
            pick = st.selectbox(f"📍 {names[sid]['name']}: 어느 지점인가요?", range(len(options)), index=None, format_func=lambda i, o=options: o[i]["name"], placeholder="지점을 골라 주세요", key=f"load_branch_{sid}")
            if pick is not None and st.button("📥 이 지점으로 불러오기", key=f"load_branch_go_{sid}"):
                sync = options[pick]["sync"]
                hit = connect({**names[sid], "sync": sync, "booking_url": timetable.booking_url(sync)})
                keep_loaded({sid: {**hit, "sync": sync}})
        if groups["ai"]:
            waiting = [s for s in groups["ai"] if not done[s].get("asked")]
            st.markdown(f"**🤖 앱이 모르는 예약 시스템 {len(groups['ai'])}곳**: " + ", ".join(plain(names[s]["name"]) for s in groups["ai"][:20]))
            if waiting and has_ai_key() and st.button(f"🤖 {min(len(waiting), MAX_AI_LOAD)}곳은 AI로 사이트 글 읽어 보기", key="load_ai", help="매장마다 AI를 한 번씩 씁니다. 읽은 값은 아래 표에서 확인하고 저장해야 쓰입니다."):
                read_sites([names[s] for s in waiting[:MAX_AI_LOAD]])
            st.caption("AI로도 못 읽으면 매장을 열어 시간표 화면을 캡처해 주세요.")
        if groups["fail"]:
            st.caption(f"⚠️ 못 읽은 매장 {len(groups['fail'])}곳: " + ", ".join(f"{plain(names[s]['name'])}({plain(done[s]['text'])})" for s in groups["fail"][:15]))
        if done and st.button("🔄 못 읽은 매장 다시 하기", key="load_reset", type="tertiary"):
            ss.load_hits = {s: h for s, h in done.items() if h["state"] == "ok"}
            st.rerun()
        loaded_table(names)


def keep_loaded(hits: dict[str, dict]) -> None:
    """읽은 결과를 저장한다. 소요시간이 없는 테마는 표에서 채운 뒤 저장한다."""
    infos = {sid: {"sync": h["sync"], "booking_url": timetable.booking_url(h["sync"])} for sid, h in hits.items() if h["sync"]}
    themes = [t for h in hits.values() for t in h["themes"]]

    def save() -> None:
        if infos:
            store_obj.save_stores_info(infos)
        store_obj.record_themes(themes)
        ss.load_hits = {**ss.load_hits, **{sid: {k: h[k] for k in ("state", "text", "branches")} for sid, h in hits.items()}}
        ss.load_rows = {**ss.get("load_rows", {}), **{sid: h["rows"] for sid, h in hits.items() if h["rows"]}}
        ss.table_version = ss.get("table_version", 0) + 1

    ok = sum(h["state"] == "ok" for h in hits.values())
    save_or_warn(save, f"매장 {ok}곳에서 테마 {len(themes)}개를 불러왔습니다.")


def read_sites(items: list[dict]) -> None:
    rows, asked = {}, {}
    bar = st.progress(0.0, "🤖 사이트 글을 읽는 중입니다")
    for i, x in enumerate(items, 1):
        key = ai_key()
        if not key:
            st.warning("오늘 앱 전체의 AI 사용 횟수를 다 썼습니다.")
            break
        try:
            found = site_reader.read(x["booking_url"], key, str(secrets.get("GEMINI_MODEL") or "") or None)
        except (ai_client.AIError, timetable.TimetableError) as exc:
            print(f"[app] AI 사이트 읽기 실패: {str(exc)[:60]}")
            found = []
        found = [r for r in found if r["times"]]   # 시각이 없으면 일정에 쓸 수 없다
        asked[x["id"]] = {**ss.load_hits[x["id"]], "asked": True, **({} if found else {"state": "fail", "text": "AI로도 시간표를 찾지 못했습니다"})}
        if found:
            rows[x["id"]] = found
        bar.progress(i / len(items), f"🤖 {i}/{len(items)}곳을 읽었습니다")
    ss.load_hits, ss.load_rows = {**ss.load_hits, **asked}, {**ss.get("load_rows", {}), **rows}
    ss.table_version = ss.get("table_version", 0) + 1
    st.rerun()


def loaded_table(names: dict[str, dict]) -> None:
    """확인이 필요한 테마들. 몇 분인지 적고 체크한 것만 저장한다."""
    flat = [(names[sid], r) for sid, rows in ss.get("load_rows", {}).items() if sid in names for r in rows]
    if not flat:
        return
    st.markdown(f"**✏️ 확인이 필요한 테마 {len(flat)}개** · 소요시간을 채우고 저장하세요")
    table = st.data_editor(
        [{"저장": True, "매장": x["name"], "테마": r["name"], "소요(분)": r["duration_min"], "시작 시각": ", ".join(r["times"])} for x, r in flat],
        key=f"load_table_{ss.get('table_version', 0)}", hide_index=True, width="stretch", num_rows="fixed", disabled=["매장", "테마"],
        column_config={"저장": st.column_config.CheckboxColumn(width="small"), "소요(분)": st.column_config.NumberColumn(min_value=10, max_value=300, step=5), "시작 시각": st.column_config.TextColumn(max_chars=300, width="medium")},
    )
    new, left = [], {}
    for (x, r), v in zip(flat, table):
        times, bad = timetable.read_times(cell(v["시작 시각"]) or "")
        if cell(v["저장"]) and cell(v["소요(분)"]) and times and not bad:
            theme = {**timetable.blank_theme(x, r["name"]), "time_slots": times, "duration_min": int(v["소요(분)"]), "checked_at": today_kst().isoformat(), "genre": r.get("genre"), "min_players": r.get("min_players"), "max_players": r.get("max_players")}
            new.append({**theme, **({"price_per_person": int(r["price"]), "price_unknown": False} if r.get("price") else {})})
        elif cell(v["저장"]):   # 아직 못 채운 것은 남겨 두고, 체크를 푼 것은 지운다
            left.setdefault(x["id"], []).append({**r, "duration_min": cell(v["소요(분)"]) and int(v["소요(분)"])})
    if st.button(f"💾 다 채운 테마 {len(new)}개 저장", key="load_save", type="primary", width="stretch", disabled=not new):

        def save() -> None:
            store_obj.record_themes(new)
            ss.load_rows = left
            ss.table_version = ss.get("table_version", 0) + 1

        save_or_warn(save, f"테마 {len(new)}개를 저장했습니다.")


def catalog_store_form(store: dict) -> None:
    sid = store["id"]
    note = f"cs_note_{sid}"
    ss.setdefault(f"cs_url_{sid}", store.get("booking_url") or "")

    def find_site() -> None:
        hit, ss[note] = search_site(store)
        if hit:
            ss[f"cs_url_{sid}"] = hit

    show_html(f'<div class="es-sub">{map_link(store)} {booking_link(store.get("booking_url"))}</div>')
    if not store.get("booking_url") and kakao_key():
        st.button("🌐 공식 사이트 찾기", key=f"cs_find_{sid}", on_click=find_site)
    if ss.get(note):
        getattr(st, ss[note][0])(ss[note][1])
    with st.form(f"catalog_store_{sid}", border=False):
        name = st.text_input("매장 이름", value=store.get("name") or "", key=f"cs_name_{sid}", max_chars=60)
        options = class_options()
        place = st.selectbox("분류", options, index=options.index(class_of(store)), format_func=region_tools.label, key=f"cs_class_{sid}", help="목록은 🗺️ 지역 탭에서 고칠 수 있습니다.")
        address = st.text_input("주소", value=store.get("address") or "", key=f"cs_address_{sid}", max_chars=100, help="이동시간을 계산할 때 씁니다.")
        url = st.text_input("공식 사이트 · 예약 페이지 (네이버 예약 링크도 가능)", key=f"cs_url_{sid}", max_chars=200, help="지점이 여러 곳이면 저장할 때 매장 이름으로 지점을 고릅니다. 못 고르면 지점 주소를 알려 드립니다.")
        saved = st.form_submit_button("💾 매장 정보 저장")
    if not saved:
        return
    url = url.strip()
    if not name.strip() or (url and not re.match(r"https?://", url)):
        st.warning("매장 이름을 적고, 사이트는 https:// 로 시작하는 주소를 넣어 주세요.")
        return
    info = {"name": name, "address": address, "booking_url": url}
    if url and url != (store.get("booking_url") or ""):   # 주소가 바뀌면 자동 조회가 되는 곳인지 다시 본다
        with st.spinner("🔎 사이트를 확인하는 중입니다"):
            found, _ = read_site(url)
        if found and found["kind"] in timetable.LIVE_KINDS:
            branch = found["branch"] or (sites.pick_branch(name, found["branches"]) if found["branches"] else "")
            if branch is None:
                st.warning("지점이 여러 곳인 사이트입니다. 아래에서 이 매장의 지점 주소를 복사해 넣어 주세요.")
                st.code("\n".join(f"{b['name']}: {timetable.booking_url(timetable.make_sync(found, b['id']))}" for b in found["branches"][:15]), language=None)
                return
            info["sync"] = timetable.make_sync(found, branch)
        else:
            info["sync"] = {"kind": "none"}

    def save() -> None:
        ss[note] = None
        store_obj.save_store_info(sid, info)
        if (info.get("sync") or {}).get("kind") in timetable.LIVE_KINDS:
            load_new_themes({**store, **info})
        if place != class_of(store):
            store_obj.save_layout(region_map, {sid: {"region": place[0], "area": place[1]}})

    save_or_warn(save, "매장 정보를 저장했습니다.")


# ---------------------------------------------------------------------------
# 매장 등록 칸: 제보 탭에서 쓴다
# ---------------------------------------------------------------------------
def register_panel(key: str, name: str = "", region: str | None = None, area: str | None = None, url: str = "", address: str = "") -> dict | None:
    """관리자가 확인한 값으로 매장을 등록한다. 등록했으면 매장을, 아니면 None 을 돌려준다."""
    ss.setdefault(f"rp_url_{key}", url)
    note = f"rp_note_{key}"

    def find_site() -> None:
        hit, ss[note] = search_site({"name": ss.get(f"rp_name_{key}"), "area": ss.get(f"rp_area_{key}"), "region": ss.get(f"rp_region_{key}")})
        if hit:
            ss[f"rp_url_{key}"] = hit

    typed_name = st.text_input("매장 이름", value=name, key=f"rp_name_{key}", max_chars=60)
    picked = st.selectbox("지역", region_options, index=region_options.index(region) if region in region_options else None, placeholder="지역을 골라 주세요", key=f"rp_region_{key}")
    areas = region_map.get(picked, [])
    picked_area = st.selectbox("세부 지역", ["", *areas], index=areas.index(area) + 1 if area in areas else 0, format_func=lambda v: v or "정하지 않음", key=f"rp_area_{key}")
    typed_url = st.text_input("공식 사이트 · 예약 페이지", key=f"rp_url_{key}", max_chars=300, placeholder="https://").strip()
    with st.container(horizontal=True, vertical_alignment="center"):
        if kakao_key():
            st.button("🌐 공식 사이트 찾기", key=f"rp_find_{key}", on_click=find_site)
        if re.match(r"https?://", typed_url):
            show_html(booking_link(typed_url, "사이트 열어 보기"))
    typed_address = st.text_input("주소 (선택)", value=address, key=f"rp_address_{key}", max_chars=100, help="이동시간을 계산할 때 씁니다.")
    found = ss.get(f"rp_found_{key}")
    branch = None
    if found and found["asked"] == typed_url:
        branch = st.selectbox("지점", found["branches"], index=None, format_func=lambda b: b["name"], placeholder="지점을 골라 주세요", key=f"rp_branch_{key}")
    if ss.get(note):
        getattr(st, ss[note][0])(ss[note][1])
    if not st.button("✅ 매장 등록", type="primary", key=f"rp_save_{key}", disabled=not (typed_name.strip() and picked)):
        return None
    ss[note] = None
    site = None
    if typed_url:
        if not re.match(r"https?://", typed_url):
            ss[note] = ("warning", "사이트는 https:// 로 시작하는 주소를 넣어 주세요.")
            st.rerun()
        with st.spinner("🔎 사이트를 확인하는 중입니다"):
            site, _ = read_site(typed_url)
    sync = None
    if site and site["kind"] in timetable.LIVE_KINDS:
        branch_id = (branch or {}).get("id") or site["branch"] or (sites.pick_branch(typed_name, site["branches"]) if site["branches"] else "")
        if branch_id is None:
            ss[f"rp_found_{key}"] = {"asked": typed_url, "branches": site["branches"]}
            ss[note] = ("info", "지점이 여러 곳입니다. 지점을 고르고 다시 등록해 주세요.")
            st.rerun()
        sync = timetable.make_sync(site, branch_id)
    seed = f"{sync['base']}|{sync['branch']}" if sync else f"manual|{picked}|{timetable._norm(typed_name)}"
    store = {
        "id": "store_" + hashlib.sha256(seed.encode()).hexdigest()[:10],
        "name": typed_name.strip(), "region": picked, "area": picked_area or None, "district": None, "address": typed_address.strip() or None, "lat": None, "lng": None,
        "booking_url": timetable.booking_url(sync) if sync else typed_url or None, "sync": sync,
    }
    same = next((x for x in dataset.get("stores", []) if x["id"] == store["id"] or (sync and (x.get("sync") or {}).get("base") == sync["base"] and str((x.get("sync") or {}).get("branch")) == sync["branch"])), None)
    if same and same["id"] not in ss.temp_stores:
        ss[note] = ("warning", f"이미 등록된 매장입니다: {same['name']}")
        st.rerun()
    try:
        store_obj.add_store(store)
    except storage_mod.StorageError as exc:
        st.error(str(exc))
        return None
    if sync:   # 자동 조회가 되는 매장은 테마도 바로 불러온다
        load_new_themes(store)
    return store


def cell(value):
    """표에서 비어 있는 칸(None, NaN)을 None 으로 맞춘다."""
    return None if value is None or value != value else value


def catalog_theme_form(store: dict, themes: list[dict]) -> None:
    sid = store["id"]
    rules = {(t["open_rule"]["days_before"], t["open_rule"]["time"]) for t in themes if t.get("open_rule") and not t.get("open_rule_unknown")}
    same = next(iter(rules)) if len(rules) == 1 else None
    table = [
        {
            "테마": t["name"],
            "채울 것": ", ".join(missing_info(t)) or "✅",
            "1인 가격": t.get("price_per_person") or None,
            "인원별 총액": ", ".join(f"{n}인 {v:,}" for n, v in (t.get("price_table") or {}).items()),
            "소요(분)": int(t.get("duration_min") or 60),
            "장르": t.get("genre") or "",
            "최소": t.get("min_players"),
            "최대": t.get("max_players"),
            "시작 시각": ", ".join(t.get("time_slots") or []),
            "숨기기": bool(t.get("hidden")),
        }
        for t in themes
    ]
    number = st.column_config.NumberColumn
    with st.form(f"catalog_themes_{sid}", border=False):
        st.markdown("**⏰ 예약 오픈** · 이 매장 테마 모두에 적용")
        with st.container(horizontal=True, key=f"daytime_open_{sid}"):
            days = st.number_input("며칠 전", 0, 90, value=int(same[0]) if same else None, key=f"ct_days_{sid}")
            clock = st.time_input("몇 시", value=time(*map(int, same[1].split(":"))) if same else None, step=300, key=f"ct_clock_{sid}")
        st.caption("테마마다 오픈 시각이 달라 비워 두었습니다. 비워 두면 지금 값을 그대로 둡니다." if len(rules) > 1 else "모르면 비워 두세요.")
        rows = st.data_editor(
            table, key=f"ct_table_{sid}_{ss.get('table_version', 0)}", hide_index=True, width="stretch", num_rows="fixed", disabled=["테마", "채울 것"],
            column_config={
                "테마": st.column_config.TextColumn(pinned=True),
                "1인 가격": number(min_value=0, max_value=500000, step=100, format="localized", help="모르면 비워 두세요"),
                "인원별 총액": st.column_config.TextColumn(help="인원마다 다를 때만. 예: 2인 50,000 / 3인 69,000", max_chars=200),
                "소요(분)": number(min_value=10, max_value=300, step=1, required=True),
                "최소": number(min_value=1, max_value=20, step=1),
                "최대": number(min_value=1, max_value=20, step=1),
                "시작 시각": st.column_config.TextColumn(width="medium", max_chars=300),
                "숨기기": st.column_config.CheckboxColumn(help="없어진 테마처럼 이용자에게 보이지 않게 할 때"),
            },
        )
        st.caption("칸을 두 번 눌러 고치세요. 표는 옆으로 밀 수 있습니다.")
        saved = st.form_submit_button("💾 테마 정보 저장", type="primary", width="stretch")
    if not saved:
        return
    rule = {"days_before": int(days), "time": clock.strftime("%H:%M")} if days is not None and clock else None
    if (days is None) != (clock is None):
        st.warning("예약 오픈은 며칠 전인지와 몇 시인지를 모두 적어 주세요.")
        return
    changed = []
    for t, r in zip(themes, rows):
        whole = lambda k, r=r: int(cell(r[k])) if cell(r[k]) else None  # noqa: E731
        words = lambda k, r=r: str(cell(r[k]) or "")  # noqa: E731
        new, problem = catalog_update(t, {"price": whole("1인 가격"), "table": words("인원별 총액"), "times": words("시작 시각"), "minutes": whole("소요(분)") or t.get("duration_min") or 60, "genre": words("장르"), "low": whole("최소"), "high": whole("최대"), "hidden": bool(cell(r["숨기기"]))}, rule)
        if problem:
            st.warning(f"{plain(t['name'])}: {problem}")
            return
        if new != t:
            changed.append({**new, "checked_at": today_kst().isoformat(), "store": store})

    def save() -> None:
        for t in changed:
            store_obj.upsert_theme(t)
        ss.table_version = ss.get("table_version", 0) + 1

    save_or_warn(save, f"테마 {len(changed)}개를 저장했습니다." if changed else "바뀐 내용이 없습니다.")


def catalog_update(theme: dict, v: dict, rule: dict | None) -> tuple[dict, str | None]:
    """관리자가 적은 값을 검사해 테마에 반영한다. (새 테마, 문제가 있으면 이유)"""
    table, ok = read_price_table(v["table"])
    if not ok:
        return theme, "인원별 총액은 '2인 50,000 / 3인 69,000'처럼 적어 주세요."
    same = v["times"] == ", ".join(theme.get("time_slots") or [])
    times, bad = (theme.get("time_slots") or [], []) if same else timetable.read_times(v["times"])
    if bad or not (times or same):
        return theme, "시작 시각은 '10:30, 12:00'처럼 적어 주세요."
    if v["low"] and v["high"] and v["low"] > v["high"]:
        return theme, "최소 인원이 최대 인원보다 많습니다."
    new = dict(theme)
    values = {"price_per_person": int(v["price"]) if v["price"] else None, "price_table": table or None, "time_slots": times, "duration_min": int(v["minutes"]), "genre": v["genre"].strip() or None, "min_players": v["low"], "max_players": v["high"], "hidden": v["hidden"] or None}
    for key, value in values.items():
        if (theme.get(key) or None) != (value or None):
            new[key] = value
    if any(new.get(k) != theme.get(k) for k in ("price_per_person", "price_table")):   # 가격을 고치면 옛 안내는 맞지 않는다
        new["price_note"] = None
        new.pop("prepay_price_per_person", None)
        new["price_unknown"] = not (new.get("price_per_person") or new.get("price_table"))
    if rule and (rule != theme.get("open_rule") or theme.get("open_rule_unknown")):
        new["open_rule"], new["open_rule_unknown"] = rule, False
    return new, None


def official_stores() -> list[dict]:
    """등록된 매장. 분류는 화면에 쓰는 이름(세부 지역이 비었으면 기타)으로 바꿔 준다."""
    return [{**x, "region": class_of(x)[0], "area": class_of(x)[1]} for x in dataset.get("stores", []) if x["id"] not in ss.temp_stores]


def class_options() -> list[tuple[str, str]]:
    return list(dict.fromkeys([*region_tools.keys(region_map, official_stores()), *((r, REST if areas else "") for r, areas in region_map.items())]))


def save_classes(tree: dict, changes: dict, message: str) -> None:
    def save() -> None:
        store_obj.save_layout(tree, changes)
        ss.table_version = ss.get("table_version", 0) + 1   # 표를 저장된 값으로 새로 그린다

    save_or_warn(save, message + (f" 매장 {len(changes)}곳의 분류가 함께 바뀌었습니다." if changes else ""))


AREA_TABS = ["🗂️ 분류 편집", "🏠 매장별", "🔎 찾기"]


def admin_areas() -> None:
    """분류(큰 분류 > 세부 지역)를 고치고, 매장을 분류에 넣고, 카카오맵에서 새 매장을 찾는다."""
    part = st.segmented_control("할 일", AREA_TABS, default=AREA_TABS[0], key="area_part", label_visibility="collapsed") or AREA_TABS[0]
    if part == AREA_TABS[0]:
        edit_classes()
    elif part == AREA_TABS[1]:
        edit_store_classes()
    else:
        names = list(region_map)
        region = st.selectbox("📍 큰 분류", names, key="area_region")
        place_search(region, region_map[region])


def edit_classes() -> None:
    stores = official_stores()
    items = region_tools.keys(region_map, stores)
    count = {k: sum(region_tools.key_of(x) == k for x in stores) for k in items}
    st.markdown("**🗂️ 분류표** · 칸을 두 번 눌러 고치세요")
    st.caption("이름을 바꾸면 그 분류의 매장도 함께 옮겨집니다. 지울 줄은 🗑️ 칸을 체크하고, 새 분류는 맨 아래 빈 줄에 적으세요.")
    rows = st.data_editor(
        [{"큰 분류": r, "세부 지역": a, "🗑️": False, "매장": count[(r, a)], "지금 분류": region_tools.label((r, a))} for r, a in items],
        key=f"class_table_{ss.get('table_version', 0)}", num_rows="dynamic", hide_index=True, width="stretch", disabled=["매장", "지금 분류"],
        column_config={"큰 분류": st.column_config.TextColumn(max_chars=20), "세부 지역": st.column_config.TextColumn(max_chars=20), "🗑️": st.column_config.CheckboxColumn(width="small", help="체크하고 저장하면 삭제됩니다"), "매장": st.column_config.NumberColumn(format="%d곳", width="small")},
    )
    names = {region_tools.label(k): k for k in items}
    moved, added, problem = {}, [], None
    for r in rows:
        if cell(r.get("🗑️")):
            continue
        old, new = names.get(cell(r.get("지금 분류"))), (region_tools.clean(r.get("큰 분류")), region_tools.clean(r.get("세부 지역")))
        if not new[0]:
            if old or new[1]:
                problem = "큰 분류가 빈 줄이 있습니다. 이름을 적거나 그 줄을 삭제해 주세요."
            continue
        if old:
            moved[old] = new
        else:
            added.append(new)
    tree, changes, lost = region_tools.regroup(stores, moved, added)
    if problem:
        st.warning(problem)
    elif tree != region_tools.tree_of(items) or changes:
        if lost:
            st.warning(f"지운 분류에 있던 매장 {len(lost)}곳은 '기타'로 옮겨집니다: " + ", ".join(plain(x) for x in lost[:5]) + (" 등" if len(lost) > 5 else ""))
        st.info(f"✏️ 아직 저장하지 않았습니다. 저장하면 매장 {len(changes)}곳의 분류가 바뀝니다.")
        if st.button("💾 분류 저장", type="primary", width="stretch", key="class_save"):
            save_classes(tree, changes, "분류를 저장했습니다.")


def edit_store_classes() -> None:
    themes: dict[str, int] = {}
    for t in store_obj.dataset().get("themes", []):
        themes[t.get("store_id")] = themes.get(t.get("store_id"), 0) + 1
    options = {region_tools.label(k): k for k in class_options()}
    region = st.pills("📍 큰 분류 (안 고르면 전체)", list(region_map), key="class_region")
    stores = sorted((x for x in official_stores() if not region or region_tools.key_of(x)[0] == region), key=lambda x: (*region_tools.key_of(x), str(x.get("name"))))
    if not stores:
        st.info("이 분류에는 매장이 없습니다.")
        return
    st.markdown(f"**🏠 매장 {len(stores)}곳** · 분류 칸을 두 번 눌러 고르세요")
    rows = st.data_editor(
        [{"매장": x["name"], "분류": region_tools.label(region_tools.key_of(x)), "시간표": "🔄 자동" if timetable.is_live(x) else "✍️ 직접", "테마": themes.get(x["id"], 0), "주소": x.get("address") or ""} for x in stores],
        key=f"store_class_{region}_{ss.get('table_version', 0)}", num_rows="fixed", hide_index=True, width="stretch", disabled=["매장", "시간표", "테마", "주소"],
        column_config={"매장": st.column_config.TextColumn(pinned=True), "분류": st.column_config.SelectboxColumn(options=list(options), required=True, width="medium"), "테마": st.column_config.NumberColumn(format="%d개", width="small")},
    )
    changes = {}
    for x, r in zip(stores, rows):
        new = options.get(cell(r["분류"]))
        if new and new != region_tools.key_of(x):
            changes[x["id"]] = {"region": new[0], "area": new[1]}
    if st.button(f"💾 매장 {len(changes)}곳의 분류 저장" if changes else "💾 바뀐 매장이 없습니다", type="primary", width="stretch", key="store_class_save", disabled=not changes):
        save_classes(region_map, changes, "저장했습니다.")


def place_search(region: str, areas: list[str]) -> None:
    st.markdown("#### 🔎 카카오맵에서 방탈출 매장 찾기")
    kakao = kakao_key()
    if not kakao:
        st.info("`KAKAO_REST_API_KEY` secret 을 넣으면 쓸 수 있습니다.")
        return
    named = [a for a in areas if a != REST]
    area = st.pills("어디에서 찾을까요?", [*named, REST], key=f"place_area_{region}") if named else None
    rest = area == REST
    where = f"{region} {REST}" if rest else region_tools.map_query(region, area)
    if rest:
        st.caption(f"{region} 전체에서 찾은 뒤 {', '.join(named)}에 속하는 매장을 뺀 나머지를 보여 줍니다. 넓게 찾아서 조금 걸립니다.")
    elif named and not area and region in region_tools.BROAD:
        st.caption("세부 지역을 고르면 더 정확하게 찾습니다.")
    if st.button(f"🔎 {where} 방탈출 찾기", type="primary", key="place_find"):
        with st.spinner("🔎 카카오맵에서 찾는 중입니다"):
            client = api_clients.KakaoLocalClient(kakao)
            try:
                hits = client.find_rest(region, named) if rest else client.find_escape_rooms(where)
                if rest:   # 이미 다른 분류에 넣어 둔 매장도 뺀다
                    elsewhere = {str(x["kakao_id"]) for x in dataset.get("stores", []) if x.get("kakao_id") and class_of(x) != (region, REST)}
                    hits = [h for h in hits if h["id"] not in elsewhere]
                ss.places = {"where": where, "area": area, "region": region, "hits": hits}
            except api_clients.KakaoApiError as exc:
                print(f"[kakao] 장소 검색 실패: {str(exc)[:40]}")
                ss.places = None
                st.error("카카오맵에서 찾지 못했습니다. 잠시 뒤 다시 해 보고, 계속되면 키와 카카오맵 활성화 상태를 확인해 주세요.")
    places = ss.get("places")
    if not places or places["region"] != region:
        return
    st.caption("등록을 누르면 이 이름으로 바로 등록됩니다. 공식 사이트, 시간표, 가격은 나중에 🏠 매장·테마에서 채우세요. 주소는 카카오 정책 때문에 저장하지 않고, 이동시간을 계산할 때마다 카카오맵에서 찾습니다.")
    by_id = {str(x["kakao_id"]): x for x in dataset.get("stores", []) if x.get("kakao_id")}
    by_name = {timetable._norm(x["name"]): x for x in dataset.get("stores", [])}
    hits = places["hits"]
    st.markdown(f"**{plain(places['where'])}에서 {len(hits)}곳을 찾았어요**")
    fresh = [h for h in hits if h["id"] not in by_id and timetable._norm(h["name"]) not in by_name]
    if fresh and st.button(f"➕ 등록 안 된 {len(fresh)}곳 모두 등록", key="place_add_all", type="primary", width="stretch"):
        new = [place_store(h, region, places["area"]) for h in fresh]

        def add_all() -> None:
            store_obj.add_stores(new)
            ss.last_bulk = [x["id"] for x in new]

        save_or_warn(add_all, f"매장 {len(new)}곳을 등록했습니다. 자세한 내용은 매장·테마에서 고칠 수 있습니다.")
    # 방금 한 일괄 등록만 되돌린다. 그 사이 테마가 생긴 매장은 남긴다
    undo = [x["id"] for x in dataset.get("stores", []) if x["id"] in (ss.get("last_bulk") or []) and not saved_themes(x["id"])]
    if undo and st.button(f"↩️ 방금 등록한 {len(undo)}곳 취소", key="place_undo", type="tertiary"):
        ss.last_bulk = None
        save_or_warn(lambda: store_obj.remove_stores(undo), f"매장 {len(undo)}곳의 등록을 취소했습니다.")
    for h in hits:
        linked, named = by_id.get(h["id"]), by_name.get(timetable._norm(h["name"]))
        with st.container(border=True, key=f"place_{h['id']}"):
            state = '<span class="es-in">✅ 등록됨</span>' if linked or named else ""
            show_html(f'<b>{esc(h["name"])}</b>{state}<div class="es-sub">📍 {esc(h["address"])}</div><div class="es-sub">{esc(h.get("phone") or "전화번호 없음")} · {booking_link(h["place_url"], "카카오맵")}</div>')
            if linked:
                continue
            if named:
                if st.button("🔗 등록된 매장과 연결", key=f"place_link_{h['id']}", help="연결하면 주소 없이도 카카오맵으로 이동시간을 계산합니다."):
                    save_or_warn(lambda h=h, x=named: store_obj.save_store_info(x["id"], {"kakao_id": h["id"], "kakao_url": h["place_url"]}), f"{named['name']}을(를) 카카오맵과 연결했습니다.")
            elif st.button("➕ 등록하기", key=f"place_add_{h['id']}"):
                save_or_warn(lambda h=h: add_place(h, region, places["area"]), f"{h['name']}을(를) 등록했습니다. 자세한 내용은 매장·테마에서 고칠 수 있습니다.")


def place_store(hit: dict, region: str, area: str | None) -> dict:
    """카카오맵에서 고른 매장을 이름만으로 만든다. 주소·좌표·전화번호는 저장하지 않는다."""
    return {
        "id": "store_" + hashlib.sha256(f"kakao|{hit['id']}".encode()).hexdigest()[:10],
        "name": str(hit["name"])[:60], "region": region, "area": area, "district": None, "address": None, "lat": None, "lng": None,
        "booking_url": None, "sync": None, "kakao_id": hit["id"], "kakao_url": hit["place_url"],
    }


def add_place(hit: dict, region: str, area: str | None) -> None:
    store = place_store(hit, region, area)
    store_obj.add_store(store)
    ss.catalog_open = store["id"]   # 매장·테마 탭에서 바로 고칠 수 있게 펼쳐 둔다


def admin_data() -> None:
    """숫자만 짧게. 자세한 목록은 매장·테마 탭에 있다."""
    stores = [x for x in dataset.get("stores", []) if x["id"] not in ss.temp_stores]
    themes = [t for t in store_obj.dataset().get("themes", []) if t.get("status", "approved") == "approved" and not t.get("hidden")]
    try:
        states = [sub.get("status") for sub in store_obj.list_submissions()]
    except Exception as exc:  # noqa: BLE001
        states = []
        print(f"[app] 제보 목록 조회 실패: {type(exc).__name__}: {exc}")
        st.error("제보 목록을 불러오지 못했습니다. 잠시 뒤 다시 열어 주세요.")
    priced, opened = sum("가격" not in missing_info(t) for t in themes), sum("오픈 시각" not in missing_info(t) for t in themes)
    show_html(
        stats_html(
            [
                ("🗺️ 지역", f"{len(region_map)}곳"),
                ("🏠 매장", f"{len(stores)}곳"),
                ("🔄 시간표 자동", f"{sum(map(timetable.is_live, stores))}곳"),
                ("🎫 테마", f"{len(themes)}개"),
                ("💰 가격 확인", f"{priced}/{len(themes)}"),
                ("⏰ 오픈 시각 확인", f"{opened}/{len(themes)}"),
                ("📨 검토 대기", f"{states.count('pending')}건"),
                ("✅ 승인 · ❌ 반려", f"{states.count('approved')} · {states.count('rejected')}"),
                ("💾 저장소", "Supabase" if store_obj.mode == "supabase" else "임시 저장"),
            ]
        )
    )
    if getattr(store_obj, "fallback_reason", None):
        st.warning(store_obj.fallback_reason)
    elif store_obj.mode == "local":
        st.info("지금은 임시 저장 상태입니다. 서버가 재시작되면 저장한 내용이 사라질 수 있습니다.")


def admin_review() -> None:
    st.caption("이용자가 올린 매장과 시간표입니다. 확인하고 등록하거나 반려해 주세요.")
    try:
        pending = store_obj.list_submissions(status="pending")
    except Exception as exc:  # noqa: BLE001
        pending = []
        st.error(f"제보 목록 오류: {exc}")
    if not pending:
        st.info("대기 중인 제보가 없습니다.")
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
            if payload.get("type") == "store" and not items:   # 이름이나 주소만 온 제보: 빈칸을 채워 등록한다
                with st.expander("✏️ 확인해서 등록하기", expanded=len(pending) == 1):
                    sent = payload.get("store") or {}
                    store = register_panel(f"s{sub_id}", name="" if re.match(r"https?://|\S+\.\S+", str(payload.get("name") or "")) else str(payload.get("name") or "")[:60], region=payload.get("region") or guess_region(str(payload.get("name") or "")), url=str(sub.get("source_url") or "")[:300], address=str(sent.get("address") or ""))
                if store:
                    save_or_warn(lambda sub_id=sub_id, memo=rv_note: store_obj.review_submission(sub_id, "approved", memo or None), f"{store['name']}을(를) 등록했습니다.")
                if st.button("❌ 반려", key=f"reject_{sub_id}"):
                    save_or_warn(lambda sub_id=sub_id, memo=rv_note: store_obj.review_submission(sub_id, "rejected", memo or None), "반려했습니다.")
                continue
            b1, b2 = st.columns(2)
            incomplete = not items or any(not t.get("name") or t.get("name") == "(제목 미입력)" or not t.get("duration_min") or not (t.get("time_slots") or t.get("time_slots_by_date")) for t in items)
            if incomplete:
                st.caption("테마 이름, 소요시간, 시간표 가운데 빈 것이 있어 등록할 수 없습니다.")
            if b1.button("✅ 등록", key=f"approve_{sub_id}", type="primary", disabled=incomplete):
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
        badge = "✅ 등록" if sub.get("status") == "approved" else "❌ 반려"
        st.markdown(f"- {badge} · **{payload.get('name') or '(제목 미입력)'}** ({payload.get('store_name') or '-'}) · {sub.get('reviewed_at') or '-'}" + (f" · 메모: {sub.get('review_note')}" if sub.get("review_note") else ""))


# ===========================================================================
# 화면 고르기
# ===========================================================================
if ss.view in ("trip", "pick") and not (ss.view == "trip" or ss.trip):
    ss.view = "trip"   # 날짜가 있어야 시간표를 불러올 수 있다
if ss.view == "admin":
    admin_view()
elif ss.view == "trip":
    step_trip()
elif ss.view == "pick":
    step_pick()
else:
    chat_view()
    usage()
    if st.button("🔐 관리자", key="open_admin", type="tertiary"):
        go("admin")
    if ss.job:   # 플랜을 비교하는 말: 화면을 다 그린 뒤에 물어본다
        run_job()
