-- Remember which stuck (not saved on the Mac) reviews were already reported to Slack #ops.
alter table public.obsidian_review_agent_status
  add column if not exists pending_alert_ids text;

comment on column public.obsidian_review_agent_status.pending_alert_ids is
  'Comma-separated 8-char review_id prefixes of pending reviews already reported as stuck; no content.';
