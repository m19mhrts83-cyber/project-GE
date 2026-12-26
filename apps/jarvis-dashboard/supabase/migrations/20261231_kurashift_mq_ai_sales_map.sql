-- AI 事業の売上（Zaim「19.5 事業収入(AIコンサル)」）を MQ の AI 事業の PQ に入れる（アイテム654）。2026-12-26 に本番へ適用し、2026年を再集計済み。
-- 効くのは次の MQ 再集計から。戻す時は末尾の delete を流して再集計する。
insert into public.kurashift_mq_account_map
  (business_line, category_match, subcategory_match, entity_match, mq_element, combine_treatment, priority, approved, note)
select 'ai', '19.5', '', '', 'pq', 'include', 10, true, '事業収入(AIコンサル)'
where not exists (
  select 1 from public.kurashift_mq_account_map
  where business_line = 'ai' and category_match = '19.5' and mq_element = 'pq'
);

-- rollback:
-- delete from public.kurashift_mq_account_map where business_line = 'ai' and category_match = '19.5' and mq_element = 'pq';
