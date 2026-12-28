"""What a participant may see of a game ([R30.52]).

The one place that decides which tiles leave the server. Hands are open to the
room: a participant's read carries every seat's tiles, since the game is
cooperative and players were typing their racks into the chat anyway. Agents
reading the room see them too ([R30.52], decided with agent seats in phase 4); a
view built with ``show_hands=False`` carries counts only. The pile is always a
count. Anything that needs another view (the research export, the agent state
block) is built from these types or from the move log, never from a stored hand, so
a leak has one place to be looked for.

Two exceptions, both tiles a player chose to put on the table ([R30.52]): the
arrangement the player on turn is staging, shown while its version and seat still
match the game, and the sets of the move log, which were on the table when logged.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from contexts.activities.domain.game import EndReason, GameStatus, Lexicon, Structure
from contexts.activities.infrastructure.game_staging_store import StoredStaging
from contexts.activities.infrastructure.repositories.game_repo import MoveCounts, StoredGame, StoredMove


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
    #: The seat's tiles; None in a view built without hands.
    tiles: tuple[TileView, ...] | None = None
    #: A seated agent ([R30.58]).
    is_agent: bool = False


@dataclass(frozen=True, slots=True)
class SetView:
    tiles: tuple[TileView, ...]
    #: What the set forms in the lexicon; empty when no lexicon was at hand.
    forms: tuple[str, ...]
    #: How the set is arranged, in a game that judges placement.
    structure: Structure | None = None


@dataclass(frozen=True, slots=True)
class MoveView:
    """One committed turn. A draw names no tile: what was drawn stays private."""

    n: int
    seat: int
    turn: int
    kind: str
    automatic: bool
    penalty: bool
    placed: int
    added: tuple[SetView, ...]
    removed: tuple[SetView, ...]


@dataclass(frozen=True, slots=True)
class SummaryView:
    """How a finished game went, for the end-of-game summary ([R30.56])."""

    turns: int
    plays: int
    draws: int
    passes: int
    automatic: int
    penalties: int
    refused: int
    dismantles_used: int
    tiles_left: int


@dataclass(frozen=True, slots=True)
class StagingView:
    """What the player on turn is arranging, read only for everyone else.

    No validity or formed text: the arrangement is unfinished by definition, and
    judging it live would let the room use the server as a dictionary.
    """

    seat: int
    sets: tuple[tuple[TileView, ...], ...]
    loose: tuple[TileView, ...]
    #: Parallel to ``sets`` in a game that judges placement, else empty.
    structures: tuple[Structure | None, ...] = ()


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
    table_forms: tuple[tuple[str, ...], ...] = ()
    #: Parallel to ``table`` in a game that judges placement, else empty.
    table_structures: tuple[Structure | None, ...] = ()
    recent_moves: tuple[MoveView, ...] = ()
    summary: SummaryView | None = None
    staging: StagingView | None = None


@dataclass(frozen=True, slots=True)
class GameRead:
    """A view plus whether producing it advanced the game.

    A read can persist expired turns, and the room has to be told when it did:
    the readers who triggered nothing still hold the old version.
    """

    view: GameView
    changed: bool


def build_view(
    stored: StoredGame,
    viewer_subject_id: uuid.UUID | None,
    *,
    lexicon: Lexicon | None = None,
    recent: Sequence[StoredMove] = (),
    counts: MoveCounts | None = None,
    staging: StoredStaging | None = None,
    show_hands: bool = False,
) -> GameView:
    """The view of ``viewer_subject_id``; the keyword parts are filled only when given.

    The agent block's reader passes no staging, which is how a staged arrangement
    never reaches an agent.
    """
    state = stored.state

    def face(tile: int) -> TileView:
        return TileView(tile, state.tiles[tile])

    def forms(tiles: Sequence[int], structure: Structure | None = None) -> tuple[str, ...]:
        if lexicon is None:
            return ()
        values = [state.tiles[t] for t in tiles]
        if state.rules.placement:
            return lexicon.placed_forms(values, structure) if structure is not None else ()
        return lexicon.forms(state.rules.unit, values)

    def set_view(tiles: Sequence[int], structure: Structure | None = None) -> SetView:
        return SetView(tuple(face(t) for t in tiles), forms(tiles, structure), structure)

    def sets_view(
        sets: Sequence[Sequence[int]], structures: Sequence[Structure | None]
    ) -> tuple[SetView, ...]:
        return tuple(set_view(s, structures[i] if structures else None) for i, s in enumerate(sets))

    my_seat = next((i for i, p in enumerate(stored.seats) if p.subject_id == viewer_subject_id), None)
    shown_staging = None
    if (
        staging is not None
        and state.active
        and (staging.version, staging.seat) == (state.version, state.seat)
    ):
        shown_staging = StagingView(
            seat=staging.seat,
            sets=tuple(tuple(face(t) for t in s) for s in staging.sets),
            loose=tuple(face(t) for t in staging.loose),
            structures=staging.structures if state.rules.placement else (),
        )
    summary = None
    if counts is not None and not state.active:
        summary = SummaryView(
            # The committed turns. state.turn is the one in progress, which a game ended
            # by time or by the facilitator never finished.
            turns=counts.plays + counts.draws + counts.passes + counts.penalties,
            plays=counts.plays,
            draws=counts.draws,
            passes=counts.passes,
            automatic=counts.automatic,
            penalties=counts.penalties,
            refused=counts.refused,
            dismantles_used=state.dismantles_used,
            tiles_left=sum(len(hand) for hand in state.hands),
        )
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
            "placement": state.rules.placement,
        },
        turn=state.turn,
        seat=state.seat,
        turn_deadline=state.turn_deadline,
        pile_count=len(state.pile),
        dismantles_used=state.dismantles_used,
        table=tuple(tuple(TileView(t, state.tiles[t]) for t in tiles) for tiles in state.table),
        seats=tuple(
            SeatView(
                i,
                p.subject_id,
                p.is_guest,
                len(state.hands[i]),
                tuple(face(t) for t in state.hands[i]) if show_hands else None,
                is_agent=p.is_agent,
            )
            for i, p in enumerate(stored.seats)
        ),
        my_seat=my_seat,
        my_rack=(
            tuple(TileView(t, state.tiles[t]) for t in state.hands[my_seat]) if my_seat is not None else None
        ),
        table_forms=(
            tuple(forms(tiles, state.structure_of(i)) for i, tiles in enumerate(state.table))
            if lexicon is not None
            else ()
        ),
        table_structures=state.structures,
        recent_moves=tuple(
            MoveView(
                n=m.n,
                seat=m.seat,
                turn=m.turn,
                kind=m.kind,
                automatic=m.automatic,
                penalty=m.penalty,
                placed=m.placed,
                added=sets_view(m.added, m.added_structures),
                removed=sets_view(m.removed, m.removed_structures),
            )
            for m in recent
        ),
        summary=summary,
        staging=shown_staging,
    )


__all__ = [
    "GameView",
    "MoveView",
    "SeatView",
    "SetView",
    "StagingView",
    "SummaryView",
    "TileView",
    "build_view",
]
