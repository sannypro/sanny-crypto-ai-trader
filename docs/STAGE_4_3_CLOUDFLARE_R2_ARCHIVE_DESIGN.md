# Stage 4.3 — Cloudflare R2 archive design and implementation gate

**Status:** design discovery only; no exporter, bucket operation, production write, or retention/delete action has been performed.  
**Repository head audited:** `16dee256cd1cc26487a49277e96cc7896cb45c15`  
**Production snapshot:** 2026-12-09 09:36 UTC  
**Storage target:** the user's already-existing Cloudflare R2 bucket. Do not provision another object-storage service.

## 1. Entry gate from Stage 4.2

PR #224 is merged and deployed. The production checkpoint table exists with RLS enabled and backend-only grants. The current 43-pair × 9-day × 3-interval grid is 1,161/1,161 exact cells, with 705,888/705,888 expected distinct timestamps; 43/43 pairs pass the configured history and 1m freshness thresholds.

The deployed five-minute worker has no current historical backlog. Deterministic fairness tests passed in CI, but sustained fairness under a non-empty production backlog has not been observed. Keep this limitation visible; do not manufacture a production backlog or alter scheduler budgets to create a stress test.

Stage 4.3 may proceed with design and isolated implementation only. It must not delete or truncate source rows, change scheduler cadence, or cut over reads to R2 until a separate restore/retention acceptance.

## 2. Repository and Render discovery

- The default-branch source tree contains no Cloudflare R2, S3, object-storage, or archive implementation.
- `pyproject.toml` currently has no boto3/aiobotocore/S3 client dependency.
- `src/sanny_crypto/config.py` has no R2 settings.
- Render's direct service environment-variable name list contains no `R2_*`, `S3_*`, or `AWS_*` keys. Render's variable-name endpoint excludes variables inherited from linked environment groups, so this is not proof that no linked group contains them.
- The user has confirmed an existing Cloudflare R2 archive target. No bucket name, account ID, endpoint, credential values, or retention policy were exposed in this audit. Never ask for secret values in chat.

Before enabling an exporter, verify in Render Dashboard whether the existing R2 credentials are already supplied through a linked environment group. If not, add them through Render's secure environment UI; never commit or print them.

## 3. Current source sizing (read-only production snapshot)

- `public.market_events`: approximately 572 MB total PostgreSQL relation size, including indexes/TOAST.
- Historical REST candle source rows: 737,382 across 43 pairs.
- `pg_column_size` sum for those rows: approximately 224 MB (234,531,422 bytes; 318.1 bytes/row average). This is a tuple-payload estimate, not a compressed upload-size promise.
- Current hot table also contains socket ticker/trade events and aggregated-trade candles. These are not automatically included in the first archive scope.

## 4. Proposed first archive scope

Archive only append-only `market_events` rows where `event_type='candle'` and `source='rest_historical'` in the first implementation.

- Preserve every source row, including multiple revisions for the same pair/interval/timestamp. Do not collapse to the latest revision during archival; the hot read path already chooses the latest revision by `received_at_ms DESC, event_id DESC`.
- Keep UTC timestamp milliseconds, event ID, exchange, pair, event type, source, received timestamp, sequence ID, and the complete payload.
- Partition the logical export by UTC event date, normalized pair, and interval.
- Do not archive ticker/trade socket events, paper ledger/account data, credentials, or private exchange data in this first slice.
- No source deletion, retention pruning, or read-path cutover is in scope.

## 5. Object layout and integrity

Proposed immutable object layout:

```text
<configured-prefix>/market-events/v1/
  exchange=bitbank/
    event_date=YYYY-MM-DD/
      interval=1min|5min|15min/
        pair=<pair>/
          batch=<stable-batch-id>.jsonl.gz
          batch=<stable-batch-id>.manifest.json
```

Use deterministic canonical JSON Lines, UTF-8, gzip, and stable row ordering by `pair, interval, event_timestamp_ms, received_at_ms, event_id`. The batch ID must include the closed UTC date/partition and a stable source watermark or content digest so a later revision creates a new immutable object rather than silently overwriting an earlier archive.

Each manifest should contain:
- manifest schema version and exporter version;
- source table and exact filter/scope;
- UTC date, pair, interval, and source watermark;
- row count, min/max event timestamp, min/max received timestamp;
- uncompressed and compressed byte counts;
- SHA-256 of the exact uploaded object bytes;
- object key, content encoding/type, and export timestamp.

Upload the data object first. Verify the R2 object with a HEAD request (length and stored checksum metadata); only then upload its manifest. A manifest without a verified data object is invalid. Retries must be idempotent and must not turn a partial upload into a completed archive record.

## 6. Export safety and database load

- Export is disabled by default and must require an explicit `R2_ARCHIVE_ENABLED=true` setting plus a separate authenticated operator trigger.
- Use bounded keyset pagination on a stable, indexed ordering; never load the full candle history into application memory.
- Use a read-only database transaction/snapshot for each bounded batch; set explicit statement and wall-clock timeouts.
- Limit concurrency to one partition initially. Do not compete with 1m candle refresh or the five-minute backfill worker.
- Record per-batch duration, rows, bytes, retries, checksum, and outcome with low-cardinality logs; never log credentials or full candle payloads.
- A failed upload must remain retryable. A manifest is the commit marker, not an optimistic scheduler status.
- Do not create a Supabase checkpoint row for an object until the uploaded object and manifest are verified. Keep archive metadata separate from backfill fingerprints.

## 7. Restore and retention gates

Before any retention/delete proposal:
1. Restore a representative archived batch into a disposable PostgreSQL schema/database.
2. Verify row count, all required fields, event IDs, timestamp bounds, and SHA-256.
3. Compare exact timestamp sets and revision ordering against the original hot-table snapshot.
4. Prove idempotent repeat restore and partial-upload recovery.
5. Run a documented recovery drill and record measured restore time.
6. Agree a hot-data retention window and recovery-point objective with the user.
7. Obtain separate explicit approval before deleting or pruning any production source rows.

Until all gates pass, R2 is a verified secondary archive only; Supabase remains the authoritative operational read source.

## 8. Configuration contract (names only; no secrets)

Candidate Render environment keys:
- `R2_ARCHIVE_ENABLED` — default `false`;
- `R2_ACCOUNT_ID`;
- `R2_ACCESS_KEY_ID`;
- `R2_SECRET_ACCESS_KEY`;
- `R2_BUCKET_NAME`;
- `R2_ENDPOINT_URL` (or derive from account ID, but use one unambiguous contract);
- `R2_PREFIX`.

Use a dedicated least-privilege R2 token scoped only to the existing archive bucket and required object read/write/list operations. Do not grant bucket administration or delete permission to the exporter. Keep secret values only in Render's secure environment store or a linked environment group.

## 9. Implementation sequence

1. Confirm the existing bucket's non-secret configuration and whether R2 credentials are already present in a linked Render environment group.
2. Add a small storage adapter with a fake/local S3-compatible test endpoint; do not connect it to production by default.
3. Add canonical JSONL/gzip serialization, bounded export pagination, immutable object keys, manifest generation, SHA-256 verification, and idempotent retry tests.
4. Add a dry-run inventory mode that reports eligible partitions/row counts/estimated bytes without uploading.
5. Add an opt-in single-partition test upload to the existing R2 bucket only after the user approves the exact bucket/prefix and export scope.
6. Restore that object into disposable PostgreSQL and verify the full round trip.
7. Only after the restore drill, design the production cadence and retention separately. No automatic deletion.

## 10. Current decision

**Proceed with isolated design/tests only.** The existing R2 bucket is the intended archive destination, but the application currently has no R2 adapter or visible direct Render R2 environment keys. Do not enable production export, create a new bucket/service, change production environment variables, or delete source data as part of this discovery step.
