"""The Chinese Rummy routes over HTTP against PostgreSQL ([R30.50] to [R30.55]).

AC-7 to AC-10 of docs/tasks/2026-12-14-chinese-rummy-activity. The room's real
access chain and the real game service run; the pieces that live outside the
database are doubles: presence (Redis) feeds the roster at start, the rate limiter
(Redis) is replaced by a recorded decision, and the room broadcast is captured so
its payload can be inspected.

The leak test is the point of the file. A rack is a private fact, and the places it
could escape are every response, the broadcast, the audit trail and the move log, so
all four are scanned for tile values that only a rack holds.
"""

from __future__ import annotations

import datetime as dt
import json
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from typing import Any, ClassVar
from unittest.mock import AsyncMock, patch

import httpx
import pytest
import sqlalchemy as sa
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.api.v1 import activity_games as game_routes
from app.plugins.activity_validators import register_first_party_validators
from contexts.activities.application import game_service
from contexts.activities.application.activity_context_provider import ActivityContextProvider
from contexts.activities.application.game_lexicons import configure_lexicon_directory
from contexts.activities.application.game_service import GameService
from contexts.activities.application.platform_events import PlatformActivityEvents
from contexts.activities.application.submission_service import SubmissionService
from contexts.activities.domain.game import (
    GAME_TURN_PAYLOAD_SCHEMA,
    GAME_TURN_VALIDATOR_ID,
    Move,
    MoveKind,
    build_turn_payload,
    parse_game_config,
    playable_entries,
)
from contexts.activities.domain.game.errors import GameSubmissionRefused
from contexts.activities.domain.models import ValidatorKind
from contexts.activities.infrastructure import tables as at
from contexts.activities.infrastructure.lexicon_pack import load_lexicon_pack
from contexts.activities.infrastructure.repositories.activation_repo import ActivationRepository
from contexts.activities.infrastructure.repositories.game_repo import GameRepository, StoredGame
from contexts.activities.infrastructure.repositories.session_repo import ActivitySessionRepository
from contexts.activities.infrastructure.repositories.submission_repo import ActivitySubmissionRepository
from contexts.activities.infrastructure.repositories.type_repo import ActivityTypeRepository
from contexts.activities.interfaces.error_mapping import register as register_activities_errors
from contexts.activities.interfaces.facade import ActivitiesFacade
from contexts.conversation.application.research_export_builder import (
    GameMoveRow,
    GameRow,
    ResearchExportBuilder,
)
from contexts.conversation.infrastructure import tables as ct
from contexts.identity.infrastructure.tables import users as users_t
from shared_kernel.auth.dependencies import current_principal
from shared_kernel.auth.permissions import Principal
from shared_kernel.db.session import db_session

pytestmark = pytest.mark.db

_FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "rummy"
# The deal guarantees that some rack can build a set on the first turn, not that the
# first mover's can, so the tests that play it use a seed that deals seat 0 a playable
# rack (three seats of five, a pile of three).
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
class GameRoom:
    project_id: uuid.UUID
    chatroom_id: uuid.UUID
    other_chatroom_id: uuid.UUID
    activation_id: uuid.UUID
    owner_id: uuid.UUID
    outsider_id: uuid.UUID
    guests: tuple[uuid.UUID, uuid.UUID, uuid.UUID]
    stranger_guest: uuid.UUID

    @property
    def url(self) -> str:
        return f"/api/chatrooms/{self.chatroom_id}/activity-game"

    def guest(self, guest_id: uuid.UUID, *, room: uuid.UUID | None = None) -> Principal:
        return Principal(
            user_id=guest_id,
            is_admin=False,
            email_verified=False,
            is_guest=True,
            chatroom_id=room or self.chatroom_id,
        )

    @property
    def owner(self) -> Principal:
        return Principal(user_id=self.owner_id, is_admin=False, email_verified=True)

    @property
    def outsider(self) -> Principal:
        return Principal(user_id=self.outsider_id, is_admin=False, email_verified=True)


async def _insert_room(
    session: AsyncSession, project_id: uuid.UUID, owner_id: uuid.UUID, name: str
) -> uuid.UUID:
    workspace_id, chatroom_id = uuid.uuid4(), uuid.uuid4()
    await session.execute(ct.workspaces.insert().values(id=workspace_id, project_id=project_id, name=name))
    await session.execute(
        ct.chatrooms.insert().values(
            id=chatroom_id,
            workspace_id=workspace_id,
            name=name,
            guest_token=str(uuid.uuid4()),
            created_by_user_id=owner_id,
            allow_guest_links=True,
        )
    )
    return chatroom_id


async def _insert_guest(session: AsyncSession, chatroom_id: uuid.UUID, name: str) -> uuid.UUID:
    guest_id = uuid.uuid4()
    await session.execute(
        ct.guest_sessions.insert().values(
            id=guest_id, chatroom_id=chatroom_id, display_name=name, refresh_token_hash=f"itest-{guest_id}"
        )
    )
    return guest_id


@pytest.fixture
def room_config() -> dict[str, Any]:
    """The game type's config; a test class overrides this fixture to play another."""
    return _CONFIG


@pytest.fixture
def seated_agent() -> uuid.UUID | None:
    """An agent the room seats in place of the third guest; a test class overrides this."""
    return None


@pytest.fixture
async def room(
    sessionmaker: async_sessionmaker[AsyncSession],
    project: tuple[uuid.UUID, uuid.UUID],
    room_config: dict[str, Any],
    seated_agent: uuid.UUID | None,
) -> AsyncIterator[GameRoom]:
    project_id, owner_id = project
    outsider_id = uuid.uuid4()
    # Another test clears the process-wide validator registry.
    register_first_party_validators()
    configure_lexicon_directory(_FIXTURES)
    try:
        async with sessionmaker() as session:
            await session.execute(
                users_t.insert().values(
                    id=outsider_id, email=f"itest-{outsider_id}@test.invalid", password_hash="x"
                )
            )
            chatroom_id = await _insert_room(session, project_id, owner_id, "game-itest")
            other_chatroom_id = await _insert_room(session, project_id, owner_id, "game-itest-empty")
            guests = tuple([await _insert_guest(session, chatroom_id, f"Guest {i}") for i in range(3)])
            stranger = await _insert_guest(session, other_chatroom_id, "Stranger")
            type_id = await ActivityTypeRepository(session).create(
                project_id=project_id,
                key=f"rummy-{uuid.uuid4().hex[:10]}",
                name="rummy routes itest",
                payload_schema=GAME_TURN_PAYLOAD_SCHEMA,
                validator_kind=ValidatorKind.IN_PROCESS,
                validator_config={"validator_id": GAME_TURN_VALIDATOR_ID},
                retention_days=None,
                expose_payload_to_agent=True,
                echo_includes_content=False,
                game_config=parse_game_config(room_config).to_dict(),
            )
            activation_id = await ActivationRepository(session).create_active(
                chatroom_id=chatroom_id, activity_type_id=type_id, started_by_user_id=owner_id
            )
            assert activation_id is not None
            activation = await ActivationRepository(session).get(activation_id)
            activity_type = await ActivityTypeRepository(session).get(type_id)
            assert activation is not None
            assert activity_type is not None
            connected = frozenset(guests[:2] if seated_agent else guests)
            with (
                patch.object(
                    PlatformActivityEvents,
                    "connected_participants",
                    new=AsyncMock(return_value=connected),
                ),
                patch.object(
                    PlatformActivityEvents,
                    "game_player_agents",
                    new=AsyncMock(return_value=(seated_agent,) if seated_agent else ()),
                ),
                patch.object(game_service.secrets, "randbits", return_value=_SEED),
            ):
                await GameService(session).start_for_activation(
                    activation=activation, activity_type=activity_type
                )
            await session.commit()
        yield GameRoom(
            project_id=project_id,
            chatroom_id=chatroom_id,
            other_chatroom_id=other_chatroom_id,
            activation_id=activation_id,
            owner_id=owner_id,
            outsider_id=outsider_id,
            guests=(guests[0], guests[1], guests[2]),
            stranger_guest=stranger,
        )
    finally:
        configure_lexicon_directory(None)
        async with sessionmaker() as cleanup:
            await cleanup.execute(users_t.delete().where(users_t.c.id == outsider_id))
            await cleanup.commit()


@pytest.fixture
def emitted() -> list[tuple[uuid.UUID, uuid.UUID, int]]:
    return []


@pytest.fixture(autouse=True)
def _doubles(emitted: list[tuple[uuid.UUID, uuid.UUID, int]]) -> Any:
    """Allow every write by default and capture the room broadcast."""

    async def _emit(chatroom_id: uuid.UUID, activation_id: uuid.UUID, version: int) -> None:
        emitted.append((chatroom_id, activation_id, version))

    async def _no_wake(_db: AsyncSession, _chatroom_id: uuid.UUID) -> bool:
        return False

    allowed = AsyncMock(return_value=SimpleNamespace(allowed=True, retry_after_seconds=0))
    with (
        patch.object(game_routes, "check_raw", new=allowed),
        patch.object(game_routes, "dispatch_game_updated", new=_emit),
        patch.object(game_routes, "dispatch_game_turn", new=_no_wake),
    ):
        yield allowed


def _app(sessionmaker: async_sessionmaker[AsyncSession], principal: Principal) -> FastAPI:
    app = FastAPI()
    app.include_router(game_routes.router)
    register_activities_errors(app)

    async def _db() -> AsyncIterator[AsyncSession]:
        async with sessionmaker() as session:
            yield session

    app.dependency_overrides[db_session] = _db
    app.dependency_overrides[current_principal] = lambda: principal
    return app


async def _call(
    sessionmaker: async_sessionmaker[AsyncSession],
    principal: Principal,
    method: str,
    url: str,
    body: dict[str, Any] | None = None,
) -> httpx.Response:
    transport = httpx.ASGITransport(app=_app(sessionmaker, principal))
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        return await client.request(method, url, json=body)


async def _stored(sessionmaker: async_sessionmaker[AsyncSession], room: GameRoom) -> StoredGame:
    async with sessionmaker() as session:
        stored = await GameRepository(session).get_by_activation(room.activation_id)
    assert stored is not None
    return stored


def _mover(stored: StoredGame) -> uuid.UUID:
    return stored.seats[stored.state.seat].subject_id


def _table_or_none(stored: StoredGame) -> list[list[int]] | None:
    """The table plus one set the player to move can build from their own rack, if any."""
    state = stored.state
    lexicon = load_lexicon_pack(_FIXTURES, "fixture")
    rack = list(state.hands[state.seat])
    options = playable_entries(lexicon, state.rules, [state.tiles[t] for t in rack])
    if not options:
        return None
    free = list(rack)
    ids: list[int] = []
    for part in options[0].parts:
        tile = next(t for t in free if lexicon.canonical(state.tiles[t]) == lexicon.canonical(part))
        free.remove(tile)
        ids.append(tile)
    return [*[list(s) for s in state.table], ids]


def _legal_table(stored: StoredGame) -> list[list[int]]:
    table = _table_or_none(stored)
    assert table is not None
    return table


def _shown_ids(body: dict[str, Any]) -> set[int]:
    shown = {t["id"] for s in body["table"] for t in s}
    shown |= {t["id"] for t in body["my_rack"] or []}
    for move in body.get("recent_moves", []):
        shown |= {t["id"] for s in move["added"] + move["removed"] for t in s["tiles"]}
    staging = body.get("staging")
    if staging:
        shown |= {t["id"] for s in staging["sets"] for t in s} | {t["id"] for t in staging["loose"]}
    return shown


class TestPlacedPlay:
    """Phase 3 over HTTP: a set's order and structure are judged, kept and recorded."""

    @pytest.fixture
    def room_config(self) -> dict[str, Any]:
        return {**_CONFIG, "lexicon": "fixture-placed", "placement": True}

    @staticmethod
    def _option(stored: StoredGame) -> tuple[list[int], str, str]:
        """Tile ids in reading order, the structure and the character, for the mover."""
        lexicon = load_lexicon_pack(_FIXTURES, "fixture-placed")
        state = stored.state
        rack = list(state.hands[state.seat])
        options = playable_entries(lexicon, state.rules, [state.tiles[t] for t in rack])
        assert options, "the seed deals the first seat a playable rack"
        entry = options[0]
        assert entry.structure is not None
        ids: list[int] = []
        for part in entry.parts:
            tile = next(
                t
                for t in rack
                if t not in ids and lexicon.canonical(state.tiles[t]) == lexicon.canonical(part)
            )
            ids.append(tile)
        return ids, entry.structure.value, entry.text

    async def test_a_placed_set_is_accepted_and_comes_back_in_its_order_and_structure(
        self, sessionmaker: async_sessionmaker[AsyncSession], room: GameRoom
    ) -> None:
        stored = await _stored(sessionmaker, room)
        ids, structure, text = self._option(stored)
        response = await _call(
            sessionmaker,
            room.guest(_mover(stored)),
            "POST",
            f"{room.url}/plays",
            {"base_version": 0, "table": [ids], "structures": [structure]},
        )
        assert response.status_code == 200, response.text
        outcome = response.json()
        assert outcome["accepted"] is True, outcome["rejection"]
        body = outcome["state"]
        assert body["rules"]["placement"] is True
        assert [[t["id"] for t in s] for s in body["table"]] == [ids]
        assert body["table_structures"] == [structure]
        assert body["table_forms"] == [[text]]
        assert body["recent_moves"][-1]["added"][0]["structure"] == structure
        after = await _stored(sessionmaker, room)
        assert after.state.table == (tuple(ids),)
        assert [s.value for s in after.state.structures if s] == [structure]

    async def test_the_other_structure_is_refused_as_invalid_and_recorded_as_misplaced(
        self, sessionmaker: async_sessionmaker[AsyncSession], room: GameRoom
    ) -> None:
        stored = await _stored(sessionmaker, room)
        ids, structure, _ = self._option(stored)
        wrong = "tb" if structure == "lr" else "lr"
        response = await _call(
            sessionmaker,
            room.guest(_mover(stored)),
            "POST",
            f"{room.url}/plays",
            {"base_version": 0, "table": [ids], "structures": [wrong]},
        )
        assert response.status_code == 200, response.text
        outcome = response.json()
        assert outcome["accepted"] is False
        assert outcome["rejection"] == {"code": "activities/game-invalid-set", "set_index": 0}
        async with sessionmaker() as session:
            (code, proposed) = (
                await session.execute(
                    sa.select(at.activity_game_attempts.c.code, at.activity_game_attempts.c.proposed).where(
                        at.activity_game_attempts.c.game_id == stored.id
                    )
                )
            ).one()
        assert code == "activities/game-set-misplaced"
        assert proposed == [{"tiles": ids, "structure": wrong}]

    @pytest.mark.parametrize("structures", [["in"], "lr", [1]], ids=["unknown", "not-a-list", "number"])
    async def test_a_malformed_structure_is_a_validation_error(
        self, sessionmaker: async_sessionmaker[AsyncSession], room: GameRoom, structures: Any
    ) -> None:
        stored = await _stored(sessionmaker, room)
        ids, _, _ = self._option(stored)
        response = await _call(
            sessionmaker,
            room.guest(_mover(stored)),
            "POST",
            f"{room.url}/plays",
            {"base_version": 0, "table": [ids], "structures": structures},
        )
        assert response.status_code == 422
        assert (await _stored(sessionmaker, room)).state == stored.state

    async def test_a_missing_structure_costs_nothing(
        self, sessionmaker: async_sessionmaker[AsyncSession], room: GameRoom
    ) -> None:
        stored = await _stored(sessionmaker, room)
        ids, _, _ = self._option(stored)
        response = await _call(
            sessionmaker,
            room.guest(_mover(stored)),
            "POST",
            f"{room.url}/plays",
            {"base_version": 0, "table": [ids]},
        )
        assert response.status_code == 422
        assert response.json()["type"].endswith("activities/game-set-structure-invalid")
        assert (await _stored(sessionmaker, room)).state == stored.state


class TestRead:
    async def test_a_seated_guest_sees_their_own_rack_and_counts_for_the_rest(
        self, sessionmaker: async_sessionmaker[AsyncSession], room: GameRoom
    ) -> None:
        stored = await _stored(sessionmaker, room)
        viewer = stored.seats[1].subject_id
        response = await _call(sessionmaker, room.guest(viewer), "GET", room.url)
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["my_seat"] == 1
        assert [t["id"] for t in body["my_rack"]] == list(stored.state.hands[1])
        assert [s["rack_count"] for s in body["seats"]] == [5, 5, 5]
        assert body["pile_count"] == 3
        assert body["version"] == 0
        assert body["status"] == "active"
        assert body["rules"] == {
            "unit": "component",
            "min_set_size": 2,
            "max_dismantles": None,
            "max_dismantles_per_turn": None,
            "turn_seconds": 60,
            "placement": False,
        }
        others = {t for i, hand in enumerate(stored.state.hands) if i != 1 for t in hand} | set(
            stored.state.pile
        )
        assert not _shown_ids(body) & others

    async def test_no_answer_may_be_cached_since_each_holds_a_rack(
        self, sessionmaker: async_sessionmaker[AsyncSession], room: GameRoom
    ) -> None:
        stored = await _stored(sessionmaker, room)
        mover = room.guest(_mover(stored))
        read = await _call(sessionmaker, mover, "GET", room.url)
        draw = await _call(sessionmaker, mover, "POST", f"{room.url}/draws", {"base_version": 0})
        stale = await _call(sessionmaker, mover, "POST", f"{room.url}/draws", {"base_version": 0})
        assert (read.status_code, draw.status_code) == (200, 200), (read.text, draw.text)
        assert read.headers["cache-control"] == draw.headers["cache-control"] == "private, no-store"
        assert stale.status_code == 409

    async def test_the_room_creator_sees_the_public_view_and_no_rack(
        self, sessionmaker: async_sessionmaker[AsyncSession], room: GameRoom
    ) -> None:
        response = await _call(sessionmaker, room.owner, "GET", room.url)
        assert response.status_code == 200, response.text
        body = response.json()
        assert (body["my_seat"], body["my_rack"]) == (None, None)
        assert len(body["seats"]) == 3

    async def test_a_caller_with_no_way_into_the_room_is_told_there_is_no_game(
        self, sessionmaker: async_sessionmaker[AsyncSession], room: GameRoom
    ) -> None:
        """AC-7: another project's user, another room's guest, a room with no game, a room that does not exist."""
        attempts = [
            await _call(sessionmaker, room.outsider, "GET", room.url),
            await _call(
                sessionmaker, room.guest(room.stranger_guest, room=room.other_chatroom_id), "GET", room.url
            ),
            await _call(
                sessionmaker, room.owner, "GET", f"/api/chatrooms/{room.other_chatroom_id}/activity-game"
            ),
            await _call(sessionmaker, room.owner, "GET", f"/api/chatrooms/{uuid.uuid4()}/activity-game"),
        ]
        assert [r.status_code for r in attempts] == [404, 404, 404, 404]
        assert {r.json()["type"] for r in attempts} == {attempts[0].json()["type"]}
        assert not any(str(room.activation_id) in r.text or "my_rack" in r.text for r in attempts)

    async def test_an_expired_turn_is_resolved_by_a_read_and_the_room_is_told_once(
        self,
        sessionmaker: async_sessionmaker[AsyncSession],
        room: GameRoom,
        emitted: list[tuple[uuid.UUID, uuid.UUID, int]],
    ) -> None:
        stored = await _stored(sessionmaker, room)
        async with sessionmaker() as session:
            await session.execute(
                at.activity_games.update()
                .where(at.activity_games.c.activation_id == room.activation_id)
                .values(turn_deadline=sa.func.now() - sa.text("interval '5 seconds'"))
            )
            await session.commit()
        viewer = room.guest(stored.seats[2].subject_id)
        first = await _call(sessionmaker, viewer, "GET", room.url)
        again = await _call(sessionmaker, viewer, "GET", room.url)
        assert (first.json()["version"], again.json()["version"]) == (1, 1)
        assert first.json()["seat"] == 1
        assert emitted == [(room.chatroom_id, room.activation_id, 1)]
        async with sessionmaker() as session:
            moves = await GameRepository(session).list_moves(stored.id)
        assert [(m.n, m.kind, m.automatic) for m in moves] == [(1, "draw", True)]


class TestWrite:
    async def test_a_legal_play_is_accepted_and_the_room_is_told_the_version_only(
        self,
        sessionmaker: async_sessionmaker[AsyncSession],
        room: GameRoom,
        emitted: list[tuple[uuid.UUID, uuid.UUID, int]],
    ) -> None:
        stored = await _stored(sessionmaker, room)
        table = _legal_table(stored)
        response = await _call(
            sessionmaker,
            room.guest(_mover(stored)),
            "POST",
            f"{room.url}/plays",
            {"base_version": 0, "table": table},
        )
        assert response.status_code == 200, response.text
        outcome = response.json()
        assert (outcome["accepted"], outcome["rejection"]) == (True, None)
        body = outcome["state"]
        assert (body["version"], body["seat"], body["turn"]) == (1, 1, 2)
        assert body["table_forms"]
        assert all(body["table_forms"])
        assert [m["kind"] for m in body["recent_moves"]] == ["play"]
        # A component set is unordered, so it comes back in its canonical (sorted) form.
        assert [[t["id"] for t in s] for s in body["table"]] == [sorted(s) for s in table]
        assert emitted == [(room.chatroom_id, room.activation_id, 1)]
        after = await _stored(sessionmaker, room)
        assert after.state.table == tuple(tuple(sorted(s)) for s in table)

    async def test_a_draw_hands_the_tile_to_the_drawer_alone(
        self,
        sessionmaker: async_sessionmaker[AsyncSession],
        room: GameRoom,
        emitted: list[tuple[uuid.UUID, uuid.UUID, int]],
    ) -> None:
        stored = await _stored(sessionmaker, room)
        mover = _mover(stored)
        drawn = stored.state.pile[0]
        response = await _call(
            sessionmaker, room.guest(mover), "POST", f"{room.url}/draws", {"base_version": 0}
        )
        assert response.status_code == 200, response.text
        assert drawn in {t["id"] for t in response.json()["my_rack"]}
        assert response.json()["pile_count"] == 2
        next_up = (await _stored(sessionmaker, room)).seats[1].subject_id
        seen_by_next = await _call(sessionmaker, room.guest(next_up), "GET", room.url)
        assert drawn not in _shown_ids(seen_by_next.json())
        seen_by_creator = await _call(sessionmaker, room.owner, "GET", room.url)
        assert drawn not in _shown_ids(seen_by_creator.json())
        assert seen_by_creator.json()["seats"][0]["rack_count"] == 6
        assert len(emitted) == 1

    @pytest.mark.parametrize("path", ["plays", "draws"])
    async def test_only_the_player_to_move_may_act(
        self,
        sessionmaker: async_sessionmaker[AsyncSession],
        room: GameRoom,
        emitted: list[tuple[uuid.UUID, uuid.UUID, int]],
        path: str,
    ) -> None:
        stored = await _stored(sessionmaker, room)
        other = next(p.subject_id for p in stored.seats if p.subject_id != _mover(stored))
        body: dict[str, Any] = {
            "base_version": 0,
            **({"table": _legal_table(stored)} if path == "plays" else {}),
        }
        response = await _call(sessionmaker, room.guest(other), "POST", f"{room.url}/{path}", body)
        assert response.status_code == 409
        assert response.json()["type"].endswith("activities/game-not-your-turn")
        assert emitted == []
        assert (await _stored(sessionmaker, room)).state.version == 0

    async def test_a_stale_version_is_a_conflict(
        self,
        sessionmaker: async_sessionmaker[AsyncSession],
        room: GameRoom,
        emitted: list[tuple[uuid.UUID, uuid.UUID, int]],
    ) -> None:
        stored = await _stored(sessionmaker, room)
        response = await _call(
            sessionmaker, room.guest(_mover(stored)), "POST", f"{room.url}/draws", {"base_version": 7}
        )
        assert response.status_code == 409
        assert response.json()["type"].endswith("activities/game-version-conflict")
        assert emitted == []

    async def test_a_rule_broken_names_the_set_and_costs_the_turn(
        self,
        sessionmaker: async_sessionmaker[AsyncSession],
        room: GameRoom,
        emitted: list[tuple[uuid.UUID, uuid.UUID, int]],
    ) -> None:
        """AC-6 over HTTP: 200 with the rule, a penalty draw, a recorded attempt."""
        stored = await _stored(sessionmaker, room)
        seat = stored.state.seat
        rack = list(stored.state.hands[seat])
        response = await _call(
            sessionmaker,
            room.guest(_mover(stored)),
            "POST",
            f"{room.url}/plays",
            {"base_version": 0, "table": [rack[:1]]},
        )
        assert response.status_code == 200, response.text
        outcome = response.json()
        assert outcome["accepted"] is False
        assert outcome["rejection"] == {"code": "activities/game-set-too-small", "set_index": 0}
        assert (outcome["state"]["version"], outcome["state"]["seat"]) == (1, (seat + 1) % 3)
        assert outcome["state"]["recent_moves"][-1]["penalty"] is True
        assert emitted == [(room.chatroom_id, room.activation_id, 1)]
        after = await _stored(sessionmaker, room)
        assert len(after.state.hands[seat]) == len(rack) + 1
        async with sessionmaker() as session:
            counts = await GameRepository(session).move_counts(after.id)
        assert (counts.penalties, counts.refused) == (1, 1)

    async def test_a_tile_from_another_rack_is_refused_and_costs_nothing(
        self,
        sessionmaker: async_sessionmaker[AsyncSession],
        room: GameRoom,
        emitted: list[tuple[uuid.UUID, uuid.UUID, int]],
    ) -> None:
        stored = await _stored(sessionmaker, room)
        other = stored.state.hands[(stored.state.seat + 1) % 3][0]
        response = await _call(
            sessionmaker,
            room.guest(_mover(stored)),
            "POST",
            f"{room.url}/plays",
            {"base_version": 0, "table": [[other]]},
        )
        assert response.status_code == 422
        assert response.json()["type"].endswith("activities/game-tile-not-in-rack")
        assert emitted == []
        assert (await _stored(sessionmaker, room)).state == stored.state

    async def test_a_reader_with_no_seat_is_refused_a_move(
        self, sessionmaker: async_sessionmaker[AsyncSession], room: GameRoom
    ) -> None:
        response = await _call(sessionmaker, room.owner, "POST", f"{room.url}/draws", {"base_version": 0})
        assert response.status_code == 403
        assert response.json()["type"].endswith("activities/game-not-participant")

    async def test_a_caller_outside_the_room_cannot_even_try(
        self,
        sessionmaker: async_sessionmaker[AsyncSession],
        room: GameRoom,
        emitted: list[tuple[uuid.UUID, uuid.UUID, int]],
        _doubles: AsyncMock,
    ) -> None:
        stored = await _stored(sessionmaker, room)
        for principal in (room.outsider, room.guest(room.stranger_guest, room=room.other_chatroom_id)):
            for path, body in (
                ("draws", {"base_version": 0}),
                ("plays", {"base_version": 0, "table": _legal_table(stored)}),
            ):
                response = await _call(sessionmaker, principal, "POST", f"{room.url}/{path}", body)
                assert response.status_code == 404, response.text
        assert emitted == []
        # Refused before the limiter, so a stranger cannot spend anyone's budget.
        _doubles.assert_not_awaited()

    @pytest.mark.parametrize(
        "body",
        [
            {},
            {"base_version": -1},
            {"base_version": 0, "extra": 1},
            {"base_version": 0, "table": [[1, 2]]},
            {"base_version": "0"},
            {"base_version": 2**31},
            {"base_version": True},
            {"base_version": 0.0},
        ],
        ids=[
            "empty",
            "negative-version",
            "unknown-field",
            "draw-with-table",
            "string-version",
            "huge-version",
            "bool-version",
            "float-version",
        ],
    )
    async def test_a_malformed_draw_body_is_a_validation_error(
        self, sessionmaker: async_sessionmaker[AsyncSession], room: GameRoom, body: dict[str, Any]
    ) -> None:
        stored = await _stored(sessionmaker, room)
        response = await _call(sessionmaker, room.guest(_mover(stored)), "POST", f"{room.url}/draws", body)
        assert response.status_code == 422

    @pytest.mark.parametrize(
        "table",
        [
            "x",
            [[1, 2]] * 101,
            [[1] * 13],
            [[]],
            [[-1, 2]],
            [[1000, 2]],
            [[1.5, 2]],
            [[1.0, 2]],
            [["3", 2]],
            [[True, 2]],
            [["a", "b"]],
            None,
        ],
        ids=[
            "not-a-list",
            "too-many-sets",
            "set-too-long",
            "empty-set",
            "negative-id",
            "id-too-large",
            "float-id",
            "whole-float-id",
            "numeric-string-id",
            "bool-id",
            "string-id",
            "null-table",
        ],
    )
    async def test_a_malformed_or_oversized_play_is_a_validation_error_before_any_rule_runs(
        self,
        sessionmaker: async_sessionmaker[AsyncSession],
        room: GameRoom,
        emitted: list[tuple[uuid.UUID, uuid.UUID, int]],
        table: Any,
    ) -> None:
        stored = await _stored(sessionmaker, room)
        response = await _call(
            sessionmaker,
            room.guest(_mover(stored)),
            "POST",
            f"{room.url}/plays",
            {"base_version": 0, "table": table},
        )
        assert response.status_code == 422
        assert emitted == []
        assert (await _stored(sessionmaker, room)).state == stored.state

    async def test_the_write_limit_refuses_with_a_retry_hint_and_changes_nothing(
        self,
        sessionmaker: async_sessionmaker[AsyncSession],
        room: GameRoom,
        emitted: list[tuple[uuid.UUID, uuid.UUID, int]],
        _doubles: AsyncMock,
    ) -> None:
        stored = await _stored(sessionmaker, room)
        mover = _mover(stored)
        _doubles.return_value = SimpleNamespace(allowed=False, retry_after_seconds=7)
        response = await _call(
            sessionmaker, room.guest(mover), "POST", f"{room.url}/draws", {"base_version": 0}
        )
        assert response.status_code == 429
        assert response.headers["retry-after"] == "7"
        assert emitted == []
        assert (await _stored(sessionmaker, room)).state.version == 0
        # The budget is per caller.
        assert _doubles.await_args.kwargs["key"] == f"rl:activity-game:{mover}"

    async def test_a_finished_game_takes_no_more_moves_and_still_reads(
        self, sessionmaker: async_sessionmaker[AsyncSession], room: GameRoom
    ) -> None:
        stored = await _stored(sessionmaker, room)
        async with sessionmaker() as session:
            await session.execute(
                at.activity_games.update()
                .where(at.activity_games.c.activation_id == room.activation_id)
                .values(status="finished", end_reason="ended")
            )
            await session.commit()
        response = await _call(
            sessionmaker, room.guest(_mover(stored)), "POST", f"{room.url}/draws", {"base_version": 0}
        )
        assert response.status_code == 409
        read = await _call(sessionmaker, room.guest(_mover(stored)), "GET", room.url)
        assert read.status_code == 200
        assert read.json()["status"] == "finished"


class TestAWholeRound:
    """AC-17: three guests play a round from the first turn to its end through the routes."""

    async def test_three_guests_play_until_the_game_ends_and_every_turn_is_recorded(
        self, sessionmaker: async_sessionmaker[AsyncSession], room: GameRoom
    ) -> None:
        movers: set[uuid.UUID] = set()
        turns = 0
        while turns < 80:
            stored = await _stored(sessionmaker, room)
            if not stored.state.active:
                break
            mover = room.guest(_mover(stored))
            movers.add(mover.user_id)
            version = stored.state.version
            table = _table_or_none(stored)
            if table is not None:
                response = await _call(
                    sessionmaker,
                    mover,
                    "POST",
                    f"{room.url}/plays",
                    {"base_version": version, "table": table},
                )
            else:
                response = await _call(
                    sessionmaker, mover, "POST", f"{room.url}/draws", {"base_version": version}
                )
            assert response.status_code == 200, response.text
            body = response.json()
            state = body.get("state", body)
            assert state["version"] == version + 1
            assert body.get("accepted", True) is True
            turns += 1

        final = await _stored(sessionmaker, room)
        assert not final.state.active, "the round did not end within 80 turns"
        assert final.state.end_reason is not None
        assert final.state.end_reason.value in {"all_racks_empty", "stalled"}
        assert movers == set(room.guests)
        assert final.state.version == turns

        moves = await _moves(sessionmaker, final.id)
        assert len(moves) == turns
        submissions = await _submissions(sessionmaker, room)
        assert len(submissions) == turns
        assert all(r.is_valid and r.validation_status == "validated" for r in submissions)
        assert {r.producer_user_id for r in submissions} == set(room.guests)

        for guest in room.guests:
            read = await _call(sessionmaker, room.guest(guest), "GET", room.url)
            assert read.status_code == 200
            assert read.json()["status"] == "finished"
            summary = read.json()["summary"]
            assert summary["turns"] == turns
            assert summary["plays"] + summary["draws"] + summary["passes"] + summary["penalties"] == turns
            assert summary["tiles_left"] == sum(len(h) for h in final.state.hands)


class TestNothingPrivateLeaves:
    """AC-9. After a draw and a play, scan every place a rack could surface.

    The broadcast is pinned by its own unit test, where the payload can be read; here
    it is a double."""

    async def test_no_unplayed_tile_value_appears_in_responses_audit_or_the_move_log(
        self,
        sessionmaker: async_sessionmaker[AsyncSession],
        room: GameRoom,
        emitted: list[tuple[uuid.UUID, uuid.UUID, int]],
    ) -> None:
        first = await _stored(sessionmaker, room)
        draw_response = await _call(
            sessionmaker, room.guest(_mover(first)), "POST", f"{room.url}/draws", {"base_version": 0}
        )
        assert draw_response.status_code == 200, draw_response.text
        second = await _stored(sessionmaker, room)
        play_response = await _call(
            sessionmaker,
            room.guest(_mover(second)),
            "POST",
            f"{room.url}/plays",
            {"base_version": 1, "table": _legal_table(second)},
        )
        assert play_response.status_code == 200, play_response.text
        final = await _stored(sessionmaker, room)

        # Tile values held privately by somebody, that appear nowhere public.
        state = final.state
        public_values = {state.tiles[t] for s in state.table for t in s}
        private_by_seat = [{state.tiles[t] for t in hand} for hand in state.hands]
        everyone_private = set().union(*private_by_seat) | {state.tiles[t] for t in state.pile}

        transcripts: list[tuple[str, str]] = []
        for principal in [room.owner, *[room.guest(g) for g in room.guests]]:
            transcripts.append(("get", (await _call(sessionmaker, principal, "GET", room.url)).text))
        transcripts.append(("play", play_response.text))
        transcripts.append(("draw", draw_response.text))
        async with sessionmaker() as session:
            audit_rows = (
                (
                    await session.execute(
                        sa.text("SELECT metadata::text FROM audit_logs WHERE resource_id = :a"),
                        {"a": room.activation_id},
                    )
                )
                .scalars()
                .all()
            )
            move_rows = (
                (
                    await session.execute(
                        sa.text("SELECT row_to_json(m)::text FROM activity_game_moves m WHERE game_id = :g"),
                        {"g": final.id},
                    )
                )
                .scalars()
                .all()
            )
            submission_rows = (
                (
                    await session.execute(
                        sa.text(
                            "SELECT row_to_json(s)::text FROM activity_submissions s WHERE chatroom_id = :c"
                        ),
                        {"c": room.chatroom_id},
                    )
                )
                .scalars()
                .all()
            )
        assert len(submission_rows) == 2, "a draw and a play each left a submission to scan"
        transcripts += [("audit", row) for row in audit_rows] + [("moves", row) for row in move_rows]
        transcripts += [("submissions", row) for row in submission_rows]

        # What an agent is told, and what a researcher downloads.
        async with sessionmaker() as session:
            state_block = await ActivityContextProvider(session).state(chatroom_id=room.chatroom_id)
            facade = ActivitiesFacade(session)
            exported_games = await facade.list_games_for_research_export(chatroom_ids=[room.chatroom_id])
            exported_submissions = await facade.list_submissions_for_research_export(
                chatroom_ids=[room.chatroom_id]
            )
        assert "Sets on the table (1):" in state_block, "the state block did not show the game"
        files = ResearchExportBuilder().build_files(
            workspace_id=uuid.uuid4(),
            room_count=1,
            submissions=[],
            observations=[],
            messages=[],
            agent_key_map={},
            games=[
                GameRow(
                    **{name: getattr(g, name) for name in GameRow.__dataclass_fields__ if name != "moves"},
                    moves=tuple(
                        GameMoveRow(**{n: getattr(m, n) for n in GameMoveRow.__dataclass_fields__})
                        for m in g.moves
                    ),
                )
                for g in exported_games
            ],
        )
        assert len(files["game_moves.csv"].splitlines()) == 3, "a draw and a play are the two rows exported"
        transcripts += [
            ("state block", state_block),
            ("export", files["game_summary.csv"] + files["game_moves.csv"]),
            ("export submissions", repr(exported_submissions)),
        ]

        # Hands are open to the room ([R30.52]): every reader is shown every seat's tiles,
        # and nobody is shown the pile.
        rack_values = set().union(*private_by_seat)
        pile_only = {state.tiles[t] for t in state.pile} - rack_values - public_values
        assert pile_only, "the scan would be vacuous: every pile value is also on a rack or the table"
        expected_hands = [sorted(state.tiles[t] for t in hand) for hand in state.hands]
        for principal in [room.owner, *[room.guest(g) for g in room.guests]]:
            body = (await _call(sessionmaker, principal, "GET", room.url)).json()
            assert [sorted(t["value"] for t in seat["tiles"]) for seat in body["seats"]] == expected_hands
            assert not [v for v in pile_only if v in json.dumps(body, ensure_ascii=False)], (
                "a participant read showed the pile"
            )

        # Agents are shown every rack too ([R30.58] Q-6), but never the pile.
        assert not [v for v in pile_only if v in state_block], "the agent state block showed the pile"

        non_viewer = [
            (name, text)
            for name, text in transcripts
            if name in {"audit", "moves", "submissions", "export", "export submissions"}
        ]
        assert non_viewer
        for name, text in non_viewer:
            leaked = [v for v in everyone_private - public_values if v in text]
            assert not leaked, f"{name} carries private tile values {leaked}"

        draw_rows = [json.loads(r) for r in move_rows if json.loads(r)["kind"] == "draw"]
        assert draw_rows
        assert all(r["added"] == [] and r["removed"] == [] and r["placed"] == 0 for r in draw_rows)


async def _moves(sessionmaker: async_sessionmaker[AsyncSession], game_id: uuid.UUID) -> list[Move]:
    async with sessionmaker() as session:
        stored = await GameRepository(session).list_moves(game_id)
    return [
        Move(
            kind=MoveKind(m.kind),
            seat=m.seat,
            turn=m.turn,
            automatic=m.automatic,
            added=m.added,
            removed=m.removed,
            placed=m.placed,
        )
        for m in stored
    ]


def _a_move() -> Move:
    return Move(kind=MoveKind.PLAY, seat=0, turn=1, automatic=False, added=((1, 2),), placed=2)


async def _submissions(sessionmaker: async_sessionmaker[AsyncSession], room: GameRoom) -> list[sa.Row[Any]]:
    async with sessionmaker() as session:
        return list(
            (
                await session.execute(
                    sa.select(
                        at.activity_submissions.c.session_id,
                        at.activity_submissions.c.attempt_no,
                        at.activity_submissions.c.payload,
                        at.activity_submissions.c.validation_status,
                        at.activity_submissions.c.is_valid,
                        at.activity_submissions.c.judge_status,
                        at.activity_submissions.c.producer_user_id,
                        at.activity_submissions.c.producer_kind,
                        at.activity_submissions.c.agent_digest,
                        at.activity_submissions.c.type_version,
                    )
                    .where(at.activity_submissions.c.chatroom_id == room.chatroom_id)
                    .order_by(at.activity_submissions.c.created_at, at.activity_submissions.c.attempt_no)
                )
            ).all()
        )


class TestTurnSubmissions:
    """AC-11: a committed turn is one valid submission in the actor's session."""

    async def test_each_committed_turn_is_one_valid_submission_in_the_actors_session(
        self, sessionmaker: async_sessionmaker[AsyncSession], room: GameRoom
    ) -> None:
        first = await _stored(sessionmaker, room)
        mover = _mover(first)
        draw = await _call(sessionmaker, room.guest(mover), "POST", f"{room.url}/draws", {"base_version": 0})
        assert draw.status_code == 200, draw.text
        second = await _stored(sessionmaker, room)
        player = _mover(second)
        play = await _call(
            sessionmaker,
            room.guest(player),
            "POST",
            f"{room.url}/plays",
            {"base_version": 1, "table": _legal_table(second)},
        )
        assert play.status_code == 200, play.text

        rows = await _submissions(sessionmaker, room)
        assert [r.payload["action"] for r in rows] == ["draw", "play"]
        assert [r.payload["turn"] for r in rows] == [1, 2]
        assert [r.producer_user_id for r in rows] == [mover, player]
        assert {r.producer_kind for r in rows} == {"guest"}
        assert [r.session_id for r in rows] == [
            first.seats[first.state.seat].session_id,
            second.seats[second.state.seat].session_id,
        ]
        assert all(r.validation_status == "validated" and r.is_valid is True for r in rows)
        assert all(r.judge_status is None for r in rows)
        assert all(r.attempt_no == 1 for r in rows)
        assert rows[1].payload == build_turn_payload((await _moves(sessionmaker, second.id))[-1])
        assert rows[1].agent_digest.startswith("turn 2: play")

    async def test_the_dashboard_valid_count_rises_with_each_turn(
        self, sessionmaker: async_sessionmaker[AsyncSession], room: GameRoom
    ) -> None:
        async def valid_count() -> int:
            async with sessionmaker() as session:
                aggregates = await ActivitySubmissionRepository(session).round_aggregates(
                    activation_ids=[room.activation_id]
                )
            return aggregates[0].valid_count if aggregates else 0

        assert await valid_count() == 0
        for version in range(2):
            stored = await _stored(sessionmaker, room)
            response = await _call(
                sessionmaker,
                room.guest(_mover(stored)),
                "POST",
                f"{room.url}/draws",
                {"base_version": version},
            )
            assert response.status_code == 200, response.text
            assert await valid_count() == version + 1

    async def test_a_seats_second_turn_takes_the_next_attempt_number(
        self, sessionmaker: async_sessionmaker[AsyncSession], room: GameRoom
    ) -> None:
        for version in range(4):
            stored = await _stored(sessionmaker, room)
            response = await _call(
                sessionmaker,
                room.guest(_mover(stored)),
                "POST",
                f"{room.url}/draws",
                {"base_version": version},
            )
            assert response.status_code == 200, response.text
        rows = await _submissions(sessionmaker, room)
        by_session: dict[uuid.UUID, list[int]] = {}
        for row in rows:
            by_session.setdefault(row.session_id, []).append(row.attempt_no)
        assert sorted(by_session.values()) == [[1], [1], [1, 2]]
        # The pile held three tiles, so the fourth draw found it empty and is a pass.
        assert [r.payload["action"] for r in rows] == ["draw", "draw", "draw", "pass"]

    async def test_a_turn_writes_no_room_message(
        self, sessionmaker: async_sessionmaker[AsyncSession], room: GameRoom
    ) -> None:
        async def messages() -> int:
            async with sessionmaker() as session:
                return int(
                    (
                        await session.execute(
                            sa.select(sa.func.count())
                            .select_from(ct.messages)
                            .where(ct.messages.c.chatroom_id == room.chatroom_id)
                        )
                    ).scalar_one()
                )

        before = await messages()
        stored = await _stored(sessionmaker, room)
        response = await _call(
            sessionmaker, room.guest(_mover(stored)), "POST", f"{room.url}/draws", {"base_version": 0}
        )
        assert response.status_code == 200, response.text
        assert await messages() == before

    async def test_a_rejected_move_leaves_no_submission(
        self, sessionmaker: async_sessionmaker[AsyncSession], room: GameRoom
    ) -> None:
        stored = await _stored(sessionmaker, room)
        response = await _call(
            sessionmaker, room.guest(_mover(stored)), "POST", f"{room.url}/draws", {"base_version": 7}
        )
        assert response.status_code == 409
        assert await _submissions(sessionmaker, room) == []

    async def test_an_expired_turn_is_recorded_for_the_seat_whose_clock_ran_out(
        self, sessionmaker: async_sessionmaker[AsyncSession], room: GameRoom
    ) -> None:
        stored = await _stored(sessionmaker, room)
        late = stored.state.turn_deadline + dt.timedelta(seconds=5)
        with patch.object(game_service, "now", return_value=late):
            response = await _call(sessionmaker, room.owner, "GET", room.url)
        assert response.status_code == 200, response.text
        assert response.json()["version"] == 1
        (row,) = await _submissions(sessionmaker, room)
        assert row.session_id == stored.seats[stored.state.seat].session_id
        assert row.producer_user_id == _mover(stored)
        assert row.payload["automatic"] is True
        assert row.is_valid is True

    async def test_a_participant_cannot_submit_a_turn_by_hand(
        self, sessionmaker: async_sessionmaker[AsyncSession], room: GameRoom
    ) -> None:
        stored = await _stored(sessionmaker, room)
        async with sessionmaker() as session:
            activity_type = await ActivityTypeRepository(session).get(
                (await ActivationRepository(session).get(room.activation_id)).activity_type_id  # type: ignore[union-attr]
            )
            assert activity_type is not None
            with pytest.raises(GameSubmissionRefused):
                await SubmissionService(session, activation_repo=ActivationRepository(session)).submit(
                    project_id=room.project_id,
                    activity_type_id=activity_type.id,
                    chatroom_id=room.chatroom_id,
                    producer_user_id=_mover(stored),
                    subject_user_id=_mover(stored),
                    caller_user_id=_mover(stored),
                    payload=build_turn_payload(_a_move()),
                    actor_user_id=_mover(stored),
                    actor_ip=None,
                    producer_is_guest=True,
                )
        assert await _submissions(sessionmaker, room) == []


class _MemoryStaging:
    stored: ClassVar[dict[uuid.UUID, Any]] = {}

    async def put(self, game_id: uuid.UUID, staging: Any, *, turn_seconds: int) -> bool:
        self.stored[game_id] = staging
        return True

    async def get(self, game_id: uuid.UUID) -> Any:
        return self.stored.get(game_id)


class TestStagingRoute:
    """AC-7: only the mover's own or table tiles, ids-only broadcast, faces on read."""

    @pytest.fixture(autouse=True)
    def _memory(self) -> Any:
        _MemoryStaging.stored = {}
        staged: list[tuple[uuid.UUID, uuid.UUID, int]] = []

        async def _emit(chatroom_id: uuid.UUID, activation_id: uuid.UUID, version: int) -> None:
            staged.append((chatroom_id, activation_id, version))

        with (
            patch.object(game_service, "GameStagingStore", new=_MemoryStaging),
            patch.object(game_routes, "dispatch_game_staged", new=_emit),
        ):
            yield staged

    async def test_the_mover_stages_and_every_reader_sees_it_with_faces(
        self, sessionmaker: async_sessionmaker[AsyncSession], room: GameRoom, _memory: Any
    ) -> None:
        stored = await _stored(sessionmaker, room)
        tile = stored.state.hands[stored.state.seat][0]
        response = await _call(
            sessionmaker,
            room.guest(_mover(stored)),
            "PUT",
            f"{room.url}/staging",
            {"base_version": 0, "sets": [[tile]], "loose": []},
        )
        assert response.status_code == 204, response.text
        assert _memory == [(room.chatroom_id, room.activation_id, 0)]
        other = room.guest(stored.seats[(stored.state.seat + 1) % 3].subject_id)
        for reader in (other, room.owner):
            body = (await _call(sessionmaker, reader, "GET", room.url)).json()
            assert body["staging"] == {
                "seat": stored.state.seat,
                "sets": [[{"id": tile, "value": stored.state.tiles[tile]}]],
                "loose": [],
                # A game that does not judge placement shows no structures.
                "structures": [],
            }
        hidden = {t for hand in stored.state.hands for t in hand} - {tile}
        assert not _shown_ids((await _call(sessionmaker, room.owner, "GET", room.url)).json()) & hidden

    async def test_what_the_room_may_not_be_shown_is_refused(
        self, sessionmaker: async_sessionmaker[AsyncSession], room: GameRoom, _memory: Any
    ) -> None:
        stored = await _stored(sessionmaker, room)
        mover = room.guest(_mover(stored))
        waiting = room.guest(stored.seats[(stored.state.seat + 1) % 3].subject_id)
        others = stored.state.hands[(stored.state.seat + 1) % 3]
        own = stored.state.hands[stored.state.seat]
        cases = [
            (waiting, {"base_version": 0, "sets": [[others[0]]], "loose": []}, 409),
            (mover, {"base_version": 3, "sets": [], "loose": []}, 409),
            (mover, {"base_version": 0, "sets": [[others[0]]], "loose": []}, 422),
            (mover, {"base_version": 0, "sets": [[own[0]]], "loose": [own[0]]}, 422),
            (mover, {"base_version": 0, "sets": [], "loose": [], "x": 1}, 422),
            (room.owner, {"base_version": 0, "sets": [], "loose": []}, 403),
            (room.outsider, {"base_version": 0, "sets": [], "loose": []}, 404),
        ]
        for principal, body, expected in cases:
            response = await _call(sessionmaker, principal, "PUT", f"{room.url}/staging", body)
            assert response.status_code == expected, (body, response.text)
        assert _memory == []
        assert _MemoryStaging.stored == {}

    async def test_staging_has_its_own_rate_budget(
        self, sessionmaker: async_sessionmaker[AsyncSession], room: GameRoom, _doubles: AsyncMock
    ) -> None:
        stored = await _stored(sessionmaker, room)
        mover = _mover(stored)
        await _call(
            sessionmaker,
            room.guest(mover),
            "PUT",
            f"{room.url}/staging",
            {"base_version": 0, "sets": [], "loose": []},
        )
        assert _doubles.await_args.kwargs["key"] == f"rl:activity-game-staging:{mover}"


class TestAgentSeat:
    """Phase 4 ([R30.58]): an agent holds a seat, plays through the facade, and is no student.

    AC-3, AC-4 and AC-10 of docs/tasks/2026-12-28-chinese-rummy-phase4-agent-seats.
    """

    _AGENT: ClassVar[uuid.UUID] = uuid.uuid4()

    @pytest.fixture
    def room_config(self) -> dict[str, Any]:
        return {**_CONFIG, "agent_seats": True}

    @pytest.fixture
    def seated_agent(self) -> uuid.UUID | None:
        return self._AGENT

    async def test_the_agent_takes_the_last_seat_as_an_agent_subject(
        self, sessionmaker: async_sessionmaker[AsyncSession], room: GameRoom
    ) -> None:
        stored = await _stored(sessionmaker, room)
        # The seed shuffles seat order, so the agent may sit anywhere.
        assert sorted(s.subject_id for s in stored.seats) == sorted([*room.guests[:2], self._AGENT])
        assert {s.subject_id: s.is_agent for s in stored.seats} == {
            room.guests[0]: False,
            room.guests[1]: False,
            self._AGENT: True,
        }
        async with sessionmaker() as session:
            kinds = (
                (
                    await session.execute(
                        sa.select(at.activity_sessions.c.subject_kind).where(
                            at.activity_sessions.c.activation_id == room.activation_id,
                            at.activity_sessions.c.subject_user_id == self._AGENT,
                        )
                    )
                )
                .scalars()
                .all()
            )
        assert kinds == ["agent"]

        response = await _call(sessionmaker, room.guest(room.guests[0]), "GET", room.url)
        assert response.status_code == 200, response.text
        assert [seat["is_agent"] for seat in response.json()["seats"]] == [s.is_agent for s in stored.seats]

    async def test_the_agents_turn_is_due_and_its_move_is_recorded_as_the_agents(
        self, sessionmaker: async_sessionmaker[AsyncSession], room: GameRoom
    ) -> None:
        # Seat order is shuffled, so play until both people have moved and the turn is
        # the agent's again; an agent move before that goes through the facade too.
        version, human_draws, agent_draws = 0, 0, 0
        while True:
            stored = await _stored(sessionmaker, room)
            mover = _mover(stored)
            if mover == self._AGENT:
                async with sessionmaker() as session:
                    due = await ActivitiesFacade(session).game_turn_due(room.chatroom_id)
                    assert due is not None
                    assert due.agent_id == self._AGENT
                    assert due.version == version
                    if human_draws >= 2:
                        break
                    await ActivitiesFacade(session).draw_game(
                        chatroom_id=room.chatroom_id, subject_id=self._AGENT, base_version=version
                    )
                    await session.commit()
                agent_draws += 1
            else:
                response = await _call(
                    sessionmaker, room.guest(mover), "POST", f"{room.url}/draws", {"base_version": version}
                )
                assert response.status_code == 200, response.text
                async with sessionmaker() as session:
                    due = await ActivitiesFacade(session).game_turn_due(room.chatroom_id)
                # Due exactly when the turn has passed to the agent.
                assert (due is not None) == (_mover(await _stored(sessionmaker, room)) == self._AGENT)
                human_draws += 1
            version += 1

        async with sessionmaker() as session:
            await ActivitiesFacade(session).draw_game(
                chatroom_id=room.chatroom_id, subject_id=self._AGENT, base_version=version
            )
            await session.commit()
        agent_draws += 1

        rows = await _submissions(sessionmaker, room)
        kinds = sorted(r.producer_kind for r in rows)
        assert kinds == sorted(["guest"] * human_draws + ["agent"] * agent_draws)
        assert {r.producer_user_id for r in rows if r.producer_kind == "agent"} == {self._AGENT}
        async with sessionmaker() as session:
            assert await ActivitiesFacade(session).game_turn_due(room.chatroom_id) is None
            aggregates = await ActivitySubmissionRepository(session).round_aggregates(
                activation_ids=[room.activation_id]
            )
            subjects = await ActivitiesFacade(session).round_session_subjects(
                activation_ids=[room.activation_id]
            )
            buckets = await ActivitySubmissionRepository(session).timeseries_for_rooms(
                chatroom_ids=[room.chatroom_id],
                since=dt.datetime.now(dt.UTC) - dt.timedelta(hours=1),
                bucket_seconds=3600,
            )
            completed, in_progress = await ActivitySessionRepository(session).count_for_activation(
                room.activation_id
            )
            counted, attempts, _truncated = await ActivitySubmissionRepository(session).attempt_summary_rows(
                chatroom_id=room.chatroom_id, activity_type_id=None, limit=50
            )
        assert aggregates[0].valid_count == human_draws
        assert sum(b.count for b in buckets) == human_draws
        assert {s.subject_id for s in subjects[room.activation_id]} == set(room.guests[:2])
        # The agent's seat is no participant in the class progress or attempt tables.
        assert completed + in_progress == 2
        assert counted == human_draws
        assert len(attempts) == 2

    async def test_the_agent_view_shows_every_hand(
        self, sessionmaker: async_sessionmaker[AsyncSession], room: GameRoom
    ) -> None:
        stored = await _stored(sessionmaker, room)
        async with sessionmaker() as session:
            state = await ActivitiesFacade(session).room_activity_state(room.chatroom_id)
        assert state.game is not None
        assert state.game.agent_seats == frozenset({self._AGENT})
        assert [len(hand) for hand in state.game.hands] == [len(h) for h in stored.state.hands]
        assert {tile_id for hand in state.game.hands for tile_id, _face in hand} == {
            t for h in stored.state.hands for t in h
        }
