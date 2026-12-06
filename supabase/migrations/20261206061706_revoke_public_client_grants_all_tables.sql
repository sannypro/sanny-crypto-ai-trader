-- Every table in the public schema is accessed only by the application backend.
-- Keep RLS enabled and revoke inherited client/public table privileges.
REVOKE ALL PRIVILEGES ON ALL TABLES IN SCHEMA public FROM anon, authenticated, PUBLIC;
