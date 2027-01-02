-- 表を戻した後に作り直す時だけ。ddl_v3.sql を当てた後、書き出した控え（CSV）を一時の表に読んでから当てる。
-- 読む CSV は ddl_v3_rollback.sql の頭書きで書き出した4列（property_no, seq_no, state, batch_id・この順・見出しあり）。全8列の書き出しは読めない。
-- 例：create temp table ledger_csv(property_no text, seq_no bigint, state text, batch_id text); \copy ledger_csv from 'ledger_YYYYMMDD.csv' csv header
-- 読んだ後に select count(*), max(seq_no) from ledger_csv が書き出し前の表と同じ事を確かめてから下を当てる。
begin;
insert into public.re_property_no_ledger(property_no, seq_no, batch_id, state, voided_at, voided_batch)
  select property_no, seq_no, batch_id, 'void', now(), 'ddl-restore' from ledger_csv;   -- 前の番号は全部 void で残す（使い回さない）
select setval('public.re_property_no_seq', (select max(seq_no) from public.re_property_no_ledger));
commit;
