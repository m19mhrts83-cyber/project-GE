-- 20270105_obsidian_review_receipt.sql を戻す。先に、この列を使うコードを戻してから流す。
drop index if exists public.obsidian_review_inbox_drive_pending_idx;
alter table public.obsidian_review_inbox
  drop column if exists content_sha256,
  drop column if exists raw_chars,
  drop column if exists tactical_chars,
  drop column if exists readback_ok,
  drop column if exists readback_at,
  drop column if exists drive_status,
  drop column if exists drive_checked_at,
  drop column if exists drive_alerted_at,
  drop column if exists save_error;
