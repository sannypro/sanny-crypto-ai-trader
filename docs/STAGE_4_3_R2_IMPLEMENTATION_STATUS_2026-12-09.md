# Stage 4.3 — R2 archive adapter implementation status

**Status:** isolated implementation complete; pull request open and unmerged.  
**Branch:** `feat/stage-4-3-r2-archive-adapter`  
**Base:** `main` at `16dee256cd1cc26487a49277e96cc7896cb45c15`  
**PR:** https://github.com/sannypro/sanny-crypto-ai-trader/pull/226  
**Latest implementation head at report time:** `927e9d32d520d526150cc9ed3ad3feaed71dec79`

## Implemented

- R2 settings default to disabled; secret keys are typed as `SecretStr`.
- An S3-compatible Cloudflare R2 client uses SigV4, bounded timeouts, and SDK retries.
- An authenticated, read-only bucket probe uses `ListObjectsV2(MaxKeys=1)`; it does not upload, overwrite, or delete.
- The market-event repository provides bounded, keyset-paginated reads for `bitbank` `rest_historical` candle rows only.
- The archive query deliberately preserves every revision rather than applying the hot-read path's latest-revision deduplication.
- Canonical JSONL/gzip batches, content-addressed data keys, manifests, SHA-256, byte-count checks, HEAD checks, and full read-back verification are implemented.
- The manifest is published only after the data object has passed its own HEAD and read-back hash checks.
- A one-page exporter helper exists but is neither scheduled nor exposed through a write endpoint. It requires `R2_ARCHIVE_ENABLED=true`.

## CI evidence

The latest code-and-inventory head's required checks completed successfully:
- Ruff: passed.
- Pytest: **555 passed, 8 skipped**.
- Build: passed.
- Disposable PostgreSQL checkpoint schema rehearsal: passed.
- Reachable Git history scan: passed.
- GitGuardian: passed.

The first pytest run exposed one incorrect test expectation for a single-row batch. The fixture was corrected to create an actual payload/event pair mismatch; the full suite then passed.

## Production state and safety boundary

- Render service is on `main`; this feature branch has not been deployed.
- Render has the seven `R2_*` variable names; the secure variable endpoint does not expose their values.
- `R2_ARCHIVE_ENABLED` was initially saved as `false`; no tool-visible value readback exists, so verify it remains false in the Dashboard before any later write test.
- The new probe route is not yet live because this PR is not merged. No real R2 authentication or bucket access has yet been verified.
- No archive object or manifest has been uploaded.
- No source row, bucket object, or production data has been deleted.
- No read-path cutover, retention change, scheduler change, or trading-mode change has been made.
- Paper mode and live-trading prohibition remain unchanged.

## Remaining acceptance steps

1. Review and merge this PR under the repository's normal approval process; then verify Render's deployment is live.
2. Confirm the production setting `R2_ARCHIVE_ENABLED=false`, then call the authenticated read-only bucket probe using the existing operator token. Record only success/failure, never credentials.
3. Add a bounded dry-run inventory that reports eligible date/pair/interval partitions, source row counts, and payload-byte estimates without sending objects to R2.
4. Obtain explicit approval for one single-partition test upload to the existing `sanny-crypto-ai-archive` bucket under `market-events/v1`.
5. Restore that uploaded object into a disposable PostgreSQL database and compare exact event IDs, all event fields, row counts, timestamp bounds, and revision ordering.
6. Keep source retention/deletion and production cadence entirely separate; obtain another explicit approval before any deletion or pruning proposal.

Until the restore acceptance is complete, Supabase remains the authoritative operational store. R2 export stays opt-in and no automated archive schedule is installed.
