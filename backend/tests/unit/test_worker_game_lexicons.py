"""The arq worker configures the game lexicon directory at startup ([R30.55]).

A delegated ``start_activity`` deals its game inside the worker process, which the
web lifespan's initializers never reach. Without this step a game type started by
an agent is refused with "no lexicon directory is configured".
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.config.settings import get_settings
from app.workers import main as worker_main
from contexts.activities.application.game_lexicons import SHARED_LEXICONS, configure_lexicon_directory
from contexts.activities.domain.game.errors import LexiconUnavailable

_FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "rummy"


@pytest.fixture(autouse=True)
def _restore_lexicons() -> Iterator[None]:
    configure_lexicon_directory(None)
    yield
    configure_lexicon_directory(None)


async def _run_startup(lexicon_dir: str) -> dict[str, Any]:
    settings = get_settings()
    configured = settings.model_copy(
        update={"games": settings.games.model_copy(update={"lexicon_dir": lexicon_dir})}
    )
    ctx: dict[str, Any] = {}
    supervisor = MagicMock(run=AsyncMock())
    with (
        patch.object(worker_main, "get_settings", return_value=configured),
        patch.object(worker_main, "configure_logging"),
        patch.object(worker_main, "_start_healthz_sidecar"),
        patch.object(worker_main.revocation_listener, "run", new=AsyncMock()),
        patch.object(worker_main, "A2AConsumerSupervisor", return_value=supervisor),
        patch("contexts.agents.infrastructure.sandbox.docker_runsc.reap_idle_kernels", new=AsyncMock()),
    ):
        await worker_main._startup(ctx)
    await asyncio.gather(*(t for k, t in ctx.items() if k.endswith("_task")), return_exceptions=True)
    return ctx


async def test_the_worker_hands_the_directory_to_the_games_feature() -> None:
    with pytest.raises(LexiconUnavailable):
        await SHARED_LEXICONS.get("fixture")

    await _run_startup(str(_FIXTURES))

    assert (await SHARED_LEXICONS.get("fixture")) is not None


async def test_a_worker_without_the_setting_still_boots_with_no_packs() -> None:
    await _run_startup("")

    with pytest.raises(LexiconUnavailable):
        await SHARED_LEXICONS.get("fixture")
