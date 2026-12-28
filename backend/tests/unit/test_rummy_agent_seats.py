"""Chinese Rummy phase 4: agent seats ([R30.58]).

Spec: docs/tasks/2026-12-28-chinese-rummy-phase4-agent-seats/spec.md.
"""

from __future__ import annotations

import datetime as dt
import uuid
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import AsyncMock

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from contexts.activities.domain.game import parse_game_config
from contexts.activities.domain.game.errors import (
    GameConfigInvalid,
    GameVersionConflict,
    SetTooSmall,
    TableTileRemoved,
)
from contexts.activities.domain.models import GameTurnDue
from contexts.agents.application.runtime import game_tools
from contexts.agents.application.runtime.collaboration_tools import render_review_block
from contexts.agents.application.runtime.game_tools import (
    DRAW_TOOL,
    PLAY_TOOL,
    GameSeat,
    build_game_tools,
    describe_proposal,
    resolve_game_seat,
)
from contexts.agents.domain.models import Agent
from contexts.conversation.application.access import RoomAccess
from contexts.conversation.application.chatroom_service import ChatroomService
from contexts.conversation.domain.models import ChatroomAgentRole, PeerReplyReview
from shared_kernel.auth.permissions import Role

_DB = cast(AsyncSession, object())

_BASE: dict[str, object] = {
    "unit": "component",
    "min_set_size": 2,
    "turn_seconds": 60,
    "lexicon": "components",
}


class TestConfig:
    """AC-1."""

    def test_agent_seats_are_off_unless_set_and_stored_only_when_on(self) -> None:
        assert parse_game_config(_BASE).agent_seats is False
        assert "agent_seats" not in parse_game_config(_BASE).to_dict()
        assert "agent_seats" not in parse_game_config({**_BASE, "agent_seats": False}).to_dict()
        on = parse_game_config({**_BASE, "agent_seats": True})
        assert on.agent_seats is True
        assert on.to_dict()["agent_seats"] is True
        assert parse_game_config(on.to_dict()) == on

    def test_agent_seats_apply_to_word_games_too(self) -> None:
        words = {**_BASE, "unit": "character", "agent_seats": True}
        assert parse_game_config(words).agent_seats is True

    @pytest.mark.parametrize("value", [1, "yes", None])
    def test_agent_seats_must_be_a_boolean(self, value: object) -> None:
        with pytest.raises(GameConfigInvalid, match="agent_seats"):
            parse_game_config({**_BASE, "agent_seats": value})


# --- The seated agent's tools (AC-6, AC-7, AC-8) ------------------------------

_ROOM = uuid.uuid4()
_ACT = uuid.uuid4()
_AGENT = uuid.uuid4()


class _Facade:
    """Stands in for ``ActivitiesFacade``: the turn is the agent's at ``version``."""

    def __init__(
        self, *, holder: uuid.UUID | None = _AGENT, version: int = 7, raises: Exception | None = None
    ) -> None:
        self.holder = holder
        self.version = version
        self.raises = raises
        self.plays: list[dict[str, Any]] = []
        self.draws: list[dict[str, Any]] = []
        self.rejection: Any = None

    def __call__(self, _db: object) -> _Facade:
        return self

    async def game_turn_due(self, chatroom_id: uuid.UUID) -> GameTurnDue | None:
        if self.holder is None:
            return None
        return GameTurnDue(
            chatroom_id=chatroom_id,
            activation_id=_ACT,
            version=self.version,
            turn=3,
            agent_id=self.holder,
            turn_deadline=dt.datetime.now(dt.UTC) + dt.timedelta(seconds=60),
            placement=True,
        )

    async def play_game(self, **kwargs: Any) -> Any:
        if self.raises is not None:
            raise self.raises
        self.plays.append(kwargs)
        view = SimpleNamespace(activation_id=_ACT, version=self.version + 1)
        return SimpleNamespace(view=view, rejection=self.rejection)

    async def draw_game(self, **kwargs: Any) -> Any:
        if self.raises is not None:
            raise self.raises
        self.draws.append(kwargs)
        return SimpleNamespace(activation_id=_ACT, version=self.version + 1)


@pytest.fixture
def facade(monkeypatch: pytest.MonkeyPatch) -> _Facade:
    fake = _Facade()
    monkeypatch.setattr("contexts.activities.interfaces.facade.ActivitiesFacade", fake)

    async def _no_audit(*_a: Any, **_k: Any) -> None:
        return None

    monkeypatch.setattr(game_tools, "_audit", _no_audit)
    return fake


def _tools(
    *, propose_only: bool = False, placement: bool = True
) -> tuple[dict[str, Any], list[dict[str, Any]], dict[str, Any]]:
    moves: list[dict[str, Any]] = []
    proposal: dict[str, Any] = {}
    tools = build_game_tools(
        _DB,
        agent=cast(Agent, SimpleNamespace(id=_AGENT)),
        seat=GameSeat(chatroom_id=_ROOM, agent_id=_AGENT, placement=placement),
        propose_only=propose_only,
        move_sink=moves,
        proposal_sink=proposal,
    )
    return {t.name: t for t in tools}, moves, proposal


class TestSeatResolution:
    async def test_only_the_agent_holding_the_turn_gets_a_seat(self, facade: _Facade) -> None:
        seat = await resolve_game_seat(_DB, chatroom_id=_ROOM, agent_id=_AGENT)
        assert seat == GameSeat(chatroom_id=_ROOM, agent_id=_AGENT, placement=True)
        other = await resolve_game_seat(_DB, chatroom_id=_ROOM, agent_id=uuid.uuid4())
        assert other is None
        assert await resolve_game_seat(_DB, chatroom_id=None, agent_id=_AGENT) is None

    async def test_a_human_turn_offers_no_seat(self, facade: _Facade) -> None:
        facade.holder = None
        assert await resolve_game_seat(_DB, chatroom_id=_ROOM, agent_id=_AGENT) is None


class TestDirectMove:
    async def test_play_reaches_the_game_at_the_current_version_and_queues_the_broadcast(
        self, facade: _Facade
    ) -> None:
        tools, moves, proposal = _tools()
        table = [{"tiles": [3, 9], "structure": "lr"}, {"tiles": [1, 2, 4]}]
        result = await tools[PLAY_TOOL].invoke({"table": table})
        assert not result.is_error
        assert facade.plays == [
            {
                "chatroom_id": _ROOM,
                "subject_id": _AGENT,
                "base_version": 7,
                "table": [[3, 9], [1, 2, 4]],
                "structures": ["lr", None],
            }
        ]
        assert moves == [{"kind": "game_moved", "chatroom_id": _ROOM, "activation_id": _ACT, "version": 8}]
        assert proposal == {}

    async def test_a_second_move_in_the_same_turn_is_refused(self, facade: _Facade) -> None:
        tools, _moves, _ = _tools()
        assert not (await tools[DRAW_TOOL].invoke({})).is_error
        again = await tools[PLAY_TOOL].invoke({"table": [{"tiles": [1, 2]}]})
        assert again.is_error
        assert len(facade.draws) == 1
        assert facade.plays == []

    async def test_a_rule_break_is_reported_as_a_lost_turn(self, facade: _Facade) -> None:
        facade.rejection = SetTooSmall(set_index=0)
        tools, moves, _ = _tools(placement=False)
        result = await tools[PLAY_TOOL].invoke({"table": [{"tiles": [1]}]})
        assert not result.is_error
        assert "penalty" in result.content
        assert len(moves) == 1

    @pytest.mark.parametrize(
        ("exc", "fragment"),
        [(GameVersionConflict(), "no longer your turn"), (TableTileRemoved(), "must stay on the table")],
    )
    async def test_a_refused_request_costs_nothing_and_queues_nothing(
        self, facade: _Facade, exc: Exception, fragment: str
    ) -> None:
        facade.raises = exc
        tools, moves, _ = _tools(placement=False)
        result = await tools[PLAY_TOOL].invoke({"table": [{"tiles": [1, 2]}]})
        assert result.is_error
        assert fragment in result.content
        assert moves == []

    async def test_not_holding_the_turn_writes_nothing(self, facade: _Facade) -> None:
        facade.holder = uuid.uuid4()
        tools, moves, _ = _tools()
        assert (await tools[DRAW_TOOL].invoke({})).is_error
        assert facade.draws == []
        assert moves == []

    @pytest.mark.parametrize(
        "table",
        [
            [],
            "1,2",
            [{"tiles": []}],
            [{"tiles": ["木"]}],
            [{"tiles": [True, 2]}],
            [{"tiles": [1, 2], "structure": "diagonal"}],
            [{"tiles": [1, 2]}],  # two tiles under placement need a structure
        ],
    )
    async def test_a_malformed_table_is_refused_before_the_game(self, facade: _Facade, table: object) -> None:
        tools, moves, _ = _tools(placement=True)
        assert (await tools[PLAY_TOOL].invoke({"table": table})).is_error
        assert facade.plays == []
        assert moves == []

    async def test_without_placement_structures_are_not_sent(self, facade: _Facade) -> None:
        tools, _moves, _ = _tools(placement=False)
        await tools[PLAY_TOOL].invoke({"table": [{"tiles": [1, 2], "structure": "lr"}]})
        assert facade.plays[0]["structures"] is None


class TestPeerProposal:
    """AC-8: a peer's move is a proposal until the teacher agent approves the reply."""

    async def test_a_peer_play_records_a_proposal_and_writes_nothing(self, facade: _Facade) -> None:
        tools, moves, proposal = _tools(propose_only=True)
        result = await tools[PLAY_TOOL].invoke({"table": [{"tiles": [5, 6], "structure": "tb"}]})
        assert not result.is_error
        assert "teacher" in result.content
        assert facade.plays == []
        assert moves == []
        assert proposal == {"kind": "play", "base_version": 7, "table": [[5, 6]], "structures": ["tb"]}

    async def test_a_peer_draw_records_a_proposal_and_one_proposal_per_turn(self, facade: _Facade) -> None:
        tools, _moves, proposal = _tools(propose_only=True)
        assert not (await tools[DRAW_TOOL].invoke({})).is_error
        assert proposal == {"kind": "draw", "base_version": 7}
        assert (await tools[PLAY_TOOL].invoke({"table": [{"tiles": [5, 6], "structure": "tb"}]})).is_error
        assert facade.draws == []

    def test_the_proposal_is_described_in_tile_faces(self) -> None:
        text = describe_proposal(
            {"kind": "play", "table": [[5, 6], [1, 2, 3]], "structures": ["tb", None]},
            {5: "日", 6: "月", 1: "木", 2: "木", 3: "木"},
        )
        assert text == "leave the table as: 日+月 (top-bottom); 木+木+木"
        assert describe_proposal({"kind": "draw"}, {}) == "draw one tile from the pile"
        assert describe_proposal({"kind": "play", "table": [[99]]}, {}) == "leave the table as: #99"

    def test_the_review_block_names_the_move_only_when_there_is_one(self) -> None:
        review = cast(PeerReplyReview, SimpleNamespace(id=uuid.uuid4(), draft="I will draw."))
        plain = render_review_block(review, peer_name="SA")
        assert "game seat" not in plain
        framed = render_review_block(review, peer_name="SA", proposed_move="draw one tile from the pile")
        assert "draw one tile from the pile" in framed
        assert "approve or modify plays exactly this move" in framed
        assert framed.endswith(plain)

    def test_game_tools_pass_the_peer_restriction(self) -> None:
        from contexts.agents.application.runtime.tool_registry import BUILTIN_TOOL_NAMES

        assert {PLAY_TOOL, DRAW_TOOL} <= BUILTIN_TOOL_NAMES
        assert frozenset({PLAY_TOOL, DRAW_TOOL}) == game_tools.GAME_TOOL_NAMES


# --- The wake (AC-5) -----------------------------------------------------------


class TestGameTurnWake:
    async def _dispatch(
        self, monkeypatch: pytest.MonkeyPatch, *, due: GameTurnDue | None, observer: bool = False
    ) -> list[tuple[tuple[Any, ...], dict[str, Any]]]:
        from app.wiring import platform_wakes

        class _Acts:
            def __init__(self, _db: object) -> None: ...

            async def game_turn_due(self, _room: uuid.UUID) -> GameTurnDue | None:
                return due

        binding = uuid.uuid4()

        class _Orch:
            def __init__(self, _db: object) -> None: ...

            async def room_wakeup(self, *, agent_id: uuid.UUID, room_id: uuid.UUID) -> Any:
                return SimpleNamespace(is_observer=observer, state=SimpleNamespace(binding_id=binding))

        calls: list[tuple[tuple[Any, ...], dict[str, Any]]] = []

        async def _enqueue(*args: Any, **kwargs: Any) -> object:
            calls.append((args, kwargs))
            return object()

        monkeypatch.setattr(platform_wakes, "ActivitiesFacade", _Acts)
        monkeypatch.setattr(platform_wakes, "OrchestrationFacade", _Orch)
        monkeypatch.setattr(platform_wakes, "enqueue", _enqueue)
        queued = await platform_wakes.dispatch_game_turn(_DB, _ROOM)
        assert queued is bool(calls)
        return calls

    def _due(self) -> GameTurnDue:
        return GameTurnDue(
            chatroom_id=_ROOM,
            activation_id=_ACT,
            version=12,
            turn=4,
            agent_id=_AGENT,
            turn_deadline=dt.datetime.now(dt.UTC) + dt.timedelta(seconds=90),
        )

    async def test_an_agent_turn_queues_one_wake_keyed_by_game_version(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        calls = await self._dispatch(monkeypatch, due=self._due())
        assert len(calls) == 1
        args, kwargs = calls[0]
        assert args[:4] == ("wakeup_agent", str(_AGENT), str(_ROOM), "game_turn")
        assert "turn 4" in args[6]
        assert kwargs == {"_job_id": f"game_turn:{_ACT}:12"}

    async def test_no_agent_turn_queues_nothing(self, monkeypatch: pytest.MonkeyPatch) -> None:
        assert await self._dispatch(monkeypatch, due=None) == []

    async def test_an_observer_binding_is_never_woken_for_a_seat(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        assert await self._dispatch(monkeypatch, due=self._due(), observer=True) == []


# --- The room creator's switch (AC-2) ------------------------------------------

_ACTOR = uuid.uuid4()


class TestGameSeatSwitch:
    @pytest.fixture
    def audited(self, monkeypatch: pytest.MonkeyPatch) -> list[Any]:
        recorded: list[Any] = []

        async def _emit(_db: object, event: Any, **_kw: Any) -> bool:
            recorded.append(event)
            return True

        monkeypatch.setattr("contexts.conversation.application.chatroom_service.audit.emit", _emit)
        return recorded

    @staticmethod
    def _service(
        monkeypatch: pytest.MonkeyPatch,
        *,
        role: ChatroomAgentRole | None,
        current: bool = False,
        written: bool = True,
    ) -> tuple[ChatroomService, AsyncMock]:
        db = AsyncMock()
        db.info = {}
        service = ChatroomService(db)
        setter = AsyncMock(return_value=written)
        monkeypatch.setattr(
            service._agents, "locked_roles", AsyncMock(return_value=None if role is None else (role, None))
        )
        monkeypatch.setattr(service._agents, "plays_games", AsyncMock(return_value=current))
        monkeypatch.setattr(service._agents, "set_plays_games", setter)
        return service, setter

    async def _set(self, service: ChatroomService, plays: bool) -> str:
        return await service.set_agent_game_seat(
            chatroom_id=_ROOM, agent_id=_AGENT, plays=plays, actor_user_id=_ACTOR, actor_ip=None
        )

    async def test_seating_a_bound_agent_writes_and_audits(
        self, monkeypatch: pytest.MonkeyPatch, audited: list[Any]
    ) -> None:
        service, setter = self._service(monkeypatch, role=ChatroomAgentRole.NORMAL)
        assert await self._set(service, True) == "written"
        setter.assert_awaited_once_with(
            chatroom_id=_ROOM, agent_id=_AGENT, expected_role=ChatroomAgentRole.NORMAL, plays=True
        )
        assert [e.action for e in audited] == ["chatroom.agent_game_seat_changed"]
        assert audited[0].metadata == {"agent_id": str(_AGENT), "plays_games": True}

    async def test_an_observer_cannot_be_seated_but_can_be_unseated(
        self, monkeypatch: pytest.MonkeyPatch, audited: list[Any]
    ) -> None:
        service, setter = self._service(monkeypatch, role=ChatroomAgentRole.OBSERVER)
        assert await self._set(service, True) == "observer"
        setter.assert_not_awaited()
        service, setter = self._service(monkeypatch, role=ChatroomAgentRole.OBSERVER, current=True)
        assert await self._set(service, False) == "written"

    async def test_no_change_and_no_binding_write_nothing(
        self, monkeypatch: pytest.MonkeyPatch, audited: list[Any]
    ) -> None:
        service, setter = self._service(monkeypatch, role=ChatroomAgentRole.NORMAL, current=True)
        assert await self._set(service, True) == "unchanged"
        service, _ = self._service(monkeypatch, role=None)
        assert await self._set(service, True) == "not_bound"
        service, _ = self._service(monkeypatch, role=ChatroomAgentRole.NORMAL, written=False)
        assert await self._set(service, True) == "not_bound"
        setter.assert_not_awaited()
        assert audited == []


class TestGameSeatRoute:
    """AC-2 at the route: creator-gated, 404 unbound, 422 observer."""

    @staticmethod
    def _access(
        created_by: uuid.UUID, roles: frozenset[Role] = frozenset({Role.PROJECT_MEMBER})
    ) -> RoomAccess:
        return RoomAccess(
            chatroom=SimpleNamespace(
                created_by_user_id=created_by,
                allow_project_owners_only=False,
                allow_project_members=True,
                allow_member_groups=False,
                allow_org_members=False,
                allow_guest_links=True,
            ),
            project_id=uuid.uuid4(),
            roles=roles,
            is_guest=False,
        )

    async def _call(
        self,
        monkeypatch: pytest.MonkeyPatch,
        *,
        access: RoomAccess,
        caller: uuid.UUID,
        result: str,
        plays: bool = True,
    ) -> tuple[list[dict[str, Any]], list[uuid.UUID]]:
        import app.api.v1.chatrooms as chatrooms_mod

        calls: list[dict[str, Any]] = []
        emitted: list[uuid.UUID] = []

        async def _resolve(_db: Any, *, principal: Any, chatroom_id: Any) -> RoomAccess:
            return access

        class _Facade:
            def __init__(self, _db: Any) -> None: ...

            async def set_agent_game_seat(self, **kw: Any) -> str:
                calls.append(kw)
                return result

        async def _emit(_db: Any, chatroom_id: uuid.UUID, **_kw: Any) -> None:
            emitted.append(chatroom_id)

        monkeypatch.setattr(chatrooms_mod, "resolve_room_access", _resolve)
        monkeypatch.setattr(chatrooms_mod, "ConversationFacade", _Facade)
        monkeypatch.setattr(chatrooms_mod, "_emit_chatroom_updated", _emit)
        await chatrooms_mod.patch_chatroom_agent_game_seat(
            chatrooms_mod.AgentGameSeatIn(plays_games=plays),
            chatroom_id=_ROOM,
            agent_id=_AGENT,
            ctx=cast(Any, SimpleNamespace(actor_ip=None, request_id=None)),
            principal=cast(Any, SimpleNamespace(user_id=caller, is_admin=False)),
            db=cast(AsyncSession, SimpleNamespace(commit=AsyncMock())),
        )
        return calls, emitted

    async def test_the_creator_seats_an_agent_and_the_room_is_refreshed(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        calls, emitted = await self._call(
            monkeypatch, access=self._access(_ACTOR), caller=_ACTOR, result="written"
        )
        assert calls[0]["plays"] is True
        assert calls[0]["agent_id"] == _AGENT
        assert calls[0]["actor_user_id"] == _ACTOR
        assert emitted == [_ROOM]

    async def test_an_unchanged_switch_refreshes_nothing(self, monkeypatch: pytest.MonkeyPatch) -> None:
        _, emitted = await self._call(
            monkeypatch, access=self._access(_ACTOR), caller=_ACTOR, result="unchanged"
        )
        assert emitted == []

    async def test_a_non_creator_is_refused_before_anything_is_written(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from contexts.conversation.domain.errors import NotRoomCreator

        owner = self._access(uuid.uuid4(), roles=frozenset({Role.PROJECT_OWNER}))
        with pytest.raises(NotRoomCreator):
            await self._call(monkeypatch, access=owner, caller=uuid.uuid4(), result="written")

    @pytest.mark.parametrize(("result", "status"), [("not_bound", 404), ("observer", 422)])
    async def test_refusals_map_to_their_status(
        self, monkeypatch: pytest.MonkeyPatch, result: str, status: int
    ) -> None:
        from fastapi import HTTPException

        with pytest.raises(HTTPException) as excinfo:
            await self._call(monkeypatch, access=self._access(_ACTOR), caller=_ACTOR, result=result)
        assert excinfo.value.status_code == status
