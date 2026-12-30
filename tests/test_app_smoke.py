"""app.py Streamlit UI 스모크 테스트 (streamlit 이 설치된 환경에서만 실행, 없으면 skip).

`streamlit.testing.v1.AppTest` 로 실제 화면 스크립트를 실행해
- 첫 로드(탭 3개)
- 예시 7테마 담기 → 조건 설정 → 최적 플랜 찾기 → 결과/자동 검증 표시
- 직접 등록(임시 사용) 폼 → pending 저장 → 운영진 승인 → 정식 DB 반영
흐름이 예외 없이 동작하는지 확인한다.
"""

from __future__ import annotations

import json
import re
import shutil
import sys
from pathlib import Path

import pytest

streamlit = pytest.importorskip("streamlit")
from streamlit.testing.v1 import AppTest  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

APP = str(ROOT / "app.py")


@pytest.fixture()
def data_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    d = tmp_path / "data"
    shutil.copytree(ROOT / "data", d)
    (d / "submissions.json").write_text("[]", encoding="utf-8")
    monkeypatch.setenv("ESCAPE_SCHEDULER_DATA_DIR", str(d))
    streamlit.cache_resource.clear()  # 테스트마다 새 저장소 사용
    yield d
    streamlit.cache_resource.clear()


def _run(at: AppTest) -> AppTest:
    at.run()
    assert not at.exception, f"스크립트 예외: {[e.value for e in at.exception]}"
    return at


def test_app_loads_and_schedules_seven_themes(data_dir: Path):
    at = _run(AppTest.from_file(APP, default_timeout=60))
    assert [t.label for t in at.tabs][:3] == ["일정 짜기", "제보·데이터 현황", "운영진"]

    # 예시 7테마 담기
    example_btn = at.button(key="fill_example")
    example_btn.click()
    _run(at)
    assert len([b for b in at.button if b.key and b.key.startswith("rm_")]) == 7

    # 최적 플랜 찾기
    at.button(key="run_btn").click()
    _run(at)
    assert [e.value for e in at.error] == []
    assert any(s.value == "추천 플랜 3개" for s in at.subheader)
    assert len([m for m in at.markdown if "모두 지킨 일정입니다" in m.value]) == 3
    assert len([m for m in at.markdown if "2인 비용</span><b>462,000원" in m.value]) == 3
    # 예약 오픈 타임라인 렌더링 확인
    # 오픈일(1/7~8)이 아니라 방문일(1/21~22)이 표시되어야 한다
    opens = [m.value for m in at.markdown if 'class="es-open"' in m.value and re.search(r"\d\d:\d\d 방문", m.value)]
    assert len(opens) == 3 and all("1/21(목)" in v and "1/7(목) 14" not in v for v in opens)
    assert any("예약 오픈 일정" in m.value for m in at.markdown)
    assert any("es-open" in m.value and "루나빌리지" in m.value and "22:00" in m.value for m in at.markdown)


def test_options_days_and_meals_then_rerun(data_dir: Path):
    at = _run(AppTest.from_file(APP, default_timeout=60))
    at.button(key="fill_example").click()
    _run(at)

    at.checkbox(key="opt_meals").check()
    _run(at)
    at.slider(key="opt_slack").set_value(10)
    _run(at)
    at.button(key="add_day").click()
    _run(at)
    assert len([b for b in at.button if b.key and b.key.startswith("day_del_")]) == 3

    at.button(key="run_btn").click()
    _run(at)
    assert [e.value for e in at.error] == []
    assert any("추천 플랜" in s.value for s in at.subheader)
    # 식사(점심/저녁) 블록이 타임라인에 그려졌는지
    assert any("점심 60분 확보" in m.value or "저녁 60분 확보" in m.value for m in at.markdown)

    # 테마 제거 · 날짜 고정 옵션
    at.button(key="rm_earth_penguin").click()
    _run(at)
    assert len([b for b in at.button if b.key and b.key.startswith("rm_")]) == 6
    pin = next(s for s in at.selectbox if s.key == "pin_luna_village")
    assert "날짜 상관없음" in pin.options
    pin.select("2027-01-22")
    _run(at)
    at.button(key="run_btn").click()
    _run(at)
    assert [e.value for e in at.error] == []


def test_submission_form_and_admin_approval(data_dir: Path):
    at = AppTest.from_file(APP, default_timeout=60)
    at.secrets["ADMIN_PASSWORD"] = "testpw"
    _run(at)

    # --- 제보/임시 등록 폼 ---
    fields = {t.label: t for t in at.text_input}
    fields["매장명 *"].input("테스트 이스케이프")
    fields["테마명 *"].input("유령의 저택")
    fields["타임표 * (쉼표로 구분)"].input("19:00, 20:30")
    fields["공식 예약 페이지 URL"].input("https://example.com/booking")
    next(b for b in at.button if b.label == "등록 / 제보하기").click()
    _run(at)
    assert [e.value for e in at.error] == []

    # 1) 1회성 임시 사용 → 세션 장바구니에 바로 담김
    assert any(b.key and b.key.startswith("rm_custom_") for b in at.button)
    # 2) pending 제보로 로컬 submissions.json 에 저장
    subs = json.loads((data_dir / "submissions.json").read_text(encoding="utf-8"))
    assert len(subs) == 1 and subs[0]["status"] == "pending"
    assert subs[0]["payload"]["name"] == "유령의 저택" and subs[0]["payload"]["time_slots"] == ["19:00", "20:30"]
    sub_id = subs[0]["id"]

    # 임시 테마로 스케줄 계산도 동작
    at.button(key="run_btn").click()
    _run(at)
    assert [e.value for e in at.error] == []
    assert any("추천 플랜" in s.value for s in at.subheader)

    # --- 운영진 승인 탭 ---
    pw = next(t for t in at.text_input if t.label == "운영진 비밀번호")
    pw.input("testpw")
    at.button(key="admin_login").click()
    _run(at)
    assert any("운영진 인증 완료" in s.value for s in at.success)
    at.button(key=f"approve_{sub_id}").click()
    _run(at)
    assert [e.value for e in at.error] == []

    subs_after = json.loads((data_dir / "submissions.json").read_text(encoding="utf-8"))
    assert subs_after[0]["status"] == "approved" and subs_after[0]["reviewed_at"]
    themes_after = json.loads((data_dir / "themes.json").read_text(encoding="utf-8"))["themes"]
    assert any(t["name"] == "유령의 저택" and t["status"] == "approved" for t in themes_after)


def test_admin_korean_password_and_placeholder_lock(data_dir: Path):
    at = AppTest.from_file(APP, default_timeout=60)
    at.secrets["ADMIN_PASSWORD"] = "change-me"
    _run(at)
    assert not any(t.label == "운영진 비밀번호" for t in at.text_input)
    at = AppTest.from_file(APP, default_timeout=60)
    at.secrets["ADMIN_PASSWORD"] = "testpw"
    _run(at)
    next(t for t in at.text_input if t.label == "운영진 비밀번호").input("틀린비밀번호")
    at.button(key="admin_login").click()
    _run(at)
    assert any("비밀번호가 맞지 않습니다" in e.value for e in at.error)


def test_user_text_is_escaped_in_html(data_dir: Path):
    at = _run(AppTest.from_file(APP, default_timeout=60))
    fields = {t.label: t for t in at.text_input}
    fields["매장명 *"].input("<img src=x onerror=alert(1)>")
    fields["테마명 *"].input("<script>x</script>")
    fields["타임표 * (쉼표로 구분)"].input("19:00")
    next(b for b in at.button if b.label == "등록 / 제보하기").click()
    _run(at)
    at.button(key="run_btn").click()
    _run(at)
    rendered = [m.value for m in at.markdown if 'class="es"' in m.value]
    assert any("&lt;script&gt;" in v for v in rendered)
    assert not any("<script" in v or "<img" in v for v in rendered)
