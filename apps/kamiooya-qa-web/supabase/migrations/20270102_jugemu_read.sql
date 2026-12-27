-- ジュゲム（ChatGPT）が「読むだけ」で使う口（アイテム648・AI ナビ側。2026-12-27 松野さん「足す（消す手順つき）」）
-- kamiooya-qa-tokyo PJ。使い方・許した列・消す手順: docs/AIエージェントチーム/82_ジュゲムの読み口_20261227.md
-- 運営へ引き渡す前に supabase/rollback/20270102_jugemu_read_drop.sql でまとめて消す
--
-- 足すだけ（既存の表・関数・権限は変えない）。何度当てても同じ結果になる。
-- 作りは Jarvis 側（apps/jarvis-dashboard/supabase/migrations/20270101_jugemu_read.sql）と同じ。違うのはビュー・catalog・返事の project だけ
-- （違いが増えていないかは apps/jarvis-dashboard/tests/jugemuReadKamiooya.test.mjs で見る）。
--
-- 会の資料は件数だけ。題名・本文・講師名・会員の情報・質問の文は出さない。
-- 文が出るのは、会員に公開中の改善履歴（qa_change_log の visible かつ members）の題名と本文だけ。
-- 決まった値の制約が無い列は、知っている値だけを出し、ほかは 'other' にする。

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
-- 会員の画面に出ている物だけ。運営だけの履歴・非公開の行・trigger（きっかけのメモ）は出さない
create or replace view jugemu_private.v_change_log as
  select released_on, title, body from public.qa_change_log where visible and audience = 'members';

-- owner_ids・reviewer_ids・note は出さない（feature と stage は表に値の制約がある）
create or replace view jugemu_private.v_feature_flags as
  select feature, stage, updated_at from public.qa_feature_flags;

-- 質問の文・利用者・エラーの文は出さない
create or replace view jugemu_private.v_search_counts as
  select (created_at at time zone 'Asia/Tokyo')::date as day, search_mode,
         case when result_status in ('ok', 'partial', 'error', 'disabled') then result_status else 'other' end as result_status,
         count(*) as events, sum(gemini_calls) as gemini_calls,
         sum(gemini_prompt_tokens) as prompt_tokens, sum(gemini_output_tokens) as output_tokens
    from public.app_qa_search_events
   group by 1, 2, 3;

-- 質問・回答・コメント・利用者は出さない
create or replace view jugemu_private.v_feedback_counts as
  select (created_at at time zone 'Asia/Tokyo')::date as day, rating,
         case when answer_mode is null or answer_mode in ('semantic', 'deep', 'normal', 'fast') then answer_mode else 'other' end as answer_mode,
         count(*) as answers
    from public.qa_answer_feedback
   group by 1, 2, 3;

-- 会の資料の件数だけ（月は日本時間。日付の無い物は month が null）
create or replace view jugemu_private.v_source_counts as
  select 'knowledge_sources' as source, source_kind as kind,
         date_trunc('month', published_at at time zone 'Asia/Tokyo')::date as month, count(*) as items
    from public.knowledge_sources group by 2, 3
  union all
  select 'knowledge_chunks', s.source_kind, date_trunc('month', s.published_at at time zone 'Asia/Tokyo')::date, count(*)
    from public.knowledge_chunks c join public.knowledge_sources s on s.id = c.source_id group by 2, 3
  union all
  select 'comments', case when source_kind is null or source_kind in ('コミュニティ情報', 'lesson_desc') then source_kind else 'other' end,
         date_trunc('month', posted_at at time zone 'Asia/Tokyo')::date, count(*)
    from public.comments group by 2, 3
  union all
  select 'line_openchat_logs', case when stream_type in ('main', 'thread', 'thread_reply') then stream_type else 'other' end,
         date_trunc('month', posted_at at time zone 'Asia/Tokyo')::date, count(*)
    from public.line_openchat_logs group by 2, 3;

create or replace view jugemu_private.v_heartbeat as
  select case when source = 'jarvis' then source else 'other' end as source, touched_at from public.jarvis_heartbeat;

-- day_expr: 期間で絞る日付（日本時間）。null は期間では絞らない
create or replace view jugemu_private.catalog as
  select * from (values
    ('change_log', 'released_on', '会員に公開中の改善履歴'),
    ('feature_flags', null, '機能ごとの公開の段階'),
    ('search_counts', 'day', '検索と回答の件数・Gemini の使用量（日ごと）'),
    ('feedback_counts', 'day', '回答の評価の件数（日ごと）'),
    ('source_counts', null, '会の資料の件数（種類と月ごと）。中身は出さない'),
    ('heartbeat', null, 'DB の休止を防ぐ合図の最後の時刻')
  ) c(name, day_expr, description);

revoke all on all tables in schema jugemu_private from public, anon, authenticated, service_role;
grant select on jugemu_private.catalog,
  jugemu_private.v_change_log, jugemu_private.v_feature_flags, jugemu_private.v_search_counts,
  jugemu_private.v_feedback_counts, jugemu_private.v_source_counts, jugemu_private.v_heartbeat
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
  head constant jsonb := jsonb_build_object('project', 'kamiooya', 'as_of', now());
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
