-- ミッション013 DDL v3 を戻す（案）。先にデータを batch ごとに新しい順へ戻し（re_property_rollback_batch）、
-- 番号の控え表を書き出して残してから当てる（4列・この順。ddl_v3_restore_ledger.sql がこの形で読む）：
-- \copy (select property_no, seq_no, state, batch_id from public.re_property_no_ledger order by seq_no) to 'ledger_YYYYMMDD.csv' csv header
-- 書き出した後に行数を数え、表の件数と同じ事を確かめてから当てる。
-- これを当てると、連番 re_property_no_seq と控え表も消える。作り直す時は ddl_v3.sql の後に ddl_v3_restore_ledger.sql で控えを void のまま戻し、連番を控えの最大の次から始める（使い回さない）。
-- 既存の連番2本（re_property_deal_links_id_seq・re_property_observations_obs_id_seq）の権限は戻さない（anon・authenticated を外したまま）。
begin;
do $$ begin
  if exists (select 1 from public.re_property_deal_links where link_kind = 'about') then
    raise exception 'about のつなぎが残っている。先にデータを戻すこと'; end if;
  if exists (select 1 from public.re_properties where property_no is not null) then
    raise exception '番号の付いた物件が残っている。先にデータを戻すこと'; end if;
end $$;
drop view public.v_re_property_numbers;
drop function public.re_property_rollback_batch(text), public.re_property_move(uuid, uuid, text, text), public.re_property_issue_no(text, text), public.re_property_no_text(text, bigint);
drop trigger re_property_deal_links_guard on public.re_property_deal_links;
drop trigger re_properties_no_guard on public.re_properties;
drop table public.re_property_holds, public.re_property_relations, public.re_property_aliases, public.re_property_link_log;
drop function public.re_property_deal_guard(), public.re_property_no_guard();
drop index public.re_property_deal_links_one_open;
alter table public.re_property_deal_links drop column closed_batch, drop column closed_at, drop column batch_id;
alter table public.re_properties drop column batch_id, drop column property_no;
drop table public.re_property_no_ledger;
drop sequence public.re_property_no_seq;
alter table public.re_property_deal_links drop constraint re_property_deal_links_link_kind_check;
alter table public.re_property_deal_links add constraint re_property_deal_links_link_kind_check check (link_kind in ('source','duplicate_mail'));
-- 既存の連番の権限は、塞いだままにする（戻さない）。元に戻すと anon・authenticated に usage・select・update が戻る
commit;
