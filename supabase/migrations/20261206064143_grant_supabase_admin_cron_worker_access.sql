-- Supabase's pg_cron launcher runs as supabase_admin.
-- Preserve its internal access while keeping client roles excluded.
GRANT USAGE ON SCHEMA cron TO supabase_admin;
GRANT ALL PRIVILEGES ON ALL TABLES IN SCHEMA cron TO supabase_admin;
GRANT ALL PRIVILEGES ON ALL SEQUENCES IN SCHEMA cron TO supabase_admin;
GRANT EXECUTE ON ALL FUNCTIONS IN SCHEMA cron TO supabase_admin;
GRANT USAGE ON SCHEMA net TO supabase_admin;
GRANT ALL PRIVILEGES ON ALL TABLES IN SCHEMA net TO supabase_admin;
GRANT ALL PRIVILEGES ON ALL SEQUENCES IN SCHEMA net TO supabase_admin;
GRANT EXECUTE ON ALL FUNCTIONS IN SCHEMA net TO supabase_admin;
