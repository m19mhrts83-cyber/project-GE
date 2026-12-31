-- 見回りが unknown にした送信を、手で戻せるのは30分たった後だけにする（アイテム835・2026-12-31 点検の直し）。
-- jarvis-dashboard PJ。前提: 20270112_send_right_release.sql。戻す時: rollback/20270113_send_right_wait_revert.sql
--
-- 防ぐこと: 送る処理が Gmail を呼ぶ直前に止まる（Mac が眠るなど）→ 見回りが unknown にする → 人が権利を戻す
--           → 起きた古い処理が送る。
-- 30分は、unknown になった時（DB の時刻）から数える。見回りも道具も同じ Mac で動くので、眠っていた時間は入らない。
-- 取った処理が自分で unknown にした物（sender_done）は、もう終わっているので待たない。
-- 送信済みを見つけて sent にするのは、いつでもできる。前からある行は変えない。

begin;
set local lock_timeout = '5s';

-- unknown にしたのが、取った処理自身なら true、見回りなら false
alter table public.send_rights add column if not exists sender_done boolean;

create or replace function public.send_approvals_claim_fn()
returns trigger language plpgsql
set search_path = ''
as $$
declare
  r public.send_rights;
  mine boolean := coalesce(current_setting('send_approvals.claim', true), '') is not distinct from old.claimed_by;
begin
  if old.mail is null then
    return new;
  end if;
  if old.state = 'pressed' and new.state = 'sending' and (coalesce(new.claimed_by, '') = '' or new.claimed_at is null) then
    raise exception 'send_approvals: claim needs claimed_by and claimed_at';
  end if;
  if old.state = 'unknown' and new.state = 'failed' and not mine then
    -- 手で戻す。取った処理が自分で unknown にした物（もう終わっている）か、unknown になって30分たった物だけ
    select * into r from public.send_rights where holder = old.id;
    if found and r.sender_done is not true and r.finished_at > now() - interval '30 minutes' then
      raise exception 'send_approvals: the sender may still be running (wait 30 minutes)';
    end if;
  end if;
  if old.state <> 'sending' then
    return new;
  end if;
  if (new.claimed_by, new.claimed_at) is distinct from (old.claimed_by, old.claimed_at) then
    raise exception 'send_approvals: claim is immutable';
  end if;
  if new.state is distinct from old.state
     and not mine
     and not (new.state = 'unknown' and coalesce(old.claimed_at < now() - interval '9 minutes', false)) then
    raise exception 'send_approvals: still sending (only the sender can finish)';
  end if;
  return new;
end;
$$;

create or replace function public.send_approvals_right_fn()
returns trigger language plpgsql security definer
set search_path = ''
as $$
declare
  st text;
begin
  if new.case_key is null then
    return null;
  end if;
  if tg_op = 'INSERT' then
    -- 直接の送信が、送っている・不明・送った後なら、版を作れない（案件の鍵は guard が取っている）
    select r.state into st from public.send_rights r where r.case_key = new.case_key and r.state <> 'released';
    if found then
      raise exception 'send_approvals: case is % (another route)', st;
    end if;
  elsif old.state = 'pressed' and new.state = 'sending' then
    insert into public.send_rights as r (case_key, holder, via, account, triage_id, state)
      values (new.case_key, new.id, 'send_approval', new.mail ->> 'from_account', new.mail ->> 'triage_id', 'sending')
      on conflict (case_key) do update
        set holder = excluded.holder, via = excluded.via, account = excluded.account, triage_id = excluded.triage_id,
            state = 'sending', evidence = null, note = null, taken_at = now(), finished_at = null
        where r.state = 'released';
    if not found then
      select r.state into st from public.send_rights r where r.case_key = new.case_key;
      raise exception 'send_approvals: case is % (another route)', st;
    end if;
  elsif old.state in ('sending', 'unknown') and new.state is distinct from old.state then
    update public.send_rights
      set state = case
            when new.state <> 'failed' then new.state
            when new.evidence ->> 'elsewhere' = 'sent' then 'sent'   -- この版は送っていないが、返信は出ている
            else 'released' end,
          sender_done = coalesce(current_setting('send_approvals.claim', true), '') is not distinct from new.claimed_by,
          evidence = new.evidence, note = new.result_note, finished_at = now()
      where case_key = new.case_key and holder = new.id;
  end if;
  return null;
end;
$$;

create or replace function public.send_right_finish(p_holder text, p_state text, p_evidence jsonb, p_note text)
returns boolean language plpgsql security definer
set search_path = ''
as $$
begin
  if p_holder !~ '^sd-' or p_state not in ('sent', 'unknown', 'released') then
    raise exception 'send_rights: bad finish';
  end if;
  if p_state = 'sent' and coalesce(p_evidence ->> 'gmail_message_id', '') = '' then
    raise exception 'send_rights: sent needs evidence';
  end if;
  update public.send_rights
    set state = p_state, evidence = coalesce(p_evidence, evidence), note = left(p_note, 500), sender_done = true, finished_at = now()
    where holder = p_holder and (state = 'sending' or (state = 'unknown' and p_state <> 'unknown'));
  return found;
end;
$$;

create or replace function public.send_right_resolve(p_holder text, p_state text, p_evidence jsonb, p_note text)
returns boolean language plpgsql security definer
set search_path = ''
as $$
begin
  if p_holder !~ '^sd-' or p_state not in ('sent', 'released') then
    raise exception 'send_rights: bad resolve';
  end if;
  if p_state = 'sent' and coalesce(p_evidence ->> 'gmail_message_id', '') = '' then
    raise exception 'send_rights: sent needs evidence';
  end if;
  if p_state = 'released' and exists (
    select 1 from public.send_rights
      where holder = p_holder and state = 'unknown' and sender_done is not true and finished_at > now() - interval '30 minutes') then
    raise exception 'send_rights: the sender may still be running (wait 30 minutes)';
  end if;
  update public.send_rights
    set state = p_state, evidence = coalesce(p_evidence, evidence), note = left(p_note, 500), finished_at = now()
    where holder = p_holder and state = 'unknown';
  return found;
end;
$$;

create or replace function public.send_right_stop_stuck()
returns integer language plpgsql security definer
set search_path = ''
as $$
declare
  n integer;
begin
  update public.send_rights
    set state = 'unknown', note = '途中で止まりました。送れたか確かめられていません', sender_done = false, finished_at = now()
    where state = 'sending' and holder ~ '^sd-' and taken_at < now() - interval '10 minutes';
  get diagnostics n = row_count;
  return n;
end;
$$;

commit;
