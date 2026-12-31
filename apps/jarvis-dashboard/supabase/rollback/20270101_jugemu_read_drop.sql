-- 20270101_jugemu_read.sql をまとめて消す（アイテム648）。元の表は触らない。鍵の sha256 も消える
begin;
grant jugemu_reader to current_user with inherit true, set true;
drop function if exists public.jugemu_read(text, date, date, integer, integer);
drop function if exists public.jugemu_decision_lookup(text, text, text, bigint);
drop schema if exists jugemu_private cascade;
drop role jugemu_reader;
commit;
