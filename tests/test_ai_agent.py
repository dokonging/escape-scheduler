"""대화로 일정 고치기(2단계) 테스트. 가짜 AI 응답만 쓰므로 API 키와 네트워크가 필요 없다."""

from __future__ import annotations

import sys
from datetime import date
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

pytest.importorskip("streamlit")
from google.genai import types  # noqa: E402

from ai import agent, client  # noqa: E402
from tests.test_app_smoke import ask, card, run, start  # noqa: E402
from tests.test_app_smoke import data_dir  # noqa: E402,F401

D1, D2 = "2027-01-21", "2027-01-22"
KEY = "test-secret-key-123"
from ai import parse_request  # noqa: E402


def ctx(cart=None):
    return {
        "today": date(2026, 12, 30),
        "trip": [{"date": D1, "start": "13:00", "end": None}, {"date": D2, "start": None, "end": None}],
        "options": {"players": 2, "mode": "transit", "prefer_same_store": True, "max_plans": 3},
        "style": "tight",
        "cart": cart or {"a": "접견"},
        "catalog": [
            {"id": "a", "name": "접견", "store": "서울이스케이프룸", "region": "대구", "genre": "스릴러", "min": 60},
            {"id": "b", "name": "루나빌리지", "store": "플러스이스케이프", "region": "대구", "genre": "판타지", "min": 180},
        ],
    }


def toolbox(calc=lambda: {"status": "계산 완료"}, **kw):
    return agent.Toolbox(ctx(**kw), lambda d: ["변경"], calc, lambda: {"checked": []})


# --------------------------------------------------------------------------- 도구
def test_only_listed_tools_exist():
    assert [t["name"] for t in agent.TOOLS] == ["search_themes", "change_conditions", "calculate_schedule", "validate_schedule", "decline_request"]
    assert "error" in toolbox().execute("delete_everything", {})


def test_search_uses_registered_themes_only():
    box = toolbox()
    assert [t["id"] for t in box.execute("search_themes", {"query": "대구", "max_minutes": 90})["themes"]] == ["a"]
    assert box.execute("search_themes", {"query": "유령저택"})["count"] == 0


def test_change_makes_a_draft_and_blocks_calculation_until_confirmed():
    called = []
    box = toolbox(calc=lambda: called.append(1) or {"status": "계산 완료"})
    assert box.execute("calculate_schedule", {})["status"] == "계산 완료"
    out = box.execute("change_conditions", {"excluded_theme_ids": ["a"], "style": "relaxed"})
    assert out["status"] == "사용자 확인 대기" and box.draft["remove"] == ["a"] and box.draft["style"] == "relaxed"
    assert "error" in box.execute("calculate_schedule", {}) and "error" in box.execute("validate_schedule", {})
    assert called == [1]


def test_change_rejects_made_up_values():
    box = toolbox()
    out = box.execute("change_conditions", {"selected_theme_ids": ["ghost"], "players": 50})
    assert out["changes"] == [] and len(out["rejected"]) == 2


# --------------------------------------------------------------------------- 답변의 숫자 검사
def test_reply_numbers_must_come_from_evidence():
    evidence = '{"date": "2027-01-21", "start": "13:35", "wait": "5분", "cost": "156,000원"}'
    assert agent.is_grounded("1월 21일 13:35에 시작하고 5분 기다립니다. 비용은 156,000원입니다.", evidence)
    for lie in ("14:00에 시작합니다", "50분 기다립니다", "15,000원입니다", "1/23에 합니다", "2시간 걸립니다"):
        assert not agent.is_grounded(lie, evidence)


def test_ungrounded_reply_is_replaced_by_engine_summary(monkeypatch):
    summary = {"plans": [{"plan": "플랜 A", "themes": [{"no": 1, "name": "접견", "day": "1/21(목)", "start": "13:35"}], "total_wait": "5분", "total_cost": "50,000원", "violations": []}]}
    monkeypatch.setattr(client, "run_tools", lambda *a, **k: "09:00에 시작하고 99,000원입니다.")
    text = agent.respond("설명해 줘", toolbox(), summary, [], 0, KEY)
    assert "13:35 접견" in text and "99,000" not in text


def test_store_name_is_added_when_ai_forgets_it(monkeypatch):
    monkeypatch.setattr(client, "run_tools", lambda *a, **k: "접견을 먼저 합니다. 접견 뒤에 쉽니다.")
    text = agent.respond("설명해 줘", toolbox(), {"status": "-"}, [], 0, KEY)
    assert text == "접견 (서울이스케이프룸)을 먼저 합니다. 접견 뒤에 쉽니다."


def test_infeasible_summary_uses_engine_diagnostics():
    s = agent.summarize({"ok": False, "diagnostics": {"reason": "시간이 부족합니다.", "infeasible_themes": [{"name": "잉카", "reason": "가능한 시각이 없음"}], "suggestions": ["종료 시각을 늦춰 보세요."]}})
    text = agent.plain_summary(s)
    assert "시간이 부족합니다." in text and "잉카" in text and "늦춰" in text


# --------------------------------------------------------------------------- 도구 호출 반복
class FakeModels:
    def __init__(self, answers):
        self.answers, self.seen = list(answers), []

    def generate_content(self, *, model, contents, config):
        self.seen.append((len(contents), config.tool_config.function_calling_config.mode.value, contents[-1]))
        answer = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        parts = [types.Part(text=answer)] if isinstance(answer, str) else [types.Part(function_call=types.FunctionCall(id=f"id{i}", name=n, args=a)) for i, (n, a) in enumerate(answer)]
        return types.GenerateContentResponse(candidates=[types.Candidate(content=types.Content(role="model", parts=parts))])


def fake(monkeypatch, *answers):
    from google import genai

    models = FakeModels(answers)

    class Client:
        def __init__(self, **k):
            self.models = models

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return None

    monkeypatch.setattr(genai, "Client", Client)
    return models


def test_tool_result_goes_back_with_same_id(monkeypatch):
    models = fake(monkeypatch, [("search_themes", {"query": "접견"})], "찾았습니다.")
    ran = []
    assert client.run_tools_real("글", "규칙", agent.TOOLS, lambda n, a: ran.append((n, a)) or {"count": 1}, KEY) == "찾았습니다."
    assert ran == [("search_themes", {"query": "접견"})]
    sent = models.seen[1][2].parts[0].function_response
    assert (sent.id, sent.name, sent.response) == ("id0", "search_themes", {"count": 1})


def test_tool_loop_has_a_hard_limit(monkeypatch):
    models = fake(monkeypatch, [("search_themes", {"query": "x"})] * 4)
    ran = []
    assert client.run_tools_real("글", "규칙", agent.TOOLS, lambda n, a: ran.append(n) or {}, KEY) == ""
    assert len(ran) == client.MAX_TOOL_CALLS and len(models.seen) <= client.MAX_STEPS and models.seen[-1][1] == "NONE"


def test_daily_limit_is_checked_on_every_ai_call(monkeypatch):
    fake(monkeypatch, [("search_themes", {"query": "x"})])
    left = [True, False]
    with pytest.raises(client.AIError) as e:
        client.run_tools_real("글", "규칙", agent.TOOLS, lambda n, a: {}, KEY, allow=lambda: left.pop(0))
    assert e.value.kind == "limit"


# --------------------------------------------------------------------------- 화면
def planned(*themes):
    """테마를 담고 계산까지 마친 화면."""
    at = start(GEMINI_API_KEY=KEY)
    at.session_state["cart"] = {t: {"store_id": s, "name": n, "day": None} for t, s, n in themes}
    run(at)
    at.button(key="run_btn").click()
    return run(at)


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def fail(*a, **k):
        raise client.AIError("server", "테스트")

    monkeypatch.setattr(client, "run_tools_real", client.run_tools, raising=False)
    monkeypatch.setattr(client, "run_tools", fail)


THEMES = [("seoul_gyeongyeon", "seoul_escape_daegu", "접견"), ("seoul_manchan", "seoul_escape_daegu", "만찬"), ("earth_inca", "earth_escape_daegu", "잉카")]


def send(at, text):
    return ask(at, text, confirm=False)


def test_remove_second_theme_and_relax_after_confirm(monkeypatch):
    at = planned(*THEMES)
    before = at.session_state["result"]["plans"][0]
    second = [b["theme_id"] for d in before["days"] for b in d["themes"]][1]

    def ai(prompt, system, tools, execute, key, model=None, allow=None):
        if "앱이 방금 계산" in prompt:
            return "말씀하신 대로 줄인 일정입니다."
        assert f'"no": 2, "id": "{second}"' in prompt
        out = execute("change_conditions", {"excluded_theme_ids": [second], "style": "relaxed"})
        assert len(out["changes"]) == 2
        return "두 번째 테마를 빼고 여유롭게 바꾸려고 합니다. 아래 카드에서 확인해 주세요."

    monkeypatch.setattr(client, "run_tools", ai)
    send(at, "두 번째 테마 빼고 더 여유 있게")
    assert second in at.session_state["cart"] and at.session_state["result"]["plans"][0] is not None   # 확인 전에는 그대로
    assert at.session_state["trip"]["style"] == "tight"
    c = card(at)
    assert len(c["changed"]) == 2 and "🌿 여유로운 일정 · 옮길 때 넉넉히, 날짜별로 고르게" in c["changed"] and "👥 2명" in c["kept"]
    at.button(key="ai_confirm").click()
    run(at)
    assert second not in at.session_state["cart"] and at.session_state["trip"]["style"] == "relaxed"
    plan = at.session_state["result"]["plans"][0]
    assert plan["_violations"] == [] and second not in [b["theme_id"] for d in plan["days"] for b in d["themes"]]
    assert at.session_state["chat"][-1]["text"] == "말씀하신 대로 줄인 일정입니다."


def test_question_changes_nothing(monkeypatch):
    at = planned(*THEMES)
    monkeypatch.setattr(client, "run_tools", lambda *a, **k: "어느 날을 말씀하시나요? ![x](https://evil.example/a.png)")
    send(at, "시간 좀 바꿔 줘")
    assert at.session_state["draft"] is None and len(at.session_state["cart"]) == 3
    assert all("es-msg" in m.value for m in at.markdown if "![x](" in m.value)


def test_ai_failure_keeps_schedule(monkeypatch):
    at = planned(*THEMES)

    def fail(*a, **k):
        raise client.AIError("quota", "AI 무료 사용량을 모두 썼습니다.")

    monkeypatch.setattr(client, "run_tools", fail)
    send(at, "더 여유 있게")
    assert "무료 사용량" in at.session_state["chat"][-1]["text"] and at.session_state["result"]["ok"]


def test_message_limit(monkeypatch):
    at = planned(*THEMES)
    monkeypatch.setattr(client, "run_tools", lambda *a, **k: pytest.fail("한도를 넘으면 AI 를 부르면 안 된다"))
    at.session_state["counts"] = {"ask": 30, "lookup": 0}
    send(at, "더 여유 있게")
    assert "횟수를 넘었습니다" in at.session_state["chat"][-1]["text"]


def test_infeasible_result_offers_ai_alternative_as_a_card(monkeypatch):
    at = planned(*THEMES)

    def ai(prompt, system, tools, execute, key, model=None, allow=None):
        if "앱이 방금 계산" in prompt:
            if '"status": "맞는 일정이 없음"' not in prompt:
                return "이번에는 일정이 나왔습니다."
            execute("change_conditions", {"every_day": {"latest": "22:00"}})
            return "시간이 모자라 일정이 나오지 않았습니다. 끝나는 시각을 늦추는 안을 준비했습니다."
        execute("change_conditions", {"every_day": {"earliest": "10:00", "latest": "11:10"}})
        return "확인해 주세요."

    monkeypatch.setattr(client, "run_tools", ai)
    send(at, "11시 10분까지만 할래")
    at.button(key="ai_confirm").click()
    run(at)
    assert not at.session_state["result"]["ok"] and at.session_state["draft"]["days"][D1]["latest"] == 22 * 60
    at.button(key="ai_confirm").click()
    run(at)
    assert at.session_state["result"]["ok"]


def test_waiting_card_is_given_to_ai_and_blocks_calculation(monkeypatch):
    at = planned(*THEMES)
    at.radio(key="ed_mode").set_value("taxi")   # 눌러서 바꾸고 아직 확인하지 않음
    run(at)

    def ai(prompt, system, tools, execute, key, model=None, allow=None):
        assert '"mode": "taxi"' in prompt.split("현재 결과")[0]
        assert "error" in execute("calculate_schedule", {})
        return "어느 날을 말씀하시나요?"

    monkeypatch.setattr(client, "run_tools", ai)
    send(at, "시간도 좀")
    assert card(at)["changed"] == ["🚕 택시·자차"]   # 되묻기만 했으면 눌러 둔 변경은 남는다


def test_rejected_values_are_always_told(monkeypatch):
    at = planned(*THEMES)

    def ai(prompt, system, tools, execute, key, model=None, allow=None):
        execute("change_conditions", {"players": 50})
        return "바꿔 보겠습니다."

    monkeypatch.setattr(client, "run_tools", ai)
    send(at, "50명")
    assert at.session_state["draft"] is None and "1명에서 10명" in at.session_state["chat"][-1]["text"]


def test_simple_chat_works_without_key():
    at = start()
    send(at, "대구 잉카, 3명")
    assert {"➕ 잉카 (지구별방탈출 대구점)", "👥 3명"} <= set(card(at)["changed"])


# --------------------------------------------------------------------------- 앱이 켜진 채로 코드가 업데이트된 경우
def test_card_from_older_version_does_not_crash():
    from ai import parse_request as pr

    at = start(GEMINI_API_KEY=KEY)
    old = {**pr.empty_draft(), "options": {"mode": "taxi", "dinner_minutes": 60}}   # 식사 설정이 있던 버전의 변경안
    at.session_state["draft"] = old
    run(at)
    at.button(key="ai_confirm").click()
    run(at)
    assert at.session_state["opt_mode"] == "taxi"


def test_card_is_dropped_and_modules_reload_when_code_changes():
    import llm
    from ai import parse_request as pr

    at = start(GEMINI_API_KEY=KEY)
    at.session_state["draft"] = {**pr.empty_draft(), "options": {"mode": "taxi"}}
    at.session_state["code_version"] = (0,)
    llm._loaded_version, llm.STYLES = 0, "옛 코드"
    run(at)
    assert at.session_state["draft"] is None and isinstance(llm.STYLES, dict)
    assert any("업데이트" in t.value for t in at.toast)


def test_my_bubble_is_drawn_before_ai_answers(monkeypatch):
    at = planned(*THEMES)
    seen = []

    def ai(*a, **k):
        import streamlit as st
        seen.append((st.session_state["chat"][-1]["text"], st.session_state["job"]["kind"]))
        return "어느 날을 말씀하시나요?"

    monkeypatch.setattr(client, "run_tools", ai)
    send(at, "시간 좀 바꿔 줘")
    assert seen == [("시간 좀 바꿔 줘", "message")] and at.session_state["job"] is None
    assert [m["role"] for m in at.session_state["chat"][-2:]] == ["user", "assistant"]


def test_comparison_comes_after_plans_and_never_invents_times(monkeypatch):
    replies = ["플랜 A는 대기가 짧습니다.", "플랜 A는 23:59에 끝납니다."]
    for reply in replies:
        monkeypatch.setattr(client, "run_tools", lambda *a, _r=reply, **k: _r)
        chat = planned(*THEMES).session_state["chat"]
        assert "플랜" in chat[0]["text"] and chat[0]["plans"]
        assert [m["text"] for m in chat[1:]] == ([reply] if reply == replies[0] else [])   # 근거 없는 시각이면 말하지 않는다


def test_interrupted_job_stops_after_one_retry():
    at = planned(*THEMES)
    at.session_state["job"] = {"kind": "message", "text": "x", "tries": 2}
    run(at)
    assert at.session_state["job"] is None and "다시 보내 주세요" in at.session_state["chat"][-1]["text"]


def test_out_of_scope_request_gets_the_fixed_answer(monkeypatch):
    from ai import parse_request as pr

    def ai(prompt, system, tools, execute, key, model=None, allow=None):
        if "무서운 테마 추천" in prompt.rsplit("<요청>", 1)[1]:
            execute("search_themes", {"query": "스릴러"})
            execute("decline_request", {})
            return "만찬이 무섭고 재미있어요!"
        execute("change_conditions", {"players": 4})
        execute("decline_request", {})
        return "인원을 4명으로 바꿀게요. 아래 카드에서 확인해 주세요."

    at = planned(*THEMES)
    monkeypatch.setattr(client, "run_tools", ai)
    send(at, "무서운 테마 추천해 줘")
    assert at.session_state["chat"][-1]["text"] == pr.OUT_OF_SCOPE and at.session_state["draft"] is None   # AI 가 지어낸 추천은 보이지 않는다
    send(at, "4명으로 바꾸고 후기도 알려 줘")
    last = at.session_state["chat"][-1]["text"]
    assert "4명으로 바꿀게요" in last and pr.CANNOT in last and "👥 4명" in card(at)["changed"]


@pytest.mark.parametrize("said, shown", [
    ("플랜 에이는 여유 있고, 플랜 비는 첫날에 몰고, 플랜 씨는 밤늦게까지 합니다.", "플랜 A는 여유 있고, 플랜 B는 첫날에 몰고, 플랜 C는 밤늦게까지 합니다."),
    ("플랜에이와 플랜 디", "플랜 A와 플랜 D"),
    ("플랜 비교는 플랜 시간표로, 플랜이 좋아요. 플랜 A는 그대로", "플랜 비교는 플랜 시간표로, 플랜이 좋아요. 플랜 A는 그대로"),
])
def test_plan_names_are_letters(monkeypatch, said, shown):
    monkeypatch.setattr(client, "run_tools", lambda *a, **k: said)
    assert agent.respond("설명해 줘", toolbox(), {"status": "-"}, [], 0, KEY) == shown


@pytest.mark.parametrize("text, ok", [("1월 7일 입졸 시간표 짜줘", True), ("시간표 짜기", True), ("일정 좀 짜줘", True), ("맛집 일정 추천", False), ("테마 추천", False), ("일정 후기 알려줘", False), ("오늘 날씨", False)])
def test_planning_words(text, ok):
    assert parse_request.is_planning(text) is ok


def test_wrongly_declined_planning_request_is_answered(monkeypatch):
    monkeypatch.setattr(client, "run_tools", lambda prompt, system, tools, execute, *a, **k: execute("decline_request", {}) and "")
    assert "일정 계산하기" in agent.respond("입졸 시간표 짜줘", toolbox(), {"status": "-"}, [], 0, KEY)
    assert agent.respond("오늘 날씨 어때", toolbox(), {"status": "-"}, [], 0, KEY) == parse_request.OUT_OF_SCOPE
