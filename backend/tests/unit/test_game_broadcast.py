"""What a room learns about its game ([R30.52], AC-10).

The room channel is a blind relay to every participant and to every agent reading
the room, so the payload is the whole of what leaks. These assertions are exact
equality on purpose: adding a key, even a harmless-looking one, has to be a
decision that changes this test.
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest

from contexts.activities.interfaces import broadcast

_ROOM = uuid.uuid4()
_ACTIVATION = uuid.uuid4()


@pytest.fixture
def emitted(monkeypatch: pytest.MonkeyPatch) -> list[tuple[Any, str, dict[str, Any]]]:
    sent: list[tuple[Any, str, dict[str, Any]]] = []

    class _Publisher:
        def __init__(self, channel: object) -> None:
            self._channel = channel

        async def emit(self, event: str, payload: dict[str, Any]) -> None:
            sent.append((self._channel, event, payload))

    monkeypatch.setattr(broadcast, "Publisher", _Publisher)
    monkeypatch.setattr(broadcast, "room_channel", lambda room: f"room:{room}")
    return sent


class TestGameUpdated:
    async def test_the_payload_is_two_ids_and_a_version_and_nothing_else(
        self, emitted: list[tuple[Any, str, dict[str, Any]]]
    ) -> None:
        await broadcast.dispatch_game_updated(_ROOM, _ACTIVATION, 12)
        assert emitted == [
            (f"room:{_ROOM}", "activity.game.updated", {"activation_id": str(_ACTIVATION), "version": 12})
        ]

    async def test_a_dead_channel_never_fails_the_committed_move(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        class _Down:
            def __init__(self, _channel: object) -> None:
                pass

            async def emit(self, event: str, payload: dict[str, Any]) -> None:
                raise ConnectionError("redis is down")

        monkeypatch.setattr(broadcast, "Publisher", _Down)
        monkeypatch.setattr(broadcast, "room_channel", lambda room: f"room:{room}")
        await broadcast.dispatch_game_updated(_ROOM, _ACTIVATION, 1)
