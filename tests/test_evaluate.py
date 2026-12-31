"""채점기 테스트: 정답은 맞다고, 틀린 답은 틀렸다고 하는지 본다. AI 는 가짜를 쓴다."""

from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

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
    assert len(CASE) == 50 and sum(bool(c.get("new")) for c in DATA["cases"]) == 10 and len({c["text"] for c in DATA["cases"]}) == 50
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


# --------------------------------------------------------------------------- 2026-12-31 첫 평가에서 틀린 답을 그대로 다시 넣어 본다
@pytest.mark.parametrize("number, raw", [
    (6, {"trip_dates": ["2027-01-07"], "selected_theme_ids": ["t03", "t04"]}),                      # 담아 둔 테마 말고 다른 테마를 더 담았다
    (7, {"selected_theme_ids": ["t05", "t06"]}),                                                     # 글에 있는 날짜를 빠뜨렸다
    (11, {"selected_theme_ids": ["t01", "t02"], "pinned_dates": [{"theme_id": "t01", "date": "2027-01-21"}, {"theme_id": "t02", "date": "2027-01-21"}], "early_finish": [{"theme_id": "t02", "minutes": 15}]}),
    (15, {"selected_theme_ids": ["t01"], "pinned_dates": [{"theme_id": "t01", "date": "2027-01-21"}], "missing_info": ["1월 21일 오후 몇 시부터 시작하기를 원하시나요?"]}),
])
def test_first_run_mistakes_are_fixed_by_code(monkeypatch, number, raw):
    monkeypatch.setattr(client, "generate_json", lambda *a, **k: raw)
    row = evaluate.run_case(CASE[number], DATA, "key")
    assert row["ok"], row


@pytest.mark.parametrize("number, raw", [(27, {"days": [{"date": "2027-01-22", "earliest": "15:00", "latest": None}]}), (29, {"players": 4, "mode": "transit"})])
def test_empty_promise_becomes_a_real_change(monkeypatch, number, raw):
    """AI 가 도구를 쓰지 않고 바꾸겠다고만 말하면, 요청을 다시 읽어 진짜 변경안을 만든다."""
    monkeypatch.setattr(client, "run_tools", lambda *a, **k: "말씀하신 대로 바꿀게요. 아래 카드에서 확인해 주세요.")
    monkeypatch.setattr(client, "generate_json", lambda *a, **k: raw)
    assert evaluate.run_case(CASE[number], DATA, "key")["ok"]
    monkeypatch.setattr(client, "generate_json", lambda *a, **k: {})
    row = evaluate.run_case(CASE[number], DATA, "key")
    assert not row["ok"] and "정확히 읽지 못했어요" in row["got"]   # 못 읽었으면 바꿨다고 하지 않는다


def test_dates_are_filled_only_when_clear():
    ctx = evaluate.context(CASE[1], DATA)
    fill = lambda text, ctx=ctx, raw=None: parse_request.fill_dates(raw or {}, text, ctx).get("trip_dates")  # noqa: E731
    assert fill("1월 21일부터 1박 2일 접견") == ["2027-01-21", "2027-01-22"]
    assert fill("1월 21일 말고 다른 날") is None and fill("1월 21일이나 1월 23일") is None and fill("접견 하고 싶어") is None
    assert fill("1월 22일은 3시부터", evaluate.context(CASE[27], DATA)) is None   # 이미 정한 여행 날짜는 바꾸지 않는다
    assert fill("1월 21일", raw={"trip_dates": ["2027-01-23"]}) == ["2027-01-23"]


def test_echoed_defaults_are_not_shown_as_changes():
    ctx = evaluate.context(CASE[5], DATA)
    draft = parse_request.validate({"players": 2, "max_plans": 3, "mode": "auto", "prefer_same_store": True, "style": "tight"}, ctx)
    assert not parse_request.has_changes(draft)
    draft = parse_request.validate({"players": 4, "max_plans": 3, "mode": "auto", "prefer_same_store": True, "style": "relaxed"}, ctx)
    assert draft["options"] == {"players": 4} and draft["style"] == "relaxed"


def test_server_error_is_tried_once_more(monkeypatch):
    answers = [client.AIError("server", "x"), {"ok": 1}, client.AIError("quota", "x")]

    def once(*a, **k):
        out = answers.pop(0)
        if isinstance(out, Exception):
            raise out
        return out

    monkeypatch.setattr(client, "_generate_json", once)
    monkeypatch.setattr(client, "RETRY_S", 0)
    assert client.generate_json("p", "s", {}, "key") == {"ok": 1}
    with pytest.raises(client.AIError):   # 사용량 초과는 다시 해도 소용없다
        client.generate_json("p", "s", {}, "key")
    assert answers == []


def test_new_cases_are_scored_apart():
    rows = [{"id": i, "new": i > 1, "kind": "쉬움", "ok": i != 2, "items": {}, "error": None, "seconds": 1, "calls": 1, "input": 0, "output": 0} for i in (1, 2, 3)]
    rep = evaluate.report(rows)
    assert rep["all"] == {"right": 1, "total": 1} and rep["new"] == {"right": 1, "total": 2}


# --------------------------------------------------------------------------- 두 번째 평가의 새 문장에서 틀린 답
def test_second_run_mistakes_are_fixed_by_code(monkeypatch):
    def tool(args):
        monkeypatch.setattr(client, "run_tools", lambda prompt, system, tools, execute, *a, **k: execute("change_conditions", args) and "바꿨습니다. 카드에서 확인해 주세요.")

    tool({"every_day": {"earliest": None, "latest": "21:00"}})      # 첫날만 말했는데 둘째 날까지 바꿨다
    assert evaluate.run_case(CASE[38], DATA, "key")["ok"]
    tool({"selected_theme_ids": ["t02"]})                           # "대신"인데 원래 테마를 빼지 않았다
    assert evaluate.run_case(CASE[39], DATA, "key")["ok"]
    monkeypatch.setattr(client, "generate_json", lambda *a, **k: {"trip_dates": ["2027-01-24"], "every_day": {"earliest": None, "latest": "19:00"}, "selected_theme_ids": ["t07"]})
    assert evaluate.run_case(CASE[35], DATA, "key")["ok"]           # "저녁쯤"을 19시로 정했다


def tidy(text, state=26, pending=None, **raw):
    ctx = evaluate.context(CASE[state], DATA)
    return parse_request.tidy(parse_request.validate(raw, ctx), text, ctx, pending)


def test_tidy_leaves_clear_requests_alone():
    both = {"every_day": {"earliest": "13:00", "latest": None}}
    assert set(tidy("오후 1시부터 할래", **both)["days"]) == {"2027-01-21", "2027-01-22"}
    assert set(tidy("첫날은 오후 1시부터, 밤 10시까지", **both)["days"]) == {"2027-01-21", "2027-01-22"}   # 뒤 시각은 어느 날인지 알 수 없다
    assert set(tidy("첫날이랑 둘째 날 모두 오후 1시부터", **both)["days"]) == {"2027-01-21", "2027-01-22"}
    assert set(tidy("첫날과 둘째 날은 오후 1시부터", **both)["days"]) == {"2027-01-21", "2027-01-22"}
    assert tidy("저녁 일곱 시까지", every_day={"earliest": None, "latest": "19:00"})["days"]
    assert tidy("정오부터", every_day={"earliest": "12:00", "latest": None})["days"]
    assert tidy("해결할 변경안을 만들어 줘", every_day={"earliest": "09:00", "latest": None})["days"]    # 앱이 AI 에게 부탁한 제안은 그대로 둔다


def test_tidy_keeps_what_is_already_on_the_card():
    waiting = {**parse_request.empty_draft(), "days": {"2027-01-22": {"earliest": 900}}}
    out = tidy("첫날은 밤 9시까지", pending=waiting, days=[{"date": "2027-01-21", "earliest": None, "latest": "21:00"}, {"date": "2027-01-22", "earliest": "15:00", "latest": None}])
    assert out["days"] == {"2027-01-21": {"latest": 1260}, "2027-01-22": {"earliest": 900}}


def test_instead_removes_only_the_named_theme():
    assert tidy("루나빌리지 말고 만찬", selected_theme_ids=["t02"])["remove"] == ["t07"]
    assert tidy("버스 대신 택시", mode="taxi")["remove"] == []
    assert tidy("팩토리 대신 만찬", selected_theme_ids=["t02"])["remove"] == []      # 담지 않은 테마
