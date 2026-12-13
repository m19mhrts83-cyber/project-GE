-- Owner handoff belongs to the deal, independently of individual consultations.
-- Additive and repeatable. Apply manually after merge; no historical backfill.
alter table public.kurashift_re_deals
  add column if not exists owner_handed_on date,
  add column if not exists owner_handed_ref text;
comment on column public.kurashift_re_deals.owner_handed_on is
  'Date of explicit owner handoff; null means not authorized for a new draft.';
comment on column public.kurashift_re_deals.owner_handed_ref is
  'Evidence reference or owner decision_id; never inferred from pipeline stage.';
