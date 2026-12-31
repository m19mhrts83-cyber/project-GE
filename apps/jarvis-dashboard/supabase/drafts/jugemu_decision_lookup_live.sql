-- 【案・未適用】ジュゲムの判断の照会を、試験行から正本 public.owner_decisions へ切り替える（アイテム642・648）
-- **松野さんの了承が要る**。当てると実データが見える。試験へ戻す時は migrations/20270107 の v_decision_source をもう一度当てる。
-- 写しは作らない。松野さんが判断する入口だけに絞り、メール（triage）・Todoist・見張り・お金・物件の行は元から外す。
begin;
create or replace view jugemu_private.v_decision_source as
  select 'live'::text as data, o.id, o.decided_at, o.surface, o.action, o.target_type, o.target_id, o.subject, o.ai_proposal, o.final_text, o.note, o.payload,
         l.status as ledger_status, l.valid_until as ledger_valid_until
    from public.owner_decisions o
    left join lateral (select a.status, a.valid_until from public.ask_ledger a
                        where a.owner_decision_id = o.id and not a.is_test order by a.id desc limit 1) l on true
   where o.surface in ('orca_item', 'orca_chat', 'slack', 'slack_feedback', 'slack_watch', 'slack_dm', 'commute_voice', 'rule_review', 'slide_rule', 'uiux_rule');
commit;
