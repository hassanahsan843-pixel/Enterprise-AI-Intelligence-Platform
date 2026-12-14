"""Long-lived clients, created at startup and closed at shutdown."""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import aio_pika
import aioboto3
from botocore.config import Config
from redis.asyncio import Redis
from sqlalchemy import text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from app.core.config import Settings

REDIS_READ_TIMEOUT_SECONDS = 30  # longer than any blocking XREAD
# Everything else: a Redis that stops answering must fail requests fast, not hang them.
REDIS_TIMEOUT_SECONDS = 2


class Resources:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.engine: AsyncEngine = create_async_engine(
            settings.database_url.get_secret_value(), pool_pre_ping=True
        )
        self.sessions: async_sessionmaker[AsyncSession] = async_sessionmaker(
            self.engine, expire_on_commit=False
        )
        self.redis: Redis = Redis.from_url(
            settings.redis_url.get_secret_value(),
            socket_timeout=REDIS_TIMEOUT_SECONDS,
            socket_connect_timeout=REDIS_TIMEOUT_SECONDS,
        )
        # Only for the blocking reads that follow an answer (KEEP_ALIVE_MS): the read timeout
        # must outlast the longest block. (redis-py 8's default of 5 s broke slow answers.)
        self.redis_stream: Redis = Redis.from_url(
            settings.redis_url.get_secret_value(),
            socket_timeout=REDIS_READ_TIMEOUT_SECONDS,
            socket_connect_timeout=REDIS_TIMEOUT_SECONDS,
        )
        self.llm: Any = None  # tests put a scripted model here
        self.tasks: set[asyncio.Task[None]] = set()  # answers being generated

    @asynccontextmanager
    async def s3(self) -> AsyncIterator[Any]:
        s = self.settings
        async with aioboto3.Session().client(
            "s3",
            endpoint_url=s.s3_endpoint_url,
            aws_access_key_id=s.s3_access_key.get_secret_value(),
            aws_secret_access_key=s.s3_secret_key.get_secret_value(),
            region_name=s.s3_region,
            config=Config(connect_timeout=2, read_timeout=5, retries={"max_attempts": 1}),
        ) as client:
            yield client

    async def check_postgres(self) -> None:
        async with self.engine.connect() as conn:
            await conn.execute(text("SELECT 1"))

    async def check_redis(self) -> None:
        await self.redis.ping()

    async def check_rabbitmq(self) -> None:
        connection = await aio_pika.connect(self.settings.rabbitmq_url.get_secret_value())
        await connection.close()

    async def check_storage(self) -> None:
        async with self.s3() as client:
            await client.head_bucket(Bucket=self.settings.bucket_originals)

    async def close(self) -> None:
        for task in list(self.tasks):
            task.cancel()
        await asyncio.gather(*self.tasks, return_exceptions=True)
        await self.redis.aclose()
        await self.redis_stream.aclose()
        await self.engine.dispose()
