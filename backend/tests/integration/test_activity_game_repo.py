"""The Chinese Rummy repository against a real PostgreSQL (0116, [R30.51] to [R30.53]).

What only an executing test can show: the CHECK constraints reject the rows they
exist to reject, the unique keys hold, the cascade from the activation reaches the
game, its racks and its moves, the version guard loses a stale write, and
``FOR UPDATE`` makes a second writer wait. AC-4 and AC-6 of
docs/tasks/2026-12-14-chinese-rummy-activity.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import uuid
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest
import sqlalchemy as sa
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from contexts.activities.application.game_lexicons import DirectoryLexiconProvider
from contexts.activities.application.game_service import GameService
from contexts.activities.domain.game import (
    EndReason,
    GameState,
    GameStatus,
    Move,
    MoveKind,
    generate_deal,
    parse_game_config,
    start_game,
)
from contexts.activities.domain.game.engine import draw, finish
from contexts.activities.domain.game.errors import GameVersionConflict
from contexts.activities.domain.models import ValidatorKind
from contexts.activities.infrastructure import tables as at
from contexts.activities.infrastructure.lexicon_pack import load_lexicon_pack
from contexts.activities.infrastructure.repositories.activation_repo import ActivationRepository
from contexts.activities.infrastructure.repositories.game_repo import GameRepository, StoredGame
from contexts.activities.infrastructure.repositories.session_repo import ActivitySessionRepository
from contexts.activities.infrastructure.repositories.type_repo import ActivityTypeRepository
from contexts.conversation.infrastructure import tables as t
from contexts.identity.infrastructure.tables import users as users_t

pytestmark = pytest.mark.db

_FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "rummy"
_T0 = dt.datetime(2026, 12, 14, 9, 0, tzinfo=dt.UTC)
_CONFIG = {
    "unit": "component",
    "min_set_size": 2,
    "turn_seconds": 60,
    "rack_size": 5,
    "pile_size": 3,
    "lexicon": "fixture",
}


class _Table:
    """One room, one activation, three seated sessions, all uncommitted-state free."""

    def __init__(
        self,
        room: uuid.UUID,
        activation_id: uuid.UUID,
        type_id: uuid.UUID,
        sessions: list[uuid.UUID],
        users: list[uuid.UUID],
    ) -> None:
        self.room = room
        self.activation_id = activation_id
        self.type_id = type_id
        self.sessions = sessions
        self.users = users


def _state() -> tuple[GameState, dict[str, Any]]:
    config = parse_game_config(_CONFIG)
    lexicon = load_lexicon_pack(_FIXTURES, "fixture")
    rules = config.rules()
    deal = generate_deal(lexicon, rules, seats=3, rack_size=5, pile_size=3, seed=7)
    return start_game(
        rules=rules, tiles=deal.tiles, hands=deal.hands, pile=deal.pile, now=_T0
    ), config.to_dict()


async def _make_game_type(session: AsyncSession, project_id: uuid.UUID) -> uuid.UUID:
    _, config = _state()
    return await ActivityTypeRepository(session).create(
        project_id=project_id,
        key=f"rummy-{uuid.uuid4().hex[:10]}",
        name="rummy itest",
        payload_schema={"type": "object"},
        validator_kind=ValidatorKind.IN_PROCESS,
        validator_config={"validator_id": "filled_count", "min_filled": 1},
        retention_days=None,
        expose_payload_to_agent=True,
        echo_includes_content=False,
        game_config=config,
    )


@pytest.fixture
async def table(
    sessionmaker: async_sessionmaker[AsyncSession],
    project: tuple[uuid.UUID, uuid.UUID],
) -> AsyncIterator[_Table]:
    project_id, owner_id = project
    extra = [uuid.uuid4(), uuid.uuid4()]
    workspace_id, room = uuid.uuid4(), uuid.uuid4()
    async with sessionmaker() as session:
        for uid in extra:
            await session.execute(
                users_t.insert().values(id=uid, email=f"itest-{uid}@test.invalid", password_hash="x")
            )
        await session.execute(
            t.workspaces.insert().values(id=workspace_id, project_id=project_id, name="game-itest")
        )
        await session.execute(
            t.chatrooms.insert().values(
                id=room,
                workspace_id=workspace_id,
                name="game-itest",
                guest_token=str(uuid.uuid4()),
                created_by_user_id=owner_id,
            )
        )
        type_id = await _make_game_type(session, project_id)
        activation_id = await ActivationRepository(session).create_active(
            chatroom_id=room, activity_type_id=type_id, started_by_user_id=owner_id
        )
        assert activation_id is not None
        sessions: list[uuid.UUID] = []
        for uid in [owner_id, *extra]:
            sid = await ActivitySessionRepository(session).create_open(
                activity_type_id=type_id,
                chatroom_id=room,
                subject_user_id=uid,
                activation_id=activation_id,
            )
            assert sid is not None
            sessions.append(sid)
        await session.commit()
    try:
        yield _Table(room, activation_id, type_id, sessions, [owner_id, *extra])
    finally:
        # Sessions reference the extra users, so the round goes first; the project
        # fixture's own teardown then removes the rest.
        async with sessionmaker() as cleanup:
            await cleanup.execute(
                at.activity_activations.delete().where(at.activity_activations.c.id == activation_id)
            )
            await cleanup.execute(users_t.delete().where(users_t.c.id.in_(extra)))
            await cleanup.commit()


async def _create(session: AsyncSession, table: _Table) -> tuple[StoredGame, GameState]:
    state, config = _state()
    repo = GameRepository(session)
    await repo.create(
        activation_id=table.activation_id,
        state=state,
        session_ids=table.sessions,
        config=config,
        lexicon_version="fixture-1",
        seed=7,
    )
    stored = await repo.get_by_activation(table.activation_id)
    assert stored is not None
    return stored, state


class TestRoundTrip:
    async def test_what_is_stored_is_what_is_read(
        self, sessionmaker: async_sessionmaker[AsyncSession], table: _Table
    ) -> None:
        async with sessionmaker() as session:
            _, state = await _create(session, table)
            await session.commit()
        async with sessionmaker() as session:
            stored = await GameRepository(session).get_by_activation(table.activation_id)
        assert stored is not None
        assert stored.state == state
        assert [p.session_id for p in stored.seats] == table.sessions
        assert not any(p.is_guest for p in stored.seats)
        assert (stored.lexicon_version, stored.seed) == ("fixture-1", 7)
        assert stored.config["turn_seconds"] == 60

    async def test_a_room_without_a_game_reads_none(
        self, sessionmaker: async_sessionmaker[AsyncSession], table: _Table
    ) -> None:
        async with sessionmaker() as session:
            assert await GameRepository(session).get_by_activation(table.activation_id) is None

    async def test_a_second_game_for_the_same_activation_is_refused(
        self, sessionmaker: async_sessionmaker[AsyncSession], table: _Table
    ) -> None:
        async with sessionmaker() as session:
            await _create(session, table)
            await session.commit()
        async with sessionmaker() as session:
            with pytest.raises(IntegrityError):
                await _create(session, table)

    async def test_one_session_cannot_hold_two_seats(
        self, sessionmaker: async_sessionmaker[AsyncSession], table: _Table
    ) -> None:
        state, config = _state()
        async with sessionmaker() as session:
            with pytest.raises(IntegrityError):
                await GameRepository(session).create(
                    activation_id=table.activation_id,
                    state=state,
                    session_ids=[table.sessions[0], table.sessions[0], table.sessions[1]],
                    config=config,
                    lexicon_version="fixture-1",
                    seed=7,
                )


class TestSave:
    async def test_a_turn_persists_the_table_the_rack_and_the_move(
        self, sessionmaker: async_sessionmaker[AsyncSession], table: _Table
    ) -> None:
        async with sessionmaker() as session:
            stored, _ = await _create(session, table)
            await session.commit()
        async with sessionmaker() as session:
            repo = GameRepository(session)
            locked = await repo.get_by_activation(table.activation_id, lock=True)
            assert locked is not None
            outcome = draw(locked.state, seat=0, base_version=0, now=_T0)
            await repo.save(locked, outcome.state)
            await repo.append_moves(locked.id, outcome.state.version, [outcome.move])
            await session.commit()
        async with sessionmaker() as session:
            repo = GameRepository(session)
            reread = await repo.get_by_activation(table.activation_id)
            assert reread is not None
            assert reread.state == outcome.state
            assert reread.state.version == 1
            assert len(reread.state.hands[0]) == len(stored.state.hands[0]) + 1
            assert reread.state.hands[1:] == stored.state.hands[1:]
            moves = await repo.list_moves(reread.id)
        assert [(m.n, m.seat, m.kind, m.automatic) for m in moves] == [(1, 0, "draw", False)]

    async def test_a_stale_save_loses_and_changes_nothing(
        self, sessionmaker: async_sessionmaker[AsyncSession], table: _Table
    ) -> None:
        async with sessionmaker() as session:
            stored, _ = await _create(session, table)
            await session.commit()
        outcome = draw(stored.state, seat=0, base_version=0, now=_T0)
        async with sessionmaker() as session:
            repo = GameRepository(session)
            await repo.save(stored, outcome.state)
            await session.commit()
        async with sessionmaker() as session:
            repo = GameRepository(session)
            with pytest.raises(GameVersionConflict):
                await repo.save(stored, draw(stored.state, seat=0, base_version=0, now=_T0).state)
            await session.rollback()
            reread = await repo.get_by_activation(table.activation_id)
        assert reread is not None
        assert reread.state.version == 1

    async def test_finishing_stamps_the_end_once(
        self, sessionmaker: async_sessionmaker[AsyncSession], table: _Table
    ) -> None:
        async with sessionmaker() as session:
            stored, _ = await _create(session, table)
            await session.commit()
        async with sessionmaker() as session:
            repo = GameRepository(session)
            await repo.save(stored, finish(stored.state, EndReason.ENDED))
            await session.commit()
        async with sessionmaker() as session:
            reread = await GameRepository(session).get_by_activation(table.activation_id)
        assert reread is not None
        assert (reread.state.status, reread.state.end_reason) == (GameStatus.FINISHED, EndReason.ENDED)
        assert reread.finished_at is not None


class TestConstraints:
    async def _update(
        self, sessionmaker: async_sessionmaker[AsyncSession], table: _Table, **values: object
    ) -> None:
        async with sessionmaker() as session:
            await _create(session, table)
            await session.commit()
        async with sessionmaker() as session:
            await session.execute(
                at.activity_games.update()
                .where(at.activity_games.c.activation_id == table.activation_id)
                .values(**values)
            )

    async def test_an_active_game_cannot_carry_an_end_reason(
        self, sessionmaker: async_sessionmaker[AsyncSession], table: _Table
    ) -> None:
        with pytest.raises(IntegrityError, match="status_end_reason"):
            await self._update(sessionmaker, table, end_reason="ended")

    async def test_a_finished_game_must_say_why(
        self, sessionmaker: async_sessionmaker[AsyncSession], table: _Table
    ) -> None:
        with pytest.raises(IntegrityError, match="status_end_reason"):
            await self._update(sessionmaker, table, status="finished")

    async def test_an_unknown_status_is_refused(
        self, sessionmaker: async_sessionmaker[AsyncSession], table: _Table
    ) -> None:
        with pytest.raises(IntegrityError):
            await self._update(sessionmaker, table, status="paused")

    async def test_an_unknown_end_reason_is_refused(
        self, sessionmaker: async_sessionmaker[AsyncSession], table: _Table
    ) -> None:
        with pytest.raises(IntegrityError):
            await self._update(sessionmaker, table, status="finished", end_reason="gave_up")

    async def test_a_move_has_one_kind_and_one_number_per_game(
        self, sessionmaker: async_sessionmaker[AsyncSession], table: _Table
    ) -> None:
        async with sessionmaker() as session:
            stored, _ = await _create(session, table)
            await session.commit()
        row = {"game_id": stored.id, "seat": 0, "turn": 1, "kind": "draw", "automatic": False}
        async with sessionmaker() as session:
            await session.execute(at.activity_game_moves.insert().values(n=1, **row))
            await session.commit()
        async with sessionmaker() as session:
            with pytest.raises(IntegrityError):
                await session.execute(at.activity_game_moves.insert().values(n=1, **row))
        async with sessionmaker() as session:
            with pytest.raises(IntegrityError):
                await session.execute(at.activity_game_moves.insert().values(n=2, **{**row, "kind": "cheat"}))


class TestCascade:
    async def test_ending_the_round_for_good_removes_the_game_and_its_rows(
        self, sessionmaker: async_sessionmaker[AsyncSession], table: _Table
    ) -> None:
        async with sessionmaker() as session:
            stored, _ = await _create(session, table)
            outcome = draw(stored.state, seat=0, base_version=0, now=_T0)
            await GameRepository(session).append_moves(stored.id, 1, [outcome.move])
            await session.commit()
        async with sessionmaker() as session:
            await session.execute(
                at.activity_activations.delete().where(at.activity_activations.c.id == table.activation_id)
            )
            await session.commit()
        async with sessionmaker() as session:
            for tbl, col in (
                (at.activity_games, at.activity_games.c.id),
                (at.activity_game_hands, at.activity_game_hands.c.game_id),
                (at.activity_game_moves, at.activity_game_moves.c.game_id),
            ):
                count = (
                    await session.execute(sa.select(sa.func.count()).select_from(tbl).where(col == stored.id))
                ).scalar_one()
                assert count == 0, tbl.name


class TestLocking:
    async def test_a_second_writer_waits_for_the_first(
        self, sessionmaker: async_sessionmaker[AsyncSession], table: _Table
    ) -> None:
        async with sessionmaker() as session:
            await _create(session, table)
            await session.commit()
        async with sessionmaker() as holder, sessionmaker() as waiter:
            assert await GameRepository(holder).get_by_activation(table.activation_id, lock=True) is not None
            await waiter.execute(sa.text("SET LOCAL lock_timeout = '300ms'"))
            with pytest.raises(DBAPIError, match=r"lock timeout|LockNotAvailable"):
                await GameRepository(waiter).get_by_activation(table.activation_id, lock=True)
            await waiter.rollback()
            # An unlocked read is not blocked by the holder.
            assert await GameRepository(waiter).get_by_activation(table.activation_id) is not None
            await holder.rollback()


class TestTypeRevision:
    async def test_the_game_config_is_stored_and_every_version_keeps_its_own(
        self, sessionmaker: async_sessionmaker[AsyncSession], project: tuple[uuid.UUID, uuid.UUID]
    ) -> None:
        project_id, owner_id = project
        async with sessionmaker() as session:
            type_id = await _make_game_type(session, project_id)
            await session.commit()
        async with sessionmaker() as session:
            loaded = await ActivityTypeRepository(session).get(type_id)
        assert loaded is not None
        assert loaded.game_config == _state()[1]

        harder = {**_state()[1], "min_set_size": 3}
        async with sessionmaker() as session:
            assert await ActivityTypeRepository(session).update(
                type_id,
                name="rummy itest",
                payload_schema={"type": "object"},
                validator_kind=ValidatorKind.IN_PROCESS,
                validator_config={"validator_id": "filled_count", "min_filled": 1},
                retention_days=None,
                expose_payload_to_agent=True,
                echo_includes_content=False,
                bump_version=True,
                creativity_scoring=None,
                game_config=harder,
                actor_user_id=owner_id,
            )
            await session.commit()
        async with sessionmaker() as session:
            rows = (
                await session.execute(
                    sa.select(at.activity_type_revisions.c.version, at.activity_type_revisions.c.game_config)
                    .where(at.activity_type_revisions.c.activity_type_id == type_id)
                    .order_by(at.activity_type_revisions.c.version)
                )
            ).all()
            current = await ActivityTypeRepository(session).get(type_id)
        assert [(r.version, r.game_config) for r in rows] == [(1, _state()[1]), (2, harder)]
        assert current is not None
        assert (current.version, current.game_config) == (2, harder)


class TestConcurrentTurns:
    """AC-5: two requests for the same turn serialise, one wins and one conflicts."""

    @staticmethod
    def _service(session: AsyncSession, table: _Table) -> GameService:
        async def roster(_room: uuid.UUID) -> frozenset[uuid.UUID] | None:
            return frozenset(table.users)

        return GameService(session, lexicons=DirectoryLexiconProvider(_FIXTURES), roster_source=roster)

    async def _start(self, sessionmaker: async_sessionmaker[AsyncSession], table: _Table) -> uuid.UUID:
        """Deal through the service; returns the subject whose turn it is."""
        async with sessionmaker() as session:
            activation = await ActivationRepository(session).get(table.activation_id)
            activity_type = await ActivityTypeRepository(session).get(table.type_id)
            assert activation is not None
            assert activity_type is not None
            await self._service(session, table).start_for_activation(
                activation=activation, activity_type=activity_type
            )
            await session.commit()
        async with sessionmaker() as session:
            stored = await GameRepository(session).get_by_activation(table.activation_id)
        assert stored is not None
        assert len(stored.seats) == 3
        return stored.seats[stored.state.seat].subject_id

    async def test_the_same_turn_requested_twice_has_one_winner(
        self, sessionmaker: async_sessionmaker[AsyncSession], table: _Table
    ) -> None:
        mover = await self._start(sessionmaker, table)

        async def attempt() -> str:
            async with sessionmaker() as session:
                try:
                    await self._service(session, table).draw(
                        chatroom_id=table.room, subject_id=mover, base_version=0
                    )
                    await session.commit()
                except GameVersionConflict:
                    await session.rollback()
                    return "conflict"
                return "ok"

        results = await asyncio.gather(attempt(), attempt())
        assert sorted(results) == ["conflict", "ok"]
        async with sessionmaker() as session:
            repo = GameRepository(session)
            stored = await repo.get_by_activation(table.activation_id)
            assert stored is not None
            moves = await repo.list_moves(stored.id)
        assert stored.state.version == 1
        assert [(m.n, m.kind) for m in moves] == [(1, "draw")]

    async def test_a_read_after_the_deadline_resolves_the_turn_once_for_every_reader(
        self, sessionmaker: async_sessionmaker[AsyncSession], table: _Table
    ) -> None:
        await self._start(sessionmaker, table)
        async with sessionmaker() as session:
            await session.execute(
                at.activity_games.update()
                .where(at.activity_games.c.activation_id == table.activation_id)
                .values(turn_deadline=dt.datetime.now(dt.UTC) - dt.timedelta(seconds=5))
            )
            await session.commit()

        async def read() -> int:
            async with sessionmaker() as session:
                view = await self._service(session, table).view(
                    chatroom_id=table.room, viewer_subject_id=None
                )
                await session.commit()
                return view.version

        versions = await asyncio.gather(read(), read(), read())
        # Every reader sees the game after the one automatic draw, and only one
        # automatic draw was written however many readers raced to resolve it.
        assert set(versions) == {1}
        async with sessionmaker() as session:
            repo = GameRepository(session)
            stored = await repo.get_by_activation(table.activation_id)
            assert stored is not None
            moves = await repo.list_moves(stored.id)
        assert [(m.n, m.kind, m.automatic) for m in moves] == [(1, "draw", True)]


class TestResearchExport:
    """AC-12: the export projection carries public facts and nothing from a rack."""

    async def _seed(
        self, sessionmaker: async_sessionmaker[AsyncSession], table: _Table
    ) -> tuple[GameState, Move]:
        async with sessionmaker() as session:
            stored, state = await _create(session, table)
            repo = GameRepository(session)
            # Two tiles from the first rack stand for a set placed on the table, and a
            # third is drawn: the projection must show the first two and not the rest.
            played = state.hands[0][:2]
            move = Move(kind=MoveKind.PLAY, seat=0, turn=1, automatic=False, added=(tuple(played),), placed=2)
            await repo.append_moves(stored.id, 1, [move])
            await repo.append_moves(stored.id, 2, [Move(kind=MoveKind.DRAW, seat=1, turn=2, automatic=True)])
            await session.commit()
        return state, move

    async def test_a_game_projects_its_room_roster_and_log(
        self, sessionmaker: async_sessionmaker[AsyncSession], table: _Table
    ) -> None:
        state, move = await self._seed(sessionmaker, table)
        async with sessionmaker() as session:
            (game,) = await GameRepository(session).list_for_research_export(chatroom_ids=[table.room])
        assert game.chatroom_id == table.room
        assert game.activation_id == table.activation_id
        assert game.status == "active"
        assert (game.end_reason, game.finished_at) == (None, None)
        assert game.seats == tuple((uid, "user") for uid in table.users)
        assert game.lexicon_version == "fixture-1"
        assert game.config["turn_seconds"] == 60
        assert [(m.n, m.seat, m.kind, m.automatic, m.placed) for m in game.moves] == [
            (1, 0, "play", False, 2),
            (2, 1, "draw", True, 0),
        ]
        assert game.moves[0].added == (tuple(state.tiles[i] for i in move.added[0]),)
        assert game.moves[0].removed == ()
        assert (game.moves[1].added, game.moves[1].removed) == ((), ())

    async def test_an_erased_seat_leaves_a_gap_instead_of_shifting_the_rest(
        self, sessionmaker: async_sessionmaker[AsyncSession], table: _Table
    ) -> None:
        await self._seed(sessionmaker, table)
        async with sessionmaker() as session:
            game_id = (
                await session.execute(
                    sa.select(at.activity_games.c.id).where(
                        at.activity_games.c.activation_id == table.activation_id
                    )
                )
            ).scalar_one()
            await session.execute(
                at.activity_game_hands.delete().where(
                    sa.and_(at.activity_game_hands.c.game_id == game_id, at.activity_game_hands.c.seat == 0)
                )
            )
            await session.commit()
        async with sessionmaker() as session:
            (game,) = await GameRepository(session).list_for_research_export(chatroom_ids=[table.room])
        assert game.seats == (None, *((uid, "user") for uid in table.users[1:]))

    async def test_the_type_key_names_the_game(
        self, sessionmaker: async_sessionmaker[AsyncSession], table: _Table
    ) -> None:
        await self._seed(sessionmaker, table)
        async with sessionmaker() as session:
            (game,) = await GameRepository(session).list_for_research_export(chatroom_ids=[table.room])
            key = (
                await session.execute(
                    sa.select(at.activity_types.c.key).where(at.activity_types.c.id == table.type_id)
                )
            ).scalar_one()
        assert game.activity_type_key == key

    async def test_nothing_in_a_rack_reaches_the_projection(
        self, sessionmaker: async_sessionmaker[AsyncSession], table: _Table
    ) -> None:
        state, move = await self._seed(sessionmaker, table)
        async with sessionmaker() as session:
            games = await GameRepository(session).list_for_research_export(chatroom_ids=[table.room])
        played = {state.tiles[i] for i in move.added[0]}
        unplayed = {state.tiles[i] for hand in state.hands for i in hand} | {
            state.tiles[i] for i in state.pile
        }
        withheld = unplayed - played
        assert withheld, "the scan would be vacuous: every private value is also public"
        text = repr(games)
        assert not [v for v in withheld if v in text]
        fields = {name for g in games for name in g.__dataclass_fields__}
        assert not fields & {"tiles", "pile", "hands", "seed", "rack"}

    async def test_a_finished_game_reports_its_end(
        self, sessionmaker: async_sessionmaker[AsyncSession], table: _Table
    ) -> None:
        async with sessionmaker() as session:
            stored, state = await _create(session, table)
            await GameRepository(session).save(stored, finish(state, EndReason.TIME_UP))
            await session.commit()
        async with sessionmaker() as session:
            (game,) = await GameRepository(session).list_for_research_export(chatroom_ids=[table.room])
        assert (game.status, game.end_reason) == ("finished", "time_up")
        assert game.finished_at is not None

    async def test_other_rooms_and_empty_requests_find_nothing(
        self, sessionmaker: async_sessionmaker[AsyncSession], table: _Table
    ) -> None:
        await self._seed(sessionmaker, table)
        async with sessionmaker() as session:
            repo = GameRepository(session)
            assert await repo.list_for_research_export(chatroom_ids=[uuid.uuid4()]) == []
            assert await repo.list_for_research_export(chatroom_ids=[]) == []

    async def test_the_date_range_selects_by_when_the_game_started(
        self, sessionmaker: async_sessionmaker[AsyncSession], table: _Table
    ) -> None:
        await self._seed(sessionmaker, table)
        async with sessionmaker() as session:
            repo = GameRepository(session)
            (game,) = await repo.list_for_research_export(chatroom_ids=[table.room])
            before = game.created_at - dt.timedelta(seconds=1)
            after = game.created_at + dt.timedelta(seconds=1)
            assert await repo.list_for_research_export(chatroom_ids=[table.room], created_after=before)
            assert not await repo.list_for_research_export(chatroom_ids=[table.room], created_after=after)
            assert await repo.list_for_research_export(chatroom_ids=[table.room], created_before=after)
            assert not await repo.list_for_research_export(chatroom_ids=[table.room], created_before=before)


class TestPhase2Records:
    """0117: deal names, penalty draws and refused plays, stored and projected.

    AC-6, AC-8 and AC-10 of docs/tasks/2026-12-20-chinese-rummy-phase2-rules-and-board.
    """

    async def test_the_deal_is_stored_and_read_back(
        self, sessionmaker: async_sessionmaker[AsyncSession], table: _Table
    ) -> None:
        state, config = _state()
        async with sessionmaker() as session:
            await GameRepository(session).create(
                activation_id=table.activation_id,
                state=state,
                session_ids=table.sessions,
                config=config,
                lexicon_version="fixture-1",
                seed=7,
                deal_set="rummy-c",
                deal="c01",
            )
            await session.commit()
        async with sessionmaker() as session:
            stored = await GameRepository(session).get_by_activation(table.activation_id)
        assert stored is not None
        assert (stored.deal_set, stored.deal) == ("rummy-c", "c01")

    async def test_a_deal_set_without_a_deal_is_refused(
        self, sessionmaker: async_sessionmaker[AsyncSession], table: _Table
    ) -> None:
        async with sessionmaker() as session:
            await _create(session, table)
            await session.commit()
        async with sessionmaker() as session:
            with pytest.raises(IntegrityError):
                await session.execute(
                    at.activity_games.update()
                    .where(at.activity_games.c.activation_id == table.activation_id)
                    .values(deal_set="rummy-c")
                )

    async def test_moves_carry_the_penalty_and_the_log_reads_the_latest(
        self, sessionmaker: async_sessionmaker[AsyncSession], table: _Table
    ) -> None:
        async with sessionmaker() as session:
            stored, _ = await _create(session, table)
            repo = GameRepository(session)
            moves = [
                Move(kind=MoveKind.DRAW, seat=i % 3, turn=i + 1, automatic=False, penalty=i == 1)
                for i in range(4)
            ]
            # A penalty on an empty pile is a pass; it counts as a penalty, as in the export.
            moves += [
                Move(kind=MoveKind.PASS, seat=1, turn=5, automatic=False, penalty=True),
                Move(kind=MoveKind.PASS, seat=2, turn=6, automatic=False),
            ]
            await repo.append_moves(stored.id, 1, moves)
            await session.commit()
        async with sessionmaker() as session:
            repo = GameRepository(session)
            recent = await repo.recent_moves(stored.id, limit=5)
            counts = await repo.move_counts(stored.id)
        assert [(m.n, m.penalty) for m in recent] == [
            (2, True),
            (3, False),
            (4, False),
            (5, True),
            (6, False),
        ]
        assert (counts.draws, counts.passes, counts.penalties, counts.plays, counts.refused) == (
            3,
            1,
            2,
            0,
            0,
        )

    async def test_refused_plays_are_numbered_counted_and_cascade(
        self, sessionmaker: async_sessionmaker[AsyncSession], table: _Table
    ) -> None:
        async with sessionmaker() as session:
            stored, state = await _create(session, table)
            repo = GameRepository(session)
            for version in (0, 1):
                await repo.record_attempt(
                    stored.id,
                    version=version,
                    turn=version + 1,
                    seat=0,
                    proposed=[[state.hands[0][0]]],
                    code="activities/game-set-too-small",
                    set_index=0,
                )
            await session.commit()
        async with sessionmaker() as session:
            rows = (
                await session.execute(
                    sa.select(at.activity_game_attempts.c.n, at.activity_game_attempts.c.version)
                    .where(at.activity_game_attempts.c.game_id == stored.id)
                    .order_by(at.activity_game_attempts.c.n)
                )
            ).all()
            assert [tuple(r) for r in rows] == [(1, 0), (2, 1)]
            assert (await GameRepository(session).move_counts(stored.id)).refused == 2
            await session.execute(
                at.activity_activations.delete().where(at.activity_activations.c.id == table.activation_id)
            )
            await session.commit()
        async with sessionmaker() as session:
            left = (
                await session.execute(
                    sa.select(sa.func.count())
                    .select_from(at.activity_game_attempts)
                    .where(at.activity_game_attempts.c.game_id == stored.id)
                )
            ).scalar_one()
        assert left == 0

    async def test_the_export_carries_the_deal_penalties_and_refused_tiles_as_faces(
        self, sessionmaker: async_sessionmaker[AsyncSession], table: _Table
    ) -> None:
        state, config = _state()
        async with sessionmaker() as session:
            repo = GameRepository(session)
            await repo.create(
                activation_id=table.activation_id,
                state=state,
                session_ids=table.sessions,
                config=config,
                lexicon_version="fixture-1",
                seed=7,
                deal_set="rummy-c",
                deal="c01",
            )
            stored = await repo.get_by_activation(table.activation_id)
            assert stored is not None
            proposed = state.hands[0][:1]
            await repo.record_attempt(
                stored.id,
                version=0,
                turn=1,
                seat=0,
                proposed=[list(proposed)],
                code="activities/game-set-too-small",
                set_index=0,
            )
            await repo.append_moves(
                stored.id, 1, [Move(kind=MoveKind.DRAW, seat=0, turn=1, automatic=False, penalty=True)]
            )
            await session.commit()
        async with sessionmaker() as session:
            (game,) = await GameRepository(session).list_for_research_export(chatroom_ids=[table.room])
        assert (game.deal_set, game.deal) == ("rummy-c", "c01")
        assert [m.penalty for m in game.moves] == [True]
        (attempt,) = game.attempts
        assert (attempt.n, attempt.seat, attempt.turn, attempt.code, attempt.set_index) == (
            1,
            0,
            1,
            "activities/game-set-too-small",
            0,
        )
        assert attempt.proposed == ((state.tiles[proposed[0]],),)


class TestPenalisedPlayCommits:
    """AC-6 end to end: the attempt, the penalty draw and the turn record commit together."""

    async def test_a_refused_play_is_committed_as_a_penalty(
        self, sessionmaker: async_sessionmaker[AsyncSession], table: _Table
    ) -> None:
        mover = await TestConcurrentTurns()._start(sessionmaker, table)
        async with sessionmaker() as session:
            stored = await GameRepository(session).get_by_activation(table.activation_id)
            assert stored is not None
            lone = stored.state.hands[stored.state.seat][0]
            result = await TestConcurrentTurns._service(session, table).play(
                chatroom_id=table.room, subject_id=mover, base_version=0, table=[[lone]]
            )
            await session.commit()
        assert result.rejection is not None
        async with sessionmaker() as session:
            repo = GameRepository(session)
            after = await repo.get_by_activation(table.activation_id)
            assert after is not None
            moves = await repo.list_moves(after.id)
            counts = await repo.move_counts(after.id)
        assert after.state.version == 1
        assert [(m.kind, m.penalty) for m in moves] == [("draw", True)]
        assert counts.refused == 1
