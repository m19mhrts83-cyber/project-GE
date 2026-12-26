import test from 'node:test';
import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import {PGlite} from '@electric-sql/pglite';
test('review SQL projects evidence, explicit stage, RLS permissions and unknown surplus',async()=>{
 const db=new PGlite();
 try {
 await db.exec(`CREATE ROLE anon;CREATE ROLE authenticated;CREATE ROLE service_role;
 CREATE SCHEMA earnings;
 CREATE TABLE earnings.source_policies(source text PRIMARY KEY,metadata text);
 CREATE TABLE earnings.daily_runs(day text,finished_at text,metadata text);
 CREATE TABLE earnings.daily_observations(day text,status text);
 CREATE TABLE earnings.companies(company_id text,metadata text);
 CREATE TABLE earnings.filings(id text,company_id text,source text,available_at text);
 CREATE TABLE earnings.financials(filing_id text,value text);`);
 const sql=await readFile(new URL('../supabase/review/earnings_value_pipeline.sql',import.meta.url),'utf8');
 await db.exec(sql);
 let rows=(await db.query('SELECT * FROM earnings.kpi_value_pipeline')).rows;
 assert.equal(rows.length,23);assert.ok(rows.every(r=>r.current_stage==='R0'));
 const surplus=rows.find(r=>r.metric_key==='surplus');assert.equal(surplus.value,null);assert.equal(surplus.signal,'none');
 assert.equal(rows.find(r=>r.metric_key==='daily_failures').value,null);
 await db.exec(`INSERT INTO earnings.daily_runs
 SELECT (((now() AT TIME ZONE 'Asia/Tokyo')::date-CASE WHEN (now() AT TIME ZONE 'Asia/Tokyo')::time<time '10:30' THEN 1 ELSE 0 END)-i)::text,now()::text,'{"snapshot_phase":"final","totals":{"failed":0}}' FROM generate_series(0,13) i;
 UPDATE earnings.source_policies SET metadata=jsonb_set(metadata::jsonb,'{measurements}',jsonb_build_object('mirror_equal',jsonb_build_object('value',1,'observed_at',now())))::text;`);
 rows=(await db.query('SELECT * FROM earnings.kpi_value_pipeline')).rows;
 assert.equal(Number(rows.find(r=>r.metric_key==='clean_days').value),14);
 assert.equal(rows.find(r=>r.metric_key==='clean_days').signal,'green');
 assert.equal(rows.find(r=>r.metric_key==='mirror_equal').signal,'green');
 assert.ok(rows.every(r=>r.current_stage==='R0')); // green never advances
 // Mutable observation says zero failures while the final run says two.
 await db.exec(`INSERT INTO earnings.daily_observations SELECT max(day),'succeeded' FROM earnings.daily_runs;
 UPDATE earnings.daily_runs SET metadata='{"snapshot_phase":"final","totals":{"succeeded":8,"failed":2,"pending":20}}' WHERE day=(SELECT max(day) FROM earnings.daily_runs);`);
 rows=(await db.query('SELECT * FROM earnings.kpi_value_pipeline')).rows;
 assert.equal(Number(rows.find(r=>r.metric_key==='daily_failures').value),2);
 assert.equal(Number(rows.find(r=>r.metric_key==='daily_success_pct').value),80);
 assert.equal(Number(rows.find(r=>r.metric_key==='daily_pending').value),20);
 assert.equal(Number(rows.find(r=>r.metric_key==='clean_days').value),0);
 assert.equal(rows.find(r=>r.metric_key==='daily_failures').signal,'red');
 await db.exec(`UPDATE earnings.daily_runs SET metadata='{"snapshot_phase":"final","totals":{"succeeded":0,"failed":0,"pending":5}}' WHERE day=(SELECT max(day) FROM earnings.daily_runs);`);
 rows=(await db.query('SELECT * FROM earnings.kpi_value_pipeline')).rows;
 assert.equal(rows.find(r=>r.metric_key==='daily_success_pct').value,null);
 assert.equal(Number(rows.find(r=>r.metric_key==='daily_pending').value),5);
 await db.exec(`UPDATE earnings.source_policies SET metadata=jsonb_set(metadata::jsonb,'{current_stage}','"R1"')::text`);
 rows=(await db.query('SELECT * FROM earnings.kpi_value_pipeline')).rows;
 assert.ok(rows.every(r=>r.current_stage==='R1'));
 const grants=(await db.query("SELECT grantee,privilege_type FROM information_schema.table_privileges WHERE table_schema='earnings' AND table_name='kpi_value_pipeline' AND grantee IN ('anon','authenticated','service_role')")).rows;
 assert.deepEqual(grants,[{grantee:'service_role',privilege_type:'SELECT'}]);
 assert.match(sql,/security_invoker=true/);
 }finally{await db.close();}
});
