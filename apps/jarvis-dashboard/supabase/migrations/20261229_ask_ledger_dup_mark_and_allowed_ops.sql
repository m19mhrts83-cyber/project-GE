-- 質問台帳: 「重複」の印（dup_mark）と、鍵ごとに使える操作の一覧（アイテム650・2026-12-26 松野さん了承）
-- 先に 20261227_ask_ledger.sql・20261227_ask_ledger_direct.sql・20261228_ask_ledger_direct_read_only.sql を当てる。
-- これを当てた後は、20261228_ask_ledger_direct_read_only.sql は先頭で止まる（操作の一覧の検査が消えるのを防ぐ）。
-- 20261230_ask_ledger_lookup_log.sql を当てた後は、このファイルも先頭で止まる。直す時は新しい migration で直す。それまでは何度当てても同じ結果になる。
--
-- 1. 重複の印 public.ask_ledger_dup_marks … 松野さんが「重複」と言った時に、聞いた AI が1行書く。言葉・質問の文は入れない
--      質問ID あり … 自分が送って届いた質問だけ。1つの質問に1行
--      質問ID なし … 「台帳にない重複」。request_id が必須で、同じ番号は何度書いても1行
--      place       … direct_chat 直接の会話／slack_dm 判断を聞く DM。公開チャンネルの 🔁 は集計が読むので、ここへは書かない（二重に数えない）
-- 2. 鍵ごとの操作の一覧 direct_tokens.allowed_ops … 空＝絞らない（番頭・ジュゲム）。入っていれば、その操作だけ
--      read_only=true の鍵は今までどおり lookup／keys／open だけ（一覧に何が書いてあっても、こちらが先に効く）
--      miss_lemon は read_only=true か、返却（release）を含まない一覧つきでなければ登録できない
-- 権限は変えない（anon に ask_direct の EXECUTE だけ）。鍵の行もここでは変えない（切り替えの手順は docs の 80_）。

do $$
begin
  if to_regclass('public.ask_ledger_lookups') is not null then
    raise exception '20261230_ask_ledger_lookup_log.sql is already applied. Re-running this file would remove the lookup log from direct_call. Nothing was changed.';
  end if;
end;
$$;

begin;

-- ---------------------------------------------------------------- 1. 重複の印
create table if not exists public.ask_ledger_dup_marks (
  id bigserial primary key,
  ask_id bigint references public.ask_ledger (id) on delete cascade,   -- 空＝台帳にない重複。行が消えるのは試しの片付けだけ
  agent text not null check (ask_private.agent_ok(agent)),             -- 聞いた AI（直接の口では鍵で決まる）
  place text not null check (place in ('direct_chat', 'slack_dm')),
  said_at timestamptz not null default now(),                          -- 松野さんが「重複」と言った時刻（週はこれで決める）
  request_id text check (char_length(request_id) between 1 and 100),
  is_test boolean not null default false,
  created_at timestamptz not null default now(),
  check (ask_id is not null or request_id is not null)
);
create unique index if not exists ask_ledger_dup_marks_ask on public.ask_ledger_dup_marks (ask_id) where ask_id is not null;
create unique index if not exists ask_ledger_dup_marks_request on public.ask_ledger_dup_marks (is_test, agent, request_id) where ask_id is null;

alter table public.ask_ledger_dup_marks enable row level security;
revoke all on table public.ask_ledger_dup_marks from public, anon, authenticated, service_role;
grant select on table public.ask_ledger_dup_marks to service_role;
revoke all on sequence public.ask_ledger_dup_marks_id_seq from public, anon, authenticated, service_role;

create or replace function public.ask_dup_mark(
  p_agent text, p_ask_id bigint default null, p_place text default 'direct_chat', p_said_at timestamptz default null,
  p_request_id text default null, p_is_test boolean default true
) returns jsonb
language plpgsql security definer set search_path = ''
as $$
declare
  t boolean := coalesce(p_is_test, true);
  m public.ask_ledger_dup_marks;
  fresh boolean;
begin
  if not ask_private.agent_ok(p_agent) then return jsonb_build_object('ok', false, 'kind', 'invalid_agent'); end if;
  -- 古い話・先の時刻は、数え終えた週を動かすので受けない
  if p_said_at > now() + interval '5 minutes' or p_said_at < now() - interval '14 days' then
    return jsonb_build_object('ok', false, 'kind', 'said_at_out_of_range');
  end if;
  if p_ask_id is null then
    if nullif(btrim(p_request_id), '') is null then return jsonb_build_object('ok', false, 'kind', 'request_id_required'); end if;
  else
    if not exists (select 1 from public.ask_ledger l where l.id = p_ask_id and l.is_test = t) then
      return jsonb_build_object('ok', false, 'kind', 'not_found');
    end if;
    if not exists (select 1 from public.ask_ledger_sends s where s.ask_id = p_ask_id and s.agent = p_agent and s.status = 'sent') then
      return jsonb_build_object('ok', false, 'kind', 'not_sender');
    end if;
  end if;
  insert into public.ask_ledger_dup_marks (ask_id, agent, place, said_at, request_id, is_test)
  values (p_ask_id, p_agent, p_place, coalesce(p_said_at, now()), p_request_id, t)
  on conflict do nothing returning * into m;
  fresh := m.id is not null;
  if not fresh then
    select * into m from public.ask_ledger_dup_marks d
     where case when p_ask_id is null then d.ask_id is null and d.is_test = t and d.agent = p_agent and d.request_id = p_request_id
                else d.ask_id = p_ask_id end;
  end if;
  return jsonb_build_object('ok', true, 'kind', case when fresh then 'dup_marked' else 'already_marked' end,
    'mark_id', m.id, 'ask_id', m.ask_id, 'in_ledger', m.ask_id is not null);
exception when check_violation or not_null_violation then return jsonb_build_object('ok', false, 'kind', 'invalid_value');
end;
$$;
revoke all on function public.ask_dup_mark(text, bigint, text, timestamptz, text, boolean) from public, anon, authenticated;
grant execute on function public.ask_dup_mark(text, bigint, text, timestamptz, text, boolean) to service_role;

-- 試しの片付けに、試しの印を足す（ほかは 20261227_ask_ledger.sql と同じ）
create or replace function public.ask_purge_test()
returns jsonb
language plpgsql security definer set search_path = ''
as $$
declare
  n integer;
begin
  delete from public.ask_ledger_dup_marks where is_test;
  delete from public.ask_ledger_sends s using public.ask_ledger l where l.id = s.ask_id and l.is_test;
  delete from public.ask_ledger where is_test;
  get diagnostics n = row_count;
  delete from public.ask_ledger_keys where is_test;
  return jsonb_build_object('ok', true, 'kind', 'purged', 'asks', n);
end;
$$;
revoke all on function public.ask_purge_test() from public, anon, authenticated;
grant execute on function public.ask_purge_test() to service_role;

-- ---------------------------------------------------------------- 2. 鍵ごとの操作の一覧
alter table ask_private.direct_tokens add column if not exists allowed_ops text[];

alter table ask_private.direct_tokens drop constraint if exists direct_tokens_allowed_ops_known;
alter table ask_private.direct_tokens add constraint direct_tokens_allowed_ops_known
  check (allowed_ops is null or (cardinality(allowed_ops) > 0 and array_position(allowed_ops, null) is null
    and allowed_ops <@ array['lookup', 'keys', 'open', 'take', 'release', 'send_begin', 'send_result', 'answer', 'dup_mark']));

alter table ask_private.direct_tokens drop constraint if exists direct_tokens_miss_lemon_read_only;
alter table ask_private.direct_tokens drop constraint if exists direct_tokens_miss_lemon_limited;
alter table ask_private.direct_tokens add constraint direct_tokens_miss_lemon_limited
  check (agent <> 'miss_lemon' or read_only or (allowed_ops is not null
    and allowed_ops <@ array['lookup', 'keys', 'open', 'take', 'send_begin', 'send_result', 'answer', 'dup_mark']));

-- 中身（20261227_ask_ledger_direct.sql に dup_mark を足した物）
create or replace function ask_private.direct_call(me text, t boolean, p_op text, p jsonb)
returns jsonb
language plpgsql security definer set search_path = ''
as $$
declare
  allowed text[];
  bad text;
  lim constant interval := interval '90 days';
  til timestamptz;
begin
  allowed := case p_op
    when 'lookup' then array['theme', 'target', 'qtype']
    when 'keys' then array[]::text[]
    when 'open' then array[]::text[]
    when 'take' then array['theme', 'target', 'qtype', 'summary', 'answer_due_at', 'ttl_minutes', 'request_id']
    when 'release' then array['ask_id']
    when 'send_begin' then array['ask_id', 'kind', 'dest']
    when 'send_result' then array['send_id', 'result', 'place_ref', 'note']
    when 'dup_mark' then array['ask_id', 'place', 'said_at', 'request_id']
    when 'answer' then array['ask_id', 'outcome', 'summary', 'condition', 'answered_at', 'ref', 'owner_decision_id', 'valid_until', 'hold_until']
  end;
  if allowed is null then return jsonb_build_object('ok', false, 'kind', 'op_not_allowed'); end if;
  -- 決まった項目だけ（agent・is_test・cleared_by などを書いても無視せず拒否する）
  select string_agg(k, ',' order by k) into bad from jsonb_object_keys(p) k where k <> all (allowed);
  if bad is not null then return jsonb_build_object('ok', false, 'kind', 'field_not_allowed', 'fields', bad); end if;

  case p_op
    when 'lookup' then
      return public.ask_lookup(p ->> 'theme', p ->> 'target', p ->> 'qtype', t);
    when 'keys' then
      return jsonb_build_object('ok', true, 'items', coalesce((
        select jsonb_agg(jsonb_build_object('kind', k.kind, 'code', k.code, 'label', k.label) order by k.kind, k.code)
          from public.ask_ledger_keys k where k.active and (t or not k.is_test)), '[]'::jsonb));
    when 'open' then
      return jsonb_build_object('ok', true, 'me', me, 'items', coalesce((
        select jsonb_agg(jsonb_build_object('ask_id', l.id, 'theme', l.theme, 'target', l.target, 'qtype', l.qtype, 'status', l.status,
                 'holder', l.holder, 'question_summary', l.question_summary, 'asked_at', l.asked_at, 'answer_due_at', l.answer_due_at,
                 'last_followup_at', l.last_followup_at, 'next_followup_at', l.next_followup_at, 'hold_until', l.hold_until) order by l.id)
          from public.ask_ledger l
         where l.is_test = t and l.status in ('claimed', 'sending', 'asked', 'waiting', 'on_hold')), '[]'::jsonb));
    when 'take' then
      return public.ask_take(p ->> 'theme', p ->> 'target', p ->> 'qtype', me, p ->> 'summary', (p ->> 'answer_due_at')::timestamptz,
        coalesce((p ->> 'ttl_minutes')::integer, 60), p ->> 'request_id', null, null, 'direct', t);
    when 'answer' then
      -- 答えを書けるのは、もう聞いた行だけ（まだ聞いていない行・保留の行は大佐側から）。期限は必須で90日まで
      select l.status into bad from public.ask_ledger l where l.id = (p ->> 'ask_id')::bigint and l.is_test = t;
      if bad is null then return jsonb_build_object('ok', false, 'kind', 'not_found'); end if;
      if bad not in ('asked', 'waiting') then return jsonb_build_object('ok', false, 'kind', 'answer_not_allowed_' || bad); end if;
      til := (case when p ->> 'outcome' = 'on_hold' then p ->> 'hold_until' else p ->> 'valid_until' end)::timestamptz;
      if til is null or til <= now() or til > now() + lim then
        return jsonb_build_object('ok', false, 'kind', 'until_required_within_90_days');
      end if;
      return public.ask_answer((p ->> 'ask_id')::bigint, me, p ->> 'outcome', p ->> 'summary', p ->> 'condition',
        (p ->> 'answered_at')::timestamptz, p ->> 'ref', (p ->> 'owner_decision_id')::bigint,
        (p ->> 'valid_until')::timestamptz, (p ->> 'hold_until')::timestamptz);
    when 'dup_mark' then
      return public.ask_dup_mark(me, (p ->> 'ask_id')::bigint, coalesce(p ->> 'place', 'direct_chat'), (p ->> 'said_at')::timestamptz, p ->> 'request_id', t);
    when 'send_result' then
      if not exists (select 1 from public.ask_ledger l join public.ask_ledger_sends s on s.ask_id = l.id
                      where s.id = (p ->> 'send_id')::bigint and l.is_test = t) then
        return jsonb_build_object('ok', false, 'kind', 'not_found');
      end if;
      return public.ask_send_result((p ->> 'send_id')::bigint, me, p ->> 'result', p ->> 'place_ref', p ->> 'note');
    else
      if not exists (select 1 from public.ask_ledger l where l.id = (p ->> 'ask_id')::bigint and l.is_test = t) then
        return jsonb_build_object('ok', false, 'kind', 'not_found');
      end if;
      if p_op = 'release' then return public.ask_release((p ->> 'ask_id')::bigint, me); end if;
      return public.ask_send_begin((p ->> 'ask_id')::bigint, me, p ->> 'kind', p ->> 'dest');
  end case;
exception when data_exception then return jsonb_build_object('ok', false, 'kind', 'invalid_value');
end;
$$;

revoke all on function ask_private.direct_call(text, boolean, text, jsonb) from public, anon, authenticated;

-- 入口（20261228_ask_ledger_direct_read_only.sql に操作の一覧の検査を足した物）
create or replace function public.ask_direct(p_op text, p jsonb default '{}'::jsonb)
returns jsonb
language plpgsql security definer set search_path = ''
as $$
declare
  tok text := coalesce(nullif(current_setting('request.headers', true), '')::json ->> 'x-ask-token', '');
  me text;
  t boolean;
  ro boolean;
  ops text[];
begin
  -- 空・短い鍵は照合しない
  if length(tok) < 64 then return jsonb_build_object('ok', false, 'kind', 'not_authorized'); end if;
  -- ヘッダ x-ask-token の sha256 が有効な登録と一致した鍵の持ち主
  select k.agent, k.test_only, k.read_only, k.allowed_ops into me, t, ro, ops
    from ask_private.direct_tokens k
   where k.revoked_at is null and k.token_sha256 = encode(sha256(convert_to(tok, 'UTF8')), 'hex');
  if me is null then return jsonb_build_object('ok', false, 'kind', 'not_authorized'); end if;
  if p is null or jsonb_typeof(p) <> 'object' then return jsonb_build_object('ok', false, 'kind', 'invalid_params', 'is_test', t); end if;
  -- 呼び手の思う試し/本番（expect_test）が鍵と違えば、読み書きの前に止める
  if p ? 'expect_test' and p -> 'expect_test' <> to_jsonb(t) then
    return jsonb_build_object('ok', false, 'kind', 'mode_mismatch', 'is_test', t);
  end if;
  -- 読みだけの鍵は、照会・一覧・未完了を見る以外を中身へ渡す前に断る
  if ro and coalesce(p_op, '') not in ('lookup', 'keys', 'open') then
    return jsonb_build_object('ok', false, 'kind', 'op_not_allowed', 'is_test', t);
  end if;
  -- 操作を絞った鍵は、一覧に無い操作を断る（一覧が空の鍵＝番頭・ジュゲムは今までどおり）
  if ops is not null and coalesce(p_op, '') <> all (ops) then
    return jsonb_build_object('ok', false, 'kind', 'op_not_allowed', 'is_test', t);
  end if;
  -- どの返事にも、試しの行を見たのか本番の行を見たのかを付ける
  return ask_private.direct_call(me, t, p_op, p - 'expect_test') || jsonb_build_object('is_test', t);
end;
$$;

revoke all on function public.ask_direct(text, jsonb) from public, anon, authenticated;
grant execute on function public.ask_direct(text, jsonb) to anon, service_role;

comment on function public.ask_direct(text, jsonb) is
  'Only entry for banto/jugemu/miss_lemon to the ask ledger. Caller is decided by the x-ask-token header, never by the body. read_only tokens can only lookup/keys/open; tokens with allowed_ops can only call those ops.';
comment on table public.ask_ledger_dup_marks is
  'The owner said "duplicate". One row per question, or one per request_id when the question was never in the ledger. No text. Written only via ask_dup_mark.';

commit;
