"""Optional Bitbank Socket.IO to market-data processor background worker."""

import asyncio
import logging
from collections.abc import Callable

from sanny_crypto.config import Settings
from sanny_crypto.exchange.bitbank.stream import BitbankPublicStream
from sanny_crypto.market_data.processor import MarketDataProcessor


logger = logging.getLogger(__name__)
StreamFactory = Callable[[str], BitbankPublicStream]


class BitbankStreamIngestor:
    """Reconnects a public stream and forwards events into the shared processor."""

    def __init__(
        self,
        settings: Settings,
        processor: MarketDataProcessor,
        *,
        stream_factory: StreamFactory = BitbankPublicStream,
        reconnect_delay_seconds: float = 5.0,
    ) -> None:
        self.settings = settings
        self.processor = processor
        self.stream_factory = stream_factory
        self.reconnect_delay_seconds = max(0.5, reconnect_delay_seconds)
        self.connected = False
        self.reconnect_count = 0

    async def run(self, pairs: list[str]) -> None:
        valid_pairs = sorted({pair.strip().lower() for pair in pairs if pair.strip()})
        if not valid_pairs:
            raise ValueError("At least one market pair is required for stream ingestion.")

        while True:
            stream = self.stream_factory(self.settings.bitbank_stream_url)
            try:
                for pair in valid_pairs:
                    await stream.subscribe_ticker(pair)
                    await stream.subscribe_transactions(pair)
                await stream.connect()
                self.connected = stream.connected
                logger.info("Bitbank public stream connected for %d pairs", len(valid_pairs))

                async for event in stream.iter_events():
                    await self.processor.ingest_stream_event(event)
            except asyncio.CancelledError:
                raise
            except Exception:
                self.reconnect_count += 1
                logger.exception("Bitbank public stream stopped; reconnecting")
            finally:
                self.connected = False
                try:
                    await stream.disconnect()
                except Exception:
                    logger.exception("Error while closing Bitbank stream")
            await asyncio.sleep(self.reconnect_delay_seconds)
