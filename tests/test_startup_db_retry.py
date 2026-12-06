import asyncio

import pytest
from sqlalchemy.exc import SQLAlchemyError

from sanny_crypto.main import _initialize_repository_with_retry


@pytest.mark.asyncio
async def test_repository_startup_retries_transient_supavisor_checkout_timeout(monkeypatch):
    calls = 0
    delays = []

    async def initialize():
        nonlocal calls
        calls += 1
        if calls < 3:
            raise SQLAlchemyError(
                "ECHECKOUTTIMEOUT unable to check out connection from the pool"
            )

    async def sleep(delay):
        delays.append(delay)

    monkeypatch.setattr(asyncio, "sleep", sleep)

    await _initialize_repository_with_retry("market_events", initialize)

    assert calls == 3
    assert delays == [1.0, 2.0]


@pytest.mark.asyncio
async def test_repository_startup_does_not_retry_non_checkout_database_error(monkeypatch):
    calls = 0
    delays = []

    async def initialize():
        nonlocal calls
        calls += 1
        raise SQLAlchemyError("permission denied")

    async def sleep(delay):
        delays.append(delay)

    monkeypatch.setattr(asyncio, "sleep", sleep)

    with pytest.raises(SQLAlchemyError, match="permission denied"):
        await _initialize_repository_with_retry("market_events", initialize)

    assert calls == 1
    assert delays == []


@pytest.mark.asyncio
async def test_repository_startup_stops_after_bounded_checkout_retries(monkeypatch):
    calls = 0
    delays = []

    async def initialize():
        nonlocal calls
        calls += 1
        raise SQLAlchemyError("ECHECKOUTTIMEOUT")

    async def sleep(delay):
        delays.append(delay)

    monkeypatch.setattr(asyncio, "sleep", sleep)

    with pytest.raises(SQLAlchemyError, match="ECHECKOUTTIMEOUT"):
        await _initialize_repository_with_retry("market_events", initialize)

    assert calls == 3
    assert delays == [1.0, 2.0]
