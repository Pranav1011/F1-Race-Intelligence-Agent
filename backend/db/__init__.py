"""Database utilities."""

from db.cache import (
    CACHE_TTL,
    cache_delete,
    cache_get,
    cache_set,
    cache_stats,
    cached,
    close_redis,
    get_redis,
    init_redis,
    invalidate_all,
    invalidate_season,
)

__all__ = [
    "init_redis",
    "close_redis",
    "get_redis",
    "cache_get",
    "cache_set",
    "cache_delete",
    "cache_stats",
    "cached",
    "invalidate_season",
    "invalidate_all",
    "CACHE_TTL",
]
