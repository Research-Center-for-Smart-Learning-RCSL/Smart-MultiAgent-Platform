"""Repository for Chinese Rummy games ([R30.51], [R30.52], [R30.53]).

Two views of one game are kept apart on purpose. :meth:`GameRepository.get_by_activation`
returns the engine view, with every rack and the pile, for code that is about to run
the rules. Nothing here builds a participant-facing read: the application layer
shapes those, so the one place that decides what a participant may see is not the
place that happens to load the rows. Caller owns commit.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from contexts.activities.domain.game import (
    EndReason,
    GameState,
    GameStatus,
    Move,
    parse_game_config,
)
from contexts.activities.domain.game.errors import GameVersionConflict
from contexts.activities.infrastructure import tables as t
from shared_kernel.auth.clients import now
from shared_kernel.db.rowcount import rowcount

_GAME = t.activity_games
_HANDS = t.activity_game_hands
_MOVES = t.activity_game_moves
_SESSIONS = t.activity_sessions


@dataclass(frozen=True, slots=True)
class Participant:
    """One seat: the session that owns it and the person behind the session."""

    session_id: uuid.UUID
    subject_id: uuid.UUID
    is_guest: bool


@dataclass(frozen=True, slots=True)
class StoredGame:
    id: uuid.UUID
    activation_id: uuid.UUID
    state: GameState
    seats: tuple[Participant, ...]
    config: dict[str, Any]
    lexicon_version: str
    seed: int
    created_at: dt.datetime
    finished_at: dt.datetime | None


@dataclass(frozen=True, slots=True)
class StoredMove:
    n: int
    seat: int
    turn: int
    kind: str
    automatic: bool
    added: tuple[tuple[int, ...], ...]
    removed: tuple[tuple[int, ...], ...]
    placed: int
    created_at: dt.datetime


def _sets(raw: Any) -> tuple[tuple[int, ...], ...]:
    return tuple(tuple(int(t_) for t_ in s) for s in raw)


class GameRepository:
    def __init__(self, db: AsyncSession) -> None:
        self._db = db

    async def create(
        self,
        *,
        activation_id: uuid.UUID,
        state: GameState,
        session_ids: Sequence[uuid.UUID],
        config: dict[str, Any],
        lexicon_version: str,
        seed: int,
    ) -> uuid.UUID:
        """Insert a game and its roster. One game per activation (a unique), so a
        second insert for the same activation is an ``IntegrityError`` and not a
        silent second table."""
        result = await self._db.execute(
            _GAME.insert()
            .values(
                activation_id=activation_id,
                status=state.status.value,
                version=state.version,
                config=config,
                lexicon_version=lexicon_version,
                seed=seed,
                tiles=list(state.tiles),
                pile=list(state.pile),
                table_sets=[list(s) for s in state.table],
                seat=state.seat,
                turn=state.turn,
                turn_deadline=state.turn_deadline,
                dismantles_used=state.dismantles_used,
                passes_in_row=state.passes_in_row,
            )
            .returning(_GAME.c.id)
        )
        game_id: uuid.UUID = result.scalar_one()
        await self._db.execute(
            _HANDS.insert(),
            [
                {"game_id": game_id, "seat": seat, "session_id": session_id, "tiles": list(state.hands[seat])}
                for seat, session_id in enumerate(session_ids)
            ],
        )
        return game_id

    async def get_by_activation(self, activation_id: uuid.UUID, *, lock: bool = False) -> StoredGame | None:
        """The engine view of an activation's game.

        ``lock`` takes ``FOR UPDATE`` on the game row, which is what serialises two
        players acting at once: the second waits, then fails the version check
        against what the first committed.
        """
        statement = sa.select(_GAME).where(_GAME.c.activation_id == activation_id)
        if lock:
            statement = statement.with_for_update()
        game = (await self._db.execute(statement)).first()
        if game is None:
            return None
        hands = (
            await self._db.execute(
                sa.select(
                    _HANDS.c.seat,
                    _HANDS.c.session_id,
                    _HANDS.c.tiles,
                    _SESSIONS.c.subject_user_id,
                    _SESSIONS.c.subject_kind,
                )
                .select_from(_HANDS.join(_SESSIONS, _SESSIONS.c.id == _HANDS.c.session_id))
                .where(_HANDS.c.game_id == game.id)
                .order_by(_HANDS.c.seat)
            )
        ).all()
        config = dict(game.config)
        state = GameState(
            rules=parse_game_config(config).rules(),
            tiles=tuple(game.tiles),
            hands=tuple(tuple(int(x) for x in h.tiles) for h in hands),
            pile=tuple(int(x) for x in game.pile),
            table=_sets(game.table_sets),
            seat=game.seat,
            turn=game.turn,
            turn_deadline=game.turn_deadline,
            version=game.version,
            dismantles_used=game.dismantles_used,
            passes_in_row=game.passes_in_row,
            status=GameStatus(game.status),
            end_reason=EndReason(game.end_reason) if game.end_reason is not None else None,
        )
        return StoredGame(
            id=game.id,
            activation_id=game.activation_id,
            state=state,
            seats=tuple(
                Participant(h.session_id, h.subject_user_id, h.subject_kind == "guest") for h in hands
            ),
            config=config,
            lexicon_version=game.lexicon_version,
            seed=game.seed,
            created_at=game.created_at,
            finished_at=game.finished_at,
        )

    async def save(self, stored: StoredGame, state: GameState) -> None:
        """Persist ``state`` over ``stored``, which must be the version just read.

        The version guard is belt and braces next to the row lock: a caller that
        skipped the lock would lose the race here instead of overwriting a
        newer table.
        """
        finished = state.status is GameStatus.FINISHED and stored.state.status is not GameStatus.FINISHED
        values: dict[str, Any] = {
            "status": state.status.value,
            "end_reason": state.end_reason.value if state.end_reason is not None else None,
            "version": state.version,
            "pile": list(state.pile),
            "table_sets": [list(s) for s in state.table],
            "seat": state.seat,
            "turn": state.turn,
            "turn_deadline": state.turn_deadline,
            "dismantles_used": state.dismantles_used,
            "passes_in_row": state.passes_in_row,
        }
        if finished:
            values["finished_at"] = now()
        result = await self._db.execute(
            _GAME.update()
            .where(sa.and_(_GAME.c.id == stored.id, _GAME.c.version == stored.state.version))
            .values(**values)
        )
        if not rowcount(result):
            raise GameVersionConflict
        for seat, tiles in enumerate(state.hands):
            if tiles != stored.state.hands[seat]:
                await self._db.execute(
                    _HANDS.update()
                    .where(sa.and_(_HANDS.c.game_id == stored.id, _HANDS.c.seat == seat))
                    .values(tiles=list(tiles))
                )

    async def append_moves(self, game_id: uuid.UUID, first_n: int, moves: Sequence[Move]) -> None:
        """Append committed turns; ``first_n`` is the game version after the first one."""
        if not moves:
            return
        await self._db.execute(
            _MOVES.insert(),
            [
                {
                    "game_id": game_id,
                    "n": first_n + i,
                    "seat": move.seat,
                    "turn": move.turn,
                    "kind": move.kind.value,
                    "automatic": move.automatic,
                    "added": [list(s) for s in move.added],
                    "removed": [list(s) for s in move.removed],
                    "placed": move.placed,
                }
                for i, move in enumerate(moves)
            ],
        )

    async def list_moves(self, game_id: uuid.UUID) -> list[StoredMove]:
        rows = (
            await self._db.execute(sa.select(_MOVES).where(_MOVES.c.game_id == game_id).order_by(_MOVES.c.n))
        ).all()
        return [
            StoredMove(
                n=r.n,
                seat=r.seat,
                turn=r.turn,
                kind=r.kind,
                automatic=r.automatic,
                added=_sets(r.added),
                removed=_sets(r.removed),
                placed=r.placed,
                created_at=r.created_at,
            )
            for r in rows
        ]


__all__ = ["GameRepository", "Participant", "StoredGame", "StoredMove"]
