"""数据库连接池（asyncpg）。

库里的时间列是 `timestamp without time zone`，约定**存的就是 UTC**。
读写时统一用 naive UTC datetime，转换只在 domain/schedule.py 里做。
"""

from __future__ import annotations

import logging
from typing import Any

try:  # 只有真正连库时才需要 asyncpg；纯逻辑测试不该被依赖卡住
    import asyncpg
except ModuleNotFoundError:  # pragma: no cover
    asyncpg = None  # type: ignore[assignment]

from app.config import get_settings

log = logging.getLogger("srs.db")

_pool: asyncpg.Pool | None = None


async def _init_connection(conn: asyncpg.Connection) -> None:
    # 全库时间戳约定是"naive UTC"（docs/06 §2）。PG 的 now()/current_date 却按会话时区算，
    # 库里一旦有 SQL 用 now()（DDL 默认值、触发器、运维手工 UPDATE），就会写进本地时间，
    # 和 app 写的 UTC 混在一起。所以每条连接钉死 UTC，让两边同一套时钟。
    await conn.execute("SET TIME ZONE 'UTC'")
    # jsonb 直接以 str 出，避免 asyncpg 自动解析成 list 后再序列化一次
    await conn.set_type_codec(
        "jsonb", encoder=_json_encode, decoder=_json_decode, schema="pg_catalog"
    )


def _json_encode(value: Any) -> str:
    import json

    return json.dumps(value, ensure_ascii=False)


def _json_decode(value: str) -> Any:
    import json

    return json.loads(value)


async def init_pool() -> asyncpg.Pool | None:
    """启动时建池。连不上默认**不**把进程打死（便于本地只跑 /healthz）。

    要"连不上就退出"的生产行为，把 `SRS_STRICT_STARTUP=true` 打开即可。
    """
    global _pool
    if asyncpg is None:
        log.error("缺少 asyncpg 依赖，数据库功能不可用：pip install asyncpg")
        if get_settings().strict_startup:
            raise RuntimeError("缺少 asyncpg 依赖：pip install asyncpg")
        return None
    if _pool is not None:
        return _pool
    s = get_settings()
    try:
        _pool = await asyncpg.create_pool(
            dsn=s.database_url,
            min_size=s.db_min_size,
            max_size=s.db_max_size,
            command_timeout=s.db_command_timeout,
            # 会话时区必须是启动参数，不能只在 init 里 SET：asyncpg 还连接池时会 RESET ALL，
            # 连接一旦回池，SET TIME ZONE 就被抹掉，下一个借到它的人又回到本地时区。
            server_settings={"timezone": "UTC"},
            init=_init_connection,
        )
    except Exception as exc:  # noqa: BLE001 - 启动期任何连接错误都归到这里
        log.error("数据库连接失败（%s）；如需启动即失败请设 SRS_STRICT_STARTUP=true", exc)
        if s.strict_startup:
            raise
        return None
    return _pool


def is_ready() -> bool:
    return _pool is not None


async def close_pool() -> None:
    global _pool
    if _pool is not None:
        await _pool.close()
        _pool = None


def pool() -> asyncpg.Pool:
    if _pool is None:
        raise RuntimeError("连接池尚未初始化：应在 app 启动时调用 init_pool()")
    return _pool


async def fetch_all(sql: str, *args: Any) -> list[asyncpg.Record]:
    async with pool().acquire() as conn:
        return await conn.fetch(sql, *args)


async def fetch_one(sql: str, *args: Any) -> asyncpg.Record | None:
    async with pool().acquire() as conn:
        return await conn.fetchrow(sql, *args)


async def fetch_val(sql: str, *args: Any) -> Any:
    async with pool().acquire() as conn:
        return await conn.fetchval(sql, *args)


async def execute(sql: str, *args: Any) -> str:
    async with pool().acquire() as conn:
        return await conn.execute(sql, *args)


def transaction():
    """用法：`async with transaction() as conn:`"""
    return _TxContext()


class _TxContext:
    async def __aenter__(self) -> asyncpg.Connection:
        self._conn = await pool().acquire()
        self._tx = self._conn.transaction()
        await self._tx.start()
        return self._conn

    async def __aexit__(self, exc_type, exc, tb) -> None:
        try:
            if exc_type is None:
                await self._tx.commit()
            else:
                await self._tx.rollback()
        finally:
            await pool().release(self._conn)