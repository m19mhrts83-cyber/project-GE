-- 質問台帳: 照会の記録（アイテム650・2026-12-26 大佐採用）。「聞く前に台帳を引いたか」を、実行の種類ごとに週で照合する
-- 先に 20261227_ask_ledger.sql から 20261229_ask_ledger_dup_mark_and_allowed_ops.sql までを当てる。
-- これを当てた後は、20261229 は先頭で止まる（direct_call が古い形に戻り、記録が消えるのを防ぐ）。何度当てても同じ結果になる。
--
--   表 public.ask_ledger_lookups … 照会1回=1行。質問・答え・鍵（テーマ/対象/型）は入れない
--   関数 public.ask_lookup_logged … 判定は ask_lookup と同じ（ask_private.evaluate）。判定の後に1行残す
--   ask_lookup は stable のまま変えない（引くだけの口）。質問・送信・答えの表には書かない
--   読みだけの鍵（read_only）も照会はできるので、記録は残る。書けるのは自分の名前のこの1行だけで、書く操作は今までどおり断る
--   記録に失敗しても照会の答えは返す（logged=false）
-- 権限は増やさない（anon は ask_direct だけ）。画面・Slack へ出すのは週の件数だけ。

begin;

create table if not exists public.ask_ledger_lookups (
  id bigserial primary key,
  agent text check (agent is null or ask_private.agent_ok(agent)),   -- 直接の口では鍵で決まる。空＝大佐側の CLI で名前を付けなかった
  run_kind text not null default 'unknown' check (run_kind in ('morning_brief', 'patrol', 'scheduled', 'adhoc', 'unknown')),
  candidate_id text check (candidate_id ~ '^[A-Za-z0-9][A-Za-z0-9_.:-]{0,59}$'),   -- 呼び手が付ける短い ID。言葉は入れない
  action text not null check (action in ('ask_ok', 'wait', 'use_previous', 'unknown_key')),   -- unknown_key＝一覧に無い鍵で引けなかった
  after_send boolean not null default false,                          -- 急ぎで先に聞き、後から登録する時の照会
  is_test boolean not null default false,
  at timestamptz not null default now()
);
create index if not exists ask_ledger_lookups_at on public.ask_ledger_lookups (is_test, at);

alter table public.ask_ledger_lookups enable row level security;
revoke all on table public.ask_ledger_lookups from public, anon, authenticated, service_role;
grant select on table public.ask_ledger_lookups to service_role;
revoke all on sequence public.ask_ledger_lookups_id_seq from public, anon, authenticated, service_role;

create or replace function public.ask_lookup_logged(
  p_theme text, p_target text, p_qtype text, p_agent text default null, p_run_kind text default null, p_candidate_id text default null,
  p_after_send boolean default false, p_is_test boolean default true
) returns jsonb
language plpgsql volatile security definer set search_path = ''
as $$
declare
  t boolean := coalesce(p_is_test, true);
  r jsonb;
  done boolean := false;
begin
  -- 形の違う印は、言葉が混じるのを防ぐため受けない
  if (p_agent is not null and not ask_private.agent_ok(p_agent))
     or coalesce(p_run_kind, 'unknown') not in ('morning_brief', 'patrol', 'scheduled', 'adhoc', 'unknown')
     or (p_candidate_id is not null and p_candidate_id !~ '^[A-Za-z0-9][A-Za-z0-9_.:-]{0,59}$') then
    return jsonb_build_object('ok', false, 'kind', 'invalid_value');
  end if;
  r := ask_private.evaluate(p_theme, p_target, p_qtype, t);
  begin
    insert into public.ask_ledger_lookups (agent, run_kind, candidate_id, action, after_send, is_test)
    values (p_agent, coalesce(p_run_kind, 'unknown'), p_candidate_id, coalesce(r ->> 'action', r ->> 'kind'), coalesce(p_after_send, false), t);
    done := true;
  exception when others then done := false;
  end;
  return r || jsonb_build_object('logged', done);
end;
$$;
revoke all on function public.ask_lookup_logged(text, text, text, text, text, text, boolean, boolean) from public, anon, authenticated;
grant execute on function public.ask_lookup_logged(text, text, text, text, text, text, boolean, boolean) to service_role;

-- 試しの片付けに、試しの照会の記録を足す（ほかは 20261229 と同じ）
create or replace function public.ask_purge_test()
returns jsonb
language plpgsql security definer set search_path = ''
as $$
declare
  n integer;
begin
  delete from public.ask_ledger_lookups where is_test;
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

-- 直接の口の中身（20261229 の lookup を、記録を残す形にした物。ほかは同じ）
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
    when 'lookup' then array['theme', 'target', 'qtype', 'run_kind', 'candidate_id', 'after_send']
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
      return public.ask_lookup_logged(p ->> 'theme', p ->> 'target', p ->> 'qtype', me, p ->> 'run_kind', p ->> 'candidate_id',
        (p ->> 'after_send')::boolean, t);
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

comment on table public.ask_ledger_lookups is
  'One row per ledger lookup: caller, kind of run, short candidate id, result. No question text, no key, no answer. Written only via ask_lookup_logged.';

commit;
