-- S9（管理会社開拓）の会社単位の担当確保と、印の「追加だけ」の口（アイテム328・2026-12-07）
-- jarvis-dashboard (idkdqneutpvkhxhpjtgc)・松野さん了承 12/7「足してよい（試験まで進める）」
-- 4者協議 12/7（#ai-hub 1796595608.453849）／手本: 20261206_property_research_claims_runs.sql（PR #909）
-- 手順書: docs/AIエージェントチーム/500_不動産パイプライン実行室/516_業者開拓フォロー係/S9_担当確保と印の追加_手順_20261207.md
--
-- 足すだけ（既存の表・列・規則は変えない）:
--   kurashift_vendor_claims                 … 会社ごとの担当（同じ会社に有効な担当は1つだけ）
--   kurashift_private.vendor_claim_tokens   … ホーク用・番頭用の鍵（sha256 だけ・誰の鍵かを持つ）
--   kurashift_vendor_send_inventory（view） … 送る直前の在庫（ホークも番頭も同じ物）
--   RPC（security definer・追加だけ）:
--     vendor_send_inventory / vendor_claim_take / vendor_claim_release / vendor_mark_add
--     （service_role だけ）vendor_claim_resolve / vendor_claims_purge_test
--
-- 状態:
--   held            担当中（取れた側だけが送る）
--   done            印を足して終わり（印は kurashift_vendor_marks へ。--apply-marks の規則で業者表へ反映）
--   released        送らずに返した（期限内に本人が返した時だけ。在庫に戻る）
--   result_unknown  結果不明（隔離）。本人が result_unknown を足した時と、held のまま期限が切れた時。
--                   在庫に出ず、誰も取り直せない。証跡を見て vendor_claim_resolve で戻すか、本人が後から印を足す。
--   resolved        結果不明を人（Orca・松野さん）が片付けた
-- 一意: (list, vendor_id) で held か result_unknown は1行だけ（部分ユニーク索引）。
--
-- 期限の既定は 180 分（3時間）。理由: 1社の送信は数分だが、当番の1回（在庫を見て何社か順に送る）の
--   途中で取った担当が切れないこと。期限が切れても在庫には戻らず「結果不明」になるだけなので、
--   長すぎても二重送信は起きず、短すぎると隔離が増えて人の確認が増える。その日のうちに隔離が見える長さにした。
--
-- 呼び方:
--   ホーク・番頭は anon（publishable key）＋ ヘッダ x-claim-token（各自の鍵）。鍵から誰かを決める（p_agent は無視）。
--   Orca・Mac のスクリプトは service_role（p_agent に orca / matsuno を渡す）。
--   result_unknown は印の表（kurashift_vendor_marks）へは入れない（担当の表だけに残す）。反映側の規則は変えない。

-- ---------------------------------------------------------------- 鍵（誰の鍵か）
create schema if not exists kurashift_private;

create table if not exists kurashift_private.vendor_claim_tokens (
  id uuid primary key default gen_random_uuid(),
  agent text not null check (agent in ('hawk', 'banto')),
  label text not null,
  token_sha256 text not null unique check (token_sha256 ~ '^[0-9a-f]{64}$'),
  is_test boolean not null default false,
  created_at timestamptz not null default now(),
  revoked_at timestamptz
);
alter table kurashift_private.vendor_claim_tokens enable row level security;
revoke all on kurashift_private.vendor_claim_tokens from public, anon, authenticated;
grant select, insert, update on kurashift_private.vendor_claim_tokens to service_role;

-- ヘッダ x-claim-token の sha256 が有効な登録と一致すれば、その鍵の持ち主（hawk / banto）。無ければ null。
create or replace function kurashift_private.vendor_claim_agent()
returns text
language sql
stable
security definer
set search_path = ''
as $$
  select t.agent
  from kurashift_private.vendor_claim_tokens t
  where t.revoked_at is null
    and t.token_sha256 = encode(
      pg_catalog.sha256(
        pg_catalog.convert_to(
          coalesce(
            (nullif(pg_catalog.current_setting('request.headers', true), '')::json ->> 'x-claim-token'),
            ''
          ),
          'UTF8'
        )
      ),
      'hex'
    )
  limit 1;
$$;
revoke all on function kurashift_private.vendor_claim_agent() from public, anon, authenticated;

-- 呼び手を決める: anon は鍵だけ。service_role（と管理者の SQL）は鍵か p_agent。
create or replace function kurashift_private.vendor_claim_caller(p_agent text)
returns text
language plpgsql
stable
security definer
set search_path = ''
as $$
declare
  r text := coalesce(nullif(pg_catalog.current_setting('role', true), ''), 'none');
  a text := kurashift_private.vendor_claim_agent();
begin
  if r = 'anon' then
    return a;                                  -- 鍵が無い・違うなら null（拒否）
  elsif r in ('service_role', 'none', 'postgres') then
    a := coalesce(a, p_agent);
    if a in ('hawk', 'banto', 'orca', 'matsuno') then
      return a;
    end if;
  end if;
  return null;
end;
$$;
revoke all on function kurashift_private.vendor_claim_caller(text) from public, anon, authenticated;

-- ---------------------------------------------------------------- claims
create table if not exists public.kurashift_vendor_claims (
  id bigserial primary key,
  list text not null default 'mgmt' check (list in ('re', 'mgmt')),
  vendor_id text not null check (length(vendor_id) between 1 and 120),
  holder text not null check (holder in ('hawk', 'banto', 'orca', 'matsuno')),
  status text not null default 'held'
    check (status in ('held', 'done', 'released', 'result_unknown', 'resolved')),
  run_id text check (run_id is null or length(run_id) <= 120),
  claimed_at timestamptz not null default now(),
  expires_at timestamptz not null,
  finished_at timestamptz,
  outcome text check (outcome is null or length(outcome) <= 40),        -- 足した印の種類・expired_without_mark・not_sent など
  mark_id uuid,                                                          -- kurashift_vendor_marks.id（足した印）
  note text check (note is null or length(note) <= 500),                -- 社名・金額は書かない
  source text check (source is null or length(source) <= 60),
  is_test boolean not null default false,
  created_at timestamptz not null default now(),
  check (expires_at > claimed_at)
);

-- 同じ会社に「担当中」か「結果不明」は1行だけ（2者が同時に来ても片方は負ける・結果不明は取り直せない）
create unique index if not exists kurashift_vendor_claims_one_active
  on public.kurashift_vendor_claims (list, vendor_id) where status in ('held', 'result_unknown');
create index if not exists kurashift_vendor_claims_vendor_idx
  on public.kurashift_vendor_claims (list, vendor_id, claimed_at desc);
create index if not exists kurashift_vendor_claims_open_idx
  on public.kurashift_vendor_claims (status, expires_at) where status in ('held', 'result_unknown');

alter table public.kurashift_vendor_claims enable row level security;
revoke all on table public.kurashift_vendor_claims from public, anon, authenticated, service_role;
grant select on table public.kurashift_vendor_claims to service_role;
revoke all on sequence public.kurashift_vendor_claims_id_seq from public, anon, authenticated, service_role;

-- ---------------------------------------------------------------- 送る直前の在庫（S9）
-- pending/discovered（--next と同じ）・precheck_sent_at と contacted_at が空・除外でない（skip/invalid でない・
-- 生存確認 fail でない）・メールかフォームで送れる・印なし（送信系の印も、まだ反映していない印も無い）・担当中/結果不明でない。
-- 同一問合せ先・同一ドメインの重複ガードは従来どおり jarvis_kurashift_mgmt_vendor_list.py --next 側。
create or replace view public.kurashift_vendor_send_inventory
with (security_invoker = true) as
select v.id as vendor_id, v.name, v.area, v.channel, v.contact_url, v.contact_email, v.url,
       v.property_lane, v.status
from public.kurashift_re_mgmt_vendors v
where coalesce(v.status, 'pending') in ('pending', 'discovered')
  and v.precheck_sent_at is null
  and v.contacted_at is null
  and coalesce(v.alive_status, 'unknown') <> 'fail'
  and coalesce(v.channel, '') in ('email', 'web_form')
  and not exists (
    select 1 from public.kurashift_vendor_marks m
    where m.list = 'mgmt' and m.vendor_id = v.id
      and (m.status in ('contacted', 'replied', 'skip', 'invalid')
           or (m.applied_at is null and m.apply_error is null))
  )
  and not exists (
    select 1 from public.kurashift_vendor_claims c
    where c.list = 'mgmt' and c.vendor_id = v.id and c.status in ('held', 'result_unknown')
  );
revoke all on public.kurashift_vendor_send_inventory from public, anon, authenticated, service_role;
grant select on public.kurashift_vendor_send_inventory to service_role;

-- 1社がいま在庫にいるか（担当を取る時の再確認。担当の行は見ない＝取り合いは索引で決める）
create or replace function kurashift_private.vendor_sendable(p_vendor_id text)
returns text
language sql
stable
security definer
set search_path = ''
as $$
  select case
    when v.id is null then 'vendor_not_found'
    when coalesce(v.status, 'pending') not in ('pending', 'discovered') then 'not_pending'
    when v.precheck_sent_at is not null or v.contacted_at is not null then 'already_sent'
    when coalesce(v.alive_status, 'unknown') = 'fail' then 'excluded'
    when coalesce(v.channel, '') not in ('email', 'web_form') then 'excluded'
    when exists (
      select 1 from public.kurashift_vendor_marks m
      where m.list = 'mgmt' and m.vendor_id = v.id
        and (m.status in ('contacted', 'replied', 'skip', 'invalid')
             or (m.applied_at is null and m.apply_error is null))
    ) then 'has_mark'
    else 'ok'
  end
  from (select p_vendor_id as want) w
  left join public.kurashift_re_mgmt_vendors v on v.id = w.want;
$$;
revoke all on function kurashift_private.vendor_sendable(text) from public, anon, authenticated;

-- ---------------------------------------------------------------- RPC: 在庫を見る
create or replace function public.vendor_send_inventory(p_limit integer default 50)
returns jsonb
language plpgsql
security definer
set search_path = public, pg_temp
as $$
declare
  me text := kurashift_private.vendor_claim_caller(null::text);
  r text := coalesce(nullif(current_setting('role', true), ''), 'none');
begin
  if me is null and r = 'anon' then
    return jsonb_build_object('ok', false, 'kind', 'not_authorized');
  end if;
  return jsonb_build_object('ok', true, 'items', coalesce((
    select jsonb_agg(to_jsonb(i) order by (i.channel = 'web_form'), i.vendor_id)
    from (select * from public.kurashift_vendor_send_inventory
          order by vendor_id limit greatest(1, least(coalesce(p_limit, 50), 200))) i
  ), '[]'::jsonb));
end;
$$;

-- ---------------------------------------------------------------- RPC: 担当を取る
create or replace function public.vendor_claim_take(
  p_vendor_id text,
  p_run_id text default null,
  p_ttl_minutes integer default 180,
  p_agent text default null,
  p_source text default null,
  p_is_test boolean default false
) returns jsonb
language plpgsql
security definer
set search_path = public, pg_temp
as $$
declare
  me text := kurashift_private.vendor_claim_caller(p_agent);
  cur public.kurashift_vendor_claims;
  why text;
  new_id bigint;
  exp timestamptz;
begin
  if me is null then
    return jsonb_build_object('ok', false, 'kind', 'not_authorized');
  end if;
  if p_vendor_id is null or p_vendor_id !~ '^mgmt-' or length(p_vendor_id) > 120 then
    return jsonb_build_object('ok', false, 'kind', 'invalid_vendor_id');
  end if;
  if p_ttl_minutes is null or p_ttl_minutes < 10 or p_ttl_minutes > 720 then
    return jsonb_build_object('ok', false, 'kind', 'invalid_ttl');
  end if;

  -- 同じ会社の取り合いを1本ずつにする（部分ユニーク索引が最後の砦）
  perform pg_advisory_xact_lock(hashtext('kurashift_vendor_claims:mgmt:' || p_vendor_id));

  select * into cur from public.kurashift_vendor_claims
   where list = 'mgmt' and vendor_id = p_vendor_id and status in ('held', 'result_unknown')
   limit 1;
  if found then
    if cur.status = 'held' and cur.expires_at <= now() then
      -- 期限切れの担当は「結果不明」へ（送ったか分からないので在庫に戻さない）
      update public.kurashift_vendor_claims
         set status = 'result_unknown', outcome = 'expired_without_mark', finished_at = now()
       where id = cur.id;
      return jsonb_build_object('ok', false, 'kind', 'result_unknown',
        'holder', cur.holder, 'claim_id', cur.id);
    end if;
    return jsonb_build_object('ok', false, 'kind', cur.status,
      'holder', cur.holder, 'claim_id', cur.id, 'expires_at', cur.expires_at);
  end if;

  why := kurashift_private.vendor_sendable(p_vendor_id);
  -- 試験だけは業者表に無い架空 ID（mgmt-zztest-）を許す。本番の会社は在庫の条件どおり。
  if why <> 'ok' and not (why = 'vendor_not_found' and coalesce(p_is_test, false)
                          and p_vendor_id like 'mgmt-zztest-%') then
    return jsonb_build_object('ok', false, 'kind', why);
  end if;

  exp := now() + make_interval(mins => p_ttl_minutes);
  insert into public.kurashift_vendor_claims
    (list, vendor_id, holder, status, run_id, expires_at, source, is_test)
  values
    ('mgmt', p_vendor_id, me, 'held', p_run_id, exp, p_source, coalesce(p_is_test, false))
  returning id into new_id;

  return jsonb_build_object('ok', true, 'claim_id', new_id, 'holder', me, 'expires_at', exp);
exception when unique_violation then
  return jsonb_build_object('ok', false, 'kind', 'held');
end;
$$;

-- ---------------------------------------------------------------- RPC: 担当を返す（送っていない時だけ・期限内だけ）
create or replace function public.vendor_claim_release(
  p_claim_id bigint,
  p_note text default null,
  p_agent text default null
) returns jsonb
language plpgsql
security definer
set search_path = public, pg_temp
as $$
declare
  me text := kurashift_private.vendor_claim_caller(p_agent);
  n integer;
begin
  if me is null then
    return jsonb_build_object('ok', false, 'kind', 'not_authorized');
  end if;
  update public.kurashift_vendor_claims
     set status = 'released', outcome = 'not_sent', finished_at = now(), note = left(p_note, 500)
   where id = p_claim_id and holder = me and status = 'held' and expires_at > now();
  get diagnostics n = row_count;
  if n = 0 then
    return jsonb_build_object('ok', false, 'kind', 'not_holder_or_expired');
  end if;
  return jsonb_build_object('ok', true, 'released', n);
end;
$$;

-- ---------------------------------------------------------------- RPC: 印を足す
-- contacted / result_unknown は自分の担当（held、または期限切れ・結果不明になった自分の担当）が要る。
-- replied / skip / invalid は担当なしでも足せる（返信や除外の記録。送信はしない）。
-- result_unknown 以外は kurashift_vendor_marks へ1行足し、--apply-marks の規則で業者表へ反映される。
create or replace function public.vendor_mark_add(
  p_vendor_id text,
  p_status text,
  p_claim_id bigint default null,
  p_note text default '',
  p_extra jsonb default '{}'::jsonb,
  p_agent text default null
) returns jsonb
language plpgsql
security definer
set search_path = public, pg_temp
as $$
declare
  me text := kurashift_private.vendor_claim_caller(p_agent);
  st text := lower(coalesce(p_status, ''));
  c public.kurashift_vendor_claims;
  mid uuid;
begin
  if me is null then
    return jsonb_build_object('ok', false, 'kind', 'not_authorized');
  end if;
  if st not in ('contacted', 'replied', 'skip', 'invalid', 'result_unknown') then
    return jsonb_build_object('ok', false, 'kind', 'invalid_status');
  end if;
  if p_vendor_id is null or p_vendor_id !~ '^mgmt-' then
    return jsonb_build_object('ok', false, 'kind', 'invalid_vendor_id');
  end if;
  if p_extra is null or jsonb_typeof(p_extra) <> 'object' then
    return jsonb_build_object('ok', false, 'kind', 'invalid_extra');
  end if;

  if p_claim_id is not null then
    select * into c from public.kurashift_vendor_claims where id = p_claim_id for update;
    if not found or c.holder <> me or c.vendor_id <> p_vendor_id or c.list <> 'mgmt' then
      return jsonb_build_object('ok', false, 'kind', 'claim_mismatch');
    end if;
    if c.status not in ('held', 'result_unknown') then
      return jsonb_build_object('ok', false, 'kind', 'claim_closed', 'status', c.status);
    end if;
  elsif st in ('contacted', 'result_unknown') then
    return jsonb_build_object('ok', false, 'kind', 'claim_required');
  end if;

  if st = 'result_unknown' then
    -- 印の表には入れない（反映側の規則を変えない）。担当を隔離するだけ。
    update public.kurashift_vendor_claims
       set status = 'result_unknown', outcome = 'result_unknown', finished_at = now(),
           note = left(nullif(p_note, ''), 500)
     where id = c.id;
    return jsonb_build_object('ok', true, 'kind', 'quarantined', 'claim_id', c.id);
  end if;

  insert into public.kurashift_vendor_marks (list, vendor_id, status, note, extra, source)
  values ('mgmt', p_vendor_id, st, coalesce(p_note, ''), p_extra,
          case when me = 'matsuno' then 'manual' else me end)
  returning id into mid;

  if c.id is not null then
    update public.kurashift_vendor_claims
       set status = 'done', outcome = st, mark_id = mid, finished_at = now()
     where id = c.id;
  end if;
  return jsonb_build_object('ok', true, 'mark_id', mid, 'claim_id', c.id);
exception when check_violation then
  return jsonb_build_object('ok', false, 'kind', 'invalid_value');
end;
$$;

-- ---------------------------------------------------------------- RPC（service_role だけ）: 結果不明を片付ける
-- 証跡（送信箱・フォームの控え）を見た人が使う。not_sent → 在庫に戻る／sent → contacted の印を足す（source=orca）。
create or replace function public.vendor_claim_resolve(
  p_claim_id bigint,
  p_outcome text,
  p_note text default null
) returns jsonb
language plpgsql
security definer
set search_path = public, pg_temp
as $$
declare
  c public.kurashift_vendor_claims;
  mid uuid;
begin
  if p_outcome not in ('not_sent', 'sent') then
    return jsonb_build_object('ok', false, 'kind', 'invalid_outcome');
  end if;
  select * into c from public.kurashift_vendor_claims where id = p_claim_id for update;
  if not found or not (c.status = 'result_unknown' or (c.status = 'held' and c.expires_at <= now())) then
    return jsonb_build_object('ok', false, 'kind', 'not_unknown');
  end if;
  if p_outcome = 'sent' then
    insert into public.kurashift_vendor_marks (list, vendor_id, status, note, source)
    values (c.list, c.vendor_id, 'contacted', coalesce(p_note, ''), 'orca')
    returning id into mid;
  end if;
  update public.kurashift_vendor_claims
     set status = 'resolved', outcome = 'resolved_' || p_outcome, mark_id = coalesce(mid, mark_id),
         finished_at = now(), note = left(coalesce(p_note, note), 500)
   where id = c.id;
  return jsonb_build_object('ok', true, 'claim_id', c.id, 'mark_id', mid);
end;
$$;

-- ---------------------------------------------------------------- RPC（service_role だけ）: 試験行の片付け
-- is_test かつ架空 ID（mgmt-zztest-）の担当と試験用の鍵だけ消す。本番の会社の行には触らない。
create or replace function public.vendor_claims_purge_test()
returns jsonb
language plpgsql
security definer
set search_path = public, pg_temp
as $$
declare
  n_claims integer;
  n_tokens integer;
begin
  delete from public.kurashift_vendor_claims where is_test and vendor_id like 'mgmt-zztest-%';
  get diagnostics n_claims = row_count;
  delete from kurashift_private.vendor_claim_tokens where is_test;
  get diagnostics n_tokens = row_count;
  return jsonb_build_object('ok', true, 'claims', n_claims, 'tokens', n_tokens);
end;
$$;

-- ---------------------------------------------------------------- 呼べる者
revoke all on function public.vendor_send_inventory(integer) from public, anon, authenticated;
revoke all on function public.vendor_claim_take(text, text, integer, text, text, boolean) from public, anon, authenticated;
revoke all on function public.vendor_claim_release(bigint, text, text) from public, anon, authenticated;
revoke all on function public.vendor_mark_add(text, text, bigint, text, jsonb, text) from public, anon, authenticated;
revoke all on function public.vendor_claim_resolve(bigint, text, text) from public, anon, authenticated;
revoke all on function public.vendor_claims_purge_test() from public, anon, authenticated;
-- ホーク・番頭（anon＋各自の x-claim-token）と service_role
grant execute on function public.vendor_send_inventory(integer) to anon, service_role;
grant execute on function public.vendor_claim_take(text, text, integer, text, text, boolean) to anon, service_role;
grant execute on function public.vendor_claim_release(bigint, text, text) to anon, service_role;
grant execute on function public.vendor_mark_add(text, text, bigint, text, jsonb, text) to anon, service_role;
-- 人の片付けと試験の片付けは service_role だけ
grant execute on function public.vendor_claim_resolve(bigint, text, text) to service_role;
grant execute on function public.vendor_claims_purge_test() to service_role;

comment on table public.kurashift_vendor_claims is
  'S9 per-vendor send claim (hawk/banto/orca). One held-or-result_unknown row per (list, vendor_id). Written only via vendor_claim_* / vendor_mark_add RPCs.';
comment on view public.kurashift_vendor_send_inventory is
  'S9 send inventory: pending, precheck_sent_at empty, no marks, not excluded, not claimed. Same for hawk and banto.';
