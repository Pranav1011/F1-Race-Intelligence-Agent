"""Read-only race catalogue and points from ingested sessions."""

from typing import Literal

import asyncpg
from fastapi import APIRouter, HTTPException, Query

from agent.tools import timescale_tools

router = APIRouter()


async def _fetch(query: str, *args) -> list[dict]:
    pool = timescale_tools._pool
    if pool is None:
        raise HTTPException(503, "Race database is offline")
    try:
        rows = await pool.fetch(query, *args, timeout=8)
    except (asyncpg.PostgresError, asyncpg.InterfaceError, OSError, TimeoutError) as exc:
        raise HTTPException(503, "Race database is unavailable") from exc
    return [dict(row) for row in rows]


@router.get("/races")
async def list_races(
    year: int | None = Query(None, ge=1950, le=2100),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
):
    """Only races with ingested results, including the data needed for the picker."""
    # The whole catalogue is small. Slice after retrieval to retain the correct
    # total even if the requested page starts after the final record.
    races = await _fetch(
        """
        SELECT s.session_id, s.year, s.round_number, s.event_name, s.circuit
        FROM sessions s
        WHERE s.session_type = 'R' AND ($1::int IS NULL OR s.year = $1)
          AND EXISTS (SELECT 1 FROM results r WHERE r.session_id = s.session_id)
        ORDER BY s.year DESC, s.round_number DESC, s.session_id
    """,
        year,
    )
    return {
        "races": races[offset : offset + limit],
        "total": len(races),
        "limit": limit,
        "offset": offset,
    }


@router.get("/drivers")
async def list_drivers(
    year: int | None = Query(None, ge=1950, le=2100),
    team: str | None = Query(None, min_length=1, max_length=100),
):
    """One entry per driver, team and year, including mid-season transfers."""
    rows = await _fetch(
        """
        SELECT DISTINCT s.year, r.driver_id, r.driver_name, r.team
        FROM results r JOIN sessions s ON s.session_id = r.session_id
        WHERE s.session_type = 'R' AND ($1::int IS NULL OR s.year = $1)
          AND ($2::text IS NULL OR LOWER(r.team) = LOWER($2))
        ORDER BY s.year DESC, r.driver_id, r.team
    """,
        year,
        team,
    )
    return {"drivers": rows, "total": len(rows)}


@router.get("/teams")
async def list_teams(year: int | None = Query(None, ge=1950, le=2100)):
    rows = await _fetch(
        """
        SELECT DISTINCT s.year, r.team
        FROM results r JOIN sessions s ON s.session_id = r.session_id
        WHERE s.session_type = 'R' AND ($1::int IS NULL OR s.year = $1)
          AND r.team IS NOT NULL AND r.team <> ''
        ORDER BY s.year DESC, r.team
    """,
        year,
    )
    return {"teams": rows, "total": len(rows)}


async def _standings(year: int, after_round: int | None, group: Literal["driver", "team"]):
    # Group by driver code across team changes. Report ties without implying
    # official countback or adjustments absent from the local results.
    column = "r.driver_id" if group == "driver" else "r.team"
    rows = await _fetch(
        f"""
        SELECT {column}, SUM(r.points) AS points, COUNT(*) AS scoring_sessions,
               RANK() OVER (ORDER BY SUM(r.points) DESC) AS points_rank
        FROM results r JOIN sessions s ON s.session_id = r.session_id
        WHERE s.year = $1 AND ($2::int IS NULL OR s.round_number <= $2)
          AND s.session_type IN ('R','S') AND r.points IS NOT NULL
          AND {column} IS NOT NULL AND {column} <> ''
        GROUP BY {column}
        ORDER BY points DESC, {column}
    """,
        year,
        after_round,
    )
    return {
        "year": year,
        "after_round": after_round,
        "standings": rows,
        "basis": "Ingested race and sprint points only. Ties share rank. No official countback or external adjustments.",
    }


@router.get("/standings/drivers")
async def driver_standings(
    year: int = Query(..., ge=1950, le=2100), after_round: int | None = Query(None, ge=1)
):
    return await _standings(year, after_round, "driver")


@router.get("/standings/constructors")
async def constructor_standings(
    year: int = Query(..., ge=1950, le=2100), after_round: int | None = Query(None, ge=1)
):
    return await _standings(year, after_round, "team")


# ============================================================
# CACHE MANAGEMENT ENDPOINTS
# ============================================================


@router.get("/cache/stats")
async def get_cache_stats():
    """Get Redis cache statistics."""
    from db.cache import cache_stats

    return await cache_stats()


@router.delete("/cache")
async def clear_cache(year: int | None = Query(None, description="Clear cache for specific year")):
    """
    Clear cached data.

    If year is specified, clears only that season's cache.
    Otherwise clears all F1 cache entries.
    """
    from db.cache import invalidate_all, invalidate_season

    if year:
        count = await invalidate_season(year)
        return {"cleared": count, "year": year}
    else:
        count = await invalidate_all()
        return {"cleared": count, "scope": "all"}
