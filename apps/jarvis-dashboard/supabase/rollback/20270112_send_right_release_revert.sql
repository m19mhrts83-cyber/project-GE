-- 20270112_send_right_release.sql を戻す（アイテム835）。先に、send_approval.py を前の版へ戻してから当てる。
-- 1. これを流す  2. 20270111_send_rights.sql をもう一度流す（権利のトリガー関数が前の形に戻る）
begin;
drop trigger if exists send_approvals_claim on public.send_approvals;
drop function if exists public.send_approvals_claim_fn();
drop function if exists public.send_approval_finish(text, text, text, text, jsonb);
drop function if exists public.send_right_resolve(text, text, jsonb, text);
commit;
