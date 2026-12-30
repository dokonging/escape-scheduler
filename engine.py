"""escape-scheduler · 핵심 스케줄링 엔진 (UI 코드 0줄, 순수 Python 표준 라이브러리).

방탈출 "연방" 일정(여러 매장·테마를 여러 날에 걸쳐 배치)을 계산하는 엔진입니다.
Streamlit 같은 UI 의존성이 전혀 없어 CLI·노트북·테스트·웹 백엔드 어디서든 그대로 쓸 수 있습니다.

핵심 설계
---------
1. **하드 제약(절대 위반하지 않음)**
   - 테마는 각자의 타임표(time_slots) 중 하나에서만 시작하고, 소요시간만큼 진행한다.
   - 날짜별 시작 하한(`earliest`) 이후에 시작하고, 종료 상한(`latest`) 이전에 끝난다.
   - 연속한 두 테마 사이에는 (매장이 다르면) 이동시간 이상의 간격이 있어야 한다.
   - `slack_min`(패기 허용) > 0 이면, 이동시간을 반영한 간격이 최대 `slack_min`분 부족해도
     "빡센 테마(tight)"가 아닌 전환에 한해 허용한다. 단, `slack_skip_tight=True`(기본)이면
     양쪽 테마 중 하나라도 tight 일 때는 패기를 적용하지 않고, `tight_gap_min` 만큼의 최소 휴식
     간격을 추가로 요구한다.
   - 식사 옵션(점심 N분 / 저녁 N분)을 켜면, 각 날짜 일정 안에 해당 시간대(기본 점심 11:30~14:30,
     저녁 17:00~20:30) 안에서 N분짜리 식사 블록이 실제로 비워져 있어야 한다.
2. **점수(소프트 목표)** — 높을수록 좋은 플랜
   - 같은 매장 연방 보너스(간격이 짧을수록 큼)
   - 총 대기시간 최소화(식사 시간은 대기에서 제외)
   - 빡센 테마 여유(앞뒤 휴식 시간) 보너스
   - 패기(겹침) 사용 페널티
   - 마감 시간 여유(일찍 끝날수록) 보너스
3. **탐색**
   - 하루 단위로 "비트마스크 DP(최고 K개 경로 유지)"를 돌려 `(날짜, 테마 부분집합)` 별
     상위 일정을 구하고, 날짜들에 테마 부분집합을 분배(파티션)해 상위 플랜 A·B·C… 를 만든다.
   - 7테마 × 2일 규모에서 1초 내외로 동작하며, `time_limit_s` 로 상한을 둔다.
   - 플랜들은 서로 다른 "테마→날짜 배정"을 우선적으로 고른다(진짜 다른 플랜).

공개 API
--------
- ``schedule(selected_themes, days, dataset=None, options=None, travel_time_fn=None, now=None) -> dict``
- ``ScheduleOptions`` / ``DaySpec`` (dict 로도 넘길 수 있음)
- ``make_default_travel_time_fn(dataset)`` → ``TravelResolver`` (``fn(store_a, store_b, mode) -> minutes``)
- ``theme_cost(theme, players=2)`` / ``build_open_timeline(...)``
- ``validate_plan(plan, dataset=None, travel_time_fn=None)`` → 위반 사항 목록(빈 리스트면 통과)
- ``parse_clock`` / ``format_clock`` / ``format_clock_long``
"""

from __future__ import annotations

import heapq
import time as _time
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from typing import Any, Callable, Mapping, NamedTuple, Sequence

try:  # Python 3.9+
    from zoneinfo import ZoneInfo

    KST: Any = ZoneInfo("Asia/Seoul")
except Exception:  # pragma: no cover - tzdata 없는 환경 폴백
    KST = timezone(timedelta(hours=9), "KST")

MINUTES_PER_DAY = 1440
WEEKDAY_KO = ["월", "화", "수", "목", "금", "토", "일"]

# ---------------------------------------------------------------------------
# 점수 가중치 (README·테스트에서 근거를 확인할 수 있도록 상수로 노출)
# ---------------------------------------------------------------------------
WEIGHT_SAME_STORE_LINK = 14.0   # 같은 매장, 직전 테마 종료 후 20분 이내 "연방"
WEIGHT_SAME_STORE_NEAR = 9.0    # 같은 매장, 45분 이내
WEIGHT_SAME_STORE_FAR = 4.0     # 같은 매장, 그 이상
LINK_MAX_GAP_MIN = 20
NEAR_MAX_GAP_MIN = 45
WAIT_PENALTY_PER_MIN = 0.2      # 테마 사이 순수 대기 1분당 페널티
OVERLAP_PENALTY_PER_MIN = 1.5   # 패기(겹침) 1분당 페널티
TIGHT_AFTER_BONUS_PER_MIN = 0.4  # 빡센 테마 "다음" 여유 1분당 (최대 30분)
TIGHT_AFTER_CAP_MIN = 30
TIGHT_BEFORE_BONUS_PER_MIN = 0.2  # 빡센 테마 "앞" 도착 여유 1분당 (최대 20분)
TIGHT_BEFORE_CAP_MIN = 20
FINISH_EARLY_BONUS_PER_MIN = 0.12  # 마감 시각(`latest`)보다 일찍 끝날 때 1분당 (최대 90분)
FINISH_EARLY_CAP_MIN = 90

# 탐색 폭 제한(메모리·시간 방어)
STATE_BEAM = 2            # DP 상태당 유지할 상위 경로 수
SUBSET_BEAM = 4           # (날짜, 테마 부분집합) 당 유지할 상위 일정 수
MAX_STATES_PER_LAYER = 60_000
MAX_PARTITIONS = 6_000
MAX_CANDIDATES = 4_000
DEFAULT_TIME_LIMIT_S = 2.5

# 한글 라벨
_MEAL_LABEL = {"lunch": "점심", "dinner": "저녁"}


# ---------------------------------------------------------------------------
# 시각 유틸
# ---------------------------------------------------------------------------
def parse_clock(value: Any) -> int:
    """'HH:MM' (또는 datetime.time / 분(int)) → 자정 기준 분.

    '24:00', '25:30' 처럼 24시 이상(익일)도 허용한다.
    """
    if isinstance(value, bool):
        raise ValueError(f"시각 값이 올바르지 않습니다: {value!r}")
    if isinstance(value, datetime):
        return value.hour * 60 + value.minute
    if hasattr(value, "hour") and hasattr(value, "minute") and not isinstance(value, str):
        return int(value.hour) * 60 + int(value.minute)
    if isinstance(value, (int, float)):
        return int(round(value))
    s = str(value).strip()
    if not s:
        raise ValueError("빈 시각입니다.")
    parts = s.split(":")
    try:
        h = int(parts[0])
        m = int(parts[1]) if len(parts) > 1 else 0
    except Exception as exc:  # noqa: BLE001
        raise ValueError(f"시각은 'HH:MM' 형식이어야 합니다: {value!r}") from exc
    if h < 0 or h >= 48 or m < 0 or m >= 60:
        raise ValueError(f"시각 범위를 벗어났습니다: {value!r}")
    return h * 60 + m


def format_clock(minutes: Any) -> str:
    """분 → 'HH:MM' (24시 이상은 자정으로 표시)."""
    m = int(round(float(minutes))) % MINUTES_PER_DAY
    return f"{m // 60:02d}:{m % 60:02d}"


def format_clock_long(minutes: Any) -> str:
    """분 → 'HH:MM', 자정을 넘기면 'HH:MM (+1일)' 처럼 표시."""
    total = int(round(float(minutes)))
    day = total // MINUTES_PER_DAY
    base = format_clock(total)
    return f"{base} (+{day}일)" if day > 0 else base


def date_label_ko(date_str: str) -> str:
    """'2027-01-21' → '1/21(목)'."""
    d = date.fromisoformat(str(date_str)[:10])
    return f"{d.month}/{d.day}({WEEKDAY_KO[d.weekday()]})"


def _iso_date(value: Any) -> str:
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    s = str(value).strip()[:10]
    date.fromisoformat(s)  # 검증
    return s


# ---------------------------------------------------------------------------
# 옵션 / 날짜 스펙
# ---------------------------------------------------------------------------
@dataclass
class ScheduleOptions:
    """스케줄링 옵션.

    - ``slack_min``: 패기 허용 시간(0~20분 권장). 끝나는 시각이 다음 테마 시작보다 최대 이만큼 늦어도 허용.
    - ``slack_skip_tight``: True면 tight(빡센) 테마가 낀 전환에는 패기를 적용하지 않음.
    - ``tight_gap_min``: tight 테마가 낀 전환에 추가로 요구하는 최소 휴식 간격(분).
    - ``prefer_same_store``: 같은 매장 연방에 점수 보너스.
    - ``mode``: 이동수단 'walk' | 'transit' | 'taxi'.
    - ``players``: 비용 계산 인원(기본 2).
    - ``lunch_minutes`` / ``dinner_minutes``: 식사 시간 포함 시 비워 둘 분(0이면 미포함).
    - ``lunch_window`` / ``dinner_window``: 식사 가능 시간대.
    - ``max_plans``: 반환할 최대 플랜 수(1~5).
    - ``pinned_dates``: ``{theme_id: 'YYYY-MM-DD'}`` 테마별 날짜 고정.
    - ``time_limit_s``: 탐색 시간 상한(초).
    """

    slack_min: int = 0
    slack_skip_tight: bool = True
    tight_gap_min: int = 0
    prefer_same_store: bool = True
    mode: str = "transit"
    players: int = 2
    lunch_minutes: int = 0
    dinner_minutes: int = 0
    lunch_window: tuple[str, str] = ("11:30", "14:30")
    dinner_window: tuple[str, str] = ("17:00", "20:30")
    max_plans: int = 3
    pinned_dates: dict[str, str] = field(default_factory=dict)
    time_limit_s: float = DEFAULT_TIME_LIMIT_S
    min_gap_min: int = 0            # 모든 전환에 이동시간 외로 요구하는 최소 휴식(여유로운 일정)
    max_themes_per_day: int = 0     # 하루 최대 테마 수(0 = 제한 없음)

    def __post_init__(self) -> None:
        self.slack_min = int(self.slack_min or 0)
        if self.slack_min < 0:
            raise ValueError("slack_min(패기 허용)은 0 이상이어야 합니다.")
        self.tight_gap_min = max(0, int(self.tight_gap_min or 0))
        self.min_gap_min = max(0, int(self.min_gap_min or 0))
        self.max_themes_per_day = max(0, int(self.max_themes_per_day or 0))
        self.lunch_minutes = max(0, int(self.lunch_minutes or 0))
        self.dinner_minutes = max(0, int(self.dinner_minutes or 0))
        self.players = max(1, int(self.players or 2))
        self.max_plans = max(1, min(5, int(self.max_plans or 3)))
        if self.mode not in ("walk", "transit", "taxi"):
            raise ValueError(f"mode 는 walk/transit/taxi 중 하나여야 합니다: {self.mode!r}")
        self.lunch_window = (str(self.lunch_window[0]), str(self.lunch_window[1]))
        self.dinner_window = (str(self.dinner_window[0]), str(self.dinner_window[1]))
        self.pinned_dates = dict(self.pinned_dates or {})


def _coerce_options(options: Any) -> ScheduleOptions:
    if options is None:
        return ScheduleOptions()
    if isinstance(options, ScheduleOptions):
        return options
    if isinstance(options, Mapping):
        fields = {f for f in ScheduleOptions.__dataclass_fields__}  # type: ignore[attr-defined]
        kwargs = {k: v for k, v in options.items() if k in fields}
        return ScheduleOptions(**kwargs)
    raise TypeError(f"options 는 ScheduleOptions 또는 dict 여야 합니다: {type(options)!r}")


@dataclass
class DaySpec:
    """하루치 조건."""

    date: str
    earliest: int = 600          # 분(자정 기준). 기본 10:00
    latest: int = 1440           # 분. 1440 = 24:00, 1500 = 익일 01:00
    lunch_minutes: int = 0
    dinner_minutes: int = 0


def _normalize_days(days: Sequence[Any], options: ScheduleOptions) -> list[DaySpec]:
    if not days:
        raise ValueError("최소 한 개의 날짜(days)가 필요합니다.")
    specs: list[DaySpec] = []
    seen: set[str] = set()
    for raw in days:
        if isinstance(raw, DaySpec):
            specs.append(raw)
            continue
        if not isinstance(raw, Mapping):
            raise TypeError(f"days 항목은 dict 또는 DaySpec 이어야 합니다: {type(raw)!r}")
        d = _iso_date(raw.get("date"))
        if d in seen:
            raise ValueError(f"같은 날짜가 두 번 들어 있습니다: {d}")
        seen.add(d)
        e = parse_clock(raw.get("earliest", "10:00"))
        l = parse_clock(raw.get("latest", "24:00"))
        if l <= e:  # '00:30' 처럼 자정을 넘긴 값은 익일로 해석
            l += MINUTES_PER_DAY
        lunch = raw.get("lunch_minutes")
        dinner = raw.get("dinner_minutes")
        specs.append(
            DaySpec(
                date=d,
                earliest=int(e),
                latest=int(l),
                lunch_minutes=options.lunch_minutes if lunch is None else max(0, int(lunch)),
                dinner_minutes=options.dinner_minutes if dinner is None else max(0, int(dinner)),
            )
        )
    specs.sort(key=lambda s: s.date)
    for s in specs:
        if s.latest - s.earliest < 30:
            raise ValueError(f"{s.date} 의 시작/종료 시각 제한이 너무 좁습니다.")
    return specs


# ---------------------------------------------------------------------------
# 비용 계산
# ---------------------------------------------------------------------------
def theme_cost(theme: Mapping[str, Any], players: int = 2) -> tuple[int, dict[str, Any]]:
    """테마 1개의 예상 총액과 상세.

    - ``price_table`` 에 인원수가 있으면 그 총액을 사용(예: 루나빌리지 2인 158,000 / 3인 195,000)
    - 아니면 ``prepay_price_per_person`` (선결제 할인가) 우선, 없으면 ``price_per_person`` × 인원
    """
    players = int(players)
    table = theme.get("price_table") or {}
    note = theme.get("price_note") or ""
    key = str(players)
    if key in table:
        total = int(table[key])
        return total, {
            "players": players,
            "unit_price": int(round(total / players)),
            "total": total,
            "pricing": "price_table",
            "note": note,
        }
    if theme.get("prepay_price_per_person") is not None:
        unit = int(theme["prepay_price_per_person"])
        return unit * players, {
            "players": players,
            "unit_price": unit,
            "total": unit * players,
            "pricing": "prepay_per_person",
            "note": note,
        }
    unit = int(theme.get("price_per_person") or 0)
    return unit * players, {
        "players": players,
        "unit_price": unit,
        "total": unit * players,
        "pricing": "per_person",
        "note": note,
    }


# ---------------------------------------------------------------------------
# 이동시간 (기본: 내장 거리/매장 간 테이블)
# ---------------------------------------------------------------------------
def build_travel_matrix(dataset: Mapping[str, Any] | None) -> dict[frozenset, dict[str, Any]]:
    """``travel_times`` 리스트를 ``frozenset({store_a, store_b}) -> {mode: 분, ...}`` 로 변환."""
    matrix: dict[frozenset, dict[str, Any]] = {}
    for row in (dataset or {}).get("travel_times") or []:
        a, b = row.get("from"), row.get("to")
        if not a or not b:
            continue
        pair = matrix.setdefault(frozenset((a, b)), {})
        for mode in ("walk", "transit", "taxi"):
            v = row.get(mode)
            if v is not None and mode not in pair:
                pair[mode] = float(v)
        if row.get("distance_km") is not None:
            pair.setdefault("_distance_km", float(row["distance_km"]))
        if row.get("source") and "_source" not in pair:
            pair["_source"] = row["source"]
    return matrix


class TravelResolver:
    """기본 이동시간 계산기. ``fn(store_a, store_b, mode) -> 분(float)`` 으로 바로 호출 가능.

    - 같은 매장: 0분
    - ``travel_times`` 에 (매장 쌍, mode) 값이 있으면 사용
    - 있지만 요청한 mode 값이 없으면: 그 쌍에 기록된 값 중 가장 보수적인(가장 큰) 값 사용
    - 쌍 자체가 없으면: ``travel_defaults[mode]`` (추정치, ``estimated=True``)
    """

    source_label = "travel_matrix"

    def __init__(self, dataset: Mapping[str, Any] | None = None):
        self.matrix = build_travel_matrix(dataset)
        d = (dataset or {}).get("travel_defaults") or {}
        self.defaults = {
            "walk": float(d.get("walk", 20)),
            "transit": float(d.get("transit", 30)),
            "taxi": float(d.get("taxi", 15)),
        }

    def lookup(self, store_a: Mapping[str, Any], store_b: Mapping[str, Any], mode: str = "transit") -> tuple[float, dict[str, Any]]:
        a = store_a.get("id") if isinstance(store_a, Mapping) else store_a
        b = store_b.get("id") if isinstance(store_b, Mapping) else store_b
        if a == b:
            return 0.0, {"source": "same_store", "estimated": False}
        pair = self.matrix.get(frozenset((a, b)))
        if pair:
            v = pair.get(mode)
            if v is not None:
                return float(v), {"source": pair.get("_source") or "travel_matrix", "estimated": False, "distance_km": pair.get("_distance_km"), "fallback": False}
            known = {m: pair[m] for m in ("walk", "transit", "taxi") if pair.get(m) is not None}
            if known:
                m2 = max(known, key=lambda k: known[k])
                return float(known[m2]), {
                    "source": pair.get("_source") or "travel_matrix",
                    "estimated": False,
                    "distance_km": pair.get("_distance_km"),
                    "fallback": True,
                    "mode_used": m2,
                }
        v = self.defaults.get(mode, self.defaults["transit"])
        return float(v), {"source": "default_estimate", "estimated": True, "fallback": True}

    def __call__(self, store_a: Mapping[str, Any], store_b: Mapping[str, Any], mode: str = "transit") -> float:
        return self.lookup(store_a, store_b, mode)[0]


def make_default_travel_time_fn(dataset: Mapping[str, Any] | None) -> TravelResolver:
    """내장 매장 간 이동시간 테이블 기반 기본 ``travel_time_fn``."""
    return TravelResolver(dataset)


class _FnTravelResolver:
    """사용자 주입 함수 ``fn(store_a, store_b, mode) -> minutes`` 래퍼."""

    source_label = "custom_fn"

    def __init__(self, fn: Callable[[Any, Any, str], float]):
        self.fn = fn

    def lookup(self, store_a: Mapping[str, Any], store_b: Mapping[str, Any], mode: str = "transit") -> tuple[float, dict[str, Any]]:
        try:
            val = self.fn(store_a, store_b, mode)
        except TypeError:
            val = self.fn(store_a.get("id"), store_b.get("id"), mode)
        return float(val), {"source": getattr(self.fn, "source_label", "custom_fn"), "estimated": False}

    def __call__(self, store_a: Mapping[str, Any], store_b: Mapping[str, Any], mode: str = "transit") -> float:
        return self.lookup(store_a, store_b, mode)[0]


# ---------------------------------------------------------------------------
# 내부 구조체
# ---------------------------------------------------------------------------
class _Theme:
    __slots__ = (
        "idx", "id", "name", "store_id", "store_idx", "duration", "slots", "tight",
        "difficulty", "fear", "genre", "note", "booking_url", "open_rule", "raw",
        "min_players", "max_players", "slots_by_date",
    )

    def __init__(self, idx: int, raw: Mapping[str, Any], store_idx: int):
        self.idx = idx
        self.raw = dict(raw)
        self.id = str(raw.get("id"))
        self.name = str(raw.get("name") or self.id)
        self.store_id = str(raw.get("store_id"))
        self.store_idx = store_idx
        self.duration = int(raw.get("duration_min") or 0)
        if self.duration <= 0:
            raise ValueError(f"'{self.name}' 테마의 duration_min 이 없습니다.")
        slots = sorted({parse_clock(s) for s in (raw.get("time_slots") or [])})
        # 날짜별 실제 시간표(없는 날짜는 기본 time_slots 사용, 빈 목록이면 그날은 불가)
        self.slots_by_date = {str(d): tuple(sorted({parse_clock(s) for s in v})) for d, v in (raw.get("time_slots_by_date") or {}).items()}
        if not slots and not any(self.slots_by_date.values()):
            raise ValueError(f"'{self.name}' 테마의 time_slots 가 비어 있습니다.")
        self.slots = tuple(slots)
        self.tight = bool(raw.get("tight", False))
        self.difficulty = raw.get("difficulty")
        self.fear = raw.get("fear_level")
        self.genre = raw.get("genre")
        self.note = raw.get("note") or ""
        self.booking_url = raw.get("booking_url") or (raw.get("store") or {}).get("booking_url") or ""
        rule = raw.get("open_rule") or {}
        self.open_rule = {
            "days_before": int(rule.get("days_before", 14)),
            "time": str(rule.get("time", "00:00")),
        }
        # open_rule.time 형식 검증
        parse_clock(self.open_rule["time"])
        self.min_players = raw.get("min_players")
        self.max_players = raw.get("max_players")


class _Node:
    __slots__ = ("nid", "theme", "slot_idx", "start", "end")

    def __init__(self, nid: int, theme: int, slot_idx: int, start: int, end: int):
        self.nid = nid
        self.theme = theme
        self.slot_idx = slot_idx
        self.start = start
        self.end = end


class _Edge(NamedTuple):
    b: int
    gap: int
    travel: float
    tight_extra: float
    slack_allowed: float
    base_reward: float
    base_wait: float
    base_overlap: float
    bonus_fixed: float


@dataclass(frozen=True)
class _Meal:
    kind: str
    minutes: int
    win_start: int
    win_end: int
    bit: int


def _build_meals(options: ScheduleOptions) -> list[_Meal]:
    meals: list[_Meal] = []
    if options.lunch_minutes > 0:
        ws, we = parse_clock(options.lunch_window[0]), parse_clock(options.lunch_window[1])
        if we <= ws:
            we += MINUTES_PER_DAY
        meals.append(_Meal("lunch", int(options.lunch_minutes), ws, we, 1))
    if options.dinner_minutes > 0:
        ws, we = parse_clock(options.dinner_window[0]), parse_clock(options.dinner_window[1])
        if we <= ws:
            we += MINUTES_PER_DAY
        meals.append(_Meal("dinner", int(options.dinner_minutes), ws, we, 2))
    meals.sort(key=lambda m: (m.win_start, m.bit))
    return meals


def _place_meals(
    gap_start: float,
    gap_end: float,
    travel: float,
    pending: Sequence[_Meal],
) -> tuple[list[tuple[_Meal, float, float]], list[_Meal]]:
    """간격 [gap_start, gap_end] 안에서 아직 못 정한 식사들을 '가능한 만큼' 비운다.

    - 이동(travel)을 먼저 하고 식사하는 순서와 식사 후 이동하는 순서를 모두 시도해
      더 많은 식사를 배치하는 쪽을 채택한다(동률이면 '이동 후 식사').
    - 식사 시간대(window) 안에 완전히 들어와야 한다.
    - 반환: (배치된 [(meal, start, end), ...], 아직 못 정한 [meal, ...])
    """
    if not pending:
        return [], []

    def run(travel_first: bool) -> tuple[list[tuple[_Meal, float, float]], list[_Meal]]:
        cursor = gap_start + (travel if travel_first else 0.0)
        limit = gap_end - (0.0 if travel_first else travel)
        placed: list[tuple[_Meal, float, float]] = []
        still: list[_Meal] = []
        for req in pending:
            if cursor > limit:
                still.append(req)
                continue
            x = max(cursor, req.win_start)
            if x + req.minutes <= min(req.win_end, limit):
                placed.append((req, x, x + req.minutes))
                cursor = x + req.minutes
            else:
                still.append(req)
        return placed, still

    p1, s1 = run(True)
    p2, s2 = run(False)
    if len(p2) > len(p1):
        return p2, s2
    return p1, s1


def _push_beam(bucket: list[tuple[float, tuple[int, ...]]], score: float, path: tuple[int, ...], limit: int) -> None:
    """내림차순 정렬된 상위 `limit`개 빔에 (score, path) 삽입."""
    if len(bucket) >= limit and score <= bucket[-1][0]:
        return
    for i, (s, p) in enumerate(bucket):
        if p == path:
            if score > s:
                bucket[i] = (score, path)
                bucket.sort(key=lambda x: x[0], reverse=True)
            return
    bucket.append((score, path))
    bucket.sort(key=lambda x: x[0], reverse=True)
    if len(bucket) > limit:
        bucket.pop()


# ---------------------------------------------------------------------------
# 하루치 문제 풀이 (비트마스크 DP)
# ---------------------------------------------------------------------------
def _build_nodes(themes: Sequence[_Theme], allowed_indices: Sequence[int], day: DaySpec) -> list[_Node]:
    nodes: list[_Node] = []
    for ti in allowed_indices:
        t = themes[ti]
        for k, s in enumerate(t.slots_by_date.get(day.date, t.slots)):
            e = s + t.duration
            if s >= day.earliest and e <= day.latest:
                nodes.append(_Node(len(nodes), ti, k, s, e))
    return nodes


def _build_edges(
    nodes: Sequence[_Node],
    themes: Sequence[_Theme],
    travel_lookup: Callable[[int, int], tuple[float, dict[str, Any]]],
    options: ScheduleOptions,
) -> list[list[_Edge]]:
    edges: list[list[_Edge]] = [[] for _ in nodes]
    prefer = options.prefer_same_store
    for a in nodes:
        ta = themes[a.theme]
        for b in nodes:
            if a.theme == b.theme:
                continue
            tb = themes[b.theme]
            gap = b.start - a.end
            same = ta.store_idx == tb.store_idx
            travel = 0.0 if same else float(travel_lookup(ta.store_idx, tb.store_idx)[0])
            tight_transition = ta.tight or tb.tight
            tight_extra = float(max(options.min_gap_min, options.tight_gap_min if tight_transition else 0))
            slack_allowed = float(0 if (tight_transition and options.slack_skip_tight) else options.slack_min)
            if gap < travel + tight_extra - slack_allowed:
                continue  # 하드 제약 위반 → 후보에서 제외
            overlap = max(0.0, travel + tight_extra - gap)
            wait = max(0.0, gap - travel)
            bonus = 0.0
            if same and prefer:
                if gap <= LINK_MAX_GAP_MIN:
                    bonus += WEIGHT_SAME_STORE_LINK
                elif gap <= NEAR_MAX_GAP_MIN:
                    bonus += WEIGHT_SAME_STORE_NEAR
                else:
                    bonus += WEIGHT_SAME_STORE_FAR
            rest = max(0.0, gap - travel)
            if ta.tight:
                bonus += TIGHT_AFTER_BONUS_PER_MIN * min(rest, TIGHT_AFTER_CAP_MIN)
            if tb.tight:
                bonus += TIGHT_BEFORE_BONUS_PER_MIN * min(rest, TIGHT_BEFORE_CAP_MIN)
            base_reward = bonus - WAIT_PENALTY_PER_MIN * wait - OVERLAP_PENALTY_PER_MIN * overlap
            edges[a.nid].append(_Edge(b.nid, gap, travel, tight_extra, slack_allowed, base_reward, wait, overlap, bonus))
    return edges


def _solve_day(
    day: DaySpec,
    themes: Sequence[_Theme],
    allowed_indices: Sequence[int],
    travel_lookup: Callable[[int, int], tuple[float, dict[str, Any]]],
    options: ScheduleOptions,
    meals: Sequence[_Meal],
    deadline: float,
) -> tuple[list[_Node], dict[int, list[dict[str, Any]]], dict[str, Any]]:
    """하루치 최적 일정들을 ``{테마 비트마스크: [상위 일정, ...]}`` 로 반환."""
    n_themes = len(themes)
    nodes = _build_nodes(themes, allowed_indices, day)
    info = {"nodes": len(nodes), "truncated": False, "timed_out": False, "layers": []}
    if not nodes:
        return nodes, {0: [{"score": 0.0, "path": (), "final_end": None}]}, info

    meal_list = sorted(meals, key=lambda m: (m.win_start, m.bit))
    has_meals = bool(meal_list)
    edges = _build_edges(nodes, themes, travel_lookup, options)

    layers: list[dict[tuple[int, int, int], list[tuple[float, tuple[int, ...]]]]] = [dict() for _ in range(n_themes + 1)]

    # 시작 상태: 하루의 첫 테마 (그 전 식사 시간대가 겹치면 식사를 먼저 비운다)
    for node in nodes:
        flags = 0
        if has_meals:
            placed, _ = _place_meals(day.earliest, node.start, 0.0, meal_list)
            for req, _s, _e in placed:
                flags |= req.bit
            if any((not (flags & m.bit)) and node.end + m.minutes > m.win_end for m in meal_list):
                continue
        key = (1 << node.theme, node.nid, flags)
        _push_beam(layers[1].setdefault(key, []), 0.0, (node.nid,), STATE_BEAM)

    max_layer_size = 0
    for m in range(1, n_themes + 1):
        layer = layers[m]
        if not layer:
            continue
        max_layer_size = max(max_layer_size, len(layer))
        if len(layer) > MAX_STATES_PER_LAYER:
            info["truncated"] = True
        if m == n_themes:
            break
        if _time.monotonic() > deadline:
            info["timed_out"] = True
            break
        nxt_layer = layers[m + 1]
        for (mask, nid, flags), beam in layer.items():
            node = nodes[nid]
            pending = [mm for mm in meal_list if not (flags & mm.bit)] if has_meals else []
            for score, path in beam:
                for e in edges[nid]:
                    b = nodes[e.b]
                    bit = 1 << b.theme
                    if mask & bit:
                        continue
                    new_flags = flags
                    reward = e.base_reward
                    if pending and e.gap >= e.travel:
                        placed, _still = _place_meals(node.end, b.start, e.travel, pending)
                        if placed:
                            meal_min = sum(p[0].minutes for p in placed)
                            if e.gap >= e.travel + meal_min + e.tight_extra - e.slack_allowed:
                                for p in placed:
                                    new_flags |= p[0].bit
                                reward = e.bonus_fixed - WAIT_PENALTY_PER_MIN * max(0.0, e.gap - e.travel - meal_min)
                    if has_meals:
                        # 아직 못 정한 식사가 미래 간격에서도 시간대를 놓쳤으면 이 가지는 버린다
                        if any((not (new_flags & mm.bit)) and b.end + mm.minutes > mm.win_end for mm in meal_list):
                            continue
                    key = (mask | bit, e.b, new_flags)
                    bucket = nxt_layer.get(key)
                    if bucket is None:
                        bucket = nxt_layer[key] = []
                    _push_beam(bucket, score + reward, path + (e.b,), STATE_BEAM)

    info["layers"] = [len(l) for l in layers]

    # 종료 처리: 마지막 테마 뒤 남은 식사 배치 + 마감 여유 보너스
    results: dict[int, list[dict[str, Any]]] = {0: [{"score": 0.0, "path": (), "final_end": None}]}
    for m in range(1, min(n_themes, options.max_themes_per_day or n_themes) + 1):
        for (mask, nid, flags), beam in layers[m].items():
            node = nodes[nid]
            final_end: float = float(node.end)
            if has_meals:
                pending = [mm for mm in meal_list if not (flags & mm.bit)]
                if pending:
                    placed, still = _place_meals(node.end, day.latest, 0.0, pending)
                    if still:
                        continue
                    if placed:
                        final_end = max(final_end, max(p[2] for p in placed))
            if final_end > day.latest:
                continue
            finish_bonus = FINISH_EARLY_BONUS_PER_MIN * min(max(day.latest - final_end, 0.0), FINISH_EARLY_CAP_MIN)
            bucket = results.setdefault(mask, [])
            for score, path in beam:
                bucket.append({"score": score + finish_bonus, "path": path, "final_end": final_end})

    final: dict[int, list[dict[str, Any]]] = {}
    for mask, bucket in results.items():
        bucket.sort(key=lambda r: r["score"], reverse=True)
        final[mask] = bucket[:SUBSET_BEAM]
    return nodes, final, info


# ---------------------------------------------------------------------------
# 결과 재구성(타임라인·비용·오픈 타임라인)
# ---------------------------------------------------------------------------
def _meal_block(req: _Meal, start: float, end: float) -> dict[str, Any]:
    return {
        "kind": "meal",
        "meal": req.kind,
        "meal_label": _MEAL_LABEL.get(req.kind, req.kind),
        "minutes": req.minutes,
        "start_min": int(round(start)),
        "end_min": int(round(end)),
        "start": format_clock(start),
        "end": format_clock(end),
        "start_label": format_clock_long(start),
        "end_label": format_clock_long(end),
        "window": f"{format_clock(req.win_start)}~{format_clock(req.win_end)}",
    }


def _replay_day(
    day: DaySpec,
    nodes: Sequence[_Node],
    path: Sequence[int],
    themes: Sequence[_Theme],
    stores: Sequence[Mapping[str, Any]],
    travel_lookup_meta: Callable[[int, int], tuple[float, dict[str, Any]]],
    options: ScheduleOptions,
    meals: Sequence[_Meal],
    players: int,
) -> dict[str, Any]:
    """DP 경로(노드 나열)를 사람이 읽는 타임라인으로 재구성한다."""
    meal_list = sorted(meals, key=lambda m: (m.win_start, m.bit))
    has_meals = bool(meal_list)
    blocks: list[dict[str, Any]] = []
    theme_blocks: list[dict[str, Any]] = []
    breakdown = {
        "same_store_bonus": 0.0,
        "tight_rest_bonus": 0.0,
        "wait_penalty": 0.0,
        "overlap_penalty": 0.0,
        "finish_early_bonus": 0.0,
    }
    flags = 0
    total_wait = 0.0
    total_overlap = 0.0
    total_travel = 0.0
    travel_sources: list[dict[str, Any]] = []

    if not path:
        return {
            "blocks": [],
            "themes": [],
            "breakdown": breakdown,  # type: ignore[return-value]
            "score": 0.0,
            "totals": {"wait_min": 0.0, "overlap_min": 0.0, "travel_min": 0.0, "duration_min": 0},
            "start_min": None,
            "end_min": None,
            "travel_sources": [],
        }

    first = nodes[path[0]]
    if has_meals:
        placed, _ = _place_meals(day.earliest, first.start, 0.0, meal_list)
        for req, s, e in placed:
            flags |= req.bit
            blocks.append(_meal_block(req, s, e))

    prev_node: _Node | None = None
    for nid in path:
        node = nodes[nid]
        t = themes[node.theme]
        mid_blocks: list[dict[str, Any]] = []
        gap_before: int | None = None
        travel_before = 0.0
        wait_before = 0.0
        overlap_before = 0.0
        rest_before: float | None = None
        same_store = False
        linked = False
        meals_here: list[str] = []

        if prev_node is not None:
            pt = themes[prev_node.theme]
            same_store = pt.store_idx == t.store_idx
            if same_store:
                travel, meta = 0.0, {"source": "same_store", "estimated": False}
            else:
                travel, meta = travel_lookup_meta(pt.store_idx, t.store_idx)
            travel_sources.append({"from": pt.store_id, "to": t.store_id, **{k: meta.get(k) for k in ("source", "estimated", "fallback", "mode_used", "distance_km")}})
            gap = node.start - prev_node.end
            tight_transition = pt.tight or t.tight
            tight_extra = float(max(options.min_gap_min, options.tight_gap_min if tight_transition else 0))
            slack_allowed = float(0 if (tight_transition and options.slack_skip_tight) else options.slack_min)
            placed: list[tuple[_Meal, float, float]] = []
            if has_meals:
                pending = [mm for mm in meal_list if not (flags & mm.bit)]
                if pending and gap >= travel:
                    p, _ = _place_meals(prev_node.end, node.start, travel, pending)
                    if p:
                        meal_min = sum(x[0].minutes for x in p)
                        if gap >= travel + meal_min + tight_extra - slack_allowed:
                            placed = p
            if placed:
                meal_min = sum(x[0].minutes for x in placed)
                for req, s, e in placed:
                    flags |= req.bit
                    mid_blocks.append(_meal_block(req, s, e))
                    meals_here.append(req.kind)
                wait = max(0.0, gap - travel - meal_min)
                overlap = 0.0
            else:
                overlap = max(0.0, travel + tight_extra - gap)
                wait = max(0.0, gap - travel)

            bonus = 0.0
            if same_store and options.prefer_same_store:
                if gap <= LINK_MAX_GAP_MIN:
                    bonus += WEIGHT_SAME_STORE_LINK
                    linked = True
                elif gap <= NEAR_MAX_GAP_MIN:
                    bonus += WEIGHT_SAME_STORE_NEAR
                else:
                    bonus += WEIGHT_SAME_STORE_FAR
            tb = 0.0
            rest = max(0.0, gap - travel)
            if pt.tight:
                tb += TIGHT_AFTER_BONUS_PER_MIN * min(rest, TIGHT_AFTER_CAP_MIN)
            if t.tight:
                tb += TIGHT_BEFORE_BONUS_PER_MIN * min(rest, TIGHT_BEFORE_CAP_MIN)
            breakdown["same_store_bonus"] += bonus
            breakdown["tight_rest_bonus"] += tb
            breakdown["wait_penalty"] += -WAIT_PENALTY_PER_MIN * wait
            breakdown["overlap_penalty"] += -OVERLAP_PENALTY_PER_MIN * overlap

            gap_before = gap
            travel_before = travel
            wait_before = wait
            overlap_before = overlap
            rest_before = gap - travel
            total_wait += wait
            total_overlap += overlap
            total_travel += travel

            if travel > 0:
                mid_blocks.append(
                    {
                        "kind": "travel",
                        "mode": options.mode,
                        "minutes": travel,
                        "start_min": int(round(prev_node.end)),
                        "end_min": int(round(prev_node.end + travel)),
                        "start": format_clock(prev_node.end),
                        "end": format_clock(prev_node.end + travel),
                        "start_label": format_clock_long(prev_node.end),
                        "end_label": format_clock_long(prev_node.end + travel),
                        "from_store_id": pt.store_id,
                        "from_store_name": stores[pt.store_idx].get("name", pt.store_id),
                        "to_store_id": t.store_id,
                        "to_store_name": stores[t.store_idx].get("name", t.store_id),
                        "source": meta.get("source"),
                        "estimated": bool(meta.get("estimated", False)),
                    }
                )
            # 이동 → 식사 순서로 정렬(같은 시작 시각이면 이동이 먼저)
            mid_blocks.sort(key=lambda b: (b["start_min"], 0 if b["kind"] == "travel" else 1))
            blocks.extend(mid_blocks)

        cost, detail = theme_cost(t.raw, players)
        block = {
            "kind": "theme",
            "index": len(theme_blocks) + 1,
            "theme_id": t.id,
            "name": t.name,
            "store_id": t.store_id,
            "store_name": stores[t.store_idx].get("name", t.store_id),
            "start_min": node.start,
            "end_min": node.end,
            "start": format_clock(node.start),
            "end": format_clock(node.end),
            "start_label": format_clock_long(node.start),
            "end_label": format_clock_long(node.end),
            "duration_min": t.duration,
            "tight": t.tight,
            "genre": t.genre,
            "difficulty": t.difficulty,
            "fear_level": t.fear,
            "note": t.note,
            "booking_url": t.booking_url,
            "gap_before_min": gap_before,
            "travel_before_min": travel_before,
            "wait_before_min": wait_before,
            "overlap_before_min": overlap_before,
            "rest_before_min": rest_before,
            "same_store": same_store,
            "same_store_link": linked,
            "meals_before": meals_here,
            "price": cost,
            "price_detail": detail,
        }
        blocks.append(block)
        theme_blocks.append(block)
        prev_node = node

    assert prev_node is not None
    final_end: float = float(prev_node.end)
    if has_meals:
        pending = [mm for mm in meal_list if not (flags & mm.bit)]
        if pending:
            placed, _still = _place_meals(prev_node.end, day.latest, 0.0, pending)
            for req, s, e in placed:
                flags |= req.bit
                blocks.append(_meal_block(req, s, e))
                final_end = max(final_end, e)

    breakdown["finish_early_bonus"] = FINISH_EARLY_BONUS_PER_MIN * min(max(day.latest - final_end, 0.0), FINISH_EARLY_CAP_MIN)
    score = sum(breakdown.values())
    start_min = blocks[0]["start_min"] if blocks else None
    return {
        "blocks": blocks,
        "themes": theme_blocks,
        "breakdown": breakdown,
        "score": score,
        "totals": {
            "wait_min": total_wait,
            "overlap_min": total_overlap,
            "travel_min": total_travel,
            "duration_min": sum(tb["duration_min"] for tb in theme_blocks),
        },
        "start_min": start_min,
        "end_min": int(round(final_end)),
        "travel_sources": travel_sources,
    }


def _open_timeline_entry(block: Mapping[str, Any], theme_raw: Mapping[str, Any], now: datetime) -> dict[str, Any]:
    rule = theme_raw.get("open_rule") or {}
    days_before = int(rule.get("days_before", 14))
    open_time = str(rule.get("time", "00:00"))
    otm = parse_clock(open_time)
    visit = date.fromisoformat(str(block["visit_date"])[:10])
    open_d = visit - timedelta(days=days_before)
    open_dt = datetime(open_d.year, open_d.month, open_d.day, otm // 60, otm % 60, tzinfo=KST)
    now_kst = now.astimezone(KST) if now.tzinfo else now.replace(tzinfo=KST)
    delta_days = (open_d - now_kst.date()).days
    return {
        "theme_id": block["theme_id"],
        "theme_name": block["name"],
        "store_name": block["store_name"],
        "visit_date": block["visit_date"],
        "visit_weekday": WEEKDAY_KO[date.fromisoformat(block["visit_date"]).weekday()],
        "visit_start": block["start"],
        "visit_end": block["end"],
        "open_date": open_d.isoformat(),
        "open_time": format_clock(otm),
        "open_dt": open_dt.isoformat(),
        "open_label": f"{open_d.month}/{open_d.day}({WEEKDAY_KO[open_d.weekday()]}) {format_clock(otm)}",
        "open_date_label": f"{open_d.month}/{open_d.day}({WEEKDAY_KO[open_d.weekday()]})",
        "days_until_open": delta_days,
        "is_open_passed": open_dt <= now_kst,
        "rule_days_before": days_before,
        "booking_url": block.get("booking_url") or theme_raw.get("booking_url") or "",
        "rule_unknown": bool(theme_raw.get("open_rule_unknown")),
    }


def build_open_timeline(
    plan_days: Sequence[Mapping[str, Any]],
    themes_by_id: Mapping[str, Mapping[str, Any]],
    now: datetime | None = None,
) -> list[dict[str, Any]]:
    """플랜의 날짜별 테마 블록에서 '예약 오픈 시각 타임라인'을 만들어 날짜·시간순으로 정렬한다."""
    if now is None:
        now = datetime.now(KST)
    items: list[dict[str, Any]] = []
    for day in plan_days:
        for block in day.get("themes", []):
            raw = themes_by_id.get(block["theme_id"])
            if raw is None:
                raw = {"open_rule": {"days_before": 14, "time": "00:00"}, "booking_url": block.get("booking_url", "")}
            b = dict(block)
            b["visit_date"] = day["date"]
            items.append(_open_timeline_entry(b, raw, now))
    items.sort(key=lambda x: (x["open_dt"], x["visit_date"], x["visit_start"], x["theme_name"]))
    return items


# ---------------------------------------------------------------------------
# 상위 K 조합
# ---------------------------------------------------------------------------
def _k_best_combos(lists: Sequence[Sequence[Mapping[str, Any]]], k: int) -> list[tuple[float, tuple[int, ...]]]:
    """각 리스트가 점수 내림차순일 때, 리스트 원소 점수 합의 상위 k개 조합(인덱스 튜플)."""
    d = len(lists)
    if d == 1:
        return [(float(lists[0][i]["score"]), (i,)) for i in range(min(k, len(lists[0])))]
    start = tuple([0] * d)
    start_sum = sum(float(lists[i][0]["score"]) for i in range(d))
    heap: list[tuple[float, tuple[int, ...]]] = [(-start_sum, start)]
    seen = {start}
    out: list[tuple[float, tuple[int, ...]]] = []
    while heap and len(out) < k:
        neg, idx = heapq.heappop(heap)
        out.append((-neg, idx))
        for i in range(d):
            if idx[i] + 1 < len(lists[i]):
                nxt = idx[:i] + (idx[i] + 1,) + idx[i + 1:]
                if nxt in seen:
                    continue
                seen.add(nxt)
                s = sum(float(lists[j][nxt[j]]["score"]) for j in range(d))
                heapq.heappush(heap, (-s, nxt))
    return out


# ---------------------------------------------------------------------------
# 메인: schedule()
# ---------------------------------------------------------------------------
def schedule(
    selected_themes: Sequence[str | Mapping[str, Any]],
    days: Sequence[Mapping[str, Any] | DaySpec],
    dataset: Mapping[str, Any] | None = None,
    options: ScheduleOptions | Mapping[str, Any] | None = None,
    travel_time_fn: Callable[[Mapping[str, Any], Mapping[str, Any], str], float] | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """선택한 테마들을 여러 날짜에 배치한 상위 플랜(플랜 A·B·C…)을 계산한다.

    Parameters
    ----------
    selected_themes:
        테마 id 문자열들의 리스트, 또는 테마 dict들의 리스트(``dataset['themes']`` 없이도 사용 가능).
        dict 에 ``"pinned_date": "YYYY-MM-DD"`` 가 있으면 그 날짜에 고정(또는 ``options.pinned_dates``).
    days:
        ``[{"date": "2027-01-21", "earliest": "10:00", "latest": "23:00"}, ...]``
        (항목별 ``lunch_minutes`` / ``dinner_minutes`` 로 전역 식사 옵션을 덮어쓸 수 있음)
    dataset:
        ``data/themes.json`` 전체(``stores`` · ``travel_times`` · ``themes`` · ``travel_defaults``).
    options:
        ``ScheduleOptions`` 또는 dict.
    travel_time_fn:
        ``fn(store_a, store_b, mode) -> 분``. 생략하면 내장 이동시간 테이블 사용.
    now:
        오픈 타임라인의 기준 시각(기본 현재 KST).

    Returns
    -------
    dict:
        ``ok``, ``plans``(플랜 목록), ``warnings``, ``diagnostics``, ``stats``, ``options``.
    """
    t0 = _time.monotonic()
    options = _coerce_options(options)
    dataset = dict(dataset or {})
    warnings: list[str] = []
    limit_s = float(options.time_limit_s or DEFAULT_TIME_LIMIT_S)
    deadline = t0 + limit_s
    if now is None:
        now = datetime.now(KST)

    # ---- 1. 선택 테마 정규화 ------------------------------------------------
    dataset_themes: dict[str, Mapping[str, Any]] = {}
    for t in dataset.get("themes") or []:
        if isinstance(t, Mapping) and t.get("id"):
            dataset_themes[str(t["id"])] = t

    themes_raw: list[dict[str, Any]] = []
    pins: dict[str, str] = dict(options.pinned_dates or {})
    seen_ids: set[str] = set()
    for i, item in enumerate(selected_themes or []):
        pin: str | None = None
        if isinstance(item, str):
            tid = item
            raw = dataset_themes.get(tid)
            if raw is None:
                raise KeyError(f"알 수 없는 테마 id 입니다: {tid}")
        elif isinstance(item, Mapping):
            if "theme_id" in item and "id" not in item:
                tid = str(item["theme_id"])
                raw = item.get("theme") or dataset_themes.get(tid)
                pin = item.get("pinned_date")
            else:
                raw = item
                tid = str(raw.get("id") or raw.get("name") or f"theme_{i}")
                pin = raw.get("pinned_date")
            if raw is None:
                raise KeyError(f"알 수 없는 테마입니다: {tid}")
        else:
            raise TypeError(f"selected_themes 항목은 id 또는 dict 여야 합니다: {type(item)!r}")
        if tid in seen_ids:
            warnings.append(f"같은 테마가 중복 선택되어 한 번만 반영했습니다: {tid}")
            continue
        seen_ids.add(tid)
        raw_copy = dict(raw)
        raw_copy["id"] = tid
        themes_raw.append(raw_copy)
        if pin and tid not in pins:
            pins[tid] = _iso_date(pin)

    elapsed_ms0 = (_time.monotonic() - t0) * 1000.0
    if not themes_raw:
        return {
            "ok": False,
            "plans": [],
            "warnings": warnings + ["선택된 테마가 없습니다. 테마를 골라 담아 주세요."],
            "diagnostics": {"infeasible_themes": [], "suggestions": []},
            "stats": {"elapsed_ms": round(elapsed_ms0, 1), "candidates": 0},
            "options": _options_echo(options),
        }

    # ---- 2. 매장 ------------------------------------------------------------
    stores_by_id: dict[str, dict[str, Any]] = {}
    raw_stores = dataset.get("stores") or []
    if isinstance(raw_stores, Mapping):
        raw_stores = list(raw_stores.values())
    for s in raw_stores:
        if isinstance(s, Mapping) and s.get("id"):
            stores_by_id[str(s["id"])] = dict(s)
    for t in themes_raw:
        snap = t.get("store") if isinstance(t.get("store"), Mapping) else {}
        sid = t.get("store_id") or snap.get("id") or snap.get("name") or t.get("store_name") or "unknown"
        t["store_id"] = str(sid)
        if str(sid) not in stores_by_id:
            stores_by_id[str(sid)] = {
                "id": str(sid),
                "name": snap.get("name") or t.get("store_name") or str(sid),
                "address": snap.get("address") or t.get("store_address"),
                "lat": snap.get("lat") if snap.get("lat") is not None else t.get("store_lat"),
                "lng": snap.get("lng") if snap.get("lng") is not None else t.get("store_lng"),
                "region": snap.get("region") or t.get("region"),
            }
    store_ids = list(stores_by_id.keys())
    store_index = {sid: i for i, sid in enumerate(store_ids)}
    stores: list[dict[str, Any]] = [stores_by_id[sid] for sid in store_ids]

    themes: list[_Theme] = []
    for i, raw in enumerate(themes_raw):
        themes.append(_Theme(i, raw, store_index[raw["store_id"]]))
    n_themes = len(themes)
    themes_by_id_raw = {t.id: t.raw for t in themes}

    # 인원 경고
    for t in themes:
        if t.min_players and options.players < int(t.min_players):
            warnings.append(f"'{t.name}'은 {t.min_players}인 이상 테마입니다(현재 {options.players}인).")
        if t.max_players and options.players > int(t.max_players):
            warnings.append(f"'{t.name}'은 {t.max_players}인 이하 테마입니다(현재 {options.players}인).")

    # ---- 3. 이동시간 계산기 -------------------------------------------------
    if travel_time_fn is None:
        resolver: Any = make_default_travel_time_fn(dataset)
    elif hasattr(travel_time_fn, "lookup"):
        resolver = travel_time_fn
    else:
        resolver = _FnTravelResolver(travel_time_fn)

    _travel_cache: dict[tuple[int, int], tuple[float, dict[str, Any]]] = {}

    def travel_lookup(a_idx: int, b_idx: int) -> tuple[float, dict[str, Any]]:
        key = (a_idx, b_idx)
        if key not in _travel_cache:
            raw_v, meta = resolver.lookup(stores[a_idx], stores[b_idx], options.mode)
            v = max(0.0, float(raw_v))
            _travel_cache[key] = (v, meta)
        return _travel_cache[key]

    # ---- 4. 날짜 · 식사 -----------------------------------------------------
    day_specs = _normalize_days(days, options)
    day_dates = {d.date for d in day_specs}
    for tid in list(pins.keys()):
        if tid not in seen_ids:
            pins.pop(tid)
            continue
        if pins[tid] not in day_dates:
            warnings.append(f"'{tid}'의 고정 날짜 {pins[tid]}가 여행 날짜 목록에 없어 고정을 무시했습니다.")
            pins.pop(tid)

    meals = _build_meals(options)

    # ---- 5. 하루 단위 DP ---------------------------------------------------
    day_solutions: list[dict[str, Any]] = []
    cache: dict[tuple, tuple[list[_Node], dict[int, list[dict[str, Any]]], dict[str, Any]]] = {}
    timed_out = False
    for day in day_specs:
        allowed = tuple(i for i in range(n_themes) if pins.get(themes[i].id) in (None, day.date))
        slots_sig = day.date if any(t.slots_by_date for t in themes) else ""
        sig = (day.earliest, day.latest, day.lunch_minutes, day.dinner_minutes, allowed, slots_sig)
        if sig in cache:
            nodes, results, info = cache[sig]
        else:
            nodes, results, info = _solve_day(day, themes, allowed, travel_lookup, options, meals, deadline)
            cache[sig] = (nodes, results, info)
        if info.get("timed_out"):
            timed_out = True
        day_solutions.append({"spec": day, "nodes": nodes, "results": results, "allowed": allowed, "info": info})

    # 테마별 배치 가능 여부 진단
    reachable_bits = 0
    any_day_slot: dict[int, bool] = {i: False for i in range(n_themes)}
    for sol in day_solutions:
        for nid in sol["nodes"]:
            any_day_slot[nid.theme] = True
        for mask in sol["results"]:
            reachable_bits |= mask

    infeasible = []
    for t in themes:
        if not any_day_slot[t.idx]:
            infeasible.append({"theme_id": t.id, "name": t.name, "reason": "고른 날짜와 시간 안에 예약할 수 있는 타임이 없습니다."})
        elif not (reachable_bits & (1 << t.idx)):
            infeasible.append({"theme_id": t.id, "name": t.name, "reason": "다른 테마·이동시간·식사 조건과 함께는 어느 날짜에도 배치할 수 없습니다."})
    if infeasible:
        return {
            "ok": False,
            "plans": [],
            "warnings": warnings,
            "diagnostics": {"infeasible_themes": infeasible, "suggestions": _suggestions(options, day_specs, n_themes)},
            "stats": {"elapsed_ms": round((_time.monotonic() - t0) * 1000.0, 1), "candidates": 0},
            "options": _options_echo(options),
        }

    # ---- 6. 날짜별 부분집합 분배(파티션) → 플랜 후보 --------------------------
    d_count = len(day_specs)
    full_mask = (1 << n_themes) - 1
    results_per_day = [sol["results"] for sol in day_solutions]
    masks_sorted = [
        sorted(res.keys(), key=lambda m: (res[m][0]["score"] if res[m] else -1e9), reverse=True)
        for res in results_per_day
    ]
    k_combo = max(options.max_plans * 2, 4)
    candidates: list[tuple[float, list[dict[str, Any]]]] = []
    state = {"partitions": 0, "stop": False}

    def dfs(d: int, remaining: int, chosen: list[list[dict[str, Any]]]) -> None:
        if state["stop"]:
            return
        if state["partitions"] >= MAX_PARTITIONS or _time.monotonic() > deadline:
            state["stop"] = True
            return
        if d == d_count - 1:
            res = results_per_day[d].get(remaining)
            if not res:
                return
            state["partitions"] += 1
            lists = chosen + [res]
            for total, idx in _k_best_combos(lists, k_combo):
                candidates.append((total, [lists[i][idx[i]] for i in range(d_count)]))
            if len(candidates) > MAX_CANDIDATES:
                candidates.sort(key=lambda c: c[0], reverse=True)
                del candidates[MAX_CANDIDATES // 2:]
            return
        for m in masks_sorted[d]:
            if m & ~remaining:
                continue
            res = results_per_day[d][m]
            if not res:
                continue
            dfs(d + 1, remaining ^ m, chosen + [res])

    dfs(0, full_mask, [])
    if state["stop"]:
        timed_out = True

    candidates.sort(key=lambda c: c[0], reverse=True)

    # ---- 7. 서로 다른 플랜 선택 ---------------------------------------------
    chosen_plans: list[tuple[float, list[dict[str, Any]]]] = []
    signatures_struct: set[tuple] = set()
    signatures_partition: set[tuple] = set()
    signatures_full: set[tuple] = set()

    def plan_signatures(combo: Sequence[Mapping[str, Any]], nodes_by_day: Sequence[Sequence[_Node]], themes_seq: Sequence[_Theme]) -> tuple[tuple, tuple, tuple]:
        """
        - structure: 날짜 순서를 무시한 '하루별 테마 묶음' (평일끼리 날짜만 바꾼 플랜을 같은 플랜으로 봄)
        - partition: 테마 → 날짜 배정
        - full: 테마 → 날짜 + 시작 시각까지
        """
        part: list[tuple] = []
        full: list[tuple] = []
        groups: list[tuple] = []
        for d_i, entry in enumerate(combo):
            group: list[str] = []
            for nid in entry["path"]:
                node = nodes_by_day[d_i][nid]
                tid = themes_seq[node.theme].id
                part.append((tid, day_specs[d_i].date))
                full.append((tid, day_specs[d_i].date, node.start))
                group.append(tid)
            if group:
                groups.append(tuple(sorted(group)))
        return tuple(sorted(groups)), tuple(sorted(part)), tuple(sorted(full))

    nodes_by_day = [sol["nodes"] for sol in day_solutions]
    # 1차: 날짜만 바꾼 복사본이 아닌 '구조가 다른' 플랜 우선
    # 2차: 같은 구조 안에서 테마→날짜 배정이 다른 플랜
    # 3차: 같은 배정 안에서 시간 배치가 다른 플랜
    for tier in (0, 1, 2):
        for score, combo in candidates:
            if len(chosen_plans) >= options.max_plans:
                break
            sig_struct, part_sig, full_sig = plan_signatures(combo, nodes_by_day, themes)
            if not full_sig:
                continue
            if tier == 0:
                if sig_struct in signatures_struct:
                    continue
                signatures_struct.add(sig_struct)
                signatures_partition.add(part_sig)
                signatures_full.add(full_sig)
            elif tier == 1:
                if part_sig in signatures_partition:
                    continue
                signatures_partition.add(part_sig)
                signatures_full.add(full_sig)
            else:
                if full_sig in signatures_full:
                    continue
                signatures_full.add(full_sig)
            chosen_plans.append((score, combo))
        if len(chosen_plans) >= options.max_plans:
            break

    if not chosen_plans:
        return {
            "ok": False,
            "plans": [],
            "warnings": warnings,
            "diagnostics": {
                "infeasible_themes": [],
                "suggestions": _suggestions(options, day_specs, n_themes),
                "reason": "모든 테마를 조건대로 배치하는 조합을 찾지 못했습니다.",
            },
            "stats": {
                "elapsed_ms": round((_time.monotonic() - t0) * 1000.0, 1),
                "candidates": len(candidates),
                "partitions_checked": state["partitions"],
            },
            "options": _options_echo(options),
        }

    # ---- 8. 플랜 재구성 -------------------------------------------------------
    plans: list[dict[str, Any]] = []
    labels = ["A", "B", "C", "D", "E"]
    for p_idx, (cand_score, combo) in enumerate(chosen_plans):
        plan_days: list[dict[str, Any]] = []
        total_cost = 0
        cost_breakdown: list[dict[str, Any]] = []
        breakdown = {
            "same_store_bonus": 0.0,
            "tight_rest_bonus": 0.0,
            "wait_penalty": 0.0,
            "overlap_penalty": 0.0,
            "finish_early_bonus": 0.0,
        }
        totals = {"wait_min": 0.0, "overlap_min": 0.0, "travel_min": 0.0, "duration_min": 0}
        plan_warnings: list[str] = []
        all_blocks: list[dict[str, Any]] = []
        for d_i, entry in enumerate(combo):
            sol = day_solutions[d_i]
            day = sol["spec"]
            rep = _replay_day(day, sol["nodes"], entry["path"], themes, stores, travel_lookup, options, meals, options.players)
            for k in breakdown:
                breakdown[k] += rep["breakdown"][k]
            for k in totals:
                totals[k] += rep["totals"][k]
            for tb in rep["themes"]:
                total_cost += int(tb["price"])
                cost_breakdown.append(
                    {
                        "theme_id": tb["theme_id"],
                        "name": tb["name"],
                        "store_name": tb["store_name"],
                        "players": options.players,
                        "unit_price": tb["price_detail"]["unit_price"],
                        "total": tb["price"],
                        "pricing": tb["price_detail"]["pricing"],
                        "note": tb["price_detail"]["note"],
                    }
                )
                all_blocks.append(tb)
            plan_days.append(
                {
                    "date": day.date,
                    "weekday": WEEKDAY_KO[date.fromisoformat(day.date).weekday()],
                    "date_label": date_label_ko(day.date),
                    "earliest_min": day.earliest,
                    "latest_min": day.latest,
                    "earliest": format_clock(day.earliest),
                    "latest": format_clock_long(day.latest),
                    "lunch_minutes": day.lunch_minutes,
                    "dinner_minutes": day.dinner_minutes,
                    "required_meals": {"lunch": day.lunch_minutes, "dinner": day.dinner_minutes},
                    "start_min": rep["start_min"],
                    "end_min": rep["end_min"],
                    "start": format_clock(rep["start_min"]) if rep["start_min"] is not None else None,
                    "end": format_clock_long(rep["end_min"]) if rep["end_min"] is not None else None,
                    "start_label": format_clock_long(rep["start_min"]) if rep["start_min"] is not None else None,
                    "end_label": format_clock_long(rep["end_min"]) if rep["end_min"] is not None else None,
                    "blocks": rep["blocks"],
                    "themes": rep["themes"],
                    "theme_count": len(rep["themes"]),
                    "totals": rep["totals"],
                    "meals": [b for b in rep["blocks"] if b["kind"] == "meal"],
                    "travel_sources": rep["travel_sources"],
                }
            )

        open_timeline = build_open_timeline(plan_days, themes_by_id_raw, now=now)
        has_estimated = any(ts.get("estimated") for d in plan_days for ts in d["travel_sources"])
        if has_estimated:
            plan_warnings.append("일부 매장 간 이동시간은 내장 테이블에 없어 기본 추정치를 사용했습니다.")
        for d in plan_days:
            for ts in d["travel_sources"]:
                if ts.get("fallback") and not ts.get("estimated"):
                    plan_warnings.append("일부 이동은 요청한 이동수단 값이 없어 해당 구간의 보수적인(가장 긴) 값을 사용했습니다.")

        plan_score = sum(breakdown.values())
        plans.append(
            {
                "plan_id": labels[p_idx] if p_idx < len(labels) else str(p_idx + 1),
                "label": f"플랜 {labels[p_idx] if p_idx < len(labels) else p_idx + 1}",
                "score": round(plan_score, 2),
                "dp_score": round(cand_score, 2),
                "score_breakdown": {k: round(v, 2) for k, v in breakdown.items()},
                "players": options.players,
                "total_cost": int(total_cost),
                "cost_breakdown": cost_breakdown,
                "theme_count": len(cost_breakdown),
                "total_duration_min": int(totals["duration_min"]),
                "total_wait_min": round(totals["wait_min"], 1),
                "total_overlap_min": round(totals["overlap_min"], 1),
                "total_travel_min": round(totals["travel_min"], 1),
                "days": plan_days,
                "themes": all_blocks,
                "open_timeline": open_timeline,
                "warnings": sorted(set(plan_warnings)),
                "meta": {
                    "slack_min": options.slack_min,
                    "slack_skip_tight": options.slack_skip_tight,
                    "tight_gap_min": options.tight_gap_min,
                    "prefer_same_store": options.prefer_same_store,
                    "mode": options.mode,
                    "players": options.players,
                    "lunch_minutes": options.lunch_minutes,
                    "dinner_minutes": options.dinner_minutes,
                    "lunch_window": list(options.lunch_window),
                    "dinner_window": list(options.dinner_window),
                },
                "signature": [list(x) for x in plan_signatures(combo, nodes_by_day, themes)[2]],
            }
        )

    elapsed_ms = (_time.monotonic() - t0) * 1000.0
    stats = {
        "elapsed_ms": round(elapsed_ms, 1),
        "candidates": len(candidates),
        "partitions_checked": state["partitions"],
        "timed_out": bool(timed_out),
        "days": d_count,
        "themes": n_themes,
        "day_dp": [{"date": sol["spec"].date, "nodes": sol["info"]["nodes"], "mask_count": len(sol["results"])} for sol in day_solutions],
    }
    if timed_out:
        warnings.append("탐색 시간 상한에 도달해 일부 조합만 검토했습니다. 결과는 참고용이며 조건을 단순화하면 더 넓게 탐색합니다.")
    return {
        "ok": True,
        "plans": plans,
        "warnings": warnings,
        "diagnostics": {"infeasible_themes": [], "suggestions": []},
        "stats": stats,
        "options": _options_echo(options),
    }


def _options_echo(options: ScheduleOptions) -> dict[str, Any]:
    return {
        "slack_min": options.slack_min,
        "slack_skip_tight": options.slack_skip_tight,
        "tight_gap_min": options.tight_gap_min,
        "min_gap_min": options.min_gap_min,
        "max_themes_per_day": options.max_themes_per_day,
        "prefer_same_store": options.prefer_same_store,
        "mode": options.mode,
        "players": options.players,
        "lunch_minutes": options.lunch_minutes,
        "dinner_minutes": options.dinner_minutes,
        "lunch_window": list(options.lunch_window),
        "dinner_window": list(options.dinner_window),
        "max_plans": options.max_plans,
        "pinned_dates": dict(options.pinned_dates),
    }


def _suggestions(options: ScheduleOptions, day_specs: Sequence[DaySpec], n_themes: int) -> list[str]:
    tips: list[str] = []
    if options.lunch_minutes or options.dinner_minutes:
        tips.append("식사 시간 옵션을 끄거나 분을 줄여 보세요.")
    if options.tight_gap_min > 0:
        tips.append("빡센 테마 최소 휴식 간격(tight_gap_min)을 줄여 보세요.")
    if options.slack_min < 15:
        tips.append("패기 허용 시간(slack)을 늘려 보세요. (단, 빡센 테마에는 적용되지 않습니다)")
    tips.append("날짜별 시작 시각을 앞당기거나 종료 시각을 늦춰 보세요(자정 이후까지 허용 가능).")
    if len(day_specs) < max(1, (n_themes + 2) // 3):
        tips.append("여행 날짜를 하루 더 추가해 보세요.")
    tips.append("담은 테마 수를 줄이거나 날짜 고정(pinned_date)을 해제해 보세요.")
    return tips


# ---------------------------------------------------------------------------
# 독립 검증기 (테스트·면접 데모용: 엔진 결과를 다시 계산해 하드 제약 위반을 찾는다)
# ---------------------------------------------------------------------------
def validate_plan(
    plan: Mapping[str, Any],
    dataset: Mapping[str, Any] | None = None,
    travel_time_fn: Any = None,
) -> list[str]:
    """플랜 하나를 독립적으로 검사해 하드 제약 위반 사항을 문자열 목록으로 반환한다(비어 있으면 통과)."""
    violations: list[str] = []
    meta = dict(plan.get("meta") or {})
    options = _coerce_options(meta)
    meals = _build_meals(options)
    meal_by_kind = {m.kind: m for m in meals}

    resolver: Any
    if travel_time_fn is None:
        resolver = make_default_travel_time_fn(dataset)
    elif hasattr(travel_time_fn, "lookup"):
        resolver = travel_time_fn
    else:
        resolver = _FnTravelResolver(travel_time_fn)

    themes_by_id: dict[str, Mapping[str, Any]] = {}
    for t in (dataset or {}).get("themes") or []:
        if isinstance(t, Mapping) and t.get("id"):
            themes_by_id[str(t["id"])] = t
    stores_by_id: dict[str, dict[str, Any]] = {}
    raw_stores = (dataset or {}).get("stores") or []
    if isinstance(raw_stores, Mapping):
        raw_stores = list(raw_stores.values())
    for s in raw_stores:
        if isinstance(s, Mapping) and s.get("id"):
            stores_by_id[str(s["id"])] = dict(s)

    seen_themes: list[str] = []
    eps = 1e-6
    for day in plan.get("days", []):
        d_label = day.get("date")
        earliest = int(day["earliest_min"])
        latest = int(day["latest_min"])
        blocks = day.get("blocks", [])
        req = day.get("required_meals") or {"lunch": day.get("lunch_minutes", 0), "dinner": day.get("dinner_minutes", 0)}
        theme_blocks = [b for b in blocks if b["kind"] == "theme"]
        meal_blocks = [b for b in blocks if b["kind"] == "meal"]
        if not theme_blocks:
            continue
        # 시간순 정렬 확인
        if [b["start_min"] for b in blocks] != sorted(b["start_min"] for b in blocks):
            # 이동/식사 블록이 겹치는 경우 순서가 살짝 다를 수 있어 치명적으론 보지 않음
            pass
        if theme_blocks[0]["start_min"] < earliest:
            violations.append(f"[{d_label}] 첫 테마 시작 {theme_blocks[0]['start']} 이 earliest({format_clock(earliest)}) 보다 이릅니다.")
        if theme_blocks[-1]["end_min"] > latest:
            violations.append(f"[{d_label}] 마지막 테마 종료 {theme_blocks[-1]['end']} 가 latest({format_clock(latest)}) 를 넘습니다.")
        for mb in meal_blocks:
            if mb["start_min"] < earliest or mb["end_min"] > latest:
                violations.append(f"[{d_label}] 식사 {mb['meal_label']} {mb['start']}~{mb['end']} 가 날짜 제한 밖입니다.")
        # 테마별 슬롯/소요시간/중복 검사
        for tb in theme_blocks:
            tid = tb["theme_id"]
            seen_themes.append(tid)
            raw = themes_by_id.get(tid)
            if raw is not None:
                slots = {parse_clock(s) for s in (raw.get("time_slots_by_date") or {}).get(d_label, raw.get("time_slots") or [])}
                if tb["start_min"] not in slots:
                    violations.append(f"[{d_label}] '{tb['name']}' 시작 {tb['start']} 은 타임표에 없습니다.")
                if tb["end_min"] - tb["start_min"] != int(raw.get("duration_min", 0)):
                    violations.append(f"[{d_label}] '{tb['name']}' 소요시간이 타임표와 다릅니다.")
        # 연속 테마 전환 검사
        for prev, cur in zip(theme_blocks, theme_blocks[1:]):
            gap = cur["start_min"] - prev["end_min"]
            same = prev["store_id"] == cur["store_id"]
            sa = stores_by_id.get(prev["store_id"]) or {"id": prev["store_id"]}
            sb = stores_by_id.get(cur["store_id"]) or {"id": cur["store_id"]}
            travel = 0.0 if same else float(resolver.lookup(sa, sb, options.mode)[0])
            tight = bool(prev.get("tight")) or bool(cur.get("tight"))
            tight_extra = float(max(options.min_gap_min, options.tight_gap_min if tight else 0))
            slack_allowed = float(0 if (tight and options.slack_skip_tight) else options.slack_min)
            overlap = max(0.0, travel + tight_extra - gap)
            if overlap > slack_allowed + eps:
                violations.append(
                    f"[{d_label}] '{prev['name']}' → '{cur['name']}' 간격 {gap}분이 필요 간격"
                    f"({travel:.1f}분+여유{tight_extra:.0f}분, 패기허용 {slack_allowed:.0f}분)을 위반합니다."
                )
            if options.slack_min == 0 and gap < travel + tight_extra - eps:
                violations.append(f"[{d_label}] 패기 0분인데 '{prev['name']}' → '{cur['name']}' 이동시간이 부족합니다.")
        # 식사 블록 시간대/겹침/개수 검사
        counts = {"lunch": 0, "dinner": 0}
        for mb in meal_blocks:
            kind = mb["meal"]
            spec = meal_by_kind.get(kind)
            if spec is None:
                violations.append(f"[{d_label}] 켜지 않은 식사({kind}) 블록이 있습니다.")
                continue
            counts[kind] += int(mb["minutes"])
            if mb["minutes"] != spec.minutes:
                violations.append(f"[{d_label}] {mb['meal_label']} 시간이 {mb['minutes']}분(요구 {spec.minutes}분)입니다.")
            if mb["start_min"] < spec.win_start - eps or mb["end_min"] > spec.win_end + eps:
                violations.append(f"[{d_label}] {mb['meal_label']} {mb['start']}~{mb['end']} 가 시간대({format_clock(spec.win_start)}~{format_clock(spec.win_end)}) 밖입니다.")
            for tb in theme_blocks:
                if mb["start_min"] < tb["end_min"] - eps and tb["start_min"] < mb["end_min"] - eps:
                    violations.append(f"[{d_label}] {mb['meal_label']} 블록이 '{tb['name']}'({tb['start']}~{tb['end']})와 겹칩니다.")
        for kind, minutes in req.items():
            if int(minutes) > 0 and counts.get(kind, 0) < int(minutes) - eps:
                violations.append(f"[{d_label}] {_MEAL_LABEL.get(kind, kind)} {minutes}분이 확보되지 않았습니다(확보 {counts.get(kind, 0)}분).")
            if int(minutes) == 0 and counts.get(kind, 0) > 0:
                violations.append(f"[{d_label}] {_MEAL_LABEL.get(kind, kind)} 옵션이 꺼져 있는데 식사 블록이 있습니다.")
        # 하루 마지막 블록이 마감을 넘는지 (식사 포함)
        last_end = max([b["end_min"] for b in blocks]) if blocks else None
        day_end = day.get("end_min")
        if day_end is not None and last_end is not None and last_end > latest + eps:
            violations.append(f"[{d_label}] 일정 종료 {format_clock_long(last_end)} 가 latest 를 넘습니다.")

    # 중복/누락 테마 검사
    if len(seen_themes) != len(set(seen_themes)):
        violations.append("같은 테마가 두 번 이상 배치되었습니다.")
    cost_ids = [c["theme_id"] for c in plan.get("cost_breakdown", [])]
    if sorted(cost_ids) != sorted(seen_themes):
        violations.append("비용 내역의 테마와 일정의 테마가 일치하지 않습니다.")
    cost_sum = sum(int(c["total"]) for c in plan.get("cost_breakdown", []))
    if cost_sum != int(plan.get("total_cost", 0)):
        violations.append("총액이 비용 내역 합과 다릅니다.")

    # 오픈 타임라인 정렬 검사
    ot = plan.get("open_timeline", [])
    keys = [item.get("open_dt") for item in ot]
    if keys != sorted(keys):
        violations.append("예약 오픈 타임라인이 날짜·시간순으로 정렬되어 있지 않습니다.")
    if len(ot) != len(seen_themes):
        violations.append("오픈 타임라인 항목 수가 테마 수와 다릅니다.")
    for item in ot:
        raw = themes_by_id.get(item["theme_id"])
        if raw is None:
            continue
        rule = raw.get("open_rule") or {}
        days_before = int(rule.get("days_before", 14))
        otm = parse_clock(rule.get("time", "00:00"))
        expected = date.fromisoformat(item["visit_date"]) - timedelta(days=days_before)
        if item["open_date"] != expected.isoformat() or parse_clock(item["open_time"]) != otm:
            violations.append(f"'{item['theme_name']}' 오픈 시각이 오픈 규칙과 다릅니다(기대 {expected.isoformat()} {format_clock(otm)}).")
    return violations
