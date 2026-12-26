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
