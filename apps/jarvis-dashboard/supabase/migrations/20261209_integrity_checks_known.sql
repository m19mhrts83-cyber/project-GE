-- 記録の健康: 既知の欠け（status=known）を足す（2026-12-09）
-- 本人が「直せない／直さない」と決めた欠け（例: 2026-11-30 の日記・松野さん覚えていない・12/8 判断）は
-- scripts/jarvis_record_health_watch.py の KNOWN_GAPS に載せ、status=known で残す（赤にしない・precheck を起こさない）。
-- 既存の行は変えない（制約を広げるだけ）。

alter table public.integrity_checks drop constraint if exists integrity_checks_status_check;
alter table public.integrity_checks
  add constraint integrity_checks_status_check check (status in ('ok', 'miss', 'escalated', 'known'));
