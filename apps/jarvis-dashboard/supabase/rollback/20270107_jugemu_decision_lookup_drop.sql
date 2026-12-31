-- 20270107_jugemu_decision_lookup.sql を消す（アイテム642・648）。正本 owner_decisions・19ビュー・鍵は触らない
begin;
grant jugemu_reader to current_user with inherit true, set true;
drop function if exists public.jugemu_decision_lookup(text, text, text, bigint);
drop view if exists jugemu_private.v_decision_state, jugemu_private.v_decision_source;
drop function if exists jugemu_private.norm(text), jugemu_private.until_at(text), jugemu_private.looks_private(text), jugemu_private.known_name_ids(bigint[]);
drop table if exists jugemu_private.decision_trial;
revoke jugemu_reader from current_user;
commit;
