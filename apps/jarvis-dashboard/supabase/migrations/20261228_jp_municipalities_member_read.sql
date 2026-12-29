-- 自治体コード表を、名簿に載っている人（private.app_members）が読めるようにする（2026-12-28・アイテム724）
--
-- KURASHIFT の星取表（/realestate/hoshitori）と物件ページの星取1行は、ログインした人の権限で市の名前を読む。
-- 20261211_re_property_db.sql は「個人の台帳」として4表まとめて anon / authenticated の権限を外しており、
-- 読むのがサーバー側（service_role）だけの前提だった。この表の中身は総務省の公開の自治体コードで、台帳は入っていない。
-- 開くのはこの表の読み取りだけ。re_properties・re_property_observations・re_property_deal_links は閉じたまま。
--   - authenticated: select だけ（insert / update / delete は付けない）。行は RLS で名簿の人にだけ見せる
--   - anon: 何も付けない
-- 何度当てても同じ結果になる。20261211 を当て直すとこの権限は外れるので、その時はこれも当て直す。

begin;

grant select on table public.jp_municipalities to authenticated;

-- 12/29 に本番へ先に当てた policy（using (true)・リポに記録なし）を置き換える。
-- 残すと OR でつながり、名簿で絞る効果が出ない。
drop policy if exists jp_municipalities_select_authenticated on public.jp_municipalities;
drop policy if exists jp_municipalities_members_read on public.jp_municipalities;
create policy jp_municipalities_members_read on public.jp_municipalities
  for select to authenticated using ((select private.app_is_member()));

commit;
