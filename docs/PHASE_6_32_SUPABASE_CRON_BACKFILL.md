# Phase 6.32 — Supabase Cron-triggered historical backfill

## Why

The Render service currently runs on the Free web-service plan. Free web services can spin down after 15 minutes without inbound traffic, so an in-process five-minute background loop cannot be relied on to complete a multi-hour historical backfill when the dashboard is idle.

## Design

- Keep the existing bounded HistoricalBackfillWorker and persistent per-task database claims.
- Add a token-authenticated POST `/api/v1/market-data/backfill/cycle` endpoint. It executes exactly one bounded cycle (maximum 12 pair/date/timeframe tasks).
- The endpoint authenticates a fixed JSON payload with an HMAC-SHA256 signature and a five-minute timestamp window. The shared `BACKFILL_ADMIN_TOKEN` remains only in Render environment variables and Supabase Vault; it is never sent as an HTTP header.
- Supabase Cron computes the signature inside Postgres with the already-installed `pgcrypto` extension and invokes Render using `pg_net`. Only the timestamp and signature enter the HTTP request queue.
- When `BACKFILL_ADMIN_TOKEN` is configured, disable the in-process backfill loop and let Supabase Cron trigger one cycle every five minutes. Without the token, the existing local worker loop remains the default.
- Use an in-process cycle lock to avoid duplicate triggers within one service instance. Existing persistent task claims remain the cross-process coordination layer.

## Supabase Cron setup

The project currently has `pgcrypto` installed in the `extensions` schema. Enable the supported `pg_cron` and `pg_net` extensions (the latter in the `extensions` schema), then create the job below. The two Vault entries already exist:

- `render_backfill_url`: the Render cycle endpoint URL
- `render_backfill_token`: the same 64-character secret as Render's `BACKFILL_ADMIN_TOKEN`

```sql
create extension if not exists pg_cron with schema pg_catalog;
create extension if not exists pg_net with schema extensions;

-- Keep the scheduler and HTTP queue private to the database owner.
revoke all on schema cron from public;
grant usage on schema cron to postgres;
grant all privileges on all tables in schema cron to postgres;
revoke all on schema net from public;
grant usage on schema net to postgres;
grant all privileges on all tables in schema net to postgres;
grant all privileges on all sequences in schema net to postgres;

select cron.schedule(
  'sanny-crypto-historical-backfill',
  '*/5 * * * *',
  $cron$
    with request_data as (
      select
        '{"source": "supabase-cron"}'::jsonb as payload,
        extract(epoch from clock_timestamp())::bigint::text as timestamp_text,
        (select decrypted_secret from vault.decrypted_secrets
         where name = 'render_backfill_token') as shared_secret,
        (select decrypted_secret from vault.decrypted_secrets
         where name = 'render_backfill_url') as endpoint_url
    )
    select net.http_post(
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
    ) as request_id
    from request_data;
  $cron$
);
```

select cron.schedule(
  'sanny-crypto-cron-history-cleanup',
  '0 3 * * *',
  $delete from cron.job_run_details
    where end_time < now() - interval '7 days'$
);

Inspect job delivery using `cron.job`, `cron.job_run_details`, and `net._http_response`. Do not select or print decrypted Vault secret values. Keep only the timestamp and signature in request headers. The bounded worker uses the shared persistent task claims, so duplicate HTTP attempts do not process the same pair/date/timeframe task concurrently.

## Safety

- Public Bitbank market-data GET requests only.
- No private Bitbank account endpoints, orders, withdrawals, paper entries, or live execution.
- Existing scanner trade eligibility, Python strategy gates, Gemini checks, portfolio risk controls, and 12-task cycle budget are unchanged.
- The endpoint returns only the bounded cycle summary; it does not expose secrets or account data.
