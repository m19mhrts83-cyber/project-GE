-- 質問台帳: 番頭・ジュゲムが自分の鍵で直接呼ぶ口（アイテム642・2026-12-26 松野さん「直接書く権限を付与しましょう」）
-- 先に 20261227_ask_ledger.sql を当てる。手本: 20261207_kurashift_vendor_claims.sql の鍵（publishable key ＋ ヘッダ）
--
-- 20261228_ask_ledger_direct_read_only.sql の前なら何度でも当たる。後は、読みだけの検査を消さないよう先頭で止まる（何も変わらない）。
-- 権限はこの1つだけ: anon に public.ask_direct(text, jsonb) の EXECUTE。
--   表の読み書き・ほかの台帳関数・ほかの表は渡さない。鍵が無い・違うと何もできない（not_authorized）。
--   誰が呼んだかは鍵だけで決める（本文で名乗ると拒否）。ここで鍵を作れるのは番頭・ジュゲムだけ。
--   ミス・レモンの読みだけの鍵は 20261228 で足す（担当確保と書き込みは大佐経由のまま）。
-- できる操作（p_op）:
--   読む … lookup 照会／keys 一覧／open 未完了の行
--   書く … take 担当確保／release 返す／send_begin 送信権／send_result 送った結果／answer 回答（フォローも send_begin・send_result）
--   できない … 付け替え・一覧に足す・「別の質問」の印（大佐だけ）
-- answer は、もう聞いた行（asked・waiting）だけ。有効期限（保留は保留期限）が必須で90日まで。
-- 返事には必ず is_test が付く。p に expect_test を入れると、鍵と違う時は何もせず mode_mismatch を返す。
-- 鍵ごとに test_only（既定 true）。true の間は試しの行しか見えず書けない。本番に使う時に大佐が false にする。
-- 鍵の平文はここにもログにも書かない。表に入れるのは sha256 だけ（手順は docs の 80_）。

do $$
begin
  if exists (select 1 from pg_catalog.pg_attribute
              where attrelid = to_regclass('ask_private.direct_tokens') and attname = 'read_only' and not attisdropped) then
    raise exception '20261228_ask_ledger_direct_read_only.sql is already applied. Re-running this file would remove the read_only check from ask_direct. Nothing was changed.';
  end if;
end;
$$;

create table if not exists ask_private.direct_tokens (
  id uuid primary key default gen_random_uuid(),
  agent text not null check (agent in ('banto', 'jugemu')),
  label text not null check (char_length(label) between 1 and 60),
  token_sha256 text not null unique check (token_sha256 ~ '^[0-9a-f]{64}$'),
  test_only boolean not null default true,
  created_at timestamptz not null default now(),
  revoked_at timestamptz
);
alter table ask_private.direct_tokens enable row level security;
revoke all on ask_private.direct_tokens from public, anon, authenticated, service_role;

-- 空の鍵の sha256 は登録できない（表が先にあっても当たるように別に足す）
alter table ask_private.direct_tokens drop constraint if exists direct_tokens_not_empty;
alter table ask_private.direct_tokens add constraint direct_tokens_not_empty
  check (token_sha256 <> 'e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855');

-- 中身。担当（me）と試し/本番（t）は ask_direct が鍵から決めて渡す
create or replace function ask_private.direct_call(me text, t boolean, p_op text, p jsonb)
returns jsonb
language plpgsql security definer set search_path = ''
as $$
declare
  allowed text[];
  bad text;
  lim constant interval := interval '90 days';
  til timestamptz;
begin
  allowed := case p_op
    when 'lookup' then array['theme', 'target', 'qtype']
    when 'keys' then array[]::text[]
    when 'open' then array[]::text[]
    when 'take' then array['theme', 'target', 'qtype', 'summary', 'answer_due_at', 'ttl_minutes', 'request_id']
    when 'release' then array['ask_id']
    when 'send_begin' then array['ask_id', 'kind', 'dest']
    when 'send_result' then array['send_id', 'result', 'place_ref', 'note']
    when 'answer' then array['ask_id', 'outcome', 'summary', 'condition', 'answered_at', 'ref', 'owner_decision_id', 'valid_until', 'hold_until']
  end;
  if allowed is null then return jsonb_build_object('ok', false, 'kind', 'op_not_allowed'); end if;
  -- 決まった項目だけ（agent・is_test・cleared_by などを書いても無視せず拒否する）
  select string_agg(k, ',' order by k) into bad from jsonb_object_keys(p) k where k <> all (allowed);
  if bad is not null then return jsonb_build_object('ok', false, 'kind', 'field_not_allowed', 'fields', bad); end if;

  case p_op
    when 'lookup' then
      return public.ask_lookup(p ->> 'theme', p ->> 'target', p ->> 'qtype', t);
    when 'keys' then
      return jsonb_build_object('ok', true, 'items', coalesce((
        select jsonb_agg(jsonb_build_object('kind', k.kind, 'code', k.code, 'label', k.label) order by k.kind, k.code)
          from public.ask_ledger_keys k where k.active and (t or not k.is_test)), '[]'::jsonb));
    when 'open' then
      return jsonb_build_object('ok', true, 'me', me, 'items', coalesce((
        select jsonb_agg(jsonb_build_object('ask_id', l.id, 'theme', l.theme, 'target', l.target, 'qtype', l.qtype, 'status', l.status,
                 'holder', l.holder, 'question_summary', l.question_summary, 'asked_at', l.asked_at, 'answer_due_at', l.answer_due_at,
                 'last_followup_at', l.last_followup_at, 'next_followup_at', l.next_followup_at, 'hold_until', l.hold_until) order by l.id)
          from public.ask_ledger l
         where l.is_test = t and l.status in ('claimed', 'sending', 'asked', 'waiting', 'on_hold')), '[]'::jsonb));
    when 'take' then
      return public.ask_take(p ->> 'theme', p ->> 'target', p ->> 'qtype', me, p ->> 'summary', (p ->> 'answer_due_at')::timestamptz,
        coalesce((p ->> 'ttl_minutes')::integer, 60), p ->> 'request_id', null, null, 'direct', t);
    when 'answer' then
      -- 答えを書けるのは、もう聞いた行だけ（まだ聞いていない行・保留の行は大佐側から）。期限は必須で90日まで
      select l.status into bad from public.ask_ledger l where l.id = (p ->> 'ask_id')::bigint and l.is_test = t;
      if bad is null then return jsonb_build_object('ok', false, 'kind', 'not_found'); end if;
      if bad not in ('asked', 'waiting') then return jsonb_build_object('ok', false, 'kind', 'answer_not_allowed_' || bad); end if;
      til := (case when p ->> 'outcome' = 'on_hold' then p ->> 'hold_until' else p ->> 'valid_until' end)::timestamptz;
      if til is null or til <= now() or til > now() + lim then
        return jsonb_build_object('ok', false, 'kind', 'until_required_within_90_days');
      end if;
      return public.ask_answer((p ->> 'ask_id')::bigint, me, p ->> 'outcome', p ->> 'summary', p ->> 'condition',
        (p ->> 'answered_at')::timestamptz, p ->> 'ref', (p ->> 'owner_decision_id')::bigint,
        (p ->> 'valid_until')::timestamptz, (p ->> 'hold_until')::timestamptz);
    when 'send_result' then
      if not exists (select 1 from public.ask_ledger l join public.ask_ledger_sends s on s.ask_id = l.id
                      where s.id = (p ->> 'send_id')::bigint and l.is_test = t) then
        return jsonb_build_object('ok', false, 'kind', 'not_found');
      end if;
      return public.ask_send_result((p ->> 'send_id')::bigint, me, p ->> 'result', p ->> 'place_ref', p ->> 'note');
    else
      if not exists (select 1 from public.ask_ledger l where l.id = (p ->> 'ask_id')::bigint and l.is_test = t) then
        return jsonb_build_object('ok', false, 'kind', 'not_found');
      end if;
      if p_op = 'release' then return public.ask_release((p ->> 'ask_id')::bigint, me); end if;
      return public.ask_send_begin((p ->> 'ask_id')::bigint, me, p ->> 'kind', p ->> 'dest');
  end case;
exception when data_exception then return jsonb_build_object('ok', false, 'kind', 'invalid_value');
end;
$$;

revoke all on function ask_private.direct_call(text, boolean, text, jsonb) from public, anon, authenticated;

create or replace function public.ask_direct(p_op text, p jsonb default '{}'::jsonb)
returns jsonb
language plpgsql security definer set search_path = ''
as $$
declare
  tok text := coalesce(nullif(current_setting('request.headers', true), '')::json ->> 'x-ask-token', '');
  me text;
  t boolean;
begin
  -- 空・短い鍵は照合しない
  if length(tok) < 64 then return jsonb_build_object('ok', false, 'kind', 'not_authorized'); end if;
  -- ヘッダ x-ask-token の sha256 が有効な登録と一致した鍵の持ち主
  select k.agent, k.test_only into me, t
    from ask_private.direct_tokens k
   where k.revoked_at is null and k.token_sha256 = encode(sha256(convert_to(tok, 'UTF8')), 'hex');
  if me is null then return jsonb_build_object('ok', false, 'kind', 'not_authorized'); end if;
  if p is null or jsonb_typeof(p) <> 'object' then return jsonb_build_object('ok', false, 'kind', 'invalid_params', 'is_test', t); end if;
  -- 呼び手の思う試し/本番（expect_test）が鍵と違えば、読み書きの前に止める
  if p ? 'expect_test' and p -> 'expect_test' <> to_jsonb(t) then
    return jsonb_build_object('ok', false, 'kind', 'mode_mismatch', 'is_test', t);
  end if;
  -- どの返事にも、試しの行を見たのか本番の行を見たのかを付ける
  return ask_private.direct_call(me, t, p_op, p - 'expect_test') || jsonb_build_object('is_test', t);
end;
$$;

revoke all on function public.ask_direct(text, jsonb) from public, anon, authenticated;
grant execute on function public.ask_direct(text, jsonb) to anon, service_role;

comment on function public.ask_direct(text, jsonb) is
  'Only entry for banto/jugemu to the ask ledger. Caller is decided by the x-ask-token header, never by the body.';
