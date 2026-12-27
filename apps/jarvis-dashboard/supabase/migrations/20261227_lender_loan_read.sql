-- 694: 適用前に大佐の了承が必要。既存表・許可値・抽出用関数を変更しない。
-- service_role の鍵を Web へ追加せず、名簿に載ったユーザーだけが読む。
begin;
create or replace function public.kurashift_lender_loan_items(
  p_lender_id text, p_offset integer default 0
) returns table (
  loan_item_id bigint, info_month date, source_type text, source_ref text,
  lender_branch text, note text, review_status text,
  loan_amount_jpy_min bigint, loan_amount_jpy_max bigint,
  rate_pct_min numeric, rate_pct_max numeric,
  term_months_min integer, term_months_max integer
)
language plpgsql stable security definer set search_path = '' as $$
begin
  if not private.app_is_member() then
    raise insufficient_privilege using message = 'member required';
  end if;
  if p_offset is null or p_offset < 0 then
    raise invalid_parameter_value using message = 'invalid offset';
  end if;
  return query
    select k.loan_item_id, k.info_month, k.source_type, k.source_ref,
      k.lender_branch, k.note, k.review_status,
      k.loan_amount_jpy_min, k.loan_amount_jpy_max,
      k.rate_pct_min, k.rate_pct_max, k.term_months_min, k.term_months_max
    from public.kc_loan_items k
    join public.kurashift_lenders l on l.id = p_lender_id and l.active
    where k.superseded_by is null and not k.is_test and k.review_status <> 'excluded'
      -- NFKC・空白・大小文字だけ統一。部分一致や推測で別行を混ぜない。
      and lower(regexp_replace(normalize(k.lender_key, NFKC), '\s|　', '', 'g')) in (
        lower(regexp_replace(normalize(l.name, NFKC), '\s|　', '', 'g')),
        lower(regexp_replace(normalize(l.display_name, NFKC), '\s|　', '', 'g'))
      )
    order by k.info_month desc, k.loan_item_id desc limit 101 offset p_offset;
end;
$$;
revoke all on function public.kurashift_lender_loan_items(text, integer) from public, anon;
grant execute on function public.kurashift_lender_loan_items(text, integer) to authenticated;
commit;
