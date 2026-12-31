-- ジュゲムの判断の照会を、試験行だけに戻す。当てた時点で、実データは1行も見えなくなる
-- 正本・試験行・入口・鍵・名前を伏せる形はそのまま。口ごと消す時は rollback/20270107_jugemu_decision_lookup_drop.sql
begin;
create or replace view jugemu_private.v_decision_source as
  select 'trial'::text as data, id, decided_at, surface, action, target_type, target_id, subject, ai_proposal, final_text, note, payload,
         ledger_status, ledger_valid_until
    from jugemu_private.decision_trial;
commit;
