-- 直接の送信を手で戻す時の30分の待ちを、書き換えの条件そのものに入れる（アイテム835・2026-12-31 点検の直し）。
-- jarvis-dashboard PJ。前提: 20270113_send_right_wait.sql。戻す時: 20270113 をもう一度流す（関数が前の形に戻る）
--
-- 前の形は、待ちを見てから書き換えていた。見た時はまだ sending で、その直後に見回りが unknown にすると、待たずに戻せた。
-- 変えるのは関数1つだけ。表・列・前からある行は変えない。

begin;
set local lock_timeout = '5s';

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
    where holder = p_holder and state = 'unknown'
      and (p_state = 'sent' or sender_done is true or finished_at <= now() - interval '30 minutes');
  if found then
    return true;
  end if;
  -- ここから下は、戻さなかった理由を伝えるためだけ
  if exists (select 1 from public.send_rights where holder = p_holder and state = 'unknown') then
    raise exception 'send_rights: the sender may still be running (wait 30 minutes)';
  end if;
  return false;
end;
$$;

commit;
