-- ジュゲムの読み口に「前の判断を1件ずつ引く」口を足す（アイテム642・648）。**試験行だけ**。正本の行は1つも見えない
-- jarvis-dashboard PJ。使い方: docs/AIエージェントチーム/82_ジュゲムの読み口_20261227.md
-- 前提: 20270101_jugemu_read.sql。戻す時: rollback/20270107_jugemu_decision_lookup_drop.sql
--
-- 足すだけ（既存の表・関数・権限・19ビュー・catalog は変えない）。何度当てても同じ結果になる。
--   jugemu_private.decision_trial        架空の試験行（正本 public.owner_decisions には何も書かない）
--   jugemu_private.v_decision_source     読む元。今は試験行だけ。正本へ切り替える時は、このビュー1つを差し替える（別の承認）
--   jugemu_private.v_decision_state      1行ごとの状態。jugemu_reader に渡すのはこれだけ
--   public.jugemu_decision_lookup        入口。題目・対象・ID のどれかが要る。全件は流せない（最大5件）
--
-- 決まり: 再利用してよいのは「既決で、期限内で、次回も使う基準（または同じ対象への問い）」だけ。
-- 分からない時は再利用不可に倒す。取消・期限・提案の見分け方は scripts/jarvis_decision_hints.py に合わせ、それより厳しくしている。

begin;

-- 関数の持ち主を移すため・当て直すための一時の権限。最後に外す
grant jugemu_reader to current_user with inherit true, set true;

-- 正本と同じ名前・型の列だけを持つ。ledger_* は質問台帳（ask_ledger）で同じ判断に付いた期限と状態
create table if not exists jugemu_private.decision_trial (
  id bigint primary key check (id >= 9000000000),
  decided_at timestamptz not null,
  surface text not null,
  action text not null,
  target_type text not null,
  target_id text not null,
  subject text,
  ai_proposal text,
  final_text text,
  note text,
  payload jsonb not null default '{}'::jsonb,
  ledger_status text,
  ledger_valid_until timestamptz
);
alter table jugemu_private.decision_trial enable row level security;
revoke all on jugemu_private.decision_trial from public, anon, authenticated, service_role, jugemu_reader;

insert into jugemu_private.decision_trial
  (id, decided_at, surface, action, target_type, target_id, subject, ai_proposal, final_text, note, payload, ledger_status, ledger_valid_until) values
  (9000000001, '2026-12-01 09:00+09', 'orca_chat', 'decide', 'trial', 't1', '試験題目01 既決の基準', null, '青い付せんを使う', '見分けやすいから', '{"scope":"standing","outcome":"note","condition":"会議の時だけ","run_id":"trial-run-1"}', null, null),
  (9000000002, '2026-12-01 09:00+09', 'orca_chat', 'decide', 'trial', 't2', '試験題目02 期限切れの基準', null, '赤い付せんを使う', null, '{"scope":"standing","outcome":"note","valid_until":"2026-12-10"}', null, null),
  (9000000003, '2026-12-01 09:00+09', 'orca_item', 'answer', 'trial', 't3', '試験題目03 未回答', '付せんの色はどれにしますか？', null, null, '{"scope":"standing","outcome":"none"}', null, null),
  (9000000004, '2026-12-01 09:00+09', 'orca_chat', 'hesitated', 'trial', 't4', '試験題目04 保留', null, '保留にして', null, '{"scope":"standing","outcome":"hesitate"}', null, null),
  (9000000005, '2026-12-01 09:00+09', 'orca_chat', 'decide', 'trial', 't5', '試験題目05 提案のまま', '黄色の付せんを使う案', '黄色の付せんを使う', null, '{"scope_raw":"提案","outcome":"note"}', null, null),
  (9000000006, '2026-12-01 09:00+09', 'orca_chat', 'decide', 'trial', 't6', '試験題目06 取り消し', null, '緑の付せんを使う', null, '{"scope":"standing","outcome":"note","revoked_at":"2026-12-05"}', null, null),
  (9000000007, '2026-12-01 09:00+09', 'orca_chat', 'decide', 'trial', 't7', '試験題目07 改定', null, '付せんは大きい物', null, '{"scope":"standing","outcome":"note"}', null, null),
  (9000000008, '2026-12-08 09:00+09', 'orca_chat', 'decide', 'trial', 't7', '試験題目07 改定', null, '付せんは小さい物', null, '{"scope":"standing","outcome":"note"}', null, null),
  (9000000009, '2026-12-01 09:00+09', 'orca_chat', 'decide', 'trial', 't9', '試験題目09 今回だけ', null, '今回は白い付せん', null, '{"scope":"once","outcome":"note"}', null, null),
  (9000000010, '2026-12-01 09:00+09', 'orca_chat', 'decide', 'trial', 't10', '試験題目10 期限が読めない', null, '紫の付せんを使う', null, '{"scope":"standing","outcome":"note","valid_until":"来月まで"}', null, null),
  (9000000011, '2026-12-01 09:00+09', 'orca_chat', 'decide', 'trial', 't11', '試験題目11 台帳の期限切れ', null, '灰色の付せんを使う', null, '{"scope":"standing","outcome":"note"}', 'answered', '2026-12-10 00:00+09'),
  (9000000012, '2026-12-01 09:00+09', 'orca_chat', 'decide', 'trial', 't12', '試験題目12 伏せる文', null, '架空1万円の付せんを使う', null, '{"scope":"standing","outcome":"note"}', null, null)
on conflict (id) do nothing;

-- 読む元（試験）。正本を参照しないので、ここにいる限り実データは出ようが無い
create or replace view jugemu_private.v_decision_source as
  select 'trial'::text as data, id, decided_at, surface, action, target_type, target_id, subject, ai_proposal, final_text, note, payload,
         ledger_status, ledger_valid_until
    from jugemu_private.decision_trial;

-- 題目を比べる形にそろえる（全角半角・大文字小文字・空白・記号の違いを消す）
create or replace function jugemu_private.norm(p text)
returns text language sql immutable set search_path = ''
as $$ select regexp_replace(lower(normalize(coalesce(p, ''), NFKC)), '[[:space:][:punct:]、。・「」『』【】〜→]+', '', 'g') $$;

-- 期限の文字を時刻にする。日付だけならその日の終わり（日本時間）まで。読めない時は null（呼ぶ側が「読めない」と扱う）
create or replace function jugemu_private.until_at(p text)
returns timestamptz language sql stable set search_path = ''
as $$
  select case
    when p ~ '^\d{4}-\d{2}-\d{2}$' and pg_input_is_valid(p, 'date') then ((p::date + 1)::timestamp at time zone 'Asia/Tokyo')
    when p ~ '^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(:\d{2}(\.\d+)?)?(Z|[+-]\d{2}(:?\d{2})?)$' and pg_input_is_valid(p, 'timestamptz') then p::timestamptz end
$$;

create or replace view jugemu_private.v_decision_state as
  with b as (
    select s.*, coalesce(s.payload ->> 'outcome', '') as outcome,
           btrim(coalesce(s.final_text, '')) as answer,
           coalesce(s.payload ->> 'valid_until', s.payload ->> 'expires_at', s.payload ->> 'until') as until_raw,
           -- 同じ件の印。アイテムは1つの題に問いがいくつも付くので、問いの文まで見る
           md5(concat_ws('|', s.target_type, s.target_id, coalesce(nullif(jugemu_private.norm(s.subject), ''), 'id' || s.id),
             case when s.surface = 'orca_item' then jugemu_private.norm(s.ai_proposal) end)) as case_key
      from jugemu_private.v_decision_source s
  ), c as (
    select b.*,
      case
        when b.action in ('revoke', 'revoked', 'cancel', 'withdraw', 'retract', 'undone', 'rule_revert')
          or exists (select 1 from unnest(array['revoked', 'revoked_at', 'withdrawn', 'superseded_by', 'cancelled', 'canceled', 'invalid']) k
                      where coalesce(b.payload ->> k, '') not in ('', 'false'))
          or exists (select 1 from b u where u.payload ->> 'undo_of' = b.payload ->> 'op_id') then 'revoked'
        when coalesce(b.payload ->> 'scope_raw', '') ~ '^(取消|失効)' then 'revoked'
        when coalesce(b.payload ->> 'scope_raw', '') ~ '^(提案|検討中|見送り|未判断)' or b.action in ('proposal', 'propose', 'suggest') then 'proposal_only'
        when b.outcome in ('later', 'hesitate') and b.action <> 'rule_once' or b.action in ('hesitated', 'snoozed', 'defer', 'reschedule')
          or b.ledger_status in ('on_hold', 'hold_over') or b.answer ~ '保留|検討中|(後|あと)で決め|まだ決め|^(後で|あとで|未定)' then 'on_hold'
        when b.outcome = 'none' or b.action in ('unseen', 'skip') or b.ledger_status in ('claimed', 'sending', 'asked', 'waiting') then 'unanswered'
        -- 決まった種類の操作だけを判断と見る。知らない種類は判断と扱わない
        when b.action not in ('answer', 'decide', 'decision', 'approval', 'rejection', 'correction', 'standing_rule', 'adopt', 'rule_accept', 'rule_once', 'rule_reject')
          or b.payload ->> 'decided_by' = 'bot' then 'not_a_decision'
        when b.answer = '' and b.action not in ('adopt', 'rule_accept', 'rule_once', 'rule_reject') then 'unanswered'
        when b.answer ~ '[?？]$|教えて|聞いて|確かめて|見せて' then 'asked_back'
        when coalesce(b.payload -> 'unanswered', '[]'::jsonb) not in ('[]'::jsonb, 'null'::jsonb) then 'partly_unanswered'
        when b.surface = 'orca_item' and b.action = 'answer' and btrim(coalesce(b.ai_proposal, '')) = '' then 'question_missing'
        when b.until_raw is not null and jugemu_private.until_at(b.until_raw) is null then 'expiry_unreadable'
        when least(jugemu_private.until_at(b.until_raw), b.ledger_valid_until) <= now() then 'expired'
        else 'decided' end as own_state
      from b
  ), w as (
    -- 同じ件の一番新しい行。提案と判断でない行は、前の判断を打ち消さない。保留・未回答・聞き返しは打ち消す
    select c.*, first_value(c.id) over k as last_id, first_value(c.decided_at) over k as last_at,
           first_value(c.own_state) over k in ('proposal_only', 'not_a_decision') as no_last,
           max(c.decided_at) filter (where c.action = 'comment') over (partition by c.target_type, c.target_id) as last_comment_at
      from c window k as (partition by c.case_key order by c.own_state in ('proposal_only', 'not_a_decision'), c.decided_at desc, c.id desc)
  ), d as (
    select w.*, case when not no_last and (last_at, last_id) > (decided_at, id) then last_id end as newer_id,
           target_id <> '-' and coalesce(last_comment_at > decided_at, false) as commented_later
      from w
  )
  select data, id as decision_id, decided_at, surface, target_type, target_id, subject, jugemu_private.norm(subject) as subject_norm,
         case when newer_id is not null then 'superseded' when own_state = 'decided' and commented_later then 'commented_later' else own_state end as state,
         newer_id as superseded_by,
         case when payload ->> 'scope' in ('standing', 'always', 'next_standard', '次回基準') then 'standing'
              when payload ->> 'scope' in ('once', 'one_time') or action = 'rule_once' then 'once'
              when coalesce(payload ->> 'scope', '') = '' and action in ('standing_rule', 'rule_accept') then 'standing'
              else 'unknown' end as scope,
         case when answer <> '' then answer when action in ('adopt', 'rule_accept') then '採用' when action = 'rule_once' then '今回だけ採用' when action = 'rule_reject' then '不採用' end as decision,
         nullif(btrim(coalesce(ai_proposal, '')), '') as question,
         -- 理由は本人が述べた分だけ。AI の補足（reason_ai など）は読まない
         case when btrim(coalesce(note, '')) not in ('', answer) and coalesce(payload ->> 'reason_is_owner_words', 'true') = 'true'
               and payload ->> 'reason_source' is null then btrim(note) end as reason,
         nullif(btrim(coalesce(payload ->> 'condition', '')), '') as condition,
         case when until_raw is not null or ledger_valid_until is not null then least(jugemu_private.until_at(until_raw), ledger_valid_until) end as valid_until,
         until_raw is not null or ledger_valid_until is not null as expiry_recorded,
         payload ->> 'run_id' as run_id,
         case when payload ->> 'link' ~ '^https://[a-z0-9-]+\.slack\.com/archives/' then payload ->> 'link' end as ref_url
    from d;

-- 金額・連絡先・会社や人の名前・住所や部屋の形。当たった行は本文を出さず、参照だけ返す。
-- 形で見るだけなので、形に当たらない固有名は通る
create or replace function jugemu_private.looks_private(p text)
returns boolean language sql immutable set search_path = ''
as $$
  select regexp_replace(normalize(coalesce(p, ''), NFKC), '仕様|同様|模様|様子|様式|多様|一様', '', 'g') ~ '[0-9]\s*(万|億|千)?円|[0-9]\s*[万億]|[¥$]\s*[0-9]|@|0[0-9]{1,3}-[0-9]{2,4}-[0-9]{3,4}|[0-9]{7,}|会社|\(株\)|㈱|不動産|銀行|信金|信用金庫|公庫|様|さん|氏|先生|号室|アパート|マンション|戸建|ハイツ|コーポ|[都道府県市区町村].{0,8}[0-9]|丁目|番地'
$$;

revoke all on jugemu_private.v_decision_source, jugemu_private.v_decision_state from public, anon, authenticated, service_role, jugemu_reader;
revoke all on function jugemu_private.norm(text), jugemu_private.until_at(text), jugemu_private.looks_private(text) from public, anon, authenticated, service_role;
grant select on jugemu_private.v_decision_state to jugemu_reader;
grant execute on function jugemu_private.norm(text), jugemu_private.until_at(text), jugemu_private.looks_private(text) to jugemu_reader;

-- ---------------------------------------------------------------- 入口
-- 題目（4文字以上の一部一致）・対象（種類と番号）・判断の ID のどれか1つ以上。STABLE なので中で書けない
create or replace function public.jugemu_decision_lookup(
  p_topic text default null, p_target_type text default null, p_target_id text default null, p_decision_id bigint default null)
returns jsonb
language plpgsql stable security definer set search_path = ''
as $$
declare
  head jsonb := jsonb_build_object('project', 'jarvis', 'as_of', now());
  topic_norm text := jugemu_private.norm(p_topic);
  src text;
  n int;
  got jsonb;
begin
  if not jugemu_private.token_ok(nullif(current_setting('request.headers', true), '')::json ->> 'x-jugemu-token') then
    return jsonb_build_object('ok', false, 'kind', 'not_authorized');
  end if;
  if (p_topic is null and p_target_id is null and p_decision_id is null)
     or (p_topic is not null and char_length(topic_norm) not between 4 and 80)
     or (p_target_type is null) <> (p_target_id is null) or btrim(coalesce(p_target_id, 'x')) in ('', '-') then
    return head || jsonb_build_object('ok', false, 'kind', 'invalid_query');
  end if;
  -- 状態の計算は1回だけ（実データでは1回に約1秒かかる見込み）
  with st as materialized (
    select * from jugemu_private.v_decision_state
  ), hit as (
    select s.*, p_target_id is not null as same_case,
           jugemu_private.looks_private(concat_ws(' ', s.subject, s.decision, s.question, s.reason, s.condition)) as private_text
      from st s
     where (p_topic is null or position(topic_norm in s.subject_norm) > 0)
       and (p_target_id is null or (s.target_type = p_target_type and s.target_id = p_target_id))
       and (p_decision_id is null or s.decision_id = p_decision_id)
       -- 判断でない行と、改定で古くなった行は、ID で名指しした時だけ
       and (p_decision_id is not null or s.state not in ('not_a_decision', 'superseded'))
  ), judged as (
    select h.*, case when h.state <> 'decided' then h.state
                     when h.private_text then 'text_withheld'
                     when h.scope = 'standing' or h.same_case then null
                     when h.scope = 'once' then 'once_only' else 'scope_unknown' end as why_not
      from hit h
  ), page as (
    select * from judged order by why_not is null desc, decided_at desc, decision_id desc limit 5
  )
  select (select max(data) from st), (select count(*) from judged), jsonb_agg(jsonb_build_object(
      'decision_id', decision_id, 'decided_at', decided_at, 'surface', surface, 'target_type', target_type, 'target_id', target_id,
      'reusable', why_not is null, 'not_reusable_reason', why_not, 'state', state, 'scope', scope,
      -- 本文は既決の行だけ
      'subject', case when not private_text then subject end,
      'decision', case when state = 'decided' and not private_text then decision end,
      'question', case when state = 'decided' and not private_text then question end,
      'owner_reason', case when state = 'decided' and not private_text then reason end,
      'condition', case when state = 'decided' and not private_text then condition end,
      'condition_recorded', condition is not null,
      'valid_until', valid_until, 'expiry_recorded', expiry_recorded, 'superseded_by', superseded_by,
      'run_id', run_id, 'ref_url', ref_url) order by why_not is null desc, decided_at desc, decision_id desc)
    into src, n, got from page;
  -- 元が空なのは「判断なし」ではなく故障として扱う
  if src is null then return head || jsonb_build_object('ok', false, 'kind', 'source_empty'); end if;
  got := coalesce(got, '[]'::jsonb);
  return head || jsonb_build_object('ok', true, 'data', src, 'total', n, 'rows', got,
    'result', case when n = 0 then 'no_match' when n > 1 then 'multiple' when (got -> 0 ->> 'reusable')::boolean then 'reusable' else 'not_reusable' end,
    'reusable', n = 1 and (got -> 0 ->> 'reusable')::boolean);
end;
$$;
comment on function public.jugemu_decision_lookup(text, text, text, bigint) is
  'Read-only lookup of one past owner decision for Jugemu (ChatGPT). Trial rows only until v_decision_source is switched. Caller is checked by the x-jugemu-token header.';
revoke all on function public.jugemu_decision_lookup(text, text, text, bigint) from public, anon, authenticated, service_role;
grant execute on function public.jugemu_decision_lookup(text, text, text, bigint) to anon;

-- 持ち主を jugemu_reader へ。create は移す間だけ渡す
grant create on schema public to jugemu_reader;
alter function public.jugemu_decision_lookup(text, text, text, bigint) owner to jugemu_reader;
revoke create on schema public from jugemu_reader;
revoke jugemu_reader from current_user;

commit;
