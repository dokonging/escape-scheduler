"""ai/evaluate.py — AI 가 요청을 얼마나 잘 알아듣는지 채점한다.

evals/cases.json 의 문장마다 정답 조건이 있다. 대부분은 고칠 때 보는 연습 문장이고, "new" 표시가 있는 10문장은 고칠 때 보지 않고 확인에만 쓴다. 앱이 실제로 쓰는 길(첫 요청은 parse_request, 일정이 있으면 agent)을 그대로 부르고,
확인 카드에 뜰 변경안을 정답과 비교한다. 날짜와 테마 목록을 고정해 두어 언제 돌려도 같은 문제가 된다.

항목마다 "정답에 있거나 결과에 나온 것"만 센다. 말하지 않은 조건을 바꾸면 그 항목은 틀린 것이다.
"""

from __future__ import annotations

import hashlib
import json
import time
from datetime import date
from pathlib import Path
from typing import Any, Callable, Sequence

import engine

from . import agent, client, parse_request

CASES_PATH = Path(__file__).resolve().parents[1] / "evals" / "cases.json"
OPTIONS = {"players": 2, "mode": "auto", "prefer_same_store": True, "max_plans": 3}
ITEMS = {"date": "날짜", "time": "시간대·비울 시간", "theme": "테마", "option": "인원·이동·스타일", "ask": "되묻기", "refuse": "못 하는 일 안내"}
# 2026-12-31 확인한 유료 등급 요금(100만 토큰당 달러). 무료 등급에서는 0원이다
PRICE = {"gemini-3.5-flash-lite": (0.30, 2.50)}


def load(path: Path = CASES_PATH) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def version() -> str:
    """지시문이 바뀌면 달라지는 표시. 어느 지시문으로 잰 결과인지 구별한다."""
    return hashlib.sha256((parse_request.SYSTEM + agent.SYSTEM + json.dumps([parse_request.SCHEMA, agent.TOOLS], ensure_ascii=False)).encode()).hexdigest()[:6]


def context(case: dict[str, Any], data: dict[str, Any]) -> dict[str, Any]:
    state = data["states"][case.get("state", "empty")]
    names = {t["id"]: t["name"] for t in data["catalog"]}
    trip = [{"date": d, "start": None, "end": None} for d in state["trip"]] if state["trip"] else None
    return {"today": date.fromisoformat(data["today"]), "trip": trip, "options": dict(OPTIONS), "style": "tight", "cart": {t: names[t] for t in state["cart"]}, "paces": {}, "catalog": data["catalog"]}


def plan_summary(ctx: dict[str, Any]) -> dict[str, Any]:
    """'두 번째 테마'를 가리킬 수 있게 하는, 이미 짜 둔 일정."""
    shows = {t["id"]: parse_request.with_store(t["name"], t["store"]) for t in ctx["catalog"]}
    days = [d["date"] for d in ctx["trip"]]
    themes = [{"no": i, "id": tid, "name": shows[tid], "date": days[min(i // 3, 1)], "day": engine.date_label_ko(days[min(i // 3, 1)]), "start": f"{11 + 2 * i}:00", "end": f"{12 + 2 * i}:00", "wait": "0분", "need_early": "0분"} for i, tid in enumerate(ctx["cart"], 1)]
    return {"status": "계산 완료", "plans": [{"plan": "플랜 A", "themes": themes, "total_wait": "0분", "total_cost": "미확인", "moves": [], "violations": []}], "warnings": []}


def answer(case: dict[str, Any], data: dict[str, Any], key: str, model: str | None, allow: Callable[[], bool]) -> dict[str, Any]:
    """앱과 같은 길로 물어본 결과 {"draft", "ask", "refuse", "missing", "error"}. 키가 비어 있으면 AI 없이 규칙만 쓴 결과이다."""
    ctx = context(case, data)
    if ctx["trip"] and key:
        box = agent.Toolbox(ctx, lambda d: ["조건이 바뀜"], lambda: plan_summary(ctx), lambda: {"checked": []}, None)
        try:
            reply = agent.respond(case["text"], box, plan_summary(ctx), [], 0, key, model, allow)
        except client.AIError as exc:
            return {"draft": parse_request.empty_draft(), "ask": False, "refuse": False, "missing": False, "error": exc.kind}
        notes = " ".join(box.notes)
        draft = box.draft or parse_request.empty_draft()
        asked = bool(draft["questions"]) or ("?" in reply and not parse_request.has_changes(draft))
        return {"draft": draft, "ask": asked, "refuse": parse_request.CANNOT in reply, "reply": reply, "missing": bool(parse_request.missing_themes(notes)), "error": None}
    error = None
    if key and not allow():
        key, error = "", "limit"
    failed: list[str] = []

    def generate(*args: Any) -> dict[str, Any]:
        if not key:   # '규칙만' 점수에는 어떤 경우에도 AI 를 쓰지 않는다
            raise client.AIError("no_key", "")
        try:
            return client.generate_json(*args)
        except client.AIError as exc:
            failed.append(exc.kind)
            raise

    draft, _ = parse_request.parse_request(case["text"], ctx, key, model, generate)
    unsupported = [u for u in draft["unsupported"] if u != parse_request.MEAL_NOTE]
    return {"draft": draft, "ask": bool(draft["questions"]) or parse_request.MEAL_NOTE in draft["unsupported"], "refuse": bool(unsupported), "missing": bool(parse_request.missing_themes(" ".join(draft["rejected"]))), "error": error or (failed[0] if failed else None)}


def grade(case: dict[str, Any], got: dict[str, Any]) -> dict[str, bool]:
    """항목별 정답 여부. 정답에도 결과에도 없는 항목은 넣지 않는다."""
    want, draft, free = case["want"], got["draft"], case.get("free", [])
    options = {k: v for k, v in draft["options"].items() if v != OPTIONS[k]}   # 이미 그 값인 조건은 바뀐 것이 아니다
    pairs = {
        "date": (want.get("dates"), draft["trip_dates"]),
        "time": (want.get("days", {}), {d: {k: [list(b) for b in v] if k == "busy" else v for k, v in w.items()} for d, w in draft["days"].items() if w}),
        "theme": (
            [sorted(want.get("add", [])), sorted(want.get("remove", [])), want.get("pins", {}), want.get("paces", {})],
            [sorted(draft["add"]), sorted(draft["remove"]), draft["pins"], draft["paces"]],
        ),
        "option": ([want.get("options", {}), want.get("style")], [options, draft["style"] if draft["style"] != "tight" else None]),
        "ask": (bool(want.get("ask")), bool(got["ask"])),
        "refuse": (bool(want.get("refuse")), bool(got["refuse"])),
    }
    used = lambda v: any(map(bool, v)) if isinstance(v, list) and v and not isinstance(v[0], str) else bool(v)  # noqa: E731
    out = {name: a == b for name, (a, b) in pairs.items() if name not in free and (used(a) or used(b))}
    if want.get("missing"):
        out["theme"] = out.get("theme", True) and bool(got["missing"])
    return out


def describe(got: dict[str, Any]) -> str:
    """틀린 답을 살펴볼 때 쓰는 짧은 기록."""
    d = got["draft"]
    parts = {k: d[k] for k in ("trip_dates", "days", "options", "style", "add", "remove", "pins", "paces", "questions", "rejected", "unsupported") if d.get(k)}
    return (f"답: {got['reply']}\n" if got.get("reply") else "") + json.dumps(parts, ensure_ascii=False)[:600]


def run_case(case: dict[str, Any], data: dict[str, Any], key: str = "", model: str | None = None, allow: Callable[[], bool] = lambda: True) -> dict[str, Any]:
    with client.meter() as used:
        begin = time.perf_counter()
        got = answer(case, data, key, model, allow)
        seconds = time.perf_counter() - begin
    items = grade(case, got)
    return {"id": case["id"], "new": bool(case.get("new")), "kind": case["kind"], "ok": all(items.values()) and not (key and got["error"]), "items": items, "error": got["error"] if key else None, "seconds": round(seconds, 2), "calls": used["calls"], "input": used["input"], "output": used["output"], "got": describe(got)}


def baseline(data: dict[str, Any]) -> list[dict[str, Any]]:
    """AI 를 쓰지 않고 간단한 규칙만으로 읽은 점수."""
    return [run_case(c, data) for c in data["cases"]]


def median(values: Sequence[float]) -> float:
    s = sorted(values)
    return (s[(len(s) - 1) // 2] + s[len(s) // 2]) / 2 if s else 0.0


def report(rows: Sequence[dict[str, Any]], model: str = "") -> dict[str, Any]:
    """한 번 돌린 결과의 요약. AI 오류로 답을 못 받은 문장은 정확도에서 빼고 따로 센다."""
    answered = [r for r in rows if not r["error"]]
    done, fresh = [r for r in answered if not r.get("new")], [r for r in answered if r.get("new")]
    share = lambda good, total: {"right": good, "total": total}  # noqa: E731
    kinds = list(dict.fromkeys(r["kind"] for r in rows))
    price = PRICE.get(model)
    cost = sum(r["input"] * price[0] + r["output"] * price[1] for r in rows) / 1e6 if price else None
    return {
        "all": share(sum(r["ok"] for r in done), len(done)),
        "new": share(sum(r["ok"] for r in fresh), len(fresh)),
        "items": {k: share(sum(r["items"][k] for r in done if k in r["items"]), sum(k in r["items"] for r in done)) for k in ITEMS},
        "kinds": {k: share(sum(r["ok"] for r in done if r["kind"] == k), sum(r["kind"] == k for r in done)) for k in kinds},
        "errors": len(rows) - len(answered),
        "seconds": {"median": round(median([r["seconds"] for r in answered]), 2), "max": round(max((r["seconds"] for r in answered), default=0), 2)},
        "calls": sum(r["calls"] for r in rows), "input": sum(r["input"] for r in rows), "output": sum(r["output"] for r in rows),
        "usd": round(cost, 6) if cost is not None else None,
    }


def percent(part: dict[str, int]) -> str:
    return f"{part['right'] / part['total'] * 100:.0f}% ({part['right']}/{part['total']})" if part["total"] else "-"
