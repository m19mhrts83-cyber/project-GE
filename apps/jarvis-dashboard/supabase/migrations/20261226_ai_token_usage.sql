-- AI のトークン消費（アイテム649・2026-12-26 松野さん了承の5者協議の案・第1段）
-- 入れるのは Mac の scripts/jarvis_ai_token_kpi.py（数とメタ情報だけ。本文・プロンプトは入れない）。
-- 読むのは KPI ボードの9枚目「トークン」（サーバーで service_role）。サーバー専用表なので authenticated・anon には渡さない。
-- 足すだけ。既存の表・関数・権限は変えない。何度当てても同じ。
-- 戻し方: drop view ai_token_unit_total, ai_token_unit_weekly, ai_token_weekly; drop function ai_token_replace_day; drop table ai_token_usage_daily;

create table if not exists public.ai_token_usage_daily (
  day date not null,                       -- JST の日
  provider text not null check (provider in ('claude_code', 'codex')),
  contract text not null,                  -- 枠（claude_max・chatgpt_plus など）。比べるのは同じ契約どうしだけ
  model text not null,
  lane text not null check (lane in ('worker', 'automation', 'bot_chat', 'other')),
  unit_kind text not null check (unit_kind in ('item', 'task', 'workspace', 'automation', 'bot', 'other')),
  unit_id text not null,                   -- アイテム番号・定時の名前・ボット番号など（成果物1件）
  unit_label text not null default '',
  bot text not null default '',            -- 持ち主のボット番号（分からなければ空）
  measure text not null default 'measured' check (measure in ('measured', 'pct_only', 'unavailable')),
  requests integer not null default 0,
  sessions integer not null default 0,
  sub_requests integer not null default 0, -- うちサブエージェントの応答
  input_new bigint not null default 0,     -- 新規入力
  cache_write bigint not null default 0,   -- キャッシュ書き込み
  cache_read bigint not null default 0,    -- キャッシュ読み
  output bigint not null default 0,        -- 出力（思考・推論を含む）
  reasoning bigint not null default 0,     -- うち思考・推論（出せる時だけ）
  updated_at timestamptz not null default now(),
  primary key (day, provider, contract, model, lane, unit_kind, unit_id, bot)
);
alter table public.ai_token_usage_daily enable row level security;
revoke all on table public.ai_token_usage_daily from public, anon, authenticated;
grant select, insert, update, delete on table public.ai_token_usage_daily to service_role;

-- 1日分をまるごと置き換える（1回の取引。途中で切れて半端な日が残らない）
create or replace function public.ai_token_replace_day(p_day date, p_rows jsonb)
returns integer
language plpgsql
set search_path = ''
as $$
declare n integer;
begin
  if jsonb_typeof(p_rows) <> 'array' then raise exception 'p_rows must be an array'; end if;
  if exists (select 1 from jsonb_array_elements(p_rows) r where (r ->> 'day')::date <> p_day) then
    raise exception 'row day differs from p_day';
  end if;
  delete from public.ai_token_usage_daily where day = p_day;
  insert into public.ai_token_usage_daily (day, provider, contract, model, lane, unit_kind, unit_id, unit_label, bot, measure,
    requests, sessions, sub_requests, input_new, cache_write, cache_read, output, reasoning)
  select p_day, r ->> 'provider', r ->> 'contract', r ->> 'model', r ->> 'lane', r ->> 'unit_kind', r ->> 'unit_id',
         coalesce(r ->> 'unit_label', ''), coalesce(r ->> 'bot', ''), coalesce(r ->> 'measure', 'measured'),
         coalesce((r ->> 'requests')::integer, 0), coalesce((r ->> 'sessions')::integer, 0), coalesce((r ->> 'sub_requests')::integer, 0),
         coalesce((r ->> 'input_new')::bigint, 0), coalesce((r ->> 'cache_write')::bigint, 0), coalesce((r ->> 'cache_read')::bigint, 0),
         coalesce((r ->> 'output')::bigint, 0), coalesce((r ->> 'reasoning')::bigint, 0)
    from jsonb_array_elements(p_rows) r;
  get diagnostics n = row_count;
  return n;
end;
$$;
revoke all on function public.ai_token_replace_day(date, jsonb) from public, anon, authenticated;
grant execute on function public.ai_token_replace_day(date, jsonb) to service_role;

-- 並べる目安（入力換算）。料金の比率で重み付けした推測で、枠の減り方そのものではない（画面にもそう出す）
--   Claude: 新規1・書き込み1.25・読み0.1・出力5 ／ Codex: 新規1・書き込み1・読み0.1・出力8
-- 週は月曜はじまり（JST の日で切る）

-- 週×契約×モデル×持ち場（エージェント／モデル／契約ごとの週次）。行は少ない（1000行の上限に当たらない）
create or replace view public.ai_token_weekly
with (security_invoker = true) as
select date_trunc('week', day)::date as week_start, provider, contract, model, lane,
       sum(requests)::bigint as requests, sum(sessions)::bigint as sessions, sum(sub_requests)::bigint as sub_requests,
       sum(input_new)::bigint as input_new, sum(cache_write)::bigint as cache_write, sum(cache_read)::bigint as cache_read,
       sum(output)::bigint as output, sum(reasoning)::bigint as reasoning,
       count(distinct day)::integer as days,
       round(sum(case when provider = 'codex' then input_new + cache_write + 0.1 * cache_read + 8 * output
                      else input_new + 1.25 * cache_write + 0.1 * cache_read + 5 * output end))::bigint as weight
  from public.ai_token_usage_daily
 group by 1, 2, 3, 4, 5;

-- 週×成果物1件（タスク別）。いちばん多く使ったモデルも添える
create or replace view public.ai_token_unit_weekly
with (security_invoker = true) as
with m as (
  select date_trunc('week', day)::date as week_start, contract, unit_kind, unit_id, model,
         max(unit_label) as unit_label, max(bot) as bot, max(lane) as lane, max(provider) as provider,
         sum(requests) as requests, sum(sub_requests) as sub_requests,
         sum(input_new) as input_new, sum(cache_write) as cache_write, sum(cache_read) as cache_read, sum(output) as output,
         sum(case when provider = 'codex' then input_new + cache_write + 0.1 * cache_read + 8 * output
                  else input_new + 1.25 * cache_write + 0.1 * cache_read + 5 * output end) as weight
    from public.ai_token_usage_daily
   group by 1, 2, 3, 4, 5
)
select week_start, contract, unit_kind, unit_id, max(unit_label) as unit_label, max(bot) as bot, max(lane) as lane, max(provider) as provider,
       (array_agg(model order by weight desc))[1] as top_model, count(*)::integer as models,
       sum(requests)::bigint as requests, sum(sub_requests)::bigint as sub_requests,
       sum(input_new)::bigint as input_new, sum(cache_write)::bigint as cache_write, sum(cache_read)::bigint as cache_read,
       sum(output)::bigint as output, round(sum(weight))::bigint as weight
  from m
 group by 1, 2, 3, 4;

-- 記録のある全期間×成果物1件
create or replace view public.ai_token_unit_total
with (security_invoker = true) as
with m as (
  select contract, unit_kind, unit_id, model,
         max(unit_label) as unit_label, max(bot) as bot, max(lane) as lane, max(provider) as provider,
         min(day) as first_day, max(day) as last_day,
         sum(requests) as requests, sum(sub_requests) as sub_requests,
         sum(input_new) as input_new, sum(cache_write) as cache_write, sum(cache_read) as cache_read, sum(output) as output,
         sum(case when provider = 'codex' then input_new + cache_write + 0.1 * cache_read + 8 * output
                  else input_new + 1.25 * cache_write + 0.1 * cache_read + 5 * output end) as weight
    from public.ai_token_usage_daily
   group by 1, 2, 3, 4
)
select contract, unit_kind, unit_id, max(unit_label) as unit_label, max(bot) as bot, max(lane) as lane, max(provider) as provider,
       min(first_day) as first_day, max(last_day) as last_day,
       (array_agg(model order by weight desc))[1] as top_model, count(*)::integer as models,
       sum(requests)::bigint as requests, sum(sub_requests)::bigint as sub_requests,
       sum(input_new)::bigint as input_new, sum(cache_write)::bigint as cache_write, sum(cache_read)::bigint as cache_read,
       sum(output)::bigint as output, round(sum(weight))::bigint as weight
  from m
 group by 1, 2, 3;

revoke all on table public.ai_token_weekly, public.ai_token_unit_weekly, public.ai_token_unit_total from public, anon, authenticated;
grant select on table public.ai_token_weekly, public.ai_token_unit_weekly, public.ai_token_unit_total to service_role;
