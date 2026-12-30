"""ai/client.py — Gemini 호출, 시간 제한, 오류 처리, 사용 횟수 제한.

- 키는 호출하는 쪽(app.py)이 Streamlit Secrets 의 GEMINI_API_KEY 에서 읽어 넘긴다.
- 키와 사용자가 쓴 글은 로그에 남기지 않는다.
"""

from __future__ import annotations

import json
import threading
from datetime import date
from typing import Any

# 모델은 여기 한 곳에서만 바꾼다. (Secrets 의 GEMINI_MODEL 로도 바꿀 수 있다)
# 2026-12-30 공식 문서 기준: 정식 버전, 무료 등급 제공, 종료 예정일 없음
DEFAULT_MODEL = "gemini-3.5-flash-lite"
TIMEOUT_S = 15
MAX_OUTPUT_TOKENS = 2048


class AIError(RuntimeError):
    """화면에 그대로 보여 줄 수 있는 실패 사유. ``kind``: no_key / quota / auth / timeout / server / bad_response"""

    def __init__(self, kind: str, message: str):
        super().__init__(message)
        self.kind = kind


def generate_json(prompt: str, system: str, schema: dict[str, Any], key: str, model: str | None = None) -> dict[str, Any]:
    """Gemini 에 물어보고 JSON(dict)으로 받는다. 실패하면 이유를 담은 AIError 를 낸다."""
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
        with genai.Client(api_key=key, http_options=types.HttpOptions(timeout=TIMEOUT_S * 1000)) as client:
            res = client.models.generate_content(
                model=model or DEFAULT_MODEL,
                contents=prompt,
                config=types.GenerateContentConfig(
                    system_instruction=system,
                    response_mime_type="application/json",
                    response_json_schema=schema,
                    max_output_tokens=MAX_OUTPUT_TOKENS,
                ),
            )
            text = res.text
    except errors.APIError as exc:
        print(f"[ai] Gemini 오류 코드 {exc.code}")
        if exc.code == 429:
            raise AIError("quota", "AI 무료 사용량을 모두 썼습니다. 잠시 뒤 다시 시도해 주세요.") from None
        if exc.code in (400, 401, 403, 404):
            raise AIError("auth", "AI 설정에 문제가 있습니다. 운영진이 키와 모델 이름을 확인해야 합니다.") from None
        raise AIError("server", "AI 서버가 응답하지 않습니다.") from None
    except httpx.TimeoutException:
        raise AIError("timeout", "AI 응답이 너무 늦어 멈췄습니다.") from None
    except Exception as exc:  # noqa: BLE001 - 어떤 오류든 기존 스케줄러는 계속 돌아가야 한다
        print(f"[ai] 호출 실패: {type(exc).__name__}")
        raise AIError("server", "AI 서버에 연결하지 못했습니다.") from None

    try:
        data = json.loads(text or "")
    except ValueError:
        data = None
    if not isinstance(data, dict):
        raise AIError("bad_response", "AI 응답을 읽지 못했습니다.")
    return data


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
