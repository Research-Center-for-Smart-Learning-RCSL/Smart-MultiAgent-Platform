"""Running a Chinese Rummy game inside an activation ([R30.51] to [R30.55]).

The engine is pure; this service is the part that touches the database, the clock
and the room. Three things it owns that the engine cannot:

* Starting. A game type's activation is not complete until its game exists, so
  :meth:`start_for_activation` runs inside the activation's own transaction and a
  failure (no lexicon, too few people) leaves no activation behind.
* Lazy time. Turn deadlines and the activation deadline are applied when somebody
  next reads or writes the game, from the stored deadline and not from the request
  time, so the result does not depend on who asked or when. No sweeper exists.
* Locking. Writes take the activation row and then the game row, the order
  submissions and proposals already use, so a move cannot race the end of a round.

Caller owns commit. A read can write (it persists expired turns), so a route that
reads a game must commit too.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import random
import secrets
import uuid
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import replace

from sqlalchemy.ext.asyncio import AsyncSession

from contexts.activities.application.game_lexicons import SHARED_LEXICONS, LexiconProvider
from contexts.activities.application.game_view import GameRead, GameView, build_view
from contexts.activities.application.platform_events import PlatformActivityEvents
from contexts.activities.application.session_service import ActivitySessionService
from contexts.activities.domain.game import (
    MAX_SEATS,
    MIN_SEATS,
    EndReason,
    GameState,
    Move,
    draw,
    expire_turns,
    finish,
    generate_deal,
    parse_game_config,
    play,
    start_game,
)
from contexts.activities.domain.game.errors import (
    GameNotFound,
    GameNotParticipant,
    GameRosterInvalid,
)
from contexts.activities.domain.models import ActivationStatus, ActivityActivation, ActivityType
from contexts.activities.infrastructure.repositories.activation_repo import ActivationRepository
from contexts.activities.infrastructure.repositories.game_repo import GameRepository, StoredGame
from shared_kernel import audit
from shared_kernel.auth.clients import now


class GameService:
    def __init__(
        self,
        db: AsyncSession,
        *,
        lexicons: LexiconProvider | None = None,
        roster_source: Callable[[uuid.UUID], Awaitable[frozenset[uuid.UUID] | None]] | None = None,
    ) -> None:
        self._db = db
        self._repo = GameRepository(db)
        self._activations = ActivationRepository(db)
        self._sessions = ActivitySessionService(db)
        self._lexicons = lexicons or SHARED_LEXICONS
        self._roster_source = roster_source or PlatformActivityEvents(db).connected_participants

    async def start_for_activation(
        self, *, activation: ActivityActivation, activity_type: ActivityType
    ) -> None:
        """Deal a game for a freshly created activation of a game type."""
        config = parse_game_config(activity_type.game_config)
        lexicon = await self._lexicons.get(config.lexicon)
        roster = await self._roster(activation.chatroom_id)
        seed = secrets.randbits(63)
        random.Random(seed).shuffle(roster)  # noqa: S311 - seat order, not a security boundary
        rules = config.rules()
        deal = await asyncio.to_thread(
            generate_deal,
            lexicon,
            rules,
            seats=len(roster),
            rack_size=config.rack_size,
            pile_size=config.pile_size,
            seed=seed,
        )
        state = start_game(rules=rules, tiles=deal.tiles, hands=deal.hands, pile=deal.pile, now=now())
        sessions = [await self._sessions.ensure_session(activation, subject) for subject in roster]
        await self._repo.create(
            activation_id=activation.id,
            state=state,
            session_ids=[s.id for s in sessions],
            config=config.to_dict(),
            lexicon_version=lexicon.version,
            seed=seed,
        )
        await audit.emit(
            self._db,
            audit.AuditEvent(
                action="activity.game_started",
                resource_type="activity_activation",
                resource_id=activation.id,
                metadata={
                    "chatroom_id": str(activation.chatroom_id),
                    "seats": str(len(roster)),
                    "tiles": str(len(deal.tiles)),
                    "lexicon_version": lexicon.version,
                },
            ),
        )

    async def finish_for_activation(self, activation_id: uuid.UUID) -> bool:
        """End a still-running game because its activation ended; ``False`` if none ran."""
        stored = await self._repo.get_by_activation(activation_id, lock=True)
        if stored is None or not stored.state.active:
            return False
        await self._persist(stored, finish(stored.state, EndReason.ENDED), ())
        return True

    async def view(self, *, chatroom_id: uuid.UUID, viewer_subject_id: uuid.UUID | None) -> GameView:
        return (await self.read(chatroom_id=chatroom_id, viewer_subject_id=viewer_subject_id)).view

    async def read(self, *, chatroom_id: uuid.UUID, viewer_subject_id: uuid.UUID | None) -> GameRead:
        """The game as ``viewer_subject_id`` may see it, resolving any time that has passed."""
        activation = (await self._activations.current_for_rooms([chatroom_id])).get(chatroom_id)
        if activation is None:
            raise GameNotFound(str(chatroom_id))
        stored = await self._repo.get_by_activation(activation.id)
        if stored is None:
            raise GameNotFound(str(chatroom_id))
        changed = False
        if stored.state.active and self._clock_has_run(stored.state, activation, now()):
            stored = await self._repo.get_by_activation(activation.id, lock=True) or stored
            before = stored.state.version
            stored = await self._resolve_clock(stored, activation)
            changed = stored.state.version != before
        return GameRead(build_view(stored, viewer_subject_id), changed)

    async def play(
        self,
        *,
        chatroom_id: uuid.UUID,
        subject_id: uuid.UUID,
        base_version: int,
        table: Sequence[Sequence[int]],
    ) -> GameView:
        activation, stored = await self._lock_current(chatroom_id)
        seat = self._seat_of(stored, subject_id)
        lexicon = await self._lexicons.get(str(stored.config["lexicon"]))
        state, moves = self._advance_clock(stored.state, activation, now())
        outcome = play(state, lexicon, seat=seat, base_version=base_version, table=table, now=now())
        return await self._commit_turn(stored, outcome.state, (*moves, outcome.move), subject_id)

    async def draw(self, *, chatroom_id: uuid.UUID, subject_id: uuid.UUID, base_version: int) -> GameView:
        activation, stored = await self._lock_current(chatroom_id)
        seat = self._seat_of(stored, subject_id)
        state, moves = self._advance_clock(stored.state, activation, now())
        outcome = draw(state, seat=seat, base_version=base_version, now=now())
        return await self._commit_turn(stored, outcome.state, (*moves, outcome.move), subject_id)

    async def _roster(self, chatroom_id: uuid.UUID) -> list[uuid.UUID]:
        connected = await self._roster_source(chatroom_id)
        if connected is None:
            raise GameRosterInvalid("who is connected to the room cannot be determined right now")
        if not MIN_SEATS <= len(connected) <= MAX_SEATS:
            raise GameRosterInvalid(
                f"a game needs {MIN_SEATS} to {MAX_SEATS} connected participants, {len(connected)} found"
            )
        return sorted(connected)

    async def _lock_current(self, chatroom_id: uuid.UUID) -> tuple[ActivityActivation, StoredGame]:
        # Activation before game: the order submissions and proposals take.
        activation = await self._activations.get_active_for_update(chatroom_id)
        if activation is None:
            raise GameNotFound(str(chatroom_id))
        stored = await self._repo.get_by_activation(activation.id, lock=True)
        if stored is None:
            raise GameNotFound(str(chatroom_id))
        return activation, stored

    @staticmethod
    def _seat_of(stored: StoredGame, subject_id: uuid.UUID) -> int:
        for seat, participant in enumerate(stored.seats):
            if participant.subject_id == subject_id:
                return seat
        raise GameNotParticipant(str(stored.activation_id))

    @staticmethod
    def _deadline_passed(activation: ActivityActivation, at: dt.datetime) -> bool:
        return activation.deadline_at is not None and at >= activation.deadline_at

    def _clock_has_run(self, state: GameState, activation: ActivityActivation, at: dt.datetime) -> bool:
        # An activation that is no longer active has nothing left to wait for: the
        # game under it is finished on this read whatever the clock says.
        return (
            activation.status is not ActivationStatus.ACTIVE
            or at >= state.turn_deadline
            or self._deadline_passed(activation, at)
        )

    def _advance_clock(
        self, state: GameState, activation: ActivityActivation, at: dt.datetime
    ) -> tuple[GameState, tuple[Move, ...]]:
        """Resolve expired turns up to the activation deadline, then the deadline itself."""
        if not state.active:
            return state, ()
        if activation.status is not ActivationStatus.ACTIVE:
            # The type was deleted out from under a running round, so the end hook
            # that finishes the game never ran.
            return finish(state, EndReason.ENDED), ()
        cut = at
        if activation.deadline_at is not None and at >= activation.deadline_at:
            cut = activation.deadline_at
        state, moves = expire_turns(state, now=cut)
        if state.active and self._deadline_passed(activation, at):
            state = finish(state, EndReason.TIME_UP)
        return state, moves

    async def _resolve_clock(self, stored: StoredGame, activation: ActivityActivation) -> StoredGame:
        state, moves = self._advance_clock(stored.state, activation, now())
        if state is stored.state:
            return stored
        return await self._persist(stored, state, moves)

    async def _commit_turn(
        self, stored: StoredGame, state: GameState, moves: Sequence[Move], viewer: uuid.UUID
    ) -> GameView:
        return build_view(await self._persist(stored, state, moves), viewer)

    async def _persist(self, stored: StoredGame, state: GameState, moves: Sequence[Move]) -> StoredGame:
        await self._repo.save(stored, state)
        await self._repo.append_moves(stored.id, stored.state.version + 1, moves)
        if stored.state.active and not state.active:
            await audit.emit(
                self._db,
                audit.AuditEvent(
                    action="activity.game_finished",
                    resource_type="activity_activation",
                    resource_id=stored.activation_id,
                    metadata={
                        "end_reason": state.end_reason.value if state.end_reason else "",
                        "turns": str(state.turn),
                        "dismantles_used": str(state.dismantles_used),
                    },
                ),
            )
        return replace(stored, state=state)


__all__ = ["GameService"]
