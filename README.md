# 🔓 escape-scheduler · 방탈출 연방 스케줄러

> 방탈출 테마를 골라 담으면 **타임표 · 매장 간 이동시간 · 패기(겹침 허용) · 날짜별 시간 제한**을
> 모두 지키는 최적의 "연방" 일정을 **플랜 A · B · C** 로 짜 주고, **예약 오픈 시각 타임라인**까지 정리해 주는 웹 앱.

- **100% Python + Streamlit** → Streamlit Community Cloud **무료 배포**
- 계산은 LLM이 아니라 **순수 Python 스케줄링 엔진(`engine.py`)** 이 담당 → 타임라인 환각 0건
- 외부 서비스 **무단 크롤링 없음** → 공식 지도 API(카카오) + **사용자 기여형 DB(pending → approved)**
- Supabase·카카오 키가 **없어도 100% 동작**(로컬 JSON + 내장 이동시간 테이블 자동 폴백)

![Python](https://img.shields.io/badge/Python-3.10%2B-3776AB?logo=python&logoColor=white)
![Streamlit](https://img.shields.io/badge/Streamlit-1.36%2B-FF4B4B?logo=streamlit&logoColor=white)
![Tests](https://img.shields.io/badge/tests-249%20passed-brightgreen)

---

## 1. 무엇을 해 주나요?

방탈출을 여러 개 연달아 할 때 진짜 어려운 건 "어떤 테마를 할까"가 아니라 **시간표**입니다.

- 테마마다 **타임표**가 다르고(예: `12:20 / 13:30 / 14:40 …`), 소요시간도 60~180분으로 제각각
- 매장이 다르면 **이동시간**이 필요하고(동성로 안 도보 6분, 동구 ↔ 동성로 대중교통 29분·택시 12분)
- **시간을 빡빡하게 쓰는 테마(tight)** 가 있어서 바로 다음 타임을 넣으면 위험하고
- 식사나 카페에 갈 시간을 빼면 **쓸 수 있는 시간대**가 날마다 다르고
- 예약은 보통 **D-14 00:00** 또는 **D-14 22:00**에 열려서 **오픈 순서**를 놓치면 인기 타임이 날아갑니다

`escape-scheduler` 는 이 모든 조건을 한 번에 계산합니다.

### 화면 구성

| 화면 | 하는 일 |
| --- | --- |
| **대화 (기본)** | 말로 요청 → **처음 입력받은 조건** 카드 → 확인 → 플랜. 이어서 말하면 **바뀌는 조건 / 그대로 두는 조건**으로 나눠 보여 주고, 어느 조건이든 눌러서 바꿀 수 있음 |
| **직접 고르기 · 테마 추가하기** | 버튼을 눌렀을 때만 열림. 날짜 → 지역 → 세부 지역(홍대, 건대…) → 매장 → 테마 |
| **운영진** | `ADMIN_PASSWORD` 인증 후 제보 승인 / 세부 지역 관리 / 데이터 현황 |

휴대폰(375px)에서 가로 스크롤 없이 위에서 아래로 한 줄로 이어지도록 설계했습니다.

### 시간표 자동 조회 (`timetable.py`)

- 이용자가 매장을 열 때 **공식 예약 페이지**에서 날짜별 시간표를 읽고 30분간 캐시합니다. 정기적으로 긁어 오지 않고, 운영진이 등록한 매장의 테마를 처음 불러올 때만 여러 곳을 한 번에 엽니다. robots.txt 가 막은 사이트와 네이버는 읽지 않습니다.
- 읽을 줄 아는 예약 시스템은 두 가지입니다. ① 서울이스케이프룸·지구별방탈출이 쓰는 시스템 ② 신비웹이 만든 사이트(`sinbi.py`, 둠이스케이프·이룸에이트·레전드이스케이프·비트포비아 던전 등).
- 예약이 열리지 않은 날짜를 요청하면 일부 사이트는 **오류 없이 오늘 시간표**를 돌려줍니다. 응답의 날짜와 지점을 대조하고, 다르면 열려 있는 같은 요일(공휴일 제외)을 다시 조회합니다.
- `robots.txt` 가 막은 경로는 조회하지 않습니다. 예: 플러스이스케이프는 `/api/` 가 금지되어 확인해 둔 시간표를 씁니다.
- 이용자가 넣은 URL 은 공인 IP 의 http/https 만 허용하고, 리다이렉트마다 다시 검사합니다.

### 말로 짜는 AI 비서 (`ai/`)

```
평소 말투의 요청 → Gemini 가 조건(JSON)으로 변환 → 코드가 검사 → 확인 카드 → 사용자가 확인 → engine.py 가 계산·검증
```

- AI 는 문장을 **조건으로 바꾸는 일만** 합니다. 시간·이동·비용 계산과 검증은 `engine.schedule()`과 `validate_plan()`이 합니다.
- `ai/parse_request.py` 가 AI 의 값을 모두 다시 검사합니다. 등록되지 않은 테마, 지난 날짜, 잘못된 시각은 받지 않고 이유를 보여 줍니다.
- 모호하면 되묻고, 말하지 않은 조건은 현재 설정을 유지합니다. **확인 버튼을 누르기 전에는 아무것도 바뀌지 않습니다.**
- 키가 없거나 오류가 나면 간단한 규칙 해석(`llm.parse_rules`)으로 이어지고, 버튼으로 고르는 기능은 그대로 동작합니다.
- 제한: 글 500자, 접속당 30회, 앱 전체 하루 300회. 횟수는 서버 메모리에 있어 앱이 재시작되면 0부터 다시 셉니다.
- 모델은 `ai/client.py` 의 `DEFAULT_MODEL` 한 곳에서 바꿉니다(Secrets 의 `GEMINI_MODEL` 로도 가능).
- 식사·카페 시간은 따로 받지 않고, 날짜별로 **몇 시부터 몇 시 사이에 방탈출을 할지**만 받습니다.

### 대화로 일정 고치기 (`ai/agent.py`)

- "두 번째 테마 빼고 더 여유 있게"처럼 결과를 보면서 고칩니다.
- AI 가 쓸 수 있는 도구는 **테마 검색 · 조건 변경 · 일정 계산 · 일정 검증** 네 가지뿐입니다.
- 조건 변경은 확인 카드만 만듭니다. 확인하지 않은 변경이 있으면 **계산 도구가 코드에서 거절**합니다.
- 메시지 하나에 AI 호출은 최대 4번, 도구 사용은 최대 6번입니다.
- 답에 나온 시각·분·금액이 엔진 결과나 대화에 없으면 그 답을 버리고 엔진 결과로 만든 요약을 보여 줍니다.
- 일정이 나오지 않으면 엔진의 진단을 근거로 이유와 대안을 제안합니다.

### 조건 옵션

| 옵션 | 설명 |
| --- | --- |
| **다중 날짜** | 여행 날짜를 여러 개 추가/삭제. 1/21~22처럼 1박 2일 연방 가능 |
| **날짜별 시작/종료 제한** | "몇 시 이후 시작(`earliest`)" / "몇 시 이전 종료(`latest`)". 종료는 **익일(자정 이후)** 허용 |
| **중간에 비울 시간** | 날짜마다 식사·약속 시간을 최대 4개까지 비움. 엔진을 바꾸지 않고, 겹치는 시작 시각을 미리 빼서 넣음. 앞뒤로 이동할 시간이 모자라면 경고 (`pace.without_busy`) |
| **운영진 매장·테마 목록** | 이용자가 한 번 불러온 테마가 자동으로 쌓임(Supabase 는 service key 필요). 운영진이 가격, 예약 오픈, 매장 주소 등을 채우고 없어진 테마는 숨김. 이용자가 등록한 새 매장은 승인 뒤에 들어감 |
| **지역 분류와 매장 찾기** | 운영진이 큰 분류와 세부 지역을 표에서 추가·이름 변경·삭제(매장도 함께 이동, `regions.py`). 카카오맵에서 방탈출 매장을 찾아 이름만으로 하나씩 또는 모두 등록하고(되돌리기 가능) 나머지는 나중에 채움. "기타"는 구·시별로 넓게 찾은 뒤 정해 둔 세부 지역의 매장을 뺌. 주소·좌표·전화번호는 저장하지 않고 계산할 때 조회 |
| **공식 사이트 찾기** | 카카오(다음) 웹 검색으로 후보를 모으고 사이트를 직접 열어 제목이 상호인지 확인(본문에만 이름이 있는 모음 사이트는 제외). 같은 브랜드의 지점은 한 사이트를 함께 씀. 여러 매장을 한꺼번에 찾고 운영진이 확인해 저장. AI 를 쓰지 않음 (`sites.py`) |
| **운영진 테마 추가** | 공식 사이트 읽기 / 캡처 사진 / 글 붙여넣기 / 직접 입력. AI 가 읽은 값은 원문에 있는 것만 표에 채우고, 확인 후 저장 (`ai/read_site.py`). 네이버는 약관에 따라 자동으로 읽지 않음 |
| **테마 검색** | 매장·테마·동네·장르 이름으로 찾기. 아직 읽지 않은 매장은 이용자가 누를 때만 조회 |
| **📷 시간표 넣기** | 대화 화면에서 시간표 화면 캡처나 글을 주면 그 시간표로 일정을 계산. 등록되지 않은 매장도 됨. 읽은 값은 이용자가 확인하고 담아야 쓰임. 시간표가 없는 테마는 앱이 먼저 요청함 |
| **예약 오픈 시간 찾기** | 플랜을 보여 준 뒤 매장 사이트와 카카오 웹 검색에서 "며칠 전 몇 시"를 찾아, 근거 문장이 있을 때만 출처와 함께 알려 줌. 날짜는 코드가 계산 (`ai/find_open.py`) |
| **테마 한꺼번에 불러오기** | 공식 사이트가 저장된 매장을 차례로 열어 예약 시스템을 알아내고 테마를 넣음. 소요시간이 없으면 표에서 채움. 모르는 시스템은 AI 로 글을 읽어 운영진이 확인 |
| **시간표 직접 입력** | 자동 조회가 안 되는 매장은 시간표를 적거나 시간표 화면 캡처를 올려 채움. AI 가 읽은 값은 확인하고 저장해야 쓰임 (`ai/read_photo.py`) |
| **테마별 패기** | 일찍 끝낼 자신이 있는 테마에만 0~20분을 고름. 엔진에는 그만큼 줄인 소요시간을 넣고, 화면에는 원래 종료 시각과 실제로 일찍 끝내야 하는 시간을 표시 (`pace.py`) |
| **바쁜 / 여유로운 일정** | 바쁜 일정: 이동시간만 두고 이어서. 여유로운 일정: 같은 매장에서는 이어서 하고, 매장을 옮길 때만 이동시간 외에 30분 이상 더 두며 날짜별로 고르게 나눔(안 되면 단계별로 낮추고 알림) |
| **같은 매장 연방 우선** | 같은 매장에서 다음 타임을 바로 이어 하는 일정에 높은 점수 |
| **날짜 고정(`pinned_date`)** | 테마별로 "이 날짜에만" 고정 |
| **이동수단** | 추천(기본) / 도보 / 대중교통 / 택시·자차. 추천은 매장을 옮길 때마다 고름: 걸어서 15분 이내면 도보, 멀면 대중교통, 택시·자차가 15분 이상 빠르면 택시·자차 (`travel.py`) |
| **이동시간 함수 주입** | `travel_time_fn(store_a, store_b, mode)` 를 직접 넘길 수 있음 (기본: 내장 매트릭스, 카카오 키가 있으면 실시간 추정 + 캐시) |

---

## 2. 폴더 구조

```
escape-scheduler/
├── app.py                        # Streamlit UI (대화 · 직접 고르기 · 운영진)
├── engine.py                     # ★ 핵심 스케줄링 엔진 (UI 코드 0줄, 순수 Python)
├── pace.py                       # 일정 스타일 기준 · 테마별 패기
├── regions.py                    # 매장 분류(큰 분류 > 세부 지역) 편집 계산
├── sinbi.py                      # 신비웹 예약 화면 읽기
├── sites.py                      # 공식 사이트 찾기
├── travel.py                     # 이동수단 추천 · 매장을 옮길 때의 여유
├── ai/                           # 말로 짜는 AI 비서: client.py(Gemini 호출) · parse_request.py(조건 변환·검사) · agent.py(대화로 수정) · read_photo.py(캡처 사진 읽기) · read_site.py(사이트·글 읽기)
├── storage.py                    # 데이터 계층: Supabase 실DB ↔ 로컬 JSON 자동 전환
├── api_clients.py                # 카카오 로컬/모빌리티 API + 하버사인 추정 + 캐시/폴백
├── schema.sql                    # Supabase(PostgreSQL) 테이블 3개 + RLS 정책
├── data/
│   ├── themes.json               # 시드 데이터: 대구 3개 매장 · 7개 테마 (2026-12-30 확인)
│   └── submissions.json          # 로컬 모드 제보 큐 (초기 [])
├── tests/
│   ├── test_engine.py            # 엔진 검증 15개 (겹침·이동시간·식사·7테마×2일 2초·오픈 타임라인…)
│   ├── test_storage.py           # 제보 → 승인 → 정식 DB · Supabase 폴백
│   ├── test_api_clients.py       # 하버사인 · 카카오 API 파싱 · 캐시 폴백
│   └── test_app_smoke.py         # Streamlit AppTest UI 스모크 (streamlit 있을 때만)
├── .streamlit/
│   ├── secrets.toml.example      # Supabase / 카카오 / ADMIN_PASSWORD 예시
│   └── config.toml
├── .github/workflows/tests.yml   # GitHub Actions (push 시 py_compile + pytest)
├── requirements.txt
├── .gitignore
└── README.md
```

---

## 3. 내 PC에서 실행하기 (3분)

```bash
# 1) 폴더로 이동
cd escape-scheduler

# 2) 가상환경 + 패키지 설치
python -m venv .venv
# Windows:  .venv\Scripts\activate
# Mac/Linux: source .venv/bin/activate
pip install -r requirements.txt

# 3) 실행
streamlit run app.py
```

브라우저가 `http://localhost:8501` 로 열리면 성공입니다.
바로 눌러 보려면 오른쪽 **연방 장바구니**의 **`🎯 대구 7테마 예시로 채워 보기`** → **`🔎 최적 플랜 찾기`**!

### 테스트 실행

```bash
pytest -q                                   # 249개 테스트 (streamlit 설치 시 AppTest 포함)
python tests/test_engine.py                 # pytest 없이 엔진 테스트만 간단히 실행 (15/15)
python -m py_compile engine.py storage.py api_clients.py app.py
```

---

## 4. 오늘 안에 무료 배포하기 (GitHub → Streamlit Community Cloud)

### 4-1. GitHub 레포 만들기 + push

```bash
# GitHub 웹: github.com → 새 저장소 → 이름 escape-scheduler · Public → Create
git init
git add .
git commit -m "feat: escape-scheduler MVP (방탈출 연방 스케줄러)"
git branch -M main
git remote add origin https://github.com/<내아이디>/escape-scheduler.git
git push -u origin main
```

> ⚠️ `.streamlit/secrets.toml` 은 `.gitignore` 에 들어 있어 올라가지 않습니다. 키는 절대 커밋하지 마세요.

### 4-2. Streamlit Community Cloud 배포

1. <https://share.streamlit.io> → **Continue with GitHub** 로 로그인
2. **Create app** → Repository `내아이디/escape-scheduler` / Branch `main` / Main file path `app.py`
3. **Deploy!** → 1~2분 뒤 `https://escape-scheduler-xxx.streamlit.app` 공개 URL 완성
4. 이후에는 `git push` 만 하면 **자동 재배포**

키 없이도 바로 배포됩니다(로컬 모드). 무료 DB·지도 API를 붙이려면 아래 5번을 이어서 하세요.

---

## 5. 외부 연동 설정 (전부 선택)

Streamlit Cloud 에서는 앱 → **Settings → Secrets** 에 붙여넣고 저장하면 자동 재배포됩니다.
로컬에서는 `.streamlit/secrets.toml.example` 을 복사해 `.streamlit/secrets.toml` 로 저장하세요.

### 5-1. Supabase 무료 DB (영구 저장 + 제보 승인)

1. <https://supabase.com> → New project (리전 **Northeast Asia (Seoul)**)
2. **SQL Editor** → `schema.sql` 전체를 붙여넣고 **Run** (테이블 3개: `themes` · `submissions` · `travel_cache` + RLS 정책 + Data API GRANT 생성)
3. **Project Settings → API Keys**에서 복사해 Secrets 에 입력:

```toml
SUPABASE_URL = "https://xxxx.supabase.co"
SUPABASE_KEY = "sb_publishable_..."       # Publishable key: 읽기 / 제보 등록
SUPABASE_SERVICE_KEY = "sb_secret_..."    # Secret key: 운영진 승인 전용. 절대 공개 금지!
```

- `SUPABASE_SERVICE_KEY` 는 "운영진 승인" 저장에만 씁니다(RLS 우회). 없으면 승인 저장 시 안내만 표시됩니다.
- `themes` 테이블이 비어 있어도 됩니다. 시드 7개(`data/themes.json`)와 DB 를 합쳐 보여 주며, 같은 id 는 DB 값이 우선합니다. 시드 테마를 내리려면 `themes.json` 에서 지우고 push 하세요.

### 5-2. 카카오 디벨로퍼스 (매장 검색 · 이동시간)

1. <https://developers.kakao.com> → 앱 생성 → **[카카오맵] → [사용 설정] → 상태 ON** (꺼져 있으면 403)
2. **REST API 키**를 복사해 Secrets 에:

```toml
KAKAO_REST_API_KEY = "...."
# 카카오모빌리티 길찾기 전용 키가 따로 있으면:
KAKAO_MOBILITY_REST_API_KEY = "...."
```

- **카카오 로컬 API** (`dapi.kakao.com/v2/local/search/address.json`, `keyword.json`): 좌표가 없는 매장(플러스이스케이프)을 주소→좌표로 조회
- 좌표가 모두 있으면 **하버사인 거리 × 1.25 배율**로 도보/대중교통/택시 시간 추정, 택시는 키가 있으면 **카카오모빌리티 길찾기** 시도
- 도보·대중교통은 **카카오맵 경로 조회 API**(2026-07-21 공개, 각각 하루 1,000건 무료), 택시·자차는 카카오모빌리티 길찾기를 씁니다. 키가 없거나 한도를 넘으면 추정값으로 바뀝니다
- 카카오가 준 소요시간은 **DB에 저장하지 않습니다**(카카오 데브톡 운영진 답변에 따름). 한 번 계산하는 동안만 기억합니다
- 대중교통을 골라도 걸어서 10분 이내이거나 걷는 편이 빠르면 도보로 표시합니다(`travel.py`)
- **키가 없거나 실패하면** 내장 테이블로 자동 폴백: 서울이스케이프룸↔지구별 **도보 6분(0.4km)**, 플러스이스케이프↔동성로 **대중교통 29분 / 택시 12분**

### 5-3. 운영진 승인 비밀번호

```toml
ADMIN_PASSWORD = "길고-추측하기-어려운-값"
```

설정하지 않거나 예시 값 `change-me` 그대로면 🔐 운영진 승인 탭은 잠금 안내만 표시됩니다.

---

## 6. 시드 데이터 — 대구 3개 매장 · 7개 테마 (2026-12-30 확인)

| 매장 | 주소 | 테마 | 시간 | 인원 | 가격 | 타임표 | 오픈 | 기타 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 플러스이스케이프 | 대구 동구 장등로 36-1 6층 | **루나빌리지** | 180분 | 2~6 | 2인 158,000원 (평일 1인 79,000원 · 3인 195,000원) | `10:30 · 14:40 · 19:00` | **D-14 22:00** | 난이도 5 · 🔥 tight |
| 서울이스케이프룸 대구 동성로점 | 대구 중구 동성로6길 52 | **접견** | 60분 | 2~5 | 1인 25,000원 | `12:20 · 13:30 · 14:40 · 15:50 · 17:00 · 18:10 · 19:20 · 20:30 · 21:40 · 22:50` | D-14 00:00 | 스릴러 |
| 〃 | 〃 | **만찬** | 60분 | 2~4 | 1인 25,000원 | `12:25 · 13:35 · 14:45 · 15:55 · 17:05 · 18:15 · 19:25 · 20:35 · 21:45 · 22:55` | D-14 00:00 | 스릴러 |
| 〃 | 〃 | **오모테나시** | 77분 | 2~6 | 1인 28,000원 (선결제 26,000원 → 2인 52,000원) | `12:25 · 13:55 · 15:25 · 16:55 · 18:25 · 19:55 · 21:25 · 22:55` | D-14 00:00 | 공포 3 · 난이도 4 · **지하 1층(B1) 방문** |
| 〃 | 〃 | **춘단화** | 70분 | 2~6 | 1인 27,000원 | `12:20 · 13:50 · 15:20 · 16:50 · 18:20 · 19:50 · 21:20 · 22:50` | D-14 00:00 | 난이도 3 · 공포 2 · **지하 1층(B1) 방문** |
| 지구별방탈출 대구점 | 대구 중구 동성로 15-1 3~5층 | **잉카** | 80분 | 2~6 | 1인 28,000원 | `10:40 · 12:20 · 14:00 · 15:40 · 17:20 · 19:00 · 20:40 · 22:20` | D-14 00:00 | 공포 0 · 난이도 4 · 🔥 tight |
| 〃 | 〃 | **펭귄키우기** | 60분 | 2~4 | 1인 21,000원 | `10:40 · 12:00 · 13:20 · 14:40 · 16:00 · 17:20 · 18:40 · 20:00 · 21:20 · 22:40` | D-14 00:00 | 난이도 5 · 🔥 tight |

- **2인 합계 462,000원** (이 테스트 스위트에서 검증)
- **좌표**: 서울이스케이프룸·지구별은 카카오맵 길찾기에서 얻은 좌표. **플러스이스케이프는 실제 좌표를 확인하지 못해 `null`** 로 두었고, 이동시간은 매장 간 테이블로 처리합니다(카카오 키를 넣으면 자동 조회).
- 타임표는 **평일 기준**입니다. 주말·공휴일 타임표와 프로모션(조조·심야·연방 할인)은 예약 페이지에서 확인하세요.

---

## 7. 스케줄링 엔진 (`engine.py`) 설계

```python
import engine
res = engine.schedule(
    ["luna_village", "seoul_gyeongyeon", "seoul_manchan", "seoul_omotenashi",
     "seoul_chundanhwa", "earth_inca", "earth_penguin"],
    days=[{"date": "2027-01-21", "earliest": "10:00", "latest": "23:00"},
          {"date": "2027-01-22", "earliest": "10:00", "latest": "23:00"}],
    dataset=json.load(open("data/themes.json", encoding="utf-8")),
    options=engine.ScheduleOptions(slack_min=0, prefer_same_store=True, lunch_minutes=0, max_plans=3),
)
res["plans"][0]["label"]            # '플랜 A'
res["plans"][0]["total_cost"]       # 462000
res["plans"][0]["open_timeline"]    # 날짜·시간순 예약 오픈 타임라인
engine.validate_plan(res["plans"][0], dataset)   # [] → 하드 제약 위반 0건
```

### 7-1. 하드 제약 (절대 위반하지 않음)

1. 테마는 자기 **타임표의 시각**에만 시작하고 **소요시간**만큼 진행
2. 날짜별 `earliest` 이후 시작 · `latest` 이전 종료 (`latest` 는 24:00/익일 허용)
3. 연속한 두 테마 사이 이동시간 확보: `다음.start − 이전.end ≥ travel` (같은 매장 0분)
4. **패기**: `slack_min` 이 있으면 `travel + tight_extra − slack_min` 까지 허용.
   단 `slack_skip_tight=True`(기본)이면 **양쪽 중 하나라도 `tight` 인 전환에는 패기 미적용**,
   대신 `tight_gap_min` 만큼 추가 휴식 간격 요구
5. **식사**: 켜면 그 날짜 일정 안에 식사 블록(점심/저녁 N분)이 시간대 안에 실제로 존재하고, 어떤 테마와도 겹치지 않아야 함 (첫 테마 전 / 테마 사이 / 마지막 테마 뒤 모두 가능)

### 7-2. 점수 (소프트 목표 — 높을수록 좋은 플랜)

| 항목 | 가중치 |
| --- | --- |
| 🏬 같은 매장 연방 보너스 | 간격 20분 이내 `+14`, 45분 이내 `+9`, 그 이상 `+4` |
| 🔥 빡센 테마 여유 | 뒤 휴식 최대 30분 × `0.4/분`, 앞 여유 최대 20분 × `0.2/분` |
| ⏳ 대기 페널티 | 테마 사이 순수 대기(이동·식사 제외) `−0.2/분` |
| ⚡ 패기 겹침 페널티 | `−1.5/분` |
| 🏁 마감 여유 | `latest` 보다 일찍 끝날수록 최대 90분 × `0.12/분` |

### 7-3. 탐색 알고리즘

- **하루 단위 비트마스크 DP**: 상태 `(사용한 테마 마스크, 마지막 테마·타임, 식사 배치 여부)` → 상위 2개 경로 유지(`STATE_BEAM=2`)
  → `(날짜, 테마 부분집합)` 별 상위 일정(`SUBSET_BEAM=4`) 도출
- **날짜 분배(파티션)**: 날짜들에 테마 부분집합을 나눠 배치(최대 6,000 분배, 시간 상한 `time_limit_s=2.5s`)
- **상위 K 조합**: 각 날짜의 상위 일정 리스트에서 k-best 합 조합(힙) → 후보 플랜 풀
- **서로 다른 플랜 선택 3단계**: ① 날짜 순서만 바꾼 복사본을 제외한 **구조가 다른 플랜** → ② 테마→날짜 배정이 다른 플랜 → ③ 시간 배치가 다른 플랜
- 실측: **7테마 × 2일 ≈ 20~30ms**, 후보 1,000개 이상 탐색 (테스트에서 2초 미만 보장)

### 7-4. 독립 검증기 `validate_plan()`

엔진 결과를 다시 처음부터 계산해 **타임표·소요시간·시간 제한·이동시간·패기 한도·식사 시간대·겹침·비용 합계·오픈 규칙·정렬**을 검사합니다.
테스트와 UI(플랜 상단 "✅ 하드 제약 자동 검증 통과")에서 그대로 사용합니다.

### 7-5. 시간 모델 메모

- 시각은 자정 기준 분 단위로 계산하고 `24:00` 이상은 익일로 표시(`00:12 (+1일)`)
- `earliest`/`latest` 는 **"그 시각 이후 시작 / 이전 종료"** 라는 경계값이며, 도시 도착 시각·숙소 출발 시각은 다루지 않습니다(첫 테마 전 시간은 대기 페널티 없음)
- 매장 안내의 "시작 10~15분 전 도착" 여유는 엔진에 자동 반영되지 않습니다(필요하면 `tight_gap_min` 으로 조절)

---

## 8. 데이터 거버넌스 — 왜 크롤링하지 않았나

- 코로리방탈출·전국방탈출·빠방 등은 **공개 API가 없고**, 코로리 약관·개인정보처리방침에 자동 수집(크롤링)·재배포 금지가 명시되어 있습니다.
- 대신 **합법·지속가능한 3단 구조**로 설계했습니다.

```
① 공식 지도 API (카카오 로컬)     → 매장 주소·좌표 (전국 확장 가능)
② 사람이 확인한 시드 (themes.json) → 대구 3매장 7테마 (공식 예약 페이지 확인값)
③ 사용자 기여형 DB (submissions)   → 유저가 공식 예약 URL+사실 정보 제보
      pending ──(운영진 검토·승인)──▶ approved (themes 정식 DB)
```

- 제보 화면은 **"1회성 임시 사용(현재 세션 장바구니에만)"** 옵션으로 즉시 스케줄 계산에 쓸 수 있고,
  동시에 **`pending`** 으로 저장 → 운영진이 🔐 탭에서 확인·승인하면 정식 DB로 반영됩니다.
- 저작권 있는 후기·평점은 수집하지 않습니다.

### Supabase 스키마 요약 (`schema.sql`)

| 테이블 | 용도 | 주요 컬럼 |
| --- | --- | --- |
| `themes` | 승인된 정식 테마 DB | `id`, `store_id`, `name`, `duration_min`, `time_slots text[]`, `open_days_before`, `open_time`, `price_per_person`, `prepay_price_per_person`, `price_table jsonb`, `tight`, `difficulty`, `fear_level`, `booking_url`, `status`, `extra jsonb` |
| `submissions` | 제보 큐 | `id uuid`, `status` (`pending`/`approved`/`rejected`), `payload jsonb`, `source_url`, `submitter_note`, `reviewed_at`, `review_note` |
| `travel_cache` | 이동시간 값(예전 버전이 쓰던 표. 지금은 새로 저장하지 않음) | `(origin_key, dest_key, mode)` PK, `duration_min`, `distance_km`, `source`, `expires_at` |

RLS: anon 은 `themes`(approved) 읽기 · `submissions` pending 등록·읽기 · `travel_cache` 읽기/쓰기만 가능,
**쓰기(승인 반영)는 service_role 키로만** 가능합니다.

### 저장소 모드

| 모드 | 조건 | 동작 |
| --- | --- | --- |
| `supabase` | Secrets 에 `SUPABASE_URL` + `SUPABASE_KEY` | 실DB 읽기/제보/승인 (영구 저장). 조회 장애 시 시드만 표시하고, 제보 저장 실패는 오류로 알림 |
| `local` (기본) | 위 키 없음 · 키/URL 형식 오류 | `data/themes.json` + `data/submissions.json` + 메모리 캐시. 파일 쓰기가 막히면 메모리 보관(앱은 계속 동작) |
| 세션 1회성 | "1회성 임시 사용" 체크 | `st.session_state` 에만 존재 (서버 재시작·세션 종료 시 사라짐) |

> Streamlit Cloud 무료 플랜은 재시작 시 로컬 파일 변경이 초기화될 수 있습니다. 영구 저장이 필요하면 Supabase 모드를 쓰세요.

---

## 9. 테스트 결과 (이 저장소에서 실제 실행)

```
$ pytest -q
249 passed

$ python tests/test_engine.py
15/15 passed
```

| 테스트 | 검증 내용 |
| --- | --- |
| `test_seed_data_matches_confirmed_facts` | 3매장 7테마 시드 값(타임표·가격·오픈 규칙·tight·B1 안내·좌표 null), 2인 합계 462,000원 |
| `test_slack_zero_has_no_overlap` | 패기 0분 → 겹침 0건 + `validate_plan` 통과 |
| `test_slack_ten_allows_overlap_for_non_tight_theme` | 패기 10분 → 5분 겹침 허용 |
| `test_slack_ten_skips_tight_theme_by_default` | tight 테마에는 패기 미적용(기본) / 옵션 해제 시 허용 / `tight_gap_min` 동작 |
| `test_travel_time_respected_with_real_dataset` | 매장 간 이동시간 미준수 0건 · 도보 6분/대중교통 29분/택시 12분 · 폴백 규칙 |
| `test_injected_travel_time_fn_is_used` | `travel_time_fn(store_a, store_b, mode)` 주입 동작 |
| `test_meal_blocks_are_reserved` / `test_meal_option_off_has_no_meal_blocks` | 점심·저녁 60분이 시간대 안에 확보, 테마와 미겹침 / 옵션 꺼짐 시 미생성 |
| `test_full_seven_themes_two_days_under_two_seconds` | 7테마 × 2일(2027-01-21/22) **2초 내** 완료 · 플랜 A/B/C · 서로 다른 구조 · 462,000원 · 오픈 타임라인 정렬 |
| `test_open_timeline_flags_passed_opens` | 오픈 지남/남음 판별 |
| `test_pinned_date_is_respected` · `test_date_time_limits_are_respected` | 날짜 고정 · 시작/종료 제한 |
| `test_infeasible_returns_diagnostics` | 불가능 시 이유·개선 제안 반환 |
| `test_validator_detects_violation` | 검증기가 잘못된 타임표를 잡아냄 |
| `test_storage.py` (16) | 제보 pending → 승인 → 정식 DB(+새 매장) · 반려 · 오류 · Supabase 장애 시 시드 표시·복구 · 시드/DB 병합 · GRANT 확인 · row 왕복 변환 |
| `test_api_clients.py` (17) | 하버사인 · 이동수단별 추정 순서 · 카카오 로컬/모빌리티 파싱·오류 · 테이블 최우선 · 캐시 · 모빌리티 택시 |
| `test_timetable_llm.py` (24) | 날짜 대조·같은 요일 대체 · 위험 URL 차단 · robots.txt · 날짜별 시간표 |
| `test_pace.py` (11) | 고른 테마에만 패기 적용, 원래 종료 시각 표시, 매장을 옮길 때만 여유 적용, 날짜별 고른 분배, 이동수단 추천 |
| `test_sinbi.py` (4) | 신비웹 예약 화면 세 가지 모양 읽기, 지점 고르기, 첫 화면에서 예약 화면 찾기 |
| `test_find_open.py` (16) | 예약 오픈 시간 찾기: 원문에 없는 답 버리기, 다른 매장 글 빼기 |
| `test_sites.py` (23) | 공식 사이트 찾기(제목으로 확인, 모음 사이트 제외, 같은 브랜드는 한 사이트), 적은 시간표 읽기, 네이버 자동 접속 차단, 원문에 없는 이름·시각 버리기 |
| `test_regions.py` (6) | 분류 이름 변경·이동·삭제, 매장이 사라지지 않음 |
| `test_ai_agent.py` (25) | 도구 5개 제한, 일정 밖 요청 거절, 확인 전 계산 차단, 호출 상한, 근거 없는 숫자 차단, 대화로 수정, 불가능할 때 대안 |
| `test_ai_assistant.py` (50) | 가짜 AI 응답으로 정상·모호·없는 테마·잘못된 시각·자정 넘김·키 없음·API 오류·횟수 초과, 확인 전 미반영 |
| `test_app_smoke.py` (42) | AppTest 로 첫 로드 · 예시 7테마 → 플랜 3개 · 조건 변경 후 재계산 · 제보 폼 → 임시 담기 → 승인 반영 |

> 참고: 이 작업 환경의 시스템 Python 에는 `pytest`·`streamlit` 이 없어, `pip install --target` 으로 별도 폴더에 설치한 뒤
> `PYTHONPATH=<그 폴더> python -m pytest -q` 로 실행했습니다. `python tests/test_engine.py` 는 아무 설치 없이도 실행됩니다.

---

## 10. 포트폴리오 · 면접용 설명

### 한 줄 요약

> "방탈출 연방 짜는 데 2시간 걸리던 걸, **제약조건 최적화 엔진**으로 바꿔 20ms 만에 플랜 A·B·C를 뽑아 주는 웹 서비스입니다.
> 실제로 제 여행 일정을 이 앱으로 짰고, 7테마 일정에서 시간 오류 0건을 테스트로 보장합니다."

### Before → After

| | Before (수동) | After (escape-scheduler) |
| --- | --- | --- |
| 일정 짜기 | 타임표 대조·이동시간 검색 **수작업 수십 분** | `＋ 담기` → 버튼 한 번 **20ms** |
| 조건 반영 | 머릿속 계산 · 실수(겹침·이동 부족) 잦음 | 하드 제약 **자동 검증 0건** |
| 예약 오픈 | D-14 00:00 / 22:00 **수동 메모** | **⏰ 오픈 타임라인 자동 정렬** |
| 데이터 | 크롤링 리스크 | 공식 API + **사용자 기여형 pending→approved** |

### "AI" 포인트 — LLM을 어디에 쓰지 않았는지가 핵심

- **계산은 알고리즘에 맡겼습니다.** 시간표·이동시간·겹침은 LLM이 만들면 환각이 생기지만,
  비트마스크 DP + k-best 조합 + 독립 검증기(`validate_plan`)로 **재현 가능한 정답**을 계산합니다.
- 확장 계획(v2, `schema.sql` 주석 참고): Supabase `pgvector` 로 테마 후기 임베딩 → *"공포 약하고 시간 빡센 테마는 간격 띄워서"* RAG 검색,
  LLM Tool Calling(`add_theme` / `set_constraint`)으로 자연어 조건 → `engine.py` 재실행, **Eval 지표**(겹침·이동 위반 0건, 파싱 정확도) README에 실측 표기.

### 검증 · 품질 지표

- `pytest` **70개 통과** — 하드 제약 위반 0건, 7테마×2일 2초 내 탐색, 오픈 타임라인 규칙 일치
- 7테마 2일 탐색 후보 1,000+ 개 중 구조가 다른 상위 3개 선택
- 모듈 분리: `engine.py`(순수 로직, UI 0줄) · `storage.py`(저장소 추상화) · `api_clients.py`(외부 API) · `app.py`(UI)
- 외부 키 없이도 동작하는 **기본값 폴백** 설계(로컬 JSON · 내장 이동시간 테이블 · 하버사인 추정)

### 한계와 다음 단계

1. 주말·공휴일 타임표와 매장 프로모션(조조·심야·연방 할인) 미반영 — 시드 확장·제보로 보완
2. 도시 도착 시각·KTX·숙소 동선은 범위 밖 (필요 시 날짜별 `earliest` 로 반영)
3. 매장 안내의 "10~15분 전 도착" 여유는 `tight_gap_min` 으로 수동 조절
4. RAG(후기 검색)·Agent(자연어 조건)·Eval 대시보드는 v2 로드맵

---

## 11. 라이선스 · 데이터 출처

- 코드: MIT 라이선스로 자유롭게 사용 가능
- 시드 데이터: 각 매장 공식 예약 페이지·공식 홈페이지에서 사람이 직접 확인해 입력 (2026-12-30). 가격·타임표는 변동될 수 있으니 예약 전 공식 페이지에서 최종 확인하세요.
