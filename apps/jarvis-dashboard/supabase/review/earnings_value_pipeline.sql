-- Item 653: REVIEW ONLY. Requires the separately approved earnings mirror schema.
-- Return to the owner before application. No public objects or API changes.
BEGIN;
-- Configuration and subsequent measured inputs use the existing service-only
-- source_policies table. Stage changes are explicit, never derived from green gates.
INSERT INTO earnings.source_policies(source,metadata) VALUES ('value-pipeline',
'{"current_stage":"R0","decided_stages":[],"thresholds":{"clean_days":14,"ingestion_pct":90,"valuation_pct":80,"paper_weeks":12,"candidates":20,"green_signals":7,"green_weeks":4},"measurements":{}}')
ON CONFLICT(source) DO NOTHING;

CREATE VIEW earnings.kpi_value_pipeline WITH (security_invoker=true) AS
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
 SELECT 'companies_ingested',count(DISTINCT f.company_id),max(f.available_at::timestamptz)
 FROM earnings.filings f JOIN earnings.companies c USING(company_id)
 WHERE f.source='edinet-v2' AND c.metadata::jsonb->>'role'='observe'
 AND EXISTS(SELECT 1 FROM earnings.financials v WHERE v.filing_id=f.id AND v.value IS NOT NULL)
), supplied AS (
 -- No financial amounts or holdings are stored in this projection. Missing
 -- pipeline/price/paper-review evidence stays NULL, never invented zero.
 SELECT e.key,(e.value->>'value')::numeric val,(e.value->>'observed_at')::timestamptz at
 FROM cfg CROSS JOIN LATERAL jsonb_each(coalesce(j->'measurements','{}')) e
 WHERE e.key NOT IN ('clean_days','daily_success_pct','daily_failures','daily_pending','companies_ingested','surplus')
), measurements AS (SELECT * FROM local_metrics UNION ALL SELECT * FROM supplied),
defs(stage,key,label,unit,threshold_key,default_goal,op,is_gate,due,note) AS (VALUES
 ('R0','daily_success_pct','日次の成功率','%',NULL,100::numeric,'ge',false,'毎朝10:30','確定回の成功÷（成功＋失敗）。保留は分母から除く'),
 ('R0','daily_pending','日次の保留','件',NULL,NULL,'ge',false,'毎朝10:30','確定回の保留件数。成功率の分母には含めない'),
 ('R0','daily_failures','日次の失敗','件',NULL,0,'le',false,'毎朝10:30','直近の確定断面'),
 ('R0','clean_days','失敗なく続いた日数','日','clean_days',14,'ge',true,'毎朝10:30','保留可。欠けた日や失敗で継続を止める'),
 ('R0','mirror_equal','写しの件数の一致','',NULL,1,'eq',true,'毎朝10:30','送信成功だけでは一致とみなさない。照合の実測が必要'),
 ('R1','companies_ingested','ふるいに乗った会社','社',NULL,NULL,'ge',false,'月次','EDINET数値を取得した観察会社、物差しは除外'),
 ('R1','listed_total','全上場会社の分母','社',NULL,NULL,'ge',false,'月次','公式の上場範囲とコード一覧の照合が必要'),
 ('R1','ingestion_pct','財務を取り込めた割合','%','ingestion_pct',90,'ge',true,'月次','同じ時点・同じ母集団の分母を使う'),
 ('R1','valuation_count','物差しを出せた会社','社',NULL,NULL,'ge',false,'月次','欠損や赤字で未定義のPERを埋めない'),
 ('R1','valuation_pct','物差しを出せた割合','%','valuation_pct',80,'ge',true,'月次','株価の鮮度と財務の版をそろえる'),
 ('R1','price_source','日本株の株価の元','',NULL,1,'eq',true,'月次','許諾と接続を確認した時だけあり'),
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
