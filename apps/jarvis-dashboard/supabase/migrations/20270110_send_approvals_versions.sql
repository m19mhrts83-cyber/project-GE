-- 送信の承認に、案件・版・メールの機械欄・中身の印・送信の証拠を足す（アイテム835・2026-12-31）
-- jarvis-dashboard PJ。前提: 20270102_send_approvals.sql。戻す時: rollback/20270110_send_approvals_versions_revert.sql
--
-- DB で守ること（20270102 の1〜4に足す分）:
--   5. 同じ案件（case_key）で生きている行は1つだけ。新しい版を作ると、待ちの古い版は superseded になり押せない
--      押された・送っている・送れたか不明（pressed / sending / unknown）の間と、送った後（sent）は、新しい版を作れない
--   6. 中身の印（content_hash）は DB が作る。メールは、画面に出ていた印と同じ時だけ押せる
--      送り始める時（pressed → sending）にもう一度計算し、押された印と違えば断る
--   7. メールの行は、送信済みを読み戻した id（evidence.gmail_message_id）が無いと sent にできない
-- 既にある行には何も書かない（新しい列は空のまま）。case_key・mail が空の行の押し方・送り方は前と同じ。

begin;
set local lock_timeout = '5s';

alter table public.send_approvals
  add column if not exists case_key text,          -- 案件の鍵。返信は mid:<元のメールの Message-ID>
  add column if not exists version integer not null default 1,
  add column if not exists supersedes text,        -- 1つ前の版の id
  add column if not exists mail jsonb,             -- 送る時に使う機械欄（下の検査を参照）
  add column if not exists content_hash text,      -- 中身の印（DB が入れる）
  add column if not exists pressed_hash text,      -- 押された時の印
  add column if not exists evidence jsonb;         -- 送信済みを読み戻した結果

alter table public.send_approvals drop constraint if exists send_approvals_state_check;
alter table public.send_approvals add constraint send_approvals_state_check check (state in (
  'waiting', 'pressed', 'sending', 'sent', 'failed', 'unknown', 'cancelled', 'expired', 'superseded'
));
alter table public.send_approvals drop constraint if exists send_approvals_case_key_check;
alter table public.send_approvals add constraint send_approvals_case_key_check
  check (case_key is null or char_length(case_key) between 1 and 1000);

create unique index if not exists send_approvals_case_version_uq
  on public.send_approvals (case_key, version) where case_key is not null;
create unique index if not exists send_approvals_case_live_uq
  on public.send_approvals (case_key)
  where case_key is not null and state in ('waiting', 'pressed', 'sending', 'unknown');

-- 印の材料の1項目。長さ（バイト）を付けて、項目の境目をずらせないようにする
create or replace function public.send_approval_fld(k text, v text)
returns text language sql immutable
set search_path = ''
as $$ select k || '=' || coalesce(octet_length(v)::text || ':' || v, '-') || E'\n' $$;

-- 中身の印。scripts/send_approval.py の content_hash と同じ並びにすること
create or replace function public.send_approval_hash(r public.send_approvals)
returns text language sql stable
set search_path = ''
as $$
  select encode(sha256(convert_to(
    E'send-approval/1\n'
    || public.send_approval_fld('id', r.id)
    || public.send_approval_fld('case_key', r.case_key)
    || public.send_approval_fld('version', r.version::text)
    || public.send_approval_fld('channel', r.channel)
    || public.send_approval_fld('title', r.title)
    || public.send_approval_fld('destination', r.destination)
    || public.send_approval_fld('body', r.body)
    || case when r.mail is null then '' else
         public.send_approval_fld('from_account', r.mail ->> 'from_account')
         || public.send_approval_fld('from', r.mail ->> 'from')
         || (select coalesce(string_agg(public.send_approval_fld(k.k, e.v), '' order by k.n, e.i), '')
               from (values (1, 'to'), (2, 'cc'), (3, 'bcc'), (4, 'references')) k(n, k)
               cross join lateral jsonb_array_elements_text(r.mail -> k.k) with ordinality e(v, i))
         || public.send_approval_fld('subject', r.mail ->> 'subject')
         || public.send_approval_fld('in_reply_to', r.mail ->> 'in_reply_to')
         || public.send_approval_fld('thread_id', r.mail ->> 'thread_id')
         || public.send_approval_fld('triage_id', r.mail ->> 'triage_id')
         || public.send_approval_fld('trial', r.mail ->> 'trial')
         || (select coalesce(string_agg(
                 public.send_approval_fld('att.name', a.v ->> 'name') || public.send_approval_fld('att.mime', a.v ->> 'mime')
                 || public.send_approval_fld('att.size', a.v ->> 'size') || public.send_approval_fld('att.sha256', a.v ->> 'sha256')
                 || public.send_approval_fld('att.source', a.v ->> 'source') || public.send_approval_fld('att.ref', a.v ->> 'ref'),
                 '' order by a.i), '')
               from jsonb_array_elements(r.mail -> 'attachments') with ordinality a(v, i))
       end
  , 'UTF8')), 'hex')
$$;

-- 機械欄の検査。だめな時は理由、よい時は null
create or replace function public.send_approval_mail_error(m jsonb)
returns text language plpgsql immutable
set search_path = ''
as $$
declare
  k text;
  s text;
  a jsonb;
  addr constant text := '^[^[:space:]@<>,;"]+@[^[:space:]@<>,;"]+\.[^[:space:]@<>,;"]+$';
  keys constant text[] := array['from_account','from','to','cc','bcc','subject','in_reply_to','references','thread_id','triage_id','trial','attachments'];
begin
  if jsonb_typeof(m) <> 'object' then return 'not an object'; end if;
  if not (m ?& keys) or (m - keys) <> '{}'::jsonb then return 'keys'; end if;
  if jsonb_typeof(m -> 'from_account') <> 'string' or m ->> 'from_account' not in ('estate', 'admin', 'm19m') then return 'from_account'; end if;
  if jsonb_typeof(m -> 'from') <> 'string' or m ->> 'from' !~ addr then return 'from'; end if;
  if jsonb_typeof(m -> 'trial') <> 'boolean' then return 'trial'; end if;
  foreach k in array array['to', 'cc', 'bcc', 'references', 'attachments'] loop
    if jsonb_typeof(m -> k) <> 'array' then return k; end if;
  end loop;
  if jsonb_array_length(m -> 'to') = 0 then return 'to is empty'; end if;
  foreach k in array array['to', 'cc', 'bcc'] loop
    for a in select v from jsonb_array_elements(m -> k) t(v) loop
      if jsonb_typeof(a) <> 'string' or a #>> '{}' !~ addr then return k; end if;
    end loop;
  end loop;
  for a in select v from jsonb_array_elements(m -> 'references') t(v) loop
    if jsonb_typeof(a) <> 'string' or a #>> '{}' !~ '^<[^<>[:space:]]+>$' then return 'references'; end if;
  end loop;
  if jsonb_typeof(m -> 'subject') <> 'string' or m ->> 'subject' !~ '[^[:space:]]' or m ->> 'subject' ~ '[[:cntrl:]]'
     or char_length(m ->> 'subject') > 500 then return 'subject'; end if;
  foreach k in array array['in_reply_to', 'thread_id', 'triage_id'] loop
    if jsonb_typeof(m -> k) not in ('string', 'null') then return k; end if;
    s := m ->> k;
    if s is not null and (s = '' or s ~ '[[:space:][:cntrl:]]') then return k; end if;
  end loop;
  if m ->> 'in_reply_to' is not null and m ->> 'in_reply_to' !~ '^<[^<>]+>$' then return 'in_reply_to'; end if;
  for a in select v from jsonb_array_elements(m -> 'attachments') t(v) loop
    if jsonb_typeof(a) <> 'object' then return 'attachments'; end if;
    if not (a ?& array['name','mime','size','sha256','source','ref'])
       or (a - array['name','mime','size','sha256','source','ref']) <> '{}'::jsonb
       or coalesce(a ->> 'name', '') !~ '[^[:space:]]' or a ->> 'name' ~ '[[:cntrl:]]'
       or coalesce(a ->> 'mime', '') !~ '^[A-Za-z0-9.+-]+/[A-Za-z0-9.+-]+$'
       or jsonb_typeof(a -> 'size') <> 'number' or a ->> 'size' !~ '^[0-9]+$'
       or coalesce(a ->> 'sha256', '') !~ '^[0-9a-f]{64}$'
       or coalesce(a ->> 'source', '') not in ('drive', 'file')
       or coalesce(a ->> 'ref', '') = '' then return 'attachments'; end if;
  end loop;
  -- 試しは宛先1つだけ。Cc・Bcc を付けられない
  if (m ->> 'trial')::boolean
     and (jsonb_array_length(m -> 'to') <> 1 or jsonb_array_length(m -> 'cc') <> 0 or jsonb_array_length(m -> 'bcc') <> 0) then
    return 'trial must have one recipient';
  end if;
  return null;
end;
$$;

revoke all on function public.send_approval_fld(text, text) from public, anon, authenticated;
revoke all on function public.send_approval_hash(public.send_approvals) from public, anon, authenticated;
revoke all on function public.send_approval_mail_error(jsonb) from public, anon, authenticated;
grant execute on function public.send_approval_fld(text, text) to service_role;
grant execute on function public.send_approval_hash(public.send_approvals) to service_role;
grant execute on function public.send_approval_mail_error(jsonb) to service_role;

create or replace function public.send_approvals_guard_fn()
returns trigger language plpgsql
set search_path = ''
as $$
declare
  prev public.send_approvals;
  err text;
begin
  if tg_op = 'INSERT' then
    if new.state <> 'waiting' or new.pressed_at is not null or new.pressed_by is not null
       or new.pressed_hash is not null or new.evidence is not null then
      raise exception 'send_approvals: new row must be waiting';
    end if;
    new.created_at := now();
    if new.expires_at <= now() or new.expires_at > now() + interval '14 days' then
      raise exception 'send_approvals: expires_at out of range';
    end if;

    if new.mail is not null then
      err := public.send_approval_mail_error(new.mail);
      if err is not null then
        raise exception 'send_approvals: bad mail fields (%)', err;
      end if;
      if new.channel <> 'mail' or new.case_key is null then
        raise exception 'send_approvals: mail fields need channel=mail and case_key';
      end if;
      -- 人が読む宛先は、機械の宛先から作る（2つがずれないように）
      select string_agg(v, ', ' order by i) into new.destination
        from jsonb_array_elements_text(new.mail -> 'to') with ordinality t(v, i);
    end if;

    new.version := 1;
    new.supersedes := null;
    if new.case_key is not null then
      perform pg_advisory_xact_lock(hashtextextended(new.case_key, 835));
      select * into prev from public.send_approvals
        where case_key = new.case_key order by version desc limit 1 for update;
      if found then
        if prev.state in ('pressed', 'sending', 'unknown', 'sent') then
          raise exception 'send_approvals: case is % (version %)', prev.state, prev.version;
        end if;
        if prev.state = 'waiting' then
          update public.send_approvals
            set state = 'superseded', images = '[]'::jsonb, finished_at = now(), result_note = '新しい版ができました'
            where id = prev.id;
        end if;
        new.version := prev.version + 1;
        new.supersedes := prev.id;
      end if;
    end if;
    new.content_hash := public.send_approval_hash(new);
    return new;
  end if;

  if (new.id, new.item, new.requested_by, new.channel, new.title, new.destination, new.body, new.attention, new.thread_url, new.created_at, new.expires_at,
      new.case_key, new.version, new.supersedes, new.mail, new.content_hash)
     is distinct from
     (old.id, old.item, old.requested_by, old.channel, old.title, old.destination, old.body, old.attention, old.thread_url, old.created_at, old.expires_at,
      old.case_key, old.version, old.supersedes, old.mail, old.content_hash) then
    raise exception 'send_approvals: content is immutable';
  end if;
  -- 写真は、終わった後に消す（空にする）ことだけできる
  if new.images is distinct from old.images
     and not (new.images = '[]'::jsonb and new.state in ('sent', 'failed', 'unknown', 'cancelled', 'expired', 'superseded')) then
    raise exception 'send_approvals: images are immutable';
  end if;
  -- 送信の証拠は、結果を残す時だけ書ける
  if new.evidence is distinct from old.evidence
     and not (new.state is distinct from old.state and new.state in ('sent', 'failed', 'unknown')) then
    raise exception 'send_approvals: evidence is immutable';
  end if;

  if new.state is distinct from old.state then
    if old.state = 'waiting' and new.state = 'pressed' then
      if private.app_is_owner() is not true then
        raise exception 'send_approvals: owner only';
      end if;
      if old.expires_at <= now() then
        raise exception 'send_approvals: expired';
      end if;
      new.pressed_at := now();
      new.pressed_by := (select auth.uid());
      new.pressed_hash := old.content_hash;
      return new;
    elsif old.state = 'pressed' and new.state = 'sending' then
      if old.pressed_at <= now() - interval '24 hours' then
        raise exception 'send_approvals: press is too old';
      end if;
      if old.content_hash is not null
         and (old.pressed_hash is distinct from old.content_hash or public.send_approval_hash(old) <> old.content_hash) then
        raise exception 'send_approvals: content differs from what was pressed';
      end if;
    elsif not (
      (old.state = 'waiting' and new.state in ('cancelled', 'expired', 'superseded'))
      or (old.state = 'pressed' and new.state in ('cancelled', 'expired'))
      or (old.state = 'sending' and new.state in ('sent', 'failed', 'unknown'))
      or (old.state = 'unknown' and new.state in ('sent', 'failed'))
    ) then
      raise exception 'send_approvals: bad transition % -> %', old.state, new.state;
    end if;
    if new.state = 'sent' and new.mail is not null and coalesce(new.evidence ->> 'gmail_message_id', '') = '' then
      raise exception 'send_approvals: sent mail needs evidence';
    end if;
  end if;
  if (new.pressed_at, new.pressed_by, new.pressed_hash) is distinct from (old.pressed_at, old.pressed_by, old.pressed_hash) then
    raise exception 'send_approvals: press record is immutable';
  end if;
  return new;
end;
$$;

-- 「送信する」を押す。p_hash は、押した画面に出ていた中身の印
create or replace function public.send_approval_press(p_id text, p_hash text)
returns jsonb language plpgsql security definer
set search_path = ''
as $$
declare
  r public.send_approvals;
begin
  if private.app_is_owner() is not true then
    return jsonb_build_object('ok', false, 'reason', 'not_owner');
  end if;
  update public.send_approvals set state = 'pressed'
    where id = p_id and state = 'waiting' and expires_at > now() and content_hash is not distinct from p_hash
    returning * into r;
  if not found then
    select * into r from public.send_approvals where id = p_id;
    if not found then
      return jsonb_build_object('ok', false, 'reason', 'not_found');
    end if;
    return jsonb_build_object('ok', false, 'reason', case
      when r.state = 'superseded' then 'superseded'
      when r.state <> 'waiting' then 'already'
      when r.expires_at <= now() then 'expired'
      else 'stale' end);
  end if;
  insert into public.owner_decisions
    (decided_at, surface, action, source, employee, target_type, target_id, channel, subject, ai_proposal, final_text, payload)
  values (
    r.pressed_at, 'send_approval', 'accept', 'dashboard', r.requested_by, 'send_approval', r.id, r.channel,
    left(r.title, 500), left(r.body, 4000), left(r.body, 8000),
    jsonb_build_object(
      'v', 1, 'idem_key', 'send_approval:' || r.id, 'outcome', 'take', 'scope', 'once',
      'source_detail', 'dashboard_send_approval', 'button', '送信する',
      'destination', r.destination, 'item', r.item, 'actor', r.pressed_by::text)
    || case when r.case_key is null then '{}'::jsonb
         else jsonb_build_object('case_key', r.case_key, 'version', r.version, 'content_hash', r.pressed_hash) end
  );
  return jsonb_build_object('ok', true, 'id', r.id, 'item', r.item, 'requested_by', r.requested_by, 'pressed_at', r.pressed_at);
end;
$$;
revoke all on function public.send_approval_press(text, text) from public, anon, service_role;
grant execute on function public.send_approval_press(text, text) to authenticated;

-- 前のページ（印を渡さない）からの押し方。メールの機械欄がある行は、印の付いた新しいページからだけ押せる
create or replace function public.send_approval_press(p_id text)
returns jsonb language plpgsql security definer
set search_path = ''
as $$
declare
  r public.send_approvals;
begin
  select * into r from public.send_approvals where id = p_id;
  if found and r.mail is not null and private.app_is_owner() is true then
    return jsonb_build_object('ok', false, 'reason', 'stale');
  end if;
  return public.send_approval_press(p_id, r.content_hash);
end;
$$;
revoke all on function public.send_approval_press(text) from public, anon, service_role;
grant execute on function public.send_approval_press(text) to authenticated;

commit;
