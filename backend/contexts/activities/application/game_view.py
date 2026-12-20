"""What a participant may see of a game ([R30.52]).

The one place that decides which tiles leave the server. A rack is returned only to
its owner and only as ``my_rack``; every other seat is a count. The pile is a count,
and the face of a tile appears for the table, which is public by the rules of the
game, and for the viewer's own rack. Anything that needs another view (the research
export, the agent state block) is built from these types or from the move log, never
from a stored hand, so a leak has one place to be looked for.
"""

from __future__ import annotations

import datetime as dt
import uuid
from dataclasses import dataclass
from typing import Any

from contexts.activities.domain.game import EndReason, GameStatus
from contexts.activities.infrastructure.repositories.game_repo import StoredGame


@dataclass(frozen=True, slots=True)
class TileView:
    id: int
    value: str


@dataclass(frozen=True, slots=True)
class SeatView:
    seat: int
    subject_id: uuid.UUID
    is_guest: bool
    rack_count: int


@dataclass(frozen=True, slots=True)
class GameView:
    game_id: uuid.UUID
    activation_id: uuid.UUID
    version: int
    status: GameStatus
    end_reason: EndReason | None
    rules: dict[str, Any]
    turn: int
    seat: int
    turn_deadline: dt.datetime
    pile_count: int
    dismantles_used: int
    table: tuple[tuple[TileView, ...], ...]
    seats: tuple[SeatView, ...]
    my_seat: int | None
    my_rack: tuple[TileView, ...] | None


@dataclass(frozen=True, slots=True)
class GameRead:
    """A view plus whether producing it advanced the game.

    A read can persist expired turns, and the room has to be told when it did:
    the readers who triggered nothing still hold the old version.
    """

    view: GameView
    changed: bool


def build_view(stored: StoredGame, viewer_subject_id: uuid.UUID | None) -> GameView:
    state = stored.state
    my_seat = next((i for i, p in enumerate(stored.seats) if p.subject_id == viewer_subject_id), None)
    return GameView(
        game_id=stored.id,
        activation_id=stored.activation_id,
        version=state.version,
        status=state.status,
        end_reason=state.end_reason,
        rules={
            "unit": state.rules.unit.value,
            "min_set_size": state.rules.min_set_size,
            "max_dismantles": state.rules.max_dismantles,
            "max_dismantles_per_turn": state.rules.max_dismantles_per_turn,
            "turn_seconds": state.rules.turn_seconds,
        },
        turn=state.turn,
        seat=state.seat,
        turn_deadline=state.turn_deadline,
        pile_count=len(state.pile),
        dismantles_used=state.dismantles_used,
        table=tuple(tuple(TileView(t, state.tiles[t]) for t in tiles) for tiles in state.table),
        seats=tuple(
            SeatView(i, p.subject_id, p.is_guest, len(state.hands[i])) for i, p in enumerate(stored.seats)
        ),
        my_seat=my_seat,
        my_rack=(
            tuple(TileView(t, state.tiles[t]) for t in state.hands[my_seat]) if my_seat is not None else None
        ),
    )


__all__ = ["GameView", "SeatView", "TileView", "build_view"]
