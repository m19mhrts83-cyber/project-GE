import test from 'node:test';
import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import {PGlite} from '@electric-sql/pglite';
import {valueBans} from '../lib/kpiValue.ts';
const review=name=>readFile(new URL(`../supabase/review/${name}`,import.meta.url),'utf8');
test('R1 rows are counted from the mirrored screen, never invented',async()=>{
 const db=new PGlite();
 try{
 await db.exec(`CREATE ROLE anon;CREATE ROLE authenticated;CREATE ROLE service_role BYPASSRLS;CREATE SCHEMA earnings;
 CREATE TABLE earnings.source_policies(source text PRIMARY KEY,metadata text);
 CREATE TABLE earnings.daily_runs(day text,finished_at text,metadata text);
 CREATE TABLE earnings.companies(company_id text,metadata text);
 CREATE TABLE earnings.filings(id text,company_id text,source text,available_at text);
 CREATE TABLE earnings.financials(filing_id text,value text);
 CREATE TABLE earnings.screen_companies(edinet_code text,candidate_allowed text,listed text);
 CREATE TABLE earnings.screen_items(edinet_code text,doc_type text);
 CREATE TABLE earnings.screen_metrics(edinet_code text,complete text,computed_at text);
 CREATE TABLE earnings.screen_candidates(month text,edinet_code text);
 CREATE TABLE earnings.screen_runs(run_id text,finished_at text,exclusion_ok text,price_source text);
 INSERT INTO earnings.companies VALUES('w','{"role":"observe"}');INSERT INTO earnings.filings VALUES('f','w','edinet-v2',now()::text);INSERT INTO earnings.financials VALUES('f','1');`);
 await db.exec(await review('earnings_value_pipeline.sql'));
 const before=(await db.query('SELECT * FROM earnings.kpi_value_pipeline')).rows;
 await db.exec(await review('earnings_screen_kpi.sql'));
 const read=async()=>(await db.query('SELECT * FROM earnings.kpi_value_pipeline')).rows.map(r=>({...r,value:r.value==null?null:Number(r.value)}));
 const pick=(rows,key)=>{const m=rows.filter(r=>r.metric_key===key);assert.equal(m.length,1,key);return m[0];};
 // No screen run yet: the seven watched companies stay, the rest has no source.
 let rows=await read();assert.deepEqual(Object.keys(rows[0]),Object.keys(before[0]));assert.equal(rows.length,before.length);
 assert.equal(pick(rows,'companies_ingested').value,1);
 for(const k of ['listed_total','ingestion_pct','valuation_count','price_source','exclusion_test'])assert.equal(pick(rows,k).value,null,k);
 assert.equal(valueBans(rows)[2].value,'1');
 await db.exec(`INSERT INTO earnings.daily_runs SELECT ((now() AT TIME ZONE 'Asia/Tokyo')::date-CASE WHEN (now() AT TIME ZONE 'Asia/Tokyo')::time<time '10:30' THEN 1 ELSE 0 END)::text,now()::text,'{"snapshot_phase":"final","totals":{"failed":0}}';
 INSERT INTO earnings.screen_companies SELECT 'E'||i,CASE WHEN i=11 THEN '0' ELSE '1' END,CASE WHEN i=12 THEN '0' ELSE '1' END FROM generate_series(1,12) i;
 -- 9 of 10 targets have an annual report, one only a half-year one; E11 is the benchmark, E12 delisted.
 INSERT INTO earnings.screen_items SELECT 'E'||i,CASE WHEN i=10 THEN '160' ELSE '120' END FROM generate_series(1,12) i;
 INSERT INTO earnings.screen_items VALUES('E1','130');
 INSERT INTO earnings.screen_metrics SELECT 'E'||i,CASE WHEN i>7 THEN '0' ELSE '1' END,(now()-interval '1 day')::text FROM generate_series(1,9) i;
 INSERT INTO earnings.screen_metrics VALUES('E1','0',now()::text),('E11','1',now()::text);
 INSERT INTO earnings.screen_candidates VALUES('2026-12','E2');
 INSERT INTO earnings.screen_runs VALUES('old',(now()-interval '1 day')::text,'0','none'),('new',now()::text,'1','none');`);
 rows=await read();
 const got=Object.fromEntries(['listed_total','companies_ingested','ingestion_pct','valuation_count','valuation_pct','price_source','exclusion_test'].map(k=>[k,pick(rows,k).value]));
 assert.deepEqual(got,{listed_total:10,companies_ingested:9,ingestion_pct:90,valuation_count:6,valuation_pct:60,price_source:0,exclusion_test:1});
 assert.equal(pick(rows,'ingestion_pct').signal,'green');assert.equal(pick(rows,'valuation_pct').signal,'red');assert.equal(pick(rows,'price_source').signal,'red');
 assert.equal(valueBans(rows)[2].value,'9/10');
 // A stored candidate that is not allowed fails the gate even if the job said it passed.
 await db.exec("INSERT INTO earnings.screen_candidates VALUES('2026-12','E11')");assert.equal(pick(await read(),'exclusion_test').value,0);
 await db.exec("DELETE FROM earnings.screen_candidates WHERE edinet_code='E11';INSERT INTO earnings.screen_candidates VALUES('2026-12','unknown')");assert.equal(pick(await read(),'exclusion_test').value,0);
 // Hand-entered measurements can no longer duplicate or override a counted row.
 await db.exec(`UPDATE earnings.source_policies SET metadata=jsonb_set(metadata::jsonb,'{measurements}','{"price_source":{"value":1,"observed_at":"2026-12-01T00:00:00Z"}}')::text`);
 assert.equal(pick(await read(),'price_source').value,0);
 // Third step: only the approved late source counts, and every list is checked.
 await db.exec("DELETE FROM earnings.screen_candidates WHERE edinet_code='unknown'");
 await db.exec('CREATE TABLE earnings.screen_lists(month text,list text,edinet_code text);CREATE TABLE earnings.screen_valuations(month text,edinet_code text);');
 const third=await read();await db.exec(await review('earnings_screen_prices_kpi.sql'));rows=await read();
 const same=l=>l.filter(r=>r.metric_key!=='price_source');assert.deepEqual(same(rows),same(third));assert.equal(pick(rows,'price_source').value,0);
 for(const [name,value] of [['jquants-free-12w',1],['something-else',0]]){await db.exec(`UPDATE earnings.screen_runs SET price_source='${name}'`);assert.equal(pick(await read(),'price_source').value,value);}
 assert.match(pick(rows,'price_source').note,/12週遅れ/);assert.equal(pick(rows,'exclusion_test').value,1);
 for(const [table,values] of [['screen_lists',"'2026-12','growth','E11'"],['screen_valuations',"'2026-12','E11'"]]){
  await db.exec(`INSERT INTO earnings.${table} VALUES(${values})`);assert.equal(pick(await read(),'exclusion_test').value,0,table);await db.exec(`DELETE FROM earnings.${table}`);}
 assert.equal(pick(await read(),'exclusion_test').value,1);
 const grants=(await db.query("SELECT grantee,privilege_type FROM information_schema.table_privileges WHERE table_schema='earnings' AND table_name='kpi_value_pipeline' AND grantee IN ('anon','authenticated','service_role')")).rows;
 assert.deepEqual(grants,[{grantee:'service_role',privilege_type:'SELECT'}]);
 const opts=(await db.query("SELECT reloptions FROM pg_class WHERE relname='kpi_value_pipeline'")).rows[0].reloptions;assert.deepEqual(opts,['security_invoker=true']);
 }finally{await db.close();}
});
