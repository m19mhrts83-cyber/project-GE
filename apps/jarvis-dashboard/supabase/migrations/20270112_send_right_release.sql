-- 送る権利を戻す条件を絞る（アイテム835・2026-12-31 点検の直し）。
-- jarvis-dashboard PJ。前提: 20270111_send_rights.sql。戻す時: rollback/20270112_send_right_release_revert.sql
--
-- 1. 送っている途中（sending）のメールを閉じられるのは、それを取った処理だけ。
--    取った処理は claimed_by に自分だけの印を入れ、send_approval_finish に同じ印を渡して閉じる。
--    ほかの人が書けるのは、9分以上たった物を unknown にすることだけ（見回りは10分で行う）。
--    手で failed にして権利を戻せるのは、unknown からだけになる。
-- 2. 送らなかった理由が「ほかの経路でもう返信が出ていた」なら、failed でも権利を戻さず sent にする
--    （evidence.elsewhere = 'sent'）。両方の経路が止まったままになる。
-- 3. 直接の送信（sd-）を手で決着させるのは、unknown からだけの別の関数（send_right_resolve）にする。
-- 機械欄（mail）の無い行の閉じ方と、前からある行は変えない。列も足さない。

begin;
set local lock_timeout = '5s';

create or replace function public.send_approvals_claim_fn()
returns trigger language plpgsql
set search_path = ''
as $$
begin
  if old.mail is null then
    return new;
  end if;
  if old.state = 'pressed' and new.state = 'sending' and (coalesce(new.claimed_by, '') = '' or new.claimed_at is null) then
    raise exception 'send_approvals: claim needs claimed_by and claimed_at';
  end if;
  if old.state <> 'sending' then
    return new;
  end if;
  if (new.claimed_by, new.claimed_at) is distinct from (old.claimed_by, old.claimed_at) then
    raise exception 'send_approvals: claim is immutable';
  end if;
  if new.state is distinct from old.state
     and coalesce(current_setting('send_approvals.claim', true), '') is distinct from old.claimed_by
     and not (new.state = 'unknown' and coalesce(old.claimed_at < now() - interval '9 minutes', false)) then
    raise exception 'send_approvals: still sending (only the sender can finish)';
  end if;
  return new;
end;
$$;
revoke all on function public.send_approvals_claim_fn() from public, anon, authenticated, service_role;
drop trigger if exists send_approvals_claim on public.send_approvals;
create trigger send_approvals_claim before update on public.send_approvals
  for each row execute function public.send_approvals_claim_fn();

-- 取った処理が、結果を残す。印が違えば 0 件（false）
create or replace function public.send_approval_finish(p_id text, p_claim text, p_state text, p_note text, p_evidence jsonb)
returns boolean language plpgsql security definer
set search_path = ''
as $$
declare
  done boolean;
begin
  if coalesce(p_claim, '') = '' or p_state not in ('sent', 'failed', 'unknown') then
    raise exception 'send_approvals: bad finish';
  end if;
  perform set_config('send_approvals.claim', p_claim, true);
  update public.send_approvals
    set state = p_state, result_note = left(p_note, 500), finished_at = now(), images = '[]'::jsonb, evidence = coalesce(p_evidence, evidence)
    where id = p_id and mail is not null and claimed_by = p_claim
      and (state = 'sending' or (state = 'unknown' and p_state <> 'unknown'));
  done := found;
  perform set_config('send_approvals.claim', '', true);
  return done;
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
          evidence = new.evidence, note = new.result_note, finished_at = now()
      where case_key = new.case_key and holder = new.id;
  end if;
  return null;
end;
$$;

-- 直接の送信の不明を、人か verify が決着させる。unknown からだけ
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
  update public.send_rights
    set state = p_state, evidence = coalesce(p_evidence, evidence), note = left(p_note, 500), finished_at = now()
    where holder = p_holder and state = 'unknown';
  return found;
end;
$$;

revoke all on function public.send_approval_finish(text, text, text, text, jsonb) from public, anon, authenticated;
revoke all on function public.send_right_resolve(text, text, jsonb, text) from public, anon, authenticated;
grant execute on function public.send_approval_finish(text, text, text, text, jsonb) to service_role;
grant execute on function public.send_right_resolve(text, text, jsonb, text) to service_role;

commit;
