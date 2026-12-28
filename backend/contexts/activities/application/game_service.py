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
  A read that has to resolve time takes the same two locks in the same order,
  because resolving a turn also writes a submission, which takes a session lock;
  ending a round locks the sessions before the game, and a game-first reader would
  close that cycle.

Caller owns commit. A read can write (it persists expired turns), so a route that
reads a game must commit too.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import logging
import random
import secrets
import uuid
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, replace
from typing import Protocol

from sqlalchemy.ext.asyncio import AsyncSession

from contexts.activities.application.game_deals import SHARED_DEALS, DealSetProvider
from contexts.activities.application.game_lexicons import SHARED_LEXICONS, LexiconProvider
from contexts.activities.application.game_view import GameRead, GameView, build_view
from contexts.activities.application.platform_events import PlatformActivityEvents
from contexts.activities.application.session_service import ActivitySessionService
from contexts.activities.application.submission_service import SubmissionService
from contexts.activities.domain.game import (
    MAX_SEATS,
    MIN_SEATS,
    PENALISED_RULE_ERRORS,
    EndReason,
    GameConfig,
    GameState,
    Lexicon,
    Move,
    Structure,
    build_turn_payload,
    check_staging,
    draw,
    expire_turns,
    finish,
    generate_deal,
    parse_game_config,
    penalty_draw,
    play,
    start_game,
)
from contexts.activities.domain.game.deals import select_deal
from contexts.activities.domain.game.deck import Deal
from contexts.activities.domain.game.errors import (
    GameNotFound,
    GameNotParticipant,
    GameNotYourTurn,
    GameRosterInvalid,
    GameRuleError,
    LexiconUnavailable,
    LexiconUnplaced,
)
from contexts.activities.domain.models import ActivationStatus, ActivityActivation, ActivityType
from contexts.activities.infrastructure.game_staging_store import GameStagingStore, StoredStaging
from contexts.activities.infrastructure.repositories.activation_repo import ActivationRepository
from contexts.activities.infrastructure.repositories.game_repo import GameRepository, StoredGame
from contexts.activities.infrastructure.repositories.type_repo import ActivityTypeRepository
from shared_kernel import audit
from shared_kernel.auth.clients import now

logger = logging.getLogger(__name__)

#: Moves the board's log shows; older ones stay in the export.
RECENT_MOVES = 30


@dataclass(frozen=True, slots=True)
class PlayResult:
    """A committed play, or a refused one that cost the turn ([R30.51]).

    ``rejection`` is the rule the proposal broke; the view is then the state after
    the penalty draw.
    """

    view: GameView
    rejection: GameRuleError | None


class StagingStore(Protocol):
    """Where the arrangement of the player on turn is kept; best-effort ([R30.56])."""

    async def put(self, game_id: uuid.UUID, staging: StoredStaging, *, turn_seconds: int) -> bool: ...

    async def get(self, game_id: uuid.UUID) -> StoredStaging | None: ...


@dataclass(frozen=True, slots=True)
class StagingPublished:
    """A stored arrangement the room can now be told about."""

    activation_id: uuid.UUID
    version: int


class GameService:
    def __init__(
        self,
        db: AsyncSession,
        *,
        lexicons: LexiconProvider | None = None,
        deals: DealSetProvider | None = None,
        staging: StagingStore | None = None,
        roster_source: Callable[[uuid.UUID], Awaitable[frozenset[uuid.UUID] | None]] | None = None,
        agent_players: Callable[[uuid.UUID], Awaitable[Sequence[uuid.UUID]]] | None = None,
    ) -> None:
        self._db = db
        self._repo = GameRepository(db)
        self._activations = ActivationRepository(db)
        self._sessions = ActivitySessionService(db)
        self._types = ActivityTypeRepository(db)
        self._submissions = SubmissionService(db, activation_repo=self._activations)
        self._lexicons = lexicons or SHARED_LEXICONS
        self._deals = deals or SHARED_DEALS
        self._staging: StagingStore = staging or GameStagingStore()
        events = PlatformActivityEvents(db)
        self._roster_source = roster_source or events.connected_participants
        self._agent_players = agent_players or events.game_player_agents

    async def start_for_activation(
        self, *, activation: ActivityActivation, activity_type: ActivityType
    ) -> None:
        """Deal a game for a freshly created activation of a game type."""
        config = parse_game_config(activity_type.game_config)
        lexicon = await self._lexicons.get(config.lexicon)
        if config.placement and not lexicon.has_structure():
            raise LexiconUnplaced(
                f"lexicon pack {config.lexicon!r} records no structures to judge placement by"
            )
        roster = await self._roster(activation.chatroom_id, agent_seats=config.agent_seats)
        seed = secrets.randbits(63)
        # With a fixed deal the shuffle is what assigns its racks to people at random.
        random.Random(seed).shuffle(roster)  # noqa: S311 - seat order, not a security boundary
        rules = config.rules()
        if config.deal_set is not None:
            deal = await self._fixed_deal(config.deal_set, config, lexicon, seats=len(roster))
        else:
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
        sessions = [
            await self._sessions.ensure_session(activation, subject, is_agent=is_agent)
            for subject, is_agent in roster
        ]
        await self._repo.create(
            activation_id=activation.id,
            state=state,
            session_ids=[s.id for s in sessions],
            config=config.to_dict(),
            lexicon_version=lexicon.version,
            seed=seed,
            deal_set=config.deal_set,
            deal=config.deal,
        )
        deal_metadata = {"deal_set": config.deal_set, "deal": config.deal} if config.deal is not None else {}
        await audit.emit(
            self._db,
            audit.AuditEvent(
                action="activity.game_started",
                resource_type="activity_activation",
                resource_id=activation.id,
                metadata={
                    "chatroom_id": str(activation.chatroom_id),
                    "seats": str(len(roster)),
                    "agent_seats": str(sum(1 for _subject, is_agent in roster if is_agent)),
                    "tiles": str(len(deal.tiles)),
                    "lexicon_version": lexicon.version,
                    **deal_metadata,
                },
            ),
        )

    async def _fixed_deal(self, key: str, config: GameConfig, lexicon: Lexicon, *, seats: int) -> Deal:
        deal_set = await self._deals.get(key)
        return select_deal(deal_set, config=config, lexicon_version=lexicon.version, seats=seats).to_deal()

    async def finish_for_activation(self, activation_id: uuid.UUID) -> bool:
        """End a still-running game because its activation ended; ``False`` if none ran."""
        stored = await self._repo.get_by_activation(activation_id, lock=True)
        if stored is None or not stored.state.active:
            return False
        await self._persist(stored, finish(stored.state, EndReason.ENDED), ())
        return True

    async def view(self, *, chatroom_id: uuid.UUID, viewer_subject_id: uuid.UUID | None) -> GameView:
        return (await self.read(chatroom_id=chatroom_id, viewer_subject_id=viewer_subject_id)).view

    async def peek(self, *, chatroom_id: uuid.UUID) -> GameView | None:
        """The public view as stored, with no lock and no write; ``None`` if no game.

        For a reader that must not change the game, such as the agent prompt: a turn
        whose clock has run out still shows as the current turn until the next
        participant read resolves it.
        """
        activation = (await self._activations.current_for_rooms([chatroom_id])).get(chatroom_id)
        if activation is None:
            return None
        stored = await self._repo.get_by_activation(activation.id)
        if stored is None:
            return None
        recent = await self._repo.recent_moves(stored.id, limit=RECENT_MOVES)
        # Every hand, as human readers see them ([R30.52]); never the staging.
        return build_view(stored, None, recent=recent, show_hands=True)

    async def read(self, *, chatroom_id: uuid.UUID, viewer_subject_id: uuid.UUID | None) -> GameRead:
        """The game as ``viewer_subject_id`` may see it, resolving any time that has passed."""
        activation = (await self._activations.current_for_rooms([chatroom_id])).get(chatroom_id)
        if activation is None:
            raise GameNotFound(str(chatroom_id))
        stored = await self._repo.get_by_activation(activation.id)
        if stored is None:
            raise GameNotFound(str(chatroom_id))
        changed = False
        locked = False
        if stored.state.active and self._clock_has_run(stored.state, activation, now()):
            activation = await self._lock_activation(activation)
            stored = await self._repo.get_by_activation(activation.id, lock=True) or stored
            locked = True
            before = stored.state.version
            stored = await self._resolve_clock(stored, activation)
            changed = stored.state.version != before
        return GameRead(await self._full_view(stored, viewer_subject_id, with_staging=not locked), changed)

    async def play(
        self,
        *,
        chatroom_id: uuid.UUID,
        subject_id: uuid.UUID,
        base_version: int,
        table: Sequence[Sequence[int]],
        structures: Sequence[Structure | None] | None = None,
    ) -> PlayResult:
        """Commit a play, or, when it breaks a rule of the game, record it and end the turn.

        Only the rules in ``PENALISED_RULE_ERRORS`` cost the turn. The engine checks the
        request itself (version, seat, tile ids, the player's own rack) before any of
        them, so a recorded attempt never names a tile the player does not hold or
        that is not already on the table.
        """
        activation, stored = await self._lock_current(chatroom_id)
        seat = self._seat_of(stored, subject_id)
        lexicon = await self._lexicons.get(str(stored.config["lexicon"]))
        state, moves = self._advance_clock(stored.state, activation, now())
        try:
            outcome = play(
                state,
                lexicon,
                seat=seat,
                base_version=base_version,
                table=table,
                structures=structures,
                now=now(),
            )
        except PENALISED_RULE_ERRORS as refused:
            await self._repo.record_attempt(
                stored.id,
                version=state.version,
                turn=state.turn,
                seat=seat,
                proposed=table,
                code=refused.code,
                set_index=refused.set_index,
                structures=tuple(structures) if state.rules.placement and structures is not None else (),
            )
            outcome = penalty_draw(state, seat=seat, base_version=base_version, now=now())
            view = await self._commit_turn(
                stored, outcome.state, (*moves, outcome.move), subject_id, activation
            )
            return PlayResult(view, refused)
        view = await self._commit_turn(stored, outcome.state, (*moves, outcome.move), subject_id, activation)
        return PlayResult(view, None)

    async def put_staging(
        self,
        *,
        chatroom_id: uuid.UUID,
        subject_id: uuid.UUID,
        base_version: int,
        sets: Sequence[Sequence[int]],
        loose: Sequence[int],
        structures: Sequence[Structure | None] | None = None,
    ) -> StagingPublished | None:
        """Store what the player on turn is arranging; ``None`` when the store failed,
        so the room is not told to re-read an arrangement that is not there.

        Writes nothing to the database. A turn whose clock has run out is over even
        before the next read resolves it, so staging for it is refused rather than
        resolved here.
        """
        activation = (await self._activations.current_for_rooms([chatroom_id])).get(chatroom_id)
        if activation is None:
            raise GameNotFound(str(chatroom_id))
        stored = await self._repo.get_by_activation(activation.id)
        if stored is None:
            raise GameNotFound(str(chatroom_id))
        seat = self._seat_of(stored, subject_id)
        state = stored.state
        if state.active and self._clock_has_run(state, activation, now()):
            raise GameNotYourTurn
        check_staging(
            state, seat=seat, base_version=base_version, sets=sets, loose=loose, structures=structures
        )
        written = await self._staging.put(
            stored.id,
            StoredStaging(
                version=state.version,
                seat=seat,
                sets=tuple(tuple(s) for s in sets),
                loose=tuple(loose),
                structures=tuple(structures) if state.rules.placement and structures is not None else (),
            ),
            turn_seconds=state.rules.turn_seconds,
        )
        return StagingPublished(stored.activation_id, state.version) if written else None

    async def draw(self, *, chatroom_id: uuid.UUID, subject_id: uuid.UUID, base_version: int) -> GameView:
        activation, stored = await self._lock_current(chatroom_id)
        seat = self._seat_of(stored, subject_id)
        state, moves = self._advance_clock(stored.state, activation, now())
        outcome = draw(state, seat=seat, base_version=base_version, now=now())
        return await self._commit_turn(stored, outcome.state, (*moves, outcome.move), subject_id, activation)

    async def _roster(self, chatroom_id: uuid.UUID, *, agent_seats: bool) -> list[tuple[uuid.UUID, bool]]:
        """``(subject, is_agent)`` per seat before the shuffle ([R30.51], [R30.58]).

        Seated agents count toward the seat total; at least one human must play
        alongside them, and without them the long-standing two-human minimum holds.
        """
        connected = await self._roster_source(chatroom_id)
        if connected is None:
            raise GameRosterInvalid("who is connected to the room cannot be determined right now")
        agents = (
            [a for a in await self._agent_players(chatroom_id) if a not in connected] if agent_seats else []
        )
        total = len(connected) + len(agents)
        if agents and not connected:
            raise GameRosterInvalid("a game with agent players needs at least one connected participant")
        if not MIN_SEATS <= total <= MAX_SEATS:
            found = f"{len(connected)} found" + (f" and {len(agents)} agent players" if agents else "")
            raise GameRosterInvalid(
                f"a game needs {MIN_SEATS} to {MAX_SEATS} connected participants, {found}"
            )
        return [(subject, False) for subject in sorted(connected)] + [(agent, True) for agent in agents]

    async def _lock_current(self, chatroom_id: uuid.UUID) -> tuple[ActivityActivation, StoredGame]:
        # Activation before game: the order submissions and proposals take.
        activation = await self._activations.get_active_for_update(chatroom_id)
        if activation is None:
            raise GameNotFound(str(chatroom_id))
        stored = await self._repo.get_by_activation(activation.id, lock=True)
        if stored is None:
            raise GameNotFound(str(chatroom_id))
        return activation, stored

    async def _lock_activation(self, seen: ActivityActivation) -> ActivityActivation:
        """The activation under its row lock, or as it stands now if it has ended.

        ``seen`` was read without a lock, so it can be stale by the time the lock is
        free: a round that ended in between yields no row here and is re-read.
        """
        locked = await self._activations.get_active_for_update(seen.chatroom_id)
        if locked is not None:
            return locked
        current = (await self._activations.current_for_rooms([seen.chatroom_id])).get(seen.chatroom_id)
        return current or seen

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
        saved = await self._persist(stored, state, moves)
        await self._record_turns(activation, saved, moves)
        return saved

    async def _commit_turn(
        self,
        stored: StoredGame,
        state: GameState,
        moves: Sequence[Move],
        viewer: uuid.UUID,
        activation: ActivityActivation,
    ) -> GameView:
        saved = await self._persist(stored, state, moves)
        await self._record_turns(activation, saved, moves)
        return await self._full_view(saved, viewer, with_staging=False)

    async def _full_view(
        self, stored: StoredGame, viewer: uuid.UUID | None, *, with_staging: bool = True
    ) -> GameView:
        """The participant view with what the board shows besides the state ([R30.56]).

        ``with_staging`` is off under the game's row lock: a turn just committed or a
        clock just resolved has moved the version past any staging, and a Redis
        round trip there would only hold the lock for nothing.
        """
        try:
            lexicon: Lexicon | None = await self._lexicons.get(str(stored.config["lexicon"]))
        except LexiconUnavailable:
            # Formed text is a reading aid; a pack that went missing must not take
            # the board down with it.
            logger.warning("forms not shown for game %s: its lexicon is unavailable", stored.id)
            lexicon = None
        recent = await self._repo.recent_moves(stored.id, limit=RECENT_MOVES)
        counts = None if stored.state.active else await self._repo.move_counts(stored.id)
        staging = await self._staging.get(stored.id) if with_staging and stored.state.active else None
        return build_view(
            stored, viewer, lexicon=lexicon, recent=recent, counts=counts, staging=staging, show_hands=True
        )

    async def _record_turns(
        self, activation: ActivityActivation, stored: StoredGame, moves: Sequence[Move]
    ) -> None:
        """One submission per committed turn, in the session of the seat that took it.

        An automatic turn belongs to the seat whose clock ran out, not to whoever
        happened to trigger the lazy resolution.
        """
        if not moves:
            return
        activity_type = await self._types.get(activation.activity_type_id)
        if activity_type is None:
            return
        for move in moves:
            seat = stored.seats[move.seat]
            await self._submissions.record_game_turn(
                activity_type=activity_type,
                session_id=seat.session_id,
                chatroom_id=activation.chatroom_id,
                producer_user_id=seat.subject_id,
                producer_is_guest=seat.is_guest,
                producer_is_agent=seat.is_agent,
                payload=dict(build_turn_payload(move)),
            )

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


__all__ = ["RECENT_MOVES", "GameService", "PlayResult", "StagingPublished", "StagingStore"]
