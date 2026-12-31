-- ジュゲムの判断の照会を、試験行から正本 public.owner_decisions へ切り替える（アイテム642・648）
-- 松野さんの了承: 2026-12-31「今までの判断も全部」。**当てると実データが見える。**
-- 試験行だけに戻す時: rollback/20270108_jugemu_decision_lookup_live_to_trial.sql
--
-- 変えるのは、読む元のビュー・照会の関数（名前の突き合わせを足す）・その補助関数1つ。表・19ビュー・catalog・read_view は変えない。
-- 写しは作らず、正本には何も書かない。
-- ・松野さんが判断する入口10種だけ。メール（triage）・Todoist・見張り・お金・物件の入口は元から外す
-- ・試験行（decision_trial）は読む元に入れないので、結果に混ざらない
begin;

-- 関数を当て直すための一時の権限。最後に外す
grant jugemu_reader to current_user with inherit true, set true;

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
   where o.surface in ('orca_item', 'orca_chat', 'slack', 'slack_feedback', 'slack_watch', 'slack_dm', 'commute_voice', 'rule_review', 'slide_rule', 'uiux_rule');

-- 名前の一覧と突き合わせて、本文を伏せる行の ID を返す。名前は写さず、呼ばれた時に既存の表から引く。
-- 返すのは渡された ID のうち当たった物だけで、名前も当たった語も返さない。名前が1つも引けない時は、伏せられないので止める。
-- 当て方の線: 会社の種類・フォルダの番号・記号で区切り、英字は4文字以上で単語ごと、カタカナだけは4文字以上、ほかは3文字以上。2文字の名前は見ない
create or replace function jugemu_private.known_name_ids(p_ids bigint[])
returns setof bigint language plpgsql stable security definer set search_path = ''
as $$
declare
  words text[];
  latin text[];
begin
  if cardinality(p_ids) = 0 or p_ids is null then return; end if;
  with raw(v) as (
    -- 取引先・パートナー（区切って見るのは、担当フォルダの付いた行だけ）
    select name from public.comm_parties union select partner_folder from public.comm_parties
    union select unnest(array[folder, partner]) from (select folder, partner from public.owner_decisions union select folder, partner from public.triage_items) f where folder ~ '^([PV]_?)?[0-9]*_'
    union select partner_folder from public.kurashift_ops_consult_events union select counterparty from public.ai_advisory_ledger
    -- 不動産・管理・修繕の業者
    union select name from public.kurashift_re_vendors union select name from public.kurashift_re_mgmt_vendors union select name from public.kurashift_re_repair_vendors
    -- 金融機関と紹介者
    union select name from public.kurashift_lenders union select display_name from public.kurashift_lenders union select lender from public.kurashift_loan_tracker_loans
    union select bank from public.kurashift_buy_plan_events union select via_person from public.kurashift_re_loan_consults
    -- 物件
    union select name from public.kurashift_loan_tracker_loans union select property_name from public.kurashift_buy_plan_events
    union select property_name from public.property_units union select property_name from public.property_occupancy_events
    union select nickname from public.re_properties union select property_name from public.jfc_fund_usage_ledger
    union select payee from public.jfc_fund_usage_ledger union select counterparty from public.kurashift_re_gl_lines
  ), part as (
    select btrim(t, ' .-') as t from raw, lateral regexp_split_to_table(
      regexp_replace(regexp_replace(lower(normalize(coalesce(v, ''), NFKC)), '^([pv]_?)?[0-9]*_(line_)?', ''),
        '株式会社|有限会社|合同会社|一般社団法人|\(株\)|\(有\)|\(同\)', ' ', 'g'),
      '[][[:space:]()_/・、,→|@<>"''「」『』【】:;&+~]+') t
    union
    -- 担当フォルダの無い差出人は、日本語の名前だけを、区切らず丸ごと見る（区切るとふつうの言葉が多く残るため）
    select btrim(lower(normalize(partner, NFKC))) from (select partner from public.owner_decisions union select partner from public.triage_items) p where partner ~ '[^[:ascii:]]'
  ), word as (
    select distinct t ~ '^[[:ascii:]]+$' as is_latin, case when t ~ '^[[:ascii:]]+$' then ' ' || btrim(regexp_replace(t, '[^a-z0-9]+', ' ', 'g')) || ' ' else t end as t
      from part
     where case when t ~ '^[[:ascii:]]+$' then char_length(regexp_replace(t, '[^a-z]', '', 'g')) >= 4
                when t ~ '^[ァ-ヶー]+$' then char_length(t) >= 4 else char_length(t) >= 3 end
       -- 名前でないふつうの言葉。区切った時に残る物だけを外す
       and t not in ('メール', 'ニュース', 'お知らせ', '未確認', '入居者', '代表取締役', '事務局', '不動産', '管理会社', '賃貸管理', '仲介業者', 'エステート', 'リフォーム', 'サービス', 'キャンセル', 'フルローン',
                     'マイホームローン', '教育ローン', '諸費用', 'オンライン', '確定申告', 'home', 'house', 'free', 'partner', 'connect', 'estate', 'group', 'line', 'mail')
  )
  select array_agg(t) filter (where not is_latin), array_agg(t) filter (where is_latin) into words, latin from word;
  if words is null then raise exception 'jugemu known names are empty'; end if;
  return query
    with a as materialized (
      select o.id, lower(normalize(concat_ws(' ', o.subject, o.ai_proposal, o.final_text, o.note, o.payload ->> 'condition'), NFKC)) as x
        from jugemu_private.v_decision_source o where o.id = any(p_ids)
    ), s as materialized (
      select a.id, a.x, ' ' || regexp_replace(a.x, '[^a-z0-9]+', ' ', 'g') || ' ' as xa from a
    )
    select s.id from s
     where exists (select 1 from unnest(words) w where position(w in s.x) > 0)
        or exists (select 1 from unnest(latin) w where position(w in s.xa) > 0);
end;
$$;
revoke all on function jugemu_private.known_name_ids(bigint[]) from public, anon, authenticated, service_role;
grant execute on function jugemu_private.known_name_ids(bigint[]) to jugemu_reader;

-- 入口。前（20270107）との違いは、返す5件を名前の一覧とも突き合わせて伏せること（top・named・marked）だけ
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
  ), ranked as (
    select h.*, case when h.state <> 'decided' then h.state
                     when h.private_text then 'text_withheld'
                     when h.scope = 'standing' or h.same_case then null
                     when h.scope = 'once' then 'once_only' else 'scope_unknown' end as why0
      from hit h
  ), top as materialized (
    select * from ranked order by why0 is null desc, decided_at desc, decision_id desc limit 5
  ), named as materialized (
    -- 名前の突き合わせは、返す5件にだけ行う（全部の行に行うと時間がかかる）
    select jugemu_private.known_name_ids(array(select decision_id from top)) as id
  ), marked as (
    select t.*, t.private_text or t.decision_id in (select id from named) as hide from top t
  ), page as (
    select m.*, case when m.state = 'decided' and m.hide then 'text_withheld' else m.why0 end as why_not from marked m
  )
  select (select max(data) from st), (select count(*) from hit), jsonb_agg(jsonb_build_object(
      'decision_id', decision_id, 'decided_at', decided_at, 'surface', surface, 'target_type', target_type, 'target_id', target_id,
      'reusable', why_not is null, 'not_reusable_reason', why_not, 'state', state, 'scope', scope,
      -- 本文は既決の行だけ
      'subject', case when not hide then subject end,
      'decision', case when state = 'decided' and not hide then decision end,
      'question', case when state = 'decided' and not hide then question end,
      'owner_reason', case when state = 'decided' and not hide then reason end,
      'condition', case when state = 'decided' and not hide then condition end,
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
  'Read-only lookup of one past owner decision for Jugemu (ChatGPT). Text with money, contact or known names is withheld. Caller is checked by the x-jugemu-token header.';

revoke jugemu_reader from current_user;

commit;
