-- 885: REVIEW ONLY. Do not apply before owner approval.
-- Verify the production constraint name/definition against pg_constraint first.
-- Read-only verification 2027-01-02: report_log_kind_check contains exactly the five original kinds below.
-- No new table, scheduler, grants or RLS policies. Notification bodies stay in existing quiet_reports.
begin;
alter table public.report_log add column notification jsonb;
alter table public.report_log drop constraint report_log_kind_check;
alter table public.report_log add constraint report_log_kind_check
  check (kind in ('estimate','estimate_update','result','stopped','failed','notification'));
alter table public.report_log add constraint report_log_notification_shape
  check (coalesce((kind = 'notification' and notification is not null and jsonb_typeof(notification) = 'object'
       and notification ?& array['source','category','mode','event_ref']
       and notification->>'source' ~ '^[A-Za-z0-9_.-]{1,60}$'
       and notification->>'category' in ('deadline','approval','serious_fault','decision','answer','progress','done','coordination','normal')
       and notification->>'mode' in ('immediate','digest','quiet')
       and length(notification->>'event_ref') between 1 and 200)
      or (kind <> 'notification' and notification is null), false));
create unique index report_log_notification_event on public.report_log
 ((notification->>'source'), (notification->>'category'), (notification->>'event_ref')) where kind = 'notification';
commit;
-- Rollback: revert send/UI behavior but KEEP notification exclusions in work/accuracy/audit readers.
-- A full pre-885 application rollback would miscount retained notification rows as work.
-- Dropping this column or deleting notification rows is not part of rollback.
