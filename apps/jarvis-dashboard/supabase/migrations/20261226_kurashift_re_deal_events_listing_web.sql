-- 掲載ページの問合せ（trade-desk の listing_web_submit）の event_type を許可する。
-- 2026-12-26: inquiry_listing_web が許可リストに無く、insert がいつも失敗していた（エラーも見ていなかった）。
ALTER TABLE public.kurashift_re_deal_events
  DROP CONSTRAINT IF EXISTS kurashift_re_deal_events_event_type_check;

ALTER TABLE public.kurashift_re_deal_events
  ADD CONSTRAINT kurashift_re_deal_events_event_type_check
  CHECK (event_type = ANY (ARRAY[
    'created'::text,
    'status_change'::text,
    'inquiry_sent'::text,
    'inquiry_reply'::text,
    'inquiry_kamiooya_form'::text,
    'inquiry_listing_web'::text,
    'ops_consult_form_submitted'::text,
    'grok_applied'::text,
    'grok_handoff_sent'::text,
    'grok_handoff_ready'::text,
    'review_confirm'::text,
    'review_pass'::text,
    'note'::text
  ]));
