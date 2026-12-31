"""ai/client.py — Gemini 호출, 시간 제한, 오류 처리, 사용 횟수 제한.

- 키는 호출하는 쪽(app.py)이 Streamlit Secrets 의 GEMINI_API_KEY 에서 읽어 넘긴다.
- 키와 사용자가 쓴 글은 로그에 남기지 않는다.
"""

from __future__ import annotations

import json
import threading
import time
from contextlib import contextmanager
from datetime import date
from typing import Any, Callable, Iterator

# 모델은 여기 한 곳에서만 바꾼다. (Secrets 의 GEMINI_MODEL 로도 바꿀 수 있다)
# 2026-12-30 공식 문서 기준: 정식 버전, 무료 등급 제공, 종료 예정일 없음
DEFAULT_MODEL = "gemini-3.5-flash-lite"
TIMEOUT_S = 15
MAX_OUTPUT_TOKENS = 2048
PHOTO_TIMEOUT_S, PHOTO_TOKENS = 40, 6000   # 사진은 읽는 데 오래 걸리고 답도 길다
RETRY_S = 1.0
MAX_STEPS = 4        # 메시지 하나에 AI 를 부르는 최대 횟수
MAX_TOOL_CALLS = 6   # 메시지 하나에 도구를 쓰는 최대 횟수


class AIError(RuntimeError):
    """화면에 그대로 보여 줄 수 있는 실패 사유. ``kind``: no_key / quota / auth / timeout / server / bad_response / limit / bad_input"""

    def __init__(self, kind: str, message: str):
        super().__init__(message)
        self.kind = kind


_meter = threading.local()


@contextmanager
def meter() -> Iterator[dict[str, int]]:
    """이 안에서 AI 를 몇 번 부르고 토큰을 얼마나 썼는지 센다(평가할 때 쓴다)."""
    before, _meter.used = getattr(_meter, "used", None), {"calls": 0, "input": 0, "output": 0}
    try:
        yield _meter.used
    finally:
        _meter.used = before


def _count(res: Any) -> Any:
    used, info = getattr(_meter, "used", None), getattr(res, "usage_metadata", None)
    if used is not None:
        used["calls"] += 1
        used["input"] += getattr(info, "prompt_token_count", None) or 0
        used["output"] += (getattr(info, "candidates_token_count", None) or 0) + (getattr(info, "thoughts_token_count", None) or 0)
    return res


@contextmanager
def _session(key: str, timeout_s: int = TIMEOUT_S) -> Iterator[Any]:
    """Gemini 연결을 열고, 안에서 난 오류를 이유가 담긴 AIError 로 바꾼다."""
    if not key:
        raise AIError("no_key", "AI 키가 설정되지 않았습니다.")
    try:
        import httpx
        from google import genai
        from google.genai import errors, types
    except ImportError as exc:
        raise AIError("server", "AI 라이브러리를 불러오지 못했습니다.") from exc
    try:
        # with 로 닫지 않으면 요청마다 연결이 남는다
        with genai.Client(api_key=key, http_options=types.HttpOptions(timeout=timeout_s * 1000)) as client:
            yield client
    except AIError:
        raise
    except errors.APIError as exc:
        print(f"[ai] Gemini 오류 코드 {exc.code}")
        if exc.code == 429:
            raise AIError("quota", "AI 무료 사용량을 모두 썼습니다. 잠시 뒤 다시 시도해 주세요.") from None
        if exc.code in (400, 401, 403, 404):
            raise AIError("auth", "AI 설정에 문제가 있습니다. 관리자가 키와 모델 이름을 확인해야 합니다.") from None
        raise AIError("server", "AI 서버가 응답하지 않습니다.") from None
    except httpx.TimeoutException:
        raise AIError("timeout", "AI 응답이 너무 늦어 멈췄습니다.") from None
    except Exception as exc:  # noqa: BLE001 - 어떤 오류든 기존 스케줄러는 계속 돌아가야 한다
        print(f"[ai] 호출 실패: {type(exc).__name__}")
        raise AIError("server", "AI 서버에 연결하지 못했습니다.") from None


def generate_json(*args: Any, **kwargs: Any) -> dict[str, Any]:
    """Gemini 에 물어보고 JSON(dict)으로 받는다. 서버 오류는 잠깐인 경우가 많아 한 번만 다시 해 본다. 인자는 _generate_json 과 같다."""
    try:
        return _generate_json(*args, **kwargs)
    except AIError as exc:
        if exc.kind != "server":
            raise
        time.sleep(RETRY_S)
        return _generate_json(*args, **kwargs)


def _generate_json(prompt: str, system: str, schema: dict[str, Any], key: str, model: str | None = None, image: bytes | None = None, long: bool = False) -> dict[str, Any]:
    """실패하면 이유를 담은 AIError 를 낸다. ``image`` 는 JPEG 사진, ``long`` 은 답이 긴 일."""
    long = long or bool(image)
    with _session(key, PHOTO_TIMEOUT_S if long else TIMEOUT_S) as client:
        from google.genai import types

        text = _count(client.models.generate_content(
            model=model or DEFAULT_MODEL,
            contents=[types.Part.from_bytes(data=image, mime_type="image/jpeg"), prompt] if image else prompt,
            config=types.GenerateContentConfig(
                system_instruction=system,
                response_mime_type="application/json",
                response_json_schema=schema,
                max_output_tokens=PHOTO_TOKENS if long else MAX_OUTPUT_TOKENS,
            ),
        )).text
    try:
        data = json.loads(text or "")
    except ValueError:
        data = None
    if not isinstance(data, dict):
        raise AIError("bad_response", "AI 응답을 읽지 못했습니다.")
    return data


def run_tools(
    prompt: str,
    system: str,
    tools: list[dict[str, Any]],
    execute: Callable[[str, dict[str, Any]], dict[str, Any]],
    key: str,
    model: str | None = None,
    allow: Callable[[], bool] = lambda: True,
) -> str:
    """AI 가 도구를 골라 쓰게 하고 마지막 답을 돌려준다.

    도구 실행은 execute(이름, 인자)가 맡는다. AI 호출은 MAX_STEPS 번, 도구는 MAX_TOOL_CALLS 번을 넘지 못한다.
    allow() 는 AI 를 부를 때마다 하루 한도를 확인한다.
    """
    used = 0
    with _session(key) as client:
        from google.genai import types

        contents = [types.Content(role="user", parts=[types.Part(text=prompt)])]
        declared = [types.Tool(function_declarations=[types.FunctionDeclaration(name=t["name"], description=t["description"], parameters_json_schema=t["parameters"]) for t in tools])]
        for step in range(MAX_STEPS):
            if not allow():
                raise AIError("limit", "오늘 앱 전체의 AI 사용 횟수를 다 썼습니다.")
            finish = step == MAX_STEPS - 1 or used >= MAX_TOOL_CALLS   # 마지막에는 도구 없이 답만 하게 한다
            res = _count(client.models.generate_content(
                model=model or DEFAULT_MODEL,
                contents=contents,
                config=types.GenerateContentConfig(
                    system_instruction=system,
                    tools=declared,
                    tool_config=types.ToolConfig(function_calling_config=types.FunctionCallingConfig(mode="NONE" if finish else "AUTO")),
                    max_output_tokens=MAX_OUTPUT_TOKENS,
                ),
            ))
            calls = res.function_calls or []
            if not calls or finish:
                return "" if calls else (res.text or "").strip()
            contents.append(res.candidates[0].content)   # AI 의 응답을 고치지 않고 그대로 돌려줘야 대화가 이어진다
            parts = []
            for call in calls:
                used += 1
                answer = execute(call.name or "", dict(call.args or {})) if used <= MAX_TOOL_CALLS else {"error": "도구 사용 횟수를 넘었습니다. 지금까지 아는 것으로 답하세요."}
                parts.append(types.Part(function_response=types.FunctionResponse(id=call.id, name=call.name, response=answer)))
            contents.append(types.Content(role="user", parts=parts))
    return ""


class DailyLimit:
    """앱 전체의 하루 AI 호출 횟수. 서버 메모리에만 있어 앱이 재시작되면 0부터 다시 센다."""

    def __init__(self, limit: int):
        self.limit = limit
        self.day: date | None = None
        self.used = 0
        self._lock = threading.Lock()

    def take(self, today: date) -> bool:
        """한 번 쓸 수 있으면 횟수를 올리고 True."""
        with self._lock:
            if self.day != today:
                self.day, self.used = today, 0
            if self.used >= self.limit:
                return False
            self.used += 1
            return True
