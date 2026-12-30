"""Shared AsyncIOMotorClient connection pool manager for primary & optional secondary MongoDB."""

from __future__ import annotations

import asyncio
import logging
from typing import Any, Awaitable, Callable, Dict, List, Optional

from motor.motor_asyncio import AsyncIOMotorClient, AsyncIOMotorDatabase
from pymongo.errors import PyMongoError

from info import COLLECTION_NAME, DATABASE_NAME, DATABASE_URI, SECONDDB_URI

logger = logging.getLogger(__name__)

POOL_OPTIONS: Dict[str, Any] = {
    "maxPoolSize": 25,
    "minPoolSize": 2,
    "serverSelectionTimeoutMS": 5000,
    "connectTimeoutMS": 5000,
    "retryWrites": True,
}

IndexHook = Callable[[], Awaitable[None]]
ReconnectHook = Callable[[bool], None]


class DBPool:
    """Singleton-style manager for shared primary & optional secondary Motor client pools."""

    def __init__(self) -> None:
        self._primary_uri: str = (DATABASE_URI or "").strip()
        self._secondary_uri: str = (SECONDDB_URI or "").strip()
        self._db_name: str = DATABASE_NAME or "Cluster0"

        self._primary_configured: bool = bool(self._primary_uri)
        self._secondary_configured: bool = bool(self._secondary_uri)

        self.primary_client: AsyncIOMotorClient = self._create_client(
            self._primary_uri or "mongodb://localhost:27017"
        )
        self.primary_db: AsyncIOMotorDatabase = self.primary_client[self._db_name]

        if self._secondary_configured:
            self.secondary_client: Optional[AsyncIOMotorClient] = self._create_client(
                self._secondary_uri
            )
            self.secondary_db: Optional[AsyncIOMotorDatabase] = self.secondary_client[self._db_name]
        else:
            self.secondary_client = None
            self.secondary_db = None

        self._index_hooks: List[IndexHook] = []
        self._reconnect_hooks: List[ReconnectHook] = []
        self._indexes_created: bool = False
        self._reconnect_lock: Optional[asyncio.Lock] = None
        self._reconnect_lock_loop: Optional[asyncio.AbstractEventLoop] = None

    @staticmethod
    def _create_client(uri: str) -> AsyncIOMotorClient:
        return AsyncIOMotorClient(uri, **POOL_OPTIONS)

    def _get_lock(self) -> asyncio.Lock:
        loop = asyncio.get_running_loop()
        if self._reconnect_lock is None or self._reconnect_lock_loop is not loop:
            self._reconnect_lock = asyncio.Lock()
            self._reconnect_lock_loop = loop
        return self._reconnect_lock

    def has_primary(self) -> bool:
        return self._primary_configured

    def has_secondary(self) -> bool:
        return self._secondary_configured and self.secondary_client is not None and self.secondary_db is not None

    def get_primary_client(self) -> AsyncIOMotorClient:
        return self.primary_client

    def get_primary_db(self) -> AsyncIOMotorDatabase:
        return self.primary_db

    def get_secondary_client(self) -> Optional[AsyncIOMotorClient]:
        return self.secondary_client if self.has_secondary() else None

    def get_secondary_db(self) -> Optional[AsyncIOMotorDatabase]:
        return self.secondary_db if self.has_secondary() else None

    def get_collection(self, name: str, secondary: bool = False):
        if secondary:
            if not self.has_secondary() or self.secondary_db is None:
                return None
            return self.secondary_db[name]
        return self.primary_db[name]

    def register_index_hook(self, hook: IndexHook) -> None:
        if hook not in self._index_hooks:
            self._index_hooks.append(hook)

    def register_reconnect_hook(self, hook: ReconnectHook) -> None:
        if hook not in self._reconnect_hooks:
            self._reconnect_hooks.append(hook)

    async def ping(self, secondary: bool = False, timeout: float = 4.0) -> bool:
        if secondary:
            if not self.has_secondary() or self.secondary_client is None:
                return False
            client = self.secondary_client
        else:
            if not self._primary_configured:
                return False
            client = self.primary_client

        try:
            await asyncio.wait_for(client.admin.command("ping"), timeout=timeout)
            return True
        except Exception as exc:
            logger.warning("MongoDB %s ping failed: %s", "secondary" if secondary else "primary", exc)
            return False

    async def reconnect(self, secondary: bool = False) -> bool:
        if secondary and not self._secondary_configured:
            return False
        if not secondary and not self._primary_configured:
            return False

        async with self._get_lock():
            if secondary:
                old_client = self.secondary_client
                self.secondary_client = self._create_client(self._secondary_uri)
                self.secondary_db = self.secondary_client[self._db_name]
                if old_client is not None:
                    try:
                        old_client.close()
                    except Exception:
                        pass
            else:
                old_client = self.primary_client
                self.primary_client = self._create_client(self._primary_uri)
                self.primary_db = self.primary_client[self._db_name]
                if old_client is not None:
                    try:
                        old_client.close()
                    except Exception:
                        pass

            for hook in self._reconnect_hooks:
                try:
                    hook(secondary)
                except Exception as exc:
                    logger.warning("Reconnect hook error (%s): %s", "secondary" if secondary else "primary", exc)

        ok = await self.ping(secondary=secondary)
        if ok:
            logger.info("MongoDB %s pool reconnected.", "secondary" if secondary else "primary")
        else:
            logger.error("MongoDB %s pool reconnect ping failed.", "secondary" if secondary else "primary")
        return ok

    async def ensure_connected(self, secondary: bool = False) -> bool:
        if await self.ping(secondary=secondary):
            return True
        return await self.reconnect(secondary=secondary)

    async def ensure_indexes(self) -> bool:
        if not self._primary_configured:
            return False

        tasks = [
            self._safe_create_index(self.primary_db["users"], [("id", 1)], unique=True),
            self._safe_create_index(self.primary_db["groups"], [("id", 1)], unique=True),
            self._safe_create_index(self.primary_db["gfilters"], [("text", 1)]),
            self._safe_create_index(self.primary_db[COLLECTION_NAME], [("file_type", 1)]),
        ]
        if self.has_secondary() and self.secondary_db is not None:
            tasks.append(self._safe_create_index(self.secondary_db["gfilters"], [("text", 1)]))
            tasks.append(self._safe_create_index(self.secondary_db[COLLECTION_NAME], [("file_type", 1)]))

        for hook in self._index_hooks:
            tasks.append(self._run_index_hook(hook))

        results = await asyncio.gather(*tasks, return_exceptions=True)
        self._indexes_created = all(not isinstance(r, Exception) for r in results)
        return self._indexes_created

    @staticmethod
    async def _safe_create_index(collection, keys, **kwargs) -> None:
        try:
            await collection.create_index(keys, background=True, **kwargs)
        except PyMongoError as exc:
            logger.debug("Index creation skipped/warn on %s: %s", collection.name, exc)
        except Exception as exc:
            logger.debug("Index creation error on %s: %s", collection.name, exc)

    @staticmethod
    async def _run_index_hook(hook: IndexHook) -> None:
        try:
            await hook()
        except Exception as exc:
            logger.debug("Index hook warning: %s", exc)

    async def startup_init(self) -> Dict[str, Any]:
        primary_coro = self.ensure_connected(secondary=False)
        if self.has_secondary():
            secondary_coro = self.ensure_connected(secondary=True)
            primary_ok, secondary_ok = await asyncio.gather(primary_coro, secondary_coro)
        else:
            primary_ok = await primary_coro
            secondary_ok = None

        indexes_ok = await self.ensure_indexes() if primary_ok else False
        logger.info(
            "DBPool startup | primary=%s | secondary=%s | indexes=%s",
            primary_ok,
            secondary_ok if secondary_ok is not None else "disabled",
            indexes_ok,
        )
        return {
            "primary": primary_ok,
            "secondary": secondary_ok,
            "indexes": indexes_ok,
        }

    async def close(self) -> None:
        if self.primary_client is not None:
            try:
                self.primary_client.close()
            except Exception:
                pass
        if self.secondary_client is not None:
            try:
                self.secondary_client.close()
            except Exception:
                pass


db_pool = DBPool()


def has_secondary_db() -> bool:
    return db_pool.has_secondary()


def get_primary_client() -> AsyncIOMotorClient:
    return db_pool.get_primary_client()


def get_primary_db() -> AsyncIOMotorDatabase:
    return db_pool.get_primary_db()


def get_secondary_client() -> Optional[AsyncIOMotorClient]:
    return db_pool.get_secondary_client()


def get_secondary_db() -> Optional[AsyncIOMotorDatabase]:
    return db_pool.get_secondary_db()


async def startup_init() -> Dict[str, Any]:
    return await db_pool.startup_init()


async def close_db_pool() -> None:
    await db_pool.close()
