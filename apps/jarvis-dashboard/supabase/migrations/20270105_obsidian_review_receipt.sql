-- 日次レビューの保存確認（アイテム790・D3）
-- 受付の時に文字数とハッシュだけを残し、Mac 保存後の読み戻しと Drive の結果を並べて持つ。
-- 本文（raw_log / tactical_review）は今までどおり、保存が済んだら null にする。
-- 列を足すだけ（既存の行は null のまま＝「確認の仕組みより前の受付」）。先に適用しても今のコードは動く。
-- 戻す時: rollback/20270105_obsidian_review_receipt_drop.sql
alter table public.obsidian_review_inbox
  add column if not exists content_sha256 text
    check (content_sha256 is null or content_sha256 ~ '^[0-9a-f]{64}$'),
  add column if not exists raw_chars integer check (raw_chars is null or raw_chars >= 0),
  add column if not exists tactical_chars integer check (tactical_chars is null or tactical_chars >= 0),
  add column if not exists readback_ok boolean,
  add column if not exists readback_at timestamptz,
  add column if not exists drive_status text check (drive_status is null or drive_status in ('pending', 'ok')),
  add column if not exists drive_checked_at timestamptz,
  add column if not exists drive_alerted_at timestamptz,
  add column if not exists save_error text check (save_error is null or save_error ~ '^[a-z_]{1,60}$');

create index if not exists obsidian_review_inbox_drive_pending_idx
  on public.obsidian_review_inbox (delivered_at)
  where drive_status = 'pending';

comment on column public.obsidian_review_inbox.content_sha256 is
  'sha256(raw_log + NUL + tactical_review) in UTF-8, taken at intake. Kept after the bodies are cleared.';
comment on column public.obsidian_review_inbox.readback_ok is
  'Mac re-read the saved note and its hash equals content_sha256. null = saved before this check existed.';
comment on column public.obsidian_review_inbox.drive_status is
  'pending until the Drive copy that iPhone pulls has the same md5 as the Mac note.';
comment on column public.obsidian_review_inbox.save_error is
  'Short code for why the Mac could not save yet. Never contains note text.';
