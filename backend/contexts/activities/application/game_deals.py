"""Where a game gets its fixed deal set from ([R30.57]).

Mirrors :mod:`game_lexicons`: the service depends on :class:`DealSetProvider`, the
directory implementation loads off the event loop and caches per file identity, and
one process-wide instance outlives requests. Deal sets live in the ``deals``
subdirectory of the lexicon directory, so the same startup step configures both.
"""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path
from typing import Protocol

from contexts.activities.domain.game.deals import DealSet
from contexts.activities.domain.game.errors import DealSetInvalid, DealUnavailable
from contexts.activities.infrastructure.deal_set_file import deal_set_path, load_deal_set

logger = logging.getLogger(__name__)


class DealSetProvider(Protocol):
    async def get(self, key: str) -> DealSet: ...


class DirectoryDealSetProvider:
    def __init__(self, directory: Path | None) -> None:
        self._directory = directory
        self._cache: dict[str, tuple[tuple[int, int], DealSet]] = {}

    def set_directory(self, directory: Path | None) -> None:
        self._directory = directory
        self._cache.clear()

    async def get(self, key: str) -> DealSet:
        directory = self._directory
        if directory is None:
            raise DealUnavailable("no lexicon directory is configured on this server")
        stamp = _stamp(deal_set_path(directory, key))
        cached = self._cache.get(key)
        if cached is not None and cached[0] == stamp:
            return cached[1]
        try:
            deal_set = await asyncio.to_thread(load_deal_set, directory, key)
        except DealSetInvalid as exc:
            # As for packs: the operator gets the reason in the log, the facilitator
            # only that the deals cannot be used.
            logger.warning("deal set %r could not be loaded: %s", key, exc)
            raise DealSetInvalid(f"deal set {key!r} could not be loaded") from exc
        self._cache[key] = (stamp, deal_set)
        return deal_set


#: The provider game services use unless a test supplies its own.
SHARED_DEALS = DirectoryDealSetProvider(None)


def _stamp(path: Path) -> tuple[int, int]:
    """File identity for the cache; (0, 0) when unreadable, which never matches."""
    try:
        stat = path.stat()
    except OSError:
        return (0, 0)
    return (stat.st_mtime_ns, stat.st_size)


__all__ = ["SHARED_DEALS", "DealSetProvider", "DirectoryDealSetProvider"]
