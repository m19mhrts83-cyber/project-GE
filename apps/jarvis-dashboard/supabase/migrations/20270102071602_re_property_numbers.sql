-- ミッション013 物件番号 DDL v3（案・本番には当てていない）。v2 からの直し：①つなぎの見張りが deal_id・is_test も見る／テストの行へのつなぎ直しは取引ごと取り消す ②番号の桁（4桁未満だけゼロ埋め）と、数字の部分の全体での一意
-- 1つの取引で当てる。表・連番・関数は作ったその取引の中で RLS を有効にし、anon・authenticated（と public）の権限を外す。
-- 本番の既定の権限（pg_default_acl）は、public に作った表・連番・関数へ anon・authenticated にも全部を付けるので、外し忘れると窓が開く。
begin;

-- 0) 既存の制約の差し替え（re_property_deal_links.link_kind に about を足す）
alter table public.re_property_deal_links drop constraint re_property_deal_links_link_kind_check;
alter table public.re_property_deal_links add constraint re_property_deal_links_link_kind_check
  check (link_kind in ('source','duplicate_mail','about'));

-- 1) 番号の控え表と連番（連番は戻さない。控え表の行は消さない＝番号を使い回さない）
create sequence public.re_property_no_seq;
create table public.re_property_no_ledger (
  property_no text primary key check (property_no ~ '^(SU|HM|KB|RK|AH|KD|GY|XX)-[0-9]{4,}$'),
  seq_no bigint not null unique check (seq_no > 0),          -- 数字の部分。英字をまたいで全体で一意（取り消した番号も残るので再発行しない）
  check (substring(property_no from 4) = case when seq_no < 1000 then lpad(seq_no::text, 4, '0') else seq_no::text end),   -- 4桁未満だけゼロ埋め（10000 を縮めない）
  issued_at timestamptz not null default now(),
  batch_id text not null,
  state text not null default 'issued' check (state in ('issued','void')),
  first_property_id uuid unique,
  voided_at timestamptz, voided_batch text
);
alter table public.re_properties
  add column property_no text unique references public.re_property_no_ledger(property_no),
  add column batch_id text;

create function public.re_property_no_text(p_prefix text, p_seq bigint) returns text
language sql immutable set search_path = '' as $$
  select p_prefix || '-' || case when p_seq < 1000 then lpad(p_seq::text, 4, '0') else p_seq::text end
$$;
create function public.re_property_issue_no(p_prefix text, p_batch text) returns text
language plpgsql security invoker set search_path = '' as $$
declare k bigint; n text;
begin
  k := nextval('public.re_property_no_seq');
  n := public.re_property_no_text(p_prefix, k);
  insert into public.re_property_no_ledger(property_no, seq_no, batch_id) values (n, k, p_batch);
  return n;
end $$;

create function public.re_property_no_guard() returns trigger
language plpgsql security invoker set search_path = '' as $$
begin
  if new.property_no is null then return new; end if;
  if tg_op = 'UPDATE' and old.property_no is not distinct from new.property_no then return new; end if;
  update public.re_property_no_ledger set first_property_id = new.property_id
   where property_no = new.property_no and state = 'issued' and (first_property_id is null or first_property_id = new.property_id);
  if not found then
    raise exception using errcode = '23514', message = '番号は控え表で issued のまま、1つの物件に1回だけ使える: ' || new.property_no;
  end if;
  return new;
end $$;
create trigger re_properties_no_guard before insert or update of property_no on public.re_properties
  for each row execute function public.re_property_no_guard();

-- 2) つなぎ：戻し用の印・切り離しの印・部分の一意（有効な本番のつなぎは 1 deal に1本）
alter table public.re_property_deal_links
  add column batch_id text, add column closed_at timestamptz, add column closed_batch text;
create unique index re_property_deal_links_one_open on public.re_property_deal_links(deal_id)
  where closed_at is null and not is_test;
-- unique (property_id, deal_id) は今のまま。つなぎ直しは閉じた行を開け直す（re_property_move）

-- 3) 新しい4表
create table public.re_property_link_log (
  id bigserial primary key, batch_id text not null,
  link_id bigint not null references public.re_property_deal_links(id) on delete cascade,
  action text not null check (action in ('open','close','reopen')),
  prev_closed_at timestamptz, prev_closed_batch text, at timestamptz not null default clock_timestamp()
);
create table public.re_property_aliases (
  id bigserial primary key, kind text not null check (kind in ('kamiooya','portal','gmail_id')), value text not null,
  deal_id uuid not null references public.kurashift_re_deals(id), batch_id text not null,
  created_at timestamptz not null default now(), unique (kind, value, deal_id)
);
create index re_property_aliases_kv on public.re_property_aliases(kind, value);
create table public.re_property_relations (
  id bigserial primary key,
  property_a uuid not null references public.re_properties(property_id), property_b uuid not null references public.re_properties(property_id),
  kind text not null check (kind in ('related_candidate')), status text not null, note text, batch_id text not null,
  check (property_a <> property_b), unique (property_a, property_b, kind)
);
create table public.re_property_holds (
  deal_id uuid primary key references public.kurashift_re_deals(id),
  reason text not null check (reason in ('not_property','multi_property_mail','missing_required','twin_unverified')),
  resend_hold boolean not null default false,       -- 再送の保留（表に出すだけ。送る道具は止めない）
  batch_id text not null, note text, created_at timestamptz not null default now()
);

-- 4) 保留と有効なつなぎを重ねない（deal ごとに取引の鍵を取ってから、もう一方の表を見る）
create function public.re_property_deal_guard() returns trigger
language plpgsql security invoker set search_path = '' as $$
begin
  perform pg_advisory_xact_lock(hashtextextended('re_property_deal:' || new.deal_id::text, 0));
  if tg_table_name = 're_property_holds' then
    if exists (select 1 from public.re_property_deal_links l where l.deal_id = new.deal_id and l.closed_at is null and not l.is_test) then
      raise exception using errcode = '23P01', message = '有効なつなぎがある行は保留にできない: ' || new.deal_id;
    end if;
  elsif new.closed_at is null and not new.is_test then   -- 有効な本番のつなぎになる時（新しく入る・開け直す・deal_id が変わる・テストから本番に変わる）
    if tg_op = 'UPDATE' and old.deal_id <> new.deal_id then
      perform pg_advisory_xact_lock(hashtextextended('re_property_deal:' || old.deal_id::text, 0));
    end if;
    if exists (select 1 from public.re_property_holds h where h.deal_id = new.deal_id) then
      raise exception using errcode = '23P01', message = '保留の行はつなげない: ' || new.deal_id;
    end if;
  end if;
  return new;
end $$;
create trigger re_property_deal_links_guard before insert or update of closed_at, deal_id, is_test on public.re_property_deal_links
  for each row execute function public.re_property_deal_guard();
create trigger re_property_holds_guard before insert or update of deal_id on public.re_property_holds
  for each row execute function public.re_property_deal_guard();

-- 5) 切り離し＋つなぎ直しを1つの取引で（関数1回＝1取引。途中で失敗すれば両方とも戻る）
create function public.re_property_move(p_deal uuid, p_to uuid, p_kind text, p_batch text) returns text
language plpgsql security invoker set search_path = '' as $$
declare cur record; ex record;
begin
  perform pg_advisory_xact_lock(hashtextextended('re_property_deal:' || p_deal::text, 0));
  for cur in update public.re_property_deal_links set closed_at = clock_timestamp(), closed_batch = p_batch
              where deal_id = p_deal and closed_at is null and not is_test returning id loop
    insert into public.re_property_link_log(batch_id, link_id, action) values (p_batch, cur.id, 'close');
  end loop;
  if p_to is null then return 'detached'; end if;
  if exists (select 1 from public.re_properties p where p.property_id = p_to and p.is_test) then
    raise exception using errcode = '23514', message = 'つなぎ直しの先がテストの物件。取引ごと取り消す: ' || p_to;
  end if;
  select id, closed_at, closed_batch, is_test into ex from public.re_property_deal_links where property_id = p_to and deal_id = p_deal;
  if found and ex.is_test then
    raise exception using errcode = '23514', message = 'つなぎ直しの先がテストのつなぎ。取引ごと取り消す: ' || ex.id;
  end if;
  if found then
    update public.re_property_deal_links set closed_at = null, closed_batch = null where id = ex.id;
    insert into public.re_property_link_log(batch_id, link_id, action, prev_closed_at, prev_closed_batch) values (p_batch, ex.id, 'reopen', ex.closed_at, ex.closed_batch);
    return 'reopen';
  end if;
  insert into public.re_property_deal_links(property_id, deal_id, link_kind, batch_id) values (p_to, p_deal, p_kind, p_batch) returning id, null::timestamptz as closed_at, null::text as closed_batch, false as is_test into ex;
  insert into public.re_property_link_log(batch_id, link_id, action) values (p_batch, ex.id, 'open');
  return 'open';
end $$;

-- 6) batch を戻す（新しい順だけ。番号は控え表に void で残す）
create function public.re_property_rollback_batch(p_batch text) returns integer
language plpgsql security invoker set search_path = '' as $$
declare later int; x record; n int := 0;
begin
  select count(*) into later from public.re_property_link_log l
   where l.batch_id <> p_batch and l.id > (select max(id) from public.re_property_link_log where batch_id = p_batch);   -- つなぎの操作が無い batch は null で 0 件
  if later > 0 then raise exception using errcode = 'P0001', message = '後の batch が残っている。新しい順に戻すこと'; end if;
  for x in select * from public.re_property_link_log where batch_id = p_batch order by id desc loop
    if x.action = 'open' then delete from public.re_property_deal_links where id = x.link_id;
    else update public.re_property_deal_links set closed_at = x.prev_closed_at, closed_batch = x.prev_closed_batch where id = x.link_id; end if;
    n := n + 1;
  end loop;
  delete from public.re_property_link_log where batch_id = p_batch;
  delete from public.re_property_relations where batch_id = p_batch;
  delete from public.re_property_aliases where batch_id = p_batch;
  delete from public.re_property_holds where batch_id = p_batch;
  update public.re_property_no_ledger set state = 'void', voided_at = now(), voided_batch = p_batch
   where property_no in (select property_no from public.re_properties where batch_id = p_batch and property_no is not null);
  delete from public.re_properties where batch_id = p_batch;
  return n;
end $$;

-- 7) 画面に要る表示（service_role だけが読む・security_invoker。今の v_re_prop_latest と同じ形）
create view public.v_re_property_numbers with (security_invoker = true) as
  select p.property_no, p.property_id, p.address_raw, p.property_type,
         (select count(*) from public.re_property_deal_links l where l.property_id = p.property_id and l.closed_at is null and not l.is_test) as open_links
    from public.re_properties p where p.property_no is not null;

-- 8) 権限（作ったこの取引の中で。既存の re_properties・re_property_deal_links と同じ：RLS あり・ポリシー無し・service_role だけ）
alter table public.re_property_no_ledger enable row level security;
alter table public.re_property_link_log  enable row level security;
alter table public.re_property_aliases   enable row level security;
alter table public.re_property_relations enable row level security;
alter table public.re_property_holds     enable row level security;
revoke all on table public.re_property_no_ledger, public.re_property_link_log, public.re_property_aliases,
  public.re_property_relations, public.re_property_holds, public.v_re_property_numbers from public, anon, authenticated, service_role;
revoke all on sequence public.re_property_no_seq, public.re_property_link_log_id_seq, public.re_property_aliases_id_seq,
  public.re_property_relations_id_seq from public, anon, authenticated, service_role;
revoke all on function public.re_property_issue_no(text, text), public.re_property_no_text(text, bigint), public.re_property_no_guard(), public.re_property_deal_guard(),
  public.re_property_move(uuid, uuid, text, text), public.re_property_rollback_batch(text) from public, anon, authenticated, service_role;
grant select, insert, update on table public.re_property_no_ledger to service_role;            -- 消せない（使い回さない）
grant select, insert, delete on table public.re_property_link_log to service_role;
grant select, insert, delete on table public.re_property_aliases to service_role;
grant select, insert, update, delete on table public.re_property_relations, public.re_property_holds to service_role;
grant select on table public.v_re_property_numbers to service_role;
grant usage on sequence public.re_property_no_seq, public.re_property_link_log_id_seq, public.re_property_aliases_id_seq,
  public.re_property_relations_id_seq to service_role;                                          -- setval（UPDATE）は付けない
grant execute on function public.re_property_issue_no(text, text), public.re_property_no_text(text, bigint), public.re_property_move(uuid, uuid, text, text),
  public.re_property_rollback_batch(text) to service_role;
-- 既存のつなぎ表の切り離し・開け直しには service_role の update が要る。本番の実際の権限（1/1 に読んだ relacl）は service_role=arwdDxtm で付いているので足さない
-- 既存の連番の穴を塞ぐ（今は anon・authenticated に usage・select・update が付いている）
revoke all on sequence public.re_property_deal_links_id_seq, public.re_property_observations_obs_id_seq from public, anon, authenticated;

commit;
