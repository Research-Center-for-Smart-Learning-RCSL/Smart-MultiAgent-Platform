"""Immutable state and value objects of a Chinese Rummy game ([R30.51]).

A tile is an integer that indexes ``GameState.tiles`` (its face value), so identity
is stable for the whole game even when several tiles show the same character.
Hands and the pile are private to the server; nothing here is a read model, and the
views that expose parts of the state belong to the application layer ([R30.52]).
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass
from enum import StrEnum

from contexts.activities.domain.game.errors import GameConfigInvalid

MAX_SET_SIZE = 6
MIN_SEATS = 2
MAX_SEATS = 10

_MIN_SET_SIZE_RANGE = (2, 4)
_MAX_TURN_SECONDS = 3600


class TileUnit(StrEnum):
    COMPONENT = "component"
    CHARACTER = "character"


class GameStatus(StrEnum):
    ACTIVE = "active"
    FINISHED = "finished"


class EndReason(StrEnum):
    ALL_RACKS_EMPTY = "all_racks_empty"
    STALLED = "stalled"
    # The activation's own deadline passed.
    TIME_UP = "time_up"
    # The facilitator ended the activation while the game was still running.
    ENDED = "ended"


class MoveKind(StrEnum):
    PLAY = "play"
    DRAW = "draw"
    PASS = "pass"  # noqa: S105 - a draw on an empty pile, not a credential


@dataclass(frozen=True, slots=True)
class Rules:
    """The constraints a type configures ([R30.50]).

    ``max_dismantles`` caps how many sets the team may take apart over the whole
    round, not per turn: the limit is what forces the team to plan a rearrangement
    together instead of one player reshuffling the table alone.
    """

    unit: TileUnit
    min_set_size: int
    max_dismantles: int | None
    turn_seconds: int

    def __post_init__(self) -> None:
        low, high = _MIN_SET_SIZE_RANGE
        if not low <= self.min_set_size <= high:
            raise GameConfigInvalid(f"min_set_size must be between {low} and {high}")
        if self.max_dismantles is not None and self.max_dismantles < 1:
            raise GameConfigInvalid("max_dismantles must be null or a positive integer")
        if not 1 <= self.turn_seconds <= _MAX_TURN_SECONDS:
            raise GameConfigInvalid(f"turn_seconds must be between 1 and {_MAX_TURN_SECONDS}")


@dataclass(frozen=True, slots=True)
class GameState:
    """One game. ``hands`` and ``pile`` must never reach a shared read model.

    Sets are stored in canonical form (see ``engine.canonical_set``) and ``table``
    is kept sorted, so two equal tables compare equal regardless of how a client
    ordered them. ``hands`` are sorted tuples indexed by seat.
    """

    rules: Rules
    tiles: tuple[str, ...]
    hands: tuple[tuple[int, ...], ...]
    pile: tuple[int, ...]
    table: tuple[tuple[int, ...], ...]
    seat: int
    turn: int
    turn_deadline: dt.datetime
    version: int
    dismantles_used: int
    passes_in_row: int
    status: GameStatus
    end_reason: EndReason | None

    @property
    def active(self) -> bool:
        return self.status is GameStatus.ACTIVE

    @property
    def seats(self) -> int:
        return len(self.hands)


@dataclass(frozen=True, slots=True)
class Move:
    """What one committed turn did, for the public move log ([R30.53]).

    A draw records that a tile was drawn but never which one: the identity of a
    drawn tile is private until it is played.
    """

    kind: MoveKind
    seat: int
    turn: int
    automatic: bool
    added: tuple[tuple[int, ...], ...] = ()
    removed: tuple[tuple[int, ...], ...] = ()
    placed: int = 0


@dataclass(frozen=True, slots=True)
class Outcome:
    state: GameState
    move: Move
