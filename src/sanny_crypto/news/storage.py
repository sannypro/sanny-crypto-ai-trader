"""Persistent deduplicated news storage for SQLite and PostgreSQL."""

from typing import Protocol

from sqlalchemy import BigInteger, Column, Index, JSON, MetaData, String, Table, select, update
from sqlalchemy.dialects.postgresql import insert as postgresql_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.asyncio import AsyncEngine

from sanny_crypto.database import create_database_engine, initialize_metadata

from sanny_crypto.news.models import NewsArticle

metadata = MetaData()
news_articles = Table(
    "news_articles", metadata,
    Column("article_id", String(64), primary_key=True),
    Column("duplicate_group_id", String(64), nullable=False),
    Column("source_id", String(40), nullable=False),
    Column("published_at_ms", BigInteger, nullable=True),
    Column("fetched_at_ms", BigInteger, nullable=False),
    Column("impact", String(20), nullable=False),
    Column("event_category", String(32), nullable=False),
    Column("asset_symbols", JSON, nullable=False),
    Column("payload", JSON, nullable=False),
)
Index("ix_news_published", news_articles.c.published_at_ms)
Index("ix_news_source_published", news_articles.c.source_id, news_articles.c.published_at_ms)


class NewsRepository(Protocol):
    async def append(self, article: NewsArticle) -> bool: ...
    async def append_many(self, articles: list[NewsArticle]) -> int: ...
    async def touch_fetched_at(self, article_id: str, fetched_at_ms: int) -> None: ...
    async def list_recent(self, *, limit: int = 50, asset: str | None = None, impact: str | None = None) -> list[NewsArticle]: ...


class SQLAlchemyNewsRepository:
    def __init__(self, database_url: str, *, engine: AsyncEngine | None = None) -> None:
        self.engine = engine or create_database_engine(database_url)
        self._owns_engine = engine is None

    async def initialize(self) -> None:
        async with self.engine.begin() as connection:
            await initialize_metadata(connection, metadata)

    async def append(self, article: NewsArticle) -> bool:
        values = {
            "article_id": article.article_id, "duplicate_group_id": article.duplicate_group_id,
            "source_id": article.source_id, "published_at_ms": article.published_at_ms,
            "fetched_at_ms": article.fetched_at_ms, "impact": article.impact,
            "event_category": article.event_category, "asset_symbols": article.asset_symbols,
            "payload": article.model_dump(mode="json"),
        }
        dialect = self.engine.dialect.name
        if dialect == "sqlite":
            statement = sqlite_insert(news_articles).values(**values).on_conflict_do_nothing(index_elements=["article_id"])
        elif dialect == "postgresql":
            statement = postgresql_insert(news_articles).values(**values).on_conflict_do_nothing(index_elements=["article_id"])
        else:
            statement = news_articles.insert().values(**values)
        async with self.engine.begin() as connection:
            result = await connection.execute(statement)
        return result.rowcount == 1

    async def append_many(self, articles: list[NewsArticle]) -> int:
        """Insert a feed batch and refresh duplicate last-seen timestamps in bounded SQL."""
        if not articles:
            return 0
        unique_by_id: dict[str, NewsArticle] = {}
        for article in articles:
            unique_by_id.setdefault(article.article_id, article)
        unique_articles = list(unique_by_id.values())
        fetched_at_values = {article.fetched_at_ms for article in unique_articles}
        if len(fetched_at_values) != 1:
            raise ValueError("News batch must share one feed fetched_at_ms timestamp.")
        fetched_at_ms = next(iter(fetched_at_values))
        values = [
            {
                "article_id": article.article_id,
                "duplicate_group_id": article.duplicate_group_id,
                "source_id": article.source_id,
                "published_at_ms": article.published_at_ms,
                "fetched_at_ms": article.fetched_at_ms,
                "impact": article.impact,
                "event_category": article.event_category,
                "asset_symbols": article.asset_symbols,
                "payload": article.model_dump(mode="json"),
            }
            for article in unique_articles
        ]
        dialect = self.engine.dialect.name
        if dialect == "sqlite":
            statement = sqlite_insert(news_articles).values(values).on_conflict_do_nothing(
                index_elements=["article_id"]
            )
        elif dialect == "postgresql":
            statement = postgresql_insert(news_articles).values(values).on_conflict_do_nothing(
                index_elements=["article_id"]
            )
        else:
            statement = news_articles.insert().values(values)

        async with self.engine.begin() as connection:
            inserted_ids = (
                await connection.execute(statement.returning(news_articles.c.article_id))
            ).scalars().all()
            inserted_count = len(inserted_ids)
            if inserted_count < len(unique_articles):
                # Newly inserted rows already carry this timestamp. Only older
                # existing rows are touched, using one UPDATE for the full feed.
                touch_statement = (
                    update(news_articles)
                    .where(
                        news_articles.c.article_id.in_(list(unique_by_id)),
                        news_articles.c.fetched_at_ms < fetched_at_ms,
                    )
                    .values(fetched_at_ms=fetched_at_ms)
                )
                await connection.execute(touch_statement)
        return inserted_count

    async def touch_fetched_at(self, article_id: str, fetched_at_ms: int) -> None:
        """Record that an existing article was seen again in a successful feed refresh."""
        statement = (
            update(news_articles)
            .where(news_articles.c.article_id == article_id)
            .values(fetched_at_ms=fetched_at_ms)
        )
        async with self.engine.begin() as connection:
            await connection.execute(statement)

    async def list_recent(self, *, limit: int = 50, asset: str | None = None, impact: str | None = None) -> list[NewsArticle]:
        if not 1 <= limit <= 200:
            raise ValueError("News query limit must be between 1 and 200.")
        statement = select(
            news_articles.c.payload,
            news_articles.c.fetched_at_ms,
        ).order_by(
            news_articles.c.published_at_ms.desc().nullslast(), news_articles.c.fetched_at_ms.desc()
        )
        if impact:
            statement = statement.where(news_articles.c.impact == impact)
        statement = statement.limit(200 if asset else limit)
        async with self.engine.connect() as connection:
            rows = (await connection.execute(statement)).mappings().all()
        articles = []
        for row in rows:
            payload = dict(row["payload"])
            # The relational column is the authoritative last-seen timestamp. The
            # payload retains first_seen_at_ms so duplicate feed reads do not rewrite
            # the article's original provenance.
            payload["fetched_at_ms"] = int(row["fetched_at_ms"])
            articles.append(NewsArticle.model_validate(payload))
        if asset:
            articles = [item for item in articles if asset.upper() in item.asset_symbols]
        return articles[:limit]

    async def close(self) -> None:
        if self._owns_engine:
            await self.engine.dispose()
