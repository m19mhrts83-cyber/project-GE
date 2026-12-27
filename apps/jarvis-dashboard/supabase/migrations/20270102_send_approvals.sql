-- 送信の承認（アイテム709・2026-12-28）
-- jarvis-dashboard PJ
--
-- 1行 = 外へ送る物1件の承認の依頼。ボットが作り、松野さんがページで「送信する」を押す。
-- この表・関数は「押した」までを扱う。実際に送るのは、押された後に担当（claim → finish）。
--
-- DB で守ること（アプリ側の書き間違いや service_role でも崩れない）:
--   1. waiting → pressed は本人（private.app_is_owner()）のログインだけ。ボット用アカウント・service_role では押せない
--   2. 送る中身（題・宛先・本文・写真など）は、作った後に変えられない。直す時は取り消して作り直す
--   3. 押せるのは期限内に1回だけ。押した記録と判断ログ（owner_decisions）は同じ取引で残る
--   4. 送り始められる（claim）のは1人だけ・押してから24時間以内
-- 前提: 20261129_app_members_a_table.sql（private.app_is_owner）・owner_decisions

create table if not exists public.send_approvals (
  id text primary key check (id ~ '^sa-[0-9a-f]{16}$'),
  item text,                                -- Orca のアイテム番号
  requested_by text not null check (char_length(requested_by) between 1 and 60),
  channel text not null check (channel in ('form', 'mail', 'chat', 'other')),
  title text not null check (char_length(title) between 1 and 200),
  destination text not null check (char_length(destination) between 1 and 500),
  body text not null check (char_length(btrim(body)) between 1 and 100000),
  images jsonb not null default '[]'::jsonb check (jsonb_typeof(images) = 'array'),
  attention text,                           -- 要点・注意（本文の後に出す）
  thread_url text,
  state text not null default 'waiting' check (state in (
    'waiting', 'pressed', 'sending', 'sent', 'failed', 'unknown', 'cancelled', 'expired'
  )),
  created_at timestamptz not null default now(),
  expires_at timestamptz not null,
  pressed_at timestamptz,
  pressed_by uuid,
  notified_at timestamptz,                  -- 大佐への知らせ（webhook）が通った時刻
  claimed_at timestamptz,
  claimed_by text,
  finished_at timestamptz,
  result_note text                          -- 送った結果・取り消しの理由
);
create index if not exists send_approvals_state_idx on public.send_approvals (state, created_at);

alter table public.send_approvals enable row level security;
revoke all on table public.send_approvals from public, anon, authenticated, service_role;
grant select, insert, update on table public.send_approvals to service_role;

create or replace function public.send_approvals_guard_fn()
returns trigger language plpgsql
set search_path = ''
as $$
begin
  if tg_op = 'INSERT' then
    if new.state <> 'waiting' or new.pressed_at is not null or new.pressed_by is not null then
      raise exception 'send_approvals: new row must be waiting';
    end if;
    new.created_at := now();
    if new.expires_at <= now() or new.expires_at > now() + interval '14 days' then
      raise exception 'send_approvals: expires_at out of range';
    end if;
    return new;
  end if;

  if (new.id, new.item, new.requested_by, new.channel, new.title, new.destination, new.body, new.attention, new.thread_url, new.created_at, new.expires_at)
     is distinct from
     (old.id, old.item, old.requested_by, old.channel, old.title, old.destination, old.body, old.attention, old.thread_url, old.created_at, old.expires_at) then
    raise exception 'send_approvals: content is immutable';
  end if;
  -- 写真は、終わった後に消す（空にする）ことだけできる
  if new.images is distinct from old.images
     and not (new.images = '[]'::jsonb and new.state in ('sent', 'failed', 'unknown', 'cancelled', 'expired')) then
    raise exception 'send_approvals: images are immutable';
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
      return new;
    elsif old.state = 'pressed' and new.state = 'sending' then
      if old.pressed_at <= now() - interval '24 hours' then
        raise exception 'send_approvals: press is too old';
      end if;
    elsif not (
      (old.state = 'waiting' and new.state in ('cancelled', 'expired'))
      or (old.state = 'pressed' and new.state in ('cancelled', 'expired'))
      or (old.state = 'sending' and new.state in ('sent', 'failed', 'unknown'))
      or (old.state = 'unknown' and new.state in ('sent', 'failed'))
    ) then
      raise exception 'send_approvals: bad transition % -> %', old.state, new.state;
    end if;
  end if;
  if (new.pressed_at, new.pressed_by) is distinct from (old.pressed_at, old.pressed_by) then
    raise exception 'send_approvals: press record is immutable';
  end if;
  return new;
end;
$$;
revoke all on function public.send_approvals_guard_fn() from public, anon, authenticated;

drop trigger if exists send_approvals_guard on public.send_approvals;
create trigger send_approvals_guard before insert or update on public.send_approvals
  for each row execute function public.send_approvals_guard_fn();

-- いまログインしている人が誰か: owner / bot / none（ページでボタンを出すかどうか）
create or replace function public.send_approval_viewer()
returns text language sql stable security definer
set search_path = ''
as $$
  select case
    when private.app_is_owner() then 'owner'
    when private.app_is_member() then 'bot'
    else 'none' end;
$$;
revoke all on function public.send_approval_viewer() from public, anon, service_role;
grant execute on function public.send_approval_viewer() to authenticated;

-- 「送信する」を押す。1回だけ効く。判断ログも同じ取引で残す（ログが書けなければ押した事にもしない）
create or replace function public.send_approval_press(p_id text)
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
    where id = p_id and state = 'waiting' and expires_at > now()
    returning * into r;
  if not found then
    select * into r from public.send_approvals where id = p_id;
    if not found then
      return jsonb_build_object('ok', false, 'reason', 'not_found');
    end if;
    return jsonb_build_object('ok', false, 'reason', case when r.state = 'waiting' then 'expired' else 'already' end);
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
  );
  return jsonb_build_object('ok', true, 'id', r.id, 'item', r.item, 'requested_by', r.requested_by, 'pressed_at', r.pressed_at);
end;
$$;
revoke all on function public.send_approval_press(text) from public, anon, service_role;
grant execute on function public.send_approval_press(text) to authenticated;

comment on table public.send_approvals is
  '送信の承認（アイテム709）。waiting→pressed は本人のログインだけ（トリガーで強制）。中身は作った後に変えられない。';
