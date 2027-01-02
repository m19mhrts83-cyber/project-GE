-- ジュゲムの判断の照会を、ミッションの結論に合わせる（アイテム865）
-- 前提: 20270101 → 20270107 → 20270108、それと **sync_meta の mission_index**（scripts/jarvis_mission_index.py --apply）。
-- 対応表が無いまま当てると、照会は mission_index_missing で止まる（本人限定の件を見分けられないため）。
-- 戻す時: rollback/20270115_jugemu_mission_lookup_drop.sql → 20270107 → 20270108
--
-- 変えるのは、読む元のビュー・状態のビュー・照会の関数の3つ。足すのは対応表のビュー2つと補助の関数3つ。
-- 表・19ビュー・catalog・鍵・名前を伏せる関数は変えない。正本には何も書かない。
begin;

-- 関数を当て直すための一時の権限。最後に外す
grant jugemu_reader to current_user with inherit true, set true;

-- ミッションの対応表。形が違えば読む時にエラーになり、照会は止まる
create or replace view jugemu_private.v_mission as
  select m ->> 'no' as no, m ->> 'title' as title, m ->> 'state' as state, m ->> 'thread' as thread,
         coalesce((m ->> 'restricted')::boolean, false) as restricted,
         array(select jsonb_array_elements_text(coalesce(m -> 'items', '[]'::jsonb))) as items,
         array(select jsonb_array_elements_text(coalesce(m -> 'aliases', '[]'::jsonb))) as aliases
    from public.sync_meta s, lateral jsonb_array_elements((s.value::jsonb) -> 'missions') m
   where s.key = 'mission_index';
create or replace view jugemu_private.v_mission_issue as
  select i.key, i.value ->> 'no' as no
    from public.sync_meta s, lateral jsonb_each(coalesce((s.value::jsonb) -> 'issues', '{}'::jsonb)) i
   where s.key = 'mission_index';

-- 使い始める時刻。日付だけならその日の始まり（日本時間）から。読めない時は null
create or replace function jugemu_private.from_at(p text)
returns timestamptz language sql stable set search_path = ''
as $$
  select case when p ~ '^\d{4}-\d{2}-\d{2}$' and pg_input_is_valid(p, 'date') then (p::date)::timestamp at time zone 'Asia/Tokyo'
              else jugemu_private.until_at(p) end
$$;

-- アイテムの答えのうち、中身の判断でない物。show_again＝もう一回出して、など／operation＝マージしてよい、など。
-- 「問い → 答え」の形は答えだけを見る。問いが2つ以上ある答えと、長い答えは、判断が混ざりうるので対象にしない
create or replace function jugemu_private.operation_kind(p_surface text, p_answer text)
returns text language sql immutable set search_path = ''
as $$
  select case when p_surface <> 'orca_item' or p_answer ~ '→.*→' or char_length(a) > 40
                or a ~ '今後|次回|毎回|いつも|次から' then null -- 決まりが添えてある答えは判断として残す
              when a ~ '^(もう一回|もう一度|再度|改めて|ブロックコードで).*(出|見せ|表示|出力|送っ|貼っ)' then 'show_again'
              when a ~ '^(大佐が)?(マージ|デプロイ|再デプロイ)(し|す|を)' then 'operation' end
    from (select btrim(regexp_replace(coalesce(p_answer, ''), '^.*→', '')) as a) t
$$;

-- 結論の行に使う、伏せる形。「さん」「会社」などの言葉だけでは伏せない（結論の文には取引先名・金額を入れない決まり）。
-- 金額・電話・メール・長い番号・住所は今までどおり伏せる。名前の一覧との突き合わせ（known_name_ids）も同じように掛かる
create or replace function jugemu_private.looks_private_conclusion(p text)
returns boolean language sql immutable set search_path = ''
as $$
  select normalize(coalesce(p, ''), NFKC) ~ '[0-9]\s*(万|億|千)?円|[0-9]\s*[万億]|[¥$]\s*[0-9]|@|0[0-9]{1,3}-[0-9]{2,4}-[0-9]{3,4}|[0-9]{7,}|\(株\)|㈱|株式会社|有限会社|合同会社|号室|[都道府県市区町村].{0,8}[0-9]|丁目|番地'
$$;

-- 読む元。20270108 との違いは、本人限定のミッションの行を除くことだけ
create or replace view jugemu_private.v_decision_source as
  select 'live'::text as data, o.id, o.decided_at, o.surface, o.action, o.target_type,
         -- 対象の欄には名前が手で書かれた行がある。機械の番号・リンクの形でなければ、名前を出さず同じ物どうしと分かる印にする
         case when o.target_id ~ '^[A-Za-z0-9_.:/#?=&%-]+$' then o.target_id
              else 'hidden:' || left(md5(o.target_id), 12) end as target_id,
         o.subject, o.ai_proposal, o.final_text, o.note,
         o.payload
           -- 今回だけ／次回もの書き方をそろえる。scripts/jarvis_owner_decision_log.py の _CLI_SCOPE と同じ
           || case when o.payload ->> 'scope' in ('one_time', '今回だけ') then '{"scope":"once"}'::jsonb
                   when o.payload ->> 'scope' in ('next_standard', 'next', '次回基準', 'always', '基準', '次回も') then '{"scope":"standing"}'::jsonb
                   else '{}'::jsonb end
           -- 取り消しの行が ID で指した元の判断。題目が空で同じ件と結び付かない行も、これで取り消しと分かる
           || case when o.id::text in (select r.payload ->> 'revokes' from public.owner_decisions r
                                        where r.action = 'revoke' and r.payload ->> 'revokes' is not null) then '{"revoked":true}'::jsonb
                   else '{}'::jsonb end as payload,
         l.status as ledger_status, l.valid_until as ledger_valid_until
    from public.owner_decisions o
    left join lateral (select a.status, a.valid_until from public.ask_ledger a
                        where a.owner_decision_id = o.id and not a.is_test order by a.id desc limit 1) l on true
   where o.surface in ('orca_item', 'orca_chat', 'slack', 'slack_feedback', 'slack_watch', 'slack_dm', 'commute_voice', 'rule_review', 'slide_rule', 'uiux_rule')
     -- 本人限定のミッションの判断は、番号で名指ししても出さない（題と状態だけを対応表から返す）
     and not exists (select 1 from jugemu_private.v_mission m
                      where m.restricted and ((o.target_type = 'item' and o.target_id = any (m.items))
                         or (o.target_type = 'mission' and split_part(o.target_id, ':', 1) = m.thread)
                         or o.payload ->> 'thread_ts' = m.thread
                         or position(replace(m.thread, '.', '') in coalesce(o.payload ->> 'link', '')) > 0));

-- 1行ごとの状態。20270107 との違いは、開始日（not_started）・操作の答え（operation）・結論の行の読み方・is_conclusion の列
create or replace view jugemu_private.v_decision_state as
  with b as (
    select s.*, coalesce(s.payload ->> 'outcome', '') as outcome,
           btrim(coalesce(s.final_text, '')) as answer,
           coalesce(s.payload ->> 'valid_until', s.payload ->> 'expires_at', s.payload ->> 'until') as until_raw,
           s.payload ->> 'valid_from' as from_raw,
           -- ミッションの結論。松野さんが紙で確かめた文なので、言葉づかいから保留・聞き返しと読まない
           s.target_type = 'mission' as is_conclusion,
           jugemu_private.operation_kind(s.surface, s.final_text) as op,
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
          or b.ledger_status in ('on_hold', 'hold_over') or not b.is_conclusion and b.answer ~ '保留|検討中|(後|あと)で決め|まだ決め|^(後で|あとで|未定)' then 'on_hold'
        when b.outcome = 'none' or b.action in ('unseen', 'skip') or b.ledger_status in ('claimed', 'sending', 'asked', 'waiting') then 'unanswered'
        -- 決まった種類の操作だけを判断と見る。知らない種類は判断と扱わない
        when b.action not in ('answer', 'decide', 'decision', 'approval', 'rejection', 'correction', 'standing_rule', 'adopt', 'rule_accept', 'rule_once', 'rule_reject')
          or b.payload ->> 'decided_by' = 'bot' or b.op = 'show_again' then 'not_a_decision'
        when b.answer = '' and b.action not in ('adopt', 'rule_accept', 'rule_once', 'rule_reject') then 'unanswered'
        when not b.is_conclusion and b.answer ~ '[?？]$|教えて|聞いて|確かめて|見せて' then 'asked_back'
        when coalesce(b.payload -> 'unanswered', '[]'::jsonb) not in ('[]'::jsonb, 'null'::jsonb) then 'partly_unanswered'
        when b.surface = 'orca_item' and b.action = 'answer' and btrim(coalesce(b.ai_proposal, '')) = '' then 'question_missing'
        when b.until_raw is not null and jugemu_private.until_at(b.until_raw) is null
          or b.from_raw is not null and jugemu_private.from_at(b.from_raw) is null then 'expiry_unreadable'
        when least(jugemu_private.until_at(b.until_raw), b.ledger_valid_until) <= now() then 'expired'
        when jugemu_private.from_at(b.from_raw) > now() then 'not_started'
        -- マージしてよい、など。同じ問いの前の答えは置き換えるが、基準としては使わない
        when b.op = 'operation' then 'operation'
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
         case when payload ->> 'link' ~ '^https://[a-z0-9-]+\.slack\.com/archives/' then payload ->> 'link' end as ref_url,
         is_conclusion
    from d;

revoke all on jugemu_private.v_mission, jugemu_private.v_mission_issue from public, anon, authenticated, service_role, jugemu_reader;
revoke all on function jugemu_private.from_at(text), jugemu_private.operation_kind(text, text), jugemu_private.looks_private_conclusion(text) from public, anon, authenticated, service_role;
grant select on jugemu_private.v_mission, jugemu_private.v_mission_issue to jugemu_reader;
grant execute on function jugemu_private.from_at(text), jugemu_private.operation_kind(text, text), jugemu_private.looks_private_conclusion(text) to jugemu_reader;

-- 入口。20270108 との違いは、ミッションの番号で引けること・題と状態（mission）・今の版（current）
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
  mission jsonb;
  mission_thread text;
  is_mission boolean := p_target_type is not distinct from 'mission';
  by_no boolean := p_target_type is not distinct from 'mission' and p_target_id ~ '^[0-9]{3}(-[0-9]+)?$';
  current_id bigint;
begin
  if not jugemu_private.token_ok(nullif(current_setting('request.headers', true), '')::json ->> 'x-jugemu-token') then
    return jsonb_build_object('ok', false, 'kind', 'not_authorized');
  end if;
  if (p_topic is null and p_target_id is null and p_decision_id is null)
     or (p_topic is not null and char_length(topic_norm) not between 4 and 80)
     or (p_target_type is null) <> (p_target_id is null) or btrim(coalesce(p_target_id, 'x')) in ('', '-') then
    return head || jsonb_build_object('ok', false, 'kind', 'invalid_query');
  end if;
  -- 対応表が無い時は、本人限定の件を見分けられないので止める
  if not exists (select 1 from jugemu_private.v_mission) then
    return head || jsonb_build_object('ok', false, 'kind', 'mission_index_missing');
  end if;
  -- ミッションを名指しした問い。1つに決まる時だけ、題と状態を付ける
  select jsonb_build_object('no', (array_agg(m.no))[1], 'title', (array_agg(m.title))[1], 'state', (array_agg(m.state))[1],
           'has_open_points', (array_agg(m.state))[1] in ('open', 'partly'), 'state_only', bool_or(m.restricted)), (array_agg(m.thread))[1]
    into mission, mission_thread
    from jugemu_private.v_mission m
   where case when p_decision_id is not null then false
              when by_no then m.no = left(p_target_id, 3)
              when is_mission then m.thread = split_part(p_target_id, ':', 1)
              when p_target_id is not null then m.restricted and p_target_type = 'item' and p_target_id = any (m.items)
              else position('ミッション' || m.no in topic_norm) > 0
                or exists (select 1 from unnest(array[m.title] || m.aliases) t where position(topic_norm in jugemu_private.norm(t)) > 0) end
  having count(*) = 1;
  -- 状態の計算は1回だけ（実データでは1回に約1秒かかる見込み）
  with st as materialized (
    select * from jugemu_private.v_decision_state
  ), hit as (
    select s.*, p_target_id is not null as same_case,
           case when s.is_conclusion then jugemu_private.looks_private_conclusion(concat_ws(' ', s.subject, s.decision, s.question, s.reason, s.condition))
                else jugemu_private.looks_private(concat_ws(' ', s.subject, s.decision, s.question, s.reason, s.condition)) end as private_text
      from st s
     where (p_topic is null or position(topic_norm in s.subject_norm) > 0)
       and (p_target_id is null or (s.target_type = p_target_type and case when by_no
              then split_part(s.target_id, ':', 1) = mission_thread
                   and (char_length(p_target_id) = 3 or exists (select 1 from jugemu_private.v_mission_issue i where i.key = s.target_id and i.no = p_target_id))
              else s.target_id = p_target_id end))
       and (p_decision_id is null or s.decision_id = p_decision_id)
       -- 判断でない行・操作の答え・改定で古くなった行は、ID で名指しした時だけ
       and (p_decision_id is not null or s.state not in ('not_a_decision', 'operation', 'superseded'))
  ), ranked as (
    select h.*, case when h.state <> 'decided' then h.state
                     when h.private_text then 'text_withheld'
                     when h.scope = 'standing' or h.same_case then null
                     when h.scope = 'once' then 'once_only' else 'scope_unknown' end as why0
      from hit h
  ), newest as (
    -- アイテムで引いて複数当たった時の、今の版。一番新しい答えが既決の時だけ
    select case when state = 'decided' then decision_id end as id
      from hit where p_target_type = 'item' order by decided_at desc, decision_id desc limit 1
  ), top as materialized (
    -- ミッションの番号で引いた時は、論点を全部返す
    select * from ranked
     order by decision_id is not distinct from (select id from newest) desc, why0 is null desc, decided_at desc, decision_id desc
     limit case when by_no then 40 else 5 end
  ), named as materialized (
    -- 名前の突き合わせは、返す行にだけ行う（全部の行に行うと時間がかかる）
    select jugemu_private.known_name_ids(array(select decision_id from top)) as id
  ), marked as (
    select t.*, t.private_text or t.decision_id in (select id from named) as hide from top t
  ), page as (
    select m.*, case when m.state = 'decided' and m.hide then 'text_withheld' else m.why0 end as why_not from marked m
  )
  select (select max(data) from st), (select count(*) from hit), (select id from newest), jsonb_agg(jsonb_build_object(
      'decision_id', decision_id, 'current', decision_id is not distinct from (select id from newest), 'decided_at', decided_at, 'surface', surface, 'target_type', target_type, 'target_id', target_id,
      'reusable', why_not is null, 'not_reusable_reason', why_not, 'state', state, 'scope', scope,
      -- 本文は既決の行だけ
      'subject', case when not hide then subject end,
      'decision', case when state = 'decided' and not hide then decision end,
      'question', case when state = 'decided' and not hide then question end,
      'owner_reason', case when state = 'decided' and not hide then reason end,
      'condition', case when state = 'decided' and not hide then condition end,
      'condition_recorded', condition is not null,
      'valid_until', valid_until, 'expiry_recorded', expiry_recorded, 'superseded_by', superseded_by,
      'run_id', run_id, 'ref_url', ref_url) order by decision_id is not distinct from (select id from newest) desc, why_not is null desc, decided_at desc, decision_id desc)
    into src, n, current_id, got from page;
  -- 元が空なのは「判断なし」ではなく故障として扱う
  if src is null then return head || jsonb_build_object('ok', false, 'kind', 'source_empty'); end if;
  got := coalesce(got, '[]'::jsonb);
  return head || jsonb_build_object('ok', true, 'data', src, 'total', n, 'rows', got,
    'mission', mission, 'current_decision_id', current_id,
    'result', case when n = 0 and (mission ->> 'has_open_points')::boolean then 'mission_open' when n = 0 and (mission ->> 'state_only')::boolean then 'mission_state_only' when n = 0 then 'no_match' when n > 1 then 'multiple' when (got -> 0 ->> 'reusable')::boolean then 'reusable' else 'not_reusable' end,
    'reusable', n = 1 and (got -> 0 ->> 'reusable')::boolean);
end;
$$;

revoke jugemu_reader from current_user;

commit;
