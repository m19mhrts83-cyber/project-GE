-- ジュゲムの判断の照会を、試験行から正本 public.owner_decisions へ切り替える（アイテム642・648）
-- 松野さんの了承: 2026-12-31「今までの判断も全部」。**当てると実データが見える。**
-- 試験行だけに戻す時: rollback/20270108_jugemu_decision_lookup_live_to_trial.sql
--
-- 変えるのは読む元のビュー1つだけ（表・関数・権限・19ビュー・catalog は変えない）。写しは作らず、正本には何も書かない。
-- ・松野さんが判断する入口10種だけ。メール（triage）・Todoist・見張り・お金・物件の入口は元から外す
-- ・試験行（decision_trial）は読む元に入れないので、結果に混ざらない
begin;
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
commit;
