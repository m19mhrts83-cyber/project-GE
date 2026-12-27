-- 20270102_jugemu_read.sql をまとめて消す（アイテム648・AI ナビ側）。運営へ引き渡す前に当てる
-- 元の表は触らない。鍵の sha256 も消える。手順: docs/AIエージェントチーム/82_ジュゲムの読み口_20261227.md
begin;
grant jugemu_reader to current_user with inherit true, set true;
drop function if exists public.jugemu_read(text, date, date, integer, integer);
drop schema if exists jugemu_private cascade;
drop role jugemu_reader;
commit;
