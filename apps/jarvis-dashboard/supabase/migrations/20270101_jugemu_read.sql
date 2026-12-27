-- ジュゲム（ChatGPT）が「読むだけ」で使う口（アイテム648・2026-12-27 大佐の了承: 案 A の12項目）
-- jarvis-dashboard PJ。使い方・許した列: docs/AIエージェントチーム/82_ジュゲムの読み口_20261227.md
-- 戻す時: supabase/rollback/20270101_jugemu_read_drop.sql
--
-- 足すだけ（既存の表・関数・権限・質問台帳は変えない）。何度当てても同じ結果になる。
--   jugemu_private.v_*      許した列だけのビュー。ここに無い表・列は読めない
--   jugemu_private.catalog  読めるビューの一覧。増やす時は、ビュー・catalog の行・grant select の3つを足す
--   jugemu_private.tokens   鍵の sha256 だけ（平文はどこにも書かない）
--   jugemu_reader           ログインできない役割。上のビューの select だけ
--   public.jugemu_read      ただ1つの入口。持ち主が jugemu_reader なので、中に穴があってもビューの外は読めず、書けない
-- anon に渡すのは jugemu_read の EXECUTE だけ。鍵（ヘッダ x-jugemu-token）が無い・違うと not_authorized。
--
-- 自由文・jsonb の列は入れない（題名・メモに名前や物件名が混ざる）。
-- 決まった値の制約が無い列は、形の合う値だけを出し、ほかは 'other' にする。

begin;

do $$
begin
  if not exists (select 1 from pg_catalog.pg_roles where rolname = 'jugemu_reader') then
    create role jugemu_reader nologin noinherit;
  end if;
end;
$$;
alter role jugemu_reader nologin noinherit nocreatedb nocreaterole;
-- 関数の持ち主を移すためだけの一時の権限。最後に外す
grant jugemu_reader to current_user with inherit true, set true;

create schema if not exists jugemu_private;
revoke all on schema jugemu_private from public, anon, authenticated, service_role;
grant usage on schema jugemu_private to jugemu_reader;

create table if not exists jugemu_private.tokens (
  id uuid primary key default gen_random_uuid(),
  label text not null check (char_length(label) between 1 and 60),
  -- 空の鍵の sha256 は登録できない
  token_sha256 text not null unique check (token_sha256 ~ '^[0-9a-f]{64}$'
    and token_sha256 <> 'e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855'),
  created_at timestamptz not null default now(),
  revoked_at timestamptz
);
alter table jugemu_private.tokens enable row level security;
revoke all on jugemu_private.tokens from public, anon, authenticated, service_role, jugemu_reader;

-- 鍵の照合だけ。jugemu_reader にも鍵の表は見せない
create or replace function jugemu_private.token_ok(p_token text)
returns boolean
language sql stable security definer set search_path = ''
as $$
  select length(coalesce(p_token, '')) >= 64 and exists (
    select 1 from jugemu_private.tokens k
     where k.revoked_at is null and k.token_sha256 = encode(sha256(convert_to(p_token, 'UTF8')), 'hex'));
$$;
revoke all on function jugemu_private.token_ok(text) from public, anon, authenticated, service_role;
grant execute on function jugemu_private.token_ok(text) to jugemu_reader;

-- ---------------------------------------------------------------- 許したビュー
create or replace view jugemu_private.v_schedule_heartbeats as
  select day, case when job_id ~ '^[a-z]+:[A-Za-z0-9._-]+$' then job_id else 'other' end as job_id,
         source, kind, case when room is null or room ~ '^[0-9]{3}$' then room else 'other' end as room,
         interval_min, runs, woke, fails, seen, last_run_at, last_result, next_due_at, state, streak_days
    from public.schedule_heartbeats;

-- role_name は値の制約が無いので出さない（agent_no で分かる）
create or replace view jugemu_private.v_red_signals as
  select case when id ~ '^[0-9a-f]{12}$' then id else 'other' end as id,
         case when agent_no is null or agent_no ~ '^[0-9]{3}$' then agent_no else 'other' end as agent_no,
         case when room is null or room ~ '^[0-9]{3}$' then room else 'other' end as room,
         first_red_on, last_red_on, run_days, red_days, red_posts,
         is_open, closed_on, over_line, runs_total, updated_at
    from public.red_signals;

create or replace view jugemu_private.v_red_signal_stage as
  select case when signal_id ~ '^[0-9a-f]{12}$' then signal_id else 'other' end as signal_id,
         stage, next_look_on, updated_at from public.red_signal_stage;

create or replace view jugemu_private.v_integrity_checks as
  select check_date, case when check_group ~ '^[a-z][A-Za-z0-9_:*.-]{0,79}$' then check_group else 'other' end as check_group,
         case when check_name ~ '^[a-z][A-Za-z0-9_:*.-]{0,79}$' then check_name else 'other' end as check_name,
         status, auto_fixed, fixed_at
    from public.integrity_checks;

create or replace view jugemu_private.v_kpi_weekly_counts as
  select topic, week_start, metric, route, is_test, state, numerator, denominator, value, reason, counted_at
    from public.kpi_weekly_counts;

-- 作業名（unit_id・unit_label）は出さず合計だけ
create or replace view jugemu_private.v_ai_token_usage as
  select day, provider, case when model is null or model ~* '^(claude|gpt|codex|grok|gemini|cursor|muse|composer)[a-z0-9 ._-]{0,40}$' then model else 'other' end as model,
         lane, case when bot = '' or bot ~ '^[0-9]{3}$' then bot else 'other' end as bot, measure,
         sum(requests) as requests, sum(sub_requests) as sub_requests, sum(input_new) as input_new,
         sum(cache_write) as cache_write, sum(cache_read) as cache_read, sum(output) as output, sum(reasoning) as reasoning
    from public.ai_token_usage_daily
   group by 1, 2, 3, 4, 5, 6;

-- task は決まった値の制約が無い自由文なので出さない。reason・payload も出さない
create or replace view jugemu_private.v_agent_handoffs as
  select happened_at, kind,
         case when from_agent in ('大佐', 'Orca', '番頭', 'ホーク', 'ジュゲム', 'アルテイシア', 'ミス・レモン') then from_agent else 'other' end as from_agent,
         case when to_agent is null or to_agent in ('大佐', 'Orca', '番頭', 'ホーク', 'ジュゲム', 'アルテイシア', 'ミス・レモン') then to_agent else 'other' end as to_agent,
         case when model is null or model ~* '^(claude|gpt|codex|grok|gemini|cursor|muse|composer)[a-z0-9 ._-]{0,40}$' then model else 'other' end as model,
         case when result is null or result in ('done', 'partial', 'failed', 'skipped', 'absent', 'present') then result else 'other' end as result,
         until_at, is_test
    from public.agent_handoffs;

create or replace view jugemu_private.v_property_research_runs as
  select run_date, agent, planned_owner, holder, is_proxy, trigger, mode, targets, passed, held, imported, inserted,
         updated, import_failed, b_lane, result, ingest_state, is_test, started_at, finished_at
    from public.property_research_runs;

create or replace view jugemu_private.v_property_research_117_runs as
  select run_date, planned_owner, holder, executor, is_proxy, trigger, mode, targets, passed, held, imported, inserted,
         updated, import_failed, b_lane, result, is_test, started_at, finished_at
    from public.property_research_117_runs;

create or replace view jugemu_private.v_deal_stall_113_runs as
  select day, ran_at, trigger, status, targets, not_target, stalled, high, mid, low, due, viewing_overdue, no_date
    from public.deal_stall_113_runs;

-- 件数だけ。件名・相手・本文は出さない
create or replace view jugemu_private.v_owner_decision_counts as
  select (decided_at at time zone 'Asia/Tokyo')::date as day,
         case when surface ~ '^[a-z][a-z0-9_]{0,39}$' then surface else 'other' end as surface,
         case when action ~ '^[a-z][a-z0-9_]{0,39}$' then action else 'other' end as action,
         count(*) as decisions
    from public.owner_decisions
   group by 1, 2, 3;

create or replace view jugemu_private.v_watch_status_ops as
  select case when id ~ '^[a-z][a-z0-9_]{0,59}$' then id else 'other' end as id,
         case when level in ('ok', 'info', 'attention', 'warn') then level else 'other' end as level, status, checked_at, updated_at
    from public.watch_status where category = 'ops';

create or replace view jugemu_private.v_mac_watch_status as
  select case when check_id ~ '^[a-z][A-Za-z0-9_:*.-]{0,79}$' then check_id else 'other' end as check_id,
         notified_state, state_changed_at, updated_at from public.mac_watch_status;

-- day_expr: 期間で絞る日付（日本時間）。null は今の状態の表で、期間では絞らない
create or replace view jugemu_private.catalog as
  select * from (values
    ('schedule_heartbeats', 'day', '定時の動き（1日1仕事1行）'),
    ('red_signals', null, '続く赤の今の状態'),
    ('red_signal_stage', null, '続く赤の段階と次に見る日'),
    ('integrity_checks', 'check_date', '記録の健康の点検'),
    ('kpi_weekly_counts', 'week_start', '週の KPI の数。unmeasured は未計測で0ではない'),
    ('ai_token_usage', 'day', 'AI の使用量（日・モデル・ボットごとの合計）'),
    ('agent_handoffs', '(happened_at at time zone ''Asia/Tokyo'')::date', '4者の交代と在不在'),
    ('property_research_runs', 'run_date', '物件調査の回（3者共通）の件数と結果'),
    ('property_research_117_runs', 'run_date', '物件調査の代行（117）の回の件数と結果'),
    ('deal_stall_113_runs', 'day', '止まった案件の見張り（113）の件数'),
    ('owner_decision_counts', 'day', '松野さんの判断の件数（場所と種類ごと）'),
    ('watch_status_ops', null, '運用の見張りの今の状態'),
    ('mac_watch_status', null, 'Mac の見張りの今の状態')
  ) c(name, day_expr, description);

revoke all on all tables in schema jugemu_private from public, anon, authenticated, service_role;
grant select on jugemu_private.catalog,
  jugemu_private.v_schedule_heartbeats, jugemu_private.v_red_signals, jugemu_private.v_red_signal_stage,
  jugemu_private.v_integrity_checks, jugemu_private.v_kpi_weekly_counts, jugemu_private.v_ai_token_usage,
  jugemu_private.v_agent_handoffs, jugemu_private.v_property_research_runs, jugemu_private.v_property_research_117_runs,
  jugemu_private.v_deal_stall_113_runs, jugemu_private.v_owner_decision_counts, jugemu_private.v_watch_status_ops,
  jugemu_private.v_mac_watch_status
  to jugemu_reader;

-- ---------------------------------------------------------------- 入口
-- p_view が null なら一覧。SQL・列名・条件は受けない。STABLE なので中で書けない
create or replace function public.jugemu_read(
  p_view text default null, p_from date default null, p_to date default null,
  p_limit integer default 100, p_offset integer default 0)
returns jsonb
language plpgsql stable security definer set search_path = ''
as $$
declare
  c record;
  d_to date;
  d_from date;
  got jsonb;
  head constant jsonb := jsonb_build_object('project', 'jarvis', 'as_of', now());
begin
  if not jugemu_private.token_ok(nullif(current_setting('request.headers', true), '')::json ->> 'x-jugemu-token') then
    return jsonb_build_object('ok', false, 'kind', 'not_authorized');
  end if;
  if p_view is null then
    return head || jsonb_build_object('ok', true, 'views', (
      select jsonb_agg(jsonb_build_object('view', k.name, 'description', k.description, 'by_period', k.day_expr is not null,
               'columns', (select jsonb_agg(a.attname order by a.attnum) from pg_catalog.pg_attribute a
                            where a.attrelid = pg_catalog.to_regclass('jugemu_private.v_' || k.name) and a.attnum > 0 and not a.attisdropped))
             order by k.name) from jugemu_private.catalog k));
  end if;
  select * into c from jugemu_private.catalog k where k.name = p_view;
  if not found then return head || jsonb_build_object('ok', false, 'kind', 'view_not_allowed'); end if;
  if p_limit is null or p_limit not between 1 and 200 or p_offset is null or p_offset not between 0 and 100000 then
    return head || jsonb_build_object('ok', false, 'kind', 'invalid_range');
  end if;
  if c.day_expr is null then
    if p_from is not null or p_to is not null then return head || jsonb_build_object('ok', false, 'kind', 'period_not_supported'); end if;
  else
    d_to := coalesce(p_to, (now() at time zone 'Asia/Tokyo')::date);
    d_from := coalesce(p_from, d_to - 30);
    if not isfinite(d_to) or not isfinite(d_from) or d_from > d_to or d_to - d_from > 91 then
      return head || jsonb_build_object('ok', false, 'kind', 'invalid_period');
    end if;
  end if;
  -- 名前と日付の式は catalog の値だけ。引数の文字は SQL に混ぜない。1行多く読んで続きの有無を見る
  execute format(
    'select coalesce(jsonb_agg(r order by n), ''[]''::jsonb) from (
       select to_jsonb(v) r, row_number() over (order by %1$s desc, to_jsonb(v)::text) n
         from jugemu_private.%2$I v where %3$s
        order by n limit $3 offset $4) q',
    coalesce(c.day_expr, 'null::date'), 'v_' || c.name,
    case when c.day_expr is null then 'true' else c.day_expr || ' between $1 and $2' end)
    into got using d_from, d_to, p_limit + 1, p_offset;
  return head || jsonb_build_object('ok', true, 'view', c.name, 'from', d_from, 'to', d_to,
    'rows', case when jsonb_array_length(got) > p_limit then got - p_limit else got end,
    'next_offset', case when jsonb_array_length(got) > p_limit then p_offset + p_limit end);
end;
$$;
comment on function public.jugemu_read(text, date, date, integer, integer) is
  'Read-only entry for Jugemu (ChatGPT). Only the views in jugemu_private.catalog. Caller is checked by the x-jugemu-token header.';

revoke all on function public.jugemu_read(text, date, date, integer, integer) from public, anon, authenticated, service_role;
grant execute on function public.jugemu_read(text, date, date, integer, integer) to anon;

-- 持ち主を jugemu_reader へ。create は移す間だけ渡す
grant create on schema public to jugemu_reader;
alter function public.jugemu_read(text, date, date, integer, integer) owner to jugemu_reader;
revoke create on schema public from jugemu_reader;
revoke jugemu_reader from current_user;

commit;
