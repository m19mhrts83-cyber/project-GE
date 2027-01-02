-- ジュゲムの判断の照会を、ミッションの結論に合わせる（アイテム865）
-- 前提: 20270101 → 20270107 → 20270108、それと **sync_meta の mission_index・decision_marks**（scripts/jarvis_mission_index.py --apply が両方写す）。
-- どちらかが無いまま当てると、照会は mission_index_missing・decision_marks_missing で止まる（本人限定の件・操作の答えを見分けられないため）。
-- 戻す時: rollback/20270115_jugemu_mission_lookup_drop.sql → 20270107 → 20270108（間は照会を休ませる。手順は rollback の先頭）
--
-- 変えるのは、読む元のビュー・状態のビュー・照会の関数の3つ。足すのは対応表と印のビュー3つ、補助の関数2つ。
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

-- 中身の判断でない答えの印。operation＝マージしてよい、など／show_again＝もう一回出して、など。
-- ここでは文を読まない。印を付けるのは scripts/jarvis_owner_decision_log.py の answer_kind だけ（新しい行は payload.answer_kind、前からの行はこの表）
create or replace view jugemu_private.v_decision_marks as
  select (s.value::jsonb) -> 'marks' as marks from public.sync_meta s where s.key = 'decision_marks';

-- 締める手順で書いた結論の題と文だけに使う。決まった3語を外してから、いつもの伏せる形に掛ける。
-- 前に漢字・カタカナが続く時（小松野さん、〇〇管理会社）は別の名前かもしれないので外さない
create or replace function jugemu_private.without_known_words(p text)
returns text language sql immutable set search_path = ''
as $$
  select regexp_replace(normalize(coalesce(p, ''), NFKC), '(?<![一-龠々ァ-ヶー])(松野さん|番頭さん|管理会社)', '＿', 'g')
$$;

-- 読む元。20270108 との違いは、本人限定のミッションの行を除くことと、後の行が ID で指した前の版（pointed_by）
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
         l.status as ledger_status, l.valid_until as ledger_valid_until, ptr.by_id as pointed_by
    from public.owner_decisions o
    left join lateral (select a.status, a.valid_until from public.ask_ledger a
                        where a.owner_decision_id = o.id and not a.is_test order by a.id desc limit 1) l on true
    -- 後の行が「前の版はこれ」と指した ID（CLI の --prev-id と、出どころの「直した行=」）
    left join (select coalesce(r.payload ->> 'prev_id', substring(r.payload ->> 'origin' from '直した行=([0-9]+)')) as old_id, max(r.id) as by_id
                 from public.owner_decisions r where r.action not in ('comment', 'revoke') group by 1) ptr on ptr.old_id = o.id::text and ptr.by_id <> o.id
   where o.surface in ('orca_item', 'orca_chat', 'slack', 'slack_feedback', 'slack_watch', 'slack_dm', 'commute_voice', 'rule_review', 'slide_rule', 'uiux_rule')
     -- 本人限定のミッションの判断は、番号で名指ししても出さない（題と状態だけを対応表から返す）
     and not exists (select 1 from jugemu_private.v_mission m
                      where m.restricted and ((o.target_type = 'item' and o.target_id = any (m.items))
                         or (o.target_type = 'mission' and split_part(o.target_id, ':', 1) = m.thread)
                         or o.payload ->> 'thread_ts' = m.thread
                         or position(replace(m.thread, '.', '') in coalesce(o.payload ->> 'link', '')) > 0));

-- 1行ごとの状態。20270107 との違いは、開始日（not_started）・操作の答え（operation）・結論の行の読み方・is_conclusion／confirmed／is_current／later_id の列
create or replace view jugemu_private.v_decision_state as
  with b as (
    select s.*, coalesce(s.payload ->> 'outcome', '') as outcome,
           btrim(coalesce(s.final_text, '')) as answer,
           coalesce(s.payload ->> 'valid_until', s.payload ->> 'expires_at', s.payload ->> 'until') as until_raw,
           s.payload ->> 'valid_from' as from_raw,
           -- ミッションの結論。松野さんが紙で確かめた文なので、言葉づかいから保留・聞き返しと読まない
           s.target_type = 'mission' as is_conclusion,
           -- 締める手順（CLI）で書いた結論の行か
           s.target_type = 'mission' and starts_with(coalesce(s.payload ->> 'idem_key', ''), 'mission:' || s.target_id || ':v') as confirmed,
           case when s.target_type <> 'mission' then coalesce(s.payload ->> 'answer_kind', (select k.marks from jugemu_private.v_decision_marks k) ->> s.id::text) end as op,
           -- 同じ件の印。ミッションは論点の鍵だけで決める（題が変わっても同じ論点）。アイテムは1つの題に問いがいくつも付くので、問いの文まで見る（おすすめの印の違いは同じ問い）。
           -- scripts/jarvis_decision_hints.py の _case_key と同じ決め方
           case when s.target_type = 'mission' and s.target_id <> '-' then md5('mission|' || s.target_id) else md5(concat_ws('|', s.target_type, s.target_id, coalesce(nullif(jugemu_private.norm(s.subject), ''), 'id' || s.id),
             case when s.surface = 'orca_item' then jugemu_private.norm(regexp_replace(s.ai_proposal, '[(（]\s*(recommended|おすすめ|推奨)\s*[)）]', '', 'gi')) end)) end as case_key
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
    select w.*, case when not no_last and (last_at, last_id) > (decided_at, id) then last_id else pointed_by end as newer_id,
           target_id <> '-' and coalesce(last_comment_at > decided_at, false) as commented_later
      from w
  ), e as (
    -- 論点ごとの今の版＝判断でない行・操作の答え・置き換え済みを除いた、一番新しい行。
    -- それが取り消し・保留・未回答なら、今の版は無い（古い版を戻さない）。開始前・期限切れは今の版のまま、使えるかは state で分かる
    select d.*, first_value(id) over latest as latest_id, own_state in ('decided', 'not_started', 'expired', 'expiry_unreadable')
             and newer_id is null and id = first_value(id) over latest as is_current
      from d window latest as (
               partition by case when target_type in ('mission', 'item') and target_id <> '-' then target_type || '|' || target_id else case_key end
               order by own_state in ('proposal_only', 'not_a_decision', 'operation') or newer_id is not null, decided_at desc, id desc)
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
         is_conclusion, confirmed, is_current, case when not is_current and latest_id <> id then latest_id end as later_id
    from e;

revoke all on jugemu_private.v_mission, jugemu_private.v_mission_issue, jugemu_private.v_decision_marks from public, anon, authenticated, service_role, jugemu_reader;
revoke all on function jugemu_private.from_at(text), jugemu_private.without_known_words(text) from public, anon, authenticated, service_role;
grant select on jugemu_private.v_mission, jugemu_private.v_mission_issue, jugemu_private.v_decision_marks to jugemu_reader;
grant execute on function jugemu_private.from_at(text), jugemu_private.without_known_words(text) to jugemu_reader;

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
  if not exists (select 1 from jugemu_private.v_decision_marks where jsonb_typeof(marks) = 'object') then
    return head || jsonb_build_object('ok', false, 'kind', 'decision_marks_missing');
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
           -- 例外は、確認済みの結論の題と文だけ。問い・理由・条件は今までどおり
           jugemu_private.looks_private(concat_ws(' ', case when s.confirmed then jugemu_private.without_known_words(s.subject) else s.subject end,
             case when s.confirmed then jugemu_private.without_known_words(s.decision) else s.decision end, s.question, s.reason, s.condition)) as private_text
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
                     -- 論点の鍵がある行は、今の版だけを使う
                     when not h.is_current and h.is_conclusion then 'not_current'
                     when h.scope <> 'standing' and not h.same_case then case when h.scope = 'once' then 'once_only' else 'scope_unknown' end
                     -- 論点の鍵が無い行で、同じアイテムに後から別の問いの答えがある。同じ件の言い直しか別の件かを決められないので、本人に確かめてから使う
                     when not h.is_current then 'confirm_first' end as why0
      from hit h
  ), top as materialized (
    -- ミッションの番号で引いた時は、論点を全部返す
    select * from ranked
     order by p_target_id is not null and is_current desc, why0 is null desc, decided_at desc, decision_id desc
     limit case when by_no then 40 else 5 end
  ), named as materialized (
    -- 名前の突き合わせは、返す行にだけ行う（全部の行に行うと時間がかかる）
    select jugemu_private.known_name_ids(array(select decision_id from top)) as id
  ), marked as (
    select t.*, t.private_text or t.decision_id in (select id from named) as hide from top t
  ), page as (
    select m.*, case when m.state = 'decided' and m.hide then 'text_withheld' else m.why0 end as why_not from marked m
  )
  select (select max(data) from st), (select count(*) from hit), (select case when count(*) = 1 then max(decision_id) end from hit where is_current), jsonb_agg(jsonb_build_object(
      'decision_id', decision_id, 'current', is_current, 'decided_at', decided_at, 'surface', surface, 'target_type', target_type, 'target_id', target_id,
      'reusable', why_not is null, 'not_reusable_reason', why_not,
      'usability', case when why_not is null then 'usable' when why_not = 'confirm_first' then 'confirm_first' else 'do_not_use' end,
      'later_decision_id', case when why_not = 'confirm_first' then later_id end, 'state', state, 'scope', scope,
      -- 本文は既決の行だけ
      'subject', case when not hide then subject end,
      'decision', case when state = 'decided' and not hide then decision end,
      'question', case when state = 'decided' and not hide then question end,
      'owner_reason', case when state = 'decided' and not hide then reason end,
      'condition', case when state = 'decided' and not hide then condition end,
      'condition_recorded', condition is not null,
      'valid_until', valid_until, 'expiry_recorded', expiry_recorded, 'superseded_by', superseded_by,
      'run_id', run_id, 'ref_url', ref_url) order by p_target_id is not null and is_current desc, why_not is null desc, decided_at desc, decision_id desc)
    into src, n, current_id, got from page;
  -- 元が空なのは「判断なし」ではなく故障として扱う
  if src is null then return head || jsonb_build_object('ok', false, 'kind', 'source_empty'); end if;
  got := coalesce(got, '[]'::jsonb);
  return head || jsonb_build_object('ok', true, 'data', src, 'total', n, 'rows', got,
    'mission', mission, 'current_decision_id', current_id,
    'result', case when n = 0 and (mission ->> 'has_open_points')::boolean then 'mission_open' when n = 0 and (mission ->> 'state_only')::boolean then 'mission_state_only' when n = 0 then 'no_match' when n > 1 then 'multiple' when (got -> 0 ->> 'reusable')::boolean then 'reusable' when got -> 0 ->> 'usability' = 'confirm_first' then 'confirm_first' else 'not_reusable' end,
    'reusable', n = 1 and (got -> 0 ->> 'reusable')::boolean);
end;
$$;

revoke jugemu_reader from current_user;

commit;
