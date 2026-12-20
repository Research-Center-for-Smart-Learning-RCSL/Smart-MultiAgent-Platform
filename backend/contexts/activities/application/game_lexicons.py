"""Where a game gets its lexicon from ([R30.55]).

The game service depends on :class:`LexiconProvider`, not on the filesystem, so its
tests supply a lexicon directly. The directory implementation loads a pack off the
event loop (a production pack is megabytes of JSON) and caches it per file version,
so a deployment that replaces a pack picks the new one up without a restart.

The cache has to outlive a request, and services are built per request, so the
provider the game service defaults to is one process-wide instance. The directory
comes from the deployment's settings, which this context may not import; the
startup step in ``app/bootstrap`` hands it over through :func:`configure_lexicon_directory`.
"""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path
from typing import Protocol

from contexts.activities.application.game_deals import SHARED_DEALS
from contexts.activities.domain.game import Lexicon
from contexts.activities.domain.game.errors import LexiconInvalid, LexiconUnavailable
from contexts.activities.infrastructure.lexicon_pack import load_lexicon_pack

logger = logging.getLogger(__name__)


class LexiconProvider(Protocol):
    async def get(self, key: str) -> Lexicon: ...


class DirectoryLexiconProvider:
    def __init__(self, directory: Path | None) -> None:
        self._directory = directory
        self._cache: dict[str, tuple[tuple[int, int], Lexicon]] = {}

    def set_directory(self, directory: Path | None) -> None:
        self._directory = directory
        self._cache.clear()

    async def get(self, key: str) -> Lexicon:
        directory = self._directory
        if directory is None:
            raise LexiconUnavailable("no lexicon directory is configured on this server")
        stamp = _stamp(directory, key)
        cached = self._cache.get(key)
        if cached is not None and cached[0] == stamp:
            return cached[1]
        try:
            lexicon = await asyncio.to_thread(load_lexicon_pack, directory, key)
        except LexiconInvalid as exc:
            # The reason names the pack, never a path, but it is an operator's
            # concern: the facilitator is told only that the pack is unavailable.
            logger.warning("lexicon pack %r could not be loaded: %s", key, exc)
            raise LexiconUnavailable(f"lexicon pack {key!r} could not be loaded") from exc
        self._cache[key] = (stamp, lexicon)
        return lexicon


#: The provider game services use unless a test supplies its own.
SHARED_LEXICONS = DirectoryLexiconProvider(None)


def configure_lexicon_directory(directory: Path | None) -> None:
    """Point the shared providers at the deployment's pack directory; ``None`` means none.

    Deal sets live in its ``deals`` subdirectory, so this configures them too.
    """
    SHARED_LEXICONS.set_directory(directory)
    SHARED_DEALS.set_directory(directory)


def _stamp(directory: Path, key: str) -> tuple[int, int]:
    """File identity for the cache; (0, 0) when unreadable, which never matches."""
    try:
        stat = (directory / f"{key}.json").stat()
    except OSError:
        return (0, 0)
    return (stat.st_mtime_ns, stat.st_size)
