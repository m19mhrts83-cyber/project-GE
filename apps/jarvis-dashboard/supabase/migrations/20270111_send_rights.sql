-- 送る権利（アイテム835・2026-12-31）。1つの元メールへの返信は、どの道からでも1回しか送り始められない。
-- jarvis-dashboard PJ。前提: 20270110_send_approvals_versions.sql。戻す時: rollback/20270111_send_rights_revert.sql
--
-- 1つの案件（case_key = mid:<元のメールの Message-ID>）に1行だけ。送る直前に取り、結果で閉じる。
--   sending   送っている（送る要求を出したかもしれない）
--   unknown   送れたか分からない。人か verify が決めるまで、どの道からも送れない
--   sent      送った。もう送れない
--   released  送っていないと分かった。次の人が取れる
-- 承認の道: send_approvals が pressed → sending になる時に、同じトランザクションで取る（トリガー）。
-- 直接の道（デスクの「送信する」など）: send_right_take。待ちの版の取り消しと、権利を取ることを一括で行う。
-- 承認の履歴（send_approvals）には何も足さない。表は service_role にも読むことだけを許し、書くのは下の関数だけ。

begin;
set local lock_timeout = '5s';

create table if not exists public.send_rights (
  case_key text primary key check (char_length(case_key) between 1 and 1000),
  holder text not null check (holder ~ '^(sa|sd)-[0-9a-z]{16}$'),   -- sa- は承認の版、sd- は直接の送信
  via text not null,
  account text,                    -- 差出人のアカウント。送信済みを探す時に使う
  triage_id text,
  state text not null check (state in ('sending', 'unknown', 'sent', 'released')),
  evidence jsonb,
  note text,
  taken_at timestamptz not null default now(),
  finished_at timestamptz
);
comment on table public.send_rights is '1つの元メールへの返信を1回だけ送るための権利（アイテム835）';
create index if not exists send_rights_open_idx on public.send_rights (triage_id) where state in ('sending', 'unknown');
create unique index if not exists send_rights_holder_uq on public.send_rights (holder);
alter table public.send_rights enable row level security;
revoke all on public.send_rights from public, anon, authenticated, service_role;
grant select on public.send_rights to service_role;

-- 承認の道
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
      set state = case new.state when 'failed' then 'released' else new.state end,
          evidence = new.evidence, note = new.result_note, finished_at = now()
      where case_key = new.case_key and holder = new.id;
  end if;
  return null;
end;
$$;
revoke all on function public.send_approvals_right_fn() from public, anon, authenticated, service_role;
drop trigger if exists send_approvals_right on public.send_approvals;
create trigger send_approvals_right after insert or update on public.send_approvals
  for each row execute function public.send_approvals_right_fn();

-- 直接の道: 取る。取れたら、待ちの版は同じトランザクションで取り消される
create or replace function public.send_right_take(p_case_key text, p_holder text, p_via text, p_account text, p_triage_id text)
returns jsonb language plpgsql security definer
set search_path = ''
as $$
declare
  a public.send_approvals;
  r public.send_rights;
begin
  if p_holder !~ '^sd-[0-9a-z]{16}$' then
    raise exception 'send_rights: bad holder';
  end if;
  -- 版を作る時と同じ鍵。待っている間に新しい版ができることは無い
  perform pg_advisory_xact_lock(hashtextextended(p_case_key, 835));
  select * into a from public.send_approvals where case_key = p_case_key order by version desc limit 1 for update;
  if found and a.state in ('pressed', 'sending', 'unknown', 'sent') then
    return jsonb_build_object('ok', false, 'by', 'approval', 'state', a.state, 'version', a.version);
  end if;
  insert into public.send_rights as x (case_key, holder, via, account, triage_id, state)
    values (p_case_key, p_holder, p_via, p_account, p_triage_id, 'sending')
    on conflict (case_key) do update
      set holder = excluded.holder, via = excluded.via, account = excluded.account, triage_id = excluded.triage_id,
          state = 'sending', evidence = null, note = null, taken_at = now(), finished_at = null
      where x.state = 'released';
  if not found then
    select * into r from public.send_rights where case_key = p_case_key;
    return jsonb_build_object('ok', false, 'by', 'direct', 'state', r.state);
  end if;
  if a.state = 'waiting' then
    update public.send_approvals
      set state = 'cancelled', images = '[]'::jsonb, finished_at = now(), result_note = 'デスクからその場で送るため取り消しました'
      where id = a.id;
  end if;
  return jsonb_build_object('ok', true, 'cancelled_version', case when a.state = 'waiting' then a.version end);
end;
$$;

-- 直接の道: 結果で閉じる。承認の版（sa-）の権利は、send_approvals の結果だけで閉じる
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
    set state = p_state, evidence = coalesce(p_evidence, evidence), note = left(p_note, 500), finished_at = now()
    where holder = p_holder and (state = 'sending' or (state = 'unknown' and p_state <> 'unknown'));
  return found;
end;
$$;

-- 送っている途中で落ちた直接の送信を unknown にする。返すのは件数
create or replace function public.send_right_stop_stuck()
returns integer language plpgsql security definer
set search_path = ''
as $$
declare
  n integer;
begin
  update public.send_rights
    set state = 'unknown', note = '途中で止まりました。送れたか確かめられていません', finished_at = now()
    where state = 'sending' and holder ~ '^sd-' and taken_at < now() - interval '10 minutes';
  get diagnostics n = row_count;
  return n;
end;
$$;

revoke all on function public.send_right_take(text, text, text, text, text) from public, anon, authenticated;
revoke all on function public.send_right_finish(text, text, jsonb, text) from public, anon, authenticated;
revoke all on function public.send_right_stop_stuck() from public, anon, authenticated;
grant execute on function public.send_right_take(text, text, text, text, text) to service_role;
grant execute on function public.send_right_finish(text, text, jsonb, text) to service_role;
grant execute on function public.send_right_stop_stuck() to service_role;

commit;
