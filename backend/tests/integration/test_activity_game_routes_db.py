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

import json
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, patch

import httpx
import pytest
import sqlalchemy as sa
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.api.v1 import activity_games as game_routes
from contexts.activities.application import game_service
from contexts.activities.application.game_lexicons import configure_lexicon_directory
from contexts.activities.application.game_service import GameService
from contexts.activities.application.platform_events import PlatformActivityEvents
from contexts.activities.domain.game import parse_game_config, playable_entries
from contexts.activities.domain.models import ValidatorKind
from contexts.activities.infrastructure import tables as at
from contexts.activities.infrastructure.lexicon_pack import load_lexicon_pack
from contexts.activities.infrastructure.repositories.activation_repo import ActivationRepository
from contexts.activities.infrastructure.repositories.game_repo import GameRepository, StoredGame
from contexts.activities.infrastructure.repositories.type_repo import ActivityTypeRepository
from contexts.activities.interfaces.error_mapping import register as register_activities_errors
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
async def room(
    sessionmaker: async_sessionmaker[AsyncSession],
    project: tuple[uuid.UUID, uuid.UUID],
) -> AsyncIterator[GameRoom]:
    project_id, owner_id = project
    outsider_id = uuid.uuid4()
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
                payload_schema={"type": "object"},
                validator_kind=ValidatorKind.IN_PROCESS,
                validator_config={"validator_id": "filled_count", "min_filled": 1},
                retention_days=None,
                expose_payload_to_agent=True,
                echo_includes_content=False,
                game_config=parse_game_config(_CONFIG).to_dict(),
            )
            activation_id = await ActivationRepository(session).create_active(
                chatroom_id=chatroom_id, activity_type_id=type_id, started_by_user_id=owner_id
            )
            assert activation_id is not None
            activation = await ActivationRepository(session).get(activation_id)
            activity_type = await ActivityTypeRepository(session).get(type_id)
            assert activation is not None
            assert activity_type is not None
            with (
                patch.object(
                    PlatformActivityEvents,
                    "connected_participants",
                    new=AsyncMock(return_value=frozenset(guests)),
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

    allowed = AsyncMock(return_value=SimpleNamespace(allowed=True, retry_after_seconds=0))
    with (
        patch.object(game_routes, "check_raw", new=allowed),
        patch.object(game_routes, "dispatch_game_updated", new=_emit),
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


def _legal_table(stored: StoredGame) -> list[list[int]]:
    """The table plus one set the player to move can build from their own rack."""
    state = stored.state
    lexicon = load_lexicon_pack(_FIXTURES, "fixture")
    rack = list(state.hands[state.seat])
    options = playable_entries(lexicon, state.rules, [state.tiles[t] for t in rack])
    assert options
    free = list(rack)
    ids: list[int] = []
    for part in options[0].parts:
        tile = next(t for t in free if lexicon.canonical(state.tiles[t]) == lexicon.canonical(part))
        free.remove(tile)
        ids.append(tile)
    return [*[list(s) for s in state.table], ids]


def _shown_ids(body: dict[str, Any]) -> set[int]:
    shown = {t["id"] for s in body["table"] for t in s}
    shown |= {t["id"] for t in body["my_rack"] or []}
    return shown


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
            "turn_seconds": 60,
        }
        others = {t for i, hand in enumerate(stored.state.hands) if i != 1 for t in hand} | set(
            stored.state.pile
        )
        assert not _shown_ids(body) & others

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
        body = response.json()
        assert (body["version"], body["seat"], body["turn"]) == (1, 1, 2)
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

    async def test_a_rejected_set_names_which_set_and_changes_nothing(
        self,
        sessionmaker: async_sessionmaker[AsyncSession],
        room: GameRoom,
        emitted: list[tuple[uuid.UUID, uuid.UUID, int]],
    ) -> None:
        stored = await _stored(sessionmaker, room)
        rack = list(stored.state.hands[stored.state.seat])
        response = await _call(
            sessionmaker,
            room.guest(_mover(stored)),
            "POST",
            f"{room.url}/plays",
            {"base_version": 0, "table": [rack[:1]]},
        )
        assert response.status_code == 422
        assert response.json()["type"].endswith("activities/game-set-too-small")
        assert response.json()["set_index"] == 0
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
        transcripts += [("audit", row) for row in audit_rows] + [("moves", row) for row in move_rows]

        # Each viewer's own rack may appear in that viewer's response, so a value is only
        # checkable against a transcript it could not legitimately appear in.
        for guest_id in room.guests:
            viewer_seat = next(i for i, p in enumerate(final.seats) if p.subject_id == guest_id)
            body = (await _call(sessionmaker, room.guest(guest_id), "GET", room.url)).text
            foreign = set().union(*(v for i, v in enumerate(private_by_seat) if i != viewer_seat))
            foreign |= {state.tiles[t] for t in state.pile}
            foreign -= private_by_seat[viewer_seat] | public_values
            assert foreign, "the scan would be vacuous: every private value is also visible to this viewer"
            assert not [v for v in foreign if v in body], (
                f"seat {viewer_seat} was shown another rack or the pile"
            )

        non_viewer = [(name, text) for name, text in transcripts if name in {"audit", "moves"}]
        assert non_viewer
        for name, text in non_viewer:
            leaked = [v for v in everyone_private - public_values if v in text]
            assert not leaked, f"{name} carries private tile values {leaked}"

        # The creator holds no rack, so nothing private may be in their view at all.
        creator_body = transcripts[0][1]
        assert not [v for v in everyone_private - public_values if v in creator_body]

        draw_rows = [json.loads(r) for r in move_rows if json.loads(r)["kind"] == "draw"]
        assert draw_rows
        assert all(r["added"] == [] and r["removed"] == [] and r["placed"] == 0 for r in draw_rows)
