-- 同じ案件への第一問合せを、Mac・GitHub 等が同時に予約することを防ぐ。
create unique index if not exists kurashift_jobs_active_inquiry_deal_uidx
  on public.kurashift_jobs (lower(btrim(payload->>'deal_id')))
  where job_type = 're_deal_inquiry_send'
    and status in ('queued', 'running')
    and nullif(btrim(payload->>'deal_id'), '') is not null;
