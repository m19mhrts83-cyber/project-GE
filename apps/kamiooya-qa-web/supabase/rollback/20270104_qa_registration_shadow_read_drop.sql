-- 20270104_qa_registration_shadow_read.sql をまとめて消す（アイテム745）。元の表は触らない。鍵の sha256 も消える
begin;
grant shadow745_reader to current_user with inherit true, set true;
drop function if exists public.qa_registration_shadow_read();
drop schema if exists shadow745_private cascade;
drop role shadow745_reader;
commit;
