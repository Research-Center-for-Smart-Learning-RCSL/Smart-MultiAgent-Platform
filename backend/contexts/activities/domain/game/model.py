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

MIN_SET_SIZE_RANGE = (2, 4)
_MAX_TURN_SECONDS = 3600


class TileUnit(StrEnum):
    COMPONENT = "component"
    CHARACTER = "character"


class Structure(StrEnum):
    """How the two components of a character are arranged: side by side or stacked.

    The first component is the left or the top one, as in the research pair table.
    """

    LEFT_RIGHT = "lr"
    TOP_BOTTOM = "tb"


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

    ``max_dismantles_per_turn`` caps the sets one play may take apart; it is the
    limit the study uses, because a limit over the whole round ended rearrangement
    after two turns. ``max_dismantles`` is the older limit over the whole round, still
    enforced when a stored configuration sets it. Zero per turn forbids taking any set
    apart, which is how the deal solver asks whether a deal needs rearrangement.
    """

    unit: TileUnit
    min_set_size: int
    max_dismantles: int | None
    turn_seconds: int
    max_dismantles_per_turn: int | None = None
    # A component set must match its character's order and structure ([R30.55]).
    placement: bool = False

    def __post_init__(self) -> None:
        if self.placement and self.unit is not TileUnit.COMPONENT:
            raise GameConfigInvalid("placement is judged only for component tiles")
        low, high = MIN_SET_SIZE_RANGE
        if not low <= self.min_set_size <= high:
            raise GameConfigInvalid(f"min_set_size must be between {low} and {high}")
        if self.max_dismantles is not None and self.max_dismantles < 1:
            raise GameConfigInvalid("max_dismantles must be null or a positive integer")
        if self.max_dismantles_per_turn is not None and self.max_dismantles_per_turn < 0:
            raise GameConfigInvalid("max_dismantles_per_turn must be null or not negative")
        if not 1 <= self.turn_seconds <= _MAX_TURN_SECONDS:
            raise GameConfigInvalid(f"turn_seconds must be between 1 and {_MAX_TURN_SECONDS}")


@dataclass(frozen=True, slots=True)
class GameState:
    """One game. ``hands`` and ``pile`` must never reach a shared read model.

    Sets are stored in canonical form (see ``engine.canonical_set``) and ``table``
    is kept sorted, so two equal tables compare equal regardless of how a client
    ordered them. ``hands`` are sorted tuples indexed by seat. In a game that judges
    placement, ``structures`` runs parallel to ``table``; otherwise it is empty.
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
    structures: tuple[Structure | None, ...] = ()

    def structure_of(self, index: int) -> Structure | None:
        return self.structures[index] if self.structures else None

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
    drawn tile is private until it is played. ``penalty`` marks the draw that ends a
    turn whose play was refused for a rule of the game.
    """

    kind: MoveKind
    seat: int
    turn: int
    automatic: bool
    added: tuple[tuple[int, ...], ...] = ()
    removed: tuple[tuple[int, ...], ...] = ()
    placed: int = 0
    penalty: bool = False
    # Parallel to ``added`` and ``removed`` in a game that judges placement, else empty.
    added_structures: tuple[Structure | None, ...] = ()
    removed_structures: tuple[Structure | None, ...] = ()


@dataclass(frozen=True, slots=True)
class Outcome:
    state: GameState
    move: Move
