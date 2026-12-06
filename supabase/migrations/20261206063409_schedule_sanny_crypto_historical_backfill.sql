-- Reassert extension privileges and configure the bounded backfill schedule.
CREATE EXTENSION IF NOT EXISTS pg_cron WITH SCHEMA pg_catalog;
CREATE EXTENSION IF NOT EXISTS pg_net WITH SCHEMA extensions;

REVOKE ALL ON SCHEMA cron FROM PUBLIC;
GRANT USAGE ON SCHEMA cron TO postgres;
GRANT ALL PRIVILEGES ON ALL TABLES IN SCHEMA cron TO postgres;
REVOKE ALL ON SCHEMA net FROM PUBLIC;
GRANT USAGE ON SCHEMA net TO postgres;
GRANT ALL PRIVILEGES ON ALL TABLES IN SCHEMA net TO postgres;
GRANT ALL PRIVILEGES ON ALL SEQUENCES IN SCHEMA net TO postgres;
GRANT EXECUTE ON ALL FUNCTIONS IN SCHEMA net TO postgres;

SELECT cron.schedule(
  'sanny-crypto-historical-backfill',
  '*/5 * * * *',
  $cron$
    WITH request_data AS (
      SELECT
        '{"source": "supabase-cron"}'::jsonb AS payload,
        extract(epoch from clock_timestamp())::bigint::text AS timestamp_text,
        (SELECT decrypted_secret FROM vault.decrypted_secrets
         WHERE name = 'render_backfill_token') AS shared_secret,
        (SELECT decrypted_secret FROM vault.decrypted_secrets
         WHERE name = 'render_backfill_url') AS endpoint_url
    )
    SELECT net.http_post(
      url := endpoint_url,
      headers := jsonb_build_object(
        'Content-Type', 'application/json',
        'X-Backfill-Timestamp', timestamp_text,
        'X-Backfill-Signature', encode(
          extensions.hmac(
            convert_to(timestamp_text || '.' || payload::text, 'UTF8'),
            convert_to(shared_secret, 'UTF8'),
            'sha256'
          ),
          'hex'
        )
      ),
      body := payload,
      timeout_milliseconds := 600000
    ) AS request_id
    FROM request_data;
  $cron$
);

SELECT cron.schedule(
  'sanny-crypto-cron-history-cleanup',
  '0 3 * * *',
  $cleanup$
    DELETE FROM cron.job_run_details
    WHERE end_time < now() - interval '7 days';
  $cleanup$
);
