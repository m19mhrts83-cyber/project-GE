-- 物件の「段階」（依頼デッキ 第2弾・アイテム492）。additive・繰り返し可。
-- 既存の status / inquiry_status は変えない（今の画面と台本がそれで動いている）。
-- stage は最新の写し、正本は kurashift_re_deal_stage_events（誰がいつ動かしたか）。
alter table public.kurashift_re_deals
  add column if not exists stage text,
  add column if not exists stage_updated_at timestamptz;

alter table public.kurashift_re_deals
  drop constraint if exists kurashift_re_deals_stage_check;
alter table public.kurashift_re_deals
  add constraint kurashift_re_deals_stage_check
  check (stage is null or stage in (
    'candidate','inquiry','replied','researching','viewing','offer','loan','closing','passed'
  ));

comment on column public.kurashift_re_deals.stage is
  '物件の段階。null=未設定（旧来の inquiry_status で見る）。書くのは scripts/jarvis_deal_stage.py だけ。';

create table if not exists public.kurashift_re_deal_stage_events (
  id uuid primary key default gen_random_uuid(),
  deal_id uuid not null references public.kurashift_re_deals(id) on delete cascade,
  from_stage text,
  to_stage text not null,
  actor text not null,
  run_id text,
  decision_id text,
  note text,
  created_at timestamptz not null default now(),
  constraint kurashift_re_deal_stage_events_to_check check (to_stage in (
    'candidate','inquiry','replied','researching','viewing','offer','loan','closing','passed'
  ))
);
create index if not exists kurashift_re_deal_stage_events_deal_idx
  on public.kurashift_re_deal_stage_events (deal_id, created_at desc);

alter table public.kurashift_re_deal_stage_events enable row level security;
revoke all on public.kurashift_re_deal_stage_events from public, anon;

drop policy if exists kurashift_re_deal_stage_events_members on public.kurashift_re_deal_stage_events;
create policy kurashift_re_deal_stage_events_members on public.kurashift_re_deal_stage_events
  for all to authenticated
  using ((select private.app_is_member()))
  with check ((select private.app_is_member()));

grant select, insert, update, delete on public.kurashift_re_deal_stage_events
  to authenticated, service_role;
