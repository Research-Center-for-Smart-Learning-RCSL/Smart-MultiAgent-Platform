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
    Structure,
    parse_game_config,
)
from contexts.activities.domain.game.errors import GameVersionConflict
from contexts.activities.domain.models import (
    ResearchExportGame,
    ResearchExportGameAttempt,
    ResearchExportGameMove,
    SubjectKind,
)
from contexts.activities.infrastructure import tables as t
from shared_kernel.auth.clients import now
from shared_kernel.db.rowcount import rowcount

_GAME = t.activity_games
_HANDS = t.activity_game_hands
_MOVES = t.activity_game_moves
_ATTEMPTS = t.activity_game_attempts
_SESSIONS = t.activity_sessions
_ACTIVATIONS = t.activity_activations
_TYPES = t.activity_types


@dataclass(frozen=True, slots=True)
class Participant:
    """One seat: the session that owns it and the person or agent behind it."""

    session_id: uuid.UUID
    subject_id: uuid.UUID
    is_guest: bool
    # A seated agent ([R30.58]); never also a guest.
    is_agent: bool = False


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
    deal_set: str | None = None
    deal: str | None = None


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
    penalty: bool = False
    added_structures: tuple[Structure | None, ...] = ()
    removed_structures: tuple[Structure | None, ...] = ()


@dataclass(frozen=True, slots=True)
class MoveCounts:
    """How a game was played, for the end-of-game summary ([R30.56])."""

    plays: int
    draws: int
    passes: int
    automatic: int
    penalties: int
    refused: int


def _placed_sets(raw: Any) -> tuple[tuple[tuple[int, ...], ...], tuple[Structure | None, ...]]:
    """Sets as stored: a list of tile ids, or ``{"tiles", "structure"}`` for a set
    of a game that judges placement (phase 3, no migration: the columns are JSONB)."""
    tiles: list[tuple[int, ...]] = []
    structures: list[Structure | None] = []
    for item in raw:
        if isinstance(item, dict):
            tiles.append(tuple(int(t_) for t_ in item["tiles"]))
            structures.append(Structure(item["structure"]) if item.get("structure") else None)
        else:
            tiles.append(tuple(int(t_) for t_ in item))
            structures.append(None)
    return tuple(tiles), tuple(structures)


def _stored_sets(sets: Sequence[Sequence[int]], structures: Sequence[Structure | None] = ()) -> list[Any]:
    """The JSONB form of ``sets``; ``structures`` is parallel, or empty for none."""
    out: list[Any] = []
    for index, tiles in enumerate(sets):
        structure = structures[index] if structures else None
        ids = [int(t_) for t_ in tiles]
        out.append(ids if structure is None else {"tiles": ids, "structure": structure.value})
    return out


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
        deal_set: str | None = None,
        deal: str | None = None,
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
                deal_set=deal_set,
                deal=deal,
                tiles=list(state.tiles),
                pile=list(state.pile),
                table_sets=_stored_sets(state.table, state.structures),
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
        rules = parse_game_config(config).rules()
        table, structures = _placed_sets(game.table_sets)
        state = GameState(
            rules=rules,
            tiles=tuple(game.tiles),
            hands=tuple(tuple(int(x) for x in h.tiles) for h in hands),
            pile=tuple(int(x) for x in game.pile),
            table=table,
            seat=game.seat,
            turn=game.turn,
            turn_deadline=game.turn_deadline,
            version=game.version,
            dismantles_used=game.dismantles_used,
            passes_in_row=game.passes_in_row,
            status=GameStatus(game.status),
            end_reason=EndReason(game.end_reason) if game.end_reason is not None else None,
            structures=structures if rules.placement else (),
        )
        return StoredGame(
            id=game.id,
            activation_id=game.activation_id,
            state=state,
            seats=tuple(
                Participant(
                    h.session_id,
                    h.subject_user_id,
                    is_guest=h.subject_kind == SubjectKind.GUEST.value,
                    is_agent=h.subject_kind == SubjectKind.AGENT.value,
                )
                for h in hands
            ),
            config=config,
            lexicon_version=game.lexicon_version,
            seed=game.seed,
            created_at=game.created_at,
            finished_at=game.finished_at,
            deal_set=game.deal_set,
            deal=game.deal,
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
            "table_sets": _stored_sets(state.table, state.structures),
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
                    "added": _stored_sets(move.added, move.added_structures),
                    "removed": _stored_sets(move.removed, move.removed_structures),
                    "placed": move.placed,
                    "penalty": move.penalty,
                }
                for i, move in enumerate(moves)
            ],
        )

    async def record_attempt(
        self,
        game_id: uuid.UUID,
        *,
        version: int,
        turn: int,
        seat: int,
        proposed: Sequence[Sequence[int]],
        code: str,
        set_index: int | None,
        structures: Sequence[Structure | None] = (),
    ) -> None:
        """Append a refused play. The caller holds the game row lock, which is what
        makes the next number safe to take as one more than the last."""
        last = (
            await self._db.execute(
                sa.select(sa.func.coalesce(sa.func.max(_ATTEMPTS.c.n), 0)).where(
                    _ATTEMPTS.c.game_id == game_id
                )
            )
        ).scalar_one()
        await self._db.execute(
            _ATTEMPTS.insert().values(
                game_id=game_id,
                n=int(last) + 1,
                version=version,
                turn=turn,
                seat=seat,
                proposed=_stored_sets(proposed, structures),
                code=code,
                set_index=set_index,
            )
        )

    async def recent_moves(self, game_id: uuid.UUID, *, limit: int) -> list[StoredMove]:
        """The last ``limit`` committed turns, oldest first."""
        rows = (
            await self._db.execute(
                sa.select(_MOVES).where(_MOVES.c.game_id == game_id).order_by(_MOVES.c.n.desc()).limit(limit)
            )
        ).all()
        return [_stored_move(r) for r in reversed(rows)]

    async def move_counts(self, game_id: uuid.UUID) -> MoveCounts:
        kinds = (
            await self._db.execute(
                sa.select(
                    sa.func.count().filter(_MOVES.c.kind == "play"),
                    sa.func.count().filter(sa.and_(_MOVES.c.kind == "draw", sa.not_(_MOVES.c.penalty))),
                    sa.func.count().filter(sa.and_(_MOVES.c.kind == "pass", sa.not_(_MOVES.c.penalty))),
                    sa.func.count().filter(_MOVES.c.automatic),
                    sa.func.count().filter(_MOVES.c.penalty),
                ).where(_MOVES.c.game_id == game_id)
            )
        ).one()
        refused = (
            await self._db.execute(
                sa.select(sa.func.count()).select_from(_ATTEMPTS).where(_ATTEMPTS.c.game_id == game_id)
            )
        ).scalar_one()
        return MoveCounts(
            plays=int(kinds[0]),
            draws=int(kinds[1]),
            passes=int(kinds[2]),
            automatic=int(kinds[3]),
            penalties=int(kinds[4]),
            refused=int(refused),
        )

    async def list_for_research_export(
        self,
        *,
        chatroom_ids: Sequence[uuid.UUID],
        created_after: dt.datetime | None = None,
        created_before: dt.datetime | None = None,
    ) -> list[ResearchExportGame]:
        """Games of these rooms for the research export ([R30.54]), oldest first.

        ``tiles`` is read only to turn a played set's ids into face values; the
        racks, the pile and the seed are never selected, so nothing private can reach
        the projection however it is later extended.
        """
        clauses: list[sa.ColumnElement[bool]] = [_ACTIVATIONS.c.chatroom_id.in_(list(chatroom_ids))]
        if created_after:
            clauses.append(_GAME.c.created_at >= created_after)
        if created_before:
            clauses.append(_GAME.c.created_at < created_before)
        games = (
            await self._db.execute(
                sa.select(
                    _GAME.c.id,
                    _GAME.c.activation_id,
                    _GAME.c.status,
                    _GAME.c.end_reason,
                    _GAME.c.turn,
                    _GAME.c.dismantles_used,
                    _GAME.c.config,
                    _GAME.c.lexicon_version,
                    _GAME.c.tiles,
                    _GAME.c.created_at,
                    _GAME.c.finished_at,
                    _GAME.c.deal_set,
                    _GAME.c.deal,
                    _ACTIVATIONS.c.chatroom_id,
                    _TYPES.c.key.label("type_key"),
                )
                .select_from(
                    _GAME.join(_ACTIVATIONS, _ACTIVATIONS.c.id == _GAME.c.activation_id).join(
                        _TYPES, _TYPES.c.id == _ACTIVATIONS.c.activity_type_id
                    )
                )
                .where(sa.and_(*clauses))
                .order_by(_GAME.c.created_at, _GAME.c.id)
            )
        ).all()
        if not games:
            return []
        game_ids = [g.id for g in games]
        seat_rows = (
            await self._db.execute(
                sa.select(
                    _HANDS.c.game_id,
                    _HANDS.c.seat,
                    _SESSIONS.c.subject_user_id,
                    _SESSIONS.c.subject_kind,
                )
                .select_from(_HANDS.join(_SESSIONS, _SESSIONS.c.id == _HANDS.c.session_id))
                .where(_HANDS.c.game_id.in_(game_ids))
                .order_by(_HANDS.c.game_id, _HANDS.c.seat)
            )
        ).all()
        move_rows = (
            await self._db.execute(
                sa.select(_MOVES).where(_MOVES.c.game_id.in_(game_ids)).order_by(_MOVES.c.game_id, _MOVES.c.n)
            )
        ).all()
        seated: dict[uuid.UUID, dict[int, tuple[uuid.UUID, str]]] = {}
        for row in seat_rows:
            seated.setdefault(row.game_id, {})[row.seat] = (row.subject_user_id, str(row.subject_kind))
        faces = {g.id: [str(v) for v in g.tiles] for g in games}
        moves: dict[uuid.UUID, list[ResearchExportGameMove]] = {}
        for m in move_rows:
            face = faces[m.game_id]
            added, added_structures = _placed_sets(m.added)
            removed, removed_structures = _placed_sets(m.removed)
            moves.setdefault(m.game_id, []).append(
                ResearchExportGameMove(
                    n=m.n,
                    seat=m.seat,
                    turn=m.turn,
                    kind=m.kind,
                    automatic=m.automatic,
                    placed=m.placed,
                    added=tuple(tuple(face[i] for i in s) for s in added),
                    removed=tuple(tuple(face[i] for i in s) for s in removed),
                    created_at=m.created_at,
                    penalty=m.penalty,
                    added_structures=tuple(st.value if st else None for st in added_structures),
                    removed_structures=tuple(st.value if st else None for st in removed_structures),
                )
            )
        attempt_rows = (
            await self._db.execute(
                sa.select(_ATTEMPTS)
                .where(_ATTEMPTS.c.game_id.in_(game_ids))
                .order_by(_ATTEMPTS.c.game_id, _ATTEMPTS.c.n)
            )
        ).all()
        attempts: dict[uuid.UUID, list[ResearchExportGameAttempt]] = {}
        for a in attempt_rows:
            face = faces[a.game_id]
            proposed, proposed_structures = _placed_sets(a.proposed)
            attempts.setdefault(a.game_id, []).append(
                ResearchExportGameAttempt(
                    n=a.n,
                    seat=a.seat,
                    turn=a.turn,
                    code=a.code,
                    set_index=a.set_index,
                    proposed=tuple(tuple(face[i] for i in s) for s in proposed),
                    created_at=a.created_at,
                    proposed_structures=tuple(st.value if st else None for st in proposed_structures),
                )
            )

        def seats_of(game_id: uuid.UUID) -> tuple[tuple[uuid.UUID, str] | None, ...]:
            # Indexed by seat number: a hand erased with its person leaves a gap that
            # reads as unknown, instead of shifting every later seat onto the wrong person.
            known = seated.get(game_id, {})
            numbers = [
                *known,
                *(m.seat for m in moves.get(game_id, ())),
                *(a.seat for a in attempts.get(game_id, ())),
            ]
            count = max((n for n in numbers if n >= 0), default=-1) + 1
            return tuple(known.get(n) for n in range(count))

        return [
            ResearchExportGame(
                chatroom_id=g.chatroom_id,
                activation_id=g.activation_id,
                activity_type_key=g.type_key,
                status=g.status,
                end_reason=g.end_reason,
                turns=g.turn,
                dismantles_used=g.dismantles_used,
                config=dict(g.config),
                lexicon_version=g.lexicon_version,
                created_at=g.created_at,
                finished_at=g.finished_at,
                seats=seats_of(g.id),
                moves=tuple(moves.get(g.id, ())),
                deal_set=g.deal_set,
                deal=g.deal,
                attempts=tuple(attempts.get(g.id, ())),
            )
            for g in games
        ]

    async def list_moves(self, game_id: uuid.UUID) -> list[StoredMove]:
        rows = (
            await self._db.execute(sa.select(_MOVES).where(_MOVES.c.game_id == game_id).order_by(_MOVES.c.n))
        ).all()
        return [_stored_move(r) for r in rows]


def _stored_move(r: Any) -> StoredMove:
    added, added_structures = _placed_sets(r.added)
    removed, removed_structures = _placed_sets(r.removed)
    return StoredMove(
        n=r.n,
        seat=r.seat,
        turn=r.turn,
        kind=r.kind,
        automatic=r.automatic,
        added=added,
        removed=removed,
        placed=r.placed,
        created_at=r.created_at,
        penalty=r.penalty,
        added_structures=added_structures if any(added_structures) else (),
        removed_structures=removed_structures if any(removed_structures) else (),
    )


__all__ = ["GameRepository", "MoveCounts", "Participant", "StoredGame", "StoredMove"]
