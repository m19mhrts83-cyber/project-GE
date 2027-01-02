-- 【案・未適用】報告ログの id の連番の権限を締める（アイテム855）
-- 前提: migrations/20270101125808_report_log_table.sql（2027-01-01 本番に適用済み）。
-- 本番の連番には、既定の権限で anon・authenticated・service_role に全部の権限が付いている。
-- identity 列への挿入は連番の権限を使わないので、外しても書き込みは変わらない。当てるのは別の承認。
-- 戻し方: grant all on sequence public.report_log_id_seq to anon, authenticated, service_role;
revoke all on sequence public.report_log_id_seq from anon, authenticated, service_role;
