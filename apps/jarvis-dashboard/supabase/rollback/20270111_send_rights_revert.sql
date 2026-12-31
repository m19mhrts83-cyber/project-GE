-- 20270111_send_rights.sql を戻す（アイテム835）。先に、送る権利を使う前の画面・道具へ戻してから当てる。
-- 表は消さない（送った記録が入っているため）。トリガーと関数だけ外す。
begin;
drop trigger if exists send_approvals_right on public.send_approvals;
drop function if exists public.send_approvals_right_fn();
drop function if exists public.send_right_take(text, text, text, text, text);
drop function if exists public.send_right_finish(text, text, jsonb, text);
drop function if exists public.send_right_stop_stuck();
commit;
