-- Review before production application. New schema only; reapplication fails closed.

BEGIN;

CREATE SCHEMA earnings AUTHORIZATION postgres;

REVOKE ALL ON SCHEMA earnings FROM PUBLIC, anon, authenticated;

GRANT USAGE ON SCHEMA earnings TO service_role;

ALTER DEFAULT PRIVILEGES FOR ROLE postgres IN SCHEMA earnings REVOKE ALL ON TABLES FROM PUBLIC, anon, authenticated;

ALTER DEFAULT PRIVILEGES FOR ROLE postgres IN SCHEMA earnings REVOKE EXECUTE ON FUNCTIONS FROM PUBLIC, anon, authenticated;

CREATE TABLE earnings."companies" (
  "company_id" text NOT NULL,
  "metadata" text NOT NULL,
  PRIMARY KEY ("company_id")
);

ALTER TABLE earnings."companies" ENABLE ROW LEVEL SECURITY;

ALTER TABLE earnings."companies" FORCE ROW LEVEL SECURITY;

CREATE TABLE earnings."company_identifiers" (
  "company_id" text NOT NULL,
  "value" text NOT NULL,
  "valid_from" text NOT NULL,
  "valid_to" text,
  PRIMARY KEY ("company_id","value","valid_from"),
  FOREIGN KEY ("company_id") REFERENCES earnings."companies"("company_id")
);

ALTER TABLE earnings."company_identifiers" ENABLE ROW LEVEL SECURITY;

ALTER TABLE earnings."company_identifiers" FORCE ROW LEVEL SECURITY;

CREATE TABLE earnings."universe_memberships" (
  "version" text NOT NULL,
  "company_id" text NOT NULL,
  "metadata" text NOT NULL,
  PRIMARY KEY ("version","company_id"),
  FOREIGN KEY ("company_id") REFERENCES earnings."companies"("company_id")
);

ALTER TABLE earnings."universe_memberships" ENABLE ROW LEVEL SECURITY;

ALTER TABLE earnings."universe_memberships" FORCE ROW LEVEL SECURITY;

CREATE TABLE earnings."source_policies" (
  "source" text NOT NULL,
  "metadata" text NOT NULL,
  PRIMARY KEY ("source")
);

ALTER TABLE earnings."source_policies" ENABLE ROW LEVEL SECURITY;

ALTER TABLE earnings."source_policies" FORCE ROW LEVEL SECURITY;

CREATE TABLE earnings."filings" (
  "id" text NOT NULL,
  "company_id" text,
  "source" text NOT NULL,
  "document_id" text NOT NULL,
  "version" text NOT NULL,
  "source_url" text NOT NULL,
  "announced_at" text,
  "retrieved_at" text NOT NULL,
  "available_at" text NOT NULL,
  "period_end" text NOT NULL,
  "raw_hash" text NOT NULL,
  "raw_path" text NOT NULL,
  "metadata" text NOT NULL,
  PRIMARY KEY ("id"),
  FOREIGN KEY ("company_id") REFERENCES earnings."companies"("company_id"),
  UNIQUE(source,document_id,version)
);

ALTER TABLE earnings."filings" ENABLE ROW LEVEL SECURITY;

ALTER TABLE earnings."filings" FORCE ROW LEVEL SECURITY;

CREATE TABLE earnings."financials" (
  "id" text NOT NULL,
  "filing_id" text,
  "metric" text NOT NULL,
  "tag" text NOT NULL,
  "context" text NOT NULL,
  "value" text,
  "unit" text NOT NULL,
  "currency" text,
  "period_start" text NOT NULL,
  "period_end" text NOT NULL,
  "basis" text NOT NULL,
  "kind" text NOT NULL,
  "scope" text NOT NULL,
  "accounting" text NOT NULL,
  "one_off" text NOT NULL,
  "page" text NOT NULL,
  "status" text NOT NULL,
  "available_at" text NOT NULL,
  "metadata" text NOT NULL,
  PRIMARY KEY ("id"),
  FOREIGN KEY ("filing_id") REFERENCES earnings."filings"("id")
);

ALTER TABLE earnings."financials" ENABLE ROW LEVEL SECURITY;

ALTER TABLE earnings."financials" FORCE ROW LEVEL SECURITY;

CREATE TABLE earnings."prices" (
  "id" text NOT NULL,
  "company_id" text,
  "session" text NOT NULL,
  "available_at" text NOT NULL,
  "version" text NOT NULL,
  "metadata" text NOT NULL,
  PRIMARY KEY ("id"),
  FOREIGN KEY ("company_id") REFERENCES earnings."companies"("company_id")
);

ALTER TABLE earnings."prices" ENABLE ROW LEVEL SECURITY;

ALTER TABLE earnings."prices" FORCE ROW LEVEL SECURITY;

CREATE TABLE earnings."corporate_actions" (
  "id" text NOT NULL,
  "company_id" text,
  "effective_at" text NOT NULL,
  "known_at" text NOT NULL,
  "metadata" text NOT NULL,
  PRIMARY KEY ("id"),
  FOREIGN KEY ("company_id") REFERENCES earnings."companies"("company_id")
);

ALTER TABLE earnings."corporate_actions" ENABLE ROW LEVEL SECURITY;

ALTER TABLE earnings."corporate_actions" FORCE ROW LEVEL SECURITY;

CREATE TABLE earnings."valuations" (
  "id" text NOT NULL,
  "company_id" text,
  "observed_at" text NOT NULL,
  "available_at" text NOT NULL,
  "metadata" text NOT NULL,
  PRIMARY KEY ("id"),
  FOREIGN KEY ("company_id") REFERENCES earnings."companies"("company_id")
);

ALTER TABLE earnings."valuations" ENABLE ROW LEVEL SECURITY;

ALTER TABLE earnings."valuations" FORCE ROW LEVEL SECURITY;

CREATE TABLE earnings."scorecards" (
  "id" text NOT NULL,
  "filing_id" text,
  "scored_at" text NOT NULL,
  "input_json" text NOT NULL,
  "result_json" text NOT NULL,
  PRIMARY KEY ("id"),
  FOREIGN KEY ("filing_id") REFERENCES earnings."filings"("id")
);

ALTER TABLE earnings."scorecards" ENABLE ROW LEVEL SECURITY;

ALTER TABLE earnings."scorecards" FORCE ROW LEVEL SECURITY;

CREATE TABLE earnings."decisions" (
  "id" text NOT NULL,
  "scorecard_id" text,
  "metadata" text NOT NULL,
  PRIMARY KEY ("id"),
  FOREIGN KEY ("scorecard_id") REFERENCES earnings."scorecards"("id")
);

ALTER TABLE earnings."decisions" ENABLE ROW LEVEL SECURITY;

ALTER TABLE earnings."decisions" FORCE ROW LEVEL SECURITY;

CREATE TABLE earnings."backtest_runs" (
  "id" text NOT NULL,
  "metadata" text NOT NULL,
  PRIMARY KEY ("id")
);

ALTER TABLE earnings."backtest_runs" ENABLE ROW LEVEL SECURITY;

ALTER TABLE earnings."backtest_runs" FORCE ROW LEVEL SECURITY;

CREATE TABLE earnings."backtest_trades" (
  "run_id" text NOT NULL,
  "id" text NOT NULL,
  "metadata" text NOT NULL,
  PRIMARY KEY ("run_id","id"),
  FOREIGN KEY ("run_id") REFERENCES earnings."backtest_runs"("id")
);

ALTER TABLE earnings."backtest_trades" ENABLE ROW LEVEL SECURITY;

ALTER TABLE earnings."backtest_trades" FORCE ROW LEVEL SECURITY;

CREATE TABLE earnings."backtest_metrics" (
  "run_id" text NOT NULL,
  "id" text NOT NULL,
  "metadata" text NOT NULL,
  PRIMARY KEY ("run_id","id"),
  FOREIGN KEY ("run_id") REFERENCES earnings."backtest_runs"("id")
);

ALTER TABLE earnings."backtest_metrics" ENABLE ROW LEVEL SECURITY;

ALTER TABLE earnings."backtest_metrics" FORCE ROW LEVEL SECURITY;

CREATE TABLE earnings."backtest_equity" (
  "run_id" text NOT NULL,
  "id" text NOT NULL,
  "metadata" text NOT NULL,
  PRIMARY KEY ("run_id","id"),
  FOREIGN KEY ("run_id") REFERENCES earnings."backtest_runs"("id")
);

ALTER TABLE earnings."backtest_equity" ENABLE ROW LEVEL SECURITY;

ALTER TABLE earnings."backtest_equity" FORCE ROW LEVEL SECURITY;

CREATE TABLE earnings."intake_runs" (
  "id" text NOT NULL,
  "company_id" text,
  "started_at" text,
  "finished_at" text,
  "status" text,
  "error" text,
  PRIMARY KEY ("id")
);

ALTER TABLE earnings."intake_runs" ENABLE ROW LEVEL SECURITY;

ALTER TABLE earnings."intake_runs" FORCE ROW LEVEL SECURITY;

CREATE TABLE earnings."ai_jobs" (
  "id" text NOT NULL,
  "metadata" text NOT NULL,
  PRIMARY KEY ("id")
);

ALTER TABLE earnings."ai_jobs" ENABLE ROW LEVEL SECURITY;

ALTER TABLE earnings."ai_jobs" FORCE ROW LEVEL SECURITY;

CREATE TABLE earnings."daily_runs" (
  "day" text NOT NULL,
  "started_at" text,
  "finished_at" text,
  "metadata" text,
  PRIMARY KEY ("day")
);

ALTER TABLE earnings."daily_runs" ENABLE ROW LEVEL SECURITY;

ALTER TABLE earnings."daily_runs" FORCE ROW LEVEL SECURITY;

CREATE TABLE earnings."daily_observations" (
  "day" text NOT NULL,
  "company_id" text NOT NULL,
  "kind" text NOT NULL,
  "status" text,
  "acquired_at" text,
  "source_url" text,
  "version" text,
  "payload" text,
  PRIMARY KEY ("day","company_id","kind")
);

ALTER TABLE earnings."daily_observations" ENABLE ROW LEVEL SECURITY;

ALTER TABLE earnings."daily_observations" FORCE ROW LEVEL SECURITY;

CREATE TABLE earnings."daily_attempts" (
  "id" text NOT NULL,
  "day" text,
  "company_id" text,
  "kind" text,
  "acquired_at" text,
  "status" text,
  "payload" text,
  PRIMARY KEY ("id")
);

ALTER TABLE earnings."daily_attempts" ENABLE ROW LEVEL SECURITY;

ALTER TABLE earnings."daily_attempts" FORCE ROW LEVEL SECURITY;

CREATE TABLE earnings."daily_announcements" (
  "id" text NOT NULL,
  "company_id" text,
  "document_id" text,
  "accepted_at" text,
  "first_seen_at" text,
  "source_url" text,
  "version" text,
  "payload" text,
  PRIMARY KEY ("id")
);

ALTER TABLE earnings."daily_announcements" ENABLE ROW LEVEL SECURITY;

ALTER TABLE earnings."daily_announcements" FORCE ROW LEVEL SECURITY;

CREATE TABLE earnings."daily_guidance" (
  "id" text NOT NULL,
  "company_id" text,
  "document_id" text,
  "acquired_at" text,
  "source_url" text,
  "version" text,
  "status" text,
  "payload" text,
  PRIMARY KEY ("id")
);

ALTER TABLE earnings."daily_guidance" ENABLE ROW LEVEL SECURITY;

ALTER TABLE earnings."daily_guidance" FORCE ROW LEVEL SECURITY;

CREATE TABLE earnings."market_history" (
  "id" text NOT NULL,
  "company_id" text,
  "session_date" text,
  "acquired_at" text,
  "source_url" text,
  "version" text,
  "payload" text,
  PRIMARY KEY ("id")
);

ALTER TABLE earnings."market_history" ENABLE ROW LEVEL SECURITY;

ALTER TABLE earnings."market_history" FORCE ROW LEVEL SECURITY;

CREATE TABLE earnings."market_history_events" (
  "id" text NOT NULL,
  "company_id" text,
  "event_date" text,
  "acquired_at" text,
  "source_url" text,
  "version" text,
  "payload" text,
  PRIMARY KEY ("id")
);

ALTER TABLE earnings."market_history_events" ENABLE ROW LEVEL SECURITY;

ALTER TABLE earnings."market_history_events" FORCE ROW LEVEL SECURITY;


-- No success replacement or deletion through the mirror. Repeated identical rows
-- are accepted. A stale/changed success is returned unchanged; the client verifies
-- the returned representation before checkpointing and reports a conflict.
CREATE FUNCTION earnings.preserve_evidence() RETURNS trigger
LANGUAGE plpgsql SECURITY INVOKER SET search_path = pg_catalog, earnings AS $$
BEGIN
  IF TG_OP = 'DELETE' THEN RAISE EXCEPTION 'mirror_delete_forbidden' USING ERRCODE='23514'; END IF;
  IF NEW IS NOT DISTINCT FROM OLD THEN RETURN NEW; END IF;
  IF TG_TABLE_NAME = 'daily_observations' THEN
    IF OLD.status = 'succeeded' THEN RETURN OLD; END IF;
  END IF;
  IF TG_TABLE_NAME NOT IN ('companies','source_policies','daily_runs','daily_observations','daily_announcements','intake_runs') THEN
    RAISE EXCEPTION 'immutable_mirror_row' USING ERRCODE='23514';
  END IF;
  RETURN NEW;
END $$;


CREATE TRIGGER preserve_evidence BEFORE UPDATE OR DELETE ON earnings."companies" FOR EACH ROW EXECUTE FUNCTION earnings.preserve_evidence();

CREATE TRIGGER preserve_evidence BEFORE UPDATE OR DELETE ON earnings."company_identifiers" FOR EACH ROW EXECUTE FUNCTION earnings.preserve_evidence();

CREATE TRIGGER preserve_evidence BEFORE UPDATE OR DELETE ON earnings."universe_memberships" FOR EACH ROW EXECUTE FUNCTION earnings.preserve_evidence();

CREATE TRIGGER preserve_evidence BEFORE UPDATE OR DELETE ON earnings."source_policies" FOR EACH ROW EXECUTE FUNCTION earnings.preserve_evidence();

CREATE TRIGGER preserve_evidence BEFORE UPDATE OR DELETE ON earnings."filings" FOR EACH ROW EXECUTE FUNCTION earnings.preserve_evidence();

CREATE TRIGGER preserve_evidence BEFORE UPDATE OR DELETE ON earnings."financials" FOR EACH ROW EXECUTE FUNCTION earnings.preserve_evidence();

CREATE TRIGGER preserve_evidence BEFORE UPDATE OR DELETE ON earnings."prices" FOR EACH ROW EXECUTE FUNCTION earnings.preserve_evidence();

CREATE TRIGGER preserve_evidence BEFORE UPDATE OR DELETE ON earnings."corporate_actions" FOR EACH ROW EXECUTE FUNCTION earnings.preserve_evidence();

CREATE TRIGGER preserve_evidence BEFORE UPDATE OR DELETE ON earnings."valuations" FOR EACH ROW EXECUTE FUNCTION earnings.preserve_evidence();

CREATE TRIGGER preserve_evidence BEFORE UPDATE OR DELETE ON earnings."scorecards" FOR EACH ROW EXECUTE FUNCTION earnings.preserve_evidence();

CREATE TRIGGER preserve_evidence BEFORE UPDATE OR DELETE ON earnings."decisions" FOR EACH ROW EXECUTE FUNCTION earnings.preserve_evidence();

CREATE TRIGGER preserve_evidence BEFORE UPDATE OR DELETE ON earnings."backtest_runs" FOR EACH ROW EXECUTE FUNCTION earnings.preserve_evidence();

CREATE TRIGGER preserve_evidence BEFORE UPDATE OR DELETE ON earnings."backtest_trades" FOR EACH ROW EXECUTE FUNCTION earnings.preserve_evidence();

CREATE TRIGGER preserve_evidence BEFORE UPDATE OR DELETE ON earnings."backtest_metrics" FOR EACH ROW EXECUTE FUNCTION earnings.preserve_evidence();

CREATE TRIGGER preserve_evidence BEFORE UPDATE OR DELETE ON earnings."backtest_equity" FOR EACH ROW EXECUTE FUNCTION earnings.preserve_evidence();

CREATE TRIGGER preserve_evidence BEFORE UPDATE OR DELETE ON earnings."intake_runs" FOR EACH ROW EXECUTE FUNCTION earnings.preserve_evidence();

CREATE TRIGGER preserve_evidence BEFORE UPDATE OR DELETE ON earnings."ai_jobs" FOR EACH ROW EXECUTE FUNCTION earnings.preserve_evidence();

CREATE TRIGGER preserve_evidence BEFORE UPDATE OR DELETE ON earnings."daily_runs" FOR EACH ROW EXECUTE FUNCTION earnings.preserve_evidence();

CREATE TRIGGER preserve_evidence BEFORE UPDATE OR DELETE ON earnings."daily_observations" FOR EACH ROW EXECUTE FUNCTION earnings.preserve_evidence();

CREATE TRIGGER preserve_evidence BEFORE UPDATE OR DELETE ON earnings."daily_attempts" FOR EACH ROW EXECUTE FUNCTION earnings.preserve_evidence();

CREATE TRIGGER preserve_evidence BEFORE UPDATE OR DELETE ON earnings."daily_announcements" FOR EACH ROW EXECUTE FUNCTION earnings.preserve_evidence();

CREATE TRIGGER preserve_evidence BEFORE UPDATE OR DELETE ON earnings."daily_guidance" FOR EACH ROW EXECUTE FUNCTION earnings.preserve_evidence();

CREATE TRIGGER preserve_evidence BEFORE UPDATE OR DELETE ON earnings."market_history" FOR EACH ROW EXECUTE FUNCTION earnings.preserve_evidence();

CREATE TRIGGER preserve_evidence BEFORE UPDATE OR DELETE ON earnings."market_history_events" FOR EACH ROW EXECUTE FUNCTION earnings.preserve_evidence();

CREATE INDEX daily_price_history ON earnings.daily_attempts(company_id,kind,day,acquired_at);

CREATE INDEX history_session ON earnings.market_history(company_id,session_date,acquired_at);

CREATE INDEX financial_asof ON earnings.financials(metric,period_end,available_at);

-- Reference price observations, not fills. All source/version/acquisition fields
-- remain visible. Prices in a pending item can still describe an earlier session.
CREATE VIEW earnings.observed_prices WITH (security_invoker=true) AS
WITH candidates AS (
 SELECT company_id, payload::jsonb->>'trade_date' AS session_date,
        acquired_at, payload::jsonb->>'source_url' AS source_url,
        payload::jsonb->>'version' AS version, payload::jsonb->>'close' AS close_text,
        'daily_attempt'::text AS provenance
 FROM earnings.daily_attempts WHERE kind='price' AND payload::jsonb ? 'close'
 UNION ALL
 SELECT company_id, session_date, acquired_at, source_url, version,
        payload::jsonb->'original'->>'c', 'historical_aggregate'::text
 FROM earnings.market_history
), ranked AS (
 SELECT *, row_number() OVER (PARTITION BY company_id,session_date ORDER BY acquired_at,provenance,version) AS n
 FROM candidates
 WHERE close_text ~ '^[0-9]+(\.[0-9]+)?$' AND close_text::numeric>0
)
SELECT company_id, session_date, acquired_at, source_url, version,
       close_text::numeric AS close, provenance
FROM ranked WHERE n=1;

-- Seven/thirty/ninety CALENDAR days, first observed session on/after target.
-- The baseline MUST have been acquired by the recorded score cutoff; a later
-- backfill cannot supply the entry price. This is a reference-price answer,
-- without fees, taxes, dividends or split adjustment, never strategy performance.
CREATE VIEW earnings.snapshot_outcomes WITH (security_invoker=true) AS
SELECT s.day, s.company_id, c.metadata::jsonb->>'role' AS company_role,
       s.kind,s.status,s.payload::jsonb->'score'->'result'->>'band' AS score_band,
       s.acquired_at AS snapshot_at,s.source_url,s.version,
       s.payload AS snapshot_payload,h.days AS horizon_calendar_days,
       b.session_date AS baseline_session,b.close AS baseline_close,
       b.acquired_at AS baseline_acquired_at,b.source_url AS baseline_source_url,
       b.version AS baseline_version,
       f.session_date AS outcome_session,f.close AS outcome_close,
       f.acquired_at AS outcome_acquired_at,f.source_url AS outcome_source_url,
       f.version AS outcome_version,
       CASE WHEN b.close>0 AND f.close IS NOT NULL THEN f.close/b.close-1 END AS raw_price_return,
       CASE WHEN b.close IS NULL THEN 'baseline_unavailable_at_snapshot'
            WHEN f.close IS NULL THEN 'outcome_not_observed' ELSE 'reference_only' END AS outcome_status,
       'raw_reference_no_actions_costs_or_tax'::text AS limitation
FROM earnings.daily_observations s
JOIN earnings.companies c ON c.company_id=s.company_id
CROSS JOIN (VALUES (7),(30),(90)) h(days)
LEFT JOIN LATERAL (
 SELECT p.* FROM earnings.observed_prices p WHERE p.company_id=s.company_id
 AND p.acquired_at::timestamptz<=s.acquired_at::timestamptz
 AND p.session_date::date<=(s.acquired_at::timestamptz AT TIME ZONE 'America/New_York')::date
 ORDER BY p.session_date DESC LIMIT 1
) b ON true
LEFT JOIN LATERAL (
 SELECT p.* FROM earnings.observed_prices p WHERE p.company_id=s.company_id
 AND p.session_date::date>=((s.acquired_at::timestamptz AT TIME ZONE 'America/New_York')::date+h.days)
 AND p.acquired_at::timestamptz>=s.acquired_at::timestamptz
 ORDER BY p.session_date,p.acquired_at LIMIT 1
) f ON true
WHERE s.kind='score' AND c.metadata::jsonb->>'role' IN ('observe','benchmark');


REVOKE ALL ON ALL TABLES IN SCHEMA earnings FROM PUBLIC, anon, authenticated;

REVOKE ALL ON ALL FUNCTIONS IN SCHEMA earnings FROM PUBLIC, anon, authenticated;

REVOKE ALL ON ALL TABLES IN SCHEMA earnings FROM service_role;

REVOKE ALL ON ALL FUNCTIONS IN SCHEMA earnings FROM service_role;

GRANT SELECT ON ALL TABLES IN SCHEMA earnings TO service_role;

GRANT INSERT, UPDATE ON earnings."companies" TO service_role;

GRANT INSERT, UPDATE ON earnings."company_identifiers" TO service_role;

GRANT INSERT, UPDATE ON earnings."universe_memberships" TO service_role;

GRANT INSERT, UPDATE ON earnings."source_policies" TO service_role;

GRANT INSERT, UPDATE ON earnings."filings" TO service_role;

GRANT INSERT, UPDATE ON earnings."financials" TO service_role;

GRANT INSERT, UPDATE ON earnings."prices" TO service_role;

GRANT INSERT, UPDATE ON earnings."corporate_actions" TO service_role;

GRANT INSERT, UPDATE ON earnings."valuations" TO service_role;

GRANT INSERT, UPDATE ON earnings."scorecards" TO service_role;

GRANT INSERT, UPDATE ON earnings."decisions" TO service_role;

GRANT INSERT, UPDATE ON earnings."backtest_runs" TO service_role;

GRANT INSERT, UPDATE ON earnings."backtest_trades" TO service_role;

GRANT INSERT, UPDATE ON earnings."backtest_metrics" TO service_role;

GRANT INSERT, UPDATE ON earnings."backtest_equity" TO service_role;

GRANT INSERT, UPDATE ON earnings."intake_runs" TO service_role;

GRANT INSERT, UPDATE ON earnings."ai_jobs" TO service_role;

GRANT INSERT, UPDATE ON earnings."daily_runs" TO service_role;

GRANT INSERT, UPDATE ON earnings."daily_observations" TO service_role;

GRANT INSERT, UPDATE ON earnings."daily_attempts" TO service_role;

GRANT INSERT, UPDATE ON earnings."daily_announcements" TO service_role;

GRANT INSERT, UPDATE ON earnings."daily_guidance" TO service_role;

GRANT INSERT, UPDATE ON earnings."market_history" TO service_role;

GRANT INSERT, UPDATE ON earnings."market_history_events" TO service_role;

GRANT EXECUTE ON ALL FUNCTIONS IN SCHEMA earnings TO service_role;

NOTIFY pgrst, 'reload schema';

COMMIT;
