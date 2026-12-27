import { PGlite } from "@electric-sql/pglite";
import { readFileSync } from "node:fs";
import assert from "node:assert/strict";
import { test } from "node:test";

test("loan read function: membership, exact normalized names, exclusions and pagination", async () => {
  const db = new PGlite();
  try {
    await db.exec(`
      create role anon; create role authenticated;
      create schema private;
      create function private.app_is_member() returns boolean language sql as
        $$ select coalesce(current_setting('test.member', true), '') = 'yes' $$;
      create table public.kurashift_lenders(id text, name text, display_name text, active boolean);
      create table public.kc_loan_items(
        loan_item_id bigint, info_month date, source_type text, source_ref text,
        lender_branch text, note text, review_status text,
        loan_amount_jpy_min bigint, loan_amount_jpy_max bigint,
        rate_pct_min numeric, rate_pct_max numeric, term_months_min integer, term_months_max integer,
        lender_key text, superseded_by bigint, is_test boolean);
      insert into public.kurashift_lenders values ('a','Sample Bank','ＳＡＭＰＬＥ　ＢＡＮＫ',true), ('b','Other Bank',null,true);
      insert into public.kc_loan_items(loan_item_id, info_month, source_type, source_ref, review_status, lender_key, is_test)
        select n, '2026-12-01', 'forum', 'sample', 'unreviewed', 'samplebank', false from generate_series(1, 102) n;
      insert into public.kc_loan_items(loan_item_id, info_month, source_type, source_ref, review_status, lender_key, is_test, superseded_by) values
        (103,'2026-12-01','forum','sample','excluded','samplebank',false,null),
        (104,'2026-12-01','forum','sample','ok','samplebank',true,null),
        (105,'2026-12-01','forum','sample','ok','samplebank',false,1),
        (106,'2026-12-01','forum','sample','ok','samplebank extra',false,null),
        (107,'2026-12-01','forum','sample','ok','otherbank',false,null);
    `);
    const migration = readFileSync(new URL("../../jarvis-dashboard/supabase/migrations/20261227_lender_loan_read.sql", import.meta.url), "utf8");
    await db.exec(migration);
    await db.exec("set role anon");
    await assert.rejects(db.query("select * from public.kurashift_lender_loan_items('a')"), /permission denied/);
    await db.exec("set role authenticated");
    await assert.rejects(db.query("select * from public.kurashift_lender_loan_items('a')"), /member required/);
    await db.exec("set test.member = 'yes'");
    const page = await db.query("select * from public.kurashift_lender_loan_items('a')");
    assert.equal(page.rows.length, 101, "100 items plus a next-page sentinel");
    assert.equal(Number(page.rows[0].loan_item_id), 102);
    const next = await db.query("select * from public.kurashift_lender_loan_items('a',100)");
    assert.deepEqual(next.rows.map(r => Number(r.loan_item_id)), [2,1]);
    assert.equal((await db.query("select * from public.kurashift_lender_loan_items('missing')")).rows.length, 0);
    await assert.rejects(db.query("select * from public.kurashift_lender_loan_items('a',-1)"), /invalid offset/);
    await assert.rejects(db.query("select * from public.kc_loan_items"), /permission denied/);
  } finally { await db.close(); }
});
