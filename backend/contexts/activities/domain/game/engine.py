"""The rules of a Chinese Rummy game as pure transitions ([R30.51]).

Every function takes a :class:`GameState` and returns a new one, so a rejected play
cannot leave a half-applied state behind and the whole engine is testable without a
database. The caller supplies ``now``: turn deadlines are data, and an expired turn
is resolved when somebody next touches the game, not by a background job.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Sequence
from dataclasses import replace

from contexts.activities.domain.game.errors import (
    DismantleLimitExceeded,
    DuplicateTile,
    GameConfigInvalid,
    GameFinished,
    GameNotYourTurn,
    GameRuleError,
    GameVersionConflict,
    InvalidSet,
    NoTilePlayed,
    SetTooLarge,
    SetTooSmall,
    TableTileRemoved,
    TileNotInRack,
    UnknownTile,
)
from contexts.activities.domain.game.lexicon import Lexicon
from contexts.activities.domain.game.model import (
    MAX_SEATS,
    MAX_SET_SIZE,
    MIN_SEATS,
    EndReason,
    GameState,
    GameStatus,
    Move,
    MoveKind,
    Outcome,
    Rules,
    TileUnit,
)


def canonical_set(unit: TileUnit, tiles: Sequence[int]) -> tuple[int, ...]:
    """A set's identity. Component sets are unordered, character sets are not.

    Sorting component sets is what keeps a player who merely reorders the tiles of
    a set from being charged a dismantle.
    """
    return tuple(sorted(tiles)) if unit is TileUnit.COMPONENT else tuple(tiles)


def start_game(
    *,
    rules: Rules,
    tiles: Sequence[str],
    hands: Sequence[Sequence[int]],
    pile: Sequence[int],
    now: dt.datetime,
) -> GameState:
    """Seat 0 moves first. Every tile must be dealt exactly once and every rack non-empty."""
    if not MIN_SEATS <= len(hands) <= MAX_SEATS:
        raise GameConfigInvalid(f"a game needs {MIN_SEATS} to {MAX_SEATS} seats")
    dealt = [t for hand in hands for t in hand] + list(pile)
    if sorted(dealt) != list(range(len(tiles))):
        raise GameConfigInvalid("every tile must be dealt exactly once")
    if any(not hand for hand in hands):
        raise GameConfigInvalid("every seat needs at least one tile")
    return GameState(
        rules=rules,
        tiles=tuple(tiles),
        hands=tuple(tuple(sorted(hand)) for hand in hands),
        pile=tuple(pile),
        table=(),
        seat=0,
        turn=1,
        turn_deadline=now + dt.timedelta(seconds=rules.turn_seconds),
        version=0,
        dismantles_used=0,
        passes_in_row=0,
        status=GameStatus.ACTIVE,
        end_reason=None,
    )


def play(
    state: GameState,
    lexicon: Lexicon,
    *,
    seat: int,
    base_version: int,
    table: Sequence[Sequence[int]],
    now: dt.datetime,
) -> Outcome:
    """Replace the table with ``table``, adding at least one tile from the player's rack.

    The proposal is the whole next table, as in the physical game, so a rearrangement
    and a plain addition are the same request. Checks run in a fixed order and the
    first violation raises; nothing is applied unless all of them pass.
    """
    _guard(state, seat, base_version)
    rules = state.rules
    new_sets, placed = _read_proposal(state, table)
    hand = set(state.hands[seat])
    if not placed <= hand:
        raise TileNotInRack
    for index, tiles in enumerate(new_sets):
        _check_set(state, lexicon, index, tiles)

    new = set(new_sets)
    old = set(state.table)
    removed = tuple(s for s in state.table if s not in new)
    added = tuple(s for s in sorted(new_sets) if s not in old)
    if rules.max_dismantles_per_turn is not None and len(removed) > rules.max_dismantles_per_turn:
        raise DismantleLimitExceeded
    if rules.max_dismantles is not None and state.dismantles_used + len(removed) > rules.max_dismantles:
        raise DismantleLimitExceeded

    hands = list(state.hands)
    hands[seat] = tuple(sorted(hand - placed))
    moved = replace(
        state,
        hands=tuple(hands),
        table=tuple(sorted(new_sets)),
        dismantles_used=state.dismantles_used + len(removed),
        passes_in_row=0,
        version=state.version + 1,
    )
    move = Move(
        kind=MoveKind.PLAY,
        seat=seat,
        turn=state.turn,
        automatic=False,
        added=added,
        removed=removed,
        placed=len(placed),
    )
    return Outcome(_advance(moved, now), move)


def draw(state: GameState, *, seat: int, base_version: int, now: dt.datetime) -> Outcome:
    """Take the top tile and end the turn; with an empty pile this is a pass."""
    _guard(state, seat, base_version)
    return _draw_turn(state, automatic=False, next_turn_starts=now)


# A play refused for one of these broke a rule of the game, and it costs the turn
# ([R30.51]). Every other refusal is about the request itself (a stale version, a
# tile the player does not hold, a table tile left out), which the board prevents
# and a race can cause, so it costs nothing.
PENALISED_RULE_ERRORS: tuple[type[GameRuleError], ...] = (
    InvalidSet,
    SetTooSmall,
    SetTooLarge,
    DismantleLimitExceeded,
)


def penalty_draw(state: GameState, *, seat: int, base_version: int, now: dt.datetime) -> Outcome:
    """End the turn of a player whose play was refused, as a draw marked as a penalty."""
    _guard(state, seat, base_version)
    return _draw_turn(state, automatic=False, next_turn_starts=now, penalty=True)


def check_staging(
    state: GameState,
    *,
    seat: int,
    base_version: int,
    sets: Sequence[Sequence[int]],
    loose: Sequence[int],
) -> None:
    """Refuse an arrangement the room must not be shown ([R30.52], [R30.56]).

    Only the seat on turn, at the current version, and only tiles on the table or in
    that seat's rack, each once: the room then sees nothing the player could not put
    on the table themselves. Nothing about the sets is judged; an arrangement in
    progress is incomplete by definition.
    """
    _guard(state, seat, base_version)
    allowed = {t for tiles in state.table for t in tiles} | set(state.hands[seat])
    seen: set[int] = set()
    for index, tiles in enumerate((*sets, loose)):
        for tile in tiles:
            if not 0 <= tile < len(state.tiles):
                raise UnknownTile(set_index=index)
            if tile in seen:
                raise DuplicateTile(set_index=index)
            if tile not in allowed:
                raise TileNotInRack(set_index=index)
            seen.add(tile)


def expire_turns(state: GameState, *, now: dt.datetime) -> tuple[GameState, tuple[Move, ...]]:
    """Resolve every turn whose deadline has passed with an automatic draw.

    The next turn starts at the expired deadline, not at ``now``: a game nobody
    touched for several minutes must resolve to the same state whenever and by
    whoever it is next read. Terminates because each step either shrinks the pile or
    adds a pass, and the passes of one empty pile end the game.
    """
    moves: list[Move] = []
    while state.active and now >= state.turn_deadline:
        outcome = _draw_turn(state, automatic=True, next_turn_starts=state.turn_deadline)
        state = outcome.state
        moves.append(outcome.move)
    return state, tuple(moves)


def finish(state: GameState, reason: EndReason) -> GameState:
    """End the game from outside the rules, e.g. the activation's own deadline."""
    if not state.active:
        return state
    return replace(state, status=GameStatus.FINISHED, end_reason=reason, version=state.version + 1)


def _guard(state: GameState, seat: int, base_version: int) -> None:
    if not state.active:
        raise GameFinished
    if base_version != state.version:
        raise GameVersionConflict
    if seat != state.seat:
        raise GameNotYourTurn


def _read_proposal(
    state: GameState, table: Sequence[Sequence[int]]
) -> tuple[list[tuple[int, ...]], set[int]]:
    """Canonicalise a proposed table and return it with the tiles it newly places."""
    seen: set[int] = set()
    new_sets: list[tuple[int, ...]] = []
    for index, raw in enumerate(table):
        for tile in raw:
            if not 0 <= tile < len(state.tiles):
                raise UnknownTile(set_index=index)
            if tile in seen:
                raise DuplicateTile(set_index=index)
            seen.add(tile)
        new_sets.append(canonical_set(state.rules.unit, raw))
    on_table = {t for tiles in state.table for t in tiles}
    if on_table - seen:
        raise TableTileRemoved
    placed = seen - on_table
    if not placed:
        raise NoTilePlayed
    return new_sets, placed


def _check_set(state: GameState, lexicon: Lexicon, index: int, tiles: tuple[int, ...]) -> None:
    if len(tiles) < state.rules.min_set_size:
        raise SetTooSmall(set_index=index)
    if len(tiles) > MAX_SET_SIZE:
        raise SetTooLarge(set_index=index)
    if not lexicon.forms(state.rules.unit, [state.tiles[t] for t in tiles]):
        raise InvalidSet(set_index=index)


def _draw_turn(
    state: GameState, *, automatic: bool, next_turn_starts: dt.datetime, penalty: bool = False
) -> Outcome:
    seat = state.seat
    hands = list(state.hands)
    if state.pile:
        hands[seat] = tuple(sorted((*hands[seat], state.pile[0])))
        pile = state.pile[1:]
        kind = MoveKind.DRAW
        passes = 0
    else:
        pile = state.pile
        kind = MoveKind.PASS
        passes = state.passes_in_row + 1
    moved = replace(
        state,
        hands=tuple(hands),
        pile=pile,
        passes_in_row=passes,
        version=state.version + 1,
    )
    move = Move(kind=kind, seat=seat, turn=state.turn, automatic=automatic, penalty=penalty)
    holders = sum(1 for hand in hands if hand)
    if kind is MoveKind.PASS and passes >= holders:
        return Outcome(replace(moved, status=GameStatus.FINISHED, end_reason=EndReason.STALLED), move)
    return Outcome(_advance(moved, next_turn_starts), move)


def _advance(state: GameState, turn_starts: dt.datetime) -> GameState:
    """Hand the turn to the next seat that still holds tiles, or end the game."""
    for step in range(1, state.seats + 1):
        nxt = (state.seat + step) % state.seats
        if state.hands[nxt]:
            return replace(
                state,
                seat=nxt,
                turn=state.turn + 1,
                turn_deadline=turn_starts + dt.timedelta(seconds=state.rules.turn_seconds),
            )
    return replace(state, status=GameStatus.FINISHED, end_reason=EndReason.ALL_RACKS_EMPTY)
