"""The game service over in-memory fakes ([R30.51] to [R30.55]).

AC-3, AC-6 and the start/end halves of AC-4 of
docs/tasks/2026-12-14-chinese-rummy-activity. The repository, the activations and
the roster are faked; the engine, the deal and the lexicon are the real ones, so a
game here is played by the same rules as in production.
"""

from __future__ import annotations

import datetime as dt
import uuid
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from contexts.activities.application import game_service as gs
from contexts.activities.application.game_service import GameService
from contexts.activities.domain.game import (
    Deal,
    EndReason,
    GameStatus,
    LexiconEntry,
    MoveKind,
    PackLexicon,
    Structure,
    TileUnit,
    generate_deal,
    parse_game_config,
    playable_entries,
)
from contexts.activities.domain.game.deals import DealRules, DealSet, DealSpec
from contexts.activities.domain.game.errors import (
    DealMismatch,
    DealUnavailable,
    GameFinished,
    GameNotFound,
    GameNotParticipant,
    GameNotYourTurn,
    GameRosterInvalid,
    GameVersionConflict,
    LexiconUnavailable,
    LexiconUnplaced,
    MisplacedSet,
    SetTooSmall,
    TileNotInRack,
)
from contexts.activities.domain.models import (
    ActivationStatus,
    ActivityActivation,
    ActivityType,
    ValidatorKind,
)
from contexts.activities.infrastructure.game_staging_store import StoredStaging
from contexts.activities.infrastructure.lexicon_pack import load_lexicon_pack
from contexts.activities.infrastructure.repositories.game_repo import (
    MoveCounts,
    Participant,
    StoredGame,
    StoredMove,
)

_T0 = dt.datetime(2026, 12, 14, 9, 0, tzinfo=dt.UTC)
_FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "rummy"
_AUDIT = "contexts.activities.application.game_service.audit.emit"
_CHATROOM = uuid.UUID(int=1)
_CONFIG = {
    "unit": "component",
    "min_set_size": 2,
    "turn_seconds": 60,
    "rack_size": 5,
    "pile_size": 3,
    "lexicon": "fixture",
}


class _Lexicons:
    def __init__(self, lexicon: PackLexicon | Exception) -> None:
        self._lexicon = lexicon

    async def get(self, key: str) -> PackLexicon:
        if isinstance(self._lexicon, Exception):
            raise self._lexicon
        return self._lexicon


class _Sessions:
    def __init__(self) -> None:
        self.subject_of: dict[uuid.UUID, uuid.UUID] = {}
        self.agents: set[uuid.UUID] = set()

    async def ensure_session(
        self, activation: Any, subject_user_id: uuid.UUID, *, is_agent: bool = False
    ) -> Any:
        session_id = uuid.uuid4()
        self.subject_of[session_id] = subject_user_id
        if is_agent:
            self.agents.add(subject_user_id)
        return SimpleNamespace(id=session_id)


class _Activations:
    def __init__(self, activation: ActivityActivation) -> None:
        self.activation = activation
        self.calls: list[str] = []

    async def current_for_rooms(self, ids: Any) -> dict[uuid.UUID, ActivityActivation]:
        return {_CHATROOM: self.activation}

    async def get_active_for_update(self, chatroom_id: uuid.UUID) -> ActivityActivation | None:
        self.calls.append("activation")
        return self.activation if self.activation.status is ActivationStatus.ACTIVE else None


class _Types:
    def __init__(self) -> None:
        self.activity_type: ActivityType | None = None

    async def get(self, type_id: uuid.UUID) -> ActivityType | None:
        return self.activity_type


class _Submissions:
    def __init__(self) -> None:
        self.recorded: list[dict[str, Any]] = []

    async def record_game_turn(self, **kwargs: Any) -> uuid.UUID:
        self.recorded.append(kwargs)
        return uuid.uuid4()


class _Repo:
    def __init__(self, sessions: _Sessions, activations: _Activations) -> None:
        self.game: StoredGame | None = None
        self.moves: list[tuple[int, Any]] = []
        self.attempts: list[dict[str, Any]] = []
        self._sessions = sessions
        self._activations = activations

    async def create(  # type: ignore[no-untyped-def]
        self, *, activation_id, state, session_ids, config, lexicon_version, seed, deal_set=None, deal=None
    ) -> uuid.UUID:
        seats = tuple(
            Participant(
                s,
                self._sessions.subject_of[s],
                False,
                is_agent=self._sessions.subject_of[s] in self._sessions.agents,
            )
            for s in session_ids
        )
        self.game = StoredGame(
            id=uuid.uuid4(),
            activation_id=activation_id,
            state=state,
            seats=seats,
            config=config,
            lexicon_version=lexicon_version,
            seed=seed,
            created_at=_T0,
            finished_at=None,
            deal_set=deal_set,
            deal=deal,
        )
        return self.game.id

    async def get_by_activation(self, activation_id: uuid.UUID, *, lock: bool = False) -> StoredGame | None:
        if lock:
            self._activations.calls.append("game")
        return self.game

    async def save(self, stored: StoredGame, state: Any) -> None:
        assert self.game is not None
        if self.game.state.version != stored.state.version:
            raise GameVersionConflict
        self.game = replace(stored, state=state)

    async def append_moves(self, game_id: uuid.UUID, first_n: int, moves: Any) -> None:
        self.moves.extend((first_n + i, m) for i, m in enumerate(moves))

    async def record_attempt(self, game_id: uuid.UUID, **fields: Any) -> None:
        self.attempts.append({"n": len(self.attempts) + 1, **fields})

    async def recent_moves(self, game_id: uuid.UUID, *, limit: int) -> list[StoredMove]:
        return [
            StoredMove(
                n=n,
                seat=m.seat,
                turn=m.turn,
                kind=m.kind.value,
                automatic=m.automatic,
                added=m.added,
                removed=m.removed,
                placed=m.placed,
                created_at=_T0,
                penalty=m.penalty,
                added_structures=m.added_structures,
                removed_structures=m.removed_structures,
            )
            for n, m in self.moves[-limit:]
        ]

    async def move_counts(self, game_id: uuid.UUID) -> MoveCounts:
        kinds = [m for _, m in self.moves]
        return MoveCounts(
            plays=sum(m.kind.value == "play" for m in kinds),
            draws=sum(m.kind.value == "draw" and not m.penalty for m in kinds),
            passes=sum(m.kind.value == "pass" and not m.penalty for m in kinds),
            automatic=sum(m.automatic for m in kinds),
            penalties=sum(m.penalty for m in kinds),
            refused=len(self.attempts),
        )


class _Staging:
    def __init__(self) -> None:
        self.stored: dict[uuid.UUID, StoredStaging] = {}

    async def put(self, game_id: uuid.UUID, staging: StoredStaging, *, turn_seconds: int) -> bool:
        self.stored[game_id] = staging
        return True

    async def get(self, game_id: uuid.UUID) -> StoredStaging | None:
        return self.stored.get(game_id)


def _game_type(**over: Any) -> ActivityType:
    base: dict[str, Any] = {
        "id": uuid.uuid4(),
        "project_id": uuid.uuid4(),
        "key": "chinese-rummy",
        "name": "Chinese Rummy",
        "payload_schema": {},
        "validator_kind": ValidatorKind.WEBHOOK,
        "validator_config": {},
        "retention_days": None,
        "version": 1,
        "created_at": _T0,
        "game_config": parse_game_config({**_CONFIG, **over}).to_dict(),
    }
    return ActivityType(**base)


def _activation(**over: Any) -> ActivityActivation:
    base: dict[str, Any] = {
        "id": uuid.uuid4(),
        "chatroom_id": _CHATROOM,
        "activity_type_id": uuid.uuid4(),
        "started_by_user_id": uuid.uuid4(),
        "status": ActivationStatus.ACTIVE,
        "created_at": _T0,
    }
    base.update(over)
    return ActivityActivation(**base)


class _World:
    def __init__(
        self,
        roster: Any,
        lexicon: PackLexicon | Exception,
        activation: ActivityActivation,
        agents: tuple[uuid.UUID, ...] = (),
    ) -> None:
        self.roster = roster
        self.agents = agents
        self.activation = activation
        self.sessions = _Sessions()
        self.types = _Types()
        self.types.activity_type = _game_type()
        self.submissions = _Submissions()
        self.activations = _Activations(activation)
        self.repo = _Repo(self.sessions, self.activations)
        self.lexicon = lexicon

        async def roster_source(chatroom_id: uuid.UUID) -> Any:
            return self.roster

        async def agent_players(chatroom_id: uuid.UUID) -> Any:
            return list(self.agents)

        self.staging = _Staging()
        self.service = GameService(
            AsyncMock(),
            lexicons=_Lexicons(lexicon),
            staging=self.staging,
            roster_source=roster_source,
            agent_players=agent_players,
        )
        self.service._repo = self.repo  # type: ignore[assignment]
        self.service._activations = self.activations  # type: ignore[assignment]
        self.service._sessions = self.sessions  # type: ignore[assignment]
        self.service._types = self.types  # type: ignore[assignment]
        self.service._submissions = self.submissions  # type: ignore[assignment]


@pytest.fixture(scope="module")
def lexicon() -> PackLexicon:
    return load_lexicon_pack(_FIXTURES, "fixture")


def _people(n: int) -> frozenset[uuid.UUID]:
    return frozenset(uuid.UUID(int=100 + i) for i in range(n))


# The deal guarantees that some rack can build a set on the first turn, not that the
# first mover's can, so a test that plays the first turn needs a seed that deals the
# first seat a playable rack. This one does with three seats of five and a pile of three.
_SEED = 6


async def _started(lexicon: PackLexicon, n: int = 3, *, seed: int = _SEED, **act: Any) -> _World:
    world = _World(_people(n), lexicon, _activation(**act))
    with (
        patch(_AUDIT, new=AsyncMock()),
        patch.object(gs, "now", return_value=_T0),
        patch.object(gs.secrets, "randbits", return_value=seed),
    ):
        await world.service.start_for_activation(activation=world.activation, activity_type=_game_type())
    return world


def _mover(world: _World) -> uuid.UUID:
    assert world.repo.game is not None
    return world.repo.game.seats[world.repo.game.state.seat].subject_id


def _a_legal_table(world: _World) -> list[list[int]]:
    """The table plus one set the player to move can build from their own rack."""
    game = world.repo.game
    assert game is not None
    state = game.state
    rules = state.rules
    lex = world.lexicon
    assert isinstance(lex, PackLexicon)
    rack = list(state.hands[state.seat])
    options = playable_entries(lex, rules, [state.tiles[t] for t in rack])
    assert options, "the generator guarantees the first turn is playable"
    entry = options[0]
    free = list(rack)
    ids: list[int] = []
    for part in entry.parts:
        tile = next(t for t in free if lex.canonical(state.tiles[t]) == lex.canonical(part))
        free.remove(tile)
        ids.append(tile)
    return [*[list(s) for s in state.table], ids]


class TestStart:
    async def test_deals_one_rack_per_connected_participant(self, lexicon: PackLexicon) -> None:
        world = await _started(lexicon, 3)
        game = world.repo.game
        assert game is not None
        assert [len(h) for h in game.state.hands] == [5, 5, 5]
        assert len(game.state.pile) == 3
        assert {p.subject_id for p in game.seats} == _people(3)
        assert game.lexicon_version == "fixture-1"
        assert game.config["turn_seconds"] == 60
        assert game.state.turn_deadline == _T0 + dt.timedelta(seconds=60)

    async def test_records_the_start_with_counts_only(self, lexicon: PackLexicon) -> None:
        world = _World(_people(3), lexicon, _activation())
        audit = AsyncMock()
        with patch(_AUDIT, new=audit), patch.object(gs, "now", return_value=_T0):
            await world.service.start_for_activation(activation=world.activation, activity_type=_game_type())
        event = audit.await_args.args[1]
        assert event.action == "activity.game_started"
        assert event.metadata["seats"] == "3"
        assert event.metadata["tiles"] == "18"
        assert not any(isinstance(v, list) for v in event.metadata.values())

    @pytest.mark.parametrize("roster", [None, frozenset(), _people(1), _people(11)])
    async def test_refuses_a_roster_that_cannot_play(self, lexicon: PackLexicon, roster: Any) -> None:
        world = _World(roster, lexicon, _activation())
        with patch(_AUDIT, new=AsyncMock()), pytest.raises(GameRosterInvalid):
            await world.service.start_for_activation(activation=world.activation, activity_type=_game_type())
        assert world.repo.game is None

    async def test_an_allowed_agent_takes_a_seat_beside_the_people(self, lexicon: PackLexicon) -> None:
        agent = uuid.UUID(int=900)
        world = _World(_people(2), lexicon, _activation(), agents=(agent,))
        with patch(_AUDIT, new=AsyncMock()), patch.object(gs, "now", return_value=_T0):
            await world.service.start_for_activation(
                activation=world.activation, activity_type=_game_type(agent_seats=True)
            )
        game = world.repo.game
        assert game is not None
        assert {p.subject_id for p in game.seats} == {*_people(2), agent}
        assert [p.subject_id for p in game.seats if p.is_agent] == [agent]
        assert world.sessions.agents == {agent}

    async def test_a_type_without_agent_seats_seats_no_agent(self, lexicon: PackLexicon) -> None:
        world = _World(_people(3), lexicon, _activation(), agents=(uuid.UUID(int=900),))
        with patch(_AUDIT, new=AsyncMock()), patch.object(gs, "now", return_value=_T0):
            await world.service.start_for_activation(activation=world.activation, activity_type=_game_type())
        game = world.repo.game
        assert game is not None
        assert {p.subject_id for p in game.seats} == _people(3)
        assert not any(p.is_agent for p in game.seats)

    async def test_one_person_may_play_with_agents(self, lexicon: PackLexicon) -> None:
        agents = (uuid.UUID(int=900), uuid.UUID(int=901))
        world = _World(_people(1), lexicon, _activation(), agents=agents)
        with patch(_AUDIT, new=AsyncMock()), patch.object(gs, "now", return_value=_T0):
            await world.service.start_for_activation(
                activation=world.activation, activity_type=_game_type(agent_seats=True)
            )
        assert world.repo.game is not None
        assert len(world.repo.game.seats) == 3

    async def test_agents_alone_cannot_play(self, lexicon: PackLexicon) -> None:
        agents = (uuid.UUID(int=900), uuid.UUID(int=901), uuid.UUID(int=902))
        world = _World(frozenset(), lexicon, _activation(), agents=agents)
        with patch(_AUDIT, new=AsyncMock()), pytest.raises(GameRosterInvalid):
            await world.service.start_for_activation(
                activation=world.activation, activity_type=_game_type(agent_seats=True)
            )
        assert world.repo.game is None

    async def test_an_agent_seat_turn_is_recorded_as_the_agents(self, lexicon: PackLexicon) -> None:
        agent = uuid.UUID(int=900)
        world = _World(_people(2), lexicon, _activation(), agents=(agent,))
        with patch(_AUDIT, new=AsyncMock()), patch.object(gs, "now", return_value=_T0):
            await world.service.start_for_activation(
                activation=world.activation, activity_type=_game_type(agent_seats=True)
            )
        game = world.repo.game
        assert game is not None
        while _mover(world) != agent:
            mover = _mover(world)
            with patch.object(gs, "now", return_value=_T0):
                await world.service.draw(
                    chatroom_id=_CHATROOM, subject_id=mover, base_version=world.repo.game.state.version
                )
        with patch.object(gs, "now", return_value=_T0):
            await world.service.draw(
                chatroom_id=_CHATROOM, subject_id=agent, base_version=world.repo.game.state.version
            )
        last = world.submissions.recorded[-1]
        assert (last["producer_user_id"], last["producer_is_agent"]) == (agent, True)

    async def test_a_missing_lexicon_fails_the_start_and_creates_nothing(self) -> None:
        world = _World(_people(3), LexiconUnavailable("no lexicon directory"), _activation())
        with patch(_AUDIT, new=AsyncMock()), pytest.raises(LexiconUnavailable):
            await world.service.start_for_activation(activation=world.activation, activity_type=_game_type())
        assert world.repo.game is None

    async def test_placement_on_a_lexicon_without_structures_fails_the_start(
        self, lexicon: PackLexicon
    ) -> None:
        world = _World(_people(3), lexicon, _activation())
        with patch(_AUDIT, new=AsyncMock()), pytest.raises(LexiconUnplaced):
            await world.service.start_for_activation(
                activation=world.activation, activity_type=_game_type(placement=True)
            )
        assert world.repo.game is None

    async def test_seat_order_is_not_the_id_order(self, lexicon: PackLexicon) -> None:
        orders = set()
        for seed in range(1, 13):
            world = await _started(lexicon, 4, seed=seed)
            assert world.repo.game is not None
            orders.add(tuple(p.subject_id for p in world.repo.game.seats))
        assert len(orders) > 1


class TestView:
    async def test_a_player_sees_their_own_rack_as_my_rack(self, lexicon: PackLexicon) -> None:
        world = await _started(lexicon, 3)
        game = world.repo.game
        assert game is not None
        with patch.object(gs, "now", return_value=_T0):
            view = await world.service.view(chatroom_id=_CHATROOM, viewer_subject_id=game.seats[1].subject_id)
        assert view.my_seat == 1
        assert [t.id for t in view.my_rack or ()] == list(game.state.hands[1])
        assert [s.rack_count for s in view.seats] == [5, 5, 5]
        assert view.pile_count == 3

    async def test_a_non_player_sees_no_rack(self, lexicon: PackLexicon) -> None:
        world = await _started(lexicon, 3)
        with patch.object(gs, "now", return_value=_T0):
            view = await world.service.view(chatroom_id=_CHATROOM, viewer_subject_id=uuid.uuid4())
        assert view.my_seat is None
        assert view.my_rack is None

    @pytest.mark.parametrize("viewer", ["player", "non-player"])
    async def test_every_hand_is_open_to_the_room_and_the_pile_to_no_one(
        self, lexicon: PackLexicon, viewer: str
    ) -> None:
        world = await _started(lexicon, 3)
        game = world.repo.game
        assert game is not None
        reader = game.seats[0].subject_id if viewer == "player" else uuid.uuid4()
        with patch.object(gs, "now", return_value=_T0):
            view = await world.service.view(chatroom_id=_CHATROOM, viewer_subject_id=reader)
        assert [[t.id for t in s.tiles or ()] for s in view.seats] == [list(h) for h in game.state.hands]
        assert all(s.tiles is not None and len(s.tiles) == s.rack_count for s in view.seats)
        shown = (
            {t.id for s in view.table for t in s}
            | {t.id for t in view.my_rack or ()}
            | {t.id for s in view.seats for t in s.tiles or ()}
        )
        assert not shown & set(game.state.pile)

    async def test_an_agent_is_shown_every_hand_and_never_the_pile_or_staging(
        self, lexicon: PackLexicon
    ) -> None:
        """[R30.52] as amended in phase 4: agents read hands as people do."""
        world = await _started(lexicon, 3)
        game = world.repo.game
        assert game is not None
        with patch.object(gs, "now", return_value=_T0):
            peeked = await world.service.peek(chatroom_id=_CHATROOM)
        assert peeked is not None
        assert [tuple(t.id for t in s.tiles or ()) for s in peeked.seats] == [
            tuple(hand) for hand in game.state.hands
        ]
        assert peeked.my_rack is None
        assert peeked.staging is None
        shown = {t.id for s in peeked.seats for t in s.tiles or ()} | {t.id for s in peeked.table for t in s}
        assert not shown & set(game.state.pile)

    async def test_an_agent_is_told_how_long_the_table_has_gone_without_a_play(
        self, lexicon: PackLexicon
    ) -> None:
        """The teacher agent steps in on a stall; it can only see one in its state block."""
        from contexts.activities.interfaces.facade import ActivitiesFacade

        world = await _started(lexicon, 3)
        facade = ActivitiesFacade(MagicMock())
        facade._games_service = world.service
        two_clocks_later = _T0 + dt.timedelta(seconds=125)
        with patch(_AUDIT, new=AsyncMock()), patch.object(gs, "now", return_value=two_clocks_later):
            await world.service.view(chatroom_id=_CHATROOM, viewer_subject_id=None)
            mover = _mover(world)
            stalled = await facade._room_game_state(_CHATROOM)
            assert stalled is not None
            assert (stalled.turns_without_play, stalled.clock_outs_in_a_row) == (2, 2)

            game = world.repo.game
            assert game is not None
            await world.service.draw(chatroom_id=_CHATROOM, subject_id=mover, base_version=game.state.version)
            drawn = await facade._room_game_state(_CHATROOM)
            assert drawn is not None
            assert (drawn.turns_without_play, drawn.clock_outs_in_a_row) == (3, 0)

    async def test_a_room_without_a_game_is_not_found(self, lexicon: PackLexicon) -> None:
        world = _World(_people(3), lexicon, _activation())
        with pytest.raises(GameNotFound):
            await world.service.view(chatroom_id=_CHATROOM, viewer_subject_id=None)


class TestPlay:
    async def test_a_legal_play_updates_the_game_and_logs_the_move(self, lexicon: PackLexicon) -> None:
        world = await _started(lexicon, 3)
        mover = _mover(world)
        table = _a_legal_table(world)
        with patch(_AUDIT, new=AsyncMock()), patch.object(gs, "now", return_value=_T0):
            result = await world.service.play(
                chatroom_id=_CHATROOM, subject_id=mover, base_version=0, table=table
            )
        assert result.rejection is None
        view = result.view
        assert (view.version, view.turn, view.seat) == (1, 2, 1)
        assert len(view.table) == 1
        assert world.repo.moves[0][0] == 1
        assert world.repo.moves[0][1].kind is MoveKind.PLAY

    async def test_only_the_player_to_move_may_act(self, lexicon: PackLexicon) -> None:
        world = await _started(lexicon, 3)
        other = next(p.subject_id for p in world.repo.game.seats if p.subject_id != _mover(world))  # type: ignore[union-attr]
        with patch(_AUDIT, new=AsyncMock()), patch.object(gs, "now", return_value=_T0):
            with pytest.raises(GameNotYourTurn):
                await world.service.draw(chatroom_id=_CHATROOM, subject_id=other, base_version=0)
            assert world.repo.game.state.version == 0  # type: ignore[union-attr]

    async def test_a_stranger_holds_no_seat(self, lexicon: PackLexicon) -> None:
        world = await _started(lexicon, 3)
        with (
            patch(_AUDIT, new=AsyncMock()),
            patch.object(gs, "now", return_value=_T0),
            pytest.raises(GameNotParticipant),
        ):
            await world.service.draw(chatroom_id=_CHATROOM, subject_id=uuid.uuid4(), base_version=0)

    async def test_a_stale_version_is_a_conflict_and_changes_nothing(self, lexicon: PackLexicon) -> None:
        world = await _started(lexicon, 3)
        before = world.repo.game
        with (
            patch(_AUDIT, new=AsyncMock()),
            patch.object(gs, "now", return_value=_T0),
            pytest.raises(GameVersionConflict),
        ):
            await world.service.draw(chatroom_id=_CHATROOM, subject_id=_mover(world), base_version=9)
        assert world.repo.game is before
        assert world.repo.moves == []

    async def test_a_draw_moves_a_tile_into_the_rack(self, lexicon: PackLexicon) -> None:
        world = await _started(lexicon, 3)
        mover = _mover(world)
        with patch(_AUDIT, new=AsyncMock()), patch.object(gs, "now", return_value=_T0):
            view = await world.service.draw(chatroom_id=_CHATROOM, subject_id=mover, base_version=0)
        assert view.pile_count == 2
        assert world.repo.moves[0][1].kind is MoveKind.DRAW

    async def test_the_activation_is_locked_before_the_game(self, lexicon: PackLexicon) -> None:
        world = await _started(lexicon, 3)
        with patch(_AUDIT, new=AsyncMock()), patch.object(gs, "now", return_value=_T0):
            await world.service.draw(chatroom_id=_CHATROOM, subject_id=_mover(world), base_version=0)
        assert world.activations.calls == ["activation", "game"]

    async def test_no_game_in_the_room_is_not_found(self, lexicon: PackLexicon) -> None:
        world = _World(_people(3), lexicon, _activation())
        with pytest.raises(GameNotFound):
            await world.service.draw(chatroom_id=_CHATROOM, subject_id=uuid.uuid4(), base_version=0)


class TestClock:
    async def test_an_expired_turn_is_resolved_by_the_next_read_and_persisted(
        self, lexicon: PackLexicon
    ) -> None:
        world = await _started(lexicon, 3)
        later = _T0 + dt.timedelta(seconds=65)
        with patch(_AUDIT, new=AsyncMock()), patch.object(gs, "now", return_value=later):
            view = await world.service.view(chatroom_id=_CHATROOM, viewer_subject_id=None)
        assert (view.version, view.seat) == (1, 1)
        assert view.turn_deadline == _T0 + dt.timedelta(seconds=120)
        assert [(m.kind, m.automatic) for _, m in world.repo.moves] == [(MoveKind.DRAW, True)]
        assert world.repo.game.state.version == 1  # type: ignore[union-attr]

    async def test_a_read_before_the_deadline_writes_nothing(self, lexicon: PackLexicon) -> None:
        world = await _started(lexicon, 3)
        with patch.object(gs, "now", return_value=_T0 + dt.timedelta(seconds=30)):
            await world.service.view(chatroom_id=_CHATROOM, viewer_subject_id=None)
        assert world.repo.moves == []
        assert world.repo.game.state.version == 0  # type: ignore[union-attr]

    async def test_the_activation_deadline_ends_the_game(self, lexicon: PackLexicon) -> None:
        deadline = _T0 + dt.timedelta(seconds=90)
        world = await _started(lexicon, 3, deadline_at=deadline)
        with (
            patch(_AUDIT, new=AsyncMock()),
            patch.object(gs, "now", return_value=deadline + dt.timedelta(seconds=5)),
        ):
            view = await world.service.view(chatroom_id=_CHATROOM, viewer_subject_id=None)
        assert view.status is GameStatus.FINISHED
        assert view.end_reason is EndReason.TIME_UP
        # Only the turn that expired before the deadline was resolved.
        assert [m.kind for _, m in world.repo.moves] == [MoveKind.DRAW]

    async def test_nothing_is_accepted_after_the_deadline(self, lexicon: PackLexicon) -> None:
        deadline = _T0 + dt.timedelta(seconds=90)
        world = await _started(lexicon, 3, deadline_at=deadline)
        with (
            patch(_AUDIT, new=AsyncMock()),
            patch.object(gs, "now", return_value=deadline + dt.timedelta(seconds=5)),
            pytest.raises(GameFinished),
        ):
            await world.service.draw(chatroom_id=_CHATROOM, subject_id=_mover(world), base_version=0)

    async def test_an_ended_activation_ends_its_game_even_if_the_end_hook_never_ran(
        self, lexicon: PackLexicon
    ) -> None:
        world = await _started(lexicon, 3)
        world.activations.activation = replace(world.activation, status=ActivationStatus.ENDED)
        with (
            patch(_AUDIT, new=AsyncMock()),
            patch.object(gs, "now", return_value=_T0 + dt.timedelta(seconds=65)),
        ):
            view = await world.service.view(chatroom_id=_CHATROOM, viewer_subject_id=None)
        assert view.end_reason is EndReason.ENDED

    async def test_an_ended_activation_is_noticed_by_a_read_before_any_clock_has_run(
        self, lexicon: PackLexicon
    ) -> None:
        world = await _started(lexicon, 3)
        world.activations.activation = replace(world.activation, status=ActivationStatus.ENDED)
        with (
            patch(_AUDIT, new=AsyncMock()),
            patch.object(gs, "now", return_value=_T0 + dt.timedelta(seconds=1)),
        ):
            view = await world.service.view(chatroom_id=_CHATROOM, viewer_subject_id=None)
        assert (view.status, view.end_reason) == (GameStatus.FINISHED, EndReason.ENDED)
        assert world.repo.moves == []


class TestEnd:
    async def test_ending_the_activation_finishes_the_game(self, lexicon: PackLexicon) -> None:
        world = await _started(lexicon, 3)
        audit = AsyncMock()
        with patch(_AUDIT, new=audit):
            assert await world.service.finish_for_activation(world.activation.id) is True
        game = world.repo.game
        assert game is not None
        assert (game.state.status, game.state.end_reason) == (GameStatus.FINISHED, EndReason.ENDED)
        assert audit.await_args.args[1].action == "activity.game_finished"

    async def test_finishing_twice_does_nothing_the_second_time(self, lexicon: PackLexicon) -> None:
        world = await _started(lexicon, 3)
        with patch(_AUDIT, new=AsyncMock()):
            await world.service.finish_for_activation(world.activation.id)
            assert await world.service.finish_for_activation(world.activation.id) is False

    async def test_no_game_means_nothing_to_finish(self, lexicon: PackLexicon) -> None:
        world = _World(_people(3), lexicon, _activation())
        assert await world.service.finish_for_activation(world.activation.id) is False


class TestSharedLexicons:
    async def test_the_default_provider_is_the_process_wide_one(self) -> None:
        from contexts.activities.application.game_lexicons import SHARED_LEXICONS

        assert GameService(AsyncMock())._lexicons is SHARED_LEXICONS

    async def test_it_loads_from_the_configured_directory_and_keeps_the_pack_between_requests(
        self,
    ) -> None:
        from contexts.activities.application.game_lexicons import (
            SHARED_LEXICONS,
            configure_lexicon_directory,
        )

        configure_lexicon_directory(_FIXTURES)
        try:
            first = await GameService(AsyncMock())._lexicons.get("fixture")
            second = await GameService(AsyncMock())._lexicons.get("fixture")
            assert first is second
            assert first.version == "fixture-1"
        finally:
            configure_lexicon_directory(None)
        with pytest.raises(LexiconUnavailable):
            await SHARED_LEXICONS.get("fixture")

    async def test_the_startup_step_configures_it_from_settings(self) -> None:
        from app.bootstrap.startup import configure_game_lexicons_step
        from app.config.settings import GamesSection, get_settings
        from contexts.activities.application.game_lexicons import (
            SHARED_LEXICONS,
            configure_lexicon_directory,
        )

        base = get_settings()
        try:
            await configure_game_lexicons_step(
                base.model_copy(update={"games": GamesSection(lexicon_dir=str(_FIXTURES))})
            )
            assert (await SHARED_LEXICONS.get("fixture")).version == "fixture-1"
            await configure_game_lexicons_step(
                base.model_copy(update={"games": GamesSection(lexicon_dir="")})
            )
            with pytest.raises(LexiconUnavailable):
                await SHARED_LEXICONS.get("fixture")
        finally:
            configure_lexicon_directory(None)


class TestTurnSubmissions:
    """AC-11: every committed turn leaves exactly one submission, counts only."""

    async def test_a_play_is_recorded_in_the_movers_session(self, lexicon: PackLexicon) -> None:
        world = await _started(lexicon, 3)
        mover = _mover(world)
        seat = world.repo.game.state.seat  # type: ignore[union-attr]
        table = _a_legal_table(world)
        with patch(_AUDIT, new=AsyncMock()), patch.object(gs, "now", return_value=_T0):
            await world.service.play(chatroom_id=_CHATROOM, subject_id=mover, base_version=0, table=table)
        (recorded,) = world.submissions.recorded
        assert recorded["session_id"] == world.repo.game.seats[seat].session_id  # type: ignore[union-attr]
        assert recorded["producer_user_id"] == mover
        assert recorded["chatroom_id"] == _CHATROOM
        assert recorded["payload"]["action"] == "play"
        assert recorded["payload"]["turn"] == 1
        assert recorded["payload"]["placed"] >= 1
        assert recorded["payload"]["sets_added"] == 1

    async def test_a_draw_is_recorded(self, lexicon: PackLexicon) -> None:
        world = await _started(lexicon, 3)
        with patch(_AUDIT, new=AsyncMock()), patch.object(gs, "now", return_value=_T0):
            await world.service.draw(chatroom_id=_CHATROOM, subject_id=_mover(world), base_version=0)
        (recorded,) = world.submissions.recorded
        assert recorded["payload"] == {
            "turn": 1,
            "action": "draw",
            "automatic": False,
            "placed": 0,
            "sets_added": 0,
            "sets_removed": 0,
        }

    async def test_a_rejected_play_records_nothing(self, lexicon: PackLexicon) -> None:
        world = await _started(lexicon, 3)
        with (
            patch(_AUDIT, new=AsyncMock()),
            patch.object(gs, "now", return_value=_T0),
            pytest.raises(GameVersionConflict),
        ):
            await world.service.draw(chatroom_id=_CHATROOM, subject_id=_mover(world), base_version=9)
        assert world.submissions.recorded == []

    async def test_an_automatic_turn_belongs_to_the_seat_whose_clock_ran_out(
        self, lexicon: PackLexicon
    ) -> None:
        world = await _started(lexicon, 3)
        first = world.repo.game.seats[world.repo.game.state.seat]  # type: ignore[union-attr]
        reader = next(p for p in world.repo.game.seats if p is not first)  # type: ignore[union-attr]
        later = _T0 + dt.timedelta(seconds=65)
        with patch(_AUDIT, new=AsyncMock()), patch.object(gs, "now", return_value=later):
            await world.service.view(chatroom_id=_CHATROOM, viewer_subject_id=reader.subject_id)
        (recorded,) = world.submissions.recorded
        assert recorded["session_id"] == first.session_id
        assert recorded["producer_user_id"] == first.subject_id
        assert recorded["payload"]["automatic"] is True

    async def test_a_move_after_an_expired_turn_records_both_in_order(self, lexicon: PackLexicon) -> None:
        world = await _started(lexicon, 3)
        later = _T0 + dt.timedelta(seconds=65)
        game = world.repo.game
        assert game is not None
        second = game.seats[(game.state.seat + 1) % 3].subject_id
        with patch(_AUDIT, new=AsyncMock()), patch.object(gs, "now", return_value=later):
            await world.service.draw(chatroom_id=_CHATROOM, subject_id=second, base_version=1)
        assert [r["payload"]["turn"] for r in world.submissions.recorded] == [1, 2]
        assert [r["payload"]["automatic"] for r in world.submissions.recorded] == [True, False]

    async def test_ending_the_round_records_no_turn(self, lexicon: PackLexicon) -> None:
        world = await _started(lexicon, 3)
        with patch(_AUDIT, new=AsyncMock()), patch.object(gs, "now", return_value=_T0):
            await world.service.finish_for_activation(world.activation.id)
        assert world.submissions.recorded == []

    async def test_the_activation_deadline_records_no_turn_of_its_own(self, lexicon: PackLexicon) -> None:
        deadline = _T0 + dt.timedelta(seconds=90)
        world = await _started(lexicon, 3, deadline_at=deadline)
        with (
            patch(_AUDIT, new=AsyncMock()),
            patch.object(gs, "now", return_value=deadline + dt.timedelta(seconds=5)),
        ):
            await world.service.view(chatroom_id=_CHATROOM, viewer_subject_id=None)
        assert [r["payload"]["action"] for r in world.submissions.recorded] == ["draw"]

    async def test_a_missing_type_leaves_the_game_to_advance_unrecorded(self, lexicon: PackLexicon) -> None:
        world = await _started(lexicon, 3)
        world.types.activity_type = None
        with patch(_AUDIT, new=AsyncMock()), patch.object(gs, "now", return_value=_T0):
            view = await world.service.draw(chatroom_id=_CHATROOM, subject_id=_mover(world), base_version=0)
        assert view.version == 1
        assert world.submissions.recorded == []

    async def test_a_payload_holds_no_tile_value_or_id(self, lexicon: PackLexicon) -> None:
        world = await _started(lexicon, 3)
        table = _a_legal_table(world)
        game = world.repo.game
        assert game is not None
        with patch(_AUDIT, new=AsyncMock()), patch.object(gs, "now", return_value=_T0):
            await world.service.play(
                chatroom_id=_CHATROOM, subject_id=_mover(world), base_version=0, table=table
            )
        (recorded,) = world.submissions.recorded
        assert set(recorded["payload"]) == {
            "turn",
            "action",
            "automatic",
            "placed",
            "sets_added",
            "sets_removed",
        }
        assert all(isinstance(v, (int, str, bool)) for v in recorded["payload"].values())

    async def test_a_read_that_resolves_time_takes_the_activation_lock_first(
        self, lexicon: PackLexicon
    ) -> None:
        world = await _started(lexicon, 3)
        with (
            patch(_AUDIT, new=AsyncMock()),
            patch.object(gs, "now", return_value=_T0 + dt.timedelta(seconds=65)),
        ):
            await world.service.view(chatroom_id=_CHATROOM, viewer_subject_id=None)
        assert world.activations.calls == ["activation", "game"]

    async def test_a_read_that_resolves_nothing_takes_no_lock(self, lexicon: PackLexicon) -> None:
        world = await _started(lexicon, 3)
        with patch.object(gs, "now", return_value=_T0 + dt.timedelta(seconds=5)):
            await world.service.view(chatroom_id=_CHATROOM, viewer_subject_id=None)
        assert world.activations.calls == []


# -- Phase 2: refused plays, staging, the board's extras and fixed deals --------------
# docs/tasks/2026-12-20-chinese-rummy-phase2-rules-and-board AC-2, AC-6, AC-7, AC-8.


def _other_seat_tile(world: _World) -> int:
    game = world.repo.game
    assert game is not None
    other = (game.state.seat + 1) % len(game.seats)
    return game.state.hands[other][0]


class TestRefusedPlay:
    async def test_a_rule_broken_costs_the_turn_and_is_recorded(self, lexicon: PackLexicon) -> None:
        world = await _started(lexicon, 3)
        game = world.repo.game
        assert game is not None
        mover, seat = _mover(world), game.state.seat
        lone = game.state.hands[seat][0]
        with patch(_AUDIT, new=AsyncMock()), patch.object(gs, "now", return_value=_T0):
            result = await world.service.play(
                chatroom_id=_CHATROOM, subject_id=mover, base_version=0, table=[[lone]]
            )
        assert isinstance(result.rejection, SetTooSmall)
        assert (result.view.version, result.view.turn) == (1, 2)
        assert result.view.seat != seat
        ((_, move),) = world.repo.moves
        assert (move.kind, move.penalty, move.seat) == (MoveKind.DRAW, True, seat)
        (attempt,) = world.repo.attempts
        assert attempt["proposed"] == [[lone]]
        assert attempt["code"] == "activities/game-set-too-small"
        assert (attempt["set_index"], attempt["seat"], attempt["turn"], attempt["version"]) == (0, seat, 1, 0)
        (recorded,) = world.submissions.recorded
        assert recorded["payload"]["action"] == "draw"
        assert result.view.recent_moves[-1].penalty is True

    async def test_a_proposal_naming_someone_elses_tile_costs_nothing(self, lexicon: PackLexicon) -> None:
        world = await _started(lexicon, 3)
        stranger = _other_seat_tile(world)
        with (
            patch(_AUDIT, new=AsyncMock()),
            patch.object(gs, "now", return_value=_T0),
            pytest.raises(TileNotInRack),
        ):
            await world.service.play(
                chatroom_id=_CHATROOM, subject_id=_mover(world), base_version=0, table=[[stranger]]
            )
        assert world.repo.attempts == []
        assert world.repo.moves == []
        assert world.submissions.recorded == []

    async def test_a_stale_proposal_costs_nothing(self, lexicon: PackLexicon) -> None:
        world = await _started(lexicon, 3)
        game = world.repo.game
        assert game is not None
        lone = game.state.hands[game.state.seat][0]
        with (
            patch(_AUDIT, new=AsyncMock()),
            patch.object(gs, "now", return_value=_T0),
            pytest.raises(GameVersionConflict),
        ):
            await world.service.play(
                chatroom_id=_CHATROOM, subject_id=_mover(world), base_version=4, table=[[lone]]
            )
        assert world.repo.attempts == []
        assert world.repo.moves == []


class TestStaging:
    async def _stage(self, world: _World, subject: uuid.UUID, **over: Any) -> gs.StagingPublished | None:
        game = world.repo.game
        assert game is not None
        args: dict[str, Any] = {
            "base_version": 0,
            "sets": [[game.state.hands[game.state.seat][0]]],
            "loose": [],
        }
        args.update(over)
        with patch.object(gs, "now", return_value=_T0):
            return await world.service.put_staging(chatroom_id=_CHATROOM, subject_id=subject, **args)

    async def test_the_room_sees_what_the_mover_arranges_with_faces(self, lexicon: PackLexicon) -> None:
        world = await _started(lexicon, 3)
        game = world.repo.game
        assert game is not None
        tile = game.state.hands[game.state.seat][0]
        assert await self._stage(world, _mover(world)) == gs.StagingPublished(world.activation.id, 0)
        reader = next(p.subject_id for p in game.seats if p.subject_id != _mover(world))
        with patch.object(gs, "now", return_value=_T0):
            view = await world.service.view(chatroom_id=_CHATROOM, viewer_subject_id=reader)
        assert view.staging is not None
        assert view.staging.seat == game.state.seat
        assert [[t.id for t in s] for s in view.staging.sets] == [[tile]]
        assert view.staging.sets[0][0].value == game.state.tiles[tile]

    async def test_only_the_mover_at_the_current_version_with_own_tiles(self, lexicon: PackLexicon) -> None:
        world = await _started(lexicon, 3)
        game = world.repo.game
        assert game is not None
        waiting = next(p.subject_id for p in game.seats if p.subject_id != _mover(world))
        with pytest.raises(GameNotYourTurn):
            await self._stage(world, waiting)
        with pytest.raises(GameVersionConflict):
            await self._stage(world, _mover(world), base_version=3)
        with pytest.raises(TileNotInRack):
            await self._stage(world, _mover(world), sets=[], loose=[_other_seat_tile(world)])
        with pytest.raises(GameNotParticipant):
            await self._stage(world, uuid.UUID(int=999))
        assert world.staging.stored == {}

    async def test_a_failed_store_tells_the_room_nothing(self, lexicon: PackLexicon) -> None:
        world = await _started(lexicon, 3)

        async def _down(game_id: uuid.UUID, staging: StoredStaging, *, turn_seconds: int) -> bool:
            return False

        with patch.object(world.staging, "put", new=_down):
            assert await self._stage(world, _mover(world)) is None

    async def test_a_turn_whose_clock_ran_out_cannot_be_staged(self, lexicon: PackLexicon) -> None:
        world = await _started(lexicon, 3)
        with (
            patch.object(gs, "now", return_value=_T0 + dt.timedelta(seconds=61)),
            pytest.raises(GameNotYourTurn),
        ):
            await world.service.put_staging(
                chatroom_id=_CHATROOM, subject_id=_mover(world), base_version=0, sets=[], loose=[]
            )

    async def test_a_committed_turn_does_not_wait_on_the_staging_store(self, lexicon: PackLexicon) -> None:
        world = await _started(lexicon, 3)
        await self._stage(world, _mover(world))
        reads: list[uuid.UUID] = []
        real_get = world.staging.get

        async def _counting(game_id: uuid.UUID) -> StoredStaging | None:
            reads.append(game_id)
            return await real_get(game_id)

        with (
            patch.object(world.staging, "get", new=_counting),
            patch(_AUDIT, new=AsyncMock()),
            patch.object(gs, "now", return_value=_T0),
        ):
            await world.service.draw(chatroom_id=_CHATROOM, subject_id=_mover(world), base_version=0)
            assert reads == []
            await world.service.view(chatroom_id=_CHATROOM, viewer_subject_id=None)
        assert len(reads) == 1

    async def test_staging_of_an_earlier_version_is_not_shown(self, lexicon: PackLexicon) -> None:
        world = await _started(lexicon, 3)
        await self._stage(world, _mover(world))
        with patch(_AUDIT, new=AsyncMock()), patch.object(gs, "now", return_value=_T0):
            await world.service.draw(chatroom_id=_CHATROOM, subject_id=_mover(world), base_version=0)
            view = await world.service.view(chatroom_id=_CHATROOM, viewer_subject_id=None)
        assert view.staging is None


_LR, _TB = Structure.LEFT_RIGHT, Structure.TOP_BOTTOM


class TestPlacement:
    """Phase 3: a game that judges placement keeps each set's order and structure."""

    _LEXICON = PackLexicon(
        version="placed-1",
        entries={
            TileUnit.COMPONENT: [
                LexiconEntry("召", ("刀", "口"), _TB),
                LexiconEntry("叨", ("口", "刀"), _LR),
                LexiconEntry("林", ("木", "木"), _LR),
            ]
        },
    )

    async def _world(self) -> tuple[_World, uuid.UUID]:
        world = _World(_people(3), self._LEXICON, _activation())
        world.types.activity_type = _game_type(placement=True)
        # A known deal, so the play is not at the mercy of the generator.
        deal = Deal(tiles=("刀", "口", "木", "木", "刀", "口"), hands=((0, 1), (2, 3), (4, 5)), pile=())
        with (
            patch(_AUDIT, new=AsyncMock()),
            patch.object(gs, "now", return_value=_T0),
            patch.object(gs, "generate_deal", return_value=deal),
        ):
            await world.service.start_for_activation(
                activation=world.activation, activity_type=_game_type(placement=True)
            )
        game = world.repo.game
        assert game is not None
        assert game.state.rules.placement
        return world, game.seats[0].subject_id

    async def test_a_placed_play_keeps_its_order_and_structure_in_the_view(self) -> None:
        world, mover = await self._world()
        with patch(_AUDIT, new=AsyncMock()), patch.object(gs, "now", return_value=_T0):
            result = await world.service.play(
                chatroom_id=_CHATROOM, subject_id=mover, base_version=0, table=[[1, 0]], structures=[_LR]
            )
        assert result.rejection is None
        view = result.view
        assert [[t.id for t in s] for s in view.table] == [[1, 0]]
        assert view.table_structures == (_LR,)
        assert view.table_forms == (("叨",),)
        assert view.rules["placement"] is True
        (added,) = view.recent_moves[-1].added
        assert (added.structure, added.forms) == (_LR, ("叨",))

    async def test_a_misplaced_set_is_recorded_as_such_and_costs_the_turn(self) -> None:
        world, mover = await self._world()
        with patch(_AUDIT, new=AsyncMock()), patch.object(gs, "now", return_value=_T0):
            result = await world.service.play(
                chatroom_id=_CHATROOM, subject_id=mover, base_version=0, table=[[0, 1]], structures=[_LR]
            )
        assert isinstance(result.rejection, MisplacedSet)
        assert result.rejection.public_code == "activities/game-invalid-set"
        (attempt,) = world.repo.attempts
        assert attempt["code"] == "activities/game-set-misplaced"
        assert attempt["structures"] == (_LR,)
        ((_, move),) = world.repo.moves
        assert move.penalty is True

    async def test_the_room_sees_the_structure_being_staged(self) -> None:
        world, mover = await self._world()
        with patch.object(gs, "now", return_value=_T0):
            await world.service.put_staging(
                chatroom_id=_CHATROOM,
                subject_id=mover,
                base_version=0,
                sets=[[0, 1]],
                loose=[],
                structures=[_TB],
            )
            view = await world.service.view(chatroom_id=_CHATROOM, viewer_subject_id=None)
        assert view.staging is not None
        assert view.staging.structures == (_TB,)


class TestBoardExtras:
    async def test_table_sets_carry_what_they_form(self, lexicon: PackLexicon) -> None:
        world = await _started(lexicon, 3)
        table = _a_legal_table(world)
        with patch(_AUDIT, new=AsyncMock()), patch.object(gs, "now", return_value=_T0):
            view = (
                await world.service.play(
                    chatroom_id=_CHATROOM, subject_id=_mover(world), base_version=0, table=table
                )
            ).view
        assert len(view.table_forms) == len(view.table) == 1
        values = [t.value for t in view.table[0]]
        assert view.table_forms[0] == lexicon.forms(TileUnit.COMPONENT, values)
        assert view.table_forms[0]
        (move,) = view.recent_moves
        assert move.kind == "play"
        assert move.added[0].forms == view.table_forms[0]

    async def test_a_draw_in_the_log_names_no_tile(self, lexicon: PackLexicon) -> None:
        world = await _started(lexicon, 3)
        with patch(_AUDIT, new=AsyncMock()), patch.object(gs, "now", return_value=_T0):
            view = await world.service.draw(chatroom_id=_CHATROOM, subject_id=_mover(world), base_version=0)
        (move,) = view.recent_moves
        assert (move.kind, move.added, move.removed, move.placed) == ("draw", (), (), 0)

    async def test_a_finished_game_has_a_summary_and_a_running_one_none(self, lexicon: PackLexicon) -> None:
        world = await _started(lexicon, 3)
        with patch(_AUDIT, new=AsyncMock()), patch.object(gs, "now", return_value=_T0):
            running = await world.service.draw(
                chatroom_id=_CHATROOM, subject_id=_mover(world), base_version=0
            )
            assert running.summary is None
            await world.service.finish_for_activation(world.activation.id)
            game = world.repo.game
            assert game is not None
            view = await world.service._full_view(game, None)
        assert view.summary is not None
        # Ended by the facilitator after one draw: one turn was played, not the one in progress.
        assert (view.summary.turns, view.summary.draws, view.summary.plays) == (1, 1, 0)
        assert view.summary.tiles_left == sum(len(h) for h in game.state.hands)

    async def test_a_missing_pack_hides_forms_but_not_the_board(self, lexicon: PackLexicon) -> None:
        world = await _started(lexicon, 3)
        world.service._lexicons = _Lexicons(LexiconUnavailable("gone"))  # type: ignore[assignment]
        with patch.object(gs, "now", return_value=_T0):
            view = await world.service.view(chatroom_id=_CHATROOM, viewer_subject_id=None)
        assert view.table_forms == ()


class _Deals:
    def __init__(self, deal_set: DealSet | Exception) -> None:
        self._deal_set = deal_set

    async def get(self, key: str) -> DealSet:
        if isinstance(self._deal_set, Exception):
            raise self._deal_set
        return self._deal_set


def _fixed(lexicon: PackLexicon, *, seats: int = 3, lexicon_version: str | None = None) -> DealSet:
    rules = parse_game_config(_CONFIG).rules()
    dealt = generate_deal(lexicon, rules, seats=seats, rack_size=5, pile_size=3, seed=_SEED)
    spec = DealSpec(
        id="d1",
        racks=tuple(tuple(dealt.tiles[t] for t in hand) for hand in dealt.hands),
        pile=tuple(dealt.tiles[t] for t in dealt.pile),
        verification={},
    )
    return DealSet(
        version="deals-x",
        lexicon="fixture",
        lexicon_version=lexicon_version or lexicon.version,
        rules=DealRules(TileUnit.COMPONENT, 2, None),
        deals=(spec,),
    )


class TestFixedDeal:
    async def _start(self, lexicon: PackLexicon, deals: DealSet | Exception, n: int = 3) -> _World:
        world = _World(_people(n), lexicon, _activation())
        world.service._deals = _Deals(deals)  # type: ignore[assignment]
        activity_type = _game_type(deal_set="rummy", deal="d1")
        with (
            patch(_AUDIT, new=AsyncMock()),
            patch.object(gs, "now", return_value=_T0),
            patch.object(gs.secrets, "randbits", return_value=11),
        ):
            await world.service.start_for_activation(activation=world.activation, activity_type=activity_type)
        return world

    async def test_every_group_is_dealt_the_named_racks_and_pile(self, lexicon: PackLexicon) -> None:
        deal_set = _fixed(lexicon)
        spec = deal_set.deals[0]
        for _ in range(2):
            world = await self._start(lexicon, deal_set)
            game = world.repo.game
            assert game is not None
            state = game.state
            racks = sorted(sorted(state.tiles[t] for t in hand) for hand in state.hands)
            assert racks == sorted(sorted(rack) for rack in spec.racks)
            assert [state.tiles[t] for t in state.pile] == list(spec.pile)
            assert (game.deal_set, game.deal) == ("rummy", "d1")

    @pytest.mark.parametrize(
        ("deals", "n", "error"),
        [
            (DealUnavailable("missing"), 3, DealUnavailable),
            (None, 4, DealMismatch),
            ("other-version", 3, DealMismatch),
        ],
    )
    async def test_a_deal_that_cannot_be_played_here_refuses_the_start(
        self, lexicon: PackLexicon, deals: Any, n: int, error: type[Exception]
    ) -> None:
        if deals is None:
            deals = _fixed(lexicon)
        elif deals == "other-version":
            deals = _fixed(lexicon, lexicon_version="fixture-0")
        with pytest.raises(error):
            await self._start(lexicon, deals, n)
