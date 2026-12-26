-- 質問の予約・照会台帳（試し用・アイテム642・2026-12-26 松野さん了承「作る・窓は Jarvis の1枚」）
-- jarvis-dashboard PJ (idkdqneutpvkhxhpjtgc)
-- 使い方: docs/AIエージェントチーム/80_質問の予約照会台帳_20261226.md
-- 手本: 20261206_property_research_claims_runs.sql（1行だけ取れる）／20261207_kurashift_vendor_claims.sql（結果不明の間も押さえ続ける）
--
-- 足すだけ（既存の表・関数・権限は変えない）。何度当てても同じ結果になる。
--   ask_ledger_keys   … 決まった一覧（テーマ theme・対象 target・問いの型 qtype）
--   ask_ledger        … 質問1つ=1行（同じ鍵で未完了は1行だけ）
--   ask_ledger_sends  … 送信権の記録（送る前に記録 → 送る → 結果を記録）。初回1回・フォロー1回
-- 書くのは専用関数だけ（service_role。表そのものは select だけ）:
--   ask_lookup / ask_take / ask_release / ask_send_begin / ask_send_result / ask_answer / ask_handover / ask_key_add
--   試しの行だけ: ask_test_shift（時刻を戻す）/ ask_purge_test（片付け）
--
-- 私的な中身は入れない。要旨と参照だけ。
--
-- 状態（ask_ledger.status）:
--   claimed    担当確保（まだ送っていない。期限で空く唯一の状態）
--   sending    送信権確保（送信中・結果不明。時間切れで空けない）
--   asked      質問済み（翌日のフォローはこれから。空けない）
--   waiting    回答待ち（フォローも1回済み。自動の催促はもう出さず、大佐の確認予定に残す。空けない）
--   on_hold    保留（hold_until まで。過ぎたら新しく聞ける。届いたか不明の送信が残る間は空けない）
--   answered   回答済み／not_needed 不要（valid_until まで前の答えを使う。空なら無期限）
--   released   送らずに返した／expired 取っただけで期限切れ／hold_over 保留の期限が過ぎて次の行へ移った

create schema if not exists ask_private;
revoke all on schema ask_private from public, anon, authenticated;

-- ---------------------------------------------------------------- 名前の決まり
-- taisa=大佐, banto=番頭, hawk=ホーク, jugemu=ジュゲム, miss_lemon=ミス・レモン, captain_NNN=各室の隊長
create or replace function ask_private.agent_ok(p text)
returns boolean language sql immutable set search_path = ''
as $$ select coalesce(p ~ '^(taisa|banto|hawk|jugemu|miss_lemon|captain_[0-9]{3})$', false) $$;

-- ---------------------------------------------------------------- 一覧
create table if not exists public.ask_ledger_keys (
  kind text not null check (kind in ('theme', 'target', 'qtype')),
  code text not null check (code ~ '^[a-z0-9][a-z0-9_-]{0,59}$'),
  label text not null check (char_length(label) between 1 and 60),
  active boolean not null default true,
  added_by text not null check (ask_private.agent_ok(added_by)),
  is_test boolean not null default false,
  created_at timestamptz not null default now(),
  primary key (kind, code)
);

-- ---------------------------------------------------------------- 台帳
create table if not exists public.ask_ledger (
  id bigserial primary key,                                  -- 質問ID
  theme text not null,
  target text not null,
  qtype text not null,
  status text not null default 'claimed' check (status in
    ('claimed', 'sending', 'asked', 'waiting', 'on_hold', 'answered', 'not_needed', 'released', 'expired', 'hold_over')),
  holder text not null check (ask_private.agent_ok(holder)),
  claimed_at timestamptz not null default now(),
  expires_at timestamptz not null,                           -- claimed の間だけ効く
  request_id text check (char_length(request_id) between 1 and 200),  -- 受付の参照。同じ依頼を2回処理しても1行
  question_summary text check (char_length(question_summary) <= 200),
  answer_due_at timestamptz,                                 -- 回答期限
  asked_at timestamptz,
  asked_ref text check (char_length(asked_ref) <= 200),      -- 質問した場所の参照
  last_followup_at timestamptz,
  next_followup_at timestamptz,
  answer_summary text check (char_length(answer_summary) <= 200),
  answer_condition text check (char_length(answer_condition) <= 200),
  answered_at timestamptz,
  answer_ref text check (char_length(answer_ref) <= 200),
  answer_recorded_by text check (answer_recorded_by is null or ask_private.agent_ok(answer_recorded_by)),
  owner_decision_id bigint,                                  -- owner_decisions.id（既存の表に外部キーは足さず、書く時に在るか確かめる）
  valid_until timestamptz,                                   -- 答えの有効期限（空＝無期限）
  hold_until timestamptz,
  handed_from text,
  handed_at timestamptz,
  handed_by text,
  handed_reason text check (char_length(handed_reason) <= 200),
  cleared_by text check (cleared_by is null or cleared_by = 'taisa'),  -- 似た質問・前の答えがあっても別の質問と決めた者
  clear_note text check (char_length(clear_note) <= 200),
  prev_id bigint references public.ask_ledger (id),
  source text check (char_length(source) <= 60),
  is_test boolean not null default false,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  check (expires_at > claimed_at),
  check (status <> 'on_hold' or hold_until is not null),
  check (cleared_by is null or clear_note is not null),
  check (status not in ('answered', 'not_needed') or answered_at is not null)
);

-- 同じ鍵で未完了は1行だけ（同時に来ても片方は負ける・最後の砦）
create unique index if not exists ask_ledger_one_open on public.ask_ledger (is_test, theme, target, qtype)
  where status in ('claimed', 'sending', 'asked', 'waiting', 'on_hold');
create unique index if not exists ask_ledger_request on public.ask_ledger (is_test, request_id) where request_id is not null;
create index if not exists ask_ledger_key_idx on public.ask_ledger (is_test, theme, target, id desc);

-- ---------------------------------------------------------------- 送信権
create table if not exists public.ask_ledger_sends (
  id bigserial primary key,
  ask_id bigint not null references public.ask_ledger (id),
  kind text not null check (kind in ('first', 'followup')),
  agent text not null check (ask_private.agent_ok(agent)),
  dest text not null check (dest ~ '^[a-z][a-z0-9_]{0,39}$'),   -- 送り先の種類だけ（宛先 ID は書かない）
  status text not null default 'sending' check (status in ('sending', 'sent', 'not_sent', 'unknown')),
  place_ref text check (char_length(place_ref) <= 200),
  note text check (char_length(note) <= 200),
  started_at timestamptz not null default now(),
  finished_at timestamptz,
  resolved_by text check (resolved_by is null or ask_private.agent_ok(resolved_by))
);
-- 初回もフォローも、届いた・送信中・結果不明を合わせて1回だけ（「届いていない」と確かめた時だけ取り直せる）
create unique index if not exists ask_ledger_sends_once on public.ask_ledger_sends (ask_id, kind)
  where status in ('sending', 'sent', 'unknown');

-- ---------------------------------------------------------------- 権限（表は service_role の select だけ）
alter table public.ask_ledger_keys enable row level security;
alter table public.ask_ledger enable row level security;
alter table public.ask_ledger_sends enable row level security;
revoke all on table public.ask_ledger_keys, public.ask_ledger, public.ask_ledger_sends from public, anon, authenticated, service_role;
grant select on table public.ask_ledger_keys, public.ask_ledger, public.ask_ledger_sends to service_role;
revoke all on sequence public.ask_ledger_id_seq, public.ask_ledger_sends_id_seq from public, anon, authenticated, service_role;

-- ---------------------------------------------------------------- 行の見方（照会と担当確保が同じ物を使う）
-- 鍵を押さえているか。空くのは「取っただけで期限切れ」と「保留の期限切れ」だけ。
-- 保留でも、送信中・結果不明の送信が残る間は空けない（届いたかを確かめて ask_send_result に書いてから空く）
create or replace function ask_private.is_open(l public.ask_ledger)
returns boolean language sql stable set search_path = ''
as $$
  select case l.status
    when 'claimed' then l.expires_at > now()
    when 'on_hold' then l.hold_until > now()
      or exists (select 1 from public.ask_ledger_sends s where s.ask_id = l.id and s.status in ('sending', 'unknown'))
    else l.status in ('sending', 'asked', 'waiting') end
$$;

-- 使える答えか。有効期限の内で、その後に同じ鍵で「保留」と言われていない（聞き直した後に古い答えを復活させない）
create or replace function ask_private.answer_live(l public.ask_ledger)
returns boolean language sql stable set search_path = ''
as $$
  select l.status in ('answered', 'not_needed') and (l.valid_until is null or l.valid_until > now())
    and not exists (select 1 from public.ask_ledger h
                     where h.is_test = l.is_test and h.theme = l.theme and h.target = l.target and h.qtype = l.qtype
                       and h.id > l.id and h.status in ('on_hold', 'hold_over'))
$$;

-- ---------------------------------------------------------------- 判定（照会と担当確保が同じ物を使う）
-- action: ask_ok 聞いてよい（担当を取ってから）／wait 待つ／use_previous 前の答えを使う
create or replace function ask_private.evaluate(p_theme text, p_target text, p_qtype text, p_is_test boolean)
returns jsonb
language plpgsql stable security definer set search_path = ''
as $$
declare
  bad text;
  cur public.ask_ledger;
  ans public.ask_ledger;
  snd text;
  sim jsonb;
begin
  select string_agg(w.kind, ',' order by w.kind) into bad
    from (values ('theme', p_theme), ('target', p_target), ('qtype', p_qtype)) w(kind, code)
   where not exists (select 1 from public.ask_ledger_keys k
                      where k.kind = w.kind and k.code = w.code and k.active and (p_is_test or not k.is_test));
  if bad is not null then
    -- 一覧に無い物は聞かずに大佐へ（大佐が足す）
    return jsonb_build_object('ok', false, 'kind', 'unknown_key', 'fields', bad);
  end if;

  select * into cur from public.ask_ledger
   where is_test = p_is_test and theme = p_theme and target = p_target and qtype = p_qtype
     and status in ('claimed', 'sending', 'asked', 'waiting', 'on_hold');
  if found and ask_private.is_open(cur) then
    select s.status into snd from public.ask_ledger_sends s where s.ask_id = cur.id order by s.id desc limit 1;
    return jsonb_build_object('ok', true, 'action', 'wait', 'kind', cur.status, 'ask_id', cur.id, 'holder', cur.holder,
      'send_state', snd, 'expires_at', case when cur.status = 'claimed' then cur.expires_at end,
      'asked_at', cur.asked_at, 'last_followup_at', cur.last_followup_at, 'next_followup_at', cur.next_followup_at,
      'answer_due_at', cur.answer_due_at, 'hold_until', cur.hold_until);
  end if;

  select * into ans from public.ask_ledger
   where is_test = p_is_test and theme = p_theme and target = p_target and qtype = p_qtype
     and status in ('answered', 'not_needed')
   order by id desc limit 1;
  if found and ask_private.answer_live(ans) then
    return jsonb_build_object('ok', true, 'action', 'use_previous', 'kind', ans.status, 'ask_id', ans.id,
      'answer_summary', ans.answer_summary, 'answer_condition', ans.answer_condition, 'answered_at', ans.answered_at,
      'answer_ref', ans.answer_ref, 'answer_recorded_by', ans.answer_recorded_by, 'owner_decision_id', ans.owner_decision_id, 'valid_until', ans.valid_until);
  end if;

  -- 同じテーマ・対象で問いの型だけ違う、生きている質問か有効な答え → 大佐が同じかを決める（言葉の近さでは見ない）
  select jsonb_agg(jsonb_build_object('ask_id', l.id, 'qtype', l.qtype, 'status', l.status, 'holder', l.holder) order by l.id)
    into sim
    from public.ask_ledger l
   where l.is_test = p_is_test and l.theme = p_theme and l.target = p_target and l.qtype <> p_qtype
     and (ask_private.is_open(l) or ask_private.answer_live(l));
  if sim is not null then
    return jsonb_build_object('ok', true, 'action', 'wait', 'kind', 'similar', 'similar', sim);
  end if;

  return jsonb_build_object('ok', true, 'action', 'ask_ok', 'kind', case
      when cur.status = 'on_hold' or (ans.id is not null and (ans.valid_until is null or ans.valid_until > now())) then 'hold_over'
      when ans.id is null then 'new' else 'answer_expired' end,
    'prev_id', coalesce(cur.id, ans.id));
end;
$$;

create or replace function public.ask_lookup(p_theme text, p_target text, p_qtype text, p_is_test boolean default true)
returns jsonb
language sql stable security definer set search_path = ''
as $$ select ask_private.evaluate(p_theme, p_target, p_qtype, coalesce(p_is_test, true)) $$;

-- ---------------------------------------------------------------- 担当を取る（まだ送ってはいけない。次に ask_send_begin）
-- 似た質問・前の答えがある時は、大佐が「別の質問」と決めた印（p_cleared_by='taisa' と理由）が要る。生きている同じ鍵の行は印があっても取れない。
create or replace function public.ask_take(
  p_theme text, p_target text, p_qtype text, p_agent text,
  p_summary text default null, p_answer_due_at timestamptz default null, p_ttl_minutes integer default 60,
  p_request_id text default null, p_cleared_by text default null, p_clear_note text default null,
  p_source text default null, p_is_test boolean default true
) returns jsonb
language plpgsql security definer set search_path = ''
as $$
declare
  t boolean := coalesce(p_is_test, true);
  dup public.ask_ledger;
  ev jsonb;
  cleared boolean := p_cleared_by is not null;
  old_id bigint;
  new_id bigint;
  exp timestamptz;
begin
  if not ask_private.agent_ok(p_agent) then return jsonb_build_object('ok', false, 'kind', 'invalid_agent'); end if;
  if p_ttl_minutes is null or p_ttl_minutes not between 5 and 720 then return jsonb_build_object('ok', false, 'kind', 'invalid_ttl'); end if;
  if cleared and (p_cleared_by <> 'taisa' or nullif(btrim(p_clear_note), '') is null) then
    return jsonb_build_object('ok', false, 'kind', 'invalid_clear');
  end if;

  -- 同じテーマ・対象の取り合いを1本ずつにする（似た質問の判定も同じ鍵の中で見る）
  perform pg_catalog.pg_advisory_xact_lock(pg_catalog.hashtextextended('ask_ledger:' || t::text || ':' || coalesce(p_theme, '') || ':' || coalesce(p_target, ''), 0));

  if p_request_id is not null then
    select * into dup from public.ask_ledger where is_test = t and request_id = p_request_id;
    if found then
      if dup.holder <> p_agent or (dup.theme, dup.target, dup.qtype) is distinct from (p_theme, p_target, p_qtype) then
        return jsonb_build_object('ok', false, 'kind', 'request_mismatch', 'ask_id', dup.id);
      end if;
      -- 終わった依頼・期限切れの依頼は「担当を取れた」と返さない。もう送った依頼は「待つ」
      if not ask_private.is_open(dup) then
        return jsonb_build_object('ok', false, 'kind', 'request_closed', 'ask_id', dup.id,
          'status', case dup.status when 'claimed' then 'expired' when 'on_hold' then 'hold_over' else dup.status end);
      elsif dup.status <> 'claimed' then
        return jsonb_build_object('ok', false, 'action', 'wait', 'kind', dup.status, 'ask_id', dup.id, 'holder', dup.holder,
          'next_followup_at', dup.next_followup_at, 'hold_until', dup.hold_until);
      end if;
      return jsonb_build_object('ok', true, 'kind', 'duplicate_request', 'ask_id', dup.id, 'holder', dup.holder,
        'status', dup.status, 'expires_at', dup.expires_at);
    end if;
  end if;

  ev := ask_private.evaluate(p_theme, p_target, p_qtype, t);
  if not (ev ->> 'ok')::boolean then return ev; end if;
  if ev ->> 'action' <> 'ask_ok'
     and not (cleared and (ev ->> 'action' = 'use_previous' or ev ->> 'kind' = 'similar')) then
    return ev || jsonb_build_object('ok', false);
  end if;

  -- ここまで来た未完了の行は「取っただけで期限切れ」か「保留の期限切れ」だけ
  update public.ask_ledger l
     set status = case l.status when 'claimed' then 'expired' else 'hold_over' end, updated_at = now()
   where l.is_test = t and l.theme = p_theme and l.target = p_target and l.qtype = p_qtype
     and l.status in ('claimed', 'on_hold') and not ask_private.is_open(l)
  returning l.id into old_id;

  exp := now() + make_interval(mins => p_ttl_minutes);
  insert into public.ask_ledger (theme, target, qtype, holder, expires_at, request_id, question_summary, answer_due_at,
                                 cleared_by, clear_note, prev_id, source, is_test)
  values (p_theme, p_target, p_qtype, p_agent, exp, p_request_id, p_summary, p_answer_due_at,
          p_cleared_by, p_clear_note, coalesce(old_id, (ev ->> 'prev_id')::bigint, (ev ->> 'ask_id')::bigint), p_source, t)
  returning id into new_id;
  return jsonb_build_object('ok', true, 'kind', 'taken', 'ask_id', new_id, 'holder', p_agent, 'status', 'claimed', 'expires_at', exp);
exception
  when unique_violation then return jsonb_build_object('ok', false, 'action', 'wait', 'kind', 'claimed');
  when check_violation then return jsonb_build_object('ok', false, 'kind', 'invalid_value');
end;
$$;

-- ---------------------------------------------------------------- 送らずに返す（claimed の時だけ）
create or replace function public.ask_release(p_ask_id bigint, p_agent text)
returns jsonb
language plpgsql security definer set search_path = ''
as $$
begin
  update public.ask_ledger set status = 'released', updated_at = now()
   where id = p_ask_id and holder = p_agent and status = 'claimed';
  if not found then return jsonb_build_object('ok', false, 'kind', 'not_holder_or_sent'); end if;
  return jsonb_build_object('ok', true, 'kind', 'released', 'ask_id', p_ask_id);
end;
$$;

-- ---------------------------------------------------------------- 送信権を取る（送る前の記録）
-- ok=true が返った時だけ1通送る。前の送信が送信中・結果不明なら誰も取れない（送り直さず、質問IDで届いたかを確かめる）。
create or replace function public.ask_send_begin(p_ask_id bigint, p_agent text, p_kind text, p_dest text)
returns jsonb
language plpgsql security definer set search_path = ''
as $$
declare
  a public.ask_ledger;
  s public.ask_ledger_sends;
  sid bigint;
begin
  select * into a from public.ask_ledger where id = p_ask_id for update;
  if not found then return jsonb_build_object('ok', false, 'kind', 'not_found'); end if;
  if a.holder is distinct from p_agent then return jsonb_build_object('ok', false, 'kind', 'not_holder', 'holder', a.holder); end if;
  if p_kind is null or p_kind not in ('first', 'followup') then return jsonb_build_object('ok', false, 'kind', 'invalid_kind'); end if;
  -- 試しの行は試験先だけ、本番の行は試験先に出さない
  if p_dest is null or (a.is_test and p_dest <> 'test_sink') or (not a.is_test and p_dest = 'test_sink') then
    return jsonb_build_object('ok', false, 'kind', 'dest_not_allowed');
  end if;
  select * into s from public.ask_ledger_sends
   where ask_id = a.id and status in ('sending', 'unknown') limit 1;
  if found then
    return jsonb_build_object('ok', false, 'kind', 'send_open', 'send_id', s.id, 'send_kind', s.kind, 'send_state', s.status);
  end if;

  if p_kind = 'first' then
    if a.status <> 'claimed' then return jsonb_build_object('ok', false, 'kind', 'already_' || a.status); end if;
    if a.expires_at <= now() then return jsonb_build_object('ok', false, 'kind', 'claim_expired'); end if;
  else
    if a.status <> 'asked' then return jsonb_build_object('ok', false, 'kind', 'no_followup_' || a.status); end if;
    if a.next_followup_at is null or a.next_followup_at > now() then
      return jsonb_build_object('ok', false, 'kind', 'followup_not_due', 'next_followup_at', a.next_followup_at);
    end if;
  end if;

  insert into public.ask_ledger_sends (ask_id, kind, agent, dest) values (a.id, p_kind, p_agent, p_dest) returning id into sid;
  if p_kind = 'first' then
    update public.ask_ledger set status = 'sending', updated_at = now() where id = a.id;
  end if;
  return jsonb_build_object('ok', true, 'kind', 'send_right', 'send_id', sid, 'ask_id', a.id, 'send_kind', p_kind);
exception
  when unique_violation then return jsonb_build_object('ok', false, 'kind', 'already_sent');
  when check_violation then return jsonb_build_object('ok', false, 'kind', 'invalid_value');
end;
$$;

-- ---------------------------------------------------------------- 送った結果を書く
-- sent は届いた場所の参照、not_sent は届いていないと確かめた根拠が要る。
-- 送信中・結果不明の片付けは、送信権を取った者・今の担当・大佐だけ。
create or replace function public.ask_send_result(p_send_id bigint, p_agent text, p_result text, p_place_ref text default null, p_note text default null)
returns jsonb
language plpgsql security definer set search_path = ''
as $$
declare
  a public.ask_ledger;
  s public.ask_ledger_sends;
  at_time timestamptz;
begin
  select l.* into a from public.ask_ledger l join public.ask_ledger_sends x on x.ask_id = l.id where x.id = p_send_id for update of l;
  if not found then return jsonb_build_object('ok', false, 'kind', 'not_found'); end if;
  select * into s from public.ask_ledger_sends where id = p_send_id for update;
  if not ask_private.agent_ok(p_agent) or p_agent not in (s.agent, a.holder, 'taisa') then
    return jsonb_build_object('ok', false, 'kind', 'not_holder');
  end if;
  if p_result is null or p_result not in ('sent', 'not_sent', 'unknown') then return jsonb_build_object('ok', false, 'kind', 'invalid_result'); end if;
  if s.status not in ('sending', 'unknown') then
    return jsonb_build_object('ok', s.status = p_result, 'kind', 'already_recorded', 'send_state', s.status, 'ask_id', a.id);
  end if;
  if p_result = 'sent' and nullif(btrim(p_place_ref), '') is null then return jsonb_build_object('ok', false, 'kind', 'place_ref_required'); end if;
  if p_result = 'not_sent' and nullif(btrim(p_note), '') is null then return jsonb_build_object('ok', false, 'kind', 'evidence_required'); end if;

  update public.ask_ledger_sends
     set status = p_result, place_ref = coalesce(p_place_ref, place_ref), note = coalesce(p_note, note),
         finished_at = case when p_result = 'unknown' then null else now() end, resolved_by = p_agent
   where id = s.id;

  -- 先に回答・保留が入っていたら、状態は戻さない
  at_time := s.started_at;
  if p_result = 'sent' and s.kind = 'first' then
    update public.ask_ledger
       set asked_at = coalesce(asked_at, at_time), asked_ref = coalesce(asked_ref, p_place_ref),
           -- 翌日（日本時間）の朝8時
           next_followup_at = case when status = 'sending'
             then (((at_time at time zone 'Asia/Tokyo')::date + 1) + time '08:00') at time zone 'Asia/Tokyo' else next_followup_at end,
           status = case when status = 'sending' then 'asked' else status end, updated_at = now()
     where id = a.id;
  elsif p_result = 'sent' then
    update public.ask_ledger
       set last_followup_at = at_time, next_followup_at = null,
           status = case when status = 'asked' then 'waiting' else status end, updated_at = now()
     where id = a.id;
  elsif p_result = 'not_sent' and s.kind = 'first' then
    update public.ask_ledger
       set status = 'claimed', claimed_at = now(), expires_at = now() + interval '60 minutes', updated_at = now()
     where id = a.id and status = 'sending';
  end if;
  select * into a from public.ask_ledger where id = a.id;
  return jsonb_build_object('ok', true, 'kind', 'recorded', 'send_state', p_result, 'ask_id', a.id, 'status', a.status,
    'next_followup_at', a.next_followup_at);
exception when check_violation then return jsonb_build_object('ok', false, 'kind', 'invalid_value');
end;
$$;

-- ---------------------------------------------------------------- 回答を書く（どの AI が受けても同じ質問IDへ）
create or replace function public.ask_answer(
  p_ask_id bigint, p_agent text, p_outcome text, p_summary text,
  p_condition text default null, p_answered_at timestamptz default null, p_ref text default null,
  p_owner_decision_id bigint default null, p_valid_until timestamptz default null, p_hold_until timestamptz default null
) returns jsonb
language plpgsql security definer set search_path = ''
as $$
declare
  a public.ask_ledger;
begin
  if not ask_private.agent_ok(p_agent) then return jsonb_build_object('ok', false, 'kind', 'invalid_agent'); end if;
  if p_outcome is null or p_outcome not in ('answered', 'not_needed', 'on_hold') then return jsonb_build_object('ok', false, 'kind', 'invalid_outcome'); end if;
  if nullif(btrim(p_summary), '') is null or nullif(btrim(p_ref), '') is null then
    return jsonb_build_object('ok', false, 'kind', 'summary_and_ref_required');
  end if;
  if p_outcome = 'on_hold' and (p_hold_until is null or p_hold_until <= now()) then
    return jsonb_build_object('ok', false, 'kind', 'hold_until_required');
  end if;
  if p_owner_decision_id is not null and not exists (select 1 from public.owner_decisions d where d.id = p_owner_decision_id) then
    return jsonb_build_object('ok', false, 'kind', 'owner_decision_not_found');
  end if;
  select * into a from public.ask_ledger where id = p_ask_id for update;
  if not found then return jsonb_build_object('ok', false, 'kind', 'not_found'); end if;
  if a.status not in ('claimed', 'sending', 'asked', 'waiting', 'on_hold') then
    -- 答えの上書きはしない（変わった時は大佐の印で新しい行を取る）
    return jsonb_build_object('ok', false, 'kind', 'already_' || a.status, 'ask_id', a.id);
  end if;
  update public.ask_ledger
     set status = p_outcome, answer_summary = p_summary, answer_condition = p_condition,
         answered_at = coalesce(p_answered_at, now()), answer_ref = p_ref, answer_recorded_by = p_agent,
         owner_decision_id = p_owner_decision_id, valid_until = p_valid_until,
         hold_until = case when p_outcome = 'on_hold' then p_hold_until end,
         next_followup_at = null, updated_at = now()
   where id = a.id;
  return jsonb_build_object('ok', true, 'kind', p_outcome, 'ask_id', a.id);
exception when check_violation then return jsonb_build_object('ok', false, 'kind', 'invalid_value');
end;
$$;

-- ---------------------------------------------------------------- 付け替え（担当 AI が止まった時だけ。大佐、予備は番頭）
-- 状態・送った記録・次回フォローはそのまま引き継ぐ（聞き直さない）。
create or replace function public.ask_handover(p_ask_id bigint, p_to_agent text, p_by text, p_reason text)
returns jsonb
language plpgsql security definer set search_path = ''
as $$
declare
  a public.ask_ledger;
begin
  if p_by is null or p_by not in ('taisa', 'banto') then return jsonb_build_object('ok', false, 'kind', 'not_allowed'); end if;
  if not ask_private.agent_ok(p_to_agent) then return jsonb_build_object('ok', false, 'kind', 'invalid_agent'); end if;
  if nullif(btrim(p_reason), '') is null then return jsonb_build_object('ok', false, 'kind', 'reason_required'); end if;
  select * into a from public.ask_ledger where id = p_ask_id for update;
  if not found then return jsonb_build_object('ok', false, 'kind', 'not_found'); end if;
  if a.status not in ('claimed', 'sending', 'asked', 'waiting', 'on_hold') then
    return jsonb_build_object('ok', false, 'kind', 'already_' || a.status);
  end if;
  if a.holder = p_to_agent then return jsonb_build_object('ok', false, 'kind', 'same_holder'); end if;
  update public.ask_ledger
     set holder = p_to_agent, handed_from = a.holder, handed_at = now(), handed_by = p_by, handed_reason = p_reason, updated_at = now()
   where id = a.id;
  return jsonb_build_object('ok', true, 'kind', 'handed_over', 'ask_id', a.id, 'from', a.holder, 'holder', p_to_agent,
    'status', a.status, 'next_followup_at', a.next_followup_at);
exception when check_violation then return jsonb_build_object('ok', false, 'kind', 'invalid_value');
end;
$$;

-- ---------------------------------------------------------------- 一覧に足す（大佐だけ）
create or replace function public.ask_key_add(p_kind text, p_code text, p_label text, p_by text, p_is_test boolean default false)
returns jsonb
language plpgsql security definer set search_path = ''
as $$
begin
  if p_by is distinct from 'taisa' then return jsonb_build_object('ok', false, 'kind', 'not_allowed'); end if;
  insert into public.ask_ledger_keys (kind, code, label, added_by, is_test)
  values (p_kind, p_code, p_label, p_by, coalesce(p_is_test, false)) on conflict (kind, code) do nothing;
  if not found then return jsonb_build_object('ok', false, 'kind', 'already_exists'); end if;
  return jsonb_build_object('ok', true, 'kind', 'added');
exception when check_violation or not_null_violation then return jsonb_build_object('ok', false, 'kind', 'invalid_value');
end;
$$;

-- ---------------------------------------------------------------- 試しの行だけ: 時刻を戻す（24時間の経過を待たずに試す）・片付け
create or replace function public.ask_test_shift(p_ask_id bigint, p_hours integer)
returns jsonb
language plpgsql security definer set search_path = ''
as $$
declare
  d interval := make_interval(hours => p_hours);
begin
  if p_hours is null or p_hours not between 1 and 720 then return jsonb_build_object('ok', false, 'kind', 'invalid_hours'); end if;
  update public.ask_ledger
     set claimed_at = claimed_at - d, expires_at = expires_at - d, asked_at = asked_at - d, answer_due_at = answer_due_at - d,
         last_followup_at = last_followup_at - d, next_followup_at = next_followup_at - d, answered_at = answered_at - d,
         valid_until = valid_until - d, hold_until = hold_until - d, handed_at = handed_at - d
   where id = p_ask_id and is_test;
  if not found then return jsonb_build_object('ok', false, 'kind', 'not_test_row'); end if;
  update public.ask_ledger_sends set started_at = started_at - d, finished_at = finished_at - d where ask_id = p_ask_id;
  return jsonb_build_object('ok', true, 'kind', 'shifted', 'hours', p_hours);
end;
$$;

create or replace function public.ask_purge_test()
returns jsonb
language plpgsql security definer set search_path = ''
as $$
declare
  n integer;
begin
  delete from public.ask_ledger_sends s using public.ask_ledger l where l.id = s.ask_id and l.is_test;
  delete from public.ask_ledger where is_test;
  get diagnostics n = row_count;
  delete from public.ask_ledger_keys where is_test;
  return jsonb_build_object('ok', true, 'kind', 'purged', 'asks', n);
end;
$$;

-- ---------------------------------------------------------------- 関数の権限（service_role だけ）
do $$
declare f regprocedure;
begin
  for f in select p.oid::regprocedure from pg_proc p join pg_namespace n on n.oid = p.pronamespace
            where n.nspname = 'public' and p.proname in ('ask_lookup', 'ask_take', 'ask_release', 'ask_send_begin', 'ask_send_result',
              'ask_answer', 'ask_handover', 'ask_key_add', 'ask_test_shift', 'ask_purge_test')
  loop
    execute format('revoke all on function %s from public, anon, authenticated', f);
    execute format('grant execute on function %s to service_role', f);
  end loop;
end $$;
revoke all on function ask_private.evaluate(text, text, text, boolean) from public, anon, authenticated;
revoke all on function ask_private.is_open(public.ask_ledger) from public, anon, authenticated;
revoke all on function ask_private.answer_live(public.ask_ledger) from public, anon, authenticated;
revoke all on function ask_private.agent_ok(text) from public, anon, authenticated;

-- ---------------------------------------------------------------- 一覧の初版（公開してよい一般語だけ。物件・取引先は入れない。足すのは大佐）
insert into public.ask_ledger_keys (kind, code, label, added_by) values
  ('theme', 'schedule', '予定・日程', 'taisa'), ('theme', 'realestate', '不動産', 'taisa'), ('theme', 'money', 'お金・支払い', 'taisa'),
  ('theme', 'ai_ops', 'AI の運用', 'taisa'), ('theme', 'app', 'アプリ・画面', 'taisa'), ('theme', 'mail', 'メール・連絡', 'taisa'),
  ('theme', 'family', '家のこと', 'taisa'), ('theme', 'work', '仕事・会社', 'taisa'),
  ('target', 'general', '全体（個別の対象なし）', 'taisa'), ('target', 'dashboard', 'Jarvis ダッシュボード', 'taisa'),
  ('target', 'kurashift', 'KURASHIFT', 'taisa'), ('target', 'loopware', 'ループウェア', 'taisa'), ('target', 'ask_ledger', '質問の台帳', 'taisa'),
  ('qtype', 'go_ahead', '進めてよいか', 'taisa'), ('qtype', 'choose', 'どれにするか', 'taisa'), ('qtype', 'fact', '事実の確認', 'taisa'),
  ('qtype', 'when', 'いつにするか', 'taisa'), ('qtype', 'policy', '今後の決まり', 'taisa'), ('qtype', 'done', '終わったか', 'taisa')
on conflict (kind, code) do nothing;

comment on table public.ask_ledger is
  'Reservation ledger so that several AIs never ask the owner the same question twice. One open row per key. Summaries and references only. Written only via ask_* RPCs.';
comment on table public.ask_ledger_sends is
  'Outbox for ask_ledger: recorded before sending. One live first send and one follow-up per question; sending/unknown never expires.';
comment on table public.ask_ledger_keys is 'Fixed vocabulary (theme, target, qtype) for ask_ledger keys. Added by taisa only.';
