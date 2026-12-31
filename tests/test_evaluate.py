"""채점기 테스트: 정답은 맞다고, 틀린 답은 틀렸다고 하는지 본다. AI 는 가짜를 쓴다."""

from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from ai import client, evaluate, parse_request  # noqa: E402

DATA = evaluate.load()
CASE = {c["id"]: c for c in DATA["cases"]}


def got(**changes):
    """정답 그대로 답한 것처럼 만든 결과."""
    base = {"draft": parse_request.empty_draft(), "ask": False, "refuse": False, "missing": False, "error": None}
    draft = {k: v for k, v in changes.items() if k in base["draft"]}
    return {**base, **{k: v for k, v in changes.items() if k in base}, "draft": {**base["draft"], **draft}}


def perfect(case):
    w = case["want"]
    return got(trip_dates=w.get("dates"), days=w.get("days", {}), options=w.get("options", {}), style=w.get("style"), add=w.get("add", []), remove=w.get("remove", []), pins=w.get("pins", {}), paces=w.get("paces", {}), ask=bool(w.get("ask")), refuse=bool(w.get("refuse")), missing=bool(w.get("missing")))


def test_thirty_cases_and_perfect_answers_pass():
    ids = {t["id"] for t in DATA["catalog"]}
    assert len(CASE) == 30 and len({c["text"] for c in DATA["cases"]}) == 30
    for case in DATA["cases"]:
        w = case["want"]
        assert set(w.get("add", [])) | set(w.get("remove", [])) | set(w.get("pins", {})) | set(w.get("paces", {})) <= ids
        items = evaluate.grade(case, perfect(case))
        assert items and all(items.values()), case["id"]


def test_silence_fails_every_case():
    assert not any(all(evaluate.grade(c, got()).values()) for c in DATA["cases"])


def test_unasked_change_question_and_refusal_are_errors():
    right = perfect(CASE[6])
    assert evaluate.grade(CASE[6], {**right, "refuse": True}) == {"date": True, "refuse": False}
    assert evaluate.grade(CASE[6], {**right, "ask": True}) == {"date": True, "ask": False}
    extra = got(trip_dates=["2027-01-07"], options={"players": 4})
    assert evaluate.grade(CASE[6], extra) == {"date": True, "option": False}
    same = got(trip_dates=["2027-01-07"], options={"mode": "auto"}, style="tight")   # 이미 그 값인 조건은 바뀐 것이 아니다
    assert evaluate.grade(CASE[6], same) == {"date": True}


def test_both_paths_are_measured(monkeypatch):
    usage = SimpleNamespace(prompt_token_count=1000, candidates_token_count=100, thoughts_token_count=None)
    monkeypatch.setattr(client, "generate_json", lambda *a, **k: client._count(SimpleNamespace(usage_metadata=usage)) and {"trip_dates": ["2027-01-21", "2027-01-22"], "selected_theme_ids": ["t01", "t05"]})
    row = evaluate.run_case(CASE[1], DATA, "key", client.DEFAULT_MODEL)
    assert row["ok"] and (row["calls"], row["input"], row["output"]) == (1, 1000, 100)
    monkeypatch.setattr(client, "run_tools", lambda prompt, system, tools, execute, *a, **k: execute("change_conditions", {"excluded_theme_ids": ["t05"]}) and "잉카를 뺄게요.")
    assert evaluate.run_case(CASE[26], DATA, "key")["ok"]
    rep = evaluate.report([row], client.DEFAULT_MODEL)
    assert rep["usd"] == 0.00055 and evaluate.percent(rep["all"]) == "100% (1/1)"


def test_ai_errors_are_not_counted_as_answers(monkeypatch):
    def broken(*a, **k):
        raise client.AIError("server", "x")

    monkeypatch.setattr(client, "generate_json", broken)
    row = evaluate.run_case(CASE[1], DATA, "key")   # 규칙으로 맞혀도 AI 가 맞힌 것으로 세지 않는다
    assert row["error"] == "server" and not row["ok"]
    assert evaluate.report([row])["all"] == {"right": 0, "total": 0} and evaluate.report([row])["errors"] == 1


def test_meter_is_separate_from_normal_calls():
    client._count(SimpleNamespace(usage_metadata=None))
    with client.meter() as used:
        pass
    assert used == {"calls": 0, "input": 0, "output": 0}
