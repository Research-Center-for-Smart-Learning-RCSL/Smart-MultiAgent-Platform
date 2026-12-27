"""The arrangement the player on turn is staging, held in Redis under a TTL ([R30.56]).

``game:staging:{game_id}`` -> JSON ``{version, seat, sets, loose}``: tile ids only.

Redis and not PostgreSQL for the reason ``conversation/infrastructure/drafts.py``
gives: an arrangement nobody has committed is not a record. It lives for the turn
plus a minute, is replaced by every upload and is read only while its version and
seat still match the game, so a stale one is never shown. No policy lives here: the
service checks the seat, the version and the tiles before a write reaches ``put``,
and fills in faces on the way out.

Every method is best-effort and total. A Redis fault costs the room a live view of
an arrangement, never a play.
"""

from __future__ import annotations

import json
import logging
import uuid
from dataclasses import dataclass
from typing import Any

from redis.asyncio import Redis

from contexts.activities.domain.game.model import Structure
from shared_kernel.auth.clients import get_redis

logger = logging.getLogger(__name__)

STAGING_GRACE_SECONDS = 60


@dataclass(frozen=True, slots=True)
class StoredStaging:
    version: int
    seat: int
    sets: tuple[tuple[int, ...], ...]
    loose: tuple[int, ...]
    # Parallel to ``sets`` in a game that judges placement, else empty.
    structures: tuple[Structure | None, ...] = ()


def _key(game_id: uuid.UUID) -> str:
    return f"game:staging:{game_id}"


class GameStagingStore:
    def __init__(self, redis: Redis[str] | None = None) -> None:
        self._redis = redis

    def _client(self) -> Redis[str]:
        return self._redis if self._redis is not None else get_redis()

    async def put(self, game_id: uuid.UUID, staging: StoredStaging, *, turn_seconds: int) -> bool:
        payload = json.dumps(
            {
                "version": staging.version,
                "seat": staging.seat,
                "sets": [list(s) for s in staging.sets],
                "loose": list(staging.loose),
                "structures": [st.value if st else None for st in staging.structures],
            }
        )
        try:
            await self._client().set(_key(game_id), payload, ex=turn_seconds + STAGING_GRACE_SECONDS)
            return True
        except Exception:
            logger.warning("game staging write failed for game %s", game_id, exc_info=True)
            return False

    async def get(self, game_id: uuid.UUID) -> StoredStaging | None:
        try:
            raw = await self._client().get(_key(game_id))
        except Exception:
            logger.warning("game staging read failed for game %s", game_id, exc_info=True)
            return None
        if raw is None:
            return None
        return _parse(raw)


def _parse(raw: str) -> StoredStaging | None:
    """``None`` for anything this module did not write; the reader then shows none."""
    try:
        data: Any = json.loads(raw)
        return StoredStaging(
            version=int(data["version"]),
            seat=int(data["seat"]),
            sets=tuple(tuple(int(t) for t in s) for s in data["sets"]),
            loose=tuple(int(t) for t in data["loose"]),
            structures=tuple(Structure(v) if v is not None else None for v in data.get("structures", ())),
        )
    except (ValueError, TypeError, KeyError):
        return None


__all__ = ["STAGING_GRACE_SECONDS", "GameStagingStore", "StoredStaging"]
