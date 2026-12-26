-- 星取表（アイテム607）の段ごとの出来事を判断履歴に残せるようにする。
-- 運営へ購入相談を送った・運営の回答・内見・指値／買付の提示・松野さんの一言。書くのは scripts/jarvis_hoshitori.py。
-- stage に値は足さない（stage は1物件1値なので「運営相談を飛ばして内見」を表せない）。
-- 許可する event_type を足すだけ。既存の行は変えない。何度当てても同じ結果になる。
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
    'note'::text,
    'unei_consult_sent'::text,
    'unei_reply'::text,
    'viewing_done'::text,
    'offer_made'::text,
    'owner_said'::text
  ]));
