"""The teacher is woken when a round's game ends by play ([R15.28]).

Before this, a game that stalled or emptied every rack sat finished until the
activity's time limit woke the teacher, up to its full length later.
"""

from __future__ import annotations

import datetime as dt
import uuid
from dataclasses import replace
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

import contexts.activities.application.platform_events as pe
from contexts.activities.domain.game import EndReason, GameStatus
from contexts.activities.domain.models import (
    ActivationStatus,
    ActivityActivation,
    ActivityType,
    PlatformActivityEvent,
    ValidatorKind,
)
from contexts.agents.application.runtime.turn_engine import _WAKE_REASONS
from contexts.orchestration.domain.models import PLATFORM_TRIGGERS

_T0 = dt.datetime(2026, 12, 29, 3, 0, tzinfo=dt.UTC)
_GAME: dict[str, object] = {"unit": "component", "min_set_size": 2, "turn_seconds": 180, "lexicon": "p"}


def _type(*, game_config: dict[str, object] | None = _GAME) -> ActivityType:
    return ActivityType(
        id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        key="chinese-rummy-components",
        name="拆字蓋樓",
        payload_schema={"type": "object"},
        validator_kind=ValidatorKind.IN_PROCESS,
        validator_config={"validator_id": "filled_count", "min_filled": 0},
        retention_days=None,
        version=1,
        created_at=_T0,
        game_config=game_config,
    )


class _Events:
    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.room = uuid.uuid4()
        self.type = _type()
        self.activation = ActivityActivation(
            id=uuid.uuid4(),
            chatroom_id=self.room,
            activity_type_id=self.type.id,
            started_by_user_id=uuid.uuid4(),
            status=ActivationStatus.ACTIVE,
            created_at=_T0,
        )
        self.claimed = False
        self.audit = AsyncMock()
        monkeypatch.setattr(pe.audit, "emit", self.audit)

        async def _claim(_activation_id: uuid.UUID) -> bool:
            if self.claimed:
                return False
            self.claimed = True
            return True

        self.svc = pe.PlatformActivityEvents.__new__(pe.PlatformActivityEvents)
        self.svc._db = MagicMock()
        self.svc._activations = SimpleNamespace(
            get=AsyncMock(side_effect=lambda _id: self.activation), claim_completion=_claim
        )
        self.svc._types = SimpleNamespace(get=AsyncMock(side_effect=lambda _id: self.type))

    async def claim(self, reason: EndReason | None) -> PlatformActivityEvent | None:
        return await self.svc.claim_game_end(
            chatroom_id=self.room, activation_id=self.activation.id, reason=reason
        )


class TestClaim:
    @pytest.mark.parametrize(
        ("reason", "said"),
        [
            (EndReason.STALLED, "no one could play and the pile ran out"),
            (EndReason.ALL_RACKS_EMPTY, "every rack is empty"),
        ],
    )
    async def test_a_game_ended_by_play_is_claimed_once(
        self, monkeypatch: pytest.MonkeyPatch, reason: EndReason, said: str
    ) -> None:
        h = _Events(monkeypatch)

        event = await h.claim(reason)

        assert event is not None
        assert event.activity_type_id == h.type.id
        assert event.notice == f'The game in "拆字蓋樓" has ended: {said}. The activity is still running.'
        assert await h.claim(reason) is None
        assert h.audit.await_count == 1
        recorded = h.audit.await_args.args[1]
        assert recorded.action == "activity.game_end_notified"
        assert recorded.metadata["end_reason"] == reason.value

    @pytest.mark.parametrize("reason", [EndReason.TIME_UP, EndReason.ENDED, None])
    async def test_a_game_that_ran_out_of_time_or_was_ended_claims_nothing(
        self, monkeypatch: pytest.MonkeyPatch, reason: EndReason | None
    ) -> None:
        """The deadline wake covers the first; the round is over in the second."""
        h = _Events(monkeypatch)

        assert await h.claim(reason) is None
        assert not h.claimed

    async def test_an_ended_foreign_or_already_notified_round_claims_nothing(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        h = _Events(monkeypatch)
        base = h.activation
        for activation in (
            replace(base, status=ActivationStatus.ENDED),
            replace(base, chatroom_id=uuid.uuid4()),
            replace(base, completion_notified_at=_T0),
        ):
            h.activation = activation
            assert await h.claim(EndReason.STALLED) is None
        assert not h.claimed

    async def test_a_type_that_is_not_a_game_claims_nothing(self, monkeypatch: pytest.MonkeyPatch) -> None:
        h = _Events(monkeypatch)
        h.type = _type(game_config=None)

        assert await h.claim(EndReason.STALLED) is None
        assert not h.claimed


class TestFacade:
    @staticmethod
    def _facade(monkeypatch: pytest.MonkeyPatch, view: Any) -> tuple[Any, AsyncMock]:
        from contexts.activities.interfaces import facade as facade_module

        claim = AsyncMock(return_value=None)
        monkeypatch.setattr(
            facade_module, "PlatformActivityEvents", lambda _db: SimpleNamespace(claim_game_end=claim)
        )
        facade = facade_module.ActivitiesFacade.__new__(facade_module.ActivitiesFacade)
        facade._db = MagicMock()
        facade._games_service = SimpleNamespace(peek=AsyncMock(return_value=view))
        return facade, claim

    async def test_a_finished_game_is_claimed_with_its_end_reason(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        room, activation = uuid.uuid4(), uuid.uuid4()
        view = SimpleNamespace(
            status=GameStatus.FINISHED, activation_id=activation, end_reason=EndReason.STALLED
        )
        facade, claim = self._facade(monkeypatch, view)

        await facade.claim_game_end(room)

        claim.assert_awaited_once_with(chatroom_id=room, activation_id=activation, reason=EndReason.STALLED)

    @pytest.mark.parametrize("running", [True, False])
    async def test_a_running_or_missing_game_claims_nothing(
        self, monkeypatch: pytest.MonkeyPatch, running: bool
    ) -> None:
        view = SimpleNamespace(status=GameStatus.ACTIVE) if running else None
        facade, claim = self._facade(monkeypatch, view)

        assert await facade.claim_game_end(uuid.uuid4()) is None
        claim.assert_not_awaited()


class TestDispatch:
    @staticmethod
    def _wire(monkeypatch: pytest.MonkeyPatch, event: PlatformActivityEvent | None) -> tuple[Any, list[Any]]:
        from app.wiring import platform_wakes

        class _Acts:
            def __init__(self, _db: object) -> None: ...

            async def claim_game_end(self, _room: uuid.UUID) -> PlatformActivityEvent | None:
                return event

            async def game_turn_due(self, _room: uuid.UUID) -> None:
                return None

        woken: list[Any] = []

        async def _wake(_db: object, ev: PlatformActivityEvent, trigger: str) -> int:
            woken.append((ev, trigger))
            return 1

        monkeypatch.setattr(platform_wakes, "ActivitiesFacade", _Acts)
        monkeypatch.setattr(platform_wakes, "wake_for_activity_event", _wake)
        return platform_wakes, woken

    async def test_a_claimed_game_end_wakes_the_granted_teachers(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        room = uuid.uuid4()
        event = PlatformActivityEvent(
            chatroom_id=room, activation_id=uuid.uuid4(), activity_type_id=uuid.uuid4(), notice="ended"
        )
        platform_wakes, woken = self._wire(monkeypatch, event)
        db = cast(AsyncSession, SimpleNamespace(commit=AsyncMock(), rollback=AsyncMock()))

        assert await platform_wakes.dispatch_game_end(db, room) is True

        cast(Any, db).commit.assert_awaited_once()
        assert woken == [(event, "game_end")]

    async def test_nothing_claimed_wakes_nobody(self, monkeypatch: pytest.MonkeyPatch) -> None:
        platform_wakes, woken = self._wire(monkeypatch, None)
        db = cast(AsyncSession, SimpleNamespace(commit=AsyncMock(), rollback=AsyncMock()))

        assert await platform_wakes.dispatch_game_end(db, uuid.uuid4()) is False
        assert woken == []

    async def test_every_move_that_leaves_no_agent_turn_checks_for_the_end(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The routes, the game tools and the turn clock all reach the end through here."""
        platform_wakes, _ = self._wire(monkeypatch, None)
        checked: list[uuid.UUID] = []

        async def _end(_db: object, room: uuid.UUID) -> bool:
            checked.append(room)
            return False

        monkeypatch.setattr(platform_wakes, "dispatch_game_end", _end)
        room = uuid.uuid4()

        assert await platform_wakes.dispatch_game_turn(MagicMock(), room) is False
        assert checked == [room]


def test_the_game_end_wake_is_a_platform_wake_with_a_reason() -> None:
    """Platform wakes bypass autostop; the reason names the wake to the teacher."""
    assert "game_end" in PLATFORM_TRIGGERS
    assert _WAKE_REASONS["game_end"] == "the game ending"
