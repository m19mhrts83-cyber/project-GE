-- 20270110_send_approvals_versions.sql を戻す（アイテム835）
-- 1. 先に scripts/send_approval.py list で、メールの機械欄がある待ちの依頼を cancel する
--    （戻した後は中身の印を見ないで押せてしまうため。残っていたらここで止まる）
-- 2. これを流した後、20270102_send_approvals.sql をもう一度流す（関数が元に戻る）
-- 列と superseded の行は記録なので消さない。状態の許可値も広いまま残す。
do $$
begin
  if exists (select 1 from public.send_approvals where mail is not null and state in ('waiting', 'pressed', 'sending')) then
    raise exception '終わっていないメールの依頼があります。先に cancel してください';
  end if;
end $$;
drop function if exists public.send_approval_press(text, text);
drop index if exists public.send_approvals_case_live_uq;
