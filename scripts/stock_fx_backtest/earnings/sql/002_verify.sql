-- Read-only checks after authorized application, using an administrative session.
-- All 24 base tables should have both RLS flags true and no anon/auth policies.
SELECT tablename,rowsecurity FROM pg_catalog.pg_tables WHERE schemaname='earnings' ORDER BY tablename;
SELECT c.relname,c.relrowsecurity,c.relforcerowsecurity
FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
WHERE n.nspname='earnings' AND c.relkind='r';
SELECT * FROM pg_catalog.pg_policies WHERE schemaname='earnings'; -- expected zero
SELECT grantee,table_name,privilege_type FROM information_schema.table_privileges
WHERE table_schema='earnings' AND grantee IN ('PUBLIC','anon','authenticated'); -- zero
SELECT grantee,routine_name,privilege_type FROM information_schema.routine_privileges
WHERE routine_schema='earnings' AND grantee IN ('PUBLIC','anon','authenticated'); -- zero
SELECT nspacl FROM pg_catalog.pg_namespace WHERE nspname='earnings';
-- REST separately: use service_role + earnings schema; anon/authenticated MUST
-- fail on both a base table and snapshot_outcomes. Do not save token/header logs.
