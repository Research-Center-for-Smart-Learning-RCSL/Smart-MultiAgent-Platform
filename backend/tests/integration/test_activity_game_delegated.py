"""A delegated agent starts and ends a game round through the existing tools ([R30.37]).

AC-13 of docs/tasks/2026-12-14-chinese-rummy-activity. The two tools, the facade, the
activation service and the game service are the real ones over PostgreSQL; presence
(the roster source) is the one double. The point is what a refusal leaves behind: the
tool answers an error and the turn goes on to commit, so a round whose game could not
be dealt must not survive on the turn's transaction.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.plugins.activity_validators import register_first_party_validators
from contexts.activities.application import game_service
from contexts.activities.application.game_lexicons import configure_lexicon_directory
from contexts.activities.application.platform_events import PlatformActivityEvents
from contexts.activities.domain.game import (
    GAME_TURN_PAYLOAD_SCHEMA,
    GAME_TURN_VALIDATOR_ID,
    parse_game_config,
)
from contexts.activities.domain.models import ActivityType, ValidatorKind
from contexts.activities.infrastructure import tables as at
from contexts.activities.infrastructure.repositories.type_repo import ActivityTypeRepository
from contexts.agents.application.runtime import activity_tools as act
from contexts.conversation.domain.models import ActivityControlGrant
from contexts.conversation.infrastructure import tables as ct

pytestmark = pytest.mark.db

_FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "rummy"
_SEED = 6
_CONFIG = {
    "unit": "component",
    "min_set_size": 2,
    "turn_seconds": 60,
    "rack_size": 5,
    "pile_size": 3,
    "lexicon": "fixture",
}


@dataclass(frozen=True)
class Room:
    project_id: uuid.UUID
    owner_id: uuid.UUID
    chatroom_id: uuid.UUID
    guests: tuple[uuid.UUID, ...]
    activity_type: ActivityType

    def control(self) -> act.ActivityControlContext:
        return act.ActivityControlContext(
            chatroom_id=self.chatroom_id,
            project_id=self.project_id,
            grant=ActivityControlGrant(
                agent_id=uuid.uuid4(),
                granted_by_user_id=self.owner_id,
                activity_type_ids=(self.activity_type.id,),
            ),
            allowed_types=(self.activity_type,),
        )


@pytest.fixture
async def room(
    sessionmaker: async_sessionmaker[AsyncSession], project: tuple[uuid.UUID, uuid.UUID]
) -> AsyncIterator[Room]:
    project_id, owner_id = project
    register_first_party_validators()
    configure_lexicon_directory(_FIXTURES)
    workspace_id, chatroom_id = uuid.uuid4(), uuid.uuid4()
    try:
        async with sessionmaker() as session:
            await session.execute(
                ct.workspaces.insert().values(id=workspace_id, project_id=project_id, name="delegated-itest")
            )
            await session.execute(
                ct.chatrooms.insert().values(
                    id=chatroom_id,
                    workspace_id=workspace_id,
                    name="delegated-itest",
                    guest_token=str(uuid.uuid4()),
                    created_by_user_id=owner_id,
                    allow_guest_links=True,
                )
            )
            guests = []
            for i in range(3):
                guest_id = uuid.uuid4()
                await session.execute(
                    ct.guest_sessions.insert().values(
                        id=guest_id,
                        chatroom_id=chatroom_id,
                        display_name=f"Guest {i}",
                        refresh_token_hash=f"itest-{guest_id}",
                    )
                )
                guests.append(guest_id)
            repo = ActivityTypeRepository(session)
            type_id = await repo.create(
                project_id=project_id,
                key=f"rummy-{uuid.uuid4().hex[:10]}",
                name="rummy delegated itest",
                payload_schema=GAME_TURN_PAYLOAD_SCHEMA,
                validator_kind=ValidatorKind.IN_PROCESS,
                validator_config={"validator_id": GAME_TURN_VALIDATOR_ID},
                retention_days=None,
                expose_payload_to_agent=True,
                echo_includes_content=False,
                game_config=parse_game_config(_CONFIG).to_dict(),
            )
            activity_type = await repo.get(type_id)
            assert activity_type is not None
            await session.commit()
        yield Room(project_id, owner_id, chatroom_id, tuple(guests), activity_type)
    finally:
        configure_lexicon_directory(None)


def _tools(session: AsyncSession, room: Room, sink: list[dict[str, Any]]) -> dict[str, Any]:
    agent = SimpleNamespace(id=uuid.uuid4(), project_id=room.project_id, name="TA")
    return {
        t.name: t
        for t in act.build_activity_control_tools(
            session, agent=agent, control=room.control(), event_sink=sink
        )
    }


def _roster(guests: tuple[uuid.UUID, ...]) -> Any:
    return patch.object(
        PlatformActivityEvents, "connected_participants", new=AsyncMock(return_value=frozenset(guests))
    )


async def _activations(session: AsyncSession, room: Room) -> list[Any]:
    return list(
        (
            await session.execute(
                sa.select(at.activity_activations.c.id, at.activity_activations.c.status).where(
                    at.activity_activations.c.chatroom_id == room.chatroom_id
                )
            )
        ).all()
    )


async def _game_count(session: AsyncSession, room: Room) -> int:
    return int(
        (
            await session.execute(
                sa.select(sa.func.count())
                .select_from(
                    at.activity_games.join(
                        at.activity_activations,
                        at.activity_activations.c.id == at.activity_games.c.activation_id,
                    )
                )
                .where(at.activity_activations.c.chatroom_id == room.chatroom_id)
            )
        ).scalar_one()
    )


class TestDelegatedGame:
    async def test_an_agent_starts_a_game_round_and_it_is_dealt(
        self, sessionmaker: async_sessionmaker[AsyncSession], room: Room
    ) -> None:
        sink: list[dict[str, Any]] = []
        async with sessionmaker() as session:
            with _roster(room.guests), patch.object(game_service.secrets, "randbits", return_value=_SEED):
                result = await _tools(session, room, sink)["start_activity"].invoke(
                    {"activity_type_key": room.activity_type.key}
                )
            assert result.is_error is False, result.content
            await session.commit()
        async with sessionmaker() as session:
            (activation,) = await _activations(session, room)
            assert activation.status == "active"
            assert await _game_count(session, room) == 1
        assert [e["kind"] for e in sink] == [act.EVENT_STARTED]

    async def test_a_round_that_cannot_be_dealt_leaves_nothing_behind(
        self, sessionmaker: async_sessionmaker[AsyncSession], room: Room
    ) -> None:
        sink: list[dict[str, Any]] = []
        async with sessionmaker() as session:
            with _roster(room.guests[:1]):
                result = await _tools(session, room, sink)["start_activity"].invoke(
                    {"activity_type_key": room.activity_type.key}
                )
            assert result.is_error is True
            assert "connected participants" in result.content
            # The turn goes on and commits whatever is on its session.
            await session.commit()
        async with sessionmaker() as session:
            assert await _activations(session, room) == []
            assert await _game_count(session, room) == 0
        assert sink == []

    async def test_an_agent_ends_the_round_and_the_game_ends_with_it(
        self, sessionmaker: async_sessionmaker[AsyncSession], room: Room
    ) -> None:
        sink: list[dict[str, Any]] = []
        async with sessionmaker() as session:
            tools = _tools(session, room, sink)
            with _roster(room.guests), patch.object(game_service.secrets, "randbits", return_value=_SEED):
                started = await tools["start_activity"].invoke({"activity_type_key": room.activity_type.key})
            assert started.is_error is False, started.content
            ended = await tools["end_activity"].invoke({})
            assert ended.is_error is False, ended.content
            await session.commit()
        async with sessionmaker() as session:
            (activation,) = await _activations(session, room)
            assert activation.status == "ended"
            row = (
                await session.execute(
                    sa.select(at.activity_games.c.status, at.activity_games.c.end_reason).where(
                        at.activity_games.c.activation_id == activation.id
                    )
                )
            ).one()
        assert (row.status, row.end_reason) == ("finished", "ended")
        assert [e["kind"] for e in sink] == [act.EVENT_STARTED, act.EVENT_ENDED]
