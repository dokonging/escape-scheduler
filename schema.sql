-- =============================================================================
-- escape-scheduler · Supabase(PostgreSQL) 스키마
-- Supabase 대시보드 → SQL Editor 에 통째로 붙여넣고 Run 하면 됩니다.
--
-- 테이블 3개
--   1) themes       : 관리자가 승인한 정식 테마 DB (status = 'approved')
--   2) submissions  : 유저 제보 큐 (pending → approved / rejected)
--   3) travel_cache : 카카오 등 이동시간 API 결과 캐싱(무료 할당량 방어)
--
-- 권한(RLS) 설계
--   - anon key(앱)   : themes 읽기 / submissions 등록(pending)·읽기 / travel_cache 읽기·쓰기
--   - service_role   : RLS를 우회해 themes 쓰기·submissions 상태 변경 (관리자 승인)
--   → 앱 secrets 의 SUPABASE_KEY(anon)는 공개돼도 되는 키,
--     SUPABASE_SERVICE_KEY(service_role)는 관리자 승인 전용으로 절대 공개 금지!
--   (Streamlit Community Cloud 의 Secrets 에만 넣으세요.)
-- =============================================================================

create extension if not exists pgcrypto;  -- gen_random_uuid()

-- -----------------------------------------------------------------------------
-- 1) themes — 승인된 정식 테마 DB
-- -----------------------------------------------------------------------------
create table if not exists public.themes (
  id                        text primary key,
  store_id                  text not null,
  store_name                text,
  region                    text,
  name                      text not null,
  genre                     text,
  duration_min              int  not null check (duration_min > 0),
  min_players               int,
  max_players               int,
  price_per_person          int,
  prepay_price_per_person   int,
  price_table               jsonb,            -- 예: {"2": 158000, "3": 195000}
  price_note                text,
  time_slots                text[] not null default '{}',  -- 예: {"10:30","14:40","19:00"}
  open_days_before          int  not null default 14,      -- D-14 오픈
  open_time                 text not null default '00:00', -- '00:00' 또는 '22:00'
  booking_url               text,
  note                      text,
  difficulty                int,              -- 1~5 (미표기 null)
  fear_level                int,              -- 공포 0~5 (미표기 null)
  tight                     boolean not null default false, -- 시간 남기기 빡센 테마
  status                    text not null default 'approved'
                            check (status in ('pending', 'approved', 'rejected')),
  source                    text,             -- 출처(공식 페이지·확인일 등)
  extra                     jsonb not null default '{}'::jsonb, -- 매장 스냅샷 등 부가 정보
  created_at                timestamptz not null default now(),
  updated_at                timestamptz not null default now()
);

create index if not exists themes_store_idx  on public.themes (store_id);
create index if not exists themes_region_idx on public.themes (region);
create index if not exists themes_status_idx on public.themes (status);

-- -----------------------------------------------------------------------------
-- 2) submissions — 유저 제보 큐 (pending / approved / rejected)
-- -----------------------------------------------------------------------------
create table if not exists public.submissions (
  id              uuid primary key default gen_random_uuid(),
  status          text not null default 'pending'
                  check (status in ('pending', 'approved', 'rejected')),
  payload         jsonb not null,          -- 제보된 테마 원본(dict) — 승인 시 themes 로 반영
  source_url      text,                    -- 유저가 알려준 공식 예약 페이지 URL
  submitter_note  text,
  created_at      timestamptz not null default now(),
  reviewed_at     timestamptz,
  review_note     text
);

create index if not exists submissions_status_idx  on public.submissions (status);
create index if not exists submissions_created_idx on public.submissions (created_at desc);

-- -----------------------------------------------------------------------------
-- 3) travel_cache — 이동시간 API 결과 캐싱
-- -----------------------------------------------------------------------------
create table if not exists public.travel_cache (
  origin_key   text not null,             -- 출발 매장 주소(또는 id)
  dest_key     text not null,             -- 도착 매장 주소(또는 id)
  mode         text not null check (mode in ('walk', 'transit', 'taxi')),
  duration_min numeric,
  distance_km  numeric,
  source       text,                      -- kakao_mobility_directions / haversine_estimate ...
  payload      jsonb not null default '{}'::jsonb,
  fetched_at   timestamptz not null default now(),
  expires_at   timestamptz not null default (now() + interval '30 days'),
  primary key (origin_key, dest_key, mode)
);

-- -----------------------------------------------------------------------------
-- updated_at 자동 갱신
-- -----------------------------------------------------------------------------
create or replace function public.set_updated_at()
returns trigger language plpgsql as $$
begin
  new.updated_at = now();
  return new;
end;
$$;

drop trigger if exists themes_set_updated_at on public.themes;
create trigger themes_set_updated_at
before update on public.themes
for each row execute function public.set_updated_at();

-- -----------------------------------------------------------------------------
-- RLS(행 수준 보안) 정책
-- -----------------------------------------------------------------------------
alter table public.themes       enable row level security;
alter table public.submissions  enable row level security;
alter table public.travel_cache enable row level security;

-- themes: 누구나 승인된 테마 읽기
drop policy if exists "themes_public_read" on public.themes;
create policy "themes_public_read"
  on public.themes for select
  using (status = 'approved');

-- themes: 쓰기는 service_role 전용 (service_role 은 RLS 를 우회하므로 별도 정책 불필요,
--         anon 의 쓰기를 명시적으로 막기 위해 정책을 만들지 않는다)

-- submissions: 누구나 pending 상태로만 등록 가능
drop policy if exists "submissions_public_insert" on public.submissions;
create policy "submissions_public_insert"
  on public.submissions for insert
  with check (status = 'pending');

-- submissions: 현황 확인용으로 읽기 허용 (민감 정보 없음)
drop policy if exists "submissions_public_read" on public.submissions;
create policy "submissions_public_read"
  on public.submissions for select
  using (true);

-- submissions: 상태 변경은 service_role 만 (아래 정책은 service_role 을 위한 참고용;
--              service_role 은 RLS 를 우회하므로 실제로는 anon 차단 효과)
drop policy if exists "submissions_admin_update" on public.submissions;
create policy "submissions_admin_update"
  on public.submissions for update
  using (auth.role() = 'service_role');

-- travel_cache: 앱(anon)이 읽고 쓸 수 있음 (비밀 정보 없는 캐시)
drop policy if exists "travel_cache_public_all" on public.travel_cache;
create policy "travel_cache_public_all"
  on public.travel_cache for all
  using (true)
  with check (true);

-- -----------------------------------------------------------------------------
-- Data API 권한(GRANT)
--   2026-05-30 이후 만든 Supabase 프로젝트는 public 테이블을 API 에 자동 노출하지 않으므로
--   아래 GRANT 가 없으면 앱에서 "permission denied" 가 납니다. (행 단위 제한은 위 RLS 가 담당)
-- -----------------------------------------------------------------------------
grant usage on schema public to anon, service_role;
revoke all on public.themes, public.submissions, public.travel_cache from anon, authenticated;
grant select                         on public.themes       to anon;
grant select, insert                 on public.submissions  to anon;
grant select, insert, update         on public.travel_cache to anon;
grant select, insert, update, delete on public.themes, public.submissions, public.travel_cache to service_role;

-- 시드 7테마는 SQL 로 넣지 않아도 됩니다.
-- 앱이 data/themes.json(시드) 과 themes 테이블을 합쳐 보여 주며, 같은 id 는 DB 값이 우선합니다.

-- -----------------------------------------------------------------------------
-- (v2 · RAG 확장 예정) 테마 후기 임베딩용 컬럼 — 지금은 주석으로 둡니다.
-- create extension if not exists vector;
-- alter table public.themes add column if not exists review_embedding vector(1536);
-- -----------------------------------------------------------------------------
