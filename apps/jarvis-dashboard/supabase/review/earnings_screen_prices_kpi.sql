-- Item 653 R1: REVIEW ONLY. Return to the owner before application.
-- Order: earnings_screen_kpi.sql (applied), 004_screen_lists.sql, 005_screen_valuations.sql,
-- then this file. Replaces one view; columns, grants and all other rows are unchanged.
-- What changes: the price source counts only when it is the approved late one, and the
-- exclusion test also reads the four lists and the PER/PBR table.
BEGIN;
CREATE OR REPLACE VIEW earnings.kpi_value_pipeline WITH (security_invoker=true) AS
WITH cfg AS (
 SELECT metadata::jsonb j FROM earnings.source_policies WHERE source='value-pipeline'
), clock AS (
 SELECT ((now() AT TIME ZONE 'Asia/Tokyo')::date-
   CASE WHEN (now() AT TIME ZONE 'Asia/Tokyo')::time < time '10:30' THEN 1 ELSE 0 END) expected_day
), runs AS (
 SELECT day::date d,finished_at::timestamptz at,metadata::jsonb j FROM earnings.daily_runs
 WHERE metadata::jsonb->>'snapshot_phase'='final'
), last_run AS (
 SELECT * FROM runs ORDER BY d DESC LIMIT 1
), continuity AS (
 SELECT count(*)::numeric n FROM generate_series(0,89) i CROSS JOIN clock
 WHERE NOT EXISTS (
  SELECT 1 FROM generate_series(0,i) gap
  LEFT JOIN runs r ON r.d=expected_day-gap
  WHERE r.d IS NULL OR coalesce((r.j#>>'{totals,failed}')::integer,1)>0
 )
), local_metrics AS (
 SELECT 'clean_days'::text key,n val,(SELECT at FROM last_run) at FROM continuity
 UNION ALL
 -- All daily indicators use the SAME finalized run as the clean-day streak.
 -- Current observation rows may be refreshed by a provisional capture.
 SELECT 'daily_success_pct',100.0*(j#>>'{totals,succeeded}')::numeric /
 nullif((j#>>'{totals,succeeded}')::numeric+(j#>>'{totals,failed}')::numeric,0),at FROM last_run
 UNION ALL
 SELECT 'daily_failures',(j#>>'{totals,failed}')::numeric,at FROM last_run
 UNION ALL
 SELECT 'daily_pending',(j#>>'{totals,pending}')::numeric,at FROM last_run
 UNION ALL
 -- Until the whole-market screen has mirrored a run, keep the watched companies.
 SELECT 'companies_ingested',count(DISTINCT f.company_id),max(f.available_at::timestamptz)
 FROM earnings.filings f JOIN earnings.companies c USING(company_id)
 WHERE f.source='edinet-v2' AND c.metadata::jsonb->>'role'='observe'
 AND EXISTS(SELECT 1 FROM earnings.financials v WHERE v.filing_id=f.id AND v.value IS NOT NULL)
 HAVING NOT EXISTS(SELECT 1 FROM earnings.screen_runs)
), screen_run AS (
 SELECT finished_at::timestamptz at,exclusion_ok,price_source FROM earnings.screen_runs
 ORDER BY finished_at::timestamptz DESC LIMIT 1
), screen_target AS (
 -- One denominator for every R1 percentage. Exclusions and the benchmark are out.
 SELECT edinet_code FROM earnings.screen_companies WHERE listed='1' AND candidate_allowed='1'
), screen_measured AS (
 SELECT DISTINCT ON (edinet_code) edinet_code,complete FROM earnings.screen_metrics
 ORDER BY edinet_code,computed_at::timestamptz DESC
), screen_counts AS (
 -- Counted from the mirrored rows, not from the job's own summary.
 SELECT (SELECT count(*) FROM screen_target)::numeric total,
 (SELECT count(*) FROM screen_target t WHERE EXISTS(SELECT 1 FROM earnings.screen_items i
   WHERE i.edinet_code=t.edinet_code AND i.doc_type IN ('120','130')))::numeric ingested,
 (SELECT count(*) FROM screen_target JOIN screen_measured USING(edinet_code) WHERE complete='1')::numeric valued,
 (SELECT count(*) FROM (SELECT edinet_code FROM earnings.screen_candidates UNION SELECT edinet_code FROM earnings.screen_lists
   UNION SELECT edinet_code FROM earnings.screen_valuations) c LEFT JOIN earnings.screen_companies s USING(edinet_code)
   WHERE s.candidate_allowed IS DISTINCT FROM '1')::numeric leaked
), screen_metrics_now AS (
 SELECT m.key,m.val,r.at FROM screen_run r CROSS JOIN screen_counts c CROSS JOIN LATERAL (VALUES
  ('companies_ingested'::text,c.ingested),('listed_total',c.total),
  ('ingestion_pct',trunc(100*c.ingested/nullif(c.total,0),1)),
  ('valuation_count',c.valued),('valuation_pct',trunc(100*c.valued/nullif(c.total,0),1)),
  ('price_source',CASE WHEN r.price_source='jquants-free-12w' THEN 1 ELSE 0 END::numeric),
  ('exclusion_test',CASE WHEN r.exclusion_ok='1' AND c.leaked=0 THEN 1 ELSE 0 END::numeric)
 ) m(key,val)
), supplied AS (
 -- No financial amounts or holdings are stored in this projection. Missing
 -- pipeline/price/paper-review evidence stays NULL, never invented zero.
 SELECT e.key,(e.value->>'value')::numeric val,(e.value->>'observed_at')::timestamptz at
 FROM cfg CROSS JOIN LATERAL jsonb_each(coalesce(j->'measurements','{}')) e
 WHERE e.key NOT IN ('clean_days','daily_success_pct','daily_failures','daily_pending','companies_ingested','surplus',
 'listed_total','ingestion_pct','valuation_count','valuation_pct','price_source','exclusion_test')
), measurements AS (SELECT * FROM local_metrics UNION ALL SELECT * FROM screen_metrics_now UNION ALL SELECT * FROM supplied),
defs(stage,key,label,unit,threshold_key,default_goal,op,is_gate,due,note) AS (VALUES
 ('R0','daily_success_pct','日次の成功率','%',NULL,100::numeric,'ge',false,'毎朝10:30','確定回の成功÷（成功＋失敗）。保留は分母から除く'),
 ('R0','daily_pending','日次の保留','件',NULL,NULL,'ge',false,'毎朝10:30','確定回の保留件数。成功率の分母には含めない'),
 ('R0','daily_failures','日次の失敗','件',NULL,0,'le',false,'毎朝10:30','直近の確定断面'),
 ('R0','clean_days','失敗なく続いた日数','日','clean_days',14,'ge',true,'毎朝10:30','保留可。欠けた日や失敗で継続を止める'),
 ('R0','mirror_equal','写しの件数の一致','',NULL,1,'eq',true,'毎朝10:30','送信成功だけでは一致とみなさない。照合の実測が必要'),
 ('R1','companies_ingested','ふるいに乗った会社','社',NULL,NULL,'ge',false,'月次','有報の数値を取り込めた会社。除外の会社と物差しは数えない'),
 ('R1','listed_total','ふるいの分母','社',NULL,NULL,'ge',false,'月次','EDINETコード一覧の上場会社から、除外の会社と物差しを引いた数。JPXの全上場数とは照合前'),
 ('R1','ingestion_pct','財務を取り込めた割合','%','ingestion_pct',90,'ge',true,'月次','取り込めた会社÷ふるいの分母'),
 ('R1','valuation_count','物差しを出せた会社','社',NULL,NULL,'ge',false,'月次','株価の要らない6つ（ROE・自己資本比率・営業CF・配当・EPS・BPS）がそろった会社。PER・PBRは含まない'),
 ('R1','valuation_pct','物差しを出せた割合','%','valuation_pct',80,'ge',true,'月次','物差しを出せた会社÷ふるいの分母。株価の要る物差しは保留'),
 ('R1','price_source','日本株の株価の元','',NULL,1,'eq',true,'月次','J-Quants Free（12週遅れ）。PER・PBRは株価の日付の時点で、その日より前に公表された決算だけを使う。今の割安ではない'),
 ('R1','exclusion_test','候補の除外試験','',NULL,1,'eq',true,'変更時','勤務先と除外会社は候補に出さない'),
 ('R2','paper_weeks','仮の売買を続けた週','週','paper_weeks',12,'ge',true,'土曜','手数料と比較対象を固定して記録'),
 ('R2','candidates','候補の延べ件数','件','candidates',20,'ge',true,'月次','同一月の重複を含めない'),
 ('R2','benchmark_diff','費用後の成績と物差しの差','ポイント',NULL,NULL,'ge',false,'土曜','同期間・同通貨・同じ価格の定義'),
 ('R2','max_drawdown','最大の下げ幅','%',NULL,NULL,'le',false,'土曜','仮の売買の実測'),
 ('R3','green_signals','成績表の🟢','個','green_signals',7,'ge',true,'土曜','既存の7つの信号の結果を読む'),
 ('R3','green_weeks','すべて🟢が続いた週','週','green_weeks',4,'ge',true,'土曜','週次の成績表の履歴から数える'),
 ('R3','owner_approval','本人の進む判断','',NULL,1,'eq',false,'判断時','本人の明示判断が必要'),
 ('R4','surplus','余剰あり（決め方はアイテム654で決まる）','',NULL,1,'eq',true,'決め方の確定後','判定元は未決。現在は元なし'),
 ('R4','live_trades','実売買の記録','件',NULL,NULL,'ge',false,'土曜','発注は本人。画面から発注しない'),
 ('R4','live_benchmark_diff','実売買の損益と物差しの差','ポイント',NULL,NULL,'ge',false,'土曜','同期間・費用後の実測'),
 ('R4','rule_breaks','決めた損切りの線を破った回数','件',NULL,0,'le',true,'土曜','実測。記録がなければ0にしない')
), rows AS (
 SELECT d.*,CASE WHEN d.key='surplus' THEN NULL ELSE m.val END value,m.at observed_at,
 coalesce((cfg.j->'thresholds'->>d.threshold_key)::numeric,d.default_goal) goal,
 coalesce(cfg.j->>'current_stage','R0') current_stage,
 coalesce((cfg.j->'decided_stages') ? d.stage,false) transition_decided,
 (clock.expected_day-(SELECT d FROM last_run))>0 OR (SELECT d FROM last_run) IS NULL stale
 FROM defs d CROSS JOIN cfg CROSS JOIN clock LEFT JOIN measurements m ON m.key=d.key
)
SELECT key metric_key,stage,label,value,unit,goal,
 CASE WHEN value IS NULL THEN 'none'
 WHEN stale OR observed_at IS NULL OR observed_at<now()-CASE WHEN due='土曜' THEN interval '8 days' WHEN due IN ('月次','変更時','判断時') THEN interval '40 days' ELSE interval '36 hours' END THEN 'red'
 WHEN goal IS NULL THEN 'none'
 WHEN (op='ge' AND value>=goal) OR (op='le' AND value<=goal) OR (op='eq' AND value=goal) THEN 'green'
 ELSE 'red' END signal,is_gate,'取り込み・振り返り担当'::text owner,due due_label,
 note,observed_at::text,current_stage,transition_decided
FROM rows;
REVOKE ALL ON earnings.kpi_value_pipeline FROM PUBLIC,anon,authenticated;
GRANT SELECT ON earnings.kpi_value_pipeline TO service_role;
COMMIT;
