#!/usr/bin/env python3
"""Compare Stage 2.39 readiness timestamp parsing on an isolated synthetic PostgreSQL DB.

No production/Supabase credentials or data are used. Both SQL variants share the
same fixture, index, parameters, selected rows, and numeric/closed-candle checks.
"""
from __future__ import annotations

import json
import os
import statistics
import time

import psycopg
from psycopg.types.json import Jsonb

DATABASE_URL = os.environ["BENCHMARK_DATABASE_URL"]
ROWS_PER_INTERVAL = int(os.environ.get("ROWS_PER_INTERVAL", "500"))
if not 50 <= ROWS_PER_INTERVAL <= 5000:
    raise SystemExit("ROWS_PER_INTERVAL must be between 50 and 5000")

INTERVALS = {"1min": 60_000, "5min": 300_000, "15min": 900_000}
PAIRS = [f"asset{i:02d}_jpy" for i in range(43)]
PAIR = "asset00_jpy"
NOW_MS = 1_800_000_000_000
REQUIRED = ROWS_PER_INTERVAL

BASE_SQL = """
WITH params AS (SELECT %s::bigint AS now_ms),
interval_config(interval_name, interval_ms, required_count) AS (
    VALUES ('1min', 60000::bigint, %s::bigint),
           ('5min', 300000::bigint, %s::bigint),
           ('15min', 900000::bigint, %s::bigint)
),
selected AS (
    SELECT c.interval_name, c.interval_ms, c.required_count,
           p.now_ms, m.pair, m.event_timestamp_ms,
           m.received_at_ms, m.event_id, m.source, m.payload
    FROM interval_config c CROSS JOIN params p
    CROSS JOIN LATERAL (
        SELECT DISTINCT ON (event_timestamp_ms)
               pair, event_timestamp_ms, received_at_ms,
               event_id, source, payload
        FROM market_events
        WHERE pair = %s AND event_type = 'candle'
          AND payload->>'interval' = c.interval_name
          AND event_timestamp_ms >=
              p.now_ms - c.interval_ms * c.required_count * 2
          AND (source = 'rest_historical'
               OR (payload->>'is_closed')::boolean IS TRUE)
        ORDER BY event_timestamp_ms DESC, received_at_ms DESC, event_id DESC
        LIMIT c.required_count
    ) m
),
parsed AS (
    {parsed_projection}
),
classified AS (
    SELECT interval_name, interval_ms, received_at_ms, event_id,
           {timestamp_expression} AS candle_ts,
           COALESCE(
               {timestamp_validity}
               AND payload_pair = pair
               AND payload_interval = interval_name
               AND {timestamp_nonnegative}
               AND open_value > 0 AND high_value > 0
               AND low_value > 0 AND close_value > 0
               AND volume_value >= 0,
               false
           ) AS valid,
           CASE
             WHEN is_closed = 'false' THEN false
             WHEN is_closed = 'true' THEN true
             WHEN source = 'rest_historical'
               THEN {timestamp_expression} + interval_ms <= now_ms
             ELSE false
           END AS closed
    FROM parsed
)
SELECT interval_name, count(*) AS selected_rows,
       max(candle_ts) AS newest_timestamp,
       count(*) FILTER (WHERE valid AND closed) AS valid_closed_rows
FROM classified
GROUP BY interval_name
ORDER BY interval_name
"""

COMMON_FIELDS = """
    SELECT interval_name, interval_ms, now_ms, pair,
           event_timestamp_ms, received_at_ms, event_id, source,
           payload->>'pair' AS payload_pair,
           payload->>'interval' AS payload_interval,
           payload->>'timestamp' AS payload_timestamp,
           payload->>'is_closed' AS is_closed,
           CASE WHEN payload->>'open' ~ '^[+-]?([0-9]+(\\.[0-9]*)?|\\.[0-9]+)([eE][+-]?[0-9]+)?$'
                THEN (payload->>'open')::numeric END AS open_value,
           CASE WHEN payload->>'high' ~ '^[+-]?([0-9]+(\\.[0-9]*)?|\\.[0-9]+)([eE][+-]?[0-9]+)?$'
                THEN (payload->>'high')::numeric END AS high_value,
           CASE WHEN payload->>'low' ~ '^[+-]?([0-9]+(\\.[0-9]*)?|\\.[0-9]+)([eE][+-]?[0-9]+)?$'
                THEN (payload->>'low')::numeric END AS low_value,
           CASE WHEN payload->>'close' ~ '^[+-]?([0-9]+(\\.[0-9]*)?|\\.[0-9]+)([eE][+-]?[0-9]+)?$'
                THEN (payload->>'close')::numeric END AS close_value,
           CASE WHEN payload->>'volume' ~ '^[+-]?([0-9]+(\\.[0-9]*)?|\\.[0-9]+)([eE][+-]?[0-9]+)?$'
                THEN (payload->>'volume')::numeric END AS volume_value
    FROM selected
"""

OLD_FIELDS = COMMON_FIELDS.replace(
    "    FROM selected",
    "    , CASE WHEN payload->>'timestamp' ~ '^-?[0-9]+$' "
    "THEN (payload->>'timestamp')::bigint END AS candle_ts\\n    FROM selected",
)

OLD_SQL = BASE_SQL.format(
    parsed_projection=OLD_FIELDS,
    timestamp_expression="candle_ts",
    timestamp_validity="candle_ts IS NOT NULL",
    timestamp_nonnegative="candle_ts >= 0",
)

NEW_SQL = BASE_SQL.format(
    parsed_projection=COMMON_FIELDS,
    timestamp_expression="event_timestamp_ms",
    timestamp_validity="payload_timestamp = event_timestamp_ms::text",
    timestamp_nonnegative="event_timestamp_ms >= 0",
)


def seed_database(conn: psycopg.Connection) -> int:
    with conn.cursor() as cur:
        cur.execute("DROP TABLE IF EXISTS market_events")
        cur.execute("""
            CREATE TABLE market_events (
              event_id text PRIMARY KEY,
              pair text NOT NULL,
              event_type text NOT NULL,
              source text NOT NULL,
              event_timestamp_ms bigint NOT NULL,
              received_at_ms bigint NOT NULL,
              payload jsonb NOT NULL
            )
        """)
        cur.execute("""
            CREATE INDEX ix_benchmark_readiness
            ON market_events (pair, (payload->>'interval'),
                event_timestamp_ms DESC, received_at_ms DESC, event_id DESC)
            WHERE event_type = 'candle'
        """)
    batch = []
    for pair in PAIRS:
        for interval, interval_ms in INTERVALS.items():
            for index in range(ROWS_PER_INTERVAL):
                ts = NOW_MS - ROWS_PER_INTERVAL * interval_ms + index * interval_ms
                for revision in range(2):
                    event_id = f"{pair}:{interval}:{index}:{revision}"
                    payload = {
                        "pair": pair, "interval": interval, "timestamp": str(ts),
                        "is_closed": True, "open": "100.0", "high": "102.0",
                        "low": "99.0", "close": "101.0", "volume": "12.5",
                    }
                    batch.append((
                        event_id, pair, "candle", "rest_historical",
                        ts, ts + revision, Jsonb(payload),
                    ))
        if len(batch) >= 5000:
            with conn.cursor() as cur:
                cur.executemany(
                    "INSERT INTO market_events VALUES (%s,%s,%s,%s,%s,%s,%s)", batch
                )
            batch.clear()
    if batch:
        with conn.cursor() as cur:
            cur.executemany(
                "INSERT INTO market_events VALUES (%s,%s,%s,%s,%s,%s,%s)", batch
            )
    with conn.cursor() as cur:
        cur.execute("ANALYZE market_events")
        cur.execute("SELECT count(*) FROM market_events")
        return int(cur.fetchone()[0])


def run_query(conn: psycopg.Connection, sql: str):
    with conn.cursor() as cur:
        cur.execute(sql, (NOW_MS, REQUIRED, REQUIRED, REQUIRED, PAIR))
        return cur.fetchall()


def measure(conn: psycopg.Connection, name: str, sql: str) -> dict:
    for _ in range(2):
        run_query(conn, sql)
    samples = []
    result = None
    for _ in range(7):
        started = time.perf_counter()
        result = run_query(conn, sql)
        samples.append((time.perf_counter() - started) * 1000)
    with conn.cursor() as cur:
        cur.execute("EXPLAIN (ANALYZE, BUFFERS, FORMAT TEXT) " + sql,
                    (NOW_MS, REQUIRED, REQUIRED, REQUIRED, PAIR))
        plan = [row[0] for row in cur.fetchall()]
    return {
        "variant": name,
        "median_client_ms": round(statistics.median(samples), 3),
        "samples_ms": [round(value, 3) for value in samples],
        "result": [list(row) for row in (result or [])],
        "explain_analyze": plan,
    }


def main() -> None:
    with psycopg.connect(DATABASE_URL, autocommit=True) as conn:
        row_count = seed_database(conn)
        old = measure(conn, "baseline_regex_bigint_cast", OLD_SQL)
        new = measure(conn, "stage_2_39_indexed_timestamp_text_check", NEW_SQL)
    if old["result"] != new["result"]:
        raise SystemExit(
            "FAIL: baseline and candidate results differ\n"
            + json.dumps({"baseline": old["result"], "candidate": new["result"]}, indent=2)
        )
    improvement = (
        (old["median_client_ms"] - new["median_client_ms"])
        / old["median_client_ms"] * 100
        if old["median_client_ms"] else 0
    )
    print(json.dumps({
        "status": "PASS",
        "database": "ephemeral PostgreSQL 16 GitHub Actions service",
        "synthetic_rows": row_count,
        "pairs": len(PAIRS),
        "rows_per_interval_per_pair": ROWS_PER_INTERVAL,
        "measured_runs_per_variant": 7,
        "result_equivalence": "exact",
        "baseline": old,
        "candidate": new,
        "candidate_median_improvement_pct": round(improvement, 2),
        "caveat": "CI container timings are comparative only; not a Supabase hardware or production-load prediction.",
    }, indent=2))


if __name__ == "__main__":
    main()

          THEN (payload->>'timestamp')::bigint
        END AS candle_ts
    FROM selected""",
)

OLD_SQL = BASE_SQL.format(
    parsed_projection=OLD_FIELDS,
    timestamp_expression="candle_ts",
    timestamp_validity="candle_ts IS NOT NULL",
    timestamp_nonnegative="candle_ts >= 0",
)

NEW_SQL = BASE_SQL.format(
    parsed_projection=COMMON_FIELDS,
    timestamp_expression="event_timestamp_ms",
    timestamp_validity="payload_timestamp = event_timestamp_ms::text",
    timestamp_nonnegative="event_timestamp_ms >= 0",
)


def seed_database(conn: psycopg.Connection) -> int:
    with conn.cursor() as cur:
        cur.execute("DROP TABLE IF EXISTS market_events")
        cur.execute("""
            CREATE TABLE market_events (
              event_id text PRIMARY KEY,
              pair text NOT NULL,
              event_type text NOT NULL,
              source text NOT NULL,
              event_timestamp_ms bigint NOT NULL,
              received_at_ms bigint NOT NULL,
              payload jsonb NOT NULL
            )
        """)
        cur.execute("""
            CREATE INDEX ix_benchmark_readiness
            ON market_events (pair, (payload->>'interval'),
                event_timestamp_ms DESC, received_at_ms DESC, event_id DESC)
            WHERE event_type = 'candle'
        """)
    batch = []
    for pair in PAIRS:
        for interval, interval_ms in INTERVALS.items():
            for index in range(ROWS_PER_INTERVAL):
                ts = NOW_MS - ROWS_PER_INTERVAL * interval_ms + index * interval_ms
                for revision in range(2):
                    event_id = f"{pair}:{interval}:{index}:{revision}"
                    payload = {
                        "pair": pair, "interval": interval, "timestamp": str(ts),
                        "is_closed": True, "open": "100.0", "high": "102.0",
                        "low": "99.0", "close": "101.0", "volume": "12.5",
                    }
                    batch.append((
                        event_id, pair, "candle", "rest_historical",
                        ts, ts + revision, Jsonb(payload),
                    ))
        if len(batch) >= 5000:
            with conn.cursor() as cur:
                cur.executemany(
                    "INSERT INTO market_events VALUES (%s,%s,%s,%s,%s,%s,%s)", batch
                )
            batch.clear()
    if batch:
        with conn.cursor() as cur:
            cur.executemany(
                "INSERT INTO market_events VALUES (%s,%s,%s,%s,%s,%s,%s)", batch
            )
    with conn.cursor() as cur:
        cur.execute("ANALYZE market_events")
        cur.execute("SELECT count(*) FROM market_events")
        return int(cur.fetchone()[0])


def run_query(conn: psycopg.Connection, sql: str):
    with conn.cursor() as cur:
        cur.execute(sql, (NOW_MS, REQUIRED, REQUIRED, REQUIRED, PAIR))
        return cur.fetchall()


def measure(conn: psycopg.Connection, name: str, sql: str) -> dict:
    for _ in range(2):
        run_query(conn, sql)
    samples = []
    result = None
    for _ in range(7):
        started = time.perf_counter()
        result = run_query(conn, sql)
        samples.append((time.perf_counter() - started) * 1000)
    with conn.cursor() as cur:
        cur.execute("EXPLAIN (ANALYZE, BUFFERS, FORMAT TEXT) " + sql,
                    (NOW_MS, REQUIRED, REQUIRED, REQUIRED, PAIR))
        plan = [row[0] for row in cur.fetchall()]
    return {
        "variant": name,
        "median_client_ms": round(statistics.median(samples), 3),
        "samples_ms": [round(value, 3) for value in samples],
        "result": [list(row) for row in (result or [])],
        "explain_analyze": plan,
    }


def main() -> None:
    with psycopg.connect(DATABASE_URL, autocommit=True) as conn:
        row_count = seed_database(conn)
        old = measure(conn, "baseline_regex_bigint_cast", OLD_SQL)
        new = measure(conn, "stage_2_39_indexed_timestamp_text_check", NEW_SQL)
    if old["result"] != new["result"]:
        raise SystemExit(
            "FAIL: baseline and candidate results differ\n"
            + json.dumps({"baseline": old["result"], "candidate": new["result"]}, indent=2)
        )
    improvement = (
        (old["median_client_ms"] - new["median_client_ms"])
        / old["median_client_ms"] * 100
        if old["median_client_ms"] else 0
    )
    print(json.dumps({
        "status": "PASS",
        "database": "ephemeral PostgreSQL 16 GitHub Actions service",
        "synthetic_rows": row_count,
        "pairs": len(PAIRS),
        "rows_per_interval_per_pair": ROWS_PER_INTERVAL,
        "measured_runs_per_variant": 7,
        "result_equivalence": "exact",
        "baseline": old,
        "candidate": new,
        "candidate_median_improvement_pct": round(improvement, 2),
        "caveat": "CI container timings are comparative only; not a Supabase hardware or production-load prediction.",
    }, indent=2))


if __name__ == "__main__":
    main()
