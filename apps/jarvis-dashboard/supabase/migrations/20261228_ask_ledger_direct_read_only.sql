-- 質問台帳の直接の口に、ミス・レモンの「読みだけ」の鍵を足す（アイテム642・2026-12-26 大佐の判断）
-- 先に 20261227_ask_ledger.sql と 20261227_ask_ledger_direct.sql を当てる。
-- これを当てた後は、20261227_ask_ledger_direct.sql は先頭で止まる（ask_direct が古い形に戻り、読みだけの検査が消えるのを防ぐ）。
-- 20261229_ask_ledger_dup_mark_and_allowed_ops.sql を当てた後は、このファイルも先頭で止まる。ask_direct を直す時は 20261229 か新しい migration で直す。
--
--   read_only=true の鍵 … lookup 照会／keys 一覧／open 未完了の行 だけ。ほかは op_not_allowed
--   miss_lemon は read_only=true でなければ登録できない（担当確保と書き込みは大佐経由のまま）
--   番頭・ジュゲムの鍵は read_only=false のままで、動きは変わらない
-- 権限は変えない（anon に ask_direct の EXECUTE だけ）。鍵の登録はここではしない（手順は docs の 80_）。

do $$
begin
  if exists (select 1 from pg_catalog.pg_attribute
              where attrelid = to_regclass('ask_private.direct_tokens') and attname = 'allowed_ops' and not attisdropped) then
    raise exception '20261229_ask_ledger_dup_mark_and_allowed_ops.sql is already applied. Re-running this file would remove the allowed_ops check from ask_direct. Nothing was changed.';
  end if;
end;
$$;

begin;

alter table ask_private.direct_tokens add column if not exists read_only boolean not null default false;

alter table ask_private.direct_tokens drop constraint if exists direct_tokens_agent_check;
alter table ask_private.direct_tokens add constraint direct_tokens_agent_check
  check (agent in ('banto', 'jugemu', 'miss_lemon'));

alter table ask_private.direct_tokens drop constraint if exists direct_tokens_miss_lemon_read_only;
alter table ask_private.direct_tokens add constraint direct_tokens_miss_lemon_read_only
  check (agent <> 'miss_lemon' or read_only);

create or replace function public.ask_direct(p_op text, p jsonb default '{}'::jsonb)
returns jsonb
language plpgsql security definer set search_path = ''
as $$
declare
  tok text := coalesce(nullif(current_setting('request.headers', true), '')::json ->> 'x-ask-token', '');
  me text;
  t boolean;
  ro boolean;
begin
  -- 空・短い鍵は照合しない
  if length(tok) < 64 then return jsonb_build_object('ok', false, 'kind', 'not_authorized'); end if;
  -- ヘッダ x-ask-token の sha256 が有効な登録と一致した鍵の持ち主
  select k.agent, k.test_only, k.read_only into me, t, ro
    from ask_private.direct_tokens k
   where k.revoked_at is null and k.token_sha256 = encode(sha256(convert_to(tok, 'UTF8')), 'hex');
  if me is null then return jsonb_build_object('ok', false, 'kind', 'not_authorized'); end if;
  if p is null or jsonb_typeof(p) <> 'object' then return jsonb_build_object('ok', false, 'kind', 'invalid_params', 'is_test', t); end if;
  -- 呼び手の思う試し/本番（expect_test）が鍵と違えば、読み書きの前に止める
  if p ? 'expect_test' and p -> 'expect_test' <> to_jsonb(t) then
    return jsonb_build_object('ok', false, 'kind', 'mode_mismatch', 'is_test', t);
  end if;
  -- 読みだけの鍵は、照会・一覧・未完了を見る以外を中身へ渡す前に断る
  if ro and coalesce(p_op, '') not in ('lookup', 'keys', 'open') then
    return jsonb_build_object('ok', false, 'kind', 'op_not_allowed', 'is_test', t);
  end if;
  -- どの返事にも、試しの行を見たのか本番の行を見たのかを付ける
  return ask_private.direct_call(me, t, p_op, p - 'expect_test') || jsonb_build_object('is_test', t);
end;
$$;

revoke all on function public.ask_direct(text, jsonb) from public, anon, authenticated;
grant execute on function public.ask_direct(text, jsonb) to anon, service_role;

comment on function public.ask_direct(text, jsonb) is
  'Only entry for banto/jugemu/miss_lemon to the ask ledger. Caller is decided by the x-ask-token header, never by the body. read_only tokens can only lookup/keys/open.';

commit;
