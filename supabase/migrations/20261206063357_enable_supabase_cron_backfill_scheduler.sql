-- Enable the Supabase-managed scheduler and async HTTP client for bounded
-- Render backfill cycles. The endpoint secret stays in Supabase Vault and is
-- used only to create a timestamped HMAC; the raw secret is never sent in HTTP.
CREATE EXTENSION IF NOT EXISTS pg_cron WITH SCHEMA pg_catalog;
CREATE EXTENSION IF NOT EXISTS pg_net WITH SCHEMA extensions;

SELECT cron.schedule(
  'sanny-crypto-historical-backfill',
  '*/5 * * * *',
  $backfill$
    WITH request_data AS (
      SELECT
        '{"source": "supabase-cron"}'::jsonb AS payload,
        extract(epoch from clock_timestamp())::bigint::text AS timestamp_text,
        (
          SELECT decrypted_secret
          FROM vault.decrypted_secrets
          WHERE name = 'render_backfill_token'
        ) AS shared_secret,
        (
          SELECT decrypted_secret
          FROM vault.decrypted_secrets
          WHERE name = 'render_backfill_url'
        ) AS endpoint_url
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
      timeout_milliseconds := 90000
    ) AS request_id
    FROM request_data;
  $backfill$
);
