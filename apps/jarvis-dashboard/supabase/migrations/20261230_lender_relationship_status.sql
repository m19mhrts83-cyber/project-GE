alter table public.kurashift_lenders
  add column if not exists relationship_status text
  check (relationship_status in ('active', 'ended'));
